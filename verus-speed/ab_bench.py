#!/usr/bin/env python3
"""A/B(/C...) of Verus configurations on recorded LLM verifier calls.

Each arm is a resident pool (or `cold`: one process per request) given by a
JSON spec {"name", "rust_verify", "env": {...}, "args": [...], "mode": "warm"|"cold"}.
Every sampled call runs once per arm, arms in random order per call, and the
row records wall time, verdict (verified, errors, vir error) and the sorted
list of error messages (file:line + message head) so verdicts and diagnostics
can be compared exactly.

  python3 verus-speed/ab_bench.py --workload W.jsonl --arms arms.json --out O.jsonl --n 400 --concurrency 8
  python3 verus-speed/ab_bench.py --summarize O.jsonl
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import shutil
import statistics as st
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from serve_bench import DEFAULT_RUST_VERIFY, Z3, verdict
from verus_serve import Pool, verus_env

BASE_ARGS = ["--output-json", "--num-threads", "1"]
ERR = re.compile(r"^(error|warning)(\[\w+\])?: (.*)$")
LOC = re.compile(r"^\s*--> candidate\.rs:(\d+):(\d+)")


def diagnostics(stderr: str) -> list[str]:
    """Error headlines with their first location, order-independent."""
    out, cur = [], None
    for ln in stderr.splitlines():
        m = ERR.match(ln)
        if m:
            if cur:
                out.append(cur)
            cur = m.group(1) + ": " + m.group(3)[:120] if m.group(1) == "error" else None
            continue
        m = LOC.match(ln)
        if m and cur and "@" not in cur:
            cur += f" @{m.group(1)}"
    if cur:
        out.append(cur)
    return sorted(x for x in out if not x.startswith("error: aborting"))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workload", type=Path)
    ap.add_argument("--arms", type=Path)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--n", type=int, default=400)
    ap.add_argument("--seed", type=int, default=20261206)
    ap.add_argument("--concurrency", type=int, default=8)
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--toolchain", default="1.88.0")
    ap.add_argument("--summarize", type=Path)
    a = ap.parse_args()
    if a.summarize:
        summarize(a.summarize)
        return
    arms = json.loads(a.arms.read_text())
    rows = [json.loads(l) for l in a.workload.open()]
    random.Random(a.seed).shuffle(rows)
    rows = rows[: a.n]
    pools = {}
    for arm in arms:
        rv = arm.get("rust_verify", str(DEFAULT_RUST_VERIFY))
        arm["command"] = ["rustup", "run", a.toolchain, rv]
        env = {"VERUS_Z3_PATH": str(Z3), **arm.get("env", {})}
        arm["env_full"] = verus_env(env)
        if arm.get("mode", "warm") == "warm":
            pools[arm["name"]] = Pool(arm["command"], size=a.concurrency, env=env)

    def one(r):
        out = []
        order = list(arms)
        random.Random(r["sha"] + "o").shuffle(order)
        for arm in order:
            d = Path(tempfile.mkdtemp(prefix="vab_"))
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
            out.append({"sha": r["sha"], "episode": r["episode"], "arm": arm["name"], "wall_s": round(wall, 4),
                        "verified": res.get("verified"), "errors": res.get("errors"),
                        "vir_error": res.get("encountered-vir-error"), "success": res.get("success"),
                        "diag": diagnostics(se)})
        return out

    with a.out.open("w") as fh, ThreadPoolExecutor(a.concurrency) as ex:
        for rs in ex.map(one, rows):
            for x in rs:
                fh.write(json.dumps(x) + "\n")
            fh.flush()
    for p in pools.values():
        p.close()
    summarize(a.out)


def summarize(path: Path) -> None:
    rows = [json.loads(l) for l in path.open()]
    by: dict = {}
    for r in rows:
        by.setdefault(r["sha"], {})[r["arm"]] = r
    arms = sorted({r["arm"] for r in rows})
    ref = arms[0] if "native" not in arms else "native"
    full = [v for v in by.values() if all(a in v for a in arms)]
    print(f"calls {len(full)} arms {arms} (reference {ref})")
    for arm in arms:
        w = sorted(v[arm]["wall_s"] for v in full)
        mism = sum(1 for v in full if (v[arm]["verified"], v[arm]["errors"], v[arm]["vir_error"])
                   != (v[ref]["verified"], v[ref]["errors"], v[ref]["vir_error"]))
        dmism = sum(1 for v in full if v[arm]["diag"] != v[ref]["diag"])
        print(f"{arm:24s} median {st.median(w):.4f}s p90 {w[int(0.9 * (len(w) - 1))]:.4f}s sum {sum(w):8.1f}s "
              f"verdict-mismatch {mism} diag-mismatch {dmism} pass {sum(1 for v in full if v[arm]['success'])}")


if __name__ == "__main__":
    main()
