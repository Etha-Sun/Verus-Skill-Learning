#!/usr/bin/env python3
"""Host-side, no-LLM proof-cost optimizer for solved e2e episodes.

For each solved episode (result.json with solved=true) the target function of
the final candidate.rs becomes the region of a pseudo evolve task (template =
the rest of the file), `opt_pipeline` runs its classic operators on it, and the
optimized file is accepted only if `verify_proof.py` (Verus + proof-only check
against the original input) passes. Writes post.json next to result.json with
the exact total rlimit before and after (SMT replay, seed 0).

  python3 verus-speed/post_optimize.py EPISODE_DIR [EPISODE_DIR ...] [--ops hide,prune] [--jobs 4]
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts/proof_time"))
sys.path.insert(0, str(HERE.parent / "scripts/proof_time/evolve"))
sys.path.insert(0, str(HERE))
import opt_pipeline  # noqa: E402
from evaluator import MARKER  # noqa: E402
from proof_guard import items  # noqa: E402
from smt_replay import cost as smt_cost  # noqa: E402


def target_name(task_id: str) -> str:
    return task_id.rsplit("__", 1)[-1]


def split(cand: str, orig: str, target: str) -> tuple[str, str] | None:
    ci = [it for it in items(cand) if it[0] == target]
    oi = {it[3] for it in items(orig) if it[0] == target}
    if not ci:
        return None
    pick = next((it for it in reversed(ci) if it[3] not in oi), ci[-1])
    s, e = pick[4], pick[5]
    return cand[:s] + MARKER + cand[e:], cand[s:e]


def one(ep: Path, ops: set[str], workers: int) -> dict:
    res = json.loads((ep / "result.json").read_text())
    out = {"episode": ep.name, "task_id": res["task_id"], "condition": res["condition"]}
    if not res.get("solved"):
        return {**out, "skipped": "unsolved"}
    cand = (ep / "workspace/candidate.rs").read_text()
    orig = (ep / "workspace/input.rs").read_text()
    target = target_name(res["task_id"])
    sp = split(cand, orig, target)
    if sp is None:
        return {**out, "skipped": "target not found"}
    template, region = sp
    work = ep / "post"
    work.mkdir(exist_ok=True)
    td = work / "task"
    td.mkdir(exist_ok=True)
    (td / "template.rs").write_text(template)
    (td / "input.rs").write_text(orig)
    (td / "task.json").write_text(json.dumps({"task_id": res["task_id"], "source_path": str(td / "input.rs"),
                                              "target_function": target}))
    s = opt_pipeline.run(td, region, work / "search", ops, workers, 30, 4, 300)
    if "error" in s:
        return {**out, "error": s["error"]}
    final = (work / "search/final.rs").read_text()
    vp = subprocess.run([sys.executable, str(HERE / "verify_proof.py"), str(ep / "workspace/input.rs"),
                         str(work / "search/final.rs")], capture_output=True, text=True)
    try:
        okay = json.loads(vp.stdout)["okay"]
    except Exception:
        okay = False
    before = smt_cost(cand)
    after = smt_cost(final) if okay else None
    r = {**out, "ops": sorted(ops), "region_ratio": s["ratio"], "confirmed": s["confirmed"],
         "verify_proof_okay": okay, "applied": [a["key"] for a in s["applied"]],
         "total_before": before.get("rlimit"), "total_after": after.get("rlimit") if after else None,
         "n_eval": s["n_eval"], "search_wall_s": s["search_wall_s"]}
    (ep / "post.json").write_text(json.dumps(r, indent=1))
    return r


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("episodes", nargs="+", type=Path)
    ap.add_argument("--ops", default="hide,prune")
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--workers", type=int, default=8)
    a = ap.parse_args()
    eps = [e for e in a.episodes if (e / "result.json").exists() and not (e / "post.json").exists()]
    with cf.ThreadPoolExecutor(a.jobs) as pool:
        for r in pool.map(lambda e: one(e, set(a.ops.split(",")), a.workers), eps):
            print(json.dumps({k: r.get(k) for k in ("episode", "condition", "skipped", "region_ratio",
                                                     "verify_proof_okay", "total_before", "total_after")}),
                  flush=True)


if __name__ == "__main__":
    main()
