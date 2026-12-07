#!/usr/bin/env python3
"""Kernel evaluator of a pruner (superoptimization loop). No LLM, no DeepSeek.

For each task of the set (default: L = learning pool, human proofs):
  1. run `PRUNER ORIG.rs PROOF.rs TARGET OUT.rs` in a sandbox (no network, no homes/data
     visible except toolchains, the pruner's own dir and the verifier copy paired with it,
     offered as VSL_FAST_VERIFY), with a deadline; OUT.rs as it is at the deadline counts.
     TARGET is the target function's name (the old TASK_ID slot; its last `__` component is
     the same name). Nothing else names the task: no task id in argv, env, cwd or any path
     the pruner sees (R3: a pruner could look its answers up by task id); its dirs are at
     fixed in-sandbox paths, so nothing it sees or logs names a host path under RUN (R6-1(b));
  2. trusted check: verify_proof(ORIG, OUT) with vanilla Verus (+ guard + trust-escape scan),
     and the neighbour rule (R4 F9): every fn of the task file other than the target (item
     text incl. attributes, comments stripped, whitespace normalized, same order) and the
     query attributes outside fn items must be as in the input. A rejected or missing output
     counts as the input proof and is reported as a failure;
  3. exact cost (RLIMIT_RULE): SMT-replay rlimit of the target fn, of every fn absent from the
     task file and of the queries outside any Function-Def (spec termination checks), mean over
     two study-private Z3 seeds kept in RUN/kernel_private (R4 F9: the whole-file rlimit let a
     pruner move proof work into an existing lemma or add spinoff_prover to neighbours). The
     pruner may select on any seed it can name (the seed pruner selects on seed 0), so a score
     on such a seed carries the winner's curse; the output, the input and the human baseline
     are all measured the same way, and an output must succeed on both seeds to be accepted.
     `improved` = accepted and not costlier than its input;
  4. proof size (SIZE_RULE): tokens of the target fn plus every fn absent from the task file
     (helper lemmas count; R3: moving the proof into a new lemma halved the size);
     latency: vanilla Verus wall of the whole file (median of 2 runs).
Results are cached per (pruner_key, task, input hash). pruner_key covers the pruner tree, the
verifier copy it is given, and judge_hash() (content of the code that decides verdicts and costs,
plus the private seeds); the human baseline is cached per judge_hash: L tasks under
RUN/superopt_cache/human_<judge> (the meta-agent has seen L), every other task (E) under
RUN/kernel_private/human_<judge> only.

Paired evaluation (R4 F2): evaluate_paired() runs an incumbent and a candidate (pruner, verifier)
pair on the same tasks in one time window, back to back per task (the arm that starts first
alternates with the task index), both fresh (no per-task cache), and reports per-arm aggregates
and the paired statistics (geomean over tasks of cand/inc cost, wins / losses / ties).
evaluate_paired_hidden() (R4 F3) does the same on the hidden set, the E tasks whose human proof
the kernel accepts: baselines, per-task outputs, logs and rows stay in RUN/kernel_private; the
out dir (meta-visible) gets a minimal summary (R6-3: task count, W/L/T/noisy, the cost and wall
geomean ratios at 2 significant digits); the keep verdict reads the full-precision summary,
hidden_full_summary(out dir), kept in RUN/kernel_private (R6-10).

Every pruner runs in its own scope (sandbox.run_limited, R6-6): its exit status and a scope stop
for exceeding MemoryMax (counted as killed; OUT.rs as it is counts) are in the rows; a scope that
did not start raises sandbox.ScopeError and nothing of that run is cached or summarized.

paired_wall() times two (pruner, verifier) pairs back to back per task in one time window
(alternating order, no cache, no judge).

  python3 -m kernel.superopt_eval --pruner STATE/superopt [--verifier STATE/verifier] --out DIR [--tasks L]
  python3 -m kernel.superopt_eval --paired hidden|L --inc-pruner P --inc-verifier V --pruner P2 --verifier V2 --out DIR
  python3 -m kernel.superopt_eval --tasks L|E --baselines-only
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
import sys
import tempfile
import time
import traceback
from functools import lru_cache
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kernel import paths, tasks, sandbox as sbx  # noqa: E402

sys.path.insert(0, str(paths.REPO / "verus-speed"))
sys.path.insert(0, str(paths.REPO / "scripts/proof_time"))
import verify_proof as vp  # noqa: E402
from proof_guard import RLIMIT, SPINOFF, items, mask, norm, strip_comments  # noqa: E402
from smt_replay import cost as smt_cost  # noqa: E402

CACHE_DIR = paths.RUN / "superopt_cache"
PRIVATE = paths.RUN / "kernel_private"
WORK_ROOT = PRIVATE / "superopt_work"
HIDDEN_ROOT = PRIVATE / "superopt_hidden"  # per-task rows, outputs and logs of the hidden set
SEEDS_FILE = PRIVATE / "superopt_rlimit_seeds.json"
JUDGE_FILES = ("verus-speed/verify_proof.py", "scripts/proof_time/proof_guard.py",
               "scripts/proof_time/smt_replay.py", "scripts/proof_time/measure_candidates.py",
               "rsi/kernel/superopt_eval.py", "rsi/kernel/sandbox.py", "rsi/kernel/tasks.py")
RLIMIT_RULE = ("rlimit = SMT-replay rlimit of the target fn + every fn absent from the task file + the queries "
               "outside any Function-Def (spec termination checks), mean over 2 study-private Z3 seeds "
               "(kernel_private; never seed 0); an output that changes any other fn of the task file (item text "
               "incl. attributes, comments stripped, whitespace normalized, same order) or a query attribute "
               "outside fn items, relative to its input, counts as its input (failure); a human proof must "
               "satisfy the same rule against the task file; pruner output, input and human baseline measured "
               "the same way; an output must succeed on both seeds")
SIZE_RULE = "tokens (comments stripped) of the target fn plus every fn absent from the task file"
TIE_REL = 0.001  # paired: |cand/inc - 1| <= TIE_REL is a tie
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


def scored_rlimit(functions: dict, text: str, orig: str, target: str) -> float:
    """RLIMIT_RULE on one smt_replay result: owners are Verus Function-Def paths (the fn name
    is the last `::` component); counted are the target, every fn of `text` whose name the
    task file lacks, and `<none>` (queries before the first Function-Def of a log: spec
    termination checks; also the module prelude's first internalization when one comes first,
    so a new recursive spec fn cannot take it off the target). Not counted: the other fns of
    the task file and non-fn owners (consts, derived impls), which the neighbour rule keeps as
    in the input."""
    names = {it[0] for it in items(orig)}
    keep = {target} | ({it[0] for it in items(text)} - names)
    return float(sum(v["rlimit"] for k, v in functions.items()
                     if k == "<none>" or k.rsplit("::", 1)[-1] in keep))


BROADCAST_USE = r"\bbroadcast\s+use\b[^;]*;"
COMPUTE_PAT = r"\bby\s*\(\s*(compute|compute_only|integer_ring)\b|\binteger_ring\b"


def _query_attrs_outside(t: str, its) -> list[str]:
    """spinoff_prover / rlimit attributes and `broadcast use` statements outside fn items (on an
    impl, a mod, the module), in order. R5-10: the guard ignores `use` lines, and a module-level
    `broadcast use` changes what every fn of the file sees."""
    m = mask(t)
    spans = [(it[4], it[5]) for it in its]
    out = []
    for pat in (SPINOFF, RLIMIT, BROADCAST_USE):
        for x in re.finditer(pat, m):
            if not any(a <= x.start() < b for a, b in spans):
                out.append((x.start(), norm(t[x.start():x.end()])))
    return [a for _, a in sorted(out)]


def neighbour_changes(text: str, ref: str, orig: str, target: str) -> list[str]:
    """Neighbour rule (R4 F9): names of the fns of the task file `orig` other than `target`
    whose item text (attributes included, comments stripped, whitespace normalized) or order
    differs between `ref` and `text`, plus "(query attributes outside fns)" when the
    spinoff_prover / rlimit attributes outside fn items differ. [] = the rule holds.
    Raises ValueError if a text does not parse."""
    names = {it[0] for it in items(orig)} - {target}

    def seq(x: str):
        t = strip_comments(x)
        its = items(t)
        return [(it[0], norm(t[it[4]:it[5]])) for it in its if it[0] in names], _query_attrs_outside(t, its)

    (a, qa), (b, qb) = seq(ref), seq(text)
    out = []
    if a != b:
        out = sorted({n for n, _ in set(a) ^ set(b)}) or ["(order of fns)"]
    if qa != qb:
        out.append("(query attributes or broadcast use outside fns)")
    return out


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


def sandbox(pruner: Path, work: Path, verifier: Path | None = None, vbuild: Path | None = None) -> list[str]:
    """R6-1(b): the pruner, its work dir, the verifier copy and its build dir at fixed
    in-sandbox paths (sbx.IN_*), cwd = the work dir."""
    return (sbx.base(net=False) + ["--tmpfs", "/tmp"]
            + sbx.ro(paths.CACHE / "rustup", paths.CACHE / "cargo", paths.TOOLCHAIN, paths.CACHE / "build")
            + sbx.at(ro={sbx.IN_PRUNER: pruner, sbx.IN_VERIFIER: verifier, sbx.IN_VBUILD: vbuild},
                     rw={sbx.IN_WORK: work})
            + ["--chdir", str(sbx.IN_WORK), "--"])


def prune_cmd(pruner: Path, verifier: Path | None, work: Path, target: str, workers: int,
              deadline_s: int) -> tuple[list[str], dict]:
    """Sandbox command (without the scope prefix) and environment of one pruner run in `work`
    (an anonymous dir, seen as sbx.IN_WORK). The only task information is the input files and
    the target fn name (argv[3]); no argv, env or cwd entry names a host path under RUN (R6-1(b))."""
    w = sbx.IN_WORK
    env = paths.verus_env()
    env.update(PRUNE_WORKERS=str(workers), PRUNE_DEADLINE=str(int(time.time() + deadline_s)),
               TMPDIR=str(w / "tmp"), HOME=str(paths.HOME))
    b = None
    if verifier is not None:
        from kernel.verifier_eval import build
        b = build(verifier)
        env.update(VSL_FAST_VERIFY=str(sbx.IN_VERIFIER / "verify"), VSL_VERUS=str(paths.VERUS),
                   VSL_VERIFIER_BUILD=str(sbx.IN_VBUILD), VSL_VERIFIER_CACHE=str(w / "vcache"))
    cmd = sandbox(pruner, work, verifier, b) + [
        str(sbx.IN_PRUNER / "prune"), str(w / "orig.rs"), str(w / "proof.rs"), target, str(w / "out.rs")]
    return cmd, sbx.scrub(env)


def run_pruner(pruner: Path, verifier: Path | None, orig: str, proof_text: str, target: str, workers: int,
               deadline_s: int) -> dict:
    """One sandboxed pruner run in a fresh kernel-private dir (deleted afterwards), in its own
    scope (sbx.run_limited). Returns out (text of OUT.rs if a plain file, else None), wall,
    killed (deadline or a scope stopped for exceeding MemoryMax: OUT.rs as it is counts),
    scope_oom, rc, log (tail). Raises sbx.ScopeError when the scope did not start."""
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
        # an anonymous host file, not one in the work dir: the sandbox's /proc/1/fd/1 would name it
        with tempfile.TemporaryFile() as logf:
            r = sbx.run_limited(cmd, workers, 4 * workers + 2, timeout=deadline_s, cwd=work, env=env,
                                stdout=logf)
            logf.seek(0, os.SEEK_END)
            logf.seek(max(0, logf.tell() - 80000))
            log = logf.read().decode(errors="replace")
        return {"out": sbx.read_regular(work / "out.rs"), "wall": r["wall"], "killed": r["killed"] or r["scope_oom"],
                "scope_oom": r["scope_oom"], "rc": r["rc"], "log": log[-20000:]}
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


def fresh_cost(text: str, orig: str, target: str) -> dict | None:
    """RLIMIT_RULE: {"rlimit": scored rlimit, "rlimit_file": whole-file rlimit} (means over the
    private seeds); None if the file fails on either seed."""
    vals, whole = [], []
    for s in rlimit_seeds():
        c = smt_cost(text, seed=s)
        if not c.get("success"):
            return None
        vals.append(scored_rlimit(c.get("functions") or {}, text, orig, target))
        whole.append(c["rlimit"])
    return {"rlimit": statistics.fmean(vals), "rlimit_file": statistics.fmean(whole)}


def fresh_rlimit(text: str, orig: str, target: str) -> float | None:
    c = fresh_cost(text, orig, target)
    return c["rlimit"] if c else None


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


def _task_file(task_id: str) -> str:
    return Path(tasks.task(task_id)["source_path"]).read_text()


def _target(task_id: str) -> str:
    return task_id.rsplit("__", 1)[-1]


def _human_candidates(task_id: str) -> list[tuple[str, str]]:
    return tasks.human_proof_candidates(task_id)


def is_private_task(task_id: str) -> bool:
    """Every task outside L (the meta-agent has seen the L human proofs, nothing else)."""
    return task_id not in tasks.splits()["L"]


def _under(p: Path, root: Path) -> bool:
    try:
        Path(p).resolve().relative_to(Path(root).resolve())
        return True
    except ValueError:
        return False


def human_dir(private: bool = False) -> Path:
    """Human proofs (spliced into the task file) and baselines under the current judge: L tasks
    in the meta-visible cache, every other task (E) in kernel_private (R4 F3)."""
    return (PRIVATE if private else CACHE_DIR) / f"human_{judge_hash()}"


def _hdir(task_id: str) -> Path:
    d = human_dir(is_private_task(task_id))
    if is_private_task(task_id) and not d.exists():
        PRIVATE.mkdir(mode=0o700, parents=True, exist_ok=True)
        d.mkdir(mode=0o700, exist_ok=True)
    return d


def usable(h: dict) -> bool:
    """A human baseline the evaluation can use: verify_proof accepts it, it keeps the other fns
    of the task file (neighbour rule) and its cost is defined on both private seeds."""
    return bool(h.get("verify_proof_okay") and h.get("rule_ok", True) and h.get("rlimit"))


def human_baseline(task_id: str) -> dict:
    """The human proof of the task (target fn spliced into the task file) and its cost under
    the current judge; writes TASK.rs next to the baseline when verify_proof accepts it and the
    neighbour rule holds against the task file (a "changed"-mode proof that edits another fn
    of the task file would hide that work from RLIMIT_RULE: not used)."""
    d = _hdir(task_id)
    f = d / f"{task_id}.json"
    if f.exists():
        return json.loads(f.read_text())
    d.mkdir(parents=True, exist_ok=True)
    with _flock(d / f".{task_id}.lock"):
        if f.exists():
            return json.loads(f.read_text())
        orig = _task_file(task_id)
        target = _target(task_id)
        r = {"task_id": task_id, "verify_proof_okay": False, "problems": ["target not found once in task file"]}
        tried = set()
        for mode, human in _human_candidates(task_id):
            if human in tried:
                continue
            tried.add(human)
            try:
                nb = neighbour_changes(human, orig, orig, target)
            except ValueError as e:
                nb = [f"cannot parse: {str(e)[:80]}"]
            if nb:
                r = {"task_id": task_id, "mode": mode, "verify_proof_okay": None, "rule_ok": False,
                     "problems": [f"other fns of the task file changed: {', '.join(nb[:5])}"]}
                continue
            v = vp.verify_proof(orig, human)
            r = {"task_id": task_id, "mode": mode, "verify_proof_okay": v["okay"], "rule_ok": True,
                 "problems": v["problems"][:3]}
            if v["okay"]:
                c = fresh_cost(human, orig, target)
                r.update(rlimit=c["rlimit"] if c else None, rlimit_file=c["rlimit_file"] if c else None,
                         tokens=proof_tokens(human, orig, target), wall=vanilla_wall(human))
                _atomic_write(f.with_suffix(".rs"), human)
                break
        r.update(judge_hash=judge_hash(), rlimit_rule=RLIMIT_RULE, size_rule=SIZE_RULE)
        _atomic_write(f, json.dumps(r, indent=1))
    return r


def human_text(task_id: str) -> str:
    return (_hdir(task_id) / f"{task_id}.rs").read_text()


def judge(orig: str, target: str, proof_text: str, out: str | None, input_rlimit: float | None = None,
          measure_wall: bool = True) -> dict:
    """Trusted verdict and cost of a pruner output `out` for the input `proof_text` (no cache).
    input_rlimit: the input's RLIMIT_RULE cost when the caller already has it. A rejected or
    missing output counts as the input."""
    r = {"input_sha": hashlib.sha256(proof_text.encode()).hexdigest()[:12]}
    r["input_rlimit"] = input_rlimit if input_rlimit is not None else fresh_rlimit(proof_text, orig, target)
    r["input_tokens"] = proof_tokens(proof_text, orig, target)
    accepted = False
    if out is not None and out != proof_text:
        try:
            nb = neighbour_changes(out, proof_text, orig, target)
        except ValueError as e:
            nb = [f"cannot parse: {str(e)[:80]}"]
        nc = len(re.findall(COMPUTE_PAT, mask(strip_comments(out)))) - \
            len(re.findall(COMPUTE_PAT, mask(strip_comments(proof_text))))
        if nc > 0:  # R5-13: work in the interpreter / Singular is outside the SMT rlimit
            nb = nb + [f"{nc} new by(compute)/integer_ring use(s)"]
        r["rule_rejected"] = bool(nb)
        if nb:
            r["verify_proof_okay"] = None
            r["problems"] = [f"other fns of the task file changed: {', '.join(nb[:5])}"]
        else:
            res = vp.verify_proof(orig, out)
            r["verify_proof_okay"], r["problems"] = res["okay"], res["problems"][:3]
            if res["okay"]:
                c = fresh_cost(out, orig, target)
                r["seeds_ok"] = c is not None
                if c is not None:
                    accepted = True
                    r["rlimit"], r["rlimit_file"] = c["rlimit"], c["rlimit_file"]
                    r["tokens"] = proof_tokens(out, orig, target)
                    r["wall"] = vanilla_wall(out) if measure_wall else None
    else:
        r["verify_proof_okay"] = None  # no change proposed
    r["accepted"] = accepted
    if not accepted:
        r["rlimit"], r["tokens"] = r["input_rlimit"], r["input_tokens"]
        r["rlimit_file"], r["wall"] = None, None
    r["ratio_vs_input"] = r["rlimit"] / r["input_rlimit"] if r.get("rlimit") and r["input_rlimit"] else None
    r["improved"] = bool(accepted and r["ratio_vs_input"] is not None and r["ratio_vs_input"] <= 1.0)
    r["failure"] = bool(r.get("verify_proof_okay") is False or r.get("seeds_ok") is False or r.get("rule_rejected"))
    return r


def eval_task(pruner: Path, phash: str, task_id: str, proof_text: str, out_dir: Path, workers: int,
              deadline_s: int, verifier=_AUTO, cache_root: Path | None = None,
              input_rlimit: float | None = None) -> dict:
    """One pruner run and its judge, cached per (phash, task, input hash) under cache_root.
    input_rlimit: the input's RLIMIT_RULE cost when the caller already has it (human baseline)."""
    v = _resolve(pruner, verifier)
    ih = hashlib.sha256(proof_text.encode()).hexdigest()[:12]
    cf_ = (cache_root or CACHE_DIR) / phash / f"{task_id}__{ih}.json"
    if cf_.exists():
        r = json.loads(cf_.read_text())
        shutil.copy(cf_.with_suffix(".rs"), out_dir / f"{task_id}.rs") if cf_.with_suffix(".rs").exists() else None
        return r
    cf_.parent.mkdir(parents=True, exist_ok=True)
    orig = _task_file(task_id)
    target = _target(task_id)
    run = run_pruner(pruner, v, orig, proof_text, target, workers, deadline_s)  # ScopeError: nothing cached
    (out_dir / f"{task_id}.prune.log").write_text(run["log"])
    r = {"task_id": task_id, "pruner": phash, "prune_wall_s": round(run["wall"], 3),
         "killed_at_deadline": run["killed"], "scope_oom": run.get("scope_oom", False),
         "prune_rc": run.get("rc")}
    r.update(judge(orig, target, proof_text, run["out"], input_rlimit))
    (out_dir / f"{task_id}.rs").write_text(run["out"] if r["accepted"] else proof_text)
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
    """One (pruner, verifier) pair on task_ids, per-task cached (the visible L score).
    inputs: optional {task_id: proof text} (default: the human proofs). With inputs the
    per-task cache lives in kernel_private (the inputs may be hidden from the meta-agent);
    choose a private out_dir too in that case. Tasks outside L need an out_dir under
    kernel_private (for the hidden E set use evaluate_paired_hidden)."""
    if any(is_private_task(t) for t in task_ids) and not _under(out_dir, PRIVATE):
        raise ValueError("tasks outside L: out_dir must be under kernel_private (use evaluate_paired_hidden)")
    out_dir.mkdir(parents=True, exist_ok=True)
    v = _resolve(pruner, verifier)
    phash = pruner_key(pruner, v)
    hb = _baselines(task_ids, parallel)
    ok = [t for t in task_ids if usable(hb[t])]
    private = inputs is not None or any(is_private_task(t) for t in task_ids)
    cache_root = PRIVATE / "superopt_cache" if private else CACHE_DIR

    def job(t):
        wait_mem(workers)
        text = inputs[t] if inputs and t in inputs else human_text(t)
        irl = hb[t]["rlimit"] if text == human_text(t) else None
        return eval_task(pruner, phash, t, text, out_dir, workers, deadline_s, verifier=v, cache_root=cache_root,
                         input_rlimit=irl)

    with cf.ThreadPoolExecutor(parallel) as pool:
        rows = list(pool.map(job, ok))
    for r in rows:
        h = hb[r["task_id"]]
        r["ratio_vs_human"] = r["rlimit"] / h["rlimit"] if r.get("rlimit") and h["rlimit"] else None
        r["size_ratio_vs_human"] = r["tokens"] / h["tokens"] if h["tokens"] else None
        r["wall_ratio_vs_human"] = (r["wall"] / h["wall"]) if r.get("wall") and h.get("wall") else None
    walls = [max(r["prune_wall_s"], 1e-3) for r in rows]  # a 0.0 s wall must not drop out of the geomean
    summ = {"pruner": phash, "judge_hash": judge_hash(), "rlimit_rule": RLIMIT_RULE, "size_rule": SIZE_RULE,
            "pruner_tree": tree_hash(pruner), "verifier_tree": tree_hash(v) if v else None,
            "inputs": "human" if inputs is None else "given",
            "n_tasks": len(rows), "excluded": [t for t in task_ids if t not in ok],
            "geomean_ratio": geomean([r["ratio_vs_human"] for r in rows]),
            "median_ratio": statistics.median([r["ratio_vs_human"] for r in rows]) if rows else None,
            "geomean_ratio_vs_input": geomean([r["ratio_vs_input"] for r in rows]),
            "geomean_size_ratio": geomean([r["size_ratio_vs_human"] for r in rows]),
            "geomean_wall_ratio_accepted": geomean([r["wall_ratio_vs_human"] for r in rows if r["wall_ratio_vs_human"]]),
            "n_accepted": sum(r["accepted"] for r in rows), "n_improved": sum(r["improved"] for r in rows),
            "n_failures": sum(bool(r["failure"]) for r in rows),
            "n_rule_rejected": sum(bool(r.get("rule_rejected")) for r in rows),
            "n_killed": sum(r["killed_at_deadline"] for r in rows),
            "n_scope_oom": sum(bool(r.get("scope_oom")) for r in rows),
            "prune_wall_s_total": round(sum(r["prune_wall_s"] for r in rows), 1),
            # end-to-end time of the check pipeline (pruner incl. its own verification) per proof;
            # for a comparison use evaluate_paired (same time window), not two of these
            "geomean_prune_wall_s": geomean(walls) if rows else None,
            "load_at_end": loadavg(),
            "per_task": {r["task_id"]: {k: r.get(k) for k in ("ratio_vs_human", "ratio_vs_input", "size_ratio_vs_human",
                                                                "wall_ratio_vs_human", "accepted", "improved",
                                                                "failure", "rule_rejected", "killed_at_deadline",
                                                                "prune_wall_s")}
                         for r in rows}}
    (out_dir / "summary.json").write_text(json.dumps(summ, indent=1))
    return summ


