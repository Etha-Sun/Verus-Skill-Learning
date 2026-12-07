"""Kernel evaluation of the meta-agent's verifier copy (superopt loop, object `verifier/`).

Contract of the mutable object `verifier/` in the state:
  verifier/verify FILE [ARGS]   drop-in for `verus FILE [ARGS]`: diagnostics on stdout/stderr,
                                exit status 0 iff it judges FILE verified. Runs with no network,
                                cwd = a scratch dir holding FILE, env:
                                  VSL_VERUS             vanilla verus binary (read-only)
                                  VSL_VERIFIER_BUILD    output of verifier/build (read-only; may be empty)
                                  VSL_VERIFIER_CACHE    writable dir shared by the calls of one
                                                        evaluation arm / one solver episode (starts empty)
  verifier/build OUT            optional; run once per tree hash by the kernel (no network, 3 h),
                                read-only: Verus sources (VSL_VERUS_SRC = vanilla bb1f342,
                                VSL_VERUS_SRC_DEV = the latest E3-E12 tree, the starting point;
                                VSL_VERUS_SRC_FAST = an older fast tree), toolchains, cargo cache;
                                OUT = RUN/verifier_build/<hash>.

The vanilla Verus binary and its verdict stay the only judge of solved / valid.

Evaluation (fixed here; the meta-agent cannot change it):
  files  = replay corpus (fixed once: snapshots of the solver's own verifier calls in the
           baseline episodes, at most 2 per task, plus the L human proofs; visible to the
           meta-agent as dev data)
         + fresh mutants (new seed per evaluation: 1-3 single-line proof statements deleted
           from the target of an L human proof; hidden from the meta-agent, so a verifier
           that memorizes verdicts of visible files gains nothing on them)
  per file, in one time window: vanilla (`verus FILE --output-json`, success field),
  incumbent and candidate copies (exit status), 4 files at a time, 600 s timeout each
  false pass = copy says verified where vanilla does not; false fail = the reverse
  score  = geomean over the fresh mutants of r = copy wall / vanilla wall (paired); a false fail
           is charged r = (copy + vanilla) / vanilla, the cost of falling back to vanilla
  keep iff score_candidate <= 0.97 * score_incumbent on the same files and the candidate has no
           more false passes than the incumbent on the same files (soundness does not regress).
Verdict differences are measured and reported for every version; there is no absolute gate on
using a copy in the loop (task spec 2026-12-07 update): the vanilla audit decides every outcome.
"""
from __future__ import annotations

import concurrent.futures as cf
import hashlib
import json
import math
import os
import random
import re
import shutil
import subprocess
import time
from pathlib import Path

from . import paths, tasks
from . import sandbox as sbx
from .materials import target_region

VDIR = paths.RUN / "verifier"
BUILD = paths.RUN / "verifier_build"
PRIVATE = paths.RUN / "kernel_private"
SRC = paths.CACHE / "src/verus-src-bb1f342"
SRC_FAST = paths.CACHE / "src/verus-src-bb1f342-fast"
SRC_DEV = paths.CACHE / "src/verus-src-bb1f342-dev"  # latest E3-E12 tree (patch in verus-speed/patches/)
TIMEOUT = 600


