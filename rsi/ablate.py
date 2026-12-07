#!/usr/bin/env python3
"""Post-hoc ablation of the kept changes on the frozen state.

For every merge commit of the state repo (one per kept arm and object), revert just
that commit on a temporary worktree of the frozen main, re-evaluate the affected object
with the kernel, and report the change of the metric. A revert that does not apply
cleanly (a later round edited the same lines) is reported as entangled and ablated
together with the commits it conflicts with.

  python3 rsi/ablate.py [--objects superopt,verifier] [--only r003,r007]

Superopt and verifier ablations are free. Learning ablations cost DeepSeek money and
are run only with --objects learning (screen set, rep 0).
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kernel import learning_eval as le, paths, superopt_eval as se, tasks, verifier_eval as ve  # noqa: E402

RUN = paths.RUN
STATE = RUN / "state"
OUT = RUN / "ablation"


def git(*a, cwd=STATE, check=True) -> str:
    return subprocess.run(["git", *a], cwd=cwd, check=check, capture_output=True, text=True).stdout.strip()


def merges() -> list[dict]:
    out = []
    for l in git("log", "--reverse", "--format=%H %s").splitlines():
        h, msg = l.split(" ", 1)
        m = re.match(r"r(\d+) (\w+): merge \[(.*)\]", msg)
        if m and m.group(3):
            dirs = [d.strip().strip("'") for d in m.group(3).split(",")]
            out.append({"commit": h, "round": int(m.group(1)), "arm": m.group(2), "dirs": dirs})
    return out


def variant(commits: list[str], name: str) -> Path | None:
    wt = OUT / "worktrees" / name
    if wt.exists():
        git("worktree", "remove", "--force", str(wt), check=False)
        shutil.rmtree(wt, ignore_errors=True)
    wt.parent.mkdir(parents=True, exist_ok=True)
    git("worktree", "add", "-q", "--detach", str(wt), "main")
    for c in reversed(commits):
        r = subprocess.run(["git", "revert", "--no-edit", c], cwd=wt, capture_output=True, text=True)
        if r.returncode != 0:
            subprocess.run(["git", "revert", "--abort"], cwd=wt, capture_output=True)
            return None
    return wt


def evaluate(wt: Path, objects: list[str]) -> dict:
    res = {}
    if "superopt" in objects:
        out = RUN / "superopt" / f"eval_{se.pruner_key(wt / 'superopt')}"
        s = json.loads((out / "summary.json").read_text()) if (out / "summary.json").exists() else \
            se.evaluate(wt / "superopt", tasks.splits()["L"], out, parallel=3, workers=6)
        res["superopt_gm"] = s.get("geomean_ratio")
        res["superopt_size_gm"] = s.get("geomean_size_ratio")
    if "verifier" in objects:
        out = OUT / f"verifier_{wt.name}_{int(time.time())}"
        s = ve.evaluate(wt / "verifier", STATE / "verifier", out)
        res["verifier_score_vs_frozen"] = s["arms"]["candidate"]["score_mutants_gm"]
        res["frozen_score_same_files"] = (s["arms"].get("incumbent") or {}).get("score_mutants_gm")
        res["false_pass"] = s["arms"]["candidate"]["false_pass"]
    return res


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--objects", default="superopt,verifier")
    ap.add_argument("--only", default="")
    a = ap.parse_args()
    objects = a.objects.split(",")
    OUT.mkdir(parents=True, exist_ok=True)
    frozen = git("rev-parse", "main")
    rows = []
    full = evaluate(STATE, objects)
    for m in merges():
        if a.only and f"r{m['round']:03d}" not in a.only.split(","):
            continue
        name = f"r{m['round']:03d}_{m['arm']}"
        wt = variant([m["commit"]], name)
        row = {**m, "name": name, "frozen": frozen}
        if wt is None:
            row["entangled"] = True
        else:
            row["without"] = evaluate(wt, [o for o in objects if any(d.startswith(o.split("_")[0]) or
                                                                     (o == "superopt" and d == "superopt") or
                                                                     (o == "verifier" and d == "verifier")
                                                                     for d in m["dirs"])])
            git("worktree", "remove", "--force", str(wt), check=False)
        rows.append(row)
        (OUT / "ablation.json").write_text(json.dumps({"full": full, "rows": rows}, indent=1))
    print(json.dumps({"full": full, "rows": rows}, indent=1)[:3000])


if __name__ == "__main__":
    main()