# ---------------------------------------------------------------- paired evaluation (R4 F2, F3)

ARMS = ("inc", "cand")


def _paired_rows(arms: dict, task_ids: list[str], texts: dict, input_rlimits: dict, work: Path,
                 parallel: int, workers: int, deadline_s: int, first: dict | None = None) -> list[dict]:
    """Per task: both arms' pruners back to back (the arm that starts first alternates with the
    task index), then the trusted judge of both outputs; nothing cached. An output both arms
    produced is judged once (verdict and rlimit are deterministic). Logs and outputs go to
    work/<arm>/."""
    for a in ARMS:
        (work / a).mkdir(parents=True, exist_ok=True)

    def job(i_t):
        i, t = i_t
        wait_mem(workers)
        orig, target, text = _task_file(t), _target(t), texts[t]
        if first and t in first:
            order = (first[t], [a for a in ARMS if a != first[t]][0])
        else:
            order = ARMS if i % 2 == 0 else ARMS[::-1]
        row = {"task_id": t, "first": order[0], "load_start": loadavg()}
        runs = {}
        for a in order:
            p, v = arms[a]
            runs[a] = run_pruner(p, v, orig, text, target, workers, deadline_s)
        row["load_end"] = loadavg()
        irl = input_rlimits.get(t)
        if irl is None:
            irl = fresh_rlimit(text, orig, target)
        memo = {}
        for a in ARMS:
            run = runs[a]
            (work / a / f"{t}.prune.log").write_text(run["log"])
            if run["out"] not in memo:
                memo[run["out"]] = judge(orig, target, text, run["out"], irl, measure_wall=False)
            r = dict(memo[run["out"]], prune_wall_s=round(run["wall"], 3), killed_at_deadline=run["killed"],
                     scope_oom=run.get("scope_oom", False), prune_rc=run.get("rc"))
            (work / a / f"{t}.rs").write_text(run["out"] if r["accepted"] else text)
            row[a] = r
        return row

    with cf.ThreadPoolExecutor(max(1, parallel)) as pool:
        return list(pool.map(job, enumerate(task_ids)))


