#!/usr/bin/env python3
"""Conservative proof-only edit guard (local substitute for Lynette).

Checks that `new` differs from `ref` only in proof content:
  * every fn in `ref` still exists with an identical header (attributes,
    signature, requires/ensures/decreases), compared modulo whitespace;
  * spec fn bodies are identical; exec fn bodies are identical after removing
    proof blocks and assert statements;
  * proof fn bodies may change freely;
  * new fns must be `proof fn` lemmas;
  * text outside fn items is identical apart from `use` / `broadcast use` lines;
  * no new assume/admit/external_body/external/rlimit attributes appear.

It errs on the side of rejecting. It is not a full Rust parser.
"""
from __future__ import annotations

import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

FN_RE = re.compile(
    r"(?m)^[ \t]*((?:#\[[^\]]*\]\s*|#!\[[^\]]*\]\s*)*)"            # attributes
    r"((?:pub(?:\([^)]*\))?\s+)?(?:(?:open|closed|uninterp)\s+)*"
    r"(?:(?:spec|proof|exec)(?:\(checked\))?\s+)?(?:const\s+|unsafe\s+|broadcast\s+)*fn\s+(\w+))"
)
FORBIDDEN = [r"\bassume\s*\(", r"\badmit\s*\(", r"external_body", r"verifier::external\b",
             r"verifier\(external\)", r"verifier::rlimit", r"verifier\(rlimit",
             r"assume_specification", r"\bunsafe\b"]
SPINOFF = r"#\s*\[\s*verifier\s*(::\s*spinoff_prover|\(\s*spinoff_prover\s*\))\s*\]"


_CHAR_LIT = re.compile(r"'(?:\\(?:x[0-9a-fA-F]{2}|u\{[0-9a-fA-F]{1,6}\}|.)|[^\\'\n])'")


_BRACES = re.compile(r"[{}]")
_INTERESTING = re.compile(r"[/\"'rb]")


def _scan(s: str):
    """Yield (kind, start, end) for comments ('c') and string/char literals ('l').
    Handles nested block comments, raw strings (r"..", r#".."#, br".."), byte
    strings, escapes and char literals (a lifetime such as `'a` is not a literal)."""
    i, n = 0, len(s)
    while i < n:
        nxt = _INTERESTING.search(s, i)
        if not nxt:
            return
        i = nxt.start()
        c = s[i]
        if c == "/" and s.startswith("//", i):
            j = s.find("\n", i)
            j = n if j < 0 else j
            yield ("c", i, j)
            i = j
        elif c == "/" and s.startswith("/*", i):
            depth, j = 1, i + 2
            while j < n and depth:
                if s.startswith("/*", j):
                    depth, j = depth + 1, j + 2
                elif s.startswith("*/", j):
                    depth, j = depth - 1, j + 2
                else:
                    j += 1
            yield ("c", i, j)
            i = j
        elif c in "rb" and (i == 0 or not (s[i - 1].isalnum() or s[i - 1] == "_")):
            m = re.match(r'(?:br|rb|r)(#*)"', s[i:])
            if m:
                close = '"' + m.group(1)
                j = s.find(close, i + m.end())
                j = n if j < 0 else j + len(close)
                yield ("l", i, j)
                i = j
            elif s.startswith('b"', i):
                j = i + 2
                while j < n and s[j] != '"':
                    j += 2 if s[j] == "\\" else 1
                yield ("l", i, min(j + 1, n))
                i = j + 1
            else:
                i += 1
        elif c == '"':
            j = i + 1
            while j < n and s[j] != '"':
                j += 2 if s[j] == "\\" else 1
            yield ("l", i, min(j + 1, n))
            i = j + 1
        elif c == "'":
            m = _CHAR_LIT.match(s, i)
            if m:
                yield ("l", i, m.end())
                i = m.end()
            else:
                i += 1  # lifetime or label
        else:
            i += 1


