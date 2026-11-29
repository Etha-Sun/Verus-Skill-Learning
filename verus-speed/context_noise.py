#!/usr/bin/env python3
"""Claim M with a noise floor: is proof cost context-dependent beyond seed noise?

For unchanged human proofs that exist both as a VeruSAGE task and in their
repository with an identical body, measure exact Z3 cost (rlimit from SMT-log
replay) of the same function on several seeds in three contexts:
  task  the extracted single-file task (fast_cost.py)
  alone the function alone in its repository (repo_search.cost, --verify-function)
  full  the function inside the full-project check (repo_rlimit, per seed)
and report, per function, the seed spread inside each context and the ratio
between contexts. A context effect counts only when the ranges of the two
contexts' seed samples do not overlap.

  python3 verus-speed/context_noise.py --out RUN/context_noise.json --per-project 15 --seeds 0 1 2 3 4
"""
from __future__ import annotations

import argparse
import json
import math
import statistics as st
import subprocess
import tempfile
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import fast_cost
from repo_rlimit import DEFAULT_VERUS, verus_env
from repo_search import PROJECTS, REPOS, cost as repo_cost, find_file
from slice_stub import fn_items, spans


def rehome(p: str) -> Path:
    """Task lists record paths under the home directory of the machine that made them."""
    q = Path(p)
    return q if q.exists() or q.parts[1:2] != ("home",) else Path.home().joinpath(*q.parts[3:])

RUN = Path.home() / "verus-skill-runs/verus-speed-20261122"
PREFIX = {"NR": "nrkernel", "AC": "anvil_vrs", "IR": "ironkv"}


def body(path: Path, name: str) -> list[str]:
    text = path.read_text()
    info = spans([path]).get(str(path), {})
    return [text[x["b0"]:x["b1"]] for x in fn_items(text, info) if x["name"] == name]


def pick(per_project: int) -> list[dict]:
    base = {}
    for l in (RUN / "baseline_default.jsonl").open():
        r = json.loads(l)
        if r["config"] == "default" and r["repeat"] == 0 and r.get("success"):
            base[r["task_id"]] = r
    by = defaultdict(list)
    for l in (RUN / "tasks_human_gt.jsonl").open():
        t = json.loads(l)
        tid = t["task_id"]
        parts = tid.split("__")
        proj = PREFIX.get(parts[0])
        if not proj or tid not in base or any(p.startswith("impl") for p in parts[1:-1]):
            continue
        by[proj].append((base[tid]["smt_run_ms"], t))
    out = []
    for proj, ts in by.items():
        ts.sort(key=lambda x: -x[0])
        n = 0
        for _, t in ts:
            if n >= per_project:
                break
            parts = t["task_id"].split("__")
            fn, module = parts[-1], "::".join(parts[1:-1])
            task_path = rehome(t["candidate_path"])
            files = find_file(proj, fn)
            if len(files) != 1:
                continue
            tb, rb = body(task_path, fn), body(files[0], fn)
            if len(tb) != 1 or len(rb) != 1 or tb[0] != rb[0]:
                continue
            crate = REPOS / PROJECTS[proj]["crate"]
            out.append({"task_id": t["task_id"], "project": proj, "module": module, "fn": fn,
                        "task_path": str(task_path), "rel": str(files[0].relative_to(crate))})
            n += 1
    return out


def fn_rlimit(res: dict, fn: str) -> float | None:
    v = [x["rlimit"] for k, x in res.get("functions", {}).items() if k.split("::")[-1] == fn]
    return sum(v) if v and res.get("success") else None


def full_check(project: str, seed: int, timeout: int = 7200, threads: int = 16) -> dict:
    """repo_rlimit.measure with a solver seed."""
    p = PROJECTS[project]
    crate = REPOS / p["crate"]
    with tempfile.TemporaryDirectory(prefix="vcn_") as tmp:
        cmd = [str(DEFAULT_VERUS), p["root"], *p["args"], "--rlimit", str(p["rlimit"]),
               "--num-threads", str(threads), "--log", "smt", "--log-dir", str(Path(tmp) / "lg"),
               "--smt-option", f"smt.random_seed={seed}", "--output-json"]
        proc = subprocess.run(cmd, cwd=crate, env=verus_env(), capture_output=True, text=True, timeout=timeout)
        res = json.loads(proc.stdout).get("verification-results", {})

        def one(log: Path) -> dict:
            script, owners = fast_cost.build_script(log.read_text(), None, {})
            return fast_cost.replay(script, owners, timeout, stop_early=False)["funcs"]

        funcs: dict = defaultdict(float)
        with ThreadPoolExecutor(threads) as pool:
            for part in pool.map(one, sorted((Path(tmp) / "lg").glob("*.smt2"))):
                for k, v in part.items():
                    funcs[k.split("::")[-1]] += v["rlimit"]
    return {"verified": res.get("verified"), "errors": res.get("errors"), "functions": dict(funcs)}


