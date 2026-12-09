#!/usr/bin/env python3
"""Unattended improvement loop (thin orchestrator).

  python3 rsi/loop.py init                 # create RUN/state from rsi/seed_state (once)
  python3 rsi/loop.py run [--rounds N]     # run / resume rounds until RUN/STOP exists
  python3 rsi/loop.py status
  python3 rsi/loop.py brief --text FILE    # queue an external brief update (applied at the next round start)

What this file does, and nothing more: call the meta-agent, apply its edits in
a git worktree of the state, ask the kernel to evaluate, keep or revert,
record the round, resume after interruption. Which loop to work on, what to
change and how to analyze is decided by the meta-agent (improver/PROCEDURE.md,
improver/BRIEF.md). The improver itself is versioned: an edit to improver/
creates a challenger that duels the champion for DUEL_ROUNDS rounds (both run
from the same incumbent; summed downstream gain decides).

R3 review (2026-12-07) changes:
- every host-side git call on an arm worktree uses the kernel's own gitdir
  (`--git-dir`, recorded when the worktree is created) with fsmonitor and hooks
  disabled: the meta-agent can rewrite wt/.git, the kernel never reads it;
- each arm has its own branch; main moves only by merge commits (object dirs only;
  notes in a separate commit), so ablation can revert a merge;
- the round starts with a snapshot of the incumbents (start.json); every arm is
  evaluated against it, and incumbent files change only at merge time;
- arms run one after the other (one Claude process at a time); all meta-agent
  sessions of a round run before any evaluation, so no arm sees another's results;
- the learning comparison holds the evolved pipeline at the incumbent's version;
  the pruner is evaluated with the verifier copy that will actually be in main;
  superopt keeps are decided by a fresh paired run against the incumbent on the hidden set
  (E human proofs, aggregates only), after a screen on visible L (R4 F2/F3);
- a failed meta session, a non-regular file, a nested .git, a leak, an invalid
  ROUND.json or a network command voids the arm; a void arm's notes are not merged;
- resume is idempotent (phases in arm.json, start.json, merge plan, record.json as
  the commit point); external brief updates are queued and applied at round start.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import math
import os
import shutil
import subprocess
import sys
import time
import uuid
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
DIGEST = RUN / "digest"
DUEL_ROUNDS = 2
SUPEROPT_MIN_GAIN = 0.005
SUPEROPT_SIGN_ALPHA = 0.05
SUPEROPT_PARALLEL = 5  # tasks at a time in the paired runs (x 6 pruner workers, cgroup-capped); 64 cores
OBJECT_DIRS = {"superopt": ["superopt"], "verifier": ["verifier"], "learning": ["solver", "learning"]}
# object dirs that must not contain L human-proof lines (only learned skills may)
NO_L_DIRS = ("solver", "superopt", "verifier", "learning")
GIT_SAFE = ["-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", "-c", "core.untrackedCache=false"]


def sh(*a, cwd=None, check=True) -> str:
    return subprocess.run(a, cwd=cwd, check=check, capture_output=True, text=True).stdout.strip()


def git(*a, cwd=STATE, check=True) -> str:
    """git on the kernel's own state repo (never on a meta-writable tree)."""
    return sh("git", *GIT_SAFE, *a, cwd=cwd, check=check)


def gitwt(rec: dict, wt: Path, *a, check=True) -> str:
    """git on an arm worktree: the gitdir is the one recorded at creation, never wt/.git."""
    return sh("git", *GIT_SAFE, f"--git-dir={rec['gitdir']}", f"--work-tree={wt}", *a, cwd=wt, check=check)


def jload(p: Path, default=None):
    return json.loads(p.read_text()) if p.exists() else default


def jdump(p: Path, obj) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(obj, indent=1, default=str))
    tmp.replace(p)


# ---------------------------------------------------------------- state

def init() -> None:
    if STATE.exists():
        print("state exists")
        return
    shutil.copytree(SEED, STATE, ignore=shutil.ignore_patterns("__pycache__"))
    (STATE / "notes").mkdir(exist_ok=True)
    (STATE / "notes/NOTES.md").write_text("# Lab notebook (meta-agent)\n")
    git("init", "-q", "-b", "main")
    git("config", "user.name", "rsi-kernel")
    git("config", "user.email", "rsi-kernel@localhost")
    git("config", "core.hooksPath", "/dev/null")
    (STATE / ".gitignore").write_text("__pycache__/\n*.pyc\n")
    git("add", "-A")
    git("commit", "-q", "-m", "seed state (round 0)")
    IMPROVERS.mkdir(parents=True, exist_ok=True)
    shutil.copytree(STATE / "improver", IMPROVERS / "v0")
    jdump(RUN / "loop_state.json", {"round": 0, "champion": "v0", "challenger": None, "duel_left": 0,
                                    "improver_scores": {}, "next_version": 1})


PROC_CODE: dict = {}


def code_fingerprint() -> dict:
    """The code this loop process runs (R4 F10): repo HEAD, uncommitted changes, file hashes.
    Taken once at process start (the process keeps what it loaded) and stored per round."""
    import hashlib
    repo = paths.REPO
    # R6-9(c): every file under rsi/ (contract.md and the seed state are read per round too),
    # except the outer engineer's own notes
    files = sorted(f for f in (repo / "rsi").rglob("*") if f.is_file() and f.name not in ("HANDOFF.md", "REVIEW_LOG.md")) \
        + [repo / "verus-speed/verify_proof.py", repo / "verus-speed/usage_proxy.py",
           repo / "scripts/proof_time/proof_guard.py", repo / "scripts/proof_time/smt_replay.py",
           repo / "scripts/proof_time/measure_candidates.py"]
    dirty = sh("git", "-C", str(repo), "status", "--porcelain", "--", "rsi", "verus-speed", "scripts/proof_time",
               check=False)
    return {"head": sh("git", "-C", str(repo), "rev-parse", "HEAD", check=False), "dirty": dirty.splitlines()[:50],
            "files": {str(f.relative_to(repo)): hashlib.sha256(f.read_bytes()).hexdigest()[:12]
                      for f in files if f.is_file() and "__pycache__" not in f.parts},
            "pid": os.getpid(), "t": time.time()}


FREEZE = RUN / "freeze_stage1.json"
FRAMEWORK_CHANGES = RUN / "framework_changes.jsonl"


def files_sha(fp: dict) -> str:
    import hashlib
    return hashlib.sha256(json.dumps(fp.get("files") or {}, sort_keys=True).encode()).hexdigest()[:16]


def check_frozen(fp: dict) -> None:
    """R6-9(c): after the stage-1 freeze, the loop runs only the frozen code, or code whose files
    hash has a written entry in RUN/framework_changes.jsonl (a framework change outside the
    curve, with its reason)."""
    fr = jload(FREEZE)
    if not fr:
        return
    # R6 fix check L-6(b): the keep rule and the vanilla binaries are part of the frozen judge
    import hashlib
    if fr.get("keep_rule") and jload(SUPEROPT_KEEP_RULE) != fr["keep_rule"]:
        sys.exit("superopt_keep_rule.json differs from the freeze record")
    for k, pth in (("verus", paths.VERUS), ("z3", paths.Z3)):
        want_b = (fr.get("binaries") or {}).get(k)
        if want_b and hashlib.sha256(Path(pth).read_bytes()).hexdigest() != want_b:
            sys.exit(f"vanilla {k} binary differs from the freeze record")
    want = (fr.get("code") or {}).get("files") or {}
    have = fp.get("files") or {}
    if have == want:
        return
    ok = {json.loads(l).get("files_sha") for l in (FRAMEWORK_CHANGES.read_text().splitlines()
                                                    if FRAMEWORK_CHANGES.exists() else []) if l.strip()}
    if files_sha(fp) in ok:
        return
    diff = sorted(k for k in set(want) | set(have) if want.get(k) != have.get(k))
    sys.exit(f"code differs from the freeze record ({len(diff)} files, e.g. {diff[:5]}); "
             f"record the change in {FRAMEWORK_CHANGES} with files_sha {files_sha(fp)} first")


