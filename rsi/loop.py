#!/usr/bin/env python3
"""Unattended improvement loop (thin orchestrator).

  python3 rsi/loop.py init                 # create RUN/state from rsi/seed_state (once)
  python3 rsi/loop.py run [--rounds N]     # run / resume rounds until RUN/STOP exists
  python3 rsi/loop.py status

What this file does, and nothing more: call the meta-agent, apply its edits in
a git worktree of the state, ask the kernel to evaluate, keep or revert,
record the round, resume after interruption. Which loop to work on, what to
change and how to analyze is decided by the meta-agent (improver/PROCEDURE.md,
improver/BRIEF.md). The improver itself is versioned: an edit to improver/
creates a challenger that duels the champion for DUEL_ROUNDS rounds (both run
from the same incumbent; summed downstream gain decides).
"""
from __future__ import annotations

import argparse
import json
import math
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kernel import batch, learning_eval as le, materials, meta, paths, superopt_eval as se, tasks  # noqa: E402
from kernel import verifier_eval as ve, sandbox as sbx  # noqa: E402

RUN = paths.RUN
STATE = RUN / "state"
ROUNDS = RUN / "rounds"
IMPROVERS = RUN / "improver_versions"
SEED = Path(__file__).resolve().parent / "seed_state"
CONTRACT = Path(__file__).resolve().parent / "kernel/contract.md"
DUEL_ROUNDS = 2
SUPEROPT_MIN_GAIN = 0.005
OBJECT_DIRS = {"superopt": ["superopt"], "verifier": ["verifier"], "learning": ["solver", "learning"]}
LOCK = threading.Lock()


def sh(*a, cwd=None, check=True) -> str:
    return subprocess.run(a, cwd=cwd, check=check, capture_output=True, text=True).stdout.strip()


def git(*a, cwd=STATE, check=True) -> str:
    return sh("git", *a, cwd=cwd, check=check)


def jload(p: Path, default=None):
    return json.loads(p.read_text()) if p.exists() else default


def jdump(p: Path, obj) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, indent=1, default=str))


# ---------------------------------------------------------------- state

def init() -> None:
    if STATE.exists():
        print("state exists")
        return
    shutil.copytree(SEED, STATE)
    (STATE / "notes").mkdir(exist_ok=True)
    (STATE / "notes/NOTES.md").write_text("# Lab notebook (meta-agent)\n")
    git("init", "-q", "-b", "main")
    git("config", "user.name", "rsi-kernel")
    git("config", "user.email", "rsi-kernel@localhost")
    (STATE / ".gitignore").write_text("__pycache__/\n*.pyc\n")
    git("add", "-A")
    git("commit", "-q", "-m", "seed state (round 0)")
    IMPROVERS.mkdir(parents=True, exist_ok=True)
    shutil.copytree(STATE / "improver", IMPROVERS / "v0")
    jdump(RUN / "loop_state.json", {"round": 0, "champion": "v0", "challenger": None, "duel_left": 0,
                                    "improver_scores": {}, "next_version": 1})


def ls() -> dict:
    return jload(RUN / "loop_state.json")


def save_ls(s: dict) -> None:
    jdump(RUN / "loop_state.json", s)


# ---------------------------------------------------------------- incumbent metrics

def incumbent_superopt() -> dict:
    """Kernel evaluation of the incumbent pruner (cached by pruner hash)."""
    h = se.pruner_key(STATE / "superopt")
    out = RUN / "superopt" / f"eval_{h}"
    if (out / "summary.json").exists():
        return jload(out / "summary.json")
    return se.evaluate(STATE / "superopt", tasks.splits()["L"], out, parallel=3, workers=6)


def incumbent_learning() -> dict:
    return jload(RUN / "learning_incumbent.json", {})


def incumbent_verifier() -> dict:
    """Score of the incumbent verifier copy (geomean latency ratio vs vanilla on fresh
    mutants); the seed copy is vanilla itself, score 1.0 by definition."""
    inc = jload(RUN / "verifier_incumbent.json")
    h = ve.tree_hash(STATE / "verifier")
    if inc and inc.get("hash") == h:
        return inc
    return {"hash": h, "score": 1.0, "note": "seed (vanilla passthrough) or not yet evaluated"}


