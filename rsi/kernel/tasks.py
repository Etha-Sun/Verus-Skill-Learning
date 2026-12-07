"""Task splits (frozen 2026-12-07).

H (held-out, never used for tuning): the 10 e2e_heavy_test tasks, the
  fixture test-20, and the 4 heavy tasks that are also fixture tasks.
E (solver dev set): the 30 non-held-out e2e heavy tasks. Solver episodes run
  on E. Their human proofs are never given to the solver, never used as
  learning material and never shown to the meta-agent: the kernel uses them
  only as the hidden set of the superopt / verifier keep rules, in
  RUN/kernel_private, and reports aggregates (R4 F3/F4).
L (learning pool): the 24 other heavy tasks (not E, not H). Their human
  proofs are the superoptimization seeds and the learning material of
  groups 2 and 3.
`audit/leak_audit.py` (run dir) checked that no E or L file contains the
proof body of an H target (0 of 54 files; positive control 49/49).
"""
from __future__ import annotations

import csv
import json
from functools import lru_cache
from pathlib import Path

from . import paths

SPLITS = Path(__file__).with_name("splits.json")


def _fix(p: str) -> str:
    # the study files record the home under an older mount name: rebase on VSL_HOME
    for marker in ("/.cache/verus-skill/", "/verus-skill-runs/"):
        i = p.find(marker)
        if i >= 0:
            return str(paths.HOME) + p[i:]
    return p


@lru_cache(None)
def human_index() -> dict:
    out = {}
    for l in (paths.STUDY / "human-gt/candidates.jsonl").read_text().splitlines():
        d = json.loads(l)
        out[d["task_id"]] = {"human": _fix(d["candidate_path"]), "bench_source": _fix(d["source_path"])}
    return out


def build_splits() -> dict:
    rows = list(csv.DictReader((paths.REPO / "fixed-claude-stratified-80-seed20260814/split_tasks.csv").open()))
    test20 = [r["task_id"] for r in rows if r["split"] == "test"]
    fixture = {r["task_id"] for r in rows}
    heavy = [l.strip() for l in (paths.STUDY / "heavy_task_ids.txt").read_text().splitlines() if l.strip()]
    allh = [json.loads(l)["task_id"] for l in (paths.STUDY / "e2e_heavy_all.jsonl").read_text().splitlines()]
    test = [json.loads(l)["task_id"] for l in (paths.STUDY / "e2e_heavy_test.jsonl").read_text().splitlines()]
    H = sorted(set(test) | set(test20) | (set(heavy) & fixture))
    E = [t for t in allh if t not in H]
    L = [t for t in heavy if t not in H and t not in allh]
    old_dev = [json.loads(l)["task_id"] for l in (paths.STUDY / "e2e_heavy_main.jsonl").read_text().splitlines()]
    return {"E": E, "L": L, "H": H, "H_e2e": test, "E_old16": old_dev}


@lru_cache(None)
def splits() -> dict:
    return json.loads(SPLITS.read_text())


def task(task_id: str) -> dict:
    """Solver-facing task: source = file with the target proof removed."""
    s = splits()
    if task_id in s["H"] and task_id not in s["H_e2e"]:
        raise PermissionError("protected held-out task")
    src = paths.STUDY / "e2e_heavy_sources" / f"{task_id}.rs"
    if not src.exists():
        src = Path(human_index()[task_id]["bench_source"])
    return {"task_id": task_id, "source_path": str(src)}


def human_proof_path(task_id: str) -> Path:
    """The benchmark's verified module file (may differ from the task file
    outside the target proof). Use human_proof_candidates() for a proof of the task."""
    if task_id in splits()["H"]:
        raise PermissionError("held-out human proofs are never read")
    return Path(human_index()[task_id]["human"])


def human_regions(task_id: str, source: str, human: str, mode: str) -> str:
    """mode "target": the target fn(s) plus fns that do not exist in the source
    (helper lemmas the human proof adds); mode "changed": every fn whose body
    differs from the source (the older evolve/prepare.py rule). Raw text (doc
    comments are attributes for lynette, so nothing is stripped)."""
    import sys
    sys.path.insert(0, str(paths.REPO / "scripts/proof_time"))
    from proof_guard import items
    target = task_id.rsplit("__", 1)[-1]
    src_items = items(source)
    src_names = {it[0] for it in src_items}
    src_bodies = {(it[0], " ".join(it[3].split())) for it in src_items}
    if mode == "target":
        keep = lambda it: it[0] == target or it[0] not in src_names
    else:
        keep = lambda it: it[0] == target or (it[0], " ".join(it[3].split())) not in src_bodies
    return "\n\n".join(human[it[4]:it[5]] for it in items(human) if keep(it)) + "\n"


def human_proof_candidates(task_id: str) -> list[tuple[str, str]]:
    """Task file with the target fn replaced by the human one: [(mode, text)]."""
    import sys
    sys.path.insert(0, str(paths.REPO / "scripts/proof_time"))
    from proof_guard import items
    source = Path(task(task_id)["source_path"]).read_text()
    human = human_proof_path(task_id).read_text()
    target = task_id.rsplit("__", 1)[-1]
    it = [x for x in items(source) if x[0] == target]
    if len(it) != 1:
        return []
    out = []
    for mode in ("target", "changed"):
        reg = human_regions(task_id, source, human, mode)
        out.append((mode, source[:it[0][4]] + reg + source[it[0][5]:]))
    return out


def edir_name(task_id: str, rep: int) -> str:
    """Episode directory name. Task ids are long and share prefixes, so a plain
    truncation collides (R3: 5 E tasks shared a 100-char prefix); keep a readable
    prefix plus a hash of the full id."""
    import hashlib
    return f"{task_id[:80]}__{hashlib.sha256(task_id.encode()).hexdigest()[:8]}__r{rep}"