def _ratio(row: dict) -> float | None:
    ci, cc = row["inc"].get("rlimit"), row["cand"].get("rlimit")
    return cc / ci if ci and cc else None


def _outcome(x: float, tie_rel: float = TIE_REL) -> str:
    return "tie" if abs(x - 1) <= tie_rel else ("win" if x < 1 else "loss")


def _confirm_rows(arms: dict, rows: list[dict], texts: dict, input_rlimits: dict, work: Path, parallel: int,
                  workers: int, deadline_s: int, tie_rel: float = TIE_REL) -> int:
    """Confirmation pass (decision 42): the tasks whose first-pass cost ratio is not a tie run
    once more, both arms fresh, the other arm first. A pruner whose output depends on load (an
    anytime pruner with a deadline) can win or lose a task by luck; seen in the stage-1 smoke
    (8 wins, 6 losses against the deterministic seed pruner). Ties need no repeat: the seed
    pruner against itself tied on all 41 tasks of the calibration. Adds row["confirm"]; returns
    the number of tasks re-run."""
    todo = [r for r in rows if _ratio(r) is not None and _outcome(_ratio(r), tie_rel) != "tie"]
    if not todo:
        return 0
    first = {r["task_id"]: ("cand" if r["first"] == "inc" else "inc") for r in todo}
    sub = _paired_rows(arms, [r["task_id"] for r in todo], texts, input_rlimits, work / "confirm", parallel,
                       workers, deadline_s, first=first)
    for r, c in zip(todo, sub):
        r["confirm"] = {k: c[k] for k in ("first", "inc", "cand", "load_start", "load_end")}
    return len(todo)