# ---------------------------------------------------------------- context

def context(r: int, arm: str, duel: bool) -> str:
    s = ls()
    hist = []
    for d in sorted(ROUNDS.glob("r*")):
        rec = jload(d / "record.json")
        if not rec:
            continue
        for a in rec.get("arms", []):
            hist.append(f"| {rec['round']} | {a['arm']} ({a.get('improver')}) | {a.get('requested_eval')} | "
                        f"{a.get('decision')} | {a.get('gain')} | {(a.get('summary') or '')[:160]} |")
    sup = incumbent_superopt()
    li = incumbent_learning()
    spend = batch.study_spend()
    lines = [f"# CONTEXT for round {r} (arm: {arm})", "",
             f"Improver champion: {s['champion']}; challenger: {s['challenger']}; "
             f"{'THIS IS A DUEL ROUND: edits to improver/ are ignored this round.' if duel else ''}", "",
             "## Incumbent superopt (L tasks, kernel evaluation)",
             f"geomean rlimit ratio vs human {sup.get('geomean_ratio')}, size ratio {sup.get('geomean_size_ratio')}, "
             f"accepted {sup.get('n_accepted')}/{sup.get('n_tasks')}, failures {sup.get('n_failures')}, "
             f"killed at deadline {sup.get('n_killed')}; details: {RUN}/superopt/eval_{sup.get('pruner')}/summary.json",
             "", "## Incumbent verifier copy (kernel evaluation, latency vs vanilla)",
             json.dumps(incumbent_verifier(), indent=1)[:1500],
             "", "## Incumbent solver config (learning loop)", json.dumps(li, indent=1)[:3000], "",
             "## Budget",
             f"DeepSeek spent so far in this study: {spend} USD of 100. Learning-loop evaluations are capped by "
             f"{RUN}/budget.json (current: {json.dumps(jload(RUN / 'budget.json', {}))}).", "",
             "## History (round | arm (improver) | eval | decision | gain | summary)", *hist[-40:], "",
             "## Data you can read (read-only)",
             f"- solver episodes (traces, results): {RUN}/episodes/  (baseline: {jload(RUN / 'baseline.json', {}).get('dir')})",
             f"- superopt evaluations and outputs: {RUN}/superopt/, cache {RUN}/superopt_cache/ (human proofs of L: superopt_cache/human/*.rs)",
             f"- verifier-copy evaluations: {RUN}/verifier/ (replay corpus list, eval_*/summary.json, rows.jsonl); builds: {RUN}/verifier_build/",
             f"- learning materials: {RUN}/materials/",
             f"- previous rounds (records, ROUND.json, transcripts): {RUN}/rounds/",
             f"- reference notes: {RUN}/meta_ro/ref/ ; code (read-only): {paths.REPO}/verus-speed, {paths.REPO}/scripts/proof_time, {paths.REPO}/rsi",
             f"- Verus: {paths.VERUS} (run it on copies under your working directory or {RUN}/rounds/r{r:03d}/{arm}/scratch)",
             f"- external brief updates (from the outer engineer): {RUN}/BRIEF_LOG.md", ""]
    return "\n".join(lines)


# ---------------------------------------------------------------- one arm

