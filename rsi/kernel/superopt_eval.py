#!/usr/bin/env python3
"""Kernel evaluator of a pruner (superoptimization loop). No LLM, no DeepSeek.

For each task of the set (default: L = learning pool, human proofs):
  1. run `PRUNER ORIG.rs PROOF.rs TASK_ID OUT.rs` in a sandbox (no network, no
     homes/data visible except toolchains and the pruner's own dir), with a
     deadline; OUT.rs as it is at the deadline counts;
  2. trusted check: verify_proof(ORIG, OUT) with vanilla Verus (+ lynette/guard +
     trust-escape scan). A rejected or missing output counts as the input proof
     (ratio 1.0) and is reported as a failure;
  3. exact cost: rlimit by SMT replay, seed 0; outputs that improve on the input
     are re-checked on seeds 1 and 2 (must still verify, else counted as failure);
  4. proof size: tokens of the target function region; latency: vanilla Verus
     wall of the whole file (median of 2 runs).
Results are cached per (pruner tree hash, task, input proof hash).

  python3 -m kernel.superopt_eval --pruner STATE/superopt --out DIR [--tasks L] [--parallel 4] [--workers 6]
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import hashlib
import json
import math
import os
import re
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kernel import paths, tasks, sandbox as sbx  # noqa: E402

sys.path.insert(0, str(paths.REPO / "verus-speed"))
sys.path.insert(0, str(paths.REPO / "scripts/proof_time"))
import verify_proof as vp  # noqa: E402
from proof_guard import items, strip_comments  # noqa: E402
from smt_replay import cost as smt_cost  # noqa: E402

CACHE_DIR = paths.RUN / "superopt_cache"


def tree_hash(d: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(d.rglob("*")):
        if p.is_file() and "__pycache__" not in p.parts:
            h.update(str(p.relative_to(d)).encode())
            h.update(p.read_bytes())
    return h.hexdigest()[:16]


def region_tokens(text: str, target: str) -> int:
    t = strip_comments(text)
    regs = [t[it[4]:it[5]] for it in items(t) if it[0] == target]
    return sum(len(re.findall(r"\w+|[^\w\s]", r)) for r in regs)


def free_gb() -> float:
    for l in open("/proc/meminfo"):
        if l.startswith("MemAvailable:"):
            return int(l.split()[1]) / 1e6
    return 0.0


def verifier_of(pruner: Path) -> Path | None:
    """The state's verifier copy next to the pruner, offered to the pruner as a
    fast screen (env VSL_FAST_VERIFY); final acceptance is always vanilla."""
    v = pruner.parent / "verifier"
    return v if (v / "verify").exists() else None


def uses_verifier(pruner: Path) -> bool:
    return any("VSL_FAST_VERIFY" in p.read_text(errors="ignore") for p in pruner.rglob("*")
               if p.is_file() and "__pycache__" not in p.parts and p.stat().st_size < 2_000_000)


def pruner_key(pruner: Path) -> str:
    """Cache key of a pruner evaluation: the pruner tree, plus the verifier copy if the pruner uses it."""
    v = verifier_of(pruner)
    if v is not None and uses_verifier(pruner):
        from kernel.verifier_eval import tree_hash as vh
        return f"{tree_hash(pruner)}_{vh(v)[:8]}"
    return tree_hash(pruner)


def sandbox(pruner: Path, work: Path, extra_ro: list[Path] = ()) -> list[str]:
    return (sbx.base(net=False) + ["--tmpfs", "/tmp"]
            + sbx.ro(paths.CACHE / "rustup", paths.CACHE / "cargo", paths.TOOLCHAIN, paths.CACHE / "build", pruner,
                     *extra_ro)
            + sbx.rw(work) + ["--"])


def vanilla_wall(text: str, n: int = 2) -> float | None:
    walls = []
    for _ in range(n):
        t0 = time.monotonic()
        r = vp.verify(text)
        if not r["verified"]:
            return None
        walls.append(time.monotonic() - t0)
    return statistics.median(walls)


def human_baseline(task_id: str) -> dict:
    """The human proof of the task (target fn spliced into the task file) and its
    cost; cached forever (inputs never change). Writes CACHE/human/TASK.rs."""
    f = CACHE_DIR / "human" / f"{task_id}.json"
    if f.exists():
        return json.loads(f.read_text())
    f.parent.mkdir(parents=True, exist_ok=True)
    orig = Path(tasks.task(task_id)["source_path"]).read_text()
    target = task_id.rsplit("__", 1)[-1]
    r = {"task_id": task_id, "verify_proof_okay": False, "problems": ["target not found once in task file"]}
    for mode, human in tasks.human_proof_candidates(task_id):
        v = vp.verify_proof(orig, human)
        r = {"task_id": task_id, "mode": mode, "verify_proof_okay": v["okay"], "problems": v["problems"][:3]}
        if v["okay"]:
            c = smt_cost(human)
            r.update(rlimit=c.get("rlimit") if c.get("success") else None, tokens=region_tokens(human, target),
                     wall=vanilla_wall(human))
            f.with_suffix(".rs").write_text(human)
            break
    f.write_text(json.dumps(r, indent=1))
    return r


def human_text(task_id: str) -> str:
    return (CACHE_DIR / "human" / f"{task_id}.rs").read_text()


def eval_task(pruner: Path, phash: str, task_id: str, proof_text: str, out_dir: Path, workers: int,
              deadline_s: int) -> dict:
    ih = hashlib.sha256(proof_text.encode()).hexdigest()[:12]
    cf_ = CACHE_DIR / phash / f"{task_id}__{ih}.json"
    if cf_.exists():
        r = json.loads(cf_.read_text())
        shutil.copy(cf_.with_suffix(".rs"), out_dir / f"{task_id}.rs") if cf_.with_suffix(".rs").exists() else None
        return r
    cf_.parent.mkdir(parents=True, exist_ok=True)
    orig = Path(tasks.task(task_id)["source_path"]).read_text()
    target = task_id.rsplit("__", 1)[-1]
    work = out_dir / "work" / task_id
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    (work / "orig.rs").write_text(orig)
    (work / "proof.rs").write_text(proof_text)
    (work / "tmp").mkdir()
    env = paths.verus_env()
    env.pop("DEEPSEEK_API_KEY", None)
    env.update(PRUNE_WORKERS=str(workers), PRUNE_DEADLINE=str(int(time.time() + deadline_s)),
               TMPDIR=str(work / "tmp"), HOME=str(paths.HOME))
    extra = []
    v = verifier_of(pruner)
    if v is not None:
        from kernel.verifier_eval import build
        b = build(v)
        (work / "vcache").mkdir()
        env.update(VSL_FAST_VERIFY=str(v / "verify"), VSL_VERUS=str(paths.VERUS), VSL_VERIFIER_BUILD=str(b),
                   VSL_VERIFIER_CACHE=str(work / "vcache"))
        extra = [v, b]
    t0 = time.monotonic()
    killed = False
    with (work / "prune.log").open("w") as log:
        p = subprocess.Popen(sandbox(pruner, work, extra) + [str(pruner / "prune"), str(work / "orig.rs"),
                                                     str(work / "proof.rs"), task_id, str(work / "out.rs")],
                             cwd=work, env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            p.wait(timeout=deadline_s)
        except subprocess.TimeoutExpired:
            killed = True
            os.killpg(p.pid, 9)
            p.wait()
    prune_wall = time.monotonic() - t0
    out = sbx.read_regular(work / "out.rs")
    r = {"task_id": task_id, "pruner": phash, "input_sha": ih, "prune_wall_s": round(prune_wall, 1),
         "killed_at_deadline": killed}
    base = smt_cost(proof_text)
    r["input_rlimit"] = base.get("rlimit") if base.get("success") else None
    r["input_tokens"] = region_tokens(proof_text, target)
    accepted = False
    if out is not None and out != proof_text:
        v = vp.verify_proof(orig, out)
        r["verify_proof_okay"], r["problems"] = v["okay"], v["problems"][:3]
        if v["okay"]:
            c0 = smt_cost(out)
            if c0.get("success"):
                seeds_ok = all(smt_cost(out, seed=s).get("success") for s in (1, 2))
                r["seeds_1_2_ok"] = seeds_ok
                if seeds_ok:
                    accepted = True
                    r["rlimit"] = c0["rlimit"]
                    r["tokens"] = region_tokens(out, target)
                    r["wall"] = vanilla_wall(out)
    else:
        r["verify_proof_okay"] = None  # no change proposed
    r["accepted"] = accepted
    if not accepted:
        r["rlimit"], r["tokens"] = r["input_rlimit"], r["input_tokens"]
        r["wall"] = None
        out = proof_text
    r["failure"] = (out is not None and r.get("verify_proof_okay") is False) or r.get("seeds_1_2_ok") is False
    (out_dir / f"{task_id}.rs").write_text(out)
    shutil.copy(out_dir / f"{task_id}.rs", cf_.with_suffix(".rs"))
    cf_.write_text(json.dumps(r, indent=1))
    shutil.rmtree(work / "tmp", ignore_errors=True)
    shutil.rmtree(work / "vcache", ignore_errors=True)
    return r


def geomean(xs: list[float]) -> float | None:
    xs = [x for x in xs if x and x > 0]
    return math.exp(sum(math.log(x) for x in xs) / len(xs)) if xs else None


def evaluate(pruner: Path, task_ids: list[str], out_dir: Path, parallel: int = 4, workers: int = 6,
             deadline_s: int = 900, inputs: dict | None = None) -> dict:
    """inputs: optional {task_id: proof text} (default: human proofs)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    phash = pruner_key(pruner)
    rows = []
    hb = {}
    for t in task_ids:
        hb[t] = human_baseline(t)
    usable = [t for t in task_ids if hb[t]["verify_proof_okay"] and hb[t].get("rlimit")]

    def job(t):
        while free_gb() < 40 + 2 * workers:
            time.sleep(30)
        text = inputs[t] if inputs and t in inputs else human_text(t)
        return eval_task(pruner, phash, t, text, out_dir, workers, deadline_s)

    with cf.ThreadPoolExecutor(parallel) as pool:
        rows = list(pool.map(job, usable))
    for r in rows:
        h = hb[r["task_id"]]
        r["ratio_vs_human"] = r["rlimit"] / h["rlimit"] if r.get("rlimit") and h["rlimit"] else None
        r["size_ratio_vs_human"] = r["tokens"] / h["tokens"] if h["tokens"] else None
        r["wall_ratio_vs_human"] = (r["wall"] / h["wall"]) if r.get("wall") and h.get("wall") else None
    summ = {"pruner": phash, "n_tasks": len(rows), "excluded": [t for t in task_ids if t not in usable],
            "geomean_ratio": geomean([r["ratio_vs_human"] for r in rows]),
            "median_ratio": statistics.median([r["ratio_vs_human"] for r in rows]) if rows else None,
            "geomean_size_ratio": geomean([r["size_ratio_vs_human"] for r in rows]),
            "geomean_wall_ratio_accepted": geomean([r["wall_ratio_vs_human"] for r in rows if r["wall_ratio_vs_human"]]),
            "n_accepted": sum(r["accepted"] for r in rows), "n_failures": sum(bool(r["failure"]) for r in rows),
            "n_killed": sum(r["killed_at_deadline"] for r in rows),
            "prune_wall_s_total": round(sum(r["prune_wall_s"] for r in rows), 1),
            # end-to-end time of the check pipeline (pruner incl. its own verification) per proof
            "geomean_prune_wall_s": geomean([r["prune_wall_s"] for r in rows]),
            "load_at_end": open("/proc/loadavg").read().split()[0],
            "per_task": {r["task_id"]: {k: r.get(k) for k in ("ratio_vs_human", "size_ratio_vs_human",
                                                                "wall_ratio_vs_human", "accepted", "failure",
                                                                "killed_at_deadline", "prune_wall_s")}
                         for r in rows}}
    (out_dir / "summary.json").write_text(json.dumps(summ, indent=1))
    return summ


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pruner", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--tasks", default="L")
    ap.add_argument("--parallel", type=int, default=4)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--deadline", type=int, default=900)
    a = ap.parse_args()
    s = tasks.splits()
    ids = s[a.tasks] if a.tasks in ("L", "E", "E_old16") else a.tasks.split(",")
    summ = evaluate(a.pruner.resolve(), ids, a.out.resolve(), a.parallel, a.workers, a.deadline)
    print(json.dumps({k: v for k, v in summ.items() if k != "per_task"}, indent=1))


if __name__ == "__main__":
    main()
