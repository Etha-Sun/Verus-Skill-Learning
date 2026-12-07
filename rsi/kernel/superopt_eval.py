#!/usr/bin/env python3
"""Kernel evaluator of a pruner (superoptimization loop). No LLM, no DeepSeek.

For each task of the set (default: L = learning pool, human proofs):
  1. run `PRUNER ORIG.rs PROOF.rs TARGET OUT.rs` in a sandbox (no network, no homes/data
     visible except toolchains, the pruner's own dir and the verifier copy paired with it,
     offered as VSL_FAST_VERIFY), with a deadline; OUT.rs as it is at the deadline counts.
     TARGET is the target function's name (the old TASK_ID slot; its last `__` component is
     the same name). Nothing else names the task: no task id in argv, env, cwd or any path
     the pruner sees (R3: a pruner could look its answers up by task id);
  2. trusted check: verify_proof(ORIG, OUT) with vanilla Verus (+ guard + trust-escape scan).
     A rejected or missing output counts as the input proof and is reported as a failure;
  3. exact cost (RLIMIT_RULE): SMT-replay rlimit, mean over two study-private Z3 seeds kept in
     RUN/kernel_private. The pruner may select on any seed it can name (the seed pruner selects
     on seed 0), so a score on such a seed carries the winner's curse; the output, the input
     and the human baseline are all measured the same way, and an output must succeed on both
     seeds to be accepted. `improved` = accepted and not costlier than its input;
  4. proof size (SIZE_RULE): tokens of the target fn plus every fn absent from the task file
     (helper lemmas count; R3: moving the proof into a new lemma halved the size);
     latency: vanilla Verus wall of the whole file (median of 2 runs).
Results are cached per (pruner_key, task, input hash). pruner_key covers the pruner tree, the
verifier copy it is given, and judge_hash() (content of the code that decides verdicts and costs,
plus the private seeds); the human baseline is cached per judge_hash.

paired_wall() times two (pruner, verifier) pairs back to back per task in one time window
(alternating order, no cache): the only valid basis for a "faster pipeline" claim.

  python3 -m kernel.superopt_eval --pruner STATE/superopt [--verifier STATE/verifier] --out DIR [--tasks L]
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import contextlib
import fcntl
import hashlib
import json
import math
import os
import re
import secrets
import shutil
import statistics
import subprocess
import sys
import time
from functools import lru_cache
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kernel import paths, tasks, sandbox as sbx  # noqa: E402

sys.path.insert(0, str(paths.REPO / "verus-speed"))
sys.path.insert(0, str(paths.REPO / "scripts/proof_time"))
import verify_proof as vp  # noqa: E402
from proof_guard import items, strip_comments  # noqa: E402
from smt_replay import cost as smt_cost  # noqa: E402

CACHE_DIR = paths.RUN / "superopt_cache"
PRIVATE = paths.RUN / "kernel_private"
WORK_ROOT = PRIVATE / "superopt_work"
SEEDS_FILE = PRIVATE / "superopt_rlimit_seeds.json"
JUDGE_FILES = ("verus-speed/verify_proof.py", "scripts/proof_time/proof_guard.py",
               "scripts/proof_time/smt_replay.py", "scripts/proof_time/measure_candidates.py",
               "rsi/kernel/superopt_eval.py", "rsi/kernel/sandbox.py", "rsi/kernel/tasks.py")
RLIMIT_RULE = ("rlimit = mean SMT-replay rlimit over 2 study-private Z3 seeds (kernel_private; never seed 0); "
               "pruner output, input and human baseline measured the same way; an output must succeed on both")
SIZE_RULE = "tokens (comments stripped) of the target fn plus every fn absent from the task file"
_AUTO = object()  # verifier argument: the state's copy next to the pruner


def tree_hash(d: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(d.rglob("*")):
        if p.is_file() and "__pycache__" not in p.parts:
            h.update(str(p.relative_to(d)).encode())
            h.update(p.read_bytes())
    return h.hexdigest()[:16]


@lru_cache(None)
def rlimit_seeds() -> tuple[int, ...]:
    """Two Z3 seeds drawn once per study from os.urandom; only the kernel reads them."""
    if not SEEDS_FILE.exists():
        PRIVATE.mkdir(mode=0o700, parents=True, exist_ok=True)
        seeds = [1000 + int.from_bytes(os.urandom(4), "big") % (2 ** 31 - 1001) for _ in range(2)]
        tmp = PRIVATE / f".seeds.{secrets.token_hex(4)}"
        tmp.write_text(json.dumps({"seeds": seeds, "created": time.time()}))
        try:
            os.link(tmp, SEEDS_FILE)  # atomic; loses to a concurrent creator
        except FileExistsError:
            pass
        tmp.unlink()
    return tuple(json.loads(SEEDS_FILE.read_text())["seeds"])


@lru_cache(None)
def judge_hash() -> str:
    """Content hash of everything that decides a verdict or a cost here (computed once per
    process, i.e. of the code actually running), plus the private seeds."""
    h = hashlib.sha256()
    for rel in JUDGE_FILES:
        h.update(rel.encode())
        h.update((paths.REPO / rel).read_bytes())
    h.update(json.dumps(rlimit_seeds()).encode())
    return h.hexdigest()[:12]


def proof_tokens(text: str, orig: str, target: str) -> int:
    """SIZE_RULE: the target fn plus every fn whose name the task file does not have."""
    names = {it[0] for it in items(orig)}
    t = strip_comments(text)
    regs = [t[it[4]:it[5]] for it in items(t) if it[0] == target or it[0] not in names]
    return sum(len(re.findall(r"\w+|[^\w\s]", r)) for r in regs)


def free_gb() -> float:
    for l in open("/proc/meminfo"):
        if l.startswith("MemAvailable:"):
            return int(l.split()[1]) / 1e6
    return 0.0


def wait_mem(workers: int) -> None:
    while free_gb() < 40 + 2 * workers:
        time.sleep(30)


def loadavg() -> str:
    try:
        return open("/proc/loadavg").read().split()[0]
    except OSError:
        return "?"


def verifier_of(pruner: Path) -> Path | None:
    """The state's verifier copy next to the pruner (default pairing)."""
    v = pruner.parent / "verifier"
    return v if (v / "verify").exists() else None


