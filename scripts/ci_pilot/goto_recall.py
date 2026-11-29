#!/usr/bin/env python3
"""Recall and skip rate of the goto-diff impact predictor.

For each commit with a prediction file (goto_impact*.sh output) and replay
results: a harness is broken if it passed in the unmodified tree and did
not pass (and did not time out) in the start tree. A harness is predicted
if goto-diff reports a changed function or its goto build failed.

Usage: goto_recall.py NAME IMPACT_DIR RESULTS_DIR
"""
import sys
from pathlib import Path

name, imp, res = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
load = lambda p: dict(l.split()[:2] for l in p.read_text().splitlines() if l.strip())
t = dict(commits=0, broken=0, caught=0, harness_runs=0, predicted=0); missed = []
for f in sorted(imp.glob("*.txt")):
    s = f.stem
    b, st = res / f"{s}.base.results", res / f"{s}.strip.results"
    if not (b.exists() and st.exists()):
        continue
    pred = load(f); ba, sr = load(b), load(st)
    if not pred:
        continue
    t["commits"] += 1; t["harness_runs"] += len(pred)
    hit = {h for h, v in pred.items() if v != "unchanged"}
    t["predicted"] += len(hit)
    for h, v in ba.items():
        if v == "SUCCESS" and sr.get(h, "missing") not in ("SUCCESS", "TIMEOUT"):
            t["broken"] += 1
            if h in hit or h not in pred:
                t["caught"] += 1
            else:
                missed.append((s, h))
print(name, t, "skippable %.3f" % (1 - t["predicted"] / max(1, t["harness_runs"])), "missed", missed)