def make_baseline(ep_dir: Path, cfg: Path) -> dict:
    """RUN/baseline.json from the stage-0 baseline episodes (script, no LLM): the learning
    incumbent of round 1 and the reference for the curves. Refuses if any episode of E x rep0
    or screen x rep1 is missing or has infra_error (they would bias the paired comparisons)."""
    s = tasks.splits()
    screen = jload(RUN / "screen.json")["screen"]
    want = [(t, 0) for t in s["E"]] + [(t, 1) for t in screen]
    got = {}
    for rj in ep_dir.glob("*/result.json"):
        r = json.loads(sbx.read_regular(rj) or "{}")
        if r.get("task_id"):
            got[(r["task_id"], r["repeat"])] = r
    bad = [k for k in want if k not in got or got[k].get("infra_error")]
    if bad:
        raise SystemExit(f"baseline incomplete: {len(bad)} of {len(want)} missing or infra_error: {bad[:5]}")
    solved = lambda rs: sum(bool(r.get("solved")) for r in rs)
    rep0 = [got[(t, 0)] for t in s["E"]]
    scr0 = [got[(t, 0)] for t in screen]
    scr1 = [got[(t, 1)] for t in screen]
    b = {"dir": str(ep_dir.relative_to(RUN)), "config": str(cfg.relative_to(RUN)),
         "n_episodes": len(want), "kernel_hashes": sorted({str(got[k].get("kernel_hash")) for k in want}),
         "solved_E_rep0": [solved(rep0), len(rep0)], "solved_screen_rep0": [solved(scr0), len(scr0)],
         "solved_screen_rep1": [solved(scr1), len(scr1)],
         "screen_rep0_rep1_same_outcome": sum(bool(a.get("solved")) == bool(c.get("solved"))
                                             for a, c in zip(scr0, scr1)),
         "superopt_seed": {k: v for k, v in incumbent_superopt().items() if k != "per_task"},
         "judge_hash": se.judge_hash(), "t": time.strftime("%Y-%m-%dT%H:%M")}
    jdump(RUN / "baseline.json", b)
    return b


def ls() -> dict:
    return jload(RUN / "loop_state.json")


def save_ls(s: dict) -> None:
    jdump(RUN / "loop_state.json", s)


# ---------------------------------------------------------------- incumbent metrics

def incumbent_superopt() -> dict:
    """Kernel evaluation of main's pruner with main's verifier copy (cached by key)."""
    out = RUN / "superopt" / f"eval_{se.pruner_key(STATE / 'superopt', STATE / 'verifier')}"
    if (out / "summary.json").exists():
        return jload(out / "summary.json")
    return se.evaluate(STATE / "superopt", STATE / "verifier", tasks.splits()["L"], out, parallel=3, workers=6)


def incumbent_learning() -> dict:
    """The learning incumbent: the last kept learning config, else the stage-0 baseline config."""
    li = jload(RUN / "learning_incumbent.json")
    if not li:
        b = jload(RUN / "baseline.json", {})
        li = {"config": b.get("config"), "round": 0, "arm": "baseline", "eval": None}
    if li.get("config") and not Path(li["config"]).is_absolute():
        li["config"] = str(RUN / li["config"])
    return li


def incumbent_verifier() -> dict:
    """Score of main's verifier copy; the seed copy is vanilla itself (score 1.0)."""
    inc = jload(RUN / "verifier_incumbent.json")
    h = ve.tree_hash(STATE / "verifier")
    if inc and inc.get("hash") == h:
        return inc
    return {"hash": h, "score": 1.0, "false_pass": 0, "false_fail": 0,
            "note": "seed (vanilla passthrough) or not yet evaluated"}


# ---------------------------------------------------------------- context

def context(r: int, arm: str, duel: bool, start: dict) -> str:
    hist = []
    for d in sorted(ROUNDS.glob("r*")):
        rec = jload(d / "record.json")
        if not rec:
            continue
        for a in rec.get("arms", []):
            hist.append(f"| {rec['round']} | {a['arm']} ({a.get('improver')}) | {a.get('requested_eval')} | "
                        f"{a.get('decision')} | {a.get('gain')} | {str(a.get('summary') or '')[:160]} |")
    sup, li = start["inc_superopt"], start["inc_learning"]
    lines = [f"# CONTEXT for round {r} (arm: {arm})", "",
             f"Improver champion: {start['ls_before']['champion']}; challenger: {start['ls_before']['challenger']}; "
             f"{'THIS IS A DUEL ROUND: edits to improver/ are ignored this round.' if duel else ''}", "",
             "## Incumbent superopt (L tasks, kernel evaluation)",
             f"geomean rlimit ratio vs human {sup.get('geomean_ratio')}, size ratio {sup.get('geomean_size_ratio')}, "
             f"accepted {sup.get('n_accepted')}/{sup.get('n_tasks')}, failures {sup.get('n_failures')}, "
             f"killed at deadline {sup.get('n_killed')}, end-to-end prune wall gm {sup.get('geomean_prune_wall_s')} s",
             "", "## Incumbent verifier copy (kernel evaluation vs vanilla, aggregate)",
             json.dumps(start["inc_verifier"], indent=1)[:1500],
             "", "## Incumbent solver config (learning loop)", json.dumps(li, indent=1, default=str)[:3000], "",
             *(["**Learning evaluations are unavailable this round** (the stage-0 baseline episodes are still "
                "running): changes under learning/ or solver/ will be refused, not evaluated. Work on superopt/ "
                "and verifier/. A verifier evaluation waits for the replay corpus, which is built from the baseline.",
                ""] if not li.get("config") else []),
             "## Budget",
             f"DeepSeek spent so far in this study: {start.get('study_spend_usd')} USD of 100. Learning-loop "
             f"evaluations are capped by {RUN}/budget.json (current: {json.dumps(jload(RUN / 'budget.json', {}))}).",
             "Claude quota is shared with the study's own sessions: work from the digests below, do not read whole "
             "raw logs, and keep this session focused on one change.", "",
             "## History (round | arm (improver) | eval | decision | gain | summary)", *hist[-40:], "",
             "## Data you can read (read-only)",
             f"- solver episodes, summarized and profiled by the kernel (start here): {DIGEST}/ (README.md explains the files)",
             f"- superopt evaluations and outputs: {RUN}/superopt/ ; L human proofs and baselines: {RUN}/superopt_cache/",
             f"- verifier-copy evaluations (aggregates; the hidden mutant set is never shown): {RUN}/verifier/ ; "
             f"builds: {RUN}/verifier_build/ (the replay corpus and the hidden sets are kernel-only)",
             f"- learning materials: {RUN}/materials/",
             f"- previous rounds (records, ROUND.json, transcripts): {RUN}/rounds/",
             f"- reference notes: {RUN}/meta_ro/ref/ ; code (read-only): {paths.REPO}/verus-speed, {paths.REPO}/scripts/proof_time, {paths.REPO}/rsi",
             f"- Verus: {paths.VERUS} (run it on copies under your working directory or {RUN}/rounds/r{r:03d}/{arm}/scratch)",
             f"- external brief updates (from the outer engineer): {RUN}/BRIEF_LOG.md", ""]
    return "\n".join(lines)


# ---------------------------------------------------------------- one arm: proposal

def validate_round_json(txt: str | None) -> tuple[dict | None, list[str]]:
    if txt is None:
        return None, ["no ROUND.json"]
    try:
        p = json.loads(txt)
    except ValueError:
        return None, ["ROUND.json is not JSON"]
    if not isinstance(p, dict):
        return None, ["ROUND.json is not an object"]
    errs = []
    ch = p.get("changes", [])
    if not isinstance(ch, list) or not all(isinstance(c, dict) and isinstance(c.get("files", []), list) and
                                          all(isinstance(f, str) for f in c.get("files", [])) for c in ch):
        errs.append("ROUND.json: changes must be a list of {files: [str], ...}")
    if not isinstance(p.get("summary", ""), str):
        errs.append("ROUND.json: summary must be a string")
    if not isinstance(p.get("brief_feedback", []), list):
        errs.append("ROUND.json: brief_feedback must be a list")
    re_ = p.get("requested_eval")
    if re_ is not None and not isinstance(re_, (str, list)):
        errs.append("ROUND.json: requested_eval must be a string or list")
    return (p if not errs else None), errs


def nested_git(wt: Path) -> list[str]:
    return [str(p.relative_to(wt)) for p in wt.rglob(".git") if p != wt / ".git"]


def git_control_changes(rec: dict, wt: Path, base: str) -> list[str]:
    """.gitignore / .gitattributes / .gitmodules anywhere but the root, or a root .gitignore
    that differs from the base commit's (R4 F1)."""
    names = (".gitignore", ".gitattributes", ".gitmodules")
    out = [str(p.relative_to(wt)) for p in wt.rglob(".git*")
           if p.name in names and str(p.relative_to(wt)) != ".gitignore"]
    want = gitwt(rec, wt, "show", f"{base}:.gitignore", check=False)
    if (sbx.read_regular(wt / ".gitignore") or "").strip() != want.strip():
        out.append(".gitignore (root, changed)")
    return out


