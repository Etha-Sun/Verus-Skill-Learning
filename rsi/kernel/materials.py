"""Learning materials (groups 2 and 3) and the leak check of learned outputs.

Materials are built only from L tasks. For every task the same files exist in
both kinds, so groups 2 and 3 see the same number of proofs of the same tasks;
the only difference is whether the proof was minimized:
  MAT/<kind>/<task_id>/input.rs   task file without the target proof
  MAT/<kind>/<task_id>/proof.rs   full verified file (human, or minimized)
  MAT/<kind>/<task_id>/target.rs  the target function only
  MAT/<kind>/<task_id>/meta.json  rlimit / tokens of this proof
kind = "raw" (human proof) or "min" (incumbent pruner output); raw is restricted
to the same tasks. Which tasks: RULE below (HANDOFF decision 52).

Leak check (R3 revision): nothing the solver gets may contain a line of an E human
proof or of the solver's own earlier E answers; outside learned skills, not even a
line of an L human proof. Lines are compared without whitespace, as substrings.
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


# HANDOFF decision 52 (2026-12-11): the task spec defines a minimized proof as one the pipeline made
# cheaper to check AND shorter, and asks groups 2 and 3 for the same amount of data. Min materials are
# the pruner's L outputs that are accepted, cheaper and shorter than the human proof (size rule of
# superopt_eval: tokens without comments); raw materials are the same tasks' human proofs. The rule
# is part of the directory name, so materials built under another rule are never reused.
RULE = "cheaper_shorter"


def selected(per_task: dict) -> list[str]:
    """Tasks of a pruner's L evaluation (summary per_task) that RULE admits as materials."""
    return sorted(t for t, v in per_task.items()
                  if v.get("accepted") and v.get("improved", True)
                  and v.get("ratio_vs_human", 1.0) < 1.0 and v.get("size_ratio_vs_human", 1.0) < 1.0)


def dirs(run: Path, pruner: str) -> tuple[Path, Path]:
    """(min, raw) material dirs of pruner key `pruner` under RULE."""
    return run / "materials" / f"min_{pruner}__{RULE}", run / "materials" / f"raw_{pruner}__{RULE}"


def check(mind: Path, rawd: Path, per_task: dict) -> list[str]:
    """Both dirs hold exactly the tasks RULE selects from `per_task`; returns them."""
    want = selected(per_task)
    for d in (mind, rawd):
        have = sorted(q.name for q in d.iterdir() if q.is_dir()) if d.exists() else []
        if have != want:
            raise ValueError(f"{d.name}: tasks {have} != rule {RULE} {want}")
    return want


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


def _ws(s: str) -> str:
    return re.sub(r"\s+", "", s)


@lru_cache(None)
def _source_lines() -> frozenset:
    """Whitespace-free lines of every non-H task file (code the solver may legitimately see)."""
    s = tasks.splits()
    out = set()
    for t in s["E"] + s["L"]:
        out |= {_ws(l) for l in Path(tasks.task(t)["source_path"]).read_text().splitlines()}
    return frozenset(out)


def _distinct(lines, exclude: frozenset) -> set:
    out = set()
    for l in lines:
        w = _ws(l)
        if len(w) >= 25 and w not in exclude and re.search(r"[a-z_]{4,}", w) and not w.startswith("//"):
            out.add(w)
    return out


@lru_cache(None)
def human_needles(split: str) -> frozenset:
    """Proof lines of the split's human proofs (target fn + helper fns the human proof
    adds), whitespace removed, that occur in no task file. H is never read (held-out
    human proofs are hidden from every sandbox by construction)."""
    assert split in ("E", "L")
    src = _source_lines()
    out = set()
    for t in tasks.splits()[split]:
        source = Path(tasks.task(t)["source_path"]).read_text()
        human = tasks.human_proof_path(t).read_text()
        out |= _distinct(strip_comments(tasks.human_regions(t, source, human, "target")).splitlines(), src)
    return frozenset(out)


@lru_cache(None)
def e_needles() -> frozenset:
    """E human-proof lines that are not also L human-proof lines (L lines may reach a
    learned skill through the learning procedure)."""
    return human_needles("E") - human_needles("L")


_SOLVER_CACHE: dict = {}


def e_solver_needles() -> frozenset:
    """Lines the solver itself wrote in E episodes (final candidates of every config),
    absent from task files and L human proofs. R3: the meta-agent can read episodes and
    could put the solver's own E answers into the solver config (memorization)."""
    # recursive: batches move episodes to stale/ and infra_failed/ subdirs
    files = sorted(set(paths.RUN.glob("episodes/**/final_judged.rs")) |
                   set(paths.RUN.glob("episodes/**/workspace/candidate.rs")) |
                   set(paths.RUN.glob("groups/**/final_judged.rs")) |
                   set(paths.RUN.glob("groups/**/workspace/candidate.rs")))
    key = (len(files), max((f.stat().st_mtime for f in files), default=0))
    if _SOLVER_CACHE.get("key") == key:
        return _SOLVER_CACHE["val"]
    E = set(tasks.splits()["E"])
    excl = _source_lines() | human_needles("L")
    out = set()
    for f in files:
        txt = sbx_read(f)
        if txt is None:
            continue
        out |= _distinct(strip_comments(txt).splitlines(), excl)
    out = frozenset(out)
    _SOLVER_CACHE.update(key=key, val=out)
    return out


def sbx_read(p: Path) -> str | None:
    from . import sandbox as sbx
    return sbx.read_regular(p, 20_000_000)


def _scan(d: Path, needles: dict[str, frozenset], limit: int = 20) -> list[str]:
    """Hits of whitespace-free needles as substrings of whitespace-free file text
    (R3: whole-line equality was evaded by reformatting). Reports only a hash of the
    needle, never its text (the reports are visible to the meta-agent)."""
    import hashlib
    hits = []
    if not d.exists():
        return hits
    index = {}
    for kind, ns in needles.items():
        for n in ns:
            index.setdefault(n[:24], []).append((kind, n))
    for p in sorted(d.rglob("*")):
        if p.is_symlink() or not p.is_file():
            continue
        txt = sbx_read(p)
        if txt is None:
            hits.append(f"{p.relative_to(d)}: unreadable or too large (>20 MB)")
            continue
        s = _ws(txt)
        for i in range(max(0, len(s) - 23)):
            for kind, n in index.get(s[i:i + 24], ()):
                if s.startswith(n, i):
                    hits.append(f"{p.relative_to(d)}: {kind} line #{hashlib.sha256(n.encode()).hexdigest()[:8]}")
                    break
            if len(hits) > limit:
                return hits
    return hits


def leak_check(d: Path, allow_l: bool = False) -> list[str]:
    """Lines of human proofs (E, L) or of the solver's own E answers under d. Held-out human
    proofs are never read, not even by a script (red line). R4 F11 (2026-12-07): the solver
    must not touch any human proof, so a learned skill may be derived from L material but may
    not contain its proof lines verbatim either (allow_l=True is kept only for the kernel's own
    material dirs)."""
    needles = {"E-human": e_needles(), "E-solver": e_solver_needles()}
    if not allow_l:
        needles["L-human"] = human_needles("L")
    return _scan(d, needles)
