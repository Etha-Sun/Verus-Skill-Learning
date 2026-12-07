#!/usr/bin/env python3
"""Oracle premise-selection bound for one function's Verus queries (Shake-style).

Takes the SMT log Verus writes for a file, keeps the module context that is
live at the target function's queries plus those queries, names every
assertion, asks Z3 for a (minimized) unsat core, then re-solves with only the
core assertions. The core cost is what a perfect context pruner could reach on
the same proof text: nothing in the proof changes, only irrelevant axioms
(definitions, lemma ensures, prelude, earlier facts) are dropped.

  python3 verus-speed/core_bound.py FILE.rs TARGET_FN [--seed 0]
Prints {"full": rlimit, "core": rlimit, "ratio", "n_asserts", "n_core", ...}.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts/proof_time"))
from measure_candidates import DEFAULT_VERUS, verus_env  # noqa: E402

Z3 = DEFAULT_VERUS.parent / "z3"
RL = re.compile(r":rlimit-count\s+(\d+)")


def sexprs(text: str):
    """Yield top-level s-expressions and comment lines, in order."""
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c.isspace():
            i += 1
        elif c == ";":
            j = text.find("\n", i)
            j = n if j < 0 else j
            yield text[i:j]
            i = j
        elif c == "(":
            depth, j = 0, i
            while j < n:
                ch = text[j]
                if ch == "|":
                    j = text.index("|", j + 1)
                elif ch == '"':
                    j += 1
                    while text[j] != '"' or (j + 1 < n and text[j + 1] == '"'):
                        j += 2 if text[j] == '"' else 1
                elif ch == ";":
                    j = text.find("\n", j)
                    continue
                elif ch == "(":
                    depth += 1
                elif ch == ")":
                    depth -= 1
                    if depth == 0:
                        break
                j += 1
            yield text[i:j + 1]
            i = j + 1
        else:
            j = text.find("\n", i)
            j = n if j < 0 else j
            i = j


def select(log: str, target: str) -> tuple[list[str], list[str]] | None:
    """(context commands live at the target's first push, the target's block)."""
    ctx: list[str] = []
    stack: list[list[str]] = []
    owner, block, found = None, None, None
    for e in sexprs(log):
        if e.startswith(";"):
            m = re.match(r";; Function-Def (\S+)", e)
            if m:
                owner = m.group(1)
            continue
        if e.startswith("(get-info"):
            continue
        if e == "(push)":
            stack.append([])
            if len(stack) == 1:
                block = [] if owner and owner.split("::")[-1] == target else None
            continue
        if e == "(pop)":
            stack.pop()
            if not stack and block is not None:
                found = (list(ctx), block)
                break
            continue
        if stack:
            stack[-1].append(e)
            if block is not None:
                block.append(e)
        else:
            ctx.append(e)
    return found


def script(ctx: list[str], block: list[str], keep: set[str] | None, name: bool, core: bool) -> tuple[str, int]:
    out, k = [], 0
    if core:
        out += ["(set-option :produce-unsat-cores true)", "(set-option :smt.core.minimize true)"]
    for part, cmds in (("c", ctx), ("b", block)):
        for e in cmds:
            if e.startswith("(assert"):
                nm = f"__{part}{k}"
                k += 1
                if keep is not None and part == "c" and nm not in keep:
                    continue
                if name:
                    body = e[len("(assert"):-1].strip()
                    e = f"(assert (! {body} :named {nm}))"
            elif e.startswith("(set-option :rlimit"):
                e = "(set-option :rlimit 0)" if core else e
            elif e == "(check-sat)":
                e = "(check-sat)\n(get-unsat-core)" if core else "(check-sat)\n(get-info :all-statistics)"
            out.append(e)
    return "\n".join(out) + "\n", k


def z3(text: str, timeout: int) -> str:
    p = subprocess.run([str(Z3), "-in"], input=text, capture_output=True, text=True, timeout=timeout)
    return p.stdout + p.stderr


def bound(src: str, target: str, timeout: int = 900, seed: int = 0) -> dict:
    with tempfile.TemporaryDirectory(prefix="corebd-") as tmp:
        (Path(tmp) / "candidate.rs").write_text(src)
        subprocess.run([str(DEFAULT_VERUS), "candidate.rs", "--log", "smt", "--log-dir", "lg",
                        "--smt-option", f"smt.random_seed={seed}"],
                       cwd=tmp, env=verus_env(), capture_output=True, timeout=timeout)
        res = None
        for log in sorted((Path(tmp) / "lg").glob("*.smt2")):
            res = select(log.read_text(), target)
            if res:
                break
    if not res:
        return {"error": "target query not found"}
    ctx, block = res
    full_s, n = script(ctx, block, None, False, False)
    out = z3(full_s, timeout)
    full = [int(x) for x in RL.findall(out)]
    if "unsat" not in out.split():
        return {"error": "full query not unsat", "out": out[-300:]}
    core_s, _ = script(ctx, block, None, True, True)
    out = z3(core_s, timeout)
    names = set(re.findall(r"__c\d+", out.split("unsat", 1)[-1])) if "unsat" in out else None
    if names is None:
        return {"error": "core query not unsat", "out": out[-300:]}
    red_s, _ = script(ctx, block, names, False, False)
    out = z3(red_s, timeout)
    red = [int(x) for x in RL.findall(out)]
    ok = out.split().count("unsat") == block.count("(check-sat)")
    n_ctx = sum(1 for e in ctx if e.startswith("(assert"))
    return {"full": full[-1] if full else None, "core": red[-1] if (red and ok) else None,
            "ratio": (red[-1] / full[-1]) if (red and full and ok) else None,
            "n_ctx_asserts": n_ctx, "n_core": len(names), "core_reduced_ok": ok}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("file", type=Path)
    ap.add_argument("target")
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()
    print(json.dumps(bound(a.file.read_text(), a.target, seed=a.seed)))


if __name__ == "__main__":
    main()