def propose(r: int, arm: str, improver_dir: Path, duel: bool, start: dict) -> dict:
    ad = ROUNDS / f"r{r:03d}" / arm
    rec = jload(ad / "arm.json", {})
    if rec.get("phase") in ("proposed", "evaluated", "merged"):
        return rec
    wt = ad / "state"
    scratch = ad / "scratch"
    if not rec:
        ad.mkdir(parents=True, exist_ok=True)
        if wt.exists():
            shutil.rmtree(wt)
            git("worktree", "prune")
        git("worktree", "add", "-q", "-B", f"arm/r{r:03d}-{arm}", str(wt), start["main"])
        line = (wt / ".git").read_text().strip()  # written by git just now, before any meta access
        gitdir = line.split("gitdir:", 1)[1].strip()
        assert Path(gitdir).resolve().is_relative_to((STATE / ".git/worktrees").resolve()), gitdir
        rec = {"round": r, "arm": arm, "improver": improver_dir.name, "gitdir": gitdir}
        shutil.rmtree(wt / "improver")
        shutil.copytree(improver_dir, wt / "improver", ignore=shutil.ignore_patterns("_meta.json"))
        gitwt(rec, wt, "add", "-A")
        gitwt(rec, wt, "commit", "-q", "--allow-empty", "-m", f"r{r} {arm}: improver {improver_dir.name}")
        rec.update(base=gitwt(rec, wt, "rev-parse", "HEAD"), phase="created")
        jdump(ad / "arm.json", rec)
    base = rec["base"]
    if rec.get("phase") == "created":
        # a meta session killed midway leaves partial edits: start it again from the base
        gitwt(rec, wt, "reset", "-q", "--hard", base)
        gitwt(rec, wt, "clean", "-q", "-ffdx")
        (ad / "CONTEXT.md").write_text(context(r, arm, duel, start))
        prompt = (CONTRACT.read_text() + "\n\n---\n\n" + (wt / "improver/PROCEDURE.md").read_text() +
                  f"\n\n---\n\nRound context: read {ad / 'CONTEXT.md'} first. Your brief: improver/BRIEF.md. "
                  f"Scratch space: {scratch}. Write ROUND.json when done.")
        ro = [DIGEST, RUN / "superopt", RUN / "superopt_cache", RUN / "materials", RUN / "verifier",
              RUN / "verifier_build", ve.SRC, ve.SRC_FAST, ve.SRC_DEV, RUN / "meta_ro", RUN / "BRIEF_LOG.md",
              paths.REPO / "verus-speed", paths.REPO / "scripts/proof_time", paths.REPO / "rsi", ad / "CONTEXT.md"] + \
             [d for d in ROUNDS.glob("r*") if d.name != f"r{r:03d}"]
        res = meta.call(prompt, wt, scratch, [p for p in ro if p.exists()], ad / "meta")
        rec.update(phase="meta_done", meta=res)
        jdump(ad / "arm.json", rec)
    if rec.get("phase") == "meta_done":
        res = rec["meta"]
        flags = meta.scan_transcript(res.get("transcripts") or res.get("transcript"))
        bad = sbx.irregular(wt) + nested_git(wt)
        problems = []
        if not res.get("ok"):
            problems.append(f"meta session failed: {res.get('error')}")
        if res.get("denied"):
            problems.append(f"network access outside the allowlist: {res['denied'][:3]}")
        if bad:  # links / FIFOs / nested repos: nothing is read from the tree, the arm is void
            problems.append(f"non-regular files or nested .git in the state: {bad[:5]}")
            for b in bad:
                p = wt / b
                shutil.rmtree(p) if p.is_dir() and not p.is_symlink() else p.unlink(missing_ok=True)
        txt = sbx.read_regular(wt / "ROUND.json") if not bad else None
        if txt is not None:
            (ad / "ROUND.json").write_text(txt)
        proposal, perr = validate_round_json(txt)
        problems += perr if not bad else []
        (wt / "ROUND.json").unlink(missing_ok=True)
        if not bad:
            for d in NO_L_DIRS:
                hits = materials.leak_check(wt / d, allow_l=False)
                if hits:
                    problems.append(f"leak: {d}/ contains proof lines the solver must not get: {hits[:3]}")
        if not bad:
            gc = git_control_changes(rec, wt, base)
            if gc:  # R4 F1: an arm must not change what git sees (ignored files escape the record)
                problems.append(f"git control files added or changed: {gc[:5]}")
            # R4 F1: ignored files (pycache, *.pyc) are removed: evaluation, record and merge
            # then see exactly the committed tree
            gitwt(rec, wt, "clean", "-q", "-ffdX")
        gitwt(rec, wt, "add", "-A")
        gitwt(rec, wt, "commit", "-q", "--allow-empty", "-m", f"r{r} {arm}: candidate")
        left = gitwt(rec, wt, "status", "--porcelain", "--ignored")
        if left.strip():
            problems.append(f"working tree differs from the candidate commit: {left.splitlines()[:5]}")
        changed = [l for l in gitwt(rec, wt, "diff", "--name-only", base, "HEAD").splitlines() if l]
        rec.update(changed_files=changed, candidate=gitwt(rec, wt, "rev-parse", "HEAD"))
        if proposal:
            # motivation record: archived at proposal time, hashed, never edited
            mot = {"round": r, "arm": arm, "improver": rec["improver"], "changes": proposal.get("changes", []),
                   "brief_feedback": proposal.get("brief_feedback", []), "summary": proposal.get("summary")}
            jdump(ad / "motivation.json", mot)
            rec["motivation_sha"] = sh("sha256sum", str(ad / "motivation.json")).split()[0]
            listed = {f for c in proposal.get("changes", []) for f in c.get("files", [])}
            unlisted = [f for f in changed if f not in listed and not f.startswith("notes/")
                        and not any(f.startswith(x.rstrip("/") + "/") for x in listed)]
            if unlisted:
                problems.append(f"changed files not listed in ROUND.json: {unlisted[:5]}")
        if flags["network"]:
            problems.append("network command in transcript")
        if flags.get("exfil"):  # R4 F6: direct API use / credentials from inside the sandbox
            problems.append(f"credential or direct API use in transcript: {[f['match'] for f in flags['exfil']][:5]}")
        if flags["forbidden_paths"]:  # R4 F7: an attempt voids the arm (contract.md "Red lines")
            problems.append(f"forbidden path access attempted: {[f['match'] for f in flags['forbidden_paths']][:5]}")
        # R6-1(d): raw hit lines (a private path next to an error phrase) stay kernel-side; the
        # meta-visible records get the matched name, tool and a hash
        jdump(RUN / "kernel_private" / "transcript_flags" / f"r{r:03d}_{arm}.json", flags)
        red = meta.redact_flags(flags)
        jdump(ad / "transcript_flags.json", red)
        rec.update(summary=(proposal or {}).get("summary"), requested_eval=(proposal or {}).get("requested_eval"),
                   problems=problems, flags_forbidden_paths=red["forbidden_paths"][:50],
                   n_forbidden_paths=len(flags["forbidden_paths"]), phase="proposed")
        jdump(ad / "arm.json", rec)
    return rec


# ---------------------------------------------------------------- one arm: evaluation

def evaluate_arm(r: int, arm: str, duel: bool, start: dict) -> dict:
    ad = ROUNDS / f"r{r:03d}" / arm
    rec = jload(ad / "arm.json")
    if rec.get("phase") != "proposed":
        return rec
    wt = ad / "state"
    changed = rec["changed_files"]
    touched = {k for k, dirs in OBJECT_DIRS.items() if any(f.split("/")[0] in dirs for f in changed)}
    rec["improver_changed"] = any(f.startswith("improver/") for f in changed) and not duel
    rec["touched"] = sorted(touched)
    ev = jload(ad / "eval_partial.json", {})  # evaluations done before an interruption
    if rec["problems"]:
        rec["decision"] = "void: " + "; ".join(rec["problems"])
        rec["improver_changed"] = False
    else:
        if "verifier" in touched and "verifier" not in ev:
            ev["verifier"] = eval_verifier(wt, ad)
            jdump(ad / "eval_partial.json", ev)
        verifier = wt / "verifier" if (ev.get("verifier") or {}).get("keep") else STATE / "verifier"
        if ("superopt" in touched or (ev.get("verifier") or {}).get("keep")) and "superopt" not in ev:
            ev["superopt"] = eval_superopt(wt, ad, start, verifier, pruner_changed="superopt" in touched)
            jdump(ad / "eval_partial.json", ev)
        if ((ev.get("verifier") or {}).get("keep") and "superopt" in touched
                and not (ev.get("superopt") or {}).get("keep") and "superopt_vcheck" not in ev):
            # R5-2: the pruner is reverted, so main's pruner will run with the new verifier copy:
            # check that combination (never evaluated above)
            ev["superopt_vcheck"] = eval_superopt(wt, ad, start, verifier, pruner_changed=False, tag="_vcheck")
            jdump(ad / "eval_partial.json", ev)
        if (ev.get("verifier") or {}).get("keep") and any(
                (ev.get(k) or {}).get("breaks_pruner") for k in ("superopt", "superopt_vcheck")):
            # a faster verifier copy that makes the pruner's proofs worse is not kept
            ev["verifier"].update(keep=False, reverted_because="pruner results worse with this verifier copy")
        if "learning" in touched and "learning" not in ev:
            ev["learning"] = eval_learning(wt, ad, r, arm, start)
            jdump(ad / "eval_partial.json", ev)
        rec["decision"] = ", ".join(f"{k}:{('gate' if v.get('gate') else 'keep') if v.get('keep') else 'revert'}"
                                    for k, v in ev.items()
                                    if k in touched or v.get("keep")) \
            or ("improver-only" if rec["improver_changed"] else "no object change")
    rec["eval"] = ev
    rec["gain"] = round(sum(v.get("gain", 0.0) for k, v in ev.items() if v.get("keep") and k in touched), 5)
    rec["phase"] = "evaluated"
    jdump(ad / "arm.json", rec)
    return rec