def strip_comments(s: str) -> str:
    """Remove comments (string and char literals are kept intact)."""
    out, last = [], 0
    for kind, a, b in _scan(s):
        if kind == "c":
            out.append(s[last:a])
            out.append(" ")
            last = b
    out.append(s[last:])
    return "".join(out)


def mask(s: str) -> str:
    """Same-length copy of `s` with every comment and literal replaced by `_`,
    so bracket and keyword scans never see text inside a string or char."""
    out, last = [], 0
    for _kind, a, b in _scan(s):
        out.append(s[last:a])
        out.append("_" * (b - a))
        last = b
    out.append(s[last:])
    return "".join(out)


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def match_brace(s: str, i: int, m: str | None = None) -> int:
    """Index just past the brace block opening at s[i] == '{' (literals and
    comments are skipped; `m` is mask(s) when the caller has it)."""
    m = mask(s) if m is None else m
    depth = 0
    for x in _BRACES.finditer(m, i):
        if x.group() == "{":
            depth += 1
        else:
            depth -= 1
            if depth == 0:
                return x.end()
    raise ValueError("unbalanced braces")


# a brace block at depth 0 of a fn header is an expression (part of a
# requires/ensures/decreases clause such as `if c { a } else { b }` or
# `match x { .. }`), not the fn body, when one of these follows it
_EXPR_FOLLOW = re.compile(
    r"(else|as|is|matches|requires|ensures|recommends|decreases|opens_invariants|"
    r"no_unwind|returns|when|via|with)\b|[,{.&|=<>!+\-*/%?^)\]]")


def items(text: str):
    """Yield (name, mode, header, body, start, end) for every fn with a body."""
    out = []
    mtext = mask(text)
    for m in FN_RE.finditer(mtext):
        start = m.start()
        sig_kw = m.group(2)
        mode = "proof" if re.search(r"\bproof\b", sig_kw) else (
            "spec" if re.search(r"\bspec\b", sig_kw) else "exec")
        # find body: first '{' at paren depth 0 after the name, skipping
        # brace blocks belonging to requires/ensures expressions is hard; we
        # take the first '{' that follows a line break or ')' / type at depth 0.
        j = m.end()
        par = 0
        body_start = None
        while j < len(mtext):
            c = mtext[j]
            if c in "([":
                par += 1
            elif c in ")]":
                par -= 1
            elif c == ";" and par == 0:
                break  # declaration without body
            elif c == "{" and par == 0:
                e = match_brace(text, j, mtext)
                if _EXPR_FOLLOW.match(mtext[e:].lstrip()):
                    j = e  # block inside a clause expression: keep scanning
                    continue
                body_start = j
                break
            j += 1
        if body_start is None:
            out.append((m.group(3), mode, norm(text[start:j]), "", start, j))
            continue
        end = match_brace(text, body_start, mtext)
        out.append((m.group(3), mode, norm(text[start:body_start]), text[body_start:end], start, end))
    # drop fns nested inside other fns (keep outermost)
    out.sort(key=lambda t: t[4])
    keep, last_end = [], -1
    for it in out:
        if it[4] >= last_end:
            keep.append(it)
            last_end = it[5]
    return keep


class Unbalanced(ValueError):
    pass