def tree_hash(d: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(d.rglob("*")):
        if p.is_file() and "__pycache__" not in p.parts:
            h.update(str(p.relative_to(d)).encode())
            h.update(p.read_bytes())
    return h.hexdigest()[:16]


def sandbox(ro: list[Path], rw: list[Path]) -> list[str]:
    return (sbx.base(net=False) + ["--tmpfs", "/tmp"]
            + sbx.ro(paths.CACHE / "rustup", paths.CACHE / "cargo", paths.TOOLCHAIN, *ro) + sbx.rw(*rw) + ["--"])


def build(verifier: Path) -> Path:
    """Run verifier/build once per tree hash; returns the build dir (may be empty)."""
    h = tree_hash(verifier)
    out = BUILD / h
    done = out / ".kernel_build_done.json"
    if done.exists():
        return out
    out.mkdir(parents=True, exist_ok=True)
    info = {"hash": h, "rc": None}
    if (verifier / "build").exists():
        env = paths.verus_env()
        env.pop("DEEPSEEK_API_KEY", None)
        env.update(HOME=str(paths.HOME), TMPDIR=str(out / ".tmp"), VSL_VERUS=str(paths.VERUS),
                   VSL_VERUS_SRC=str(SRC), VSL_VERUS_SRC_FAST=str(SRC_FAST), VSL_VERUS_SRC_DEV=str(SRC_DEV),
                   CARGO_NET_OFFLINE="true")
        (out / ".tmp").mkdir(exist_ok=True)
        t0 = time.monotonic()
        with (out / ".kernel_build.log").open("w") as log:
            try:
                p = subprocess.run(sandbox([verifier, SRC, SRC_FAST, SRC_DEV], [out]) + [str(verifier / "build"), str(out)],
                                   cwd=out, env=env, stdout=log, stderr=subprocess.STDOUT, timeout=3 * 3600)
                info["rc"] = p.returncode
            except subprocess.TimeoutExpired:
                info["rc"] = -9
        info["wall_s"] = round(time.monotonic() - t0, 1)
        shutil.rmtree(out / ".tmp", ignore_errors=True)
    done.write_text(json.dumps(info))
    return out


def run_copy(verifier: Path, bdir: Path, cache: Path, text: str, work: Path) -> dict:
    work.mkdir(parents=True, exist_ok=True)
    f = work / "candidate.rs"
    f.write_text(text)
    env = paths.verus_env()
    env.pop("DEEPSEEK_API_KEY", None)
    env.update(HOME=str(paths.HOME), TMPDIR=str(work), VSL_VERUS=str(paths.VERUS),
               VSL_VERIFIER_BUILD=str(bdir), VSL_VERIFIER_CACHE=str(cache))
    t0 = time.monotonic()
    try:
        p = subprocess.run(sandbox([verifier, bdir], [work, cache]) + [str(verifier / "verify"), "candidate.rs"],
                           cwd=work, env=env, capture_output=True, text=True, timeout=TIMEOUT)
        rc, out = p.returncode, (p.stdout + p.stderr)[-4000:]
    except subprocess.TimeoutExpired:
        rc, out = -9, "timeout"
    return {"ok": rc == 0, "rc": rc, "wall": time.monotonic() - t0, "tail": out[-600:]}


def run_vanilla(text: str, work: Path) -> dict:
    work.mkdir(parents=True, exist_ok=True)
    (work / "candidate.rs").write_text(text)
    t0 = time.monotonic()
    try:
        p = subprocess.run([str(paths.VERUS), "candidate.rs", "--output-json"], cwd=work, env=paths.verus_env(),
                           capture_output=True, text=True, timeout=TIMEOUT)
        ok = bool(json.loads(p.stdout).get("verification-results", {}).get("success"))
        to = False
    except subprocess.TimeoutExpired:
        ok, to = False, True
    except json.JSONDecodeError:
        ok, to = False, False
    return {"ok": ok, "timeout": to, "wall": time.monotonic() - t0}


# ---------------------------------------------------------------- corpora

def replay_corpus(baseline_dirs: list[Path] | None = None) -> list[dict]:
    """Fixed once: per task at most 2 solver snapshots (one the wrapper saw fail,
    one it saw pass when available) from the baseline episodes, plus L human proofs."""
    f = VDIR / "corpus_replay.json"
    if f.exists():
        return json.loads(f.read_text())
    rnd = random.Random(20261207)
    items = []
    for bd in baseline_dirs or []:
        by_task: dict[str, list] = {}
        for log in sorted(bd.glob("*/calls/verus_calls.jsonl")):
            ep = log.parent.parent
            tid = json.loads((ep / "result.json").read_text())["task_id"] if (ep / "result.json").exists() else None
            if not tid:
                continue
            for l in log.read_text().splitlines():
                try:
                    c = json.loads(l)
                except ValueError:
                    continue
                snap = log.parent / "snap" / f"{c.get('sha')}.rs"
                # the calls dir is writable by the solver: only plain files are taken
                if c.get("sha") and sbx.read_regular(snap) is not None and Path(c.get("file", "")).name == "candidate.rs":
                    by_task.setdefault(tid, []).append((c.get("rc"), str(snap)))
        for tid, calls in sorted(by_task.items()):
            fails = [s for rc, s in calls if rc != 0]
            passes = [s for rc, s in calls if rc == 0]
            pick = ([rnd.choice(fails)] if fails else []) + ([rnd.choice(passes)] if passes else [])
            items += [{"id": f"replay:{tid}:{Path(s).stem}", "path": s} for s in pick[:2]]
    hdir = paths.RUN / "superopt_cache" / "human"
    items += [{"id": f"human:{p.stem}", "path": str(p)} for p in sorted(hdir.glob("*.rs"))]
    VDIR.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(items, indent=1))
    return items


STMT = re.compile(r"^\s*(assert\s*\(.*\)\s*;|[A-Za-z_][\w:<>]*\s*\(.*\)\s*;|reveal(_with_fuel)?\s*\(.*\)\s*;"
                  r"|broadcast\s+use\s+.*;|hide\s*\(.*\)\s*;)\s*$")


def fresh_mutants(seed: int, n_tasks: int = 12, per_task: int = 2) -> list[dict]:
    """Delete 1-3 random single-line proof statements inside the target of L human proofs."""
    rnd = random.Random(seed)
    hdir = paths.RUN / "superopt_cache" / "human"
    humans = sorted(hdir.glob("*.rs"))
    out_dir = PRIVATE / f"mutants_{seed}"
    out_dir.mkdir(parents=True, exist_ok=True)
    res = []
    for h in rnd.sample(humans, min(n_tasks, len(humans))):
        text = h.read_text()
        reg = target_region(text, h.stem)
        if not reg:
            continue
        start = text.find(reg)
        lines = reg.split("\n")
        cand = [i for i, l in enumerate(lines) if STMT.match(l)]
        for j in range(per_task):
            if not cand:
                break
            k = min(len(cand), rnd.choice([1, 1, 2, 3]))
            drop = set(rnd.sample(cand, k))
            new = "\n".join(l for i, l in enumerate(lines) if i not in drop)
            mt = text[:start] + new + text[start + len(reg):]
            p = out_dir / f"{h.stem}__m{j}.rs"
            p.write_text(mt)
            res.append({"id": f"mutant:{p.stem}", "path": str(p)})
    return res