SUPEROPT_KEEP_RULE = RUN / "superopt_keep_rule.json"  # kernel-written, from the noise calibration


def superopt_keep_rule() -> dict | None:
    """Thresholds of the paired superopt keep rule (R4 F2): per-task sd of the log cost ratio and
    of the log prune-wall ratio of the incumbent against itself, and k (in standard errors).
    None until the calibration is in: then nothing superopt-related is kept."""
    k = jload(SUPEROPT_KEEP_RULE)
    return k if k and k.get("sd_log_cost") is not None and k.get("k") else None


SUPEROPT_WORST_KEEP = 1.10   # cheaper: no task's (confirmed) cost ratio above this
SUPEROPT_WORST_OK = 1.05     # not worse (verifier-only check): no task above this
SUPEROPT_WALL_MAX = 1.5      # cheaper: paired gm prune-wall ratio at most this (R6-7: no slowdown guard
                             # was left after the 'faster' path went; the study's aim is a faster chain)
# decision 46 (framework change, from round 3 on): a second way to 'cheaper', strict dominance on
# the hidden set. The pruner's output is deterministic (decision 43), so a confirmed win is a real
# cheaper proof of an unseen task; the sign test only demanded >= 5 changed tasks, which no fix
# confined to the deadline-killed tasks (2 of 29 under the seed pruner) can give, and pushed the
# meta-agent toward changing outputs on tasks the incumbent already finishes.
SUPEROPT_DOMINANT_MIN_WINS = 2
SUPEROPT_DOMINANT_FROM_ROUND = 3
SUPEROPT_TIE_REL = se.TIE_REL  # a task within this of 1 is a tie (superopt_eval)


def superopt_dominant_applies(r: int | None) -> bool:
    return bool(r) and r >= SUPEROPT_DOMINANT_FROM_ROUND


def superopt_verdict(summ: dict, rule: dict, dominant: bool = False) -> dict:
    """Keep rule on a paired summary (cand vs inc, same window, confirmation pass). se =
    max(observed, calibrated) standard error of the mean log cost ratio.
    cheaper: mean log ratio < -max(log(1/(1-MIN_GAIN)), k*se), one-sided sign test of confirmed
      wins against confirmed losses <= sign_alpha (decision 42), and no task's ratio above
      SUPEROPT_WORST_KEEP; or, with `dominant` (decision 46, from SUPEROPT_DOMINANT_FROM_ROUND):
      no confirmed loss, no noisy or undefined task, every win confirmed in both passes, at least
      SUPEROPT_DOMINANT_MIN_WINS wins and mean log ratio < -log(1/(1-MIN_GAIN));
      both ways also need the prune-wall guard;
    worse (a new verifier copy under the same pruner): point estimate above log 1.002, more
      confirmed losses than wins, or a task above SUPEROPT_WORST_OK. Magnitude-bound on
      purpose (R5-1: a bound in units of the observed se let 3 of 29 tasks get 1000x costlier).
    No 'faster' keep for the pruner (R5-1, R5-8): wall time is reported, not rewarded."""
    p = summ.get("paired") or {}
    n = p.get("n_paired") or 0
    g = p.get("gm_cost_ratio_cand_over_inc")
    if not n or not g:
        return {"cheaper": False, "faster": False, "worse": True, "why": "no paired tasks"}
    lc = math.log(g)
    se = max(p.get("se_log_cost_ratio") or 0.0, rule["sd_log_cost"] / math.sqrt(n))
    k = float(rule["k"])
    sp = p.get("sign_p")
    mx = p.get("max_log_cost_ratio")
    wins, losses = p.get("wins", 0), p.get("losses", 0)
    wall = p.get("gm_prune_wall_ratio_cand_over_inc")
    why = []
    if not lc < -max(math.log(1 / (1 - SUPEROPT_MIN_GAIN)), k * se):
        why.append("mean cost ratio not below the threshold")
    if sp is None or sp > float(rule.get("sign_alpha", SUPEROPT_SIGN_ALPHA)):
        why.append("sign test of wins against losses not passed")
    if mx is None or mx > math.log(SUPEROPT_WORST_KEEP):
        why.append(f"a task above x{SUPEROPT_WORST_KEEP}")
    wall_bad = wall is None or wall > SUPEROPT_WALL_MAX
    if wall_bad:
        why.append(f"prune wall above x{SUPEROPT_WALL_MAX}")
    dom = []
    if dominant:
        if losses or p.get("noisy") or p.get("n_undefined"):
            dom.append("not dominant: a confirmed loss, a noisy task or a task without a paired cost")
        if wins < SUPEROPT_DOMINANT_MIN_WINS:
            dom.append(f"not dominant: fewer than {SUPEROPT_DOMINANT_MIN_WINS} confirmed wins")
        if (p.get("n_confirm_pass") or 0) < wins:
            dom.append("not dominant: a win without a confirmation pass")
        if mx is None or mx > math.log(1 + SUPEROPT_TIE_REL):
            dom.append("not dominant: a task costlier than the tie tolerance")
        if not lc < -math.log(1 / (1 - SUPEROPT_MIN_GAIN)):
            dom.append("not dominant: mean cost ratio not below 0.995")
    by_sign = not why
    by_dom = bool(dominant and not dom and not wall_bad)
    cheaper = by_sign or by_dom
    worse = (lc > math.log(1.002) or losses > wins or mx is None or mx > math.log(SUPEROPT_WORST_OK))
    return {"cheaper": bool(cheaper), "faster": False, "worse": bool(worse), "n": n, "sign_p": sp,
            "wins": wins, "losses": losses, "max_log": mx, "log_cost": round(lc, 5), "se": round(se, 5), "k": k,
            "wall_ratio": wall, "dominant_path": bool(dominant),
            "kept_by": "sign" if by_sign else ("dominant" if by_dom else None),
            "why_not_cheaper": [] if cheaper else why + dom}


def coarse_verdict(v: dict) -> dict:
    """R6-3/R6-10: the meta-visible form of a verdict on the hidden set: booleans, counts of wins
    and losses (already in the visible summary) and the reasons; the full-precision verdict is
    kept in RUN/kernel_private/verdicts."""
    return {k: v.get(k) for k in ("cheaper", "faster", "worse", "n", "wins", "losses", "kept_by", "why_not_cheaper")}


