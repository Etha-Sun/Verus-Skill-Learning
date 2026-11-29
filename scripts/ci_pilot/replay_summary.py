#!/usr/bin/env python3
"""Print replay_seq.sh records. Usage: replay_summary.py FILE.jsonl ..."""
import json, sys
from collections import Counter
rows = [json.loads(l) for p in sys.argv[1:] for l in open(p)]
c = Counter()
for r in rows:
    if r["base_exit"] != 0:
        o = "baseline_fails"
    elif r["hunks_reverted"] == 0:
        o = "no_proof_edit_to_existing_fn"
    elif r["strip_exit"] == 0:
        o = "old_proofs_still_pass"
    elif r["strip_verus_errors"] > 0:
        o = "verification_fails"
    else:
        o = "compile_fails"
    c[o] += 1
    print(r["sha"], o, "base_verified", r["base_verified"], "hunks", r["hunks_reverted"],
          "proof_lines", r["proof_lines_reverted"], "verus_errors", r["strip_verus_errors"])
print(dict(c))