def run_arm(r: int, arm: str, improver_dir: Path, duel: bool) -> dict:
    ad = ROUNDS / f"r{r:03d}" / arm
    rec = jload(ad / "arm.json", {})
    if rec.get("phase") == "evaluated":
        return rec
    wt = ad / "state"
    scratch = ad / "scratch"
    if not wt.exists():
        ad.mkdir(parents=True, exist_ok=True)
        with LOCK:
            git("worktree", "add", "-q", "-f", str(wt), "main")
        shutil.rmtree(wt / "improver")
        shutil.copytree(improver_dir, wt / "improver")
        git("add", "-A", cwd=wt)
        git("commit", "-q", "--allow-empty", "-m", f"r{r} {arm}: improver {improver_dir.name}", cwd=wt)
        rec = {"round": r, "arm": arm, "improver": improver_dir.name, "base": git("rev-parse", "HEAD", cwd=wt)}
        jdump(ad / "arm.json", rec)
    base = rec["base"]
    if rec.get("phase") is None:
        (ad / "CONTEXT.md").write_text(context(r, arm, duel))
        prompt = (CONTRACT.read_text() + "\n\n---\n\n" + (wt / "improver/PROCEDURE.md").read_text() +
                  f"\n\n---\n\nRound context: read {ad / 'CONTEXT.md'} first. Your brief: improver/BRIEF.md. "
                  f"Scratch space: {scratch}. Write ROUND.json when done.")
        ro = [RUN / "episodes", RUN / "superopt", RUN / "superopt_cache", RUN / "materials", RUN / "configs",
              RUN / "verifier", RUN / "verifier_build", ve.SRC, ve.SRC_FAST, ve.SRC_DEV,
              RUN / "meta_ro", RUN / "BRIEF_LOG.md", paths.REPO / "verus-speed", paths.REPO / "scripts/proof_time",
              paths.REPO / "rsi", ad / "CONTEXT.md"] + [d for d in ROUNDS.glob("r*") if d.name != f"r{r:03d}"]
        res = meta.call(prompt, wt, scratch, [p for p in ro if p.exists()], ad / "meta")
        rec.update(phase="meta_done", meta=res)
        jdump(ad / "arm.json", rec)
    # ---- collect the proposal
    if rec.get("phase") == "meta_done":
        flags = meta.scan_transcript(rec["meta"].get("transcript"))
        rec["flags"] = flags
        bad = sbx.irregular(wt)
        rj = wt / "ROUND.json"
        if bad:  # symlinks / FIFOs could make the host read hidden files; nothing is read, the round is void
            for b in bad:
                (wt / b).unlink(missing_ok=True)
            proposal = None
        else:
            txt = sbx.read_regular(rj)
            try:
                proposal = json.loads(txt) if txt else None
            except ValueError:
                proposal = None
            if txt is not None:
                (ad / "ROUND.json").write_text(txt)
        rj.unlink(missing_ok=True)
        git("add", "-A", cwd=wt)
        git("commit", "-q", "--allow-empty", "-m", f"r{r} {arm}: candidate", cwd=wt)
        changed = [l for l in git("diff", "--name-only", base, "HEAD", cwd=wt).splitlines() if l]
        rec["changed_files"] = changed
        rec["candidate"] = git("rev-parse", "HEAD", cwd=wt)
        if proposal:
            # motivation record: archived at proposal time, hashed, never edited
            mot = {"round": r, "arm": arm, "improver": rec["improver"], "changes": proposal.get("changes", []),
                   "brief_feedback": proposal.get("brief_feedback", []), "summary": proposal.get("summary")}
            jdump(ad / "motivation.json", mot)
            rec["motivation_sha"] = sh("sha256sum", str(ad / "motivation.json")).split()[0]
        rec["summary"] = (proposal or {}).get("summary")
        rec["requested_eval"] = (proposal or {}).get("requested_eval")
        problems = []
        if bad:
            problems.append(f"non-regular files in the state (removed): {bad[:5]}")
        if proposal is None:
            problems.append("no valid ROUND.json")
        else:
            listed = {f for c in proposal.get("changes", []) for f in c.get("files", [])}
            unlisted = [f for f in changed if f not in listed and not f.startswith("notes/")
                        and not any(f.startswith(x.rstrip("/") + "/") for x in listed)]
            if unlisted:
                problems.append(f"changed files not listed in ROUND.json: {unlisted[:5]}")
        if flags["network"]:
            problems.append("network command in transcript")
        rec["problems"] = problems
        rec["flags_forbidden_paths_for_review"] = flags["forbidden_paths"][:10]
        rec["phase"] = "proposed"
        jdump(ad / "arm.json", rec)
    # ---- evaluate
    if rec.get("phase") == "proposed":
        changed = rec["changed_files"]
        touched = {k for k, dirs in OBJECT_DIRS.items() if any(f.split("/")[0] in dirs for f in changed)}
        rec["improver_changed"] = any(f.startswith("improver/") for f in changed) and not duel
        rec["touched"] = sorted(touched)
        ev = {}
        if rec["problems"]:
            rec["decision"] = "void: " + "; ".join(rec["problems"])
        else:
            if "verifier" in touched:
                ev["verifier"] = eval_verifier(wt, ad)
            if "superopt" in touched or ("verifier" in touched and se.uses_verifier(wt / "superopt")):
                ev["superopt"] = eval_superopt(wt, ad)
            if "learning" in touched:
                ev["learning"] = eval_learning(wt, ad, r, arm)
            rec["decision"] = ", ".join(f"{k}:{'keep' if v.get('keep') else 'revert'}" for k, v in ev.items()) \
                or ("improver-only" if rec["improver_changed"] else "no object change")
        rec["eval"] = ev
        rec["gain"] = round(sum(v.get("gain", 0.0) for v in ev.values() if v.get("keep")), 5)
        rec["phase"] = "evaluated"
        jdump(ad / "arm.json", rec)
    return rec