def eval_superopt(wt: Path, ad: Path, start: dict, verifier: Path, pruner_changed: bool,
                  tag: str = "") -> dict:
    """R4 F2/F3. Stage 1 (screen, visible): the candidate on L (cached by pruner key), against
    the incumbent's cached L score; the meta-agent sees these per-task results. Stage 2
    (decision): incumbent and candidate run fresh, back to back per task, on the hidden set (E
    human proofs; the meta-agent never sees them and gets aggregates only). With an unchanged
    pruner (a new verifier copy) the paired run is on L and only checks that the pruner's
    proofs are not worse with the new copy."""
    inc = start["inc_superopt"]
    rule = superopt_keep_rule()
    sbx.preflight()  # R6-6: a dead user manager must stop the loop, not score every run as a failure
    if not pruner_changed:
        # verifier-only check (pruner unchanged, or reverted in this arm: R5-2): main's pruner,
        # paired on L; no separate L evaluate (R6-15: its result was not used)
        res = {"pruner_changed": False, "breaks_pruner": False, "keep": False, "gain": 0.0, "kept_as": None,
               "keep_rule": rule}
        if rule is None:  # cannot tell noise from harm: a new verifier copy is not kept
            return {**res, "breaks_pruner": True, "why": "superopt keep rule not calibrated"}
        pd = ad / f"paired_L_verifier{tag}"
        try:
            ps = jload(pd / "summary.json") or se.evaluate_paired(
                STATE / "superopt", STATE / "verifier", STATE / "superopt", verifier, tasks.splits()["L"], pd,
                parallel=SUPEROPT_PARALLEL)
        except Exception as e:  # noqa: BLE001
            if type(e).__name__ == "ScopeError":  # R6-6: infrastructure, not a verdict
                raise
            return {**res, "breaks_pruner": True, "why": f"paired L run failed: {type(e).__name__}"}
        v = superopt_verdict(ps, rule)
        return {**res, "paired_L": {"dir": str(pd), "paired": ps.get("paired")}, "verdict": v,
                "breaks_pruner": v["worse"]}
    pruner = wt / "superopt"
    out = RUN / "superopt" / f"eval_{se.pruner_key(pruner, verifier)}"
    summ = jload(out / "summary.json") or se.evaluate(pruner, verifier, tasks.splits()["L"], out,
                                                       parallel=3, workers=6)
    g_inc, g_c = inc.get("geomean_ratio"), summ.get("geomean_ratio")
    w_inc, w_c = inc.get("geomean_prune_wall_s"), summ.get("geomean_prune_wall_s")
    res = {"incumbent_gm": g_inc, "candidate_gm": g_c, "incumbent_prune_wall_gm": w_inc,
           "candidate_prune_wall_gm": w_c, "eval_dir": str(out), "candidate_size_gm": summ.get("geomean_size_ratio"),
           "n_failures": summ.get("n_failures"), "pruner_changed": True, "breaks_pruner": False,
           "keep": False, "gain": 0.0, "kept_as": None, "keep_rule": rule}
    screen = bool(g_inc and g_c and g_c < g_inc)
    res["screen_L"] = screen
    if not screen:
        return {**res, "why": "L screen: not cheaper than the incumbent"}
    if rule is None:
        return {**res, "why": "superopt keep rule not calibrated"}
    hd = ad / "hidden_paired"
    try:
        hs = jload(hd / "summary.json") or se.evaluate_paired_hidden(
            STATE / "superopt", STATE / "verifier", pruner, verifier, hd, parallel=SUPEROPT_PARALLEL)
    except Exception as e:  # noqa: BLE001  (details stay in kernel_private)
        if type(e).__name__ == "ScopeError":  # R6-6: infrastructure, not a verdict
            raise
        return {**res, "why": f"hidden paired run failed: {type(e).__name__}"}
    full = se.hidden_full_summary(hd)  # R6-10: decide on full precision, never on the rounded summary
    if not full:
        return {**res, "why": "full-precision hidden summary missing (kernel_private)"}
    v = superopt_verdict(full, rule, dominant=superopt_dominant_applies(start.get("round")))
    keep = v["cheaper"]
    # R6-3: a pruner that fails or breaks rules on the hidden set but not on L, or wins the L
    # screen and loses on the hidden set, is flagged for a human look (details kernel-side)
    fc, fp = full.get("cand") or {}, full.get("paired") or {}
    hid_bad = sum(fc.get(k) or 0 for k in ("n_failures", "n_rule_rejected"))
    l_bad = sum(summ.get(k) or 0 for k in ("n_failures", "n_rule_rejected"))
    anomaly = {"hidden_failures_not_on_L": bool(hid_bad >= 2 and l_bad == 0),
               "L_win_hidden_loss": bool((fp.get("losses") or 0) > (fp.get("wins") or 0))}
    priv = RUN / "kernel_private" / "verdicts" / f"{ad.parent.name}_{ad.name}{tag}.json"
    jdump(priv, {"verdict": v, "anomaly": anomaly, "hidden_bad": hid_bad, "L_bad": l_bad, "hidden_dir": str(hd)})
    gm = fp.get("gm_cost_ratio_cand_over_inc")
    return {**res, "hidden": {"dir": str(hd), "n_tasks": hs.get("n_tasks"), "paired": hs.get("paired"),
                              "n_hidden_eval": hs.get("n_hidden_eval"),
                              "repeat_of_hidden_eval": hs.get("repeat_of_hidden_eval")},
            "verdict": coarse_verdict(v), "keep": keep, "kept_as": "cheaper" if keep else None,
            "anomaly": any(anomaly.values()),
            # R6-8: right direction but not kept (recorded so a run of reverts can be read)
            "promising": bool(not keep and gm and gm < 1 and (fp.get("wins") or 0) > (fp.get("losses") or 0)),
            "gain": round(max(-v["log_cost"], 0.0), 3) if keep else 0.0}


CORPUS_WAIT_S = 4 * 3600


def eval_verifier(wt: Path, ad: Path) -> dict:
    # the replay corpus is built once from the stage-0 baseline episodes; rounds that start
    # while the baseline runs wait for it (CORPUS_WAIT_S), then the evaluation is refused
    t0 = time.time()
    while not (RUN / "verifier" / "corpus_replay.json").exists() and time.time() - t0 < CORPUS_WAIT_S:
        time.sleep(60)
    if not (RUN / "verifier" / "corpus_replay.json").exists():
        return {"keep": False, "gain": 0.0, "refused": "replay corpus not built (stage-0 baseline not finished)"}
    sbx.preflight()  # R6-6
    out = RUN / "verifier" / f"eval_{ve.tree_hash(wt / 'verifier')}_{int(time.time())}"
    summ = ve.evaluate(wt / "verifier", STATE / "verifier", out)
    c = summ["arms"]["candidate"]
    return {"keep": bool(summ["keep"]), "gain": summ.get("gain", 0.0), "eval_dir": str(out),
            "candidate": c, "incumbent_same_files": summ["arms"].get("incumbent"),
            "hash": ve.tree_hash(wt / "verifier")}


def build_min_materials(sup: dict) -> tuple[Path, Path]:
    """Materials from the incumbent pruner's outputs that are accepted and not costlier
    than their input (min), and the same tasks' human proofs (raw)."""
    d = Path(RUN / "superopt" / f"eval_{sup['pruner']}")
    mind, rawd = RUN / "materials" / f"min_{sup['pruner']}", RUN / "materials" / f"raw_{sup['pruner']}"
    if not mind.exists():
        acc = [t for t, v in sup["per_task"].items() if v.get("accepted") and v.get("improved", True)]
        materials.build(mind, {t: (d / f"{t}.rs").read_text() for t in acc},
                        {t: sup["per_task"][t] for t in acc})
        materials.build(rawd, {t: se.human_text(t) for t in acc}, {t: {"ratio_vs_human": 1.0} for t in acc})
    return mind, rawd


def learning_reps(ad: Path) -> int:
    """First of two fresh rep numbers for one learning evaluation (idempotent per arm dir).
    Reps 10..99 belong to the learning loop (0/1: baseline G0; >= 100: stage-3 groups)."""
    f = ad / "learning_reps.json"
    if f.exists():
        return jload(f)["b0"]
    with (RUN / "learning_reps.lock").open("a") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        c = jload(RUN / "learning_reps.json", {"next": 10})
        b0 = c["next"]
        if b0 + 1 >= 100:
            raise RuntimeError("learning-loop reps exhausted (10..99)")
        jdump(RUN / "learning_reps.json", {"next": b0 + 2})
    jdump(f, {"b0": b0})
    return b0


def paired_episodes(cand: Path, inc: Path, keys: list[tuple[str, int]], log_dir: Path, label: str,
                    cap: float) -> tuple[dict, dict]:
    """Candidate and incumbent episodes of the same (task, rep) keys, interleaved in one pool
    (one proxy, the same time window), both fresh. Decision 30 (2026-12-07): the episode budget
    is wall-clock and DeepSeek is ~30% slower at peak (baseline G0: 56 vs 79 output tok/s; the
    screen solved 5/12 off-peak, 2/12 at peak), so a cached incumbent from another window is
    not a fair pair."""
    outs = {cand: RUN / "episodes" / cand.name, inc: RUN / "episodes" / inc.name}
    tids = sorted({t for t, _ in keys})
    reps = sorted({rep for _, rep in keys})
    for c, o in outs.items():
        batch.prepare_out(c, tids, reps, o, budget=1200, model="deepseek-v4-pro", effort="max", label=label)
    jobs = [(c, outs[c], t, rep) for t, rep in keys for c in (cand, inc)]
    res = batch.run_jobs(jobs, log_dir, workers=8, budget=1200, model="deepseek-v4-pro", effort="max",
                         label=label, cap_usd=cap)
    why = "spend cap" if res.stopped else "not run"
    by = {c: [x for x in res if x.get("config") == c.name] for c in (cand, inc)}
    out = []
    for c in (cand, inc):
        d = le.keyed(by[c], tids, reps, why)
        out.append({k: v for k, v in d.items() if k in set(keys)})
    return out[0], out[1]


