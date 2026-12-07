#!/usr/bin/env python3
"""Upper-bound estimate for a cross-call SMT query cache in the LLM loop.

For every recorded call, Verus runs once with `--log smt --time-expanded`.
Each function's queries are identified by the hash of (all top-level SMT
commands of its module that precede the function's push blocks, the function's
push blocks). A cache that only replays `unsat` answers for an identical key is
sound: the key fixes the asserted context and the query, so unsatisfiability
does not depend on solver state. Per episode, in recorded order, the time of a
function whose key was seen earlier with all queries proven is counted as
saved. Prints the SMT-run time share and the wall share that such a cache saves.

  python3 verus-speed/query_cache_estimate.py --workload W.jsonl --out O.jsonl [--episodes N] [--workers 16]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts/proof_time"))
sys.path.insert(0, str(HERE))
from core_bound import sexprs  # noqa: E402
from measure_candidates import DEFAULT_VERUS, verus_env  # noqa: E402


DISTINCT = re.compile(r"\(distinct\s+([^()]*)\)")


def canon(e: str) -> str:
    """Whitespace-normalized command; atom lists of `distinct` sorted (Verus
    emits them in hash-table order, which changes from run to run)."""
    e = " ".join(e.split())
    return DISTINCT.sub(lambda m: "(distinct " + " ".join(sorted(m.group(1).split())) + ")", e)


def h256(e: str) -> int:
    return int.from_bytes(hashlib.sha256(e.encode()).digest(), "big")


def keys_of_log(text: str) -> dict[str, str]:
    """function name -> key hash for one module log.

    The module context is keyed as a multiset of canonical commands (sum of
    hashes mod 2^256): declaration order and assertion order do not change
    satisfiability, and Verus does not emit them in a fixed order."""
    ctx = 0
    blocks: dict[str, hashlib._Hash] = {}
    owner, depth = None, 0
    for e in sexprs(text):
        if e.startswith(";"):
            m = re.match(r";; Function-Def (\S+)", e)
            if m:
                owner = m.group(1)
            continue
        if e.startswith("(get-info"):
            continue
        if e == "(push)":
            depth += 1
            if depth == 1 and owner is not None:
                blocks.setdefault(owner, hashlib.sha256()).update(ctx.to_bytes(32, "big"))
        elif e == "(pop)":
            depth -= 1
        elif depth == 0:
            ctx = (ctx + h256(canon(e))) % (1 << 256)
            continue
        if depth >= 1 and owner in blocks:
            blocks[owner].update(canon(e).encode() + b"\n")
    return {k: v.hexdigest()[:24] for k, v in blocks.items()}


def one(r: dict, timeout: int) -> dict:
    d = Path(tempfile.mkdtemp(prefix="qce_"))
    try:
        shutil.copy(r["candidate_path"], d / "candidate.rs")
        t0 = time.monotonic()
        try:
            p = subprocess.run([str(DEFAULT_VERUS), "candidate.rs", "--output-json", "--time-expanded",
                                "--log", "smt", "--log-dir", "lg", "--num-threads", "1"],
                               cwd=d, env=verus_env(), capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            return {**r, "error": "timeout"}
        wall = time.monotonic() - t0
        try:
            j = json.loads(p.stdout)
        except Exception:
            return {**r, "wall": wall, "error": "no json"}
        keys = {}
        for log in (d / "lg").glob("*.smt2"):
            keys.update(keys_of_log(log.read_text(errors="replace")))
        funcs = []
        smt = j.get("times-ms", {}).get("smt", {})
        for m in smt.get("smt-run-module-times", []):
            for f in m.get("function-breakdown", []):
                name = f["function"]
                funcs.append({"f": name, "us": f.get("time-micros", 0), "ok": f.get("success"),
                              "key": keys.get(name)})
        return {"episode": r["episode"], "i": r["i"], "wall": wall,
                "smt_run_ms": smt.get("smt-run", 0), "total_ms": j.get("times-ms", {}).get("total", 0),
                "success": j.get("verification-results", {}).get("success"), "funcs": funcs}
    finally:
        shutil.rmtree(d, ignore_errors=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workload", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--episodes", type=int, default=0)
    ap.add_argument("--workers", type=int, default=16)
    ap.add_argument("--timeout", type=int, default=600)
    ap.add_argument("--seed", type=int, default=20261206)
    a = ap.parse_args()
    rows = [json.loads(l) for l in a.workload.open()]
    if a.episodes:
        names = sorted({r["episode"] for r in rows})
        random.Random(a.seed).shuffle(names)
        keep = set(names[: a.episodes])
        rows = [r for r in rows if r["episode"] in keep]
    with ThreadPoolExecutor(a.workers) as ex:
        res = list(ex.map(lambda r: one(r, a.timeout), rows))
    with a.out.open("w") as fh:
        for x in res:
            fh.write(json.dumps(x) + "\n")
    report(res)


def report(res: list[dict]) -> None:
    eps = defaultdict(list)
    for x in res:
        if "funcs" in x:
            eps[x["episode"]].append(x)
    tot_smt = tot_saved = tot_wall = 0.0
    hit = n = 0
    for calls in eps.values():
        seen = set()
        for c in sorted(calls, key=lambda x: x["i"]):
            tot_wall += c["wall"]
            for f in c["funcs"]:
                n += 1
                tot_smt += f["us"] / 1e6
                if f["key"] and f["key"] in seen:
                    hit += 1
                    tot_saved += f["us"] / 1e6
            for f in c["funcs"]:
                if f["key"] and f["ok"]:
                    seen.add(f["key"])
    print(f"calls {sum(len(v) for v in eps.values())} episodes {len(eps)} function-queries {n} hits {hit}")
    print(f"wall {tot_wall:.1f}s smt-run (per-fn sum) {tot_smt:.1f}s saved {tot_saved:.1f}s "
          f"= {tot_saved / max(tot_smt, 1e-9):.1%} of SMT, {tot_saved / max(tot_wall, 1e-9):.1%} of wall")


if __name__ == "__main__":
    main()
