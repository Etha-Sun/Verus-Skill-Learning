#!/usr/bin/env python3
"""Re-judge replay_anvil.sh records using only the CI targets that are active
(not commented out) in each commit's own ci.yml.
Usage: replay_anvil_active.py REPO FILE.jsonl ...   (prints corrected records as JSON lines to stdout with --emit)"""
import json, re, subprocess, sys
from collections import Counter
repo, files = sys.argv[1], [f for f in sys.argv[2:] if f != "--emit"]
emit = "--emit" in sys.argv
def active(sha):
    y = subprocess.run(["git", "-C", repo, "show", f"{sha}:.github/workflows/ci.yml"], capture_output=True, text=True).stdout
    return {re.search(r"\./build\.sh (\S+)\.rs", l).group(1) for l in y.splitlines()
            if not l.lstrip().startswith("#") and re.search(r"\./build\.sh (\S+)\.rs", l)}
ok = lambda d: all(v[0] == 0 for v in d.values())
c = Counter()
for f in files:
    for line in open(f):
        r = json.loads(line)
        if r["strip"] is not None:
            full = subprocess.run(["git", "-C", repo, "rev-parse", r["sha"]], capture_output=True, text=True).stdout.strip()
            act = active(full)
            r["strip"] = {k: v for k, v in r["strip"].items() if k in act}
            r["base"] = {k: v for k, v in r["base"].items() if k in act}
        if r["strip"] is None: o = "no_proof_edit_to_existing_fn"
        elif not ok(r["base"]): o = "baseline_fails"
        elif ok(r["strip"]): o = "old_proofs_still_pass"
        elif any(v[2] > 0 for v in r["strip"].values()): o = "verification_fails"
        else: o = "compile_fails"
        c[o] += 1
        if emit: print(json.dumps(r))
if not emit: print(dict(c))
