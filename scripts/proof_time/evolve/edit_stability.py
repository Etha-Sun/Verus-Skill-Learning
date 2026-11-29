#!/usr/bin/env python3
"""Re-measure selected single edits (one ablation hunk applied alone to its
parent) over several Z3 seeds: region rlimit and Verus wall time, parent vs
parent + edit. Checks that a measured gain is stable, not seed noise.

usage: edit_stability.py --pairs P.jsonl [P2.jsonl] --out OUT.jsonl
                         --case NAME:TASK_SUBSTR:ITER:HUNK ... [--seeds 5]
"""
from __future__ import annotations

import argparse
import json
import statistics as st
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

from ablate import apply, hunks  # noqa: E402
from evaluator import region_cost, splice  # noqa: E402
from optimize_proof import verify  # noqa: E402
from proof_guard import check as guard_check, items, strip_comments  # noqa: E402


def run(td: str, region: str, seed: int) -> dict:
    td = Path(td)
    task = json.loads((td / "task.json").read_text())
    full = splice((td / "template.rs").read_text(), region)
    names = {it[0] for it in items(strip_comments(region))}
    if guard_check(Path(task["source_path"]).read_text(), full):
        return {"ok": False, "why": "guard"}
    r = verify(full, seed=seed, timeout=task["timeout"] * 3)
    if not r["success"]:
        return {"ok": False, "why": "timeout" if r.get("timed_out") else "verify"}
    return {"ok": True, "rlimit": region_cost(r["functions"], names), "wall": r["wall"]}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pairs", type=Path, nargs="+", required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--case", nargs="+", required=True)
    ap.add_argument("--seeds", type=int, default=5)
    ap.add_argument("--workers", type=int, default=20)
    a = ap.parse_args()
    pairs = [json.loads(l) for f in a.pairs for l in f.read_text().splitlines()]
    jobs, meta = [], {}
    for spec in a.case:
        name, sub, it, h = spec.split(":")
        p = next(p for p in pairs if sub in p["task"] and p["iteration"] == int(it) and p.get("parent_code"))
        pa, ch = p["parent_code"].splitlines(), p["child_code"].splitlines()
        g = hunks(pa, ch)
        edit = apply(pa, ch, g, {int(h)})
        diff = "\n".join([f"-{x}" for op in g[int(h)] for x in pa[op[1]:op[2]] if x.strip()] +
                         [f"+{x}" for op in g[int(h)] for x in ch[op[3]:op[4]] if x.strip()])
        meta[name] = {"task": p["task"], "iteration": p["iteration"], "hunk": int(h), "diff": diff}
        for s in range(a.seeds):
            jobs.append((name, "parent", s, p["task_dir"], "\n".join(pa) + "\n"))
            jobs.append((name, "edit", s, p["task_dir"], edit))
    with ThreadPoolExecutor(a.workers) as pool:
        res = list(pool.map(lambda j: run(j[3], j[4], j[2]), jobs))
    with a.out.open("w") as f:
        for name, m in meta.items():
            rows = {v: [r for j, r in zip(jobs, res) if j[0] == name and j[1] == v] for v in ("parent", "edit")}
            summ = {}
            for v, rs in rows.items():
                ok = [r for r in rs if r["ok"]]
                summ[v] = {"verified": f"{len(ok)}/{len(rs)}",
                           "rlimit_med": st.median(r["rlimit"] for r in ok) if ok else None,
                           "wall_med": st.median(r["wall"] for r in ok) if ok else None,
                           "rlimit_all": [r.get("rlimit") for r in rs], "wall_all": [r.get("wall") for r in rs]}
            rec = {"case": name, **m, **summ}
            f.write(json.dumps(rec) + "\n")
            pr, ed = summ["parent"], summ["edit"]
            ratio = ed["rlimit_med"] / pr["rlimit_med"] if pr["rlimit_med"] and ed["rlimit_med"] else None
            wr = ed["wall_med"] / pr["wall_med"] if pr["wall_med"] and ed["wall_med"] else None
            print(f"{name:14s} verified {pr['verified']} -> {ed['verified']}  rlimit {pr['rlimit_med'] and pr['rlimit_med']/1e6:.2f}M -> "
                  f"{ed['rlimit_med'] and ed['rlimit_med']/1e6:.2f}M ({ratio and round(ratio, 3)})  wall {pr['wall_med'] and round(pr['wall_med'], 1)}s -> "
                  f"{ed['wall_med'] and round(ed['wall_med'], 1)}s ({wr and round(wr, 3)})", flush=True)


if __name__ == "__main__":
    main()
