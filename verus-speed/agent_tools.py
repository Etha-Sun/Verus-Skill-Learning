#!/usr/bin/env python3
"""Context-slicing views of a large Verus file for a proof agent.

Agents spend most of their tool output reading line ranges of the task file
(64% of tool output in the dev e2e runs). These views print only what a proof
step needs, with original line numbers so edits stay exact:

  outline [PATTERN]  one line per fn / struct / enum / trait (line, mode, name, self type)
  show NAME          full text of every fn named NAME (or Type::NAME), with line numbers
  deps NAME          for fn NAME: signatures + requires/ensures of every fn it mentions,
                     bodies of the spec fns it mentions (<= 25 lines each), and the
                     struct/enum definitions it mentions (program slicing, one level)

Function spans come from `fnspans` (syn_verus); types by brace matching.
  python3 agent_tools.py FILE outline|show|deps [ARG]
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

FNSPANS = Path(os.environ.get("FNSPANS", Path.home() / ".cache/verus-skill/build/fnspans/release/fnspans"))
TYPE_RE = re.compile(r"(?m)^[ \t]*(?:pub(?:\([^)]*\))?\s+)?(struct|enum|trait)\s+(\w+)")
IDENT = re.compile(r"\b[A-Za-z_]\w*\b")
MAX_SPEC_BODY = 25


def fns(path: Path) -> list[dict]:
    p = subprocess.run([str(FNSPANS), str(path)], capture_output=True, text=True)
    d = json.loads(p.stdout.splitlines()[0])
    return d.get("functions", [])


def numbered(lines: list[str], a: int, b: int) -> str:
    """lines a..b (1-based, inclusive) with line numbers."""
    return "\n".join(f"{i:5d}  {lines[i - 1]}" for i in range(a, min(b, len(lines)) + 1))


def type_spans(text: str) -> list[tuple[str, str, int, int]]:
    out = []
    lines_before = [0]
    for m in TYPE_RE.finditer(text):
        kind, name = m.group(1), m.group(2)
        start_line = text.count("\n", 0, m.start()) + 1
        j = m.end()
        while j < len(text) and text[j] not in "{;":
            j += 1
        if j >= len(text) or text[j] == ";":
            end_line = text.count("\n", 0, j) + 1
        else:
            depth, k = 0, j
            while k < len(text):
                if text[k] == "{":
                    depth += 1
                elif text[k] == "}":
                    depth -= 1
                    if depth == 0:
                        break
                k += 1
            end_line = text.count("\n", 0, k) + 1
        out.append((kind, name, start_line, end_line))
    del lines_before
    return out


def matches(f: dict, name: str) -> bool:
    if "::" in name:
        ty, fn = name.rsplit("::", 1)
        return f["name"] == fn and (f.get("self_ty") or "").split("<")[0].strip().endswith(ty)
    return f["name"] == name


def outline(path: Path, pattern: str | None) -> str:
    text = path.read_text()
    rows = []
    for f in fns(path):
        st = f.get("self_ty") or ""
        rows.append((f["item_start"][0], f"{f['item_start'][0]:5d}  {f['mode']:5s} fn {st + '::' if st else ''}{f['name']}"))
    for kind, name, a, _ in type_spans(text):
        rows.append((a, f"{a:5d}  {kind} {name}"))
    rows.sort()
    out = [r for _, r in rows if not pattern or re.search(pattern, r)]
    return "\n".join(out) + f"\n({len(out)} items; file has {text.count(chr(10)) + 1} lines)"


def show(path: Path, name: str) -> str:
    lines = path.read_text().splitlines()
    hits = [f for f in fns(path) if matches(f, name)]
    if not hits:
        return f"no fn named {name}; try: outline {name}"
    return "\n\n".join(numbered(lines, f["item_start"][0], f["body_end"][0]) for f in hits)


def deps(path: Path, name: str) -> str:
    text = path.read_text()
    lines = text.splitlines()
    allf = fns(path)
    targets = [f for f in allf if matches(f, name)]
    if not targets:
        return f"no fn named {name}; try: outline {name}"
    used: set[str] = set()
    for t in targets:
        used |= set(IDENT.findall("\n".join(lines[t["item_start"][0] - 1: t["body_end"][0]])))
    out = []
    tnames = {t["name"] for t in targets}
    for f in allf:
        if f["name"] not in used or f["name"] in tnames:
            continue
        a, b = f["item_start"][0], f["body_start"][0]
        st = f.get("self_ty") or ""
        head = f"// {f['mode']} fn {st + '::' if st else ''}{f['name']}"
        if f["mode"] == "spec" and f["body_end"][0] - a < MAX_SPEC_BODY:
            out.append(head + "\n" + numbered(lines, a, f["body_end"][0]))
        else:
            out.append(head + " (signature/spec only)\n" + numbered(lines, a, b))
    for kind, tname, a, b in type_spans(text):
        if tname in used and kind != "trait":
            out.append(f"// {kind} {tname}\n" + numbered(lines, a, min(b, a + 40)))
    return "\n\n".join(out) if out else "(no local dependencies)"


def main() -> None:
    path, cmd = Path(sys.argv[1]), sys.argv[2]
    arg = sys.argv[3] if len(sys.argv) > 3 else None
    if cmd == "outline":
        print(outline(path, arg))
    elif cmd == "show" and arg:
        print(show(path, arg))
    elif cmd == "deps" and arg:
        print(deps(path, arg))
    else:
        print(__doc__)
        sys.exit(2)


if __name__ == "__main__":
    main()
