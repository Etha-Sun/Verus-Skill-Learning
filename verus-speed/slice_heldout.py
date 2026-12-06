#!/usr/bin/env python3
"""Held-out slicer check on real agent edits.

The proof-time episodes left final candidates (passing and failing) for
VeruSAGE tasks from Anvil, NRKernel and IronKV. Each candidate's body of the
task function is put into the repository in place of the original body, then
the function is checked in the repository (reference) and in a body-stub
slice of the repository (slice_stub.py, resident pool with --no-lifetime as in
slice_bench.py). Functions in slice_bench's sample are excluded or marked, so
this is a set the slicer's keep rule was not tuned on, with real broken
proofs instead of `assert(false)`.

  python3 verus-speed/slice_heldout.py --out RUN/slice_heldout.json
"""
from __future__ import annotations

import argparse
import re
import glob
import json
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from repo_serve_bench import PROJECTS as RS_PROJECTS, selector_args
from serve_bench import DEFAULT_RUST_VERIFY, Z3, verdict
from slice_bench import copy
from slice_stub import fn_items, spans, stub_crate
from verus_serve import Pool, verus_env
import subprocess

RUN = Path.home() / "verus-skill-runs"
PREFIX = {"NR": "nrkernel", "AC": "anvil_vrs", "IR": "ironkv"}


def body_of(path: Path, name: str) -> list[tuple[int, int, str]]:
    text = path.read_text()
    info = spans([path]).get(str(path), {})
    return [(x["b0"], x["b1"], text[x["b0"]:x["b1"]]) for x in fn_items(text, info) if x["name"] == name]


def find_in_crate(crate: Path, name: str) -> list[Path]:
    return [p for p in crate.rglob("*.rs") if "deps_hack" not in p.parts and not p.is_symlink()
            and re.search(rf"\bfn\s+{re.escape(name)}\s*[(<]", p.read_text())]


def replace_body(path: Path, name: str, new_body: str) -> bool:
    hits = body_of(path, name)
    if len(hits) != 1:
        return False
    b0, b1, _ = hits[0]
    text = path.read_text()
    path.write_text(text[:b0] + new_body + text[b1:])
    return True


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--timeout", type=int, default=1800)
    a = ap.parse_args()
    old = set()
    for f in glob.glob(str(RUN / "verus-speed-20261122/slice_bench*.json")):
        for v in json.load(open(f)).values():
            old |= {r["function"].lstrip("*").split("::")[-1] for r in v["rows"]}
    cands = []
    for p in sorted(glob.glob(str(RUN / "proof-time-study-20261106/e2e_*/*/*/workspace/candidate.rs"))):
        ep = Path(p).parents[1]
        res = json.loads((ep / "result.json").read_text()) if (ep / "result.json").exists() else {}
        tid = res.get("task_id") or ep.name.rsplit("__r", 1)[0]  # directory names are truncated
        proj = PREFIX.get(tid[:2])
        if not proj or any(x.startswith("impl") for x in tid.split("__")[1:-1]):
            continue
        cands.append({"episode": str(ep.relative_to(RUN)), "task_id": tid, "project": proj,
                      "fn": tid.split("__")[-1], "module": "::".join(tid.split("__")[1:-1]),
                      "path": p, "recorded_verified": res.get("verified"), "in_tuning_set": tid.split("__")[-1] in old})
    print("candidates", len(cands), flush=True)
    cmd = ["rustup", "run", "1.88.0-x86_64-unknown-linux-gnu", str(DEFAULT_RUST_VERIFY)]
    env = verus_env({"VERUS_Z3_PATH": str(Z3)})
    cold_env = {k: v for k, v in env.items() if k != "VERUS_IMPORT_CACHE"}
    pool = Pool(cmd, size=a.workers, env={"VERUS_Z3_PATH": str(Z3)})

    def one(c: dict) -> dict:
        src, args = RS_PROJECTS[c["project"]]
        req = [*args, *selector_args(c["module"], c["fn"])]
        row = {k: c[k] for k in ("episode", "task_id", "project", "recorded_verified", "in_tuning_set")}
        cb = body_of(Path(c["path"]), c["fn"])
        files = find_in_crate(src, c["fn"])
        if len(files) > 1:  # same lemma in several controllers: keep the task's module path
            top = c["module"].split("::")[0]
            files = [f for f in files if top in f.parts]
        if len(cb) != 1 or len(files) != 1:
            row["skip"] = "body or file not unique"
            return row
        rel = files[0].relative_to(src)
        with tempfile.TemporaryDirectory(prefix="vsho_") as tmp:
            tmp = Path(tmp)
            copy(src, tmp / "repo")
            stub_crate(src, tmp / "slice", {c["fn"]}, suffix=True)
            if not (replace_body(tmp / "repo" / rel, c["fn"], cb[0][2])
                    and replace_body(tmp / "slice" / rel, c["fn"], cb[0][2])):
                row["skip"] = "replace failed"
                return row
            t0 = time.monotonic()
            try:
                p = subprocess.run([*cmd, *req], cwd=tmp / "repo", env=cold_env, capture_output=True,
                                   text=True, timeout=a.timeout)
                row["repo"] = {"wall_s": round(time.monotonic() - t0, 2), "res": verdict(p.stdout)}
            except subprocess.TimeoutExpired:
                row["repo"] = {"wall_s": a.timeout, "res": {}, "timed_out": True}
            r = pool.run(str(tmp / "slice"), [*req, "--no-lifetime"], a.timeout)
            row["slice_fast"] = {"wall_s": round(r["wall_s"], 2), "res": verdict(r.get("stdout", ""))}
        return row

    with ThreadPoolExecutor(a.workers) as ex:
        rows = list(ex.map(one, cands))
    pool.close()
    key = lambda r: (r.get("verified"), r.get("errors"), bool(r.get("encountered-error")))
    done = [r for r in rows if "repo" in r and r["repo"]["res"]]
    real = [r for r in done if (r["repo"]["res"].get("verified") or 0) + (r["repo"]["res"].get("errors") or 0) > 0]
    summ = {"candidates": len(cands), "skipped": sum("skip" in r for r in rows), "measured": len(done),
            "non_trivial": len(real),
            "agree": sum(key(r["repo"]["res"]) == key(r["slice_fast"]["res"]) for r in real),
            "agree_failing": [sum(key(r["repo"]["res"]) == key(r["slice_fast"]["res"]) for r in real
                                  if (r["repo"]["res"].get("errors") or 0) > 0),
                              sum((r["repo"]["res"].get("errors") or 0) > 0 for r in real)],
            "held_out_agree": [sum(key(r["repo"]["res"]) == key(r["slice_fast"]["res"]) for r in real
                                   if not r["in_tuning_set"]), sum(not r["in_tuning_set"] for r in real)],
            "repo_median_s": None, "slice_median_s": None}
    if real:
        import statistics as st
        summ["repo_median_s"] = round(st.median(r["repo"]["wall_s"] for r in real), 2)
        summ["slice_median_s"] = round(st.median(r["slice_fast"]["wall_s"] for r in real), 2)
        summ["by_project"] = {p: [sum(key(r["repo"]["res"]) == key(r["slice_fast"]["res"]) for r in real if r["project"] == p),
                                  sum(r["project"] == p for r in real)] for p in PREFIX.values()}
    a.out.write_text(json.dumps({"summary": summ, "rows": rows}, indent=1))
    print(json.dumps(summ, indent=1))


if __name__ == "__main__":
    main()
