#!/usr/bin/env python3
"""Stage 3: the four-group test of the research claim on a frozen state.

  G1 infrastructure            = the seed config (VERUS_BASICS + seed solver/common, vanilla
                                 pipeline; --g1-config), rerun here like the others
  G4 infra + evolved pipeline  = the frozen state's solver/common + check pipeline + pruner +
                                 verifier copy, no learned material; post-hoc: every solved proof
                                 also run through the frozen pruner by the kernel (no LLM)
  G2 = G4 + learning/learn on the human proofs of the materials tasks (raw)
  G3 = G4 + learning/learn on the minimized proofs of the same tasks (min)

G2 and G3 use the same learning procedure, the same tasks and the same number of
proofs; the only difference is whether the proofs were minimized. The core comparison
is G3 vs G2.

R3 revisions (accounting review):
- learned skills are cached by the content hash of (learning procedure dir, materials dir)
  in RUN/groups/learned/<kind>_<hash> -- not by --tag, and not the loop's RUN/learned, whose
  outputs went through the loop's keep decisions. Both must exist and be non-empty (else
  G2/G3 would silently be G4), from the same procedure hash, on the same tasks;
- the groups' episodes live in RUN/groups/<tag>/episodes/<G>_<cfg>[__model], never in the
  loop's RUN/episodes/cfg_* dirs (those hold episodes selected by keep decisions), with
  reps >= 100 (the loop uses reps 0 and 1);
- all requested groups (G1 included) run in one pool through one proxy, interleaved: for
  each (task, rep) the groups' episodes are queued together, the group order rotated, so
  every group sees the same time window (API throughput drifts; the budget is wall clock);
- every comparison is paired over the (task, rep) keys usable in both groups and reports
  the pairs, reps per task and an incomplete flag; it is refused with fewer than 2 reps
  per task; summarize() uses the keys usable in every group;
- HANDOFF decision 50 (stage-3 prerequisites, 2026-12-11): the queue is task-major (all reps of
  a task, each with every group, before the next task), so a spend-cap stop leaves whole tasks
  run, not a first rep of every task; a comparison drops the tasks with fewer than 2 usable
  pairs (listed in dropped_tasks; the cap stops by queue position, infra errors are retried
  regardless of the outcome, so neither depends on a result) and is refused when no task is
  left; each model has its own usage log (batch.run_jobs: episodes/usage.jsonl for deepseek-v4-pro,
  episodes/usage__MODEL.jsonl otherwise), priced at that model's prices;
- decision 50 (symmetry audit F2, and one LLM sample per kind confounds the kind with the
  sample): --learn-samples K (default 2) learned skills per kind; the k-th rep of every task
  uses sample k mod K in G2 and in G3 (so every (task, rep) pair compares samples of the same
  index), the comparisons pool the samples, summaries list each sample's own grid. The two
  kinds of one sample are learned back to back (the order alternates with the sample); if
  either fails or is void, neither is cached, so the two never come from different sessions,
  CLI versions or days. learn runs on kind-neutral paths (learning_eval.run_learn);
- post-hoc pruning reads edir/final_judged.rs (written by the kernel after the verdict and
  after the hook) as a regular file and requires its sha to equal the result's candidate_sha.

  python3 -m kernel.groups --state RUN/state --tasks E --reps 100 101 --model deepseek-v4-pro --tag main \
      --g1-config RUN/configs/cfg_SEED --cap-usd 100
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kernel import batch, learning_eval as le, materials, paths, superopt_eval as se, tasks  # noqa: E402
from kernel import sandbox as sbx  # noqa: E402

GROUP_REP_MIN = 100  # the learning loop uses reps 0 and 1
MIN_REPS = 2
BUDGET, EFFORT = 1200, "max"


def _skill(d: Path) -> str:
    return (sbx.read_regular(d / "SKILL.md") or "").strip()


def _learned_ok(out: Path, info: Path) -> str | None:
    """Why a cached learned dir cannot be used (None: usable)."""
    if not _skill(out):
        return "no SKILL.md"
    if not info.exists():
        return "no run record"
    if json.loads(info.read_text()).get("void"):
        return "void"
    return None


def learned_for(state: Path, mats: dict[str, Path], sample: int) -> dict[str, tuple[Path, dict]]:
    """learning/learn of `state` on each kind's materials (mats: {"raw": dir, "min": dir}), sample
    `sample`, cached by content hash of (procedure, materials) and the sample index. Both kinds of
    a sample are learned together (decision 50): if one is missing, both are relearned, back to
    back; a failure of either leaves neither cached."""
    root = paths.RUN / "groups" / "learned"
    root.mkdir(parents=True, exist_ok=True)
    lh = le.tree_hash(state / "learning")
    spots = {}
    for kind, mat in mats.items():
        h = le.tree_hash(state / "learning", mat)
        spots[kind] = (h, root / f"{kind}_{h}_s{sample}", root / f"{kind}_{h}_s{sample}.json")
    if any(_learned_ok(o, i) for _, o, i in spots.values()):
        for _, o, i in spots.values():
            shutil.rmtree(o, ignore_errors=True)
            i.unlink(missing_ok=True)
        order = sorted(mats) if sample % 2 == 0 else sorted(mats, reverse=True)
        infos = {}
        for kind in order:
            h, o, _ = spots[kind]
            infos[kind] = le.run_learn(state / "learning", mats[kind], o, root / f"scratch_{h}_s{sample}_{len(infos)}")
            infos[kind]["t_end"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        bad = {k: ("void" if infos[k].get("void") else "no SKILL.md") for k in infos
               if infos[k].get("void") or not _skill(spots[k][1])}
        if bad:
            for _, o, _i in spots.values():
                shutil.rmtree(o, ignore_errors=True)
            (root / f"failed_s{sample}_{int(time.time())}.json").write_text(json.dumps(infos, indent=1, default=str))
            raise RuntimeError(f"learning sample {sample} failed ({bad}): the group would be G4; nothing cached")
        for kind, (_, _, i) in spots.items():
            i.write_text(json.dumps({**infos[kind], "order": order, "sample": sample}, indent=1))
    res = {}
    for kind, (h, o, i) in spots.items():
        leaks = materials.leak_check(o)  # R4 F11: no E/L human-proof line verbatim
        if leaks:
            raise RuntimeError(f"leak in learned {kind} (sample {sample}): {leaks[:3]}")
        res[kind] = (o, {"dir": str(o), "hash": h, "sample": sample, "learning_hash": lh,
                         "materials": str(mats[kind]), "materials_hash": le.tree_hash(mats[kind]),
                         "skill_chars": len(_skill(o))})
    if {"raw", "min"} <= set(res) and _skill(res["raw"][0]) == _skill(res["min"][0]):
        raise RuntimeError(f"learning sample {sample}: identical skills from raw and min materials")
    return res


def material_tasks(mat: Path) -> list[str]:
    return sorted(p.name for p in mat.iterdir() if p.is_dir()) if mat.exists() else []


def _pick(x, reps: list[int], rep: int):
    """A group's config / out dir for `rep`: one for all reps, or a list (learning samples):
    the i-th rep in `reps` takes element i mod len."""
    return x[reps.index(rep) % len(x)] if isinstance(x, list) else x


def interleave(cfgs: dict, outs: dict, ids: list[str], reps: list[int]) -> list[tuple]:
    """Jobs (config, out, task, rep): task-major (decision 50), the groups of one (task, rep)
    consecutive, order rotated."""
    order, jobs, k = list(cfgs), [], 0
    for t in ids:
        for rep in reps:
            rot = order[k % len(order):] + order[:k % len(order)]
            jobs += [(_pick(cfgs[g], reps, rep), _pick(outs[g], reps, rep), t, rep) for g in rot]
            k += 1
    return jobs


def _prune(pruner: Path, verifier: Path | None, key: str, task_id: str, text: str, d: Path) -> dict:
    """One proof through the frozen pruner (kernel evaluation: vanilla re-check, SMT replay).
    Not se.evaluate(): that computes human baselines of the tasks, and E human proofs are
    never read. Cache in kernel_private, like evaluate() with inputs."""
    return se.eval_task(pruner, key, task_id, text, d, 6, 900, verifier=verifier,
                        cache_root=se.PRIVATE / "superopt_cache")


def post_hoc(res: dict, ep_dir, pruner: Path, verifier: Path | None, out_root: Path) -> dict:
    """Run the frozen pruner on each solved episode's judged final proof (no LLM). ep_dir: the
    group's episode dir, or {rep: dir} (learning samples)."""
    key = se.pruner_key(pruner, verifier)
    out, skipped = {}, {}
    for k, r in sorted(res.items()):
        if le._bad(r) or not r.get("solved"):
            continue
        name = tasks.edir_name(r["task_id"], r["repeat"])
        ed = ep_dir[r["repeat"]] if isinstance(ep_dir, dict) else ep_dir
        cand = sbx.read_regular(ed / name / "final_judged.rs")
        if cand is None:
            skipped[f"{k[0]}__r{k[1]}"] = "final_judged.rs missing or not a regular file"
            continue
        if hashlib.sha256(cand.encode()).hexdigest()[:16] != r.get("candidate_sha"):
            skipped[f"{k[0]}__r{k[1]}"] = "final_judged.rs does not match candidate_sha"
            continue
        d = out_root / name
        d.mkdir(parents=True, exist_ok=True)
        row = _prune(pruner, verifier, key, r["task_id"], cand, d)
        out[f"{k[0]}__r{k[1]}"] = {"before": row.get("input_rlimit"), "after": row.get("rlimit"),
                                   "accepted": row.get("accepted"), "prune_wall_s": row.get("prune_wall_s")}
    pairs = [(v["before"], v["after"]) for v in out.values() if v["before"] and v["after"]]
    return {"per_episode": out, "skipped": skipped, "n": len(pairs),
            "gm_before": gm([b for b, _ in pairs]), "gm_after": gm([a for _, a in pairs]),
            "gm_ratio": gm([a / b for b, a in pairs])}