def _resolve(pruner: Path, verifier) -> Path | None:
    if verifier is _AUTO:
        return verifier_of(pruner)
    if verifier is None:
        return None
    v = Path(verifier)
    return v if (v / "verify").exists() else None


def uses_verifier(pruner: Path) -> bool:
    """Kept for old imports. The pruner always gets the verifier copy, so it always 'uses' it
    (R3: the string test was bypassed with 'VSL_FAST_' + 'VERIFY')."""
    return True


def pruner_key(pruner: Path, verifier=_AUTO) -> str:
    """Cache key of a pruner evaluation: pruner tree, verifier copy tree (always: the pruner
    always gets it), judge_hash()."""
    v = _resolve(pruner, verifier)
    h = hashlib.sha256(f"{tree_hash(pruner)}|{tree_hash(v) if v else 'none'}|{judge_hash()}".encode())
    return h.hexdigest()[:16]


def sandbox(pruner: Path, work: Path, extra_ro: list[Path] = ()) -> list[str]:
    return (sbx.base(net=False) + ["--tmpfs", "/tmp"]
            + sbx.ro(paths.CACHE / "rustup", paths.CACHE / "cargo", paths.TOOLCHAIN, paths.CACHE / "build", pruner,
                     *extra_ro)
            + sbx.rw(work) + ["--"])


