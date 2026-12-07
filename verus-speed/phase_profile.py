#!/usr/bin/env python3
"""Per-phase time of Verus calls from recorded LLM episodes, native vs resident.

Samples calls from a trace-replay workload (`trace_replay.py build`), runs each
with `--time-expanded --output-json` in both arms (interleaved, same binary and
flags) and writes one row per call with wall time, verdict and the phase tree
(`times-ms`) that Verus reports.

  python3 verus-speed/phase_profile.py --workload W.jsonl --out P.jsonl --n 300 --concurrency 8
"""
from __future__ import annotations

import argparse
import json
import random
import shutil
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from serve_bench import DEFAULT_RUST_VERIFY, Z3, verdict
from verus_serve import Pool, verus_env

ARGS = ["--output-json", "--num-threads", "1", "--time-expanded"]


def times(stdout: str) -> dict:
    i = stdout.rfind("\n{\n")
    i = 0 if i < 0 and stdout.startswith("{\n") else i + 1
    try:
        return json.loads(stdout[i:]).get("times-ms", {})
    except json.JSONDecodeError:
        return {}


def flat(t: dict) -> dict:
    v = t.get("verification", {}).get("vir", {})
    r = t.get("rust", {})
    return {"total": t.get("total"), "init_types": r.get("init-and-types"), "lifetime": r.get("lifetime"),
            "compile": r.get("compile"), "vir_total": v.get("total"), "hir": v.get("hir"),
            "import": v.get("import"), "rust_to_vir": v.get("rust-to-vir"),
            "verify_total": t.get("total-verify"), "air": t.get("air", {}).get("total"),
            "smt_init": t.get("smt", {}).get("smt-init"), "smt_run": t.get("smt", {}).get("smt-run")}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workload", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--n", type=int, default=300)
    ap.add_argument("--concurrency", type=int, default=8)
    ap.add_argument("--rust-verify", type=Path, default=DEFAULT_RUST_VERIFY)
    ap.add_argument("--toolchain", default="1.88.0")
    ap.add_argument("--timeout", type=int, default=300)
    a = ap.parse_args()
    rows = [json.loads(l) for l in a.workload.open()]
    random.Random(20261206).shuffle(rows)
    rows = rows[: a.n]
    command = ["rustup", "run", a.toolchain, str(a.rust_verify)]
    env = verus_env({"VERUS_Z3_PATH": str(Z3)})
    pool = Pool(command, size=a.concurrency, env={"VERUS_Z3_PATH": str(Z3)})

    def one(r):
        out = []
        arms = ["cold", "warm"]
        random.Random(r["sha"]).shuffle(arms)
        for arm in arms:
            d = Path(tempfile.mkdtemp(prefix="vpp_"))
            shutil.copy(r["candidate_path"], d / "candidate.rs")
            t0 = time.monotonic()
            if arm == "cold":
                try:
                    p = subprocess.run([*command, "candidate.rs", *ARGS], cwd=d, env=env, capture_output=True,
                                       text=True, timeout=a.timeout)
                    so = p.stdout
                except subprocess.TimeoutExpired:
                    so = ""
                wall = time.monotonic() - t0
            else:
                x = pool.run(str(d), ["candidate.rs", *ARGS], a.timeout)
                so, wall = x.get("stdout", ""), x["wall_s"]
            shutil.rmtree(d, ignore_errors=True)
            res = verdict(so)
            out.append({"sha": r["sha"], "episode": r["episode"], "arm": arm, "wall_s": round(wall, 4),
                        "verified": res.get("verified"), "errors": res.get("errors"),
                        "vir_error": res.get("encountered-vir-error"), **flat(times(so))})
        return out

    with a.out.open("w") as fh, ThreadPoolExecutor(a.concurrency) as ex:
        for rs in ex.map(one, rows):
            for x in rs:
                fh.write(json.dumps(x) + "\n")
            fh.flush()
    pool.close()


if __name__ == "__main__":
    main()