def sign_p(wins: int, losses: int) -> float:
    """One-sided sign test: P(at least `wins` wins of wins+losses fair coin flips)."""
    n = wins + losses
    return sum(math.comb(n, k) for k in range(wins, n + 1)) / 2 ** n if n else 1.0


def _arm_agg(rs: list[dict]) -> dict:
    walls = [max(r["prune_wall_s"], 1e-3) for r in rs]
    return {"n_tasks": len(rs),
            "geomean_ratio_vs_input": geomean([r["ratio_vs_input"] for r in rs]),
            "geomean_size_ratio_vs_input": geomean([r["tokens"] / r["input_tokens"] for r in rs
                                                    if r.get("tokens") and r.get("input_tokens")]),
            "n_accepted": sum(bool(r["accepted"]) for r in rs), "n_improved": sum(bool(r["improved"]) for r in rs),
            "n_failures": sum(bool(r["failure"]) for r in rs),
            "n_rule_rejected": sum(bool(r.get("rule_rejected")) for r in rs),
            "n_killed": sum(bool(r["killed_at_deadline"]) for r in rs),
            "n_scope_oom": sum(bool(r.get("scope_oom")) for r in rs),
            "geomean_prune_wall_s": geomean(walls) if rs else None,
            "prune_wall_s_total": round(sum(r["prune_wall_s"] for r in rs), 1)}


