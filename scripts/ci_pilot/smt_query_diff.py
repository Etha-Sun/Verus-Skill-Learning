#!/usr/bin/env python3
"""Per-function SMT query stability between two Verus runs (`--log smt`).

Each module log is a shared context (prelude, declarations, axioms, specs)
followed by one `(push) ... (pop)` block per verified function, preceded by
`;; Function-Def <name>`. For every function present in both runs, report:

  block_same   : its own push block is identical
  context_same : everything sent to Z3 before its push is identical
  query_same   : both (what an exact query cache such as z3cache can reuse)

Comments and rlimit options are ignored. Usage:
  smt_query_diff.py OLD_LOG_DIR NEW_LOG_DIR [--failed NAME ...]
"""
import argparse, hashlib, re
from pathlib import Path

def parse(path):
    out, ctx, name, block, depth = {}, hashlib.sha256(), None, None, 0
    for raw in path.read_text(errors="replace").splitlines():
        line = raw.strip()
        if line.startswith(";; Function-Def "):
            name = line[len(";; Function-Def "):]
            continue
        if not line or line.startswith(";") or line.startswith("(set-option :rlimit"):
            continue
        if line == "(push)":
            depth += 1
            if depth == 1:
                block = hashlib.sha256(); ctx_digest = ctx.copy().hexdigest()
                continue
        if line == "(pop)":
            depth -= 1
            if depth == 0 and block is not None:
                key = name or f"anon{len(out)}"
                while key in out:
                    key += "'"
                out[key] = (ctx_digest, block.hexdigest())
                block = None
                continue
        (block if block is not None else ctx).update((line + "\n").encode())
    return out

def load(d):
    q = {}
    for f in sorted(Path(d).glob("*.smt2")):
        for k, v in parse(f).items():
            q[f"{f.stem}::{k}"] = v
    return q

ap = argparse.ArgumentParser()
ap.add_argument("old"); ap.add_argument("new")
ap.add_argument("--failed", nargs="*", default=[])
a = ap.parse_args()
A, B = load(a.old), load(a.new)
both = sorted(set(A) & set(B))
bs = sum(A[k][1] == B[k][1] for k in both)
cs = sum(A[k][0] == B[k][0] for k in both)
qs = sum(A[k] == B[k] for k in both)
print(f"functions old {len(A)} new {len(B)} common {len(both)}")
print(f"block_same {bs} ({bs/len(both):.1%})  context_same {cs} ({cs/len(both):.1%})  query_same {qs} ({qs/len(both):.1%})")
mods = {}
for k in both:
    m = k.split("::")[0]
    mods.setdefault(m, [0, 0, 0]); mods[m][0] += 1; mods[m][1] += A[k][0] == B[k][0]; mods[m][2] += A[k][1] == B[k][1]
changed_ctx = sorted(m for m, v in mods.items() if v[1] < v[0])
print(f"modules {len(mods)}, with changed context {len(changed_ctx)}:", changed_ctx[:8])
blk = [k for k in both if A[k][1] != B[k][1]]
print(f"functions whose own block changed: {len(blk)}", blk[:10])
for f in a.failed:
    hits = [k for k in both if k.endswith(f)]
    for k in hits:
        print("failed", k, "block_same", A[k][1] == B[k][1], "context_same", A[k][0] == B[k][0])
