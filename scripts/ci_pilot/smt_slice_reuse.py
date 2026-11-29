#!/usr/bin/env python3
"""Dependency-sliced query fingerprints for Verus SMT logs.

For each verified function (a `(push) ... (pop)` block after
`;; Function-Def <name>`), the sliced fingerprint hashes the block plus only
the context commands reachable from the block's symbols: start with the
symbols the block mentions; repeatedly add every context command (declare,
define, assert) that mentions a reachable symbol, and add all of its
symbols. Context commands outside this closure share no symbol with the
query, so (for consistent axioms) they cannot make it unsat.

Compares two log directories and reports, per function, whether the exact
query (z3cache-style) and the sliced query are unchanged.

Usage: smt_slice_reuse.py OLD_DIR NEW_DIR [--failed SUBSTR ...]
"""
import argparse, hashlib, re
from pathlib import Path

TOK = re.compile(r"\|[^|]*\||[^\s()]+")
BUILTIN = set("""assert declare-fun declare-const declare-sort declare-datatypes declare-datatype
define-fun define-sort define-fun-rec forall exists let ! and or not => = ite true false Int Bool Real
distinct + - * div mod < <= > >= check-sat push pop set-option get-info :pattern :qid :skolemid
:weight :named Array select store _ as par match""".split())

def commands(text):
    """Split SMT text into top-level commands, dropping comments and rlimit options."""
    out, buf, depth = [], [], 0
    for raw in text.splitlines():
        line = raw.split(";", 1)[0] if not raw.lstrip().startswith(";") else ""
        if not line.strip():
            continue
        buf.append(line)
        for t in re.findall(r"\|[^|]*\||[()]", line):
            if t == "(": depth += 1
            elif t == ")": depth -= 1
        if depth == 0:
            cmd = " ".join(" ".join(buf).split()); buf = []
            if not cmd.startswith("(set-option :rlimit"):
                out.append(cmd)
    return out

def syms(cmd):
    return {t for t in TOK.findall(cmd) if t not in BUILTIN and not re.fullmatch(r"-?\d+(\.\d+)?|#[xb][0-9a-fA-F]+|:\S+", t)}

BACKGROUND = set()  # symbols declared before ";; MODULE": Verus prelude, identical across versions

def parse(path):
    text = path.read_text(errors="replace")
    pre = text.split(";; MODULE", 1)[0]
    for c in commands(pre):
        BACKGROUND.update(syms(c))
    names = re.findall(r"^;; Function-Def (.+)$", text, re.M)
    cmds = commands(text)
    ctx, queries, i, k = [], {}, 0, 0
    while i < len(cmds):
        c = cmds[i]
        if c == "(push)":
            j, depth, block = i + 1, 1, []
            while j < len(cmds) and depth:
                if cmds[j] == "(push)": depth += 1
                elif cmds[j] == "(pop)": depth -= 1
                if depth: block.append(cmds[j])
                j += 1
            name = names[k] if k < len(names) else f"anon{k}"; k += 1
            while name in queries: name += "'"
            queries[name] = (list(ctx), block)
            i = j; continue
        ctx.append(c); i += 1
    return queries

FUEL = re.compile(r"\(fuel_bool fuel%([^\s()]+)\)")

def owner(cmd):
    """Symbols a command defines, if it is a definition (conservative extension)."""
    if cmd.startswith("(assert") and ":pattern" in cmd:
        # a quantified axiom only fires on terms matching its triggers: treat the
        # trigger head symbols as the symbols it constrains
        heads = set(re.findall(r":pattern \(\(([^\s()]+)", cmd)) | set(re.findall(r":pattern \(\([^()]*?\(([^\s()]+)", cmd))
        heads -= BACKGROUND
        if heads:
            return heads
    m = FUEL.search(cmd)
    if m and cmd.startswith("(assert"):
        base = m.group(1).rstrip(".")
        return {s for s in syms(cmd) if s.startswith(base)} | {"fuel%" + m.group(1)}
    m = re.match(r"\((?:declare-fun|declare-const|define-fun|define-fun-rec|declare-sort) (\S+)", cmd)
    if m:
        return {m.group(1)}
    return None

def fingerprints(ctx, block):
    exact = hashlib.sha256(("\n".join(ctx) + "\n#\n" + "\n".join(block)).encode()).hexdigest()
    csyms = [syms(c) - BACKGROUND for c in ctx]
    owners = [owner(c) for c in ctx]
    reach = (set().union(*(syms(b) for b in block)) - BACKGROUND) if block else set()
    keep = [False] * len(ctx); changed = True
    while changed:
        changed = False
        for n, s in enumerate(csyms):
            if keep[n]:
                continue
            o = owners[n]
            # a definition is needed only if a symbol it defines is reachable;
            # any other axiom is kept if it mentions a reachable symbol
            if (o is not None and o & reach) or (o is None and s & reach):
                keep[n] = True; reach |= s; changed = True
    sliced = hashlib.sha256(("\n".join(c for c, kp in zip(ctx, keep) if kp) + "\n#\n" + "\n".join(block)).encode()).hexdigest()
    return exact, sliced, sum(keep), len(ctx)

def load(d):
    out = {}
    for f in sorted(Path(d).glob("*.smt2")):
        for name, (ctx, block) in parse(f).items():
            out[f"{f.stem}::{name}"] = fingerprints(ctx, block)
    return out

ap = argparse.ArgumentParser()
ap.add_argument("old"); ap.add_argument("new"); ap.add_argument("--failed", nargs="*", default=[])
a = ap.parse_args()
A, B = load(a.old), load(a.new)
both = sorted(set(A) & set(B))
ex = [k for k in both if A[k][0] == B[k][0]]
sl = [k for k in both if A[k][1] == B[k][1]]
kept = [B[k][2] / max(B[k][3], 1) for k in both]
print(f"common functions {len(both)} (old {len(A)}, new {len(B)})")
print(f"exact-query reuse  {len(ex)} ({len(ex)/len(both):.1%})")
print(f"sliced-query reuse {len(sl)} ({len(sl)/len(both):.1%})")
print(f"mean share of context kept by the slice {sum(kept)/len(kept):.1%}")
print("re-check under slicing:", [k.split("::")[-1][-70:] for k in both if k not in set(sl)][:15])
for f in a.failed:
    for k in both:
        if f in k:
            print("failed-fn", k.split("::")[-1][-70:], "exact_same", A[k][0] == B[k][0], "sliced_same", A[k][1] == B[k][1])