def eval_learning(wt: Path, ad: Path, r: int, arm: str, start: dict) -> dict:
    if not start["inc_learning"].get("config"):
        return {"keep": False, "gain": 0.0, "refused": start["inc_learning"].get("pending", "no learning incumbent")}
    bud = jload(RUN / "budget.json", {})
    if bud.get("learning_gate_only"):  # HANDOFF decision 49 (from round 15): no DeepSeek
        return learning_gate(wt, ad, start)
    spend = batch.study_spend_estimate() or 0.0  # token estimate over all logs, not the lagging balance
    cap = bud.get("learning_loop_stop_at_study_spend", 0)
    if spend >= cap:
        return {"keep": False, "refused": f"learning-loop budget exhausted (study spend {spend})"}
    mind, _ = build_min_materials(start["inc_superopt"])
    lh = le.tree_hash(wt / "learning", mind)
    learned = RUN / "learned" / f"min_{lh}"
    if not (learned / "SKILL.md").exists() and (wt / "learning/learn").exists():
        info = le.run_learn(wt / "learning", mind, learned, ad / "learn_scratch")
    else:
        info = {"cached": True}
    if info.get("void"):
        return {"keep": False, "gain": 0.0, "refused": f"learning run void: {info['void']}", "learn": info}
    leaks = materials.leak_check(learned) if learned.exists() else []
    if leaks:  # R4 F11: no human-proof line (E or L) verbatim in a learned skill
        return {"keep": False, "gain": 0.0, "leak": leaks[:5], "learn": info}
    inc_cfg = Path(start["inc_learning"]["config"])
    # the learning change is compared under the incumbent's pipeline (verifier/, superopt/)
    cfg = le.config_dir(le.compose(wt, learned if learned.exists() else None, ad / "composed", pipeline_from=inc_cfg))
    if cfg.name == inc_cfg.name:
        return {"keep": False, "gain": 0.0, "refused": "candidate solver config identical to the incumbent's"}
    if bud.get("learning_dry"):  # stage-1 smoke (decision 41): everything up to the episodes, no DeepSeek
        return {"keep": False, "gain": 0.0, "config": str(cfg), "learn": info,
                "refused": "learning_dry in budget.json: no episodes (smoke)"}
    s = tasks.splits()
    screen = jload(RUN / "screen.json")["screen"]
    rest = [t for t in s["E"] if t not in screen]
    b0 = learning_reps(ad)
    pl = RUN / "episodes" / "_paired" / f"r{r:03d}_{arm}"
    a_c, a_i = paired_episodes(cfg, inc_cfg, [(t, b0) for t in screen], pl / "A", f"r{r} {arm} learning screen A", cap)
    ca = le.compare(a_c, a_i)
    res = {"config": str(cfg), "incumbent": str(inc_cfg), "learn": info, "reps": [b0, b0 + 1], "stage_a": ca}
    if not le.promising(ca):
        return {**res, "keep": False, "gain": 0.0}
    b_c, b_i = paired_episodes(cfg, inc_cfg, [(t, b0) for t in rest] + [(t, b0 + 1) for t in screen], pl / "B",
                               f"r{r} {arm} learning confirm B", cap)
    call = le.compare({**a_c, **b_c}, {**a_i, **b_i})
    k = le.keep(call)
    res.update(stage_ab=call, keep=k, gain=round(call["delta_solved"] / max(1, call["pairs"]), 4) if k else 0.0)
    return res


def learning_gate(wt: Path, ad: Path, start: dict) -> dict:
    """HANDOFF decision 49 (from round 15; budget.json "learning_gate_only"): no DeepSeek.
    The paired learning evaluation (84 fresh episodes) no longer fits the budget, and stage 3
    needs a non-empty learning procedure for G2/G3 (the seed learns nothing). learning/learn
    runs on the incumbent pruner's min materials and on the raw human proofs of the same
    tasks; it passes when neither run is void, both SKILL.md are non-empty and neither has a
    human-proof line (leak check), and the two skills differ (a procedure that ignores its
    materials would make G2 and G3 identical: R8 delta 5). A pass merges learning/ with gain
    0 ("gate": True): the learning procedure stage 3 will use, not a measured improvement (no
    curve point, not a keep for the stall rule). solver/ changes need solver episodes and are
    refused. Only a void run or a non-empty skill is cached (a transient failure, e.g. the
    Claude quota, is retried by a later round: R8 delta 4)."""
    if le.tree_hash(wt / "solver") != le.tree_hash(STATE / "solver"):
        return {"keep": False, "gain": 0.0,
                "refused": "solver/ changes need solver episodes (DeepSeek): closed from round 15 (HANDOFF decision 49)"}
    if not (wt / "learning/learn").exists():
        return {"keep": False, "gain": 0.0, "refused": "no learning/learn"}
    mind, rawd = build_min_materials(start["inc_superopt"])
    res = {"keep": False, "gain": 0.0, "gate": False, "runs": {}}
    skills = {}
    for kind, mat in (("min", mind), ("raw", rawd)):
        lh = le.tree_hash(wt / "learning", mat)
        learned, infof = RUN / "learned" / f"{kind}_{lh}", RUN / "learned" / f"{kind}_{lh}.json"
        if infof.exists():
            info = {**jload(infof), "cached": True}
        else:
            shutil.rmtree(learned, ignore_errors=True)
            info = le.run_learn(wt / "learning", mat, learned, ad / f"learn_scratch_{kind}")
        skill = (sbx.read_regular(learned / "SKILL.md") or "").strip() if learned.exists() else ""
        if not info.get("cached") and (info.get("void") or skill):
            jdump(infof, info)
        skills[kind] = skill
        leaks = materials.leak_check(learned) if learned.exists() else []  # R4 F11
        res["runs"][kind] = {"dir": str(learned), "hash": lh, "void": info.get("void"), "skill_chars": len(skill),
                             "leak": leaks[:5], "cached": bool(info.get("cached"))}
        why = (f"learning run void on {kind} materials: {info['void']}" if info.get("void") else
               f"empty SKILL.md on {kind} materials" if not skill else
               f"leak in the skill learned from {kind} materials: {leaks[:3]}" if leaks else None)
        if why:
            return {**res, "refused": why}
    if skills["min"] == skills["raw"]:
        return {**res, "refused": "the skills learned from min and raw materials are identical"}
    inc_cfg = Path(start["inc_learning"]["config"])
    try:
        cfg = le.config_dir(le.compose(wt, Path(res["runs"]["min"]["dir"]), ad / "composed", pipeline_from=inc_cfg))
    except OSError as e:  # e.g. PermissionError on a file the state may not hold: refuse, do not crash the round
        return {**res, "refused": f"compose failed: {type(e).__name__}: {str(e)[:300]}"}
    return {**res, "keep": True, "gate": True, "config": str(cfg), "learning_hash": le.tree_hash(wt / "learning")}


# ---------------------------------------------------------------- merge

def merge_plan(recs: list[dict]) -> dict:
    """Which arm's kept objects go into main. Disjoint kept objects of different arms all
    merge; the same object kept by two arms goes to the larger gain. superopt and verifier
    are coupled (each arm's keep decisions were made for that arm's own combination, with
    main's pruner when the arm's pruner was not kept: R5-2), so they merge as a unit: every
    kept pipeline object of exactly one arm, the one with the larger summed pipeline gain
    (R6-2: choosing per object could leave main with main's pruner + another arm's verifier
    after that arm's pruner was kept, a combination nobody evaluated)."""
    kept, pipe = {}, {}
    for rec in recs:
        for k, v in (rec.get("eval") or {}).items():
            if not (v.get("keep") and k in rec.get("touched", [])):
                continue
            if k in ("superopt", "verifier"):
                g = pipe.setdefault(rec["arm"], [0.0, []])
                g[0] += v.get("gain", 0) or 0.0
                g[1].append(k)
            elif k not in kept or v.get("gain", 0) > kept[k][1]:
                kept[k] = (rec["arm"], v.get("gain", 0))
    if pipe:
        best = max(pipe, key=lambda a: pipe[a][0])
        for k in pipe[best][1]:
            kept[k] = (best, None)
    return {k: a for k, (a, _) in kept.items()}