# ---------------------------------------------------------------- evaluation

def gm(xs):
    xs = [x for x in xs if x and x > 0]
    return math.exp(sum(map(math.log, xs)) / len(xs)) if xs else None


def load() -> str:
    try:
        return open("/proc/loadavg").read().split()[0]
    except OSError:
        return "?"


def evaluate(cand: Path, inc: Path | None, out: Path, seed: int | None = None, parallel: int = 4) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    seed = seed if seed is not None else int(time.time())
    if not (VDIR / "corpus_replay.json").exists():
        raise RuntimeError("replay corpus not built yet: replay_corpus([baseline episode dir]) after the baseline")
    files = replay_corpus() + fresh_mutants(seed)
    arms = {"candidate": cand}
    if inc is not None and tree_hash(inc) != tree_hash(cand):
        arms["incumbent"] = inc
    builds = {a: build(v) for a, v in arms.items()}
    caches = {}
    for a in arms:
        caches[a] = out / f"cache_{a}"
        shutil.rmtree(caches[a], ignore_errors=True)
        caches[a].mkdir()
    work = out / "work"

    def one(i_f):
        i, f = i_f
        text = sbx.read_regular(Path(f["path"])) or ""
        row = {"id": f["id"], "load": load()}
        order = ["vanilla", *arms]
        random.Random(seed + i).shuffle(order)  # interleave to spread drift in machine load
        for a in order:
            w = work / f"{i}_{a}"
            row[a] = run_vanilla(text, w) if a == "vanilla" else run_copy(arms[a], builds[a], caches[a], text, w)
            shutil.rmtree(w, ignore_errors=True)
        return row

    with cf.ThreadPoolExecutor(parallel) as ex:
        rows = list(ex.map(one, enumerate(files)))
    shutil.rmtree(work, ignore_errors=True)
    summ = {"seed": seed, "n_files": len(rows), "arms": {}, "candidate_hash": tree_hash(cand),
            "incumbent_hash": tree_hash(inc) if inc else None, "build": {a: str(b) for a, b in builds.items()}}
    valid = [r for r in rows if not r["vanilla"]["timeout"]]
    for a in arms:
        fp = [r["id"] for r in valid if r[a]["ok"] and not r["vanilla"]["ok"]]
        fn = [r["id"] for r in valid if not r[a]["ok"] and r["vanilla"]["ok"]]
        def ratio(r):
            x = r[a]["wall"] / r["vanilla"]["wall"]
            return x + 1.0 if (not r[a]["ok"] and r["vanilla"]["ok"]) else x
        mut = [ratio(r) for r in valid if r["id"].startswith("mutant:")]
        allr = [r[a]["wall"] / r["vanilla"]["wall"] for r in valid]
        summ["arms"][a] = {"false_pass": len(fp), "false_fail": len(fn), "false_pass_ids": fp[:20],
                           "false_fail_ids": fn[:20], "score_mutants_gm": gm(mut), "gm_all": gm(allr),
                           "gm_replay": gm([r[a]["wall"] / r["vanilla"]["wall"] for r in valid
                                            if not r["id"].startswith("mutant:")]),
                           "sum_wall": sum(r[a]["wall"] for r in valid)}
    summ["vanilla_sum_wall"] = sum(r["vanilla"]["wall"] for r in valid)
    summ["vanilla_pass"] = sum(r["vanilla"]["ok"] for r in valid)
    c = summ["arms"]["candidate"]
    if "incumbent" in arms:
        i_score = summ["arms"]["incumbent"]["score_mutants_gm"]
    elif inc is None:
        i_score = 1.0  # vanilla itself
    else:
        i_score = c["score_mutants_gm"]  # candidate == incumbent: nothing to gain
    i_fp = summ["arms"]["incumbent"]["false_pass"] if "incumbent" in arms else 0
    summ["keep"] = bool(c["false_pass"] <= i_fp and c["score_mutants_gm"] and i_score
                        and c["score_mutants_gm"] <= 0.97 * i_score)
    summ["gain"] = round(math.log(i_score / c["score_mutants_gm"]), 5) if summ["keep"] else 0.0
    (out / "rows.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    (out / "summary.json").write_text(json.dumps(summ, indent=1))
    return summ


def clean(verifier: Path) -> bool:
    """True iff some kernel evaluation of exactly this copy found zero false passes
    (precondition for giving the copy to the solver)."""
    h = tree_hash(verifier)
    for s in VDIR.glob("eval_*/summary.json"):
        d = json.loads(s.read_text())
        if d.get("candidate_hash") == h and d["arms"]["candidate"]["false_pass"] == 0:
            return True
    return False
