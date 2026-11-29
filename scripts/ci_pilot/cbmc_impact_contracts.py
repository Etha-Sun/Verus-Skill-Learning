#!/usr/bin/env python3
"""Contract-aware impact prediction for mlkem-native CBMC replays.

Each harness checks one function f (CHECK_FUNCTION_CONTRACTS) and replaces
its callees g by their contracts (USE_FUNCTION_CONTRACTS). A change to C can
only affect the harness if it changes f (body or contract), the contract of
some g, the harness directory, or shared proof infrastructure
(proofs/cbmc/*.common, include/, or a macro/type header line outside any
function). This script maps diff hunks to enclosing C functions, predicts
the affected harnesses, and compares with the harnesses that broke
(SUCCESS in base, not in strip).

Usage: cbmc_impact_contracts.py REPO OUT_DIR COMMITS_FILE
"""
import os, re, subprocess, sys

HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
FN_RE = re.compile(r"^(?:static\s+|MLK_[A-Z_]+\s+|inline\s+)*[\w\s\*]+?\b(mlk_\w+|\w+)\s*\(")
CONTRACT_RE = re.compile(r"__contract__\s*\(")

def git(repo, *a):
    return subprocess.run(["git", "-C", repo, *a], capture_output=True, text=True, errors="replace").stdout

def owners(text):
    """For each line: (function name or None, 'contract'|'body'|'decl'|None)."""
    out, cur, kind, depth, cdepth = [], None, None, 0, 0
    for line in text.split("\n"):
        s = line.strip()
        if depth == 0 and cdepth == 0:
            m = FN_RE.match(line) if line and not line[0].isspace() and not s.startswith(("#", "/", "*")) else None
            if m:
                cur, kind = m.group(1), "decl"
        if CONTRACT_RE.search(line) and depth == 0:
            kind = "contract"; cdepth = 0
        tag = (cur, kind)
        for ch in line:
            if kind == "contract" and depth == 0:
                if ch == "(": cdepth += 1
                elif ch == ")":
                    cdepth -= 1
                    if cdepth == 0: kind = "decl"
            elif ch == "{":
                depth += 1; kind = "body"
            elif ch == "}":
                depth -= 1
                if depth == 0: cur, kind = None, None
        if depth == 0 and kind == "decl" and s.endswith(";"):
            out.append(tag); cur, kind = None, None; continue
        out.append(tag)
    return out

def changes(repo, c):
    """Return (changed fn bodies, changed fn contracts, global_change flag, changed paths)."""
    parent = f"{c}^1"
    bodies, contracts, glob = set(), set(), False
    paths = git(repo, "diff", "--name-only", parent, c).split()
    why = []
    for path in paths:
        if path.startswith("proofs/cbmc/") and (path.endswith(".common") or "/include/" in path):
            glob = True; why.append(path)
        if not (path.startswith("mlkem/") and re.search(r"\.[ch]$", path)):
            continue
        old, new = git(repo, "show", f"{parent}:{path}"), git(repo, "show", f"{c}:{path}")
        oo, no = owners(old), owners(new)
        for line in git(repo, "diff", "-U0", parent, c, "--", path).splitlines():
            m = HUNK_RE.match(line)
            if not m: continue
            a, an = int(m.group(1)), int(m.group(2) if m.group(2) is not None else 1)
            b, bn = int(m.group(3)), int(m.group(4) if m.group(4) is not None else 1)
            O, N = old.split("\n"), new.split("\n")
            tags = [(oo[i], O[i]) for i in range(a - 1, a - 1 + an) if i < len(oo)] + \
                   [(no[i], N[i]) for i in range(b - 1, b - 1 + bn) if i < len(no)]
            for (fn, kind), text in tags:
                s = text.strip()
                if not s or s.startswith(("/*", "*", "//")):
                    continue  # comments and blank lines cannot change proofs
                if fn is None:
                    glob = True; why.append(f"{path}: {s[:50]}")  # macro, type, include
                elif kind == "contract":
                    contracts.add(fn)
                else:
                    bodies.add(fn)
    changes.why = why
    return bodies, contracts, glob, paths

def harnesses(repo, c):
    hs = {}
    for d in git(repo, "ls-tree", "-d", "--name-only", f"{c}:proofs/cbmc").split():
        mk = git(repo, "show", f"{c}:proofs/cbmc/{d}/Makefile")
        m = re.search(r"^CHECK_FUNCTION_CONTRACTS\s*=\s*(\S+)", mk, re.M)
        f = m.group(1) if m else None
        use = re.search(r"^USE_FUNCTION_CONTRACTS\s*=\s*(.*?)(?<!\\)$", mk, re.M | re.S)
        g = set(re.findall(r"\w+", use.group(1))) if use else set()
        if not f:
            m2 = re.search(r"^FUNCTION_NAME\s*=\s*(\S+)", mk, re.M)
            f = m2.group(1) if m2 else d
        hs[d] = (f, g)
    return hs

def load(p):
    return dict(l.split()[:2] for l in open(p) if l.strip()) if os.path.exists(p) else None

repo, out, commits = sys.argv[1:4]
T = {"commits": 0, "broken": 0, "caught": 0, "runs": 0, "pred": 0, "global": 0}
for c in open(commits).read().split():
    s = c[:10]
    st, ba = load(f"{out}/{s}.strip.results"), load(f"{out}/{s}.base.results")
    if st is None or ba is None:
        continue
    bodies, contracts, glob, paths = changes(repo, c)
    hs = harnesses(repo, c)
    pred = set()
    for d in ba:
        f, g = hs.get(d, (d, set()))
        if glob or f in bodies or f in contracts or (g & contracts) or any(p.startswith(f"proofs/cbmc/{d}/") for p in paths):
            pred.add(d)
    broken = {d for d, v in ba.items() if v == "SUCCESS" and st.get(d) != "SUCCESS"}
    T["commits"] += 1; T["broken"] += len(broken); T["caught"] += len(broken & pred)
    T["runs"] += len(ba); T["pred"] += len(pred); T["global"] += glob
    print(s, "broken", sorted(broken), "missed", sorted(broken - pred), "predicted", len(pred), "/", len(ba),
          "global" if glob else "", "contracts_changed", sorted(contracts)[:5])
print(T)
if T["runs"]:
    print("recall", T["caught"], "/", T["broken"], "skippable fraction", round(1 - T["pred"] / T["runs"], 3))