def analyze(rows: list[dict]) -> dict:
    out = {"functions": len(rows), "pairs": {}}
    for a, b in (("task", "alone"), ("alone", "full"), ("task", "full")):
        ratios, separated, n = [], 0, 0
        for r in rows:
            x, y = [v for v in r[a] if v], [v for v in r[b] if v]
            if len(x) < 2 or len(y) < 2:
                continue
            n += 1
            ratios.append(st.median(y) / st.median(x))
            separated += max(x) < min(y) or max(y) < min(x)
        if ratios:
            out["pairs"][f"{b}/{a}"] = {
                "n": n, "median_ratio_geomean": round(math.exp(st.mean(math.log(q) for q in ratios)), 3),
                "min": round(min(ratios), 3), "max": round(max(ratios), 3),
                "beyond_seed_range": separated}
    cvs = defaultdict(list)
    for r in rows:
        for c in ("task", "alone", "full"):
            v = [x for x in r[c] if x]
            if len(v) >= 2:
                cvs[c].append(st.pstdev(v) / st.mean(v))
    out["seed_cv_median"] = {c: round(st.median(v), 3) for c, v in cvs.items()}
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--per-project", type=int, default=15)
    ap.add_argument("--seeds", type=int, nargs="+", default=[0, 1, 2, 3, 4])
    ap.add_argument("--workers", type=int, default=16)
    ap.add_argument("--projects", nargs="*", default=list(PREFIX.values()))
    ap.add_argument("--setup-probe", action="store_true",
                    help="charge each module's solver setup to __setup__, not to its first function")
    a = ap.parse_args()
    fast_cost.SETUP_PROBE = a.setup_probe
    fns = [f for f in pick(a.per_project) if f["project"] in a.projects]
    print("functions", len(fns), {p: sum(f["project"] == p for f in fns) for p in a.projects}, flush=True)
    res = json.loads(a.out.read_text()) if a.out.exists() else {}
    res["functions"] = fns

    full = res.setdefault("full", {})
    for proj in a.projects:
        for sd in a.seeds:
            k = f"{proj}:{sd}"
            if k not in full and any(f["project"] == proj for f in fns):
                full[k] = full_check(proj, sd)
                print("full", k, full[k]["verified"], full[k]["errors"], flush=True)
                a.out.write_text(json.dumps(res, indent=1))

    jobs = [(f, c, sd) for f in fns for c in ("task", "alone") for sd in a.seeds]
    done = res.setdefault("single", {})
    todo = [j for j in jobs if f"{j[0]['task_id']}:{j[1]}:{j[2]}" not in done]

    def run(j):
        f, c, sd = j
        if c == "task":
            r = fast_cost.cost(Path(f["task_path"]).read_text(), seed=sd)
            return fn_rlimit(r, f["fn"])
        crate = REPOS / PROJECTS[f["project"]]["crate"]
        r = repo_cost(f["project"], f["rel"], (crate / f["rel"]).read_text(), f["module"], f["fn"],
                      None, 1800, seed=sd)
        if not r.get("success"):
            return None
        if fast_cost.SETUP_PROBE:
            return r["functions"].get(f["fn"])
        return r.get("rlimit")

    with ThreadPoolExecutor(a.workers) as ex:
        for i, (j, v) in enumerate(zip(todo, ex.map(run, todo))):
            done[f"{j[0]['task_id']}:{j[1]}:{j[2]}"] = v
            if i % 20 == 0:
                a.out.write_text(json.dumps(res, indent=1))
                print("single", i, len(todo), flush=True)

    rows = []
    for f in fns:
        r = {"task_id": f["task_id"], "project": f["project"]}
        for c in ("task", "alone"):
            r[c] = [done.get(f"{f['task_id']}:{c}:{sd}") for sd in a.seeds]
        r["full"] = [full.get(f"{f['project']}:{sd}", {}).get("functions", {}).get(f["fn"]) for sd in a.seeds]
        rows.append(r)
    res["rows"] = rows
    res["summary"] = {"all": analyze(rows),
                      **{p: analyze([r for r in rows if r["project"] == p]) for p in a.projects}}
    a.out.write_text(json.dumps(res, indent=1))
    print(json.dumps(res["summary"], indent=1))


if __name__ == "__main__":
    main()