def merge(r: int, rec: dict, objs: list[str]) -> list[str]:
    """Bring the planned object dirs of an arm into main (one commit), then its notes
    (another commit; not for void arms). Idempotent through arm.json."""
    ad = ROUNDS / f"r{r:03d}" / rec["arm"]
    if rec.get("phase") == "merged":
        return rec.get("merged", [])
    wt = ad / "state"
    merged = []
    for k in objs:
        for d in OBJECT_DIRS[k]:
            shutil.rmtree(STATE / d, ignore_errors=True)
            if (wt / d).exists():
                shutil.copytree(wt / d, STATE / d, symlinks=True, ignore=shutil.ignore_patterns(".git", "__pycache__"))
            merged.append(d)
    if merged:
        git("add", "-A", "--", *merged)
        git("commit", "-q", "-m", f"r{r} {rec['arm']}: merge {merged}")
        ev = rec.get("eval") or {}
        if "learning" in objs:
            jdump(RUN / "learning_incumbent.json", {"config": ev["learning"]["config"], "round": r, "arm": rec["arm"],
                                                    "eval": ev["learning"].get("stage_ab"),
                                                    "gate": bool(ev["learning"].get("gate")),
                                                    "learning_hash": ev["learning"].get("learning_hash")})
        if "verifier" in objs:
            # R6 fix check L-4: the visible summary has no absolute score since R6-3; the score
            # comes from the private full summary, shown (CONTEXT.md, records) at 2 significant digits
            full = jload(RUN / "kernel_private" / "verifier_eval" / Path(ev["verifier"]["eval_dir"]).name
                         / "evaluate_full.json") or {}
            c = ((full.get("arms") or {}).get("candidate")) or ev["verifier"]["candidate"]
            jdump(RUN / "kernel_private" / "verifier_incumbent_full.json", {"hash": ev["verifier"]["hash"], "candidate": c})
            sc = c.get("score")
            jdump(RUN / "verifier_incumbent.json", {"hash": ev["verifier"]["hash"],
                                                     "score": float(f"{sc:.2g}") if sc else None,
                                                     "eval_dir": ev["verifier"]["eval_dir"],
                                                     "false_pass": c.get("false_pass"), "false_fail": c.get("false_fail")})
    if not rec.get("problems"):
        new = sbx.read_regular(wt / "notes/NOTES.md")
        if new is not None:
            base = git("show", f"{rec['base']}:notes/NOTES.md", check=False)
            add = new[len(base):] if new.startswith(base) else new
            if add.strip():
                with (STATE / "notes/NOTES.md").open("a") as f:
                    f.write(f"\n\n<!-- round {r} {rec['arm']} ({rec['improver']}) -->\n{add.strip()}\n")
                git("add", "-A", "--", "notes")
                git("commit", "-q", "-m", f"r{r} {rec['arm']}: notes")
    rec.update(merged=merged, phase="merged")
    jdump(ad / "arm.json", rec)
    return merged


# ---------------------------------------------------------------- brief updates (queued)

def brief_update(text: str, source: str) -> None:
    """Queue an external information injection; it is applied at the start of the next
    round (never in the middle of one) and logged with that round."""
    with (RUN / "brief_queue.jsonl").open("a") as f:
        f.write(json.dumps({"id": uuid.uuid4().hex, "t": time.strftime("%Y-%m-%d %H:%M"), "source": source,
                            "text": text}) + "\n")


def apply_brief_queue(r: int, s: dict) -> None:
    q = RUN / "brief_queue.jsonl"
    done = set(jload(RUN / "brief_applied.json", []))
    for l in (q.read_text().splitlines() if q.exists() else []):
        e = json.loads(l)
        if e["id"] in done:
            continue
        entry = (f"\n\n## 外部补充（{e['t']}，从第 {r} 轮起生效，来源：{e['source']}）\n\n{e['text'].strip()}\n")
        with (RUN / "BRIEF_LOG.md").open("a") as f:
            f.write(entry)
        targets = {STATE / "improver/BRIEF.md", IMPROVERS / s["champion"] / "BRIEF.md"}
        if s.get("challenger"):
            targets.add(IMPROVERS / s["challenger"] / "BRIEF.md")
        for t in targets:
            with t.open("a") as f:
                f.write(entry)
        git("add", "-A", "--", "improver")
        git("commit", "-q", "--allow-empty", "-m", f"external brief update, effective from round {r}")
        s.setdefault("brief_injections", []).append({"effective_round": r, "source": e["source"], "id": e["id"]})
        done.add(e["id"])
        jdump(RUN / "brief_applied.json", sorted(done))
        save_ls(s)


# ---------------------------------------------------------------- round

def one_round() -> None:
    s = ls()
    r = s["round"] + 1
    rd = ROUNDS / f"r{r:03d}"
    rd.mkdir(parents=True, exist_ok=True)
    start = jload(rd / "start.json")
    if start is None:
        if not (RUN / "digest/README.md").exists():
            raise RuntimeError("no digest: run `python3 rsi/digest.py` first (it is refreshed every round)")
        apply_brief_queue(r, s)
        s = ls()
        duel = s["challenger"] is not None and s["duel_left"] > 0
        arms = [["champion", s["champion"]]] + ([["challenger", s["challenger"]]] if duel else [])
        start = {"round": r, "duel": duel, "arms": arms, "main": git("rev-parse", "main"),
                 "inc_superopt": incumbent_superopt(), "inc_verifier": incumbent_verifier(),
                 "inc_learning": incumbent_learning(), "study_spend_usd": batch.study_spend_estimate(),
                 "ls_before": s, "t0": time.time(), "code": PROC_CODE or code_fingerprint()}
        if not start["inc_learning"].get("config"):
            # stage-0 baseline still running: superopt/verifier rounds may start, learning is deferred
            start["inc_learning"]["pending"] = "stage-0 baseline not finished: learning evaluations deferred"
        jdump(rd / "start.json", start)
    duel = start["duel"]
    subprocess.run([sys.executable, str(Path(__file__).resolve().parent / "digest.py")], check=False)
    # all meta sessions first (one at a time), then all evaluations: no arm sees another's results
    for arm, ver in start["arms"]:
        propose(r, arm, IMPROVERS / ver, duel, start)
    for arm, _ in start["arms"]:
        evaluate_arm(r, arm, duel, start)
    recs = [jload(rd / arm / "arm.json") for arm, _ in start["arms"]]
    plan = jload(rd / "merge_plan.json")
    if plan is None:
        plan = merge_plan(recs)
        jdump(rd / "merge_plan.json", plan)
    for rec in recs:
        objs = [k for k, a in plan.items() if a == rec["arm"]]
        for k in (rec.get("eval") or {}):
            if rec["eval"][k].get("keep") and k not in objs:
                rec["eval"][k]["keep"] = False
                rec["eval"][k]["not_merged"] = f"merge plan gave {k} to {plan.get(k)}"
        merge(r, rec, objs)
        rec["gain"] = round(sum(v.get("gain", 0.0) for k, v in (rec.get("eval") or {}).items()
                                if v.get("keep") and k in objs), 5)
    s = json.loads(json.dumps(start["ls_before"]))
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
            if winner == cl and not (rd / "improver_switched").exists():
                shutil.rmtree(STATE / "improver")
                shutil.copytree(IMPROVERS / cl, STATE / "improver", ignore=shutil.ignore_patterns("_meta.json"))
                git("add", "-A", "--", "improver")
                git("commit", "-q", "--allow-empty", "-m", f"r{r}: improver {cl} wins duel over {ch}")
                (rd / "improver_switched").write_text(cl)
            s["champion"], s["challenger"] = winner, None
    else:
        rec = recs[0]
        s["improver_scores"].setdefault(rec["improver"], []).append({"round": r, "gain": rec["gain"], "role": "solo"})
        if rec.get("improver_changed") and not rec.get("problems"):
            v = f"v{s['next_version']}"
            s["next_version"] += 1
            if not (IMPROVERS / v).exists():
                shutil.copytree(rd / "champion/state/improver", IMPROVERS / v,
                                ignore=shutil.ignore_patterns(".git", "__pycache__"))
                jdump(IMPROVERS / v / "_meta.json", {"parent": rec["improver"], "round": r})
            s["challenger"], s["duel_left"] = v, DUEL_ROUNDS
    s["round"] = r
    calls = [{"arm": rec["arm"], "meta_ok": (rec.get("meta") or {}).get("ok"),
              "meta_tries": (rec.get("meta") or {}).get("tries"), "meta_wall_s": (rec.get("meta") or {}).get("wall_s"),
              "meta_total_wall_s": (rec.get("meta") or {}).get("total_wall_s"),
              "meta_usage": (rec.get("meta") or {}).get("usage")} for rec in recs]
    record = {"round": r, "duel": duel, "wall_s": round(time.time() - start["t0"], 1),
              "arms": [{k: rec.get(k) for k in ("arm", "improver", "summary", "requested_eval", "touched",
                                                 "changed_files", "problems", "decision", "eval", "gain", "merged",
                                                 "motivation_sha", "n_forbidden_paths")}
                       for rec in recs],
              "claude_calls": calls,
              "learn_calls": learn_calls_since(start["t0"]),
              "merge_plan": plan,
              "incumbent_superopt_gm": incumbent_superopt().get("geomean_ratio"),
              "incumbent_verifier_score": incumbent_verifier().get("score"),
              "incumbent_learning": {k: (incumbent_learning().get("eval") or {}).get(k)
                                     for k in ("cand_solved", "pairs", "median_token_ratio_both")}
                                    | {"config": incumbent_learning().get("config"),
                                       "gate": bool(incumbent_learning().get("gate"))},
              "kernel_hash": __import__("kernel.episode", fromlist=["kernel_hash"]).kernel_hash(),
              "judge_hash": se.judge_hash(), "code": start.get("code"), "code_now": dict(PROC_CODE),
              "code_on_disk_sha": files_sha(code_fingerprint()),
              "study_spend_usd": batch.study_spend_estimate(), "ls_after": s}
    jdump(rd / "record.json", record)  # commit point of the round
    save_ls(s)
    for rec in recs:
        wt = rd / rec["arm"] / "state"
        if wt.exists():
            shutil.rmtree(wt)
    git("worktree", "prune")
    seen = {json.loads(l)["round"] for l in ((RUN / "rounds.jsonl").read_text().splitlines()
                                              if (RUN / "rounds.jsonl").exists() else [])}
    if r not in seen:
        with (RUN / "rounds.jsonl").open("a") as f:
            f.write(json.dumps({k: record[k] for k in ("round", "duel", "wall_s", "incumbent_superopt_gm",
                                                        "incumbent_verifier_score", "incumbent_learning",
                                                        "study_spend_usd", "claude_calls")}
                               | {"arms": [{k: a[k] for k in ("arm", "improver", "decision", "gain")}
                                           for a in record["arms"]]}) + "\n")


