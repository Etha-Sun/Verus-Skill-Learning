#!/usr/bin/env python3
"""Compare strip/base CBMC replay results and test a Makefile-based impact predictor.

Per commit C (s2n-tls layout):
- broken  = harnesses SUCCESS in base but not in strip (proof edits needed)
- predicted = harnesses whose proof dir changed in C, or whose Makefile lists
  (PROJECT_SOURCES/PROOF_SOURCES) a .c file changed in C; any changed header
  under the library marks every harness (conservative)
- reports recall of predicted over broken and the fraction of harnesses the
  predictor would let a CI skip.

Usage: cbmc_impact.py REPO OUT_DIR COMMITS_FILE
"""
import os, re, subprocess, sys

def git(repo, *a):
    return subprocess.run(["git", "-C", repo, *a], capture_output=True, text=True, errors="replace").stdout

def load(p):
    d = {}
    if not os.path.exists(p):
        return None
    for line in open(p):
        f = line.split()
        if f:
            d[f[0]] = f[1]
    return d

def deps(repo, sha, harness):
    mk = git(repo, "show", f"{sha}:tests/cbmc/proofs/{harness}/Makefile")
    srcs = set()
    for m in re.finditer(r"\$\((SRCDIR|PROOF_SOURCE|PROOF_STUB)\)/(\S+\.c)", mk):
        base = {"SRCDIR": "", "PROOF_SOURCE": "tests/cbmc/sources/", "PROOF_STUB": "tests/cbmc/stubs/"}[m.group(1)]
        srcs.add(base + m.group(2))
    return srcs

repo, out, commits = sys.argv[1:4]
tot = {"commits": 0, "broken": 0, "caught": 0, "harness_runs": 0, "predicted_runs": 0, "all_marked": 0}
for c in open(commits).read().split():
    s = c[:10]
    st, ba = load(f"{out}/{s}.strip.results"), load(f"{out}/{s}.base.results")
    if st is None or ba is None:
        continue
    changed = git(repo, "diff", "--name-only", f"{c}^1", c).split()
    hdr = any(f.endswith(".h") and not f.startswith("tests/") for f in changed)
    pred = set()
    for h in ba:
        if hdr or any(f.startswith(f"tests/cbmc/proofs/{h}/") for f in changed) or deps(repo, c, h) & set(changed):
            pred.add(h)
    broken = {h for h, v in ba.items() if v == "SUCCESS" and st.get(h) != "SUCCESS"}
    base_bad = sorted(h for h, v in ba.items() if v != "SUCCESS")
    tot["commits"] += 1; tot["broken"] += len(broken); tot["caught"] += len(broken & pred)
    tot["harness_runs"] += len(ba); tot["predicted_runs"] += len(pred); tot["all_marked"] += hdr
    print(s, "broken", sorted(broken), "missed", sorted(broken - pred), "predicted", len(pred), "/", len(ba),
          "header_change" if hdr else "", "base_not_ok", base_bad[:4])
print(tot)
if tot["harness_runs"]:
    print("recall", tot["caught"], "/", tot["broken"], "skippable fraction",
          round(1 - tot["predicted_runs"] / tot["harness_runs"], 3))
