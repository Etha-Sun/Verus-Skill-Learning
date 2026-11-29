#!/usr/bin/env python3
"""Resident verifier under load: concurrency sweep and long-run memory (B2).

sweep: for each concurrency c, run the whole task list once per arm
(cold = one process per request, warm = resident pool of c workers), arms
alternating in blocks (cold, warm, warm, cold for repeat 1, ...) so load
drift on the host hits both. Records throughput, latency, CPU seconds and
peak resident memory of each arm, and per-request verdict agreement.

memory: one resident worker serves the task list again and again with no
restart; after every request record the worker's RSS and the latency, to see
whether memory or time drifts over a long-lived process.

  python3 verus-speed/concurrency_sweep.py sweep --tasks T.jsonl --out RUN/sweep.json --levels 1 4 8 16
  python3 verus-speed/concurrency_sweep.py memory --tasks T.jsonl --out RUN/memory.json --requests 2000
"""
from __future__ import annotations

import argparse
import json
import os
import resource
import statistics as st
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from serve_bench import DEFAULT_RUST_VERIFY, Z3, run_cold, run_warm
from verus_serve import Pool, verus_env

TICK = os.sysconf("SC_CLK_TCK")
PAGE = os.sysconf("SC_PAGE_SIZE")


def tree(pid: int) -> list[int]:
    """pid and all its descendants (from /proc)."""
    kids: dict[int, list[int]] = {}
    for d in os.listdir("/proc"):
        if d.isdigit():
            try:
                ppid = int(open(f"/proc/{d}/stat").read().rsplit(")", 1)[1].split()[1])
            except (OSError, IndexError, ValueError):
                continue
            kids.setdefault(ppid, []).append(int(d))
    out, todo = [], [pid]
    while todo:
        p = todo.pop()
        out.append(p)
        todo.extend(kids.get(p, []))
    return out


def proc_cpu_rss(pid: int) -> tuple[float, int]:
    """CPU seconds (self + reaped children) and RSS bytes of one process."""
    try:
        f = open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()
        cpu = sum(int(x) for x in f[11:15]) / TICK  # utime stime cutime cstime
        rss = int(f[21]) * PAGE
        return cpu, rss
    except (OSError, IndexError, ValueError):
        return 0.0, 0


def pool_stats(workers: list) -> tuple[float, int]:
    """CPU and RSS of all workers, busy or idle (the pool's free queue only holds idle ones)."""
    cpu = rss = 0
    roots = [w.proc.pid for w in workers if w.proc is not None and w.proc.poll() is None]
    for root in roots:
        for p in tree(root):
            c, r = proc_cpu_rss(p)
            cpu += c
            rss += r
    return cpu, rss


def host_load() -> float:
    return float(open("/proc/loadavg").read().split()[0])


def summarize(rows: list[dict], wall: float) -> dict:
    w = sorted(r["wall_s"] for r in rows)
    return {"n": len(rows), "total_wall_s": round(wall, 2), "throughput_rps": round(len(rows) / wall, 3),
            "median_s": round(st.median(w), 3), "p90_s": round(w[int(0.9 * (len(w) - 1))], 3),
            "mean_s": round(st.mean(w), 3), "pass": sum(bool(r["res"].get("success")) for r in rows),
            "no_result": sum(not r["res"] for r in rows)}


def run_arm(arm: str, c: int, tasks: list[dict], command: list[str], cold_env: dict, z3: str,
            args: list[str], timeout: int) -> dict:
    load0 = host_load()
    if arm == "cold":
        ru0 = resource.getrusage(resource.RUSAGE_CHILDREN)
        peak = {"rss": 0}
        stop = threading.Event()

        def sampler():  # peak total RSS of all live verifier processes started by us
            me = os.getpid()
            while not stop.wait(0.25):
                peak["rss"] = max(peak["rss"], sum(proc_cpu_rss(p)[1] for p in tree(me) if p != me))

        th = threading.Thread(target=sampler, daemon=True)
        th.start()
        t0 = time.monotonic()
        with ThreadPoolExecutor(c) as ex:
            rows = list(ex.map(lambda t: run_cold(command, cold_env, Path(t["candidate_path"]), args, timeout),
                               tasks))
        wall = time.monotonic() - t0
        stop.set()
        th.join()
        ru1 = resource.getrusage(resource.RUSAGE_CHILDREN)
        cpu = (ru1.ru_utime + ru1.ru_stime) - (ru0.ru_utime + ru0.ru_stime)
        out = {**summarize(rows, wall), "cpu_s": round(cpu, 1), "peak_rss_gb": round(peak["rss"] / 2**30, 2)}
    else:
        pool = Pool(command, size=c, env={"VERUS_Z3_PATH": z3}, max_requests_per_worker=10**9)
        # start every worker before timing: a resident service is up before requests arrive
        workers = list(pool.free.queue)
        for w in workers:
            w.start()
        time.sleep(1.0)
        cpu0, _ = pool_stats(workers)
        peak = {"rss": 0}
        stop = threading.Event()

        def sampler():
            while not stop.wait(0.25):
                peak["rss"] = max(peak["rss"], pool_stats(workers)[1])

        th = threading.Thread(target=sampler, daemon=True)
        th.start()
        t0 = time.monotonic()
        with ThreadPoolExecutor(c) as ex:
            rows = list(ex.map(lambda t: run_warm(pool, Path(t["candidate_path"]), args, timeout), tasks))
        wall = time.monotonic() - t0
        stop.set()
        th.join()
        cpu1, rss_end = pool_stats(workers)
        restarts = sum(r.get("crashed", False) or r.get("timed_out", False) for r in rows)
        pool.close()
        out = {**summarize(rows, wall), "cpu_s": round(cpu1 - cpu0, 1),
               "peak_rss_gb": round(peak["rss"] / 2**30, 2), "end_rss_gb": round(rss_end / 2**30, 2),
               "worker_restarts": restarts}
        if restarts:
            out["cpu_note"] = "cpu_s misses work of workers that were restarted"
    out.update({"arm": arm, "concurrency": c, "load_start": load0, "load_end": host_load()})
    return {"summary": out, "rows": rows}


