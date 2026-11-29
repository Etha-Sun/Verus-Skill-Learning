#!/usr/bin/env python3
"""Summarise replay_anvil.sh records. Usage: replay_anvil_summary.py FILE.jsonl ..."""
import json, sys
from collections import Counter
rows = [json.loads(l) for p in sys.argv[1:] for l in open(p)]
c = Counter()
def ok(d): return all(v[0] == 0 for v in d.values())
for r in rows:
    if r["strip"] is None:
        o = "no_proof_edit_to_existing_fn"
    elif not ok(r["base"]):
        o = "baseline_fails"
    elif ok(r["strip"]):
        o = "old_proofs_still_pass"
    elif any(v[2] > 0 for v in r["strip"].values()):
        o = "verification_fails"
    else:
        o = "compile_fails"
    c[o] += 1
    if r["strip"] is not None:
        bad = {k: v for k, v in r["strip"].items() if v[0] != 0}
        bb = {k: v for k, v in r["base"].items() if v[0] != 0}
        print(r["sha"], o, "hunks", r["hunks_reverted"], "proof_lines", r["proof_lines_reverted"],
              "strip_bad", bad, "base_bad", bb)
print(len(rows), dict(c))