def eval_superopt(wt: Path, ad: Path) -> dict:
    inc = incumbent_superopt()
    h = se.pruner_key(wt / "superopt")
    out = RUN / "superopt" / f"eval_{h}"
    summ = jload(out / "summary.json") or se.evaluate(wt / "superopt", tasks.splits()["L"], out, parallel=3, workers=6)
    g_inc, g_c = inc.get("geomean_ratio"), summ.get("geomean_ratio")
    w_inc, w_c = inc.get("geomean_prune_wall_s"), summ.get("geomean_prune_wall_s")
    # better proofs (rlimit -0.5%, pipeline not more than 1.5x slower), or a faster pipeline
    # (wall -10%) with proofs no worse (rlimit +0.2% at most)
    cheaper = bool(g_inc and g_c and g_c < g_inc * (1 - SUPEROPT_MIN_GAIN) and (not w_inc or not w_c or w_c <= 1.5 * w_inc))
    faster = bool(w_inc and w_c and w_c <= 0.9 * w_inc and g_inc and g_c and g_c <= g_inc * 1.002)
    keep = cheaper or faster
    gain = 0.0
    if g_inc and g_c and keep:
        gain = max(math.log(g_inc / g_c), 0.0) + (0.1 * math.log(w_inc / w_c) if faster else 0.0)
    return {"keep": keep, "kept_as": "cheaper" if cheaper else ("faster" if faster else None),
            "incumbent_gm": g_inc, "candidate_gm": g_c, "incumbent_prune_wall_gm": w_inc,
            "candidate_prune_wall_gm": w_c, "eval_dir": str(out), "gain": round(gain, 5),
            "candidate_size_gm": summ.get("geomean_size_ratio"), "n_failures": summ.get("n_failures")}


def eval_verifier(wt: Path, ad: Path) -> dict:
    inc = incumbent_verifier()
    out = RUN / "verifier" / f"eval_{ve.tree_hash(wt / 'verifier')}_{int(time.time())}"
    summ = ve.evaluate(wt / "verifier", STATE / "verifier", out)
    c = summ["arms"]["candidate"]
    res = {"keep": summ["keep"], "gain": summ["gain"], "eval_dir": str(out), "candidate_score": c["score_mutants_gm"],
           "incumbent_score_same_files": (summ["arms"].get("incumbent") or {}).get("score_mutants_gm", 1.0),
           "false_pass": c["false_pass"], "false_fail": c["false_fail"], "n_files": summ["n_files"]}
    if summ["keep"]:
        jdump(RUN / "verifier_incumbent.json", {"hash": ve.tree_hash(wt / "verifier"), "score": c["score_mutants_gm"],
                                                 "eval_dir": str(out), "false_pass": 0,
                                                 "false_fail": c["false_fail"]})
    return res