def agreement(tasks, a_rows, b_rows) -> dict:
    key = lambda r: (r["res"].get("verified"), r["res"].get("errors"), bool(r["res"].get("success")))
    both = [i for i, (a, b) in enumerate(zip(a_rows, b_rows)) if a["res"] and b["res"]]
    mism = [tasks[i]["task_id"] for i in both if key(a_rows[i]) != key(b_rows[i])]
    return {"compared": len(both), "mismatch": len(mism), "mismatched": mism[:10],
            "no_result_either": len(tasks) - len(both)}


def sweep(a, tasks, command, cold_env) -> None:
    res = json.loads(a.out.read_text()) if a.out.exists() else {"runs": []}
    done = {(r["summary"]["arm"], r["summary"]["concurrency"], r["repeat"]) for r in res["runs"]}
    for c in a.levels:
        for rep in range(a.repeats):
            order = ["cold", "warm"] if rep % 2 == 0 else ["warm", "cold"]
            for arm in order:
                if (arm, c, rep) in done:
                    continue
                r = run_arm(arm, c, tasks, command, cold_env, str(a.z3), a.args, a.timeout)
                r["repeat"] = rep
                r["rows"] = [{"task_id": t["task_id"], "wall_s": round(x["wall_s"], 3),
                              "res": x["res"]} for t, x in zip(tasks, r["rows"])]
                res["runs"].append(r)
                print(json.dumps(r["summary"]), flush=True)
                a.out.write_text(json.dumps(res, indent=1))
    # verdict agreement: every run against the first cold run
    ref = next(r for r in res["runs"] if r["summary"]["arm"] == "cold")
    res["agreement"] = [{"arm": r["summary"]["arm"], "concurrency": r["summary"]["concurrency"],
                         "repeat": r["repeat"], **agreement(tasks, ref["rows"], r["rows"])} for r in res["runs"]]
    a.out.write_text(json.dumps(res, indent=1))
    for g in res["agreement"]:
        print(json.dumps(g))


def memory(a, tasks, command) -> None:
    pool = Pool(command, size=1, env={"VERUS_Z3_PATH": str(a.z3)}, max_requests_per_worker=10**9)
    w = list(pool.free.queue)[0]
    w.start()
    time.sleep(1.0)
    root = w.proc.pid
    rows = []
    for i in range(a.requests):
        t = tasks[i % len(tasks)]
        r = run_warm(pool, Path(t["candidate_path"]), a.args, a.timeout)
        if w.proc is None or w.proc.pid != root:  # restarted after crash/timeout
            rows.append({"i": i, "restart": True})
            root = w.proc.pid if w.proc else root
        # RSS of the rust_verify process itself (z3 children come and go per request)
        procs = tree(root)
        rss = max((proc_cpu_rss(p)[1] for p in procs), default=0)
        by_name: dict = {}
        for p in procs:
            try:
                nm = open(f"/proc/{p}/comm").read().strip()
            except OSError:
                continue
            by_name[nm] = by_name.get(nm, 0) + round(proc_cpu_rss(p)[1] / 2**20, 1)
        rows.append({"i": i, "task_id": t["task_id"], "wall_s": round(r["wall_s"], 3),
                     "rss_mb": round(rss / 2**20, 1), "by_name": by_name, "ok": bool(r["res"].get("success")),
                     "no_result": not r["res"]})
        if i % 100 == 0 or i == a.requests - 1:
            print(json.dumps(rows[-1]), flush=True)
            a.out.write_text(json.dumps({"tasks": len(tasks), "rows": rows}, indent=0))
    pool.close()
    a.out.write_text(json.dumps({"tasks": len(tasks), "rows": rows}, indent=0))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["sweep", "memory"])
    ap.add_argument("--tasks", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--levels", type=int, nargs="+", default=[1, 4, 8, 16])
    ap.add_argument("--repeats", type=int, default=2)
    ap.add_argument("--requests", type=int, default=2000)
    ap.add_argument("--limit", type=int)
    ap.add_argument("--timeout", type=int, default=600)
    ap.add_argument("--rust-verify", type=Path, default=DEFAULT_RUST_VERIFY)
    ap.add_argument("--toolchain", default="1.88.0-x86_64-unknown-linux-gnu")
    ap.add_argument("--z3", type=Path, default=Z3)
    ap.add_argument("--args", nargs="*", default=["--output-json", "--num-threads", "1"])
    a = ap.parse_args()
    tasks = [json.loads(l) for l in a.tasks.read_text().splitlines() if l.strip()]
    tasks = tasks[: a.limit] if a.limit else tasks
    command = ["rustup", "run", a.toolchain, str(a.rust_verify)]
    cold_env = verus_env({"VERUS_Z3_PATH": str(a.z3)})
    cold_env.pop("VERUS_IMPORT_CACHE", None)
    if a.mode == "sweep":
        sweep(a, tasks, command, cold_env)
    else:
        memory(a, tasks, command)


if __name__ == "__main__":
    main()