def posthoc_paired(x: dict, y: dict) -> dict:
    """Post-hoc pruned rlimit, paired over the (task, rep) both groups solved and pruned."""
    ks = sorted(k for k in set(x["per_episode"]) & set(y["per_episode"])
                if x["per_episode"][k]["after"] and y["per_episode"][k]["after"])
    return {"pairs": len(ks), "gm_after_ratio": gm([x["per_episode"][k]["after"] / y["per_episode"][k]["after"]
                                                    for k in ks])}


def gm(xs):
    xs = [x for x in xs if x and x > 0]
    return math.exp(sum(map(math.log, xs)) / len(xs)) if xs else None


def summarize(groups: dict) -> dict:
    """Per-group statistics on the (task, rep) keys usable in every group (paired grid)."""
    allk = set().union(*[set(r) for r in groups.values()]) if groups else set()
    common = sorted(k for k in allk if all(not le._bad(res.get(k)) for res in groups.values()))
    out = {"_grid": {"keys_requested": len(allk), "keys_usable_in_all": len(common),
                     "incomplete": len(common) < len(allk),
                     "unusable_by_group": {g: len(le.incomplete(res)) + len(allk - set(res))
                                           for g, res in groups.items()}}}
    for g, res in groups.items():
        rs = [res[k] for k in common]
        solved = [r for r in rs if r.get("solved")]
        pu = [r.get("proxy_usage") or {} for r in rs]
        out[g] = {"episodes": len(rs), "solved": len(solved),
                  "input_tokens_per_solved": sum(le.tokens(r) for r in rs) / len(solved) if solved else None,
                  "actor_wall_per_solved": sum(r["actor_wall"] for r in rs) / len(solved) if solved else None,
                  "gm_final_rlimit_solved": gm([r.get("final_rlimit") for r in solved]),
                  "output_tokens": sum(p.get("output_tokens", 0) for p in pu),
                  "model_wall_s": round(sum(p.get("model_wall_s", 0.0) for p in pu), 1),
                  "wall_start_range": [min((r.get("wall_start") or 0) for r in rs),
                                       max((r.get("wall_start") or 0) for r in rs)] if rs else None}
    return out