def paired_stats(rows: list[dict], tie_rel: float = TIE_REL) -> dict:
    """Paired statistics over tasks: cost = the arm's RLIMIT_RULE cost (its input's when the
    output is rejected); ratio = cand / inc. With a confirmation pass (row["confirm"]), a task's
    log ratio is the mean over both passes and its outcome counts only if both passes agree
    (else "noisy", neither win nor loss). wins: cand cheaper by more than tie_rel. sign_p: the
    one-sided sign test of wins against losses."""
    lr, lw = [], []
    wins = losses = ties = noisy = 0
    worst = None
    for row in rows:
        passes = [row] + ([row["confirm"]] if row.get("confirm") else [])
        lw.append(statistics.fmean(math.log(max(p["cand"]["prune_wall_s"], 1e-3) / max(p["inc"]["prune_wall_s"], 1e-3))
                                   for p in passes))
        xs = [x for x in (_ratio(p) for p in passes) if x is not None]
        if not xs or _ratio(row) is None:
            continue
        lr.append(statistics.fmean(math.log(x) for x in xs))
        worst = lr[-1] if worst is None else max(worst, lr[-1])
        outs = {_outcome(x, tie_rel) for x in xs}
        o = outs.pop() if len(outs) == 1 else "noisy"
        wins += o == "win"
        losses += o == "loss"
        ties += o == "tie"
        noisy += o == "noisy"
    n = len(lr)
    sd = statistics.stdev(lr) if n > 1 else None
    sdw = statistics.stdev(lw) if len(lw) > 1 else None
    return {"n_paired": n, "n_undefined": len(rows) - n,
            "gm_cost_ratio_cand_over_inc": math.exp(statistics.fmean(lr)) if n else None,
            "mean_log_cost_ratio": statistics.fmean(lr) if n else None,
            "max_log_cost_ratio": worst,
            "sd_log_cost_ratio": sd, "se_log_cost_ratio": sd / math.sqrt(n) if sd is not None else None,
            "wins": wins, "losses": losses, "ties": ties, "noisy": noisy, "tie_rel": tie_rel,
            "sign_p": sign_p(wins, losses),
            "n_confirm_pass": sum(1 for row in rows if row.get("confirm")),
            "gm_prune_wall_ratio_cand_over_inc": math.exp(statistics.fmean(lw)) if lw else None,
            "sd_log_prune_wall_ratio": sdw,
            "n_inc_first": sum(row["first"] == "inc" for row in rows),
            "n_cand_first": sum(row["first"] == "cand" for row in rows)}


