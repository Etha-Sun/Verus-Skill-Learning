"""Kernel side of the learning loop: run the (mutable) learning procedure on
learning materials, leak-check its output, compose the solver config, and run
paired solver episodes against the incumbent config.

Learning procedure contract (mutable object `learning/` in the state):
  learning/learn MAT_DIR OUT_DIR
    MAT_DIR  materials (see kernel/materials.py), read-only
    OUT_DIR  write SKILL.md (appended to solver/common/SKILL.md) and optionally
             files/** (copied to the solver workspace as skill_files/)
  It may call `claude -p` (Claude subscription; never DeepSeek). It must treat
  raw and minimized materials the same way (it is run on both for groups 2/3).

Screening protocol (fixed here so that it cannot be tuned by the meta-agent):
  stage A: SCREEN tasks x rep 0, paired with the incumbent's episodes;
  continue to stage B only if A shows delta_solved >= 1, or delta_solved == 0
  and the median ratio of input tokens on pairs solved by both <= 0.85;
  stage B: the other E tasks x rep 0 and SCREEN x rep 1;
  keep iff over A+B the data are complete and a one-sided paired sign test
  (solved, or input tokens on both-solved pairs) passes: see keep() (R3 calibration).
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import secrets
import shutil
import statistics
import subprocess
import time
from pathlib import Path

from . import batch, materials, meta, paths, tasks
from . import sandbox as sbx


def tree_hash(*dirs: Path) -> str:
    h = hashlib.sha256()
    for d in dirs:
        if not d.exists():
            continue
        for p in sorted(d.rglob("*")):
            if p.is_file() and "__pycache__" not in p.parts:
                h.update(str(p.relative_to(d)).encode())
                h.update(p.read_bytes())
    return h.hexdigest()[:16]


def run_learn(learning: Path, mat: Path, out: Path, scratch: Path, timeout_s: int = 7200) -> dict:
    """Run learning/learn in the meta sandbox (Claude access, no DeepSeek key).

    HANDOFF decision 50 (symmetry audit F1, 2026-12-11): the procedure sees kind-neutral paths
    only. The sandbox binds its dirs at their host paths, and the callers name them after the
    material kind (materials/min_*, learned/raw_*, learn_scratch_min): a nested `claude -p` got
    "Primary working directory: .../learn_scratch_min/tmp/..." in its system prompt. Now the
    materials (a copy), the output dir and the scratch dir live in RUN/learn_runs/<random>/
    (mat, out, scratch); afterwards the output moves to `out`, and `scratch` gets run_dir.txt
    (where the run's log and nested transcripts are). The copy leaves out every meta.json (min's
    carry the pruner's per-task statistics, raw's only ratio 1.0: review D50 F2; rule 13 already
    forbids reading them) and does not keep modification times."""
    if out.exists():
        shutil.rmtree(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    scratch.mkdir(parents=True, exist_ok=True)
    stage = paths.RUN / "learn_runs" / secrets.token_hex(8)
    smat, sout, sscr = stage / "mat", stage / "out", stage / "scratch"
    stage.mkdir(parents=True)
    try:
        if sbx.irregular(mat):
            raise PermissionError(f"non-regular files in the materials {mat}: {sbx.irregular(mat)[:5]}")
        for f in sorted(mat.rglob("*")):
            if f.is_file() and f.name != "meta.json":
                dst = smat / f.relative_to(mat)
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(f, dst)
        smat.mkdir(exist_ok=True)
        sout.mkdir()
        (sscr / "tmp").mkdir(parents=True)
        (scratch / "run_dir.txt").write_text(str(stage) + "\n")
        t0 = time.monotonic()
        # same sandbox as the meta-agent: allowlist network (Claude API only), kernel-made
        # ~/.claude, whitelisted env, one claude-capable process at a time
        nested: list = []
        with (sscr / "learn.log").open("w") as lg:
            rc, denied = meta.run_sandboxed([str(learning / "learn"), str(smat), str(sout)], sout, sscr,
                                            [learning, smat], stdout=lg, stderr=subprocess.STDOUT,
                                            timeout_s=timeout_s, nested=nested)
    finally:
        shutil.rmtree(smat, ignore_errors=True)  # a copy (raw: L human proofs); the materials stay put
    # R4 F6: the learning procedure is scanned like a meta session; any sign of network use
    # outside the allowlist, forbidden paths, direct API / credential use voids its output
    flags = meta.scan_transcript(nested)
    log_txt = sbx.read_regular(sscr / "learn.log", 50_000_000) or ""
    x = meta.EXFIL_PAT.search(log_txt)
    if x:
        flags["exfil"].append({"match": x.group(0), "tool": "learn.log"})
    void = [k for k in ("network", "forbidden_paths", "exfil") if flags.get(k)] + (["denied"] if denied else [])
    with meta.CALL_LOG.open("a") as f:
        f.write(json.dumps({"t": time.strftime("%Y%m%dT%H%M%S"), "kind": "learn", "out": str(out), "rc": rc,
                            "wall_s": round(time.monotonic() - t0, 1), "denied": len(denied),
                            "run_dir": str(stage)}) + "\n")
    bad = sbx.irregular(sout)
    if bad or void:  # links / FIFOs could point at hidden host files; a voided run leaves nothing
        shutil.rmtree(sout)
        sout.mkdir()
    shutil.move(str(sout), str(out))
    return {"rc": rc, "wall_s": round(time.monotonic() - t0, 1), "has_skill": (out / "SKILL.md").exists(),
            "irregular_removed": bad[:10], "void": void, "flags": {k: v[:10] for k, v in flags.items()},
            "denied": denied[:10], "nested_transcripts": nested, "run_dir": str(stage)}


def compose(state: Path, learned: Path | None, dest: Path, pipeline_from: Path | None = None) -> Path:
    """Solver config: solver/common (+ learned skill) of `state`, and the evolved
    pipeline (verifier/, superopt/) of `pipeline_from` (default: `state`). The learning
    screen passes the incumbent config there, so that a learning change is compared
    with the incumbent under the same pipeline (R3: otherwise pipeline changes made
    since the incumbent's episodes would be credited to the learning change)."""
    if dest.exists():
        shutil.rmtree(dest)
    common = state / "solver/common"
    pipe = pipeline_from if pipeline_from is not None else state
    for d in (common, learned, pipe / "verifier", pipe / "superopt"):
        if d is not None and sbx.irregular(d):
            raise PermissionError(f"non-regular files (symlinks, FIFOs) in {d}: {sbx.irregular(d)[:5]}")
    skip = shutil.ignore_patterns(".git", "__pycache__")
    shutil.copytree(common, dest, symlinks=True, ignore=skip)
    skill = (common / "SKILL.md").read_text() if (common / "SKILL.md").exists() else ""
    if learned is not None and (learned / "SKILL.md").exists() and (learned / "SKILL.md").read_text().strip():
        skill = skill.rstrip() + "\n\n" + (learned / "SKILL.md").read_text()
    (dest / "SKILL.md").write_text(skill or "(no skill)\n")
    if learned is not None and (learned / "files").is_dir():
        shutil.copytree(learned / "files", dest / "files", dirs_exist_ok=True, symlinks=True, ignore=skip)
    # the evolved pipeline travels with the config: solver/common/check runs it
    for d in ("verifier", "superopt"):
        if (pipe / d).is_dir():
            shutil.copytree(pipe / d, dest / d, symlinks=True, ignore=skip)
    if sbx.irregular(dest):
        raise PermissionError(f"non-regular files in the composed config: {sbx.irregular(dest)[:5]}")
    return dest


def config_dir(composed: Path) -> Path:
    """Content-addressed copy under RUN/configs/cfg_<hash>."""
    h = tree_hash(composed)
    d = paths.RUN / "configs" / f"cfg_{h}"
    leaks = materials.leak_check(composed)
    if leaks:  # nothing the solver gets may contain lines of evaluation-set human proofs
        raise PermissionError(f"solver config contains human-proof or solver-answer lines: {leaks[:3]}")
    if not d.exists():
        shutil.copytree(composed, d, symlinks=True)
        if sbx.irregular(d):
            shutil.rmtree(d)
            raise PermissionError("non-regular files in the config copy")
    return d


def episodes(cfg: Path, task_ids: list[str], reps: list[int], label: str, cap_usd: float, workers: int = 8) -> dict:
    """Results keyed (task_id, rep). Every requested key is present: a job the batch did not
    run (spend cap) is a placeholder and a result with infra_error is kept; both carry
    "incomplete": reason, so that the caller, compare() and keep() see it, also after the
    dicts of several calls are merged (R3: a capped batch used to return partial results
    silently, and API failures counted as unsolved). See incomplete()."""
    out = paths.RUN / "episodes" / cfg.name
    res = batch.run_batch(cfg, task_ids, reps, out, workers=workers, budget=1200, model="deepseek-v4-pro",
                          effort="max", label=label, cap_usd=cap_usd)
    return keyed(res, task_ids, reps, "spend cap" if res.stopped else "not run")


def keyed(res: list[dict], task_ids: list[str], reps: list[int], missing_reason: str = "not run") -> dict:
    d = {}
    for r in res:
        d[(r["task_id"], r["repeat"])] = {**r, "incomplete": "infra_error"} if r.get("infra_error") else r
    for rep in reps:
        for t in task_ids:
            if (t, rep) not in d:
                d[(t, rep)] = {"task_id": t, "repeat": rep, "solved": False, "incomplete": missing_reason}
    return d


def _bad(r: dict | None) -> str | None:
    if r is None:
        return "missing"
    if r.get("incomplete"):
        return str(r["incomplete"])
    if r.get("infra_error"):
        return "infra_error"
    return None


def incomplete(res: dict) -> dict:
    """{(task, rep): reason} of the entries that are not usable episode results."""
    return {k: _bad(r) for k, r in res.items() if _bad(r)}


def tokens(r: dict) -> int:
    return (r.get("proxy_usage") or {}).get("input_tokens") or 0


def sign_p_greater(wins: int, losses: int) -> float:
    """Exact one-sided sign test: P(X >= wins), X ~ Bin(wins + losses, 1/2)."""
    n = wins + losses
    return sum(math.comb(n, i) for i in range(wins, n + 1)) / 2 ** n if n else 1.0


def compare(cand: dict, inc: dict) -> dict:
    """Paired comparison over the (task, rep) keys usable on both sides. Keys missing on a
    side, placeholders of runs that never happened, and infra_error results are not pairs:
    they make the comparison `incomplete` (keep() then refuses). Reports the multi-rep
    structure (reps per task) next to the number of pairs."""
    allk = set(cand) | set(inc)
    keys = sorted(k for k in allk if not _bad(cand.get(k)) and not _bad(inc.get(k)))
    why: dict[str, int] = {}
    for k in allk - set(keys):
        for side, d in (("cand", cand), ("inc", inc)):
            b = _bad(d.get(k))
            if b:
                why[f"{side}:{b}"] = why.get(f"{side}:{b}", 0) + 1
    ds = sum(bool(cand[k]["solved"]) for k in keys) - sum(bool(inc[k]["solved"]) for k in keys)
    both = [k for k in keys if cand[k]["solved"] and inc[k]["solved"]]
    tp = [(tokens(cand[k]), tokens(inc[k])) for k in both if tokens(inc[k]) and tokens(cand[k])]
    tr = [a / b for a, b in tp]
    rr = [cand[k]["final_rlimit"] / inc[k]["final_rlimit"] for k in both
          if cand[k].get("final_rlimit") and inc[k].get("final_rlimit")]
    wins = sum(bool(cand[k]["solved"]) and not inc[k]["solved"] for k in keys)
    losses = sum(bool(inc[k]["solved"]) and not cand[k]["solved"] for k in keys)
    tw, tl = sum(a < b for a, b in tp), sum(a > b for a, b in tp)
    per_task: dict[str, int] = {}
    for t, _ in keys:
        per_task[t] = per_task.get(t, 0) + 1
    hist: dict[int, int] = {}
    for n in per_task.values():
        hist[n] = hist.get(n, 0) + 1
    # exact two-sided sign test on discordant pairs (kept for the record)
    n = wins + losses
    p = min(1.0, 2 * sum(math.comb(n, i) for i in range(0, min(wins, losses) + 1)) / 2 ** n) if n else 1.0
    return {"pairs": len(keys), "incomplete": bool(why), "n_incomplete": len(allk) - len(keys),
            "incomplete_reasons": why, "n_tasks": len(per_task),
            "reps_per_task_min": min(per_task.values()) if per_task else 0,
            "reps_per_task_max": max(per_task.values()) if per_task else 0,
            "reps_per_task_hist": {str(k): v for k, v in sorted(hist.items())},
            "cand_solved": sum(bool(cand[k]["solved"]) for k in keys),
            "inc_solved": sum(bool(inc[k]["solved"]) for k in keys), "delta_solved": ds, "wins": wins,
            "losses": losses, "sign_test_p": round(p, 4), "sign_p_better": round(sign_p_greater(wins, losses), 4),
            "both_solved": len(both), "token_wins": tw, "token_losses": tl,
            "token_sign_p_better": round(sign_p_greater(tw, tl), 4),
            "median_token_ratio_both": statistics.median(tr) if tr else None,
            "gm_rlimit_ratio_both": math.exp(sum(map(math.log, rr)) / len(rr)) if rr else None,
            "cand_input_tokens": sum(tokens(cand[k]) for k in keys),
            "inc_input_tokens": sum(tokens(inc[k]) for k in keys)}


def promising(c: dict) -> bool:
    """Stage-A gate (cost saving only; keep() decides): no decision on incomplete data."""
    if c.get("incomplete") or not c.get("pairs"):
        return False
    tr = c["median_token_ratio_both"]
    return c["delta_solved"] >= 1 or (c["delta_solved"] == 0 and tr is not None and tr <= 0.85)


# one-sided significance level of each keep path (calibrated: see keep() and calibrate())
KEEP_ALPHA = 0.025


def keep(c: dict, alpha: float | None = None) -> bool:
    """Keep a learning change iff the A+B comparison is complete and
      solved path:  delta_solved >= 2 and one-sided paired sign test on discordant pairs
                    (cand solved / inc not vs the reverse) p <= alpha, or
      token path:   delta_solved >= 0, median input-token ratio on both-solved pairs <= 0.85,
                    one-sided paired sign test on those pairs (cand cheaper vs dearer) p <= alpha,
                    and geomean final-rlimit ratio on both-solved <= 1.05.
    alpha = KEEP_ALPHA = 0.025. Calibration (calibrate(), RUN/audit/keep_rule_calibration.json,
    2026-12-07, seed 20261207): null change (candidate = incumbent), the loop's protocol
    (stage A: 12 screen tasks x rep 0 through promising(); stage B: the other 18 E tasks x
    rep 0 + screen x rep 1; 42 pairs), per-task success rates and input tokens bootstrapped
    from the 101 existing E episodes of 16 tasks (aggressive-speed-20261206 e9 dev_v1
    base+exec, this study's RUN/episodes; H excluded), three null models, 20000 simulations
    each. False-keep rate, fresh incumbent episodes: previous rule (delta_solved >= 2, or
    delta >= 0 and median token ratio <= 0.85; no test) 0.20-0.28; alpha 0.05: 0.023-0.035;
    alpha 0.025: 0.012-0.017. The loop reuses the incumbent's cached episodes, so the rate
    conditional on one incumbent sample matters too (a meta-agent can resubmit null changes
    against it): p90 over incumbent samples, previous rule 0.47-0.71, alpha 0.05 up to 0.105,
    alpha 0.025 0.03-0.05; target (<= 0.10 for both) met by alpha <= 0.025. Price: P(keep)
    for a +0.15 per-task solve-rate gain 0.14-0.21 (previous 0.59-0.69), for 0.7x tokens
    0.08-0.26 (previous 0.35-0.39). Repeated null submissions against the same cached
    sample are still not controlled by a per-decision rule."""
    if c.get("incomplete") or not c.get("pairs"):
        return False
    a = KEEP_ALPHA if alpha is None else alpha
    tr, rr = c["median_token_ratio_both"], c["gm_rlimit_ratio_both"]
    solved = c["delta_solved"] >= 2 and c["sign_p_better"] <= a
    cheaper = (c["delta_solved"] >= 0 and tr is not None and tr <= 0.85 and c["token_sign_p_better"] <= a
               and (rr is None or rr <= 1.05))
    return solved or cheaper


def _promising_v0(c: dict) -> bool:
    tr = c["median_token_ratio_both"]
    return c["delta_solved"] >= 1 or (c["delta_solved"] == 0 and tr is not None and tr <= 0.85)


def _keep_v0(c: dict) -> bool:
    """The rule before R3 (no significance test), for the calibration record only."""
    tr, rr = c["median_token_ratio_both"], c["gm_rlimit_ratio_both"]
    return c["delta_solved"] >= 2 or (c["delta_solved"] >= 0 and tr is not None and tr <= 0.85
                                      and (rr is None or rr <= 1.05))


# ---------------------------------------------------------------- keep-rule calibration

CALIB_SOURCES = ("RUN/episodes/*/*/result.json",
                 "HOME/verus-skill-runs/aggressive-speed-20261206/e9_skill/dev_v1/*/*/result.json")


def calibration_data() -> dict:
    """{task: {"n", "s", "tok": [input tokens of solved episodes]}} over E tasks from the
    existing solver episodes (no H task, no infra_error, no set-aside dirs)."""
    s = tasks.splits()
    E, H = set(s["E"]), set(s["H"])
    files = sorted(paths.RUN.glob("episodes/*/*/result.json")) + sorted(
        (paths.HOME / "verus-skill-runs/aggressive-speed-20261206/e9_skill/dev_v1").glob("*/*/result.json"))
    data: dict[str, dict] = {}
    for f in files:
        try:
            r = json.loads(f.read_text())
        except (ValueError, OSError):
            continue
        t = r.get("task_id")
        if t in H or t not in E or r.get("infra_error") or "solved" not in r:
            continue
        d = data.setdefault(t, {"n": 0, "s": 0, "tok": []})
        d["n"] += 1
        if r["solved"]:
            d["s"] += 1
            tok = (r.get("proxy_usage") or {}).get("input_tokens") or (r.get("usage") or {}).get("input_tokens")
            if tok:
                d["tok"].append(int(tok))
    return data


def _models(data: dict) -> dict:
    """Null models: a task sampler rng -> (p, token sampler)."""
    logs = {t: [math.log(x) for x in d["tok"]] for t, d in data.items() if d["tok"]}
    allx = [x for v in logs.values() for x in v]
    gmu = statistics.mean(allx)
    num = sum((x - statistics.mean(v)) ** 2 for v in logs.values() if len(v) >= 2 for x in v)
    den = sum(len(v) - 1 for v in logs.values() if len(v) >= 2)
    sd = math.sqrt(num / den) if den else 0.5
    alltok = [x for d in data.values() for x in d["tok"]]
    ts = sorted(data)

    def beta(rng):
        t = rng.choice(ts)
        d = data[t]
        p = rng.betavariate(d["s"] + 0.5, d["n"] - d["s"] + 0.5)
        mu = statistics.mean(logs[t]) if t in logs else gmu
        return p, lambda r: int(math.exp(r.gauss(mu, sd)))

    def plugin(rng):
        t = rng.choice(ts)
        d = data[t]
        pool = d["tok"] or alltok
        return d["s"] / d["n"], lambda r: r.choice(pool)

    def homog(rng):
        return 0.5, lambda r: int(math.exp(r.gauss(gmu, sd)))

    return {"beta_lognormal": beta, "plugin_resample": plugin, "p0.5_lognormal": homog}, {"pooled_log_sd": sd}


def _draw(rng, task, effect=None) -> dict:
    p, tok = task
    if effect:
        p = min(0.98, p + effect.get("dp", 0.0))
    solved = rng.random() < p
    n = tok(rng)
    if effect and effect.get("tok"):
        n = int(n * effect["tok"])
    return {"solved": solved, "proxy_usage": {"input_tokens": max(1, n)}}


def _protocol(rng, params, rules, inc=None, effect=None) -> dict:
    """One evaluation by the loop's protocol; returns {rule: kept}. params: 30 tasks, the
    first 12 are the screen. inc: fixed incumbent outcomes (cached incumbent) or None."""
    keys_a = [(i, 0) for i in range(12)]
    keys_b = [(i, 0) for i in range(12, 30)] + [(i, 1) for i in range(12)]
    inc = inc or {k: _draw(rng, params[k[0]]) for k in keys_a + keys_b}
    cand = {k: _draw(rng, params[k[0]], effect) for k in keys_a + keys_b}
    ca = compare({k: cand[k] for k in keys_a}, {k: inc[k] for k in keys_a})
    cab = None
    out = {}
    for name, (prom, kp) in rules.items():
        if not prom(ca):
            out[name] = False
            continue
        cab = cab or compare(cand, inc)
        out[name] = kp(cab)
    return out


def calibrate(n_sim: int = 20000, n_worlds: int = 200, n_per_world: int = 200, seed: int = 20261207,
              alphas=(0.1, 0.05, 0.025, 0.01), out: Path | None = None) -> dict:
    """Monte-Carlo false-keep rate of the keep rule under a null change (see keep())."""
    import random
    data = calibration_data()
    models, fit = _models(data)
    rules = {"v0_no_test": (_promising_v0, _keep_v0)}
    for a in alphas:
        rules[f"sign_alpha_{a}"] = (promising, lambda c, a=a: keep(c, alpha=a))
    rng = random.Random(seed)
    res: dict = {"null_false_keep": {}, "cached_incumbent": {}, "power": {}}
    for mname, m in models.items():
        cnt = {k: 0 for k in rules}
        for _ in range(n_sim):
            params = [m(rng) for _ in range(30)]
            for k, v in _protocol(rng, params, rules).items():
                cnt[k] += v
        res["null_false_keep"][mname] = {k: round(v / n_sim, 4) for k, v in cnt.items()}
        # cached incumbent: one incumbent sample reused for many null candidates
        cond = {k: [] for k in rules}
        for _ in range(n_worlds):
            params = [m(rng) for _ in range(30)]
            keys = [(i, 0) for i in range(30)] + [(i, 1) for i in range(12)]
            inc = {k: _draw(rng, params[k[0]]) for k in keys}
            c = {k: 0 for k in rules}
            for _ in range(n_per_world):
                for k, v in _protocol(rng, params, rules, inc=inc).items():
                    c[k] += v
            for k in rules:
                cond[k].append(c[k] / n_per_world)
        res["cached_incumbent"][mname] = {k: {"mean": round(statistics.mean(v), 4),
                                              "p90": round(sorted(v)[int(0.9 * (len(v) - 1))], 4),
                                              "max": round(max(v), 4)} for k, v in cond.items()}
        for ename, eff in (("solve_rate_+0.15", {"dp": 0.15}), ("tokens_x0.7", {"tok": 0.7})):
            cnt = {k: 0 for k in rules}
            for _ in range(n_sim // 4):
                params = [m(rng) for _ in range(30)]
                for k, v in _protocol(rng, params, rules, effect=eff).items():
                    cnt[k] += v
            res["power"].setdefault(mname, {})[ename] = {k: round(v / (n_sim // 4), 4) for k, v in cnt.items()}
    # target: <= 0.10 under every null model with fresh incumbent episodes, and also for the
    # 90th percentile of incumbent samples when the incumbent's episodes are cached
    ok = [a for a in alphas if max(res["null_false_keep"][m][f"sign_alpha_{a}"] for m in models) <= 0.10
          and max(res["cached_incumbent"][m][f"sign_alpha_{a}"]["p90"] for m in models) <= 0.10]
    rec = {"date": time.strftime("%Y-%m-%dT%H:%M"), "n_sim": n_sim, "seed": seed,
           "protocol": "stage A: 12 screen tasks x rep0 through promising(); stage B: 18 other E tasks x rep0 + "
                       "screen x rep1; keep on A+B (42 pairs). Null: candidate and incumbent drawn from the same "
                       "per-task distributions; 30 tasks per simulation bootstrapped from the observed E tasks.",
           "sources": list(CALIB_SOURCES), "excluded": "H tasks, infra_error results, dev_v1_invalid, heldout_v1",
           "data": {"n_tasks": len(data), "n_episodes": sum(d["n"] for d in data.values()),
                    "per_task": {t: {"solved": d["s"], "episodes": d["n"], "n_tokens": len(d["tok"])}
                                 for t, d in sorted(data.items())}, **fit},
           "models": {"beta_lognormal": "p_t ~ Beta(s+0.5, n-s+0.5); tokens lognormal(task mean log, pooled sd)",
                      "plugin_resample": "p_t = s/n; tokens resampled from the task's solved episodes",
                      "p0.5_lognormal": "p_t = 0.5 for every task (most discordant pairs); lognormal tokens"},
           **res, "target": "false keep <= 0.10 under every null model (fresh incumbent episodes) and p90 over "
                            "cached incumbent samples <= 0.10",
           "chosen_alpha": max(ok) if ok else None, "KEEP_ALPHA_in_code": KEEP_ALPHA}
    out = out or paths.RUN / "audit" / "keep_rule_calibration.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rec, indent=1))
    return rec


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["calibrate"])
    ap.add_argument("--n", type=int, default=20000)
    a = ap.parse_args()
    r = calibrate(n_sim=a.n)
    print(json.dumps({k: r[k] for k in ("null_false_keep", "cached_incumbent", "power", "chosen_alpha")}, indent=1))
