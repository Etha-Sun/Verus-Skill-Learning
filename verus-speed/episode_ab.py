#!/usr/bin/env python3
"""Episode-replay A/B of Verus configurations.

Unlike ab_bench.py (random calls, shared pools), every sampled episode is
replayed in its recorded order, and every warm arm gets a fresh resident
process for that episode, so any in-process cache only sees the episode's own
earlier calls (what one agent's verifier would see). For each call the arms
run back to back in random order, so they share load conditions. Rows have the
same shape as ab_bench.py and `ab_bench.py --summarize` reads them.

  python3 verus-speed/episode_ab.py --workload W.jsonl --arms arms.json --out O.jsonl --episodes 40 --concurrency 4
"""
from __future__ import annotations

import argparse
import json
import random
import shutil
import subprocess
import tempfile
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ab_bench import BASE_ARGS, diagnostics, summarize
from serve_bench import DEFAULT_RUST_VERIFY, Z3, verdict
from verus_serve import Pool, verus_env


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workload", type=Path, required=True)
    ap.add_argument("--arms", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--episodes", type=int, default=40)
    ap.add_argument("--seed", type=int, default=20261206)
    ap.add_argument("--concurrency", type=int, default=4)
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--toolchain", default="1.88.0")
    a = ap.parse_args()
    arms = json.loads(a.arms.read_text())
    for arm in arms:
        arm["command"] = ["rustup", "run", a.toolchain, arm.get("rust_verify", str(DEFAULT_RUST_VERIFY))]
        arm["env"] = {"VERUS_Z3_PATH": str(Z3), **arm.get("env", {})}
        arm["env_full"] = verus_env(arm["env"])
    eps = defaultdict(list)
    for line in a.workload.open():
        r = json.loads(line)
        eps[r["episode"]].append(r)
    names = sorted(eps)
    random.Random(a.seed).shuffle(names)
    names = names[: a.episodes]

    def episode(name: str) -> list[dict]:
        calls = sorted(eps[name], key=lambda r: r["i"])
        pools = {arm["name"]: Pool(arm["command"], size=1, env=arm["env"],
                                   err_sentinel=arm.get("err_sentinel", False))
                 for arm in arms if arm.get("mode", "warm") == "warm"}
        out = []
        try:
            for r in calls:
                order = list(arms)
                random.Random(r["sha"] + str(r["i"])).shuffle(order)
                for arm in order:
                    d = Path(tempfile.mkdtemp(prefix="veab_"))
                    shutil.copy(r["candidate_path"], d / "candidate.rs")
                    args = ["candidate.rs", *BASE_ARGS, *arm.get("args", [])]
                    t0 = time.monotonic()
                    if arm["name"] in pools:
                        x = pools[arm["name"]].run(str(d), args, a.timeout)
                        so, se, wall = x.get("stdout", ""), x.get("stderr", ""), x["wall_s"]
                    else:
                        try:
                            p = subprocess.run([*arm["command"], *args], cwd=d, env=arm["env_full"],
                                               capture_output=True, text=True, timeout=a.timeout)
                            so, se = p.stdout, p.stderr
                        except subprocess.TimeoutExpired:
                            so, se = "", "timeout"
                        wall = time.monotonic() - t0
                    shutil.rmtree(d, ignore_errors=True)
                    res = verdict(so)
                    out.append({"sha": f'{r["sha"]}#{r["i"]}', "episode": name, "i": r["i"], "arm": arm["name"],
                                "wall_s": round(wall, 4), "verified": res.get("verified"),
                                "errors": res.get("errors"), "vir_error": res.get("encountered-vir-error"),
                                "success": res.get("success"), "diag": diagnostics(se)})
        finally:
            for p in pools.values():
                p.close()
        return out

    with a.out.open("w") as fh, ThreadPoolExecutor(a.concurrency) as ex:
        for rows in ex.map(episode, names):
            for x in rows:
                fh.write(json.dumps(x) + "\n")
            fh.flush()
    summarize(a.out)


if __name__ == "__main__":
    main()