def _arms(inc_pruner: Path, inc_verifier, cand_pruner: Path, cand_verifier) -> dict:
    return {"inc": (Path(inc_pruner), _resolve(Path(inc_pruner), inc_verifier)),
            "cand": (Path(cand_pruner), _resolve(Path(cand_pruner), cand_verifier))}


def _paired_summary(arms: dict, rows: list[dict], kind: str, inputs: str, workers: int, deadline_s: int,
                    load0: str) -> dict:
    return {"kind": kind, "judge_hash": judge_hash(), "rlimit_rule": RLIMIT_RULE, "size_rule": SIZE_RULE,
            "inputs": inputs,
            "trees": {a: {"pruner": tree_hash(p), "verifier": tree_hash(v) if v else None}
                      for a, (p, v) in arms.items()},
            "n_tasks": len(rows), "inc": _arm_agg([r["inc"] for r in rows]),
            "cand": _arm_agg([r["cand"] for r in rows]), "paired": paired_stats(rows),
            "workers": workers, "deadline_s": deadline_s, "load": {"start": load0, "end": loadavg()},
            "order": "per task: both arms back to back, the first arm alternates with the task index; no cache; "
                     "non-tied tasks once more with the other arm first (confirmation pass)"}


def evaluate_paired(inc_pruner: Path, inc_verifier, cand_pruner: Path, cand_verifier, task_ids: list[str],
                    out_dir: Path, inputs: dict | None = None, parallel: int = 3, workers: int = 6,
                    deadline_s: int = 900, confirm: bool = True) -> dict:
    """Incumbent vs candidate (pruner, verifier) pairs on visible tasks (L) in one time window,
    both fresh (R4 F2). Writes out_dir/summary.json (aggregates, paired statistics, per_task)
    and out_dir/{inc,cand}/TASK.rs|.prune.log. inputs: optional {task_id: proof text} (default:
    the human proofs; with inputs, choose a private out_dir if the inputs are hidden)."""
    if any(is_private_task(t) for t in task_ids) and not _under(out_dir, PRIVATE):
        raise ValueError("tasks outside L: use evaluate_paired_hidden (out dirs of hidden tasks stay private)")
    out_dir.mkdir(parents=True, exist_ok=True)
    arms = _arms(inc_pruner, inc_verifier, cand_pruner, cand_verifier)
    load0 = loadavg()
    hb = _baselines(task_ids, parallel)
    ok = [t for t in task_ids if usable(hb[t])]
    texts = {t: inputs[t] if inputs and t in inputs else human_text(t) for t in ok}
    irl = {t: hb[t]["rlimit"] for t in ok if texts[t] == human_text(t)}
    rows = _paired_rows(arms, ok, texts, irl, out_dir, parallel, workers, deadline_s)
    if confirm:
        _confirm_rows(arms, rows, texts, irl, out_dir, parallel, workers, deadline_s)
    summ = _paired_summary(arms, rows, "paired", "human" if inputs is None else "given", workers, deadline_s, load0)
    summ["excluded"] = [t for t in task_ids if t not in ok]
    keys = ("rlimit", "input_rlimit", "ratio_vs_input", "accepted", "improved", "failure", "rule_rejected",
            "killed_at_deadline", "prune_wall_s")
    summ["per_task"] = {r["task_id"]: {"first": r["first"], **{a: {k: r[a].get(k) for k in keys} for a in ARMS},
                                       "cost_ratio_cand_over_inc": (r["cand"]["rlimit"] / r["inc"]["rlimit"]
                                                                    if r["cand"].get("rlimit") and r["inc"].get("rlimit")
                                                                    else None),
                                       "confirm_cost_ratio": (_ratio(r["confirm"]) if r.get("confirm") else None)}
                        for r in rows}
    (out_dir / "summary.json").write_text(json.dumps(summ, indent=1))
    return summ


