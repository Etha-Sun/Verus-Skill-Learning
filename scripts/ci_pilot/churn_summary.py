#!/usr/bin/env python3
"""Summarise churn.py output. Usage: churn_summary.py FILE.jsonl ..."""
import json, sys, statistics as st
for p in sys.argv[1:]:
    rows = [json.loads(l) for l in open(p)]
    v = [r for r in rows if r["verus_files"]]
    def tot(r, k):
        ks = ("proof", "lemma_sig") if k == "proof" else (k,)
        return sum(r["add"].get(x, 0) + r["del"].get(x, 0) for x in ks)
    ex = [r for r in v if r["exec_edit_existing_fn"]]
    exp = [r for r in ex if r["proof_edit_existing_fn"]]
    exs = [r for r in ex if r["spec_edit_existing_fn"]]
    pr_only = [r for r in v if tot(r, "proof") and not tot(r, "exec") and not tot(r, "spec")]
    P = sum(tot(r, "proof") for r in v); E = sum(tot(r, "exec") for r in v); S = sum(tot(r, "spec") for r in v)
    ratios = [tot(r, "proof") / tot(r, "exec") for r in v if tot(r, "exec")]
    print(p.split("/")[-1])
    print(f"  commits {len(rows)}, touching verus files {len(v)}")
    print(f"  churned lines: exec {E}, spec {S}, proof {P}; proof/exec {P/max(E,1):.2f}, median per-commit {st.median(ratios) if ratios else 0:.2f}")
    print(f"  commits editing exec lines of existing fns: {len(ex)}; of those also editing proof lines: {len(exp)} ({100*len(exp)/max(len(ex),1):.0f}%), also spec: {len(exs)} ({100*len(exs)/max(len(ex),1):.0f}%)")
    print(f"  proof-only commits (no exec/spec line changed): {len(pr_only)} ({100*len(pr_only)/max(len(v),1):.0f}% of verus commits)")