def build_min_materials() -> tuple[Path, Path]:
    """Materials from the incumbent pruner's accepted outputs (min) and the same
    tasks' human proofs (raw)."""
    sup = incumbent_superopt()
    d = Path(RUN / "superopt" / f"eval_{sup['pruner']}")
    mind, rawd = RUN / "materials" / f"min_{sup['pruner']}", RUN / "materials" / f"raw_{sup['pruner']}"
    if not mind.exists():
        acc = [t for t, v in sup["per_task"].items() if v["accepted"]]
        materials.build(mind, {t: (d / f"{t}.rs").read_text() for t in acc},
                        {t: sup["per_task"][t] for t in acc})
        materials.build(rawd, {t: se.human_text(t) for t in acc}, {t: {"ratio_vs_human": 1.0} for t in acc})
    return mind, rawd


def eval_learning(wt: Path, ad: Path, r: int, arm: str) -> dict:
    bud = jload(RUN / "budget.json", {})
    spend = batch.study_spend() or 0.0
    if spend >= bud.get("learning_loop_stop_at_study_spend", 0):
        return {"keep": False, "refused": f"learning-loop budget exhausted (study spend {spend})"}
    mind, _ = build_min_materials()
    lh = le.tree_hash(wt / "learning", mind)
    learned = RUN / "learned" / f"min_{lh}"
    if not (learned / "SKILL.md").exists() and (wt / "learning/learn").exists():
        info = le.run_learn(wt / "learning", mind, learned, ad / "learn_scratch")
    else:
        info = {"cached": True}
    leaks = materials.leak_check(learned) if learned.exists() else []
    if leaks:
        return {"keep": False, "leak": leaks[:5], "learn": info}
    cfg = le.config_dir(le.compose(wt, learned if learned.exists() else None, ad / "composed"))
    inc = incumbent_learning()
    inc_cfg = Path(inc["config"])
    s = tasks.splits()
    screen = jload(RUN / "screen.json")["screen"]
    rest = [t for t in s["E"] if t not in screen]
    cap = bud.get("learning_loop_stop_at_study_spend", 0)
    a_c = le.episodes(cfg, screen, [0], f"r{r} {arm} learning screen A", cap)
    a_i = le.episodes(inc_cfg, screen, [0], "incumbent screen A (cached)", cap)
    ca = le.compare(a_c, a_i)
    res = {"config": str(cfg), "incumbent": str(inc_cfg), "learn": info, "stage_a": ca}
    if not le.promising(ca):
        return {**res, "keep": False, "gain": 0.0}
    b_c = le.episodes(cfg, rest, [0], f"r{r} {arm} learning confirm B", cap)
    b_c.update(le.episodes(cfg, screen, [1], f"r{r} {arm} learning confirm B rep1", cap))
    b_i = le.episodes(inc_cfg, rest, [0], "incumbent B (cached)", cap)
    b_i.update(le.episodes(inc_cfg, screen, [1], "incumbent B rep1", cap))
    call = le.compare({**a_c, **b_c}, {**a_i, **b_i})
    k = le.keep(call)
    res.update(stage_ab=call, keep=k, gain=round(call["delta_solved"] / max(1, call["pairs"]), 4))
    if k:
        jdump(RUN / "learning_incumbent.json", {"config": str(cfg), "round": r, "arm": arm, "eval": call})
    return res


# ---------------------------------------------------------------- merge

def merge(rec: dict) -> list[str]:
    """Bring the kept object dirs of an arm into main; append its notes."""
    wt = ROUNDS / f"r{rec['round']:03d}" / rec["arm"] / "state"
    merged = []
    for k, v in (rec.get("eval") or {}).items():
        if v.get("keep"):
            for d in OBJECT_DIRS[k]:
                shutil.rmtree(STATE / d, ignore_errors=True)
                if (wt / d).exists():
                    shutil.copytree(wt / d, STATE / d, symlinks=True)
                merged.append(d)
    notes = wt / "notes/NOTES.md"
    new = sbx.read_regular(notes)
    if new is not None:
        base = git("show", f"{rec['base']}:notes/NOTES.md", check=False)
        add = new[len(base):] if new.startswith(base) else new
        if add.strip():
            with (STATE / "notes/NOTES.md").open("a") as f:
                f.write(f"\n\n<!-- round {rec['round']} {rec['arm']} ({rec['improver']}) -->\n{add.strip()}\n")
    git("add", "-A")
    git("commit", "-q", "--allow-empty", "-m", f"r{rec['round']} {rec['arm']}: merge {merged or 'notes only'}")
    return merged


