#!/usr/bin/env python3
"""Run OpenEvolve on one task with greedy parent selection.

Wraps `openevolve-run` (same arguments) and replaces OpenEvolve's parent
sampling, which in the 2026-11-17 pilot often picked failed or duplicate
programs and kept the island seeded with a cheap proof under little pressure:

- one shared population: islands still exist (one per seed), but parents
  are drawn from all programs regardless of island;
- only verified programs can be parents (failures only feed back errors);
- identical proof regions count once;
- the parent's earlier children (change summary and outcome) are added to
  its artifacts as `already_tried`, so repeated picks of the same parent do
  not reproduce the same rewrite;
- with probability EXPLOIT the parent is one of the TOP cheapest programs
  (rank weights 0.5/0.3/0.2), otherwise a uniform pick among the rest.

usage: run.py <initial_program> <evaluator.py> --config C --output O [...]
"""
from __future__ import annotations

import difflib
import logging
import random
import sys

from openevolve import cli
from openevolve.database import ProgramDatabase
from openevolve.process_parallel import ProcessParallelController

EXPLOIT = 0.9
TOP_WEIGHTS = (0.5, 0.3, 0.2)
log = logging.getLogger("greedy_parent")


def _norm(code: str) -> str:
    return "\n".join(l.rstrip() for l in code.strip().splitlines() if l.strip())


def verified_unique(db: ProgramDatabase):
    best = {}
    for p in db.programs.values():
        if (p.metrics or {}).get("verified", 0) < 1:
            continue
        k = _norm(p.code)
        if k not in best or p.metrics.get("combined_score", 0) > best[k].metrics.get("combined_score", 0):
            best[k] = p
    return sorted(best.values(), key=lambda p: -p.metrics.get("combined_score", 0))


def _diff(a: str, b: str, limit: int = 600) -> str:
    d = [l for l in difflib.unified_diff(a.splitlines(), b.splitlines(), lineterm="", n=0)
         if l[:1] in "+-" and not l.startswith(("+++", "---"))]
    return "\n".join(d)[:limit] or "(no change)"


def tried_note(db: ProgramDatabase, parent, k: int = 6) -> str:
    key = _norm(parent.code)
    same = {p.id for p in db.programs.values() if _norm(p.code) == key}
    kids = sorted((p for p in db.programs.values() if p.parent_id in same),
                  key=lambda p: p.timestamp)[-k:]
    if not kids:
        return ""
    lines = ["Earlier rewrites of this exact proof (do not repeat them; try a different change):"]
    for p in kids:
        m = p.metrics or {}
        out = (f"verified, region rlimit {m['rlimit']:.0f}" if m.get("verified") else "FAILED verification or guard")
        lines.append(f"* {out}; diff:\n{_diff(parent.code, p.code)}")
    return "\n".join(lines)


_orig = ProgramDatabase.sample_from_island


def sample_from_island(self, island_id, num_inspirations=None):
    _, inspirations = _orig(self, island_id, num_inspirations)
    pool = verified_unique(self)
    if not pool:
        return _orig(self, island_id, num_inspirations)
    top = pool[:len(TOP_WEIGHTS)]
    rest = pool[len(TOP_WEIGHTS):]
    if random.random() < EXPLOIT or not rest:
        parent = random.choices(top, weights=TOP_WEIGHTS[:len(top)])[0]
        mode = "top"
    else:
        parent = random.choice(rest)
        mode = "explore"
    inspirations = [p for p in inspirations if p.id != parent.id]
    self._tried_note = (parent.id, tried_note(self, parent))
    log.info("parent %s (%s, score %.3f, %d verified unique)", parent.id[:8], mode,
             parent.metrics.get("combined_score", 0), len(pool))
    return parent, inspirations


ProgramDatabase.sample_from_island = sample_from_island

_orig_snap = ProcessParallelController._create_database_snapshot


def _create_database_snapshot(self):
    snap = _orig_snap(self)
    pid, note = getattr(self.database, "_tried_note", (None, ""))
    if pid and note:
        arts = dict(snap["artifacts"].get(pid) or self.database.get_artifacts(pid) or {})
        arts["already_tried"] = note
        snap["artifacts"][pid] = arts
    return snap


ProcessParallelController._create_database_snapshot = _create_database_snapshot

if __name__ == "__main__":
    sys.argv[0] = "openevolve-run"
    sys.exit(cli.main())
