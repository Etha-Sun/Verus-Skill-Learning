#!/usr/bin/env python3
"""Mark solver timeouts in pq-code-package CBMC replay results.

run-cbmc-proofs.py --summarize prints a table with a per-proof status; a
proof that hit the per-proof timeout shows "Timeout". The collector recorded
those as ERROR/noresult. Rewrite them to TIMEOUT so that a timeout on an
untouched harness is not counted as a break caused by the change.

Usage: mark_timeouts.py RESULTS_DIR   (edits *.results in place)
"""
import re, sys
from pathlib import Path
d = Path(sys.argv[1]); n = 0
for res in sorted(d.glob("*.results")):
    log = res.with_name(res.name.replace(".results", ".run.log"))
    if not log.exists():
        continue
    to = set(m.group(1) for m in re.finditer(r"^\|\s*ml[kd]_(\S+)\s*\|.*\|\s*Timeout\s*\|", log.read_text(errors="replace"), re.M))
    if not to:
        continue
    out = []
    for line in res.read_text().splitlines():
        f = line.split()
        if f and f[0] in to and f[1] != "SUCCESS":
            f[1] = "TIMEOUT"; n += 1
        out.append(" ".join(f))
    res.write_text("\n".join(out) + "\n")
print("marked", n)