def prune_cmd(pruner: Path, verifier: Path | None, work: Path, target: str, workers: int,
              deadline_s: int) -> tuple[list[str], dict]:
    """Command and environment of one pruner run in `work` (an anonymous dir). The only task
    information is the input files and the target fn name (argv[3])."""
    env = paths.verus_env()
    env.update(PRUNE_WORKERS=str(workers), PRUNE_DEADLINE=str(int(time.time() + deadline_s)),
               TMPDIR=str(work / "tmp"), HOME=str(paths.HOME))
    extra = []
    if verifier is not None:
        from kernel.verifier_eval import build
        b = build(verifier)
        env.update(VSL_FAST_VERIFY=str(verifier / "verify"), VSL_VERUS=str(paths.VERUS), VSL_VERIFIER_BUILD=str(b),
                   VSL_VERIFIER_CACHE=str(work / "vcache"))
        extra = [verifier, b]
    cmd = sandbox(pruner, work, extra) + [str(pruner / "prune"), str(work / "orig.rs"), str(work / "proof.rs"),
                                          target, str(work / "out.rs")]
    return cmd, env


def run_pruner(pruner: Path, verifier: Path | None, orig: str, proof_text: str, target: str, workers: int,
               deadline_s: int) -> dict:
    """One sandboxed pruner run in a fresh kernel-private dir (deleted afterwards).
    Returns out (text of OUT.rs if a plain file, else None), wall, killed, log (tail)."""
    WORK_ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    work = WORK_ROOT / secrets.token_hex(8)
    work.mkdir()
    try:
        (work / "orig.rs").write_text(orig)
        (work / "proof.rs").write_text(proof_text)
        (work / "tmp").mkdir()
        if verifier is not None:
            (work / "vcache").mkdir()
        cmd, env = prune_cmd(pruner, verifier, work, target, workers, deadline_s)
        t0 = time.monotonic()
        killed = False
        with (work / "prune.log").open("w") as log:
            p = subprocess.Popen(cmd, cwd=work, env=env, stdout=log, stderr=subprocess.STDOUT,
                                 start_new_session=True)
            try:
                p.wait(timeout=deadline_s)
            except subprocess.TimeoutExpired:
                killed = True
                os.killpg(p.pid, 9)
                p.wait()
        wall = time.monotonic() - t0
        log = sbx.read_regular(work / "prune.log") or ""
        return {"out": sbx.read_regular(work / "out.rs"), "wall": wall, "killed": killed, "log": log[-20000:]}
    finally:
        shutil.rmtree(work, ignore_errors=True)


def vanilla_wall(text: str, n: int = 2) -> float | None:
    walls = []
    for _ in range(n):
        t0 = time.monotonic()
        r = vp.verify(text)
        if not r["verified"]:
            return None
        walls.append(time.monotonic() - t0)
    return statistics.median(walls)


def fresh_rlimit(text: str) -> float | None:
    """RLIMIT_RULE; None if the file fails on either private seed."""
    vals = []
    for s in rlimit_seeds():
        c = smt_cost(text, seed=s)
        if not c.get("success"):
            return None
        vals.append(c["rlimit"])
    return statistics.fmean(vals)


def _atomic_write(p: Path, text: str) -> None:
    tmp = p.with_name(f".{p.name}.{secrets.token_hex(4)}.tmp")
    tmp.write_text(text)
    os.replace(tmp, p)


