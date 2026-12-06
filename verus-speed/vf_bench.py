#!/usr/bin/env python3
"""Baseline: Verus's own `--verify-function` scoping versus the resident verifier.

Per single-file task, four arms run back to back in random order:
  cold     whole file, one process per request
  cold_vf  only the task's function (`--verify-root --verify-function NAME`)
  warm     whole file, resident pool
  warm_vf  resident pool and `--verify-function`
`--verify-function` only narrows SMT work; the front end still runs on the
whole file. Verdicts of the _vf arms are compared with each other and the
function's own result, not with the whole file (other functions are skipped).

  python3 verus-speed/vf_bench.py --tasks T.jsonl --out RUN/vf_bench.json --concurrency 8
"""
from __future__ import annotations

import argparse
import json
import random
import statistics as st
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from serve_bench import DEFAULT_RUST_VERIFY, Z3, run_cold, run_warm
from verus_serve import Pool, verus_env


def ok(res: dict) -> bool:
    """Scoped runs omit "success"; a run passes when it verified something with no error."""
    return bool(res) and (res.get("verified") or 0) > 0 and not res.get("errors") and not res.get("encountered-error")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tasks", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--concurrency", type=int, default=8)
    ap.add_argument("--timeout", type=int, default=600)
    a = ap.parse_args()
    tasks = [json.loads(l) for l in a.tasks.read_text().splitlines() if l.strip()]
    command = ["rustup", "run", "1.88.0-x86_64-unknown-linux-gnu", str(DEFAULT_RUST_VERIFY)]
    cold_env = verus_env({"VERUS_Z3_PATH": str(Z3)})
    cold_env.pop("VERUS_IMPORT_CACHE", None)
    pool = Pool(command, size=a.concurrency, env={"VERUS_Z3_PATH": str(Z3)})
    base = ["--output-json", "--num-threads", "1"]
    rng = random.Random(0)

    def one(t):
        parts = t["task_id"].split("__")
        name = parts[-1]
        vf = ["--verify-root", "--verify-function", name]
        if any(p.startswith("impl") for p in parts[1:-1]):
            vf = ["--verify-root", "--verify-function", f"*{name}"]
        src = Path(t["candidate_path"])
        arms = {"cold": lambda: run_cold(command, cold_env, src, base, a.timeout),
                "cold_vf": lambda: run_cold(command, cold_env, src, base + vf, a.timeout),
                "warm": lambda: run_warm(pool, src, base, a.timeout),
                "warm_vf": lambda: run_warm(pool, src, base + vf, a.timeout)}
        order = list(arms)
        rng.shuffle(order)
        out = {"task_id": t["task_id"]}
        for k in order:
            r = arms[k]()
            out[k] = {"wall_s": round(r["wall_s"], 3), "res": r["res"]}
        return out

    t0 = time.monotonic()
    with ThreadPoolExecutor(a.concurrency) as ex:
        rows = list(ex.map(one, tasks))
    pool.close()
    summ = {"tasks": len(rows), "wall_s": round(time.monotonic() - t0, 1)}
    for k in ("cold", "cold_vf", "warm", "warm_vf"):
        w = [r[k]["wall_s"] for r in rows]
        summ[k] = {"median_s": round(st.median(w), 3), "sum_s": round(sum(w), 1),
                   "no_result": sum(not r[k]["res"] for r in rows),
                   "pass": sum(ok(r[k]["res"]) for r in rows)}
    key = lambda x: (x["res"].get("verified"), x["res"].get("errors"), ok(x["res"]))
    summ["mismatch_cold_warm"] = sum(key(r["cold"]) != key(r["warm"]) for r in rows if r["cold"]["res"] and r["warm"]["res"])
    summ["mismatch_vf_cold_warm"] = sum(key(r["cold_vf"]) != key(r["warm_vf"]) for r in rows
                                        if r["cold_vf"]["res"] and r["warm_vf"]["res"])
    # does scoping change pass/fail of the task? (a task passes when its function verifies)
    summ["vf_pass_differs_from_full"] = sum(ok(r["cold"]["res"]) != ok(r["cold_vf"]["res"])
                                            for r in rows if r["cold"]["res"] and r["cold_vf"]["res"])
    a.out.write_text(json.dumps({"summary": summ, "rows": rows}, indent=1))
    print(json.dumps(summ, indent=1))


if __name__ == "__main__":
    main()