def strip_proof(body: str) -> str:
    """Remove proof blocks and assert / ghost statements from an exec body.
    Scans run on a literal-masked copy; a ghost statement whose brackets do not
    balance raises Unbalanced (the caller rejects the body)."""
    s = body
    while True:
        ms = mask(s)
        m = re.search(r"\bproof\s*\{", ms)
        if not m:
            break
        e = match_brace(s, m.end() - 1, ms)
        s = s[: m.start()] + s[e:]
    ms = mask(s)
    out = []
    i = 0
    for m in re.finditer(r"\bassert\b|\blet\s+(ghost|tracked)\b|\bbroadcast\s+use\b"
                         r"|\b(hide|reveal|reveal_with_fuel)\s*\(", ms):
        if m.start() < i:
            continue
        if m.group(2) and ms[: m.start()].rstrip()[-1:] not in (";", "{", "}"):
            # hide/reveal only count as ghost statements at statement start, so an
            # exec method call such as `x.hide(..)` is never stripped
            continue
        # skip to end of statement: matching ';' at depth 0, or the '}' closing a
        # `by { .. }` block when no ';' follows (Verus accepts both), so the scan
        # never swallows the next statement or the enclosing block's brace
        j, stack = m.start(), []
        pairs = {")": "(", "]": "[", "}": "{"}
        while j < len(ms):
            c = ms[j]
            if c in "({[":
                stack.append(c)
            elif c in ")]":
                if not stack or stack[-1] != pairs[c]:
                    raise Unbalanced(f"unbalanced '{c}' in ghost statement")
                stack.pop()
            elif c == "}":
                if not stack:
                    j -= 1  # end of the enclosing block
                    break
                if stack[-1] != "{":
                    raise Unbalanced("unbalanced '}' in ghost statement")
                stack.pop()
                if not stack:
                    k = len(ms[j + 1:]) - len(ms[j + 1:].lstrip())
                    if ms[j + 1 + k: j + 2 + k] == ";":
                        j += 1 + k
                    break
            elif c == ";" and not stack:
                break
            j += 1
        if stack:
            raise Unbalanced("ghost statement does not end")
        out.append(s[i: m.start()])
        i = j + 1
    out.append(s[i:])
    return norm("".join(out))


def _strip_or_none(body: str):
    try:
        return strip_proof(body)
    except (Unbalanced, ValueError):
        return None


def outside(text: str, its) -> str:
    parts, i = [], 0
    for it in its:
        parts.append(text[i: it[4]])
        i = it[5]
    parts.append(text[i:])
    lines = [l for l in "".join(parts).splitlines()
             if not re.match(r"\s*(broadcast\s+)?use\b", l)]
    return norm("\n".join(lines))


def check(ref_text: str, new_text: str) -> list[str]:
    # spinoff_prover only changes how the query is sent to Z3, never what is
    # proved, so adding or removing it is a proof-only change.
    ref, new = (re.sub(SPINOFF, "", strip_comments(t)) for t in (ref_text, new_text))
    errs = []
    for pat in FORBIDDEN:
        if len(re.findall(pat, new)) > len(re.findall(pat, ref)):
            errs.append(f"new forbidden construct: {pat}")
    try:
        ri, ni = items(ref), items(new)
    except ValueError as e:
        return errs + [f"cannot parse: {e}"]
    rmap, nmap = defaultdict(list), defaultdict(list)
    for it in ri:
        rmap[it[0]].append(it)
    for it in ni:
        nmap[it[0]].append(it)
    for name, rs in rmap.items():
        ns = nmap.get(name, [])
        if len(ns) < len(rs):
            errs.append(f"fn removed: {name}")
            continue
        for r in rs:
            cands = [n for n in ns if n[2] == r[2]]
            if not cands:
                errs.append(f"header changed: {name}")
                continue
            if r[1] == "proof":
                continue
            if r[1] == "spec" and not any(norm(n[3]) == norm(r[3]) for n in cands):
                errs.append(f"spec body changed: {name}")
            if r[1] == "exec" and not any(
                    _strip_or_none(n[3]) is not None and _strip_or_none(n[3]) == _strip_or_none(r[3])
                    for n in cands):
                errs.append(f"exec body changed: {name}")
    for name, ns in nmap.items():
        extra = len(ns) - len(rmap.get(name, []))
        if extra > 0:
            new_modes = Counter(n[1] for n in ns) - Counter(r[1] for r in rmap.get(name, []))
            if any(mode != "proof" for mode in new_modes.elements()):
                errs.append(f"new non-proof fn: {name}")
    if outside(ref, ri) != outside(new, ni):
        errs.append("non-fn text changed")
    return errs


if __name__ == "__main__":
    e = check(Path(sys.argv[1]).read_text(), Path(sys.argv[2]).read_text())
    print("OK" if not e else "\n".join(e))
    sys.exit(1 if e else 0)
