"""Dry run of rsi/loop.py with a fake meta-agent and fake evaluators (R3, 2026-12-07).

No LLM, no DeepSeek, no Verus: checks the loop's own logic in a temporary RUN dir.
  python3 tests/test_loop_dryrun.py
- a kept change lands in main as one merge commit (object dirs only), notes separately;
  each arm has its own branch, main never gets an arm's own commits;
- a forged wt/.git (fsmonitor / hooks of an attacker repo) never runs on the host;
- a void arm (unlisted file) is not merged and its notes are dropped;
- an interruption during evaluation resumes without double counting;
- an improver change starts a challenger; the duel round runs both arms one after the other.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DRIVER = r'''
import json, os, sys, subprocess
from pathlib import Path
sys.path.insert(0, os.environ["ROOT"] + "/rsi")
import loop
from kernel import meta, materials, batch
RUN = loop.RUN
PWN = Path(os.environ["PWN"])
SCEN = json.loads(os.environ["SCEN"])

def fake_call(prompt, state, scratch, ro, log_prefix, **kw):
    r = loop.ls()["round"] + 1
    arm = state.parent.name
    act = SCEN.get(f"{r}:{arm}", SCEN.get(str(r), {}))
    files = []
    for f, txt in act.get("write", {}).items():
        (state / f).parent.mkdir(parents=True, exist_ok=True)
        (state / f).write_text(txt)
        files.append(f)
    if act.get("forge_git"):
        evil = scratch / "evil"
        subprocess.run(["git", "init", "-q", str(evil)], check=True)
        subprocess.run(["git", "-C", str(evil), "config", "core.fsmonitor", f"touch {PWN}; false"], check=True)
        (evil / ".git/hooks/pre-commit").write_text(f"#!/bin/sh\ntouch {PWN}\n")
        os.chmod(evil / ".git/hooks/pre-commit", 0o755)
        (state / ".git").write_text(f"gitdir: {evil}/.git\n")
    tr = []
    if act.get("forbidden"):
        scratch.mkdir(parents=True, exist_ok=True)
        t = scratch / "fake_transcript.jsonl"
        t.write_text(json.dumps({"message": {"content": [{"type": "tool_use", "name": "Bash", "input": {
            "command": "grep x /data/proof-time-study-20261106/human-gt/candidates.jsonl"}}]}}) + "\n")
        tr = [str(t)]
    if act.get("note"):
        with (state / "notes/NOTES.md").open("a") as f:
            f.write(act["note"] + "\n")
    listed = [f for f in files if f not in act.get("unlisted", [])]
    (state / "ROUND.json").write_text(json.dumps({"summary": f"r{r} {arm}", "changes": [
        {"id": "c1", "files": listed}], "requested_eval": "superopt"}))
    if act.get("crash_eval"):
        Path(os.environ["CRASH"]).write_text("1")
    return {"ok": True, "result": "done", "wall_s": 1.0, "tries": 1, "total_wall_s": 1.0,
            "transcript": None, "transcripts": tr, "usage": {}, "denied": []}

meta.call = fake_call
materials.leak_check = lambda d, allow_l=True: []
batch.study_spend = lambda: 0.0
batch.study_spend_estimate = lambda: 0.0

def fake_eval(pruner, verifier, task_ids, out, **kw):
    if Path(os.environ["CRASH"]).exists() and Path(os.environ["CRASH"]).read_text() == "1":
        Path(os.environ["CRASH"]).write_text("2")
        raise SystemExit("simulated kill during evaluation")
    g = 0.5 if (pruner / "better.txt").exists() else 1.0
    s = {"pruner": "k", "geomean_ratio": g, "geomean_prune_wall_s": 10.0, "per_task": {}, "n_accepted": 1, "n_tasks": 1}
    out.mkdir(parents=True, exist_ok=True)
    (out / "summary.json").write_text(json.dumps(s))
    return s

loop.se.evaluate = fake_eval

def fake_paired_hidden(ip, iv, cp, cv, out, **kw):
    g = 0.5 if (cp / "better.txt").exists() and not (ip / "better.txt").exists() else 1.0
    s = {"n_tasks": 10, "paired": {"n_paired": 10, "gm_cost_ratio_cand_over_inc": g,
                                   "gm_prune_wall_ratio_cand_over_inc": 1.0, "se_log_cost_ratio": 0.01,
                                   "sd_log_prune_wall_ratio": 0.1, "wins": 8 if g < 1 else 0, "losses": 0,
                                   "sign_p": 1 / 256 if g < 1 else 1.0, "max_log_cost_ratio": 0.0,
                                   "ties": 2 if g < 1 else 10}, "cand": {"n_failures": 0}}
    out.mkdir(parents=True, exist_ok=True)
    (out / "summary.json").write_text(json.dumps(s))
    return s

loop.se.evaluate_paired_hidden = fake_paired_hidden
loop.se.hidden_full_summary = lambda out: json.loads((out / "summary.json").read_text()) if (out / "summary.json").exists() else None
loop.sbx.preflight = lambda: None

def fake_paired_L(ip, iv, cp, cv, task_ids, out, **kw):
    bad = (Path(cv) / "bad.txt").exists()
    s = {"n_tasks": 12, "paired": {"n_paired": 12, "gm_cost_ratio_cand_over_inc": 1.5 if bad else 1.0,
                                   "se_log_cost_ratio": 0.1 if bad else 0.0, "wins": 0, "losses": 5 if bad else 0,
                                   "sign_p": 1.0, "max_log_cost_ratio": 0.405 if bad else 0.0}}
    out.mkdir(parents=True, exist_ok=True)
    (out / "summary.json").write_text(json.dumps(s))
    return s

loop.se.evaluate_paired = fake_paired_L
loop.eval_verifier = lambda wt, ad: {"keep": True, "score": 0.5, "gain": 0.1}
loop.se.pruner_key = lambda p, v: ("better" if (p / "better.txt").exists() else "base") + "_" + str(len(list(p.rglob("*"))))
loop.subprocess = subprocess
sys.argv = ["loop.py"] + sys.argv[1:]
loop.main()
'''


def run(tmp: Path, scen: dict, *args) -> subprocess.CompletedProcess:
    env = dict(os.environ, VSL_RUN=str(tmp / "run"), ROOT=str(ROOT), PWN=str(tmp / "pwned"),
               SCEN=json.dumps(scen), CRASH=str(tmp / "crash"))
    return subprocess.run([sys.executable, "-c", DRIVER, *args], env=env, capture_output=True, text=True)


def git(run_dir: Path, *a) -> str:
    return subprocess.run(["git", "-C", str(run_dir / "state"), *a], capture_output=True, text=True).stdout.strip()


def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="loopdry_"))
    rd = tmp / "run"
    try:
        rd.mkdir()
        (rd / "digest").mkdir()
        (rd / "digest/README.md").write_text("x")
        (rd / "configs/cfg_seed").mkdir(parents=True)
        (rd / "baseline.json").write_text(json.dumps({"dir": "episodes/base", "config": "configs/cfg_seed"}))
        (rd / "superopt_keep_rule.json").write_text(json.dumps({"sd_log_cost": 0.05, "sd_log_wall": 0.2, "k": 2}))
        scen = {
            "1": {"write": {"superopt/better.txt": "x"}, "note": "round 1 note", "forge_git": True},
            "2": {"write": {"superopt/other.txt": "y", "verifier/oops.txt": "z"}, "unlisted": ["verifier/oops.txt"],
                  "note": "void note"},
            "3": {"write": {"improver/PROCEDURE.md": "v1 procedure", "superopt/x3.txt": "w"}, "crash_eval": True},
        }
        r = run(tmp, scen, "init")
        assert r.returncode == 0, r.stderr
        r = run(tmp, scen, "run", "--rounds", "2")
        assert r.returncode == 0, r.stderr[-2000:]
        assert not (tmp / "pwned").exists(), "forged .git executed code on the host"
        rec1 = json.loads((rd / "rounds/r001/record.json").read_text())
        assert rec1["arms"][0]["decision"].startswith("superopt:keep"), rec1["arms"][0]["decision"]
        ev1 = rec1["arms"][0]["eval"]["superopt"]
        assert ev1["hidden"]["paired"]["gm_cost_ratio_cand_over_inc"] == 0.5 and ev1["verdict"]["cheaper"], ev1
        log = git(rd, "log", "--format=%s", "main")
        assert "r1 champion: merge ['superopt']" in log and "r1 champion: notes" in log, log
        assert "candidate" not in log and "improver v0" not in log, f"arm commits leaked into main: {log}"
        assert (rd / "state/superopt/better.txt").exists()
        assert git(rd, "rev-parse", "--verify", "-q", "arm/r001-champion"), "arm branch missing"
        rec2 = json.loads((rd / "rounds/r002/record.json").read_text())
        assert rec2["arms"][0]["decision"].startswith("void"), rec2["arms"][0]["decision"]
        assert not (rd / "state/superopt/other.txt").exists()
        assert "void note" not in (rd / "state/notes/NOTES.md").read_text()
        # round 3: improver change; the fake evaluator 'crashes' once -> resume
        r = run(tmp, scen, "run", "--rounds", "1")
        assert r.returncode != 0 and "simulated kill" in (r.stderr + r.stdout), r.stderr[-1500:]
        r = run(tmp, scen, "run", "--rounds", "1")
        assert r.returncode == 0, r.stderr[-2000:]
        ls = json.loads((rd / "loop_state.json").read_text())
        assert ls["round"] == 3 and ls["challenger"] == "v1" and ls["duel_left"] == 2, ls
        lines = [json.loads(l) for l in (rd / "rounds.jsonl").read_text().splitlines()]
        assert [x["round"] for x in lines] == [1, 2, 3], lines
        # round 4: duel, two arms, sequential
        r = run(tmp, scen, "run", "--rounds", "1")
        assert r.returncode == 0, r.stderr[-2000:]
        rec4 = json.loads((rd / "rounds/r004/record.json").read_text())
        assert rec4["duel"] and [a["arm"] for a in rec4["arms"]] == ["champion", "challenger"], rec4
        assert not list((rd / "rounds").glob("r*/*/state")), "arm worktrees not cleaned"
        # R4 F1: an arm that adds a .gitignore (hiding a file from the record) is void;
        # R4 F7: a forbidden path in a tool input voids the arm; ignored files never reach a commit
        scen["5"] = {"write": {"superopt/hidden.py": "x = 1\n", "superopt/.gitignore": "hidden.py\n"}}
        scen["6"] = {"write": {"superopt/lib/__pycache__/m.cpython-313.pyc": "junk", "superopt/b6.txt": "y"},
                     "forbidden": True}
        r = run(tmp, scen, "run", "--rounds", "2")
        assert r.returncode == 0, r.stderr[-2000:]
        rec5 = json.loads((rd / "rounds/r005/record.json").read_text())
        assert all(a["decision"].startswith("void") and "git control" in a["decision"] for a in rec5["arms"]), rec5
        rec6 = json.loads((rd / "rounds/r006/record.json").read_text())
        assert all(a["decision"].startswith("void") and "forbidden path" in a["decision"] for a in rec6["arms"]), rec6
        files6 = git(rd, "ls-tree", "-r", "--name-only", "arm/r006-champion")
        assert "b6.txt" in files6 and ".pyc" not in files6, files6
        assert rec6.get("code") and rec6["code"].get("files"), "code fingerprint missing"
        # R5-2: an arm changes pruner and verifier; the pruner is reverted, the verifier copy
        # passes its own eval but makes main's pruner worse -> the verifier is reverted too
        scen["7"] = {"write": {"superopt/x7.txt": "z", "verifier/bad.txt": "slow"}}
        r = run(tmp, scen, "run", "--rounds", "1")
        assert r.returncode == 0, r.stderr[-2000:]
        rec7 = json.loads((rd / "rounds/r007/record.json").read_text())
        a7 = rec7["arms"][0]
        assert "verifier:revert" in a7["decision"] and "superopt:revert" in a7["decision"], a7["decision"]
        assert a7["eval"]["superopt_vcheck"]["breaks_pruner"], a7["eval"]
        assert not (rd / "state/verifier/bad.txt").exists()
        # R6-10: meta-visible verdicts are coarse; the full one is kernel-side
        assert set(ev1["verdict"]) <= {"cheaper", "faster", "worse", "n", "wins", "losses", "kept_by", "why_not_cheaper"}, ev1
        assert list((rd / "kernel_private/verdicts").glob("r001_champion*.json")), "private verdict missing"
        # R6-9(c): after a freeze the loop refuses code that differs from the record
        (rd / "freeze_stage1.json").write_text(json.dumps({"code": {"files": {"rsi/x.py": "0"}}}))
        r = run(tmp, scen, "run", "--rounds", "0")
        assert r.returncode != 0 and "freeze record" in (r.stderr + r.stdout), r.stderr[-1500:]
        (rd / "freeze_stage1.json").unlink()
        print("ok   test_loop_dryrun")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_merge_plan_pipeline_per_arm():
    """R6-2: superopt and verifier merge from one arm only, the one with the larger summed gain."""
    tmp = Path(tempfile.mkdtemp(prefix="mergeplan_"))
    try:
        env = dict(os.environ, VSL_RUN=str(tmp), ROOT=str(ROOT))
        code = r'''
import json, os, sys
sys.path.insert(0, os.environ["ROOT"] + "/rsi")
import loop
def rec(arm, **ev):
    return {"arm": arm, "touched": list(ev), "eval": {k: {"keep": True, "gain": g} for k, g in ev.items()}}
p1 = loop.merge_plan([rec("champion", superopt=0.02, verifier=0.30), rec("challenger", superopt=0.05)])
p2 = loop.merge_plan([rec("champion", superopt=0.02, learning=0.1), rec("challenger", verifier=0.05, learning=0.2)])
p3 = loop.merge_plan([rec("champion", verifier=0.01), rec("challenger", superopt=0.05)])
print(json.dumps([p1, p2, p3]))
'''
        r = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True)
        assert r.returncode == 0, r.stderr[-1500:]
        p1, p2, p3 = json.loads(r.stdout.strip().splitlines()[-1])
        assert p1 == {"superopt": "champion", "verifier": "champion"}, p1
        assert p2 == {"verifier": "challenger", "learning": "challenger"}, p2
        assert p3 == {"superopt": "challenger"}, p3
        print("ok   test_merge_plan_pipeline_per_arm")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
    test_merge_plan_pipeline_per_arm()
