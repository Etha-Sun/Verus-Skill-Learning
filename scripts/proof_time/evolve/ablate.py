#!/usr/bin/env python3
"""Hunk ablation of improving parent -> child rewrites (no LLM).

For every improving pair (child cost <= RATIO x parent cost) in pairs.jsonl
(from analyze.py), the line diff parent -> child is split into hunks (runs of
changed lines; merged into at most MAX_HUNKS groups). Each hunk is measured
  - alone:          parent + this hunk only
  - leave-one-out:  child without this hunk (all other hunks applied)
Each variant is spliced into the task template, guard-checked, verified
(seed 0) and costed by exact region rlimit, as in evaluator.py.
Identical (parent, child) pairs are measured once.

usage: ablate.py --pairs pairs.jsonl --out ablation.jsonl [--ratio 0.9] [--workers 6]
"""
from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import re
import sys
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

from evaluator import region_cost, splice  # noqa: E402
from optimize_proof import verify  # noqa: E402
from proof_guard import check as guard_check, items, strip_comments  # noqa: E402

MAX_HUNKS = 12


IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def hunks(a: list[str], b: list[str]):
    """Changed-line runs, unioned when they mention the same specific identifier
    (one used at most 4 times in the parent, at least 8 chars), so that e.g. an
    invariant's conjunct, its lemma call and its lift_state argument form one
    semantic edit. Capped at MAX_HUNKS groups (in order)."""
    ops = [op for op in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes() if op[0] != "equal"]
    parent = "\n".join(a)
    def idents(op):
        txt = "\n".join(a[op[1]:op[2]] + b[op[3]:op[4]])
        return {w for w in IDENT.findall(txt) if len(w) >= 8 and parent.count(w) <= 4}
    root = list(range(len(ops)))
    def find(x):
        while root[x] != x:
            root[x] = root[root[x]]
            x = root[x]
        return x
    ids = [idents(op) for op in ops]
    for i in range(len(ops)):
        for j in range(i + 1, len(ops)):
            if ids[i] & ids[j]:
                root[find(i)] = find(j)
    groups: dict[int, list] = {}
    for i, op in enumerate(ops):
        groups.setdefault(find(i), []).append(op)
    g = sorted(groups.values(), key=lambda grp: grp[0][1])
    if len(g) > MAX_HUNKS:
        k = -(-len(g) // MAX_HUNKS)
        g = [sum(g[i:i + k], []) for i in range(0, len(g), k)]
    return g


def apply(a: list[str], b: list[str], groups, keep: set[int]) -> str:
    chosen = {id(op) for g in (groups[i] for i in keep) for op in g}
    allops = sorted((op for g in groups for op in g), key=lambda op: op[1])
    out, pos = [], 0
    for op in allops:
        _, i1, i2, j1, j2 = op
        out += a[pos:i1]
        out += b[j1:j2] if id(op) in chosen else a[i1:i2]
        pos = i2
    out += a[pos:]
    return "\n".join(out) + "\n"


def measure(task_dir: str, region: str) -> dict:
    try:
        return _measure(task_dir, region)
    except ValueError as e:  # e.g. unbalanced braces from a partial hunk
        return {"verified": False, "failure": f"malformed: {e}"}


def _measure(task_dir: str, region: str) -> dict:
    td = Path(task_dir)
    task = json.loads((td / "task.json").read_text())
    full = splice((td / "template.rs").read_text(), region)
    names = {it[0] for it in items(strip_comments(region))}
    if task["target_function"] not in names:
        return {"verified": False, "failure": "target missing"}
    errs = guard_check(Path(task["source_path"]).read_text(), full)
    if errs:
        return {"verified": False, "failure": "guard"}
    r = verify(full, seed=0, timeout=task["timeout"])
    if not r["success"]:
        return {"verified": False, "failure": "timeout" if r.get("timed_out") else "verify"}
    return {"verified": True, "cost": region_cost(r["functions"], names)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pairs", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--ratio", type=float, default=0.9)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--tasks", nargs="*", help="substring filter on task id")
    a = ap.parse_args()
    pairs, seen = [], set()
    for l in open(a.pairs):
        p = json.loads(l)
        if not (p["verified"] and p["ratio"] and p["ratio"] <= a.ratio and p.get("parent_code")):
            continue
        if a.tasks and not any(s in p["task"] for s in a.tasks):
            continue
        key = hashlib.md5((p["parent_code"] + "\0" + p["child_code"]).encode()).hexdigest()
        if key in seen:
            continue
        seen.add(key)
        pairs.append(p)
    jobs = []
    for pi, p in enumerate(pairs):
        pa, ch = p["parent_code"].splitlines(), p["child_code"].splitlines()
        g = hunks(pa, ch)
        p["_groups"] = [["\n".join(f"-{x}" for x in pa[op[1]:op[2]] if x.strip()) + "\n" +
                         "\n".join(f"+{x}" for x in ch[op[3]:op[4]] if x.strip()) for op in grp] for grp in g]
        n = len(g)
        for h in range(n):
            jobs.append((pi, h, "alone", apply(pa, ch, g, {h})))
            if n > 1:
                jobs.append((pi, h, "loo", apply(pa, ch, g, set(range(n)) - {h})))
    print(f"{len(pairs)} pairs, {len(jobs)} variants", flush=True)
    res = {}
    with ProcessPoolExecutor(a.workers) as ex:
        futs = {ex.submit(measure, pairs[pi]["task_dir"], code): (pi, h, mode) for pi, h, mode, code in jobs}
        for i, f in enumerate(as_completed(futs), 1):
            res[futs[f]] = f.result()
            if i % 20 == 0:
                print(f"{i}/{len(jobs)}", flush=True)
    with open(a.out, "w") as f:
        for pi, p in enumerate(pairs):
            n = len(p["_groups"])
            hs = []
            for h in range(n):
                hs.append({"hunk": h, "text": "\n".join(p["_groups"][h]),
                           "alone": res.get((pi, h, "alone")), "loo": res.get((pi, h, "loo"))})
            f.write(json.dumps({"task": p["task"], "iteration": p["iteration"],
                                "parent_cost": p["parent_cost"], "child_cost": p["child_cost"],
                                "ratio": p["ratio"], "n_hunks": n, "hunks": hs}) + "\n")


if __name__ == "__main__":
    main()