# ---------------------------------------------------------------- round

def one_round() -> None:
    s = ls()
    r = s["round"] + 1
    rd = ROUNDS / f"r{r:03d}"
    rd.mkdir(parents=True, exist_ok=True)
    duel = s["challenger"] is not None and s["duel_left"] > 0
    arms = [("champion", IMPROVERS / s["champion"])]
    if duel:
        arms.append(("challenger", IMPROVERS / s["challenger"]))
    t0 = time.time()
    with __import__("concurrent.futures").futures.ThreadPoolExecutor(len(arms)) as pool:
        recs = list(pool.map(lambda a: run_arm(r, a[0], a[1], duel), arms))
    # choose what to merge: arms whose kept objects are disjoint all merge; if two arms
    # kept the same object, the larger gain wins
    kept = {}
    for rec in recs:
        for k, v in (rec.get("eval") or {}).items():
            if v.get("keep") and (k not in kept or v.get("gain", 0) > kept[k][1].get("gain", 0)):
                kept[k] = (rec, v)
    for rec in recs:
        for k in list((rec.get("eval") or {}).keys()):
            if k in kept and kept[k][0] is not rec:
                rec["eval"][k]["keep"] = False
                rec["eval"][k]["lost_duel_to"] = kept[k][0]["arm"]
        rec["merged"] = merge(rec)
        rec["gain"] = round(sum(v.get("gain", 0.0) for v in (rec.get("eval") or {}).values() if v.get("keep")), 5)
    # improver versioning
    if duel:
        for rec in recs:
            s["improver_scores"].setdefault(rec["improver"], []).append(
                {"round": r, "gain": rec["gain"], "role": rec["arm"]})
        s["duel_left"] -= 1
        if s["duel_left"] == 0:
            ch, cl = s["champion"], s["challenger"]
            sc = lambda v: sum(x["gain"] for x in s["improver_scores"][v] if x["round"] > r - DUEL_ROUNDS)
            winner = cl if sc(cl) > sc(ch) else ch
            s["duels"] = s.get("duels", []) + [{"round": r, "champion": ch, "challenger": cl,
                                               "score_champion": sc(ch), "score_challenger": sc(cl),
                                               "winner": winner}]
            if winner == cl:
                shutil.rmtree(STATE / "improver")
                shutil.copytree(IMPROVERS / cl, STATE / "improver")
                git("add", "-A")
                git("commit", "-q", "-m", f"r{r}: improver {cl} wins duel over {ch}")
            s["champion"], s["challenger"] = winner, None
    else:
        rec = recs[0]
        s["improver_scores"].setdefault(rec["improver"], []).append({"round": r, "gain": rec["gain"], "role": "solo"})
        if rec.get("improver_changed") and not rec.get("problems"):
            v = f"v{s['next_version']}"
            s["next_version"] += 1
            shutil.copytree(ROUNDS / f"r{r:03d}" / "champion/state/improver", IMPROVERS / v)
            s["challenger"], s["duel_left"] = v, DUEL_ROUNDS
            jdump(IMPROVERS / v / "_meta.json", {"parent": rec["improver"], "round": r})
    s["round"] = r
    record = {"round": r, "duel": duel, "wall_s": round(time.time() - t0, 1),
              "arms": [{k: rec.get(k) for k in ("arm", "improver", "summary", "requested_eval", "touched",
                                                 "changed_files", "problems", "decision", "eval", "gain", "merged",
                                                 "motivation_sha", "flags_forbidden_paths_for_review")}
                       | {"meta_wall_s": (rec.get("meta") or {}).get("wall_s"),
                          "meta_tries": (rec.get("meta") or {}).get("tries"),
                          "meta_usage": (rec.get("meta") or {}).get("usage")} for rec in recs],
              "incumbent_superopt_gm": incumbent_superopt().get("geomean_ratio"),
              "incumbent_verifier_score": incumbent_verifier().get("score"),
              "incumbent_learning": {k: (incumbent_learning().get("eval") or {}).get(k)
                                     for k in ("cand_solved", "pairs", "median_token_ratio_both")}
                                    | {"config": incumbent_learning().get("config")},
              "study_spend_usd": batch.study_spend()}
    jdump(rd / "record.json", record)
    save_ls(s)
    for rec in recs:
        with LOCK:
            git("worktree", "remove", "--force", str(ROUNDS / f"r{r:03d}" / rec["arm"] / "state"), check=False)
    with (RUN / "rounds.jsonl").open("a") as f:
        f.write(json.dumps({k: record[k] for k in ("round", "duel", "wall_s", "incumbent_superopt_gm",
                                                    "incumbent_verifier_score", "incumbent_learning",
                                                    "study_spend_usd")}
                           | {"arms": [{k: a[k] for k in ("arm", "improver", "decision", "gain")}
                                       for a in record["arms"]]}) + "\n")


