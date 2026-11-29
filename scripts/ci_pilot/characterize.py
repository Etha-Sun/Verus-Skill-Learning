#!/usr/bin/env python3
"""Characterise packaged benchmark tasks: break kind, repair size, locality.

Per task: kind (compile/build/config/verification), failing units, size of
the human reference repair (changed lines, files, hunks) and of the code
change it responds to (start.patch). Prints a per-source table and medians.

Usage: characterize.py BENCHMARK_DIR
"""
import json, statistics as st, sys
from collections import Counter, defaultdict
from pathlib import Path

def patch_stats(p):
    files, hunks, lines = set(), 0, 0
    for l in p.read_text(errors="replace").splitlines():
        if l.startswith("diff --git "):
            files.add(l.split()[-1][2:])
        elif l.startswith("@@"):
            hunks += 1
        elif l[:1] in "+-" and not l.startswith(("+++", "---")):
            lines += 1
    return len(files), hunks, lines

rows = defaultdict(list)
for d in sorted(Path(sys.argv[1]).iterdir()):
    if not (d / "task.json").exists():
        continue
    m = json.loads((d / "task.json").read_text())
    rf, rh, rl = patch_stats(d / "reference.patch")
    sf, sh, sl = patch_stats(d / "start.patch")
    fu = m["failing_units"]
    nerr = sum(v.get("verus_errors", 0) for v in fu.values()) if isinstance(next(iter(fu.values()), None), dict) else None
    rows[m["source"]].append(dict(kind=m["kind"], units=len(fu), ref_files=rf, ref_hunks=rh, ref_lines=rl,
                                  change_files=sf, change_lines=sl, verus_errors=nerr))

med = lambda xs: st.median(xs) if xs else 0
print(f"{'source':12} {'n':>3}  kinds                                   ref lines (med/max)  ref files (med)  change lines (med)  failing units (med/max)")
allr = []
for s, rs in sorted(rows.items()):
    allr += rs
    k = Counter(r["kind"] for r in rs)
    print(f"{s:12} {len(rs):>3}  {str(dict(k)):40} {med([r['ref_lines'] for r in rs]):>6}/{max(r['ref_lines'] for r in rs):<6}"
          f"       {med([r['ref_files'] for r in rs]):>4}            {med([r['change_lines'] for r in rs]):>6}"
          f"              {med([r['units'] for r in rs]):>3}/{max(r['units'] for r in rs)}")
print("all", len(allr), dict(Counter(r["kind"] for r in allr)))
ratio = [r["ref_lines"] / max(r["change_lines"], 1) for r in allr]
print("median repair/change line ratio", round(med(ratio), 3))
small = sum(r["ref_lines"] <= 10 for r in allr)
print(f"reference repairs <= 10 changed lines: {small}/{len(allr)}")
ve = [r["verus_errors"] for r in allr if r["verus_errors"]]
if ve:
    print("Verus verification breaks: failing obligations per task", sorted(ve))