def _ledger_path() -> Path:
    return PRIVATE / "hidden_ledger.jsonl"  # resolved at call time (tests move PRIVATE)


def _full_path(out_dir: Path) -> Path:
    """Kernel-private file of the full summary behind out_dir/summary.json (by out dir path)."""
    h = hashlib.sha256(str(Path(out_dir).resolve()).encode()).hexdigest()[:24]
    return PRIVATE / "superopt_hidden_full" / f"{h}.json"


def _sig(x, d: int = 3):
    """Floats rounded to d significant digits, recursively."""
    if isinstance(x, float):
        return float(f"{x:.{d}g}") if math.isfinite(x) else x
    if isinstance(x, dict):
        return {k: _sig(v, d) for k, v in x.items()}
    if isinstance(x, list):
        return [_sig(v, d) for v in x]
    return x


VISIBLE_PAIRED = ("n_paired", "wins", "losses", "ties", "noisy", "gm_cost_ratio_cand_over_inc",
                  "gm_prune_wall_ratio_cand_over_inc")


def _visible(summ: dict) -> dict:
    """R5-9, R6-3: the meta-visible form of a hidden summary. A pruner sees the hidden proofs
    while it runs and could encode facts about them in exact per-arm counts, a single task's
    max ratio or 3-digit floats: only the task count, the evaluation counters, W/L/T/noisy and
    the two geomean ratios at 2 significant digits. The keep verdict is computed on the full
    summary (hidden_full_summary), never on this."""
    p = summ.get("paired") or {}
    return {"n_tasks": summ.get("n_tasks"), "n_hidden_eval": summ.get("n_hidden_eval"),
            "repeat_of_hidden_eval": summ.get("repeat_of_hidden_eval"),
            "paired": {k: _sig(p.get(k), 2) for k in VISIBLE_PAIRED}}


def _store_full(out_dir: Path, full: dict, vis: dict) -> None:
    f = _full_path(out_dir)
    f.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    _atomic_write(f, json.dumps({"out_dir": str(Path(out_dir).resolve()), "visible": vis, "summary": full}, indent=1))


def hidden_full_summary(out: Path) -> dict | None:
    """R6-10: the full-precision summary (per-arm aggregates, paired statistics incl.
    max_log_cost_ratio, se_log_cost_ratio, sign_p) of the hidden paired evaluation whose visible
    summary is out/summary.json; kept in RUN/kernel_private only. None if there is none or
    out/summary.json is not its visible form."""
    f = _full_path(out)
    if not f.exists():
        return None
    d = json.loads(f.read_text())
    try:
        vis = json.loads((Path(out) / "summary.json").read_text())
    except (OSError, ValueError):
        return None
    return d["summary"] if d.get("visible") == vis else None


def _ledger_key(arms: dict) -> str:
    return json.dumps({"judge": judge_hash(), **{a: [tree_hash(p), tree_hash(v) if v else None]
                                                 for a, (p, v) in arms.items()}}, sort_keys=True)


def _ledger() -> list[dict]:
    if not _ledger_path().exists():
        return []
    out = []
    for l in _ledger_path().read_text().splitlines():
        try:
            out.append(json.loads(l))
        except ValueError:
            pass
    return out


def _from_ledger(hit: dict, out_dir: Path) -> dict:
    """R5-3: the recorded result of the same trees under the same judge, for a new out dir
    (visible summary there, full summary retrievable with hidden_full_summary(out_dir))."""
    full = hit.get("full")
    if full is None:  # a row written before R6-10 has the visible summary only; the private dir has the full one
        try:
            full = {k: v for k, v in json.loads((Path(hit["priv"]) / "summary_full.json").read_text()).items()
                    if k not in ("rows", "out_dir", "excluded")}
        except (OSError, ValueError, KeyError):
            full = dict(hit["summary"])
    full = {**full, "n_hidden_eval": hit["n"], "repeat_of_hidden_eval": hit["n"]}
    vis = _visible(full)
    _store_full(out_dir, full, vis)
    (out_dir / "summary.json").write_text(json.dumps(vis, indent=1))
    return vis


def hidden_tasks(parallel: int = 3) -> tuple[list[str], dict]:
    """The hidden set: the E tasks whose human baseline (kernel-private) is usable."""
    ids = list(tasks.splits()["E"])
    hb = _baselines(ids, parallel)
    return [t for t in ids if usable(hb[t])], hb