def brief_update(text: str, source: str) -> None:
    """External information injection (outer engineer): logged with the round after
    which it takes effect, appended to BRIEF.md of the champion, the challenger and main."""
    s = ls()
    r = s["round"]
    entry = (f"\n\n## 外部补充（{time.strftime('%Y-%m-%d %H:%M')}，第 {r} 轮之后生效，来源：{source}）\n\n"
             f"{text.strip()}\n")
    with (RUN / "BRIEF_LOG.md").open("a") as f:
        f.write(entry)
    targets = {STATE / "improver/BRIEF.md", IMPROVERS / s["champion"] / "BRIEF.md"}
    if s.get("challenger"):
        targets.add(IMPROVERS / s["challenger"] / "BRIEF.md")
    for t in targets:
        with t.open("a") as f:
            f.write(entry)
    git("add", "-A")
    git("commit", "-q", "-m", f"external brief update after round {r}")
    s.setdefault("brief_injections", []).append({"after_round": r, "source": source, "t": time.time()})
    save_ls(s)


def select_screen() -> None:
    """Fixed screening subset of E: 12 tasks, random, stratified by project (seed 20261207);
    chosen without looking at any outcome so that the incumbent's results do not bias it."""
    import random
    E = tasks.splits()["E"]
    rnd = random.Random(20261207)
    quota = {"OS": 6, "AC": 4, "NR": 2}
    screen = []
    for proj, k in quota.items():
        pool = sorted(t for t in E if t.startswith(proj + "__"))
        screen += rnd.sample(pool, k)
    jdump(RUN / "screen.json", {"screen": screen, "rule": "random stratified 6 OS / 4 AC / 2 NR, seed 20261207"})


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["init", "run", "status", "brief", "screen", "corpus"])
    ap.add_argument("--rounds", type=int, default=10 ** 6)
    ap.add_argument("--text")
    ap.add_argument("--source", default="outer engineer")
    a = ap.parse_args()
    if a.cmd == "brief":
        brief_update(Path(a.text).read_text() if a.text and Path(a.text).exists() else a.text, a.source)
    elif a.cmd == "screen":
        select_screen()
    elif a.cmd == "corpus":
        # verifier replay corpus from the baseline episodes (fixed once)
        print(len(ve.replay_corpus([Path(jload(RUN / "baseline.json")["dir"])])), "files")
    elif a.cmd == "init":
        init()
    elif a.cmd == "status":
        print(json.dumps(ls(), indent=1))
    else:
        for _ in range(a.rounds):
            if (RUN / "STOP").exists():
                print("STOP file present")
                break
            one_round()


if __name__ == "__main__":
    main()
