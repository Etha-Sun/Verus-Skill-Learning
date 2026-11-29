#!/usr/bin/env python3
"""Hoist `assert ... by { ... }` blocks into standalone proof lemmas.

Verus lowers `assert(P) by { B }` to a dead-end block inside the enclosing
function's SMT query (vir/src/ast_to_sst.rs, ExprX::AssertBy): B is proved
with every fact of that function in context. Hoisting B into

    proof fn lemma_hoisted_<f>_<k>(<params of f>) requires <requires of f> ensures P { B }

and replacing the block by a call proves the same P in a separate query whose
context is only the function's preconditions. This is the Verus analogue of
AXLE's have2lemma. The hoist is only offered when the block is syntactically
self-contained: it mentions no `let`-bound local, no `old(..)`, no `&mut` or
tracked parameter, and the function is not in a trait impl. Whether the lemma
then verifies is checked by Verus, never assumed.

  python3 verus-speed/assert_lemma.py list FILE            # candidate blocks
  python3 verus-speed/assert_lemma.py hoist FILE K... > OUT  # apply hoists K (indices from list)
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

ASSERTBY = Path.home() / ".cache/verus-skill/build/fnspans/release/assertby"


def offsets(text: str):
    starts = [0]
    for i, ch in enumerate(text):
        if ch == "\n":
            starts.append(i + 1)
    return lambda lc: starts[lc[0] - 1] + lc[1]


def parse(path: Path) -> dict:
    out = subprocess.run([str(ASSERTBY), str(path)], capture_output=True, text=True, timeout=120)
    return json.loads(out.stdout)


def word(name: str, s: str) -> bool:
    return re.search(rf"(?<![\w:]){re.escape(name)}\b", s) is not None


def candidates(text: str, info: dict) -> list[dict]:
    """Every assert-by block, with `ok` and the reason it cannot be hoisted."""
    off = offsets(text)
    sl = lambda sp: text[off(sp[0]):off(sp[1])]
    out = []
    for f in info["functions"]:
        for j, a in enumerate(f["asserts"]):
            c = {"fn": f["name"], "mode": f["mode"], "index_in_fn": j, "kind": a["kind"],
                 "span": [off(a["span"][0]), off(a["span"][1])], "line": a["span"][0][0]}
            whole = sl(a["span"])
            reason = None
            if f["mode"] == "spec":
                reason = "spec fn"
            elif f["impl"] and f["impl"]["trait"]:
                reason = "trait impl"
            elif a["attrs"]:
                reason = "attributes on assert"
            elif "old(" in whole.replace(" ", ""):
                reason = "old()"
            elif any(word(x, whole) for x in f["lets"]):
                reason = "uses let-bound local"
            elif a["kind"] == "forall" and any(b.get("untyped") for b in a["binders"]):
                reason = "untyped forall binder"
            elif word("self", whole) and (not f["receiver"] or f["receiver"]["mut"] or f["receiver"]["tracked"]):
                reason = "self is &mut or tracked"
            elif re.search(r"\breturn\b|\?\s*;", sl(a["body"])):
                reason = "control flow in body"
            else:
                for p in f["params"]:
                    if (p["tracked"] or p["mut_ref"] or not p["pat_is_ident"]) and any(word(n, whole) for n in p["names"]):
                        reason = "uses tracked, &mut or pattern parameter"
                        break
            c["ok"] = reason is None
            c["reason"] = reason
            c["_f"], c["_a"] = f, a
            out.append(c)
    return out


def context_facts(text: str, c: dict, drop) -> tuple[list[str], list[str]]:
    """(extra requires, statements to replay) from the path context of the block.

    A fact is dropped (never weakened into something false) when it mentions a
    name the lemma cannot see; dropping only makes the lemma harder to prove."""
    off = offsets(text)
    sl = lambda sp: text[off(sp[0]):off(sp[1])]
    reqs, stmts = [], []
    for f in c["_a"].get("context", []):
        t = sl(f["span"]).strip()
        if f["kind"] == "req":
            fact = t
        elif f["kind"] == "neg":
            fact = f"!({t})"
        elif f["kind"] == "matches":
            pat = sl(f["pat"]).strip()
            if pat == "_" or re.search(r"(?<!\|)\|(?!\|)", pat):
                continue
            fact = f"({t}) matches {pat}"
        else:
            if drop(t):
                continue
            stmts.append(t.rstrip(";") + ";")
            continue
        if not drop(fact):
            reqs.append(fact)
    return reqs, stmts


def lemma_text(text: str, c: dict, name: str, context: bool = True) -> tuple[str, str]:
    """(lemma item, replacement for the assert's proof block)."""
    off = offsets(text)
    sl = lambda sp: text[off(sp[0]):off(sp[1])]
    f, a = c["_f"], c["_a"]
    whole = sl(a["span"])
    params, args, excluded = [], [], []
    for p in f["params"]:
        if p["tracked"] or p["mut_ref"] or not p["pat_is_ident"]:
            excluded.extend(p["names"])
            continue
        txt = sl(p["span"])
        txt = re.sub(r"^\s*mut\s+", "", txt)
        params.append(txt)
        args.append(p["names"][0])
    use_self = f["receiver"] is not None and not f["receiver"]["mut"] and not f["receiver"]["tracked"]
    recv = []
    if use_self:
        r = sl(f["receiver"]["span"]).strip()
        recv = ["&self" if r.startswith("&") else "self"]
    requires = [sl(r) for r in f["requires"] if not any(word(x, sl(r)) for x in excluded)]
    requires = [r for r in requires if "old(" not in r.replace(" ", "")]
    if use_self is False:
        requires = [r for r in requires if not word("self", r)]
    lets = f["lets"]
    drop = lambda t: ("old(" in t.replace(" ", "") or any(word(x, t) for x in excluded + lets)
                      or (not use_self and word("self", t)))
    stmts = []
    if context:
        extra, stmts = context_facts(text, c, drop)
        requires += extra
    binders = []
    if a["kind"] == "forall":
        for b in a["binders"]:
            binders.append(sl(b["span"]))
            args.append(b["name"].split(":")[0].strip())
        if a["implies"]:
            requires.append(sl(a["expr"]))
            ensures = sl(a["implies"])
        else:
            ensures = sl(a["expr"])
    else:
        ensures = sl(a["expr"])
    generics = sl(f["generics"]) if f["generics"] else ""
    where = (" " + sl(f["where"])) if f["where"] else ""
    sig = ", ".join(recv + params + binders)
    req = ("\n    requires\n" + "".join(f"        {r.strip()},\n" for r in requires)) if requires else "\n"
    body = sl(a["body"])
    if stmts:
        i = body.index("{") + 1
        body = body[:i] + "\n" + "".join(f"    {x}\n" for x in stmts) + body[i:]
    item = (f"proof fn {name}{generics}({sig}){where}{req}    ensures\n        {ensures.strip()},\n{body}\n\n")
    call = f"self.{name}" if use_self else name
    return item, "{ " + f"{call}({', '.join(args)});" + " }"


def hoist(text: str, info: dict, ks: list[int], context: bool = True) -> str:
    cs = candidates(text, info)
    off = offsets(text)
    edits = []  # (start, end, replacement); insertions have start == end
    for k in ks:
        c = cs[k]
        if not c["ok"]:
            raise ValueError(f"block {k} cannot be hoisted: {c['reason']}")
        f, a = c["_f"], c["_a"]
        name = f"lemma_hoisted_{f['name']}_{c['index_in_fn']}"
        item, call = lemma_text(text, c, name, context)
        at = off(f["item_start"])
        line_start = text.rfind("\n", 0, at) + 1
        indent = re.match(r"[ \t]*", text[line_start:]).group(0)
        item = "".join(indent + l if l.strip() else l for l in item.splitlines(True))
        edits.append((line_start, line_start, item))
        edits.append((off(a["body"][0]), off(a["body"][1]), call))
    for s, e, r in sorted(edits, key=lambda x: (x[0], x[1] != x[0]), reverse=True):
        text = text[:s] + r + text[e:]
    return text


def main() -> None:
    mode, path = sys.argv[1], Path(sys.argv[2])
    text = path.read_text()
    info = parse(path)
    if mode == "list":
        for k, c in enumerate(candidates(text, info)):
            print(k, c["fn"], c["kind"], "line", c["line"], "ok" if c["ok"] else c["reason"])
    else:
        sys.stdout.write(hoist(text, info, [int(x) for x in sys.argv[3:]]))


if __name__ == "__main__":
    main()
