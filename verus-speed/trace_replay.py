#!/usr/bin/env python3
"""Replay the verifier calls of recorded LLM proving episodes (no new LLM calls).

Recorded episodes (agent_events.jsonl + snapshots/ per episode) log every
Verus call an agent made and the candidate file's sha256 at that moment; the
file itself is in snapshots/. This rebuilds the request stream and replays it
with each episode sequential (as the agent ran it) and `--concurrency`
episodes at once, in three arms:
  cold        one Verus process per request (what the episodes used)
  warm        resident pool
  warm_cache  resident pool plus an exact response cache (AXLE cached_response)
Reports per-arm verifier time per episode, throughput, and verdict agreement.

  python3 verus-speed/trace_replay.py build --root RUN_ROOT/proof-time-study-20261106/restored --out W.jsonl
  python3 verus-speed/trace_replay.py replay --workload W.jsonl --out R.json --concurrency 16
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import statistics as st
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from serve_bench import DEFAULT_RUST_VERIFY, Z3, run_cold, run_warm
from verus_serve import Pool, verus_env


def build(root: Path, out: Path) -> None:
    rows = []
    for d in sorted(os.path.dirname(p) for p in glob.glob(str(root / "**/snapshots"), recursive=True)):
        ev = Path(d) / "agent_events.jsonl"
        if not ev.exists():
            continue
        by_sha, k = {}, 0
        events = [json.loads(l) for l in ev.open()]
        for e in events:
            snap = e.get("data", {}).get("snapshot")
            sha = e.get("data", {}).get("candidate_sha256")
            if snap and sha and (Path(d) / snap).is_file():  # some restored episodes lack files
                by_sha[sha] = str(Path(d) / snap)
        for e in events:
            if e.get("actor") == "verus" and e.get("type") == "verifier":
                sha = e.get("candidate_sha256")
                if sha in by_sha:
                    rows.append({"episode": os.path.relpath(d, root), "i": k, "sha": sha,
                                 "candidate_path": by_sha[sha]})
                    k += 1
    with out.open("w") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")
    eps = {r["episode"] for r in rows}
    print(json.dumps({"episodes": len(eps), "requests": len(rows),
                      "distinct_files": len({r["sha"] for r in rows})}))


def replay(a) -> None:
    reqs = [json.loads(l) for l in a.workload.read_text().splitlines() if l.strip()]
    eps = defaultdict(list)
    for r in reqs:
        eps[r["episode"]].append(r)
    episodes = sorted(eps.values(), key=lambda e: -len(e))  # longest first
    command = ["rustup", "run", a.toolchain, str(a.rust_verify)]
    cold_env = verus_env({"VERUS_Z3_PATH": str(a.z3)})
    cold_env.pop("VERUS_IMPORT_CACHE", None)
    args = ["--output-json", "--num-threads", "1"]
    res = json.loads(a.out.read_text()) if a.out.exists() else {"runs": []}
    done = {(r["arm"], r["repeat"]) for r in res["runs"]}
    orders = [["cold", "warm", "warm_cache"], ["warm_cache", "warm", "cold"]]
    for rep in range(a.repeats):
        for arm in orders[rep % 2]:
            if (arm, rep) in done:
                continue
            pool = None
            if arm != "cold":
                pool = Pool(command, size=a.concurrency, env={"VERUS_Z3_PATH": str(a.z3)},
                            cache=(arm == "warm_cache"))

            def one_episode(ep):
                out = []
                for r in ep:
                    src = Path(r["candidate_path"])
                    x = (run_cold(command, cold_env, src, args, a.timeout) if pool is None
                         else run_warm(pool, src, args, a.timeout))
                    out.append({"episode": r["episode"], "i": r["i"], "wall_s": round(x["wall_s"], 3),
                                "res": x["res"], "cached": x.get("cached", False)})
                return out

            t0 = time.monotonic()
            with ThreadPoolExecutor(a.concurrency) as ex:
                rows = [x for ep in ex.map(one_episode, episodes) for x in ep]
            wall = time.monotonic() - t0
            if pool:
                pool.close()
            per_ep = defaultdict(float)
            for x in rows:
                per_ep[x["episode"]] += x["wall_s"]
            w = sorted(x["wall_s"] for x in rows)
            summ = {"arm": arm, "repeat": rep, "requests": len(rows), "total_wall_s": round(wall, 1),
                    "sum_verifier_s": round(sum(w), 1), "median_s": round(st.median(w), 3),
                    "p90_s": round(w[int(0.9 * (len(w) - 1))], 3),
                    "episode_verifier_s_median": round(st.median(per_ep.values()), 2),
                    "cached": sum(x["cached"] for x in rows), "no_result": sum(not x["res"] for x in rows),
                    "pass": sum(bool(x["res"].get("success")) for x in rows)}
            res["runs"].append({**summ, "rows": rows})
            print(json.dumps(summ), flush=True)
            a.out.write_text(json.dumps(res, indent=0))
    key = lambda x: (x["res"].get("verified"), x["res"].get("errors"), bool(x["res"].get("success")))
    ref = {(x["episode"], x["i"]): x for x in next(r for r in res["runs"] if r["arm"] == "cold")["rows"]}
    agree = []
    for r in res["runs"]:
        both = [(ref[(x["episode"], x["i"])], x) for x in r["rows"] if x["res"] and ref[(x["episode"], x["i"])]["res"]]
        agree.append({"arm": r["arm"], "repeat": r["repeat"], "compared": len(both),
                      "mismatch": sum(key(c) != key(x) for c, x in both),
                      "no_result_either": len(r["rows"]) - len(both)})
    res["agreement"] = agree
    a.out.write_text(json.dumps(res, indent=0))
    for g in agree:
        print(json.dumps(g))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["build", "replay"])
    ap.add_argument("--root", type=Path)
    ap.add_argument("--workload", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--concurrency", type=int, default=16)
    ap.add_argument("--repeats", type=int, default=2)
    ap.add_argument("--timeout", type=int, default=600)
    ap.add_argument("--rust-verify", type=Path, default=DEFAULT_RUST_VERIFY)
    ap.add_argument("--toolchain", default="1.88.0-x86_64-unknown-linux-gnu")
    ap.add_argument("--z3", type=Path, default=Z3)
    a = ap.parse_args()
    if a.mode == "build":
        build(a.root, a.out)
    else:
        replay(a)


if __name__ == "__main__":
    main()