def learn_calls_since(t0: float) -> list[dict]:
    """Learning-procedure runs (Claude-capable processes) since t0, from the call log."""
    stamp = time.strftime("%Y%m%dT%H%M%S", time.localtime(t0))
    out = []
    for l in (meta.CALL_LOG.read_text().splitlines() if meta.CALL_LOG.exists() else []):
        e = json.loads(l)
        if e.get("kind") == "learn" and e.get("t", "") >= stamp:
            out.append(e)
    return out


def round_class(rec: dict, neutral: set) -> str:
    """HANDOFF decision 49: "kept" (a superopt, verifier or learning change kept by its
    evaluation; a learning gate pass is not a keep), "neutral" (listed in the rule's
    neutral_rounds -- framework false positives, each backed by a framework_changes.jsonl
    entry -- or every arm void only because the meta session failed: infrastructure), else
    "not_kept" (reverts, improver-only, no change, voids caused by the meta-agent)."""
    if rec.get("round") in neutral:
        return "neutral"
    arms = rec.get("arms") or []
    for a in arms:
        for k, v in (a.get("eval") or {}).items():
            if k in ("superopt", "verifier", "learning") and k in (a.get("touched") or []) \
                    and isinstance(v, dict) and v.get("keep") and not v.get("gate"):
                return "kept"
    if arms and all(str(a.get("decision", "")).startswith("void") and a.get("problems")
                    and all(str(p).startswith("meta session failed") for p in a["problems"]) for a in arms):
        return "neutral"
    return "not_kept"


def stall_check() -> str | None:
    """HANDOFF decision 49: the end of stage 2, from RUN/stall_rule.json (absent: off).
    From `start_round` on, the rule fires after `n` not-kept rounds in a row (neutral rounds
    are skipped, a kept round resets the count); one round more when the n-th of them had a
    promising candidate (only pruner evaluations set it); while a duel runs or is about to
    start (loop_state challenger), up to `duel_extension_max` rounds more; while no learning
    procedure has passed the gate (learning_incumbent.json "gate"), up to
    `learning_rounds_if_no_gate` rounds more (stage 3 needs one; R8 delta 6). Writes
    RUN/stall_state.json; returns the reason, or None."""
    rule = jload(RUN / "stall_rule.json")
    if not rule:
        return None
    n, r0 = int(rule["n"]), int(rule["start_round"])
    neutral = {int(x) for x in rule.get("neutral_rounds", [])}
    rows, run = [], []
    r = r0
    while (ROUNDS / f"r{r:03d}" / "record.json").exists():
        rec = jload(ROUNDS / f"r{r:03d}" / "record.json")
        c = round_class(rec, neutral)
        prom = any(isinstance(v, dict) and v.get("promising") for a in rec.get("arms") or []
                   for v in (a.get("eval") or {}).values())
        rows.append({"round": r, "class": c, "promising": prom})
        if c == "kept":
            run = []
        elif c == "not_kept":
            run.append(rows[-1])
        r += 1
    t = len(run)
    limit = n + (1 if t >= n and run[n - 1]["promising"] else 0)
    s = ls()
    duel = bool(s.get("challenger"))
    fired = t >= limit and not (duel and t < limit + int(rule.get("duel_extension_max", 2)))
    gated = bool(jload(RUN / "learning_incumbent.json", {}).get("gate"))
    extra = int(rule.get("learning_rounds_if_no_gate", 0))
    if fired and not gated and t < limit + extra:
        fired = False
    why = (f"stall rule (HANDOFF decision 49): {t} counted rounds in a row without a kept object "
           f"(rounds {[x['round'] for x in run]}; limit {limit}{', duel extension used' if duel else ''}"
           f"{'' if gated else f', learning extension used, NO GATED LEARNING PROCEDURE: fallback (decision 49)'})"
           ) if fired else None
    jdump(RUN / "stall_state.json", {"rule": rule, "rows": rows, "not_kept_run": [x["round"] for x in run],
                                     "limit": limit, "duel_running": duel, "learning_gated": gated,
                                     "fired": fired, "why": why})
    return why


def resume_finished_round() -> None:
    """If the last round's record exists but loop_state was not saved, finish it."""
    s = ls()
    nxt = ROUNDS / f"r{s['round'] + 1:03d}" / "record.json"
    if nxt.exists():
        save_ls(jload(nxt)["ls_after"])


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
    ap.add_argument("cmd", choices=["init", "run", "status", "brief", "screen", "corpus", "baseline"])
    ap.add_argument("--rounds", type=int, default=10 ** 6)
    ap.add_argument("--text")
    ap.add_argument("--source", default="outer engineer")
    ap.add_argument("--dir", type=Path, help="baseline: episode dir")
    ap.add_argument("--config", type=Path, help="baseline: config dir")
    a = ap.parse_args()
    if a.cmd == "brief":
        brief_update(Path(a.text).read_text() if a.text and Path(a.text).exists() else a.text, a.source)
    elif a.cmd == "screen":
        select_screen()
    elif a.cmd == "baseline":
        print(json.dumps(make_baseline(a.dir.resolve(), a.config.resolve()), indent=1))
    elif a.cmd == "corpus":
        # verifier replay corpus from the baseline episodes (fixed once)
        print(len(ve.replay_corpus([RUN / jload(RUN / "baseline.json")["dir"]])), "files")
    elif a.cmd == "init":
        init()
    elif a.cmd == "status":
        print(json.dumps(ls(), indent=1))
    else:
        with (RUN / "loop.lock").open("a") as lk:
            try:
                fcntl.flock(lk, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                sys.exit("another loop process holds RUN/loop.lock")
            PROC_CODE.update(code_fingerprint())
            check_frozen(PROC_CODE)
            sbx.preflight()  # R6-6
            resume_finished_round()
            for _ in range(a.rounds):
                if (RUN / "STOP").exists():
                    print("STOP file present")
                    break
                # R6-9(c): the process keeps the code it loaded, but digest.py, contract.md and
                # the seed files are read from disk: a change on disk stops the loop
                if files_sha(code_fingerprint()) != files_sha(PROC_CODE):
                    sys.exit("code on disk changed since this loop process started: restart it (and record the change)")
                one_round()
                why = stall_check()  # HANDOFF decision 49
                if why:
                    (RUN / "STOP").write_text(why + "\n")
                    print(why)
                    break


if __name__ == "__main__":
    main()