def paired(x: dict, y: dict) -> dict:
    """le.compare on the tasks with at least MIN_REPS (task, rep) keys usable in both groups;
    the other tasks are dropped and listed (decision 50). Refused when no task is left."""
    allk = set(x) | set(y)
    usable: dict[str, int] = {}
    for k in allk:
        if not le._bad(x.get(k)) and not le._bad(y.get(k)):
            usable[k[0]] = usable.get(k[0], 0) + 1
    dropped = sorted({k[0] for k in allk if usable.get(k[0], 0) < MIN_REPS})
    whole = le.compare(x, y)
    c = le.compare({k: v for k, v in x.items() if k[0] not in dropped},
                   {k: v for k, v in y.items() if k[0] not in dropped})
    c.update(dropped_tasks=dropped, n_dropped_tasks=len(dropped),
             before_drop={k: whole[k] for k in ("pairs", "n_tasks", "reps_per_task_min", "incomplete",
                                                "n_incomplete", "incomplete_reasons")})
    if not c["pairs"] or c["reps_per_task_min"] < MIN_REPS:
        return {"refused": f"no task with {MIN_REPS} usable reps in both groups",
                **{k: c[k] for k in ("pairs", "n_tasks", "reps_per_task_min", "reps_per_task_hist", "incomplete",
                                     "n_incomplete", "incomplete_reasons", "dropped_tasks", "n_dropped_tasks",
                                     "before_drop")}}
    return c


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--state", type=Path, required=True)
    ap.add_argument("--tasks", default="E")
    ap.add_argument("--reps", type=int, nargs="+", default=[100, 101])
    ap.add_argument("--model", default="deepseek-v4-pro")
    ap.add_argument("--tag", required=True)
    ap.add_argument("--groups", default="G1,G2,G3,G4")
    ap.add_argument("--g1-config", type=Path, help="seed config dir (G1)")
    ap.add_argument("--cap-usd", type=float, required=True)
    ap.add_argument("--workers", type=int, default=10)
    ap.add_argument("--learn-samples", type=int, default=2,
                    help="learned skills per kind; rep i uses sample i mod K (decision 50)")
    a = ap.parse_args()
    if min(a.reps) < GROUP_REP_MIN or len(set(a.reps)) < MIN_REPS:
        raise SystemExit(f"groups need >= {MIN_REPS} distinct reps, all >= {GROUP_REP_MIN} (the loop uses 0, 1)")
    gs = [g for g in ("G1", "G2", "G3", "G4") if g in a.groups.split(",")]
    if "G1" in gs and a.g1_config is None:
        raise SystemExit("G1 needs --g1-config")
    state = a.state.resolve()
    gdir = paths.RUN / "groups" / a.tag
    gdir.mkdir(parents=True, exist_ok=True)
    pruner, verifier = state / "superopt", state / "verifier"
    ph = se.pruner_key(pruner, verifier)
    mind, rawd = paths.RUN / "materials" / f"min_{ph}", paths.RUN / "materials" / f"raw_{ph}"
    if not mind.exists() or not rawd.exists():
        raise SystemExit("materials for the frozen pruner missing; build them with loop.build_min_materials()")
    if material_tasks(mind) != material_tasks(rawd):
        raise SystemExit("raw and min materials cover different tasks")
    ids = tasks.splits()[a.tasks] if a.tasks in tasks.splits() and a.tasks != "H" else a.tasks.split(",")
    cfgs, learned = {}, {}
    if "G1" in gs:
        cfgs["G1"] = a.g1_config.resolve()
    K = max(1, a.learn_samples)
    if len(a.reps) % K:
        raise SystemExit(f"--learn-samples {K} must divide the number of reps ({len(a.reps)}): every sample "
                         "gets the same number of reps")
    lgs = [(g, kind, mat) for g, kind, mat in (("G2", "raw", rawd), ("G3", "min", mind)) if g in gs]
    if lgs:
        mats = {kind: mat for _, kind, mat in lgs}
        for i in range(K):
            got = learned_for(state, mats, i)
            for g, kind, _ in lgs:
                ld, info = got[kind]
                learned.setdefault(g, []).append(info)
                cfgs.setdefault(g, []).append(le.config_dir(le.compose(state, ld, gdir / f"composed_{g}_s{i}")))
    if len({v["learning_hash"] for vs in learned.values() for v in vs}) > 1:
        raise SystemExit("G2 and G3 skills come from different learning procedures")
    if "G4" in gs:
        cfgs["G4"] = le.config_dir(le.compose(state, None, gdir / "composed_G4"))
    suffix = "" if a.model == "deepseek-v4-pro" else f"__{a.model}"
    edirs = gdir / "episodes"
    outs = {g: ([edirs / f"{g}_{c.name}{suffix}" for c in cfgs[g]] if isinstance(cfgs[g], list)
                else edirs / f"{g}_{cfgs[g].name}{suffix}") for g in cfgs}
    label = f"stage3 {a.tag} {','.join(cfgs)}"
    for g in cfgs:
        cl = cfgs[g] if isinstance(cfgs[g], list) else [cfgs[g]]
        ol = outs[g] if isinstance(outs[g], list) else [outs[g]]
        for i, (c, o) in enumerate(zip(cl, ol)):
            mine = [r for r in a.reps if _pick(outs[g], a.reps, r) == o]
            batch.prepare_out(c, ids, mine, o, budget=BUDGET, model=a.model, effort=EFFORT,
                              label=f"{label} [{g}]" + (f" [sample {i}]" if isinstance(cfgs[g], list) else ""))
    (gdir / "configs.json").write_text(json.dumps({g: ([str(x) for x in c] if isinstance(c, list) else str(c))
                                                   for g, c in cfgs.items()}, indent=1))
    rr = batch.run_jobs(interleave(cfgs, outs, ids, a.reps), edirs, workers=a.workers, budget=BUDGET,
                        model=a.model, effort=EFFORT, label=label, cap_usd=a.cap_usd)
    why = "spend cap" if rr.stopped else "not run"
    gouts = {g: {str(x) for x in (o if isinstance(o, list) else [o])} for g, o in outs.items()}
    res = {g: le.keyed([r for (o, _, _), r in rr.done.items() if o in gouts[g]], ids, a.reps, why)
           for g in cfgs}
    summ = {"tag": a.tag, "model": a.model, "reps": a.reps, "n_tasks": len(ids), "complete": rr.complete,
            "batch_status": rr.status(), "learn_samples": K,
            "rep_sample": {str(r): a.reps.index(r) % K for r in a.reps},
            "configs": {g: ([str(x) for x in c] if isinstance(c, list) else str(c)) for g, c in cfgs.items()},
            "episodes": {g: ([str(x) for x in o] if isinstance(o, list) else str(o)) for g, o in outs.items()},
            "learned": learned, "groups": summarize(res)}
    for x, y in (("G3", "G2"), ("G3", "G4"), ("G2", "G4"), ("G4", "G1"), ("G3", "G1"), ("G2", "G1")):
        if x in res and y in res:
            summ[f"{x}_vs_{y}"] = paired(res[x], res[y])
    if K > 1 and "G2" in res and "G3" in res:
        # descriptive only (one rep per task per sample): does the sign hold within each sample?
        for i in range(K):
            rs = [r for r in a.reps if a.reps.index(r) % K == i]
            sub = lambda d: {k: v for k, v in d.items() if k[1] in rs}  # noqa: E731
            summ[f"G3_vs_G2_sample{i}_descriptive"] = le.compare(sub(res["G3"]), sub(res["G2"]))
    ph_res = {}
    for g in ("G4", "G3", "G2"):
        if g in res:
            epd = {r: _pick(outs[g], a.reps, r) for r in a.reps}
            ph_res[g] = summ[f"{g}_posthoc_pruned"] = post_hoc(res[g], epd, pruner, verifier,
                                                               gdir / "posthoc" / g)
    if "G3" in ph_res and "G2" in ph_res:
        summ["G3_vs_G2_posthoc_pruned"] = posthoc_paired(ph_res["G3"], ph_res["G2"])
    (gdir / f"summary_{a.model}.json").write_text(json.dumps(summ, indent=1, default=str))
    print(json.dumps(summ, indent=1, default=str)[:4000])


if __name__ == "__main__":
    main()