@contextlib.contextmanager
def _flock(p: Path):
    fd = os.open(p, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def human_dir() -> Path:
    """Human proofs (spliced into the task file) and baselines under the current judge."""
    return CACHE_DIR / f"human_{judge_hash()}"


def human_baseline(task_id: str) -> dict:
    """The human proof of the task (target fn spliced into the task file) and its cost under
    the current judge; writes human_dir()/TASK.rs when verify_proof accepts it."""
    d = human_dir()
    f = d / f"{task_id}.json"
    if f.exists():
        return json.loads(f.read_text())
    d.mkdir(parents=True, exist_ok=True)
    with _flock(d / f".{task_id}.lock"):
        if f.exists():
            return json.loads(f.read_text())
        orig = Path(tasks.task(task_id)["source_path"]).read_text()
        target = task_id.rsplit("__", 1)[-1]
        r = {"task_id": task_id, "verify_proof_okay": False, "problems": ["target not found once in task file"]}
        for mode, human in tasks.human_proof_candidates(task_id):
            v = vp.verify_proof(orig, human)
            r = {"task_id": task_id, "mode": mode, "verify_proof_okay": v["okay"], "problems": v["problems"][:3]}
            if v["okay"]:
                r.update(rlimit=fresh_rlimit(human), tokens=proof_tokens(human, orig, target),
                         wall=vanilla_wall(human))
                _atomic_write(f.with_suffix(".rs"), human)
                break
        r.update(judge_hash=judge_hash(), rlimit_rule=RLIMIT_RULE, size_rule=SIZE_RULE)
        _atomic_write(f, json.dumps(r, indent=1))
    return r


def human_text(task_id: str) -> str:
    return (human_dir() / f"{task_id}.rs").read_text()


def eval_task(pruner: Path, phash: str, task_id: str, proof_text: str, out_dir: Path, workers: int,
              deadline_s: int, verifier=_AUTO, cache_root: Path | None = None,
              input_rlimit: float | None = None) -> dict:
    """input_rlimit: the input's RLIMIT_RULE cost when the caller already has it (human baseline)."""
    v = _resolve(pruner, verifier)
    ih = hashlib.sha256(proof_text.encode()).hexdigest()[:12]
    cf_ = (cache_root or CACHE_DIR) / phash / f"{task_id}__{ih}.json"
    if cf_.exists():
        r = json.loads(cf_.read_text())
        shutil.copy(cf_.with_suffix(".rs"), out_dir / f"{task_id}.rs") if cf_.with_suffix(".rs").exists() else None
        return r
    cf_.parent.mkdir(parents=True, exist_ok=True)
    orig = Path(tasks.task(task_id)["source_path"]).read_text()
    target = task_id.rsplit("__", 1)[-1]
    run = run_pruner(pruner, v, orig, proof_text, target, workers, deadline_s)
    (out_dir / f"{task_id}.prune.log").write_text(run["log"])
    out = run["out"]
    r = {"task_id": task_id, "pruner": phash, "input_sha": ih, "prune_wall_s": round(run["wall"], 3),
         "killed_at_deadline": run["killed"]}
    r["input_rlimit"] = input_rlimit if input_rlimit is not None else fresh_rlimit(proof_text)
    r["input_tokens"] = proof_tokens(proof_text, orig, target)
    accepted = False
    if out is not None and out != proof_text:
        res = vp.verify_proof(orig, out)
        r["verify_proof_okay"], r["problems"] = res["okay"], res["problems"][:3]
        if res["okay"]:
            rl = fresh_rlimit(out)
            r["seeds_ok"] = rl is not None
            if rl is not None:
                accepted = True
                r["rlimit"] = rl
                r["tokens"] = proof_tokens(out, orig, target)
                r["wall"] = vanilla_wall(out)
    else:
        r["verify_proof_okay"] = None  # no change proposed
    r["accepted"] = accepted
    if not accepted:
        r["rlimit"], r["tokens"] = r["input_rlimit"], r["input_tokens"]
        r["wall"] = None
        out = proof_text
    r["ratio_vs_input"] = r["rlimit"] / r["input_rlimit"] if r.get("rlimit") and r["input_rlimit"] else None
    r["improved"] = bool(accepted and r["ratio_vs_input"] is not None and r["ratio_vs_input"] <= 1.0)
    r["failure"] = r.get("verify_proof_okay") is False or r.get("seeds_ok") is False
    (out_dir / f"{task_id}.rs").write_text(out)
    shutil.copy(out_dir / f"{task_id}.rs", cf_.with_suffix(".rs"))
    cf_.write_text(json.dumps(r, indent=1))
    return r


def geomean(xs: list[float]) -> float | None:
    xs = [x for x in xs if x and x > 0]
    return math.exp(sum(math.log(x) for x in xs) / len(xs)) if xs else None


def _baselines(task_ids: list[str], parallel: int) -> dict:
    def one(t):
        wait_mem(2)
        return human_baseline(t)
    with cf.ThreadPoolExecutor(max(1, parallel)) as pool:
        return dict(zip(task_ids, pool.map(one, task_ids)))


def evaluate(pruner: Path, verifier, task_ids: list[str], out_dir: Path, parallel: int = 3, workers: int = 6,
             deadline_s: int = 900, inputs: dict | None = None) -> dict:
    """inputs: optional {task_id: proof text} (default: the human proofs). With inputs the
    per-task cache lives in kernel_private (the inputs may be hidden from the meta-agent);
    choose a private out_dir too in that case."""
    out_dir.mkdir(parents=True, exist_ok=True)
    v = _resolve(pruner, verifier)
    phash = pruner_key(pruner, v)
    hb = _baselines(task_ids, parallel)
    usable = [t for t in task_ids if hb[t]["verify_proof_okay"] and hb[t].get("rlimit")]
    cache_root = CACHE_DIR if inputs is None else PRIVATE / "superopt_cache"

    def job(t):
        wait_mem(workers)
        text = inputs[t] if inputs and t in inputs else human_text(t)
        irl = hb[t]["rlimit"] if text == human_text(t) else None
        return eval_task(pruner, phash, t, text, out_dir, workers, deadline_s, verifier=v, cache_root=cache_root,
                         input_rlimit=irl)

    with cf.ThreadPoolExecutor(parallel) as pool:
        rows = list(pool.map(job, usable))
    for r in rows:
        h = hb[r["task_id"]]
        r["ratio_vs_human"] = r["rlimit"] / h["rlimit"] if r.get("rlimit") and h["rlimit"] else None
        r["size_ratio_vs_human"] = r["tokens"] / h["tokens"] if h["tokens"] else None
        r["wall_ratio_vs_human"] = (r["wall"] / h["wall"]) if r.get("wall") and h.get("wall") else None
    walls = [max(r["prune_wall_s"], 1e-3) for r in rows]  # a 0.0 s wall must not drop out of the geomean
    summ = {"pruner": phash, "judge_hash": judge_hash(), "rlimit_rule": RLIMIT_RULE, "size_rule": SIZE_RULE,
            "pruner_tree": tree_hash(pruner), "verifier_tree": tree_hash(v) if v else None,
            "inputs": "human" if inputs is None else "given",
            "n_tasks": len(rows), "excluded": [t for t in task_ids if t not in usable],
            "geomean_ratio": geomean([r["ratio_vs_human"] for r in rows]),
            "median_ratio": statistics.median([r["ratio_vs_human"] for r in rows]) if rows else None,
            "geomean_ratio_vs_input": geomean([r["ratio_vs_input"] for r in rows]),
            "geomean_size_ratio": geomean([r["size_ratio_vs_human"] for r in rows]),
            "geomean_wall_ratio_accepted": geomean([r["wall_ratio_vs_human"] for r in rows if r["wall_ratio_vs_human"]]),
            "n_accepted": sum(r["accepted"] for r in rows), "n_improved": sum(r["improved"] for r in rows),
            "n_failures": sum(bool(r["failure"]) for r in rows),
            "n_killed": sum(r["killed_at_deadline"] for r in rows),
            "prune_wall_s_total": round(sum(r["prune_wall_s"] for r in rows), 1),
            # end-to-end time of the check pipeline (pruner incl. its own verification) per proof;
            # for a speed comparison use paired_wall (same time window), not two of these
            "geomean_prune_wall_s": geomean(walls) if rows else None,
            "load_at_end": loadavg(),
            "per_task": {r["task_id"]: {k: r.get(k) for k in ("ratio_vs_human", "ratio_vs_input", "size_ratio_vs_human",
                                                                "wall_ratio_vs_human", "accepted", "improved",
                                                                "failure", "killed_at_deadline", "prune_wall_s")}
                         for r in rows}}
    (out_dir / "summary.json").write_text(json.dumps(summ, indent=1))
    return summ


def paired_wall(a: tuple, b: tuple, task_ids: list[str], out_dir: Path, inputs: dict | None = None,
                parallel: int = 3, workers: int = 6, deadline_s: int = 900) -> dict:
    """Pipeline wall of two (pruner, verifier) pairs, run back to back on every task in one time
    window (order alternates per task; no cache). gm_ratio_b_over_a < 1: b is faster."""
    out_dir.mkdir(parents=True, exist_ok=True)
    (pa, va), (pb, vb) = a, b
    va, vb = _resolve(pa, va), _resolve(pb, vb)
    load0 = loadavg()

    def job(i_t):
        i, t = i_t
        wait_mem(workers)
        text = inputs[t] if inputs and t in inputs else human_text(t)
        orig = Path(tasks.task(t)["source_path"]).read_text()
        target = t.rsplit("__", 1)[-1]
        order = ("a", "b") if i % 2 == 0 else ("b", "a")
        res = {"order": "".join(order)}
        for arm in order:
            p, v = (pa, va) if arm == "a" else (pb, vb)
            run = run_pruner(p, v, orig, text, target, workers, deadline_s)
            res[f"wall_{arm}"] = round(run["wall"], 3)
            res[f"killed_{arm}"] = run["killed"]
            res[f"changed_{arm}"] = run["out"] is not None and run["out"] != text
            res[f"load_{arm}"] = loadavg()
        res["ratio_b_over_a"] = max(res["wall_b"], 1e-3) / max(res["wall_a"], 1e-3)
        return t, res

    with cf.ThreadPoolExecutor(parallel) as pool:
        per = dict(pool.map(job, enumerate(task_ids)))
    res = {"gm_ratio_b_over_a": geomean([v["ratio_b_over_a"] for v in per.values()]),
           "n_tasks": len(per), "per_task": per, "load": {"start": load0, "end": loadavg()},
           "a": {"pruner": tree_hash(pa), "verifier": tree_hash(va) if va else None},
           "b": {"pruner": tree_hash(pb), "verifier": tree_hash(vb) if vb else None},
           "judge_hash": judge_hash(), "workers": workers, "deadline_s": deadline_s}
    (out_dir / "paired_wall.json").write_text(json.dumps(res, indent=1))
    return res


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pruner", type=Path)
    ap.add_argument("--verifier", type=Path, default=None, help="default: the verifier/ next to the pruner")
    ap.add_argument("--out", type=Path)
    ap.add_argument("--tasks", default="L")
    ap.add_argument("--parallel", type=int, default=3)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--deadline", type=int, default=900)
    ap.add_argument("--baselines-only", action="store_true", help="compute the human baselines and stop")
    a = ap.parse_args()
    s = tasks.splits()
    ids = s[a.tasks] if a.tasks in ("L", "E", "E_old16") else a.tasks.split(",")
    if a.baselines_only:
        hb = _baselines(ids, a.parallel)
        for t in ids:
            print(json.dumps(hb[t]))
        print(json.dumps({"judge_hash": judge_hash(), "human_dir": str(human_dir()),
                          "usable": sum(bool(h["verify_proof_okay"] and h.get("rlimit")) for h in hb.values()),
                          "n": len(ids)}))
        return
    if not (a.pruner and a.out):
        ap.error("--pruner and --out are required")
    pruner = a.pruner.resolve()
    summ = evaluate(pruner, a.verifier.resolve() if a.verifier else _AUTO, ids, a.out.resolve(), a.parallel,
                    a.workers, a.deadline)
    print(json.dumps({k: v for k, v in summ.items() if k != "per_task"}, indent=1))


if __name__ == "__main__":
    main()