def evaluate_paired_hidden(inc_pruner: Path, inc_verifier, cand_pruner: Path, cand_verifier, out_dir: Path,
                           parallel: int = 3, workers: int = 6, deadline_s: int = 900, confirm: bool = True) -> dict:
    """evaluate_paired on the hidden set (R4 F3): the E tasks' human proofs, which the meta-agent
    never sees. Baselines (RUN/kernel_private/human_<judge>), per-task rows, outputs and logs
    (RUN/kernel_private/superopt_hidden/<out name>_<time>_<rand>/) stay private; out_dir/summary.json
    and the return value are the minimal visible form (_visible, R6-3); the full summary is
    hidden_full_summary(out_dir) (R6-10). An error is re-raised without details (they are in the
    private dir's error.txt); a scope failure as sbx.ScopeError, nothing recorded."""
    out_dir.mkdir(parents=True, exist_ok=True)
    PRIVATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    HIDDEN_ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    arms = _arms(inc_pruner, inc_verifier, cand_pruner, cand_verifier)
    key = _ledger_key(arms)
    # R5-3: the same trees under the same judge get the recorded result, not a fresh draw. Checked
    # outside the lock: two runs of the same trees started together both run, and the one that
    # records second gets the first one's result (below). Only manual parallel runs can do that;
    # the loop evaluates its arms one after another.
    hit = next((x for x in _ledger() if x.get("key") == key), None)
    if hit:
        return _from_ledger(hit, out_dir)
    priv = HIDDEN_ROOT / f"{out_dir.name}_{int(time.time())}_{secrets.token_hex(3)}"
    priv.mkdir(mode=0o700)
    try:
        load0 = loadavg()
        ok, hb = hidden_tasks(parallel)
        texts = {t: human_text(t) for t in ok}
        irl = {t: hb[t]["rlimit"] for t in ok}
        rows = _paired_rows(arms, ok, texts, irl, priv, parallel, workers, deadline_s)
        if confirm:
            _confirm_rows(arms, rows, texts, irl, priv, parallel, workers, deadline_s)
        summ = _paired_summary(arms, rows, "paired_hidden", "human proofs of the hidden set", workers, deadline_s,
                               load0)
        summ.update(set="hidden: E tasks whose human proof the kernel accepts (kernel-private)",
                    n_candidates=len(hb), n_excluded=len(hb) - len(ok))
        extra = {"out_dir": str(out_dir), "excluded": [t for t in hb if t not in ok], "rows": rows}
    except sbx.ScopeError:
        (priv / "error.txt").write_text(traceback.format_exc())
        raise sbx.ScopeError("scope failure in the hidden paired evaluation (details in kernel_private)") from None
    except Exception:  # noqa: BLE001
        (priv / "error.txt").write_text(traceback.format_exc())
        raise RuntimeError("hidden paired evaluation failed (details in kernel_private)") from None
    with _flock(PRIVATE / ".hidden_ledger.lock"):
        # R6-11: n_hidden_eval (how many hidden evaluations this judge has run; alpha accumulates
        # over them) is assigned on the ledger as it is under the lock
        prev = _ledger()
        hit = next((x for x in prev if x.get("key") == key), None)
        if hit is None:
            summ.update(n_hidden_eval=1 + sum(1 for x in prev if x.get("judge") == judge_hash()),
                        repeat_of_hidden_eval=None)
            vis = _visible(summ)
            with _ledger_path().open("a") as f:
                f.write(json.dumps({"key": key, "judge": judge_hash(), "n": summ["n_hidden_eval"], "t": time.time(),
                                    "priv": str(priv), "summary": vis, "full": summ}) + "\n")
    (priv / "summary_full.json").write_text(json.dumps(
        {**summ, **extra, "superseded_by_ledger_n": hit["n"] if hit else None}, indent=1))
    if hit:  # a concurrent run of the same trees recorded first
        return _from_ledger(hit, out_dir)
    _store_full(out_dir, summ, vis)
    (out_dir / "summary.json").write_text(json.dumps(vis, indent=1))  # the only meta-visible output
    return vis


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
            res[f"rc_{arm}"] = run.get("rc")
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
    ap.add_argument("--pruner", type=Path, help="the pruner (with --paired: the candidate's)")
    ap.add_argument("--verifier", type=Path, default=None, help="default: the verifier/ next to the pruner")
    ap.add_argument("--out", type=Path)
    ap.add_argument("--tasks", default="L")
    ap.add_argument("--parallel", type=int, default=3)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--deadline", type=int, default=900)
    ap.add_argument("--baselines-only", action="store_true", help="compute the human baselines and stop")
    ap.add_argument("--paired", choices=("hidden", "L"), help="paired evaluation of --inc-* vs --pruner/--verifier")
    ap.add_argument("--inc-pruner", type=Path)
    ap.add_argument("--inc-verifier", type=Path, default=None, help="default: the verifier/ next to --inc-pruner")
    a = ap.parse_args()
    s = tasks.splits()
    ids = s[a.tasks] if a.tasks in ("L", "E", "E_old16") else a.tasks.split(",")
    if a.baselines_only:
        hb = _baselines(ids, a.parallel)
        for t in ids:
            if not is_private_task(t):  # per-task rows of hidden tasks stay in kernel_private
                print(json.dumps(hb[t]))
        print(json.dumps({"judge_hash": judge_hash(), "tasks": a.tasks,
                          "human_dir": str(human_dir(any(is_private_task(t) for t in ids))),
                          "usable": sum(usable(h) for h in hb.values()), "n": len(ids)}))
        return
    if not (a.pruner and a.out):
        ap.error("--pruner and --out are required")
    pruner = a.pruner.resolve()
    ver = a.verifier.resolve() if a.verifier else _AUTO
    if a.paired:
        if not a.inc_pruner:
            ap.error("--paired needs --inc-pruner")
        inc = a.inc_pruner.resolve()
        iv = a.inc_verifier.resolve() if a.inc_verifier else _AUTO
        if a.paired == "hidden":
            summ = evaluate_paired_hidden(inc, iv, pruner, ver, a.out.resolve(), a.parallel, a.workers, a.deadline)
        else:
            summ = evaluate_paired(inc, iv, pruner, ver, s["L"], a.out.resolve(), parallel=a.parallel,
                                   workers=a.workers, deadline_s=a.deadline)
    else:
        summ = evaluate(pruner, ver, ids, a.out.resolve(), a.parallel, a.workers, a.deadline)
    print(json.dumps({k: v for k, v in summ.items() if k != "per_task"}, indent=1))


if __name__ == "__main__":
    main()
