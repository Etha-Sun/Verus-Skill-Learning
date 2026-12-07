"""Learning materials (groups 2 and 3) and the leak check of learned outputs.

Materials are built only from L tasks. For every task the same files exist in
both kinds, so groups 2 and 3 see the same number of proofs of the same tasks;
the only difference is whether the proof was minimized:
  MAT/<kind>/<task_id>/input.rs   task file without the target proof
  MAT/<kind>/<task_id>/proof.rs   full verified file (human, or minimized)
  MAT/<kind>/<task_id>/target.rs  the target function only
  MAT/<kind>/<task_id>/meta.json  rlimit / tokens of this proof
kind = "raw" (human proof) or "min" (incumbent pruner output, only tasks where
it was accepted; raw is restricted to the same tasks).

Leak check: a learned solver config must not contain any line of an E target
proof (a line of the human target function, >= 30 chars, absent from the E
task's input file). E is the solver's evaluation set.
"""
from __future__ import annotations

import json
import re
import shutil
import sys
from functools import lru_cache
from pathlib import Path

from . import paths, tasks

sys.path.insert(0, str(paths.REPO / "scripts/proof_time"))
from proof_guard import items, strip_comments  # noqa: E402


def target_region(text: str, task_id: str) -> str:
    name = task_id.rsplit("__", 1)[-1]
    t = text
    regs = [t[it[4]:it[5]] for it in items(t) if it[0] == name]
    return "\n\n".join(regs)


def build(out: Path, proofs: dict[str, str], meta: dict[str, dict]) -> None:
    if out.exists():
        shutil.rmtree(out)
    for t, text in proofs.items():
        if t not in tasks.splits()["L"]:
            raise PermissionError(f"materials may only come from L tasks: {t}")
        d = out / t
        d.mkdir(parents=True)
        (d / "input.rs").write_text(Path(tasks.task(t)["source_path"]).read_text())
        (d / "proof.rs").write_text(text)
        (d / "target.rs").write_text(target_region(text, t))
        (d / "meta.json").write_text(json.dumps(meta.get(t, {}), indent=1))


@lru_cache(None)
def e_needles() -> frozenset:
    """E-target-proof lines that occur in no L file (lines shared with the allowed
    L material are generic idioms, not a leak)."""
    allowed = set()
    for t in tasks.splits()["L"]:
        for f in (tasks.human_proof_path(t), Path(tasks.task(t)["source_path"])):
            allowed |= {l.strip() for l in f.read_text().splitlines()}
    out = set()
    for t in tasks.splits()["E"]:
        src_lines = {l.strip() for l in Path(tasks.task(t)["source_path"]).read_text().splitlines()}
        human = tasks.human_proof_path(t).read_text()
        body = target_region(strip_comments(human), t)
        for l in body.splitlines():
            s = l.strip()
            if len(s) >= 30 and s not in src_lines and s not in allowed and re.search(r"[a-z_]{4,}", s):
                out.add(s)
    return frozenset(out)


def leak_check(d: Path) -> list[str]:
    """Paths (and needle prefixes) of E-target-proof lines found under d."""
    hits = []
    needles = e_needles()
    for p in d.rglob("*"):
        if not p.is_file() or p.stat().st_size > 5_000_000:
            continue
        try:
            txt = p.read_text(errors="ignore")
        except Exception:
            continue
        lines = {l.strip() for l in txt.splitlines()}
        for n in needles & lines:
            hits.append(f"{p.relative_to(d)}: {n[:40]}")
        if len(hits) > 20:
            break
    return hits
