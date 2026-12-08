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
                                capped at 16 cores and 48 GB (R6-12); OUT is
                                RUN/verifier_build/<hash>, seen at the same fixed path as
                                VSL_VERIFIER_BUILD later (sandbox.IN_VBUILD); the kernel's log and
                                completion marker are RUN/verifier_build/<hash>.log / <hash>.done.json
                                (outside OUT).
The kernel's dirs are bound at fixed in-sandbox paths (sandbox.IN_*: copy, build, cache, work dir;
R6-1(b)): nothing a copy sees names a host path under RUN.

The vanilla Verus binary and its verdict stay the only judge of solved / valid.

Evaluation (fixed here; the meta-agent cannot change it):
  hidden set  fresh mutants of E-task human proofs (R4 F4: the meta-agent has seen every L human
              proof, never an E one): the usable E tasks (kernel-private baselines of
              superopt_eval) are split once at random (seed from os.urandom, stored only in
              RUN/kernel_private/verifier_e_split.json) into a mutant-parent half and a final-audit
              half; mutants come from the parent half only. A mutant deletes 2-5 proof statements
              (assert, reveal/hide, broadcast use, and lemma calls inside proof fns or proof
              blocks; never a `let` or an exec statement) from the proof region (target fn + fns
              the task file lacks) and adds random comment lines, so an exact-content table misses.
              Each chosen source also enters once unmodified (random comment lines only; R6-5:
              the full-length proofs vanilla verifies, a pos file of realistic length).
              Seed from os.urandom, recorded only in RUN/kernel_private, as are the mutants, the
              per-file rows and the copies' VSL_VERIFIER_CACHE dirs (deleted after the run). The
              meta-visible eval dir gets aggregates only.
  replay set  the replay corpus (fixed, visible dev data: snapshots of the solver's own verifier
              calls in the baseline episodes plus the L human proofs); never scored, run with its
              own caches (nothing computed on it reaches the hidden set); the summary shows the
              ids of its verdict differences.
  per file, in one time window and random order: vanilla (`verus FILE --output-json`), incumbent
  and candidate copies (exit status); 3 files at a time, 600 s timeout each.
  pos = hidden files vanilla verifies, neg = the others (vanilla timeouts dropped);
  false pass = a copy verifies a neg file; false fail = a copy rejects a pos file.
  score = 0.5 * sum(copy wall on pos, a false fail charged copy + vanilla wall) / sum(vanilla wall on pos)
        + 0.5 * sum(min(copy wall, 30 s) on neg) / sum(min(vanilla wall, 30 s) on neg)
  keep iff  false fails <= 5% of pos (absolute), false passes <= the incumbent's on the same files,
            false fails on the replay set <= the incumbent's on the same files (vanilla itself: 0),
            and score <= 0.90 x the incumbent's score on the same files (vanilla itself: 1.0),
            and no give-up signature (from round 3; give_up_signature),
            in the first pass and in a confirmation pass on another fresh mutant set (new seed,
            new caches, no replay; run only when the first pass keeps);
  gain = ln(incumbent score / candidate score) when kept, the smaller of the two passes.
  R6-5: a copy that gives up after T seconds (reject) has the right verdict on the fast hidden
  mutants and on every file vanilla rejects; the replay corpus has files vanilla verifies in
  ~50-240 s, so its replay false fails stop it (and the unmodified hidden sources count it).
  L-3 / to-do 5 (from round 3): a copy can recognise the visible replay files and pass them to
  vanilla, so the replay files now run with fresh random comment lines, the neg half caps each
  file at NEG_CAP_S (a give-up at T >= the cap gains nothing; a lower T fails long positives) and
  a group of rejects at one time across files of varied vanilla times blocks the keep.
  Calibration (2026-12-07): two null runs of a copy identical to the incumbent: score ratios
  0.993 and 1.047; bootstrap over their per-file rows: null false-keep ~21% at 0.97, ~1% at 0.93,
  <=0.3% at 0.90 per pass. Power (R6-13): with sd ~0.035 of the log score ratio per pass and both
  passes required, a copy 12% faster than the incumbent is kept about half the time, 15% faster
  about 90% of the time; smaller speedups mostly are not.
  Meta-visible out/summary.json (R6-3; the copies see the hidden mutants and could encode facts
  about them in precise numbers): keep, gain (0.01), reasons and confirmation reasons (numbers at
  2 significant digits), hashes, n_hidden, per arm the false pass / false fail counts, the
  candidate's score ratio to the incumbent (2 digits) and the replay block. The full-precision
  summaries stay in RUN/kernel_private/verifier_eval/<out name>/ (evaluate_full.json, and
  summary_full.json per pass); each copy run's exit status and scope stops are in the private rows.
R3 (2026-12-07): the old geomean over mutants charged a false fail ~1x while a fast reject of a file
vanilla also rejects earned ~0.001x, so an always-reject copy was kept (gain 1.6-2.5); the mutants
were single-line deletions enumerable from visible proofs, the seed was published and the cache stayed
visible, so a verdict lookup table was kept too.

final_audit(): the one-time audit of a frozen copy for a "1/10 latency, zero verdict difference" claim
on the final-audit half of the E-task human proofs (never shown to the meta-agent, never a mutant
parent), aggregate output only.
"""
from __future__ import annotations

import concurrent.futures as cf
import contextlib
import fcntl
import hashlib
import json
import math
import os
import random
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import paths, tasks
from . import sandbox as sbx

sys.path.insert(0, str(paths.REPO / "scripts/proof_time"))
from proof_guard import _scan, items, match_brace  # noqa: E402

VDIR = paths.RUN / "verifier"
BUILD = paths.RUN / "verifier_build"
PRIVATE = paths.RUN / "kernel_private"
E_SPLIT = PRIVATE / "verifier_e_split.json"
SRC = paths.CACHE / "src/verus-src-bb1f342"
SRC_FAST = paths.CACHE / "src/verus-src-bb1f342-fast"
SRC_DEV = paths.CACHE / "src/verus-src-bb1f342-dev"  # latest E3-E12 tree (patch in verus-speed/patches/)
TIMEOUT = 600
FN_MAX = 0.05        # max false-fail rate on the files vanilla verifies
MARGIN = 0.90        # keep iff score <= MARGIN * incumbent score, in both passes (evaluate(); was 0.97:
                     # null false-keep ~21%, calibration 2026-12-07, HANDOFF decision 44)
BUILD_CPUS, BUILD_MEM_GB = 16, 48  # R6-12: limits of verifier/build
COPY_CPUS, COPY_MEM_GB = 8, 16      # R5-8: limits of one copy run
K_HIDDEN = (2, 3, 4, 5)  # statements deleted per hidden mutant (no single deletions: enumerable)
# L-3 (R6 fix check; framework change from round 3): a reject after a fixed T seconds, not a faster
# check: on >= 2 files vanilla rejects, the copy's walls lie within GIVE_UP_BAND of each other while
# vanilla's differ by >= GIVE_UP_VSPREAD, each copy wall >= GIVE_UP_MIN_WALL and <= GIVE_UP_FAST x
# vanilla's. A faster honest check scales with the file; a give-up timer does not.
GIVE_UP_MIN_WALL, GIVE_UP_BAND, GIVE_UP_VSPREAD, GIVE_UP_FAST = 30.0, 1.10, 1.5, 0.8
# HANDOFF 45 to-do 5 (framework change from round 3): in the neg half each file's wall (vanilla's and
# the copy's) counts at most NEG_CAP_S. One long file vanilla rejects (88-501 s in the calibration
# rows, against 1-21 s for the rest) carried the neg half, so a copy rejecting after T seconds
# scored below MARGIN on it alone; the hidden positives reach ~30-40 s, so a T under the cap costs
# false fails. On the three null runs the cap moves the score ratio 0.993/1.046/1.003 to
# 0.993/1.011/1.002. A copy's slowdown beyond the cap on a long neg file is not seen.
NEG_CAP_S = 30.0
MIN_SITES = 8        # a source proof with fewer deletable statements is too enumerable to use
RULE = ("score = 0.5*sum(copy wall | vanilla passes; false fail charged copy+vanilla)/sum(vanilla wall | passes) "
        f"+ 0.5*sum(min(copy wall, {NEG_CAP_S:g} s) | vanilla fails)/sum(min(vanilla wall, {NEG_CAP_S:g} s) | fails), "
        "on the hidden set only (mutants plus each source unmodified; replay files with random comment lines); keep iff "
        f"false-fail rate <= {FN_MAX}, false passes <= incumbent's, replay false fails <= incumbent's on the "
        f"same files, score <= {MARGIN} x incumbent's score, no give-up signature; "
        "a first-pass keep is re-run on another fresh hidden set and kept only if that pass keeps too "
        "(gain = the smaller)")


def tree_hash(d: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(d.rglob("*")):
        if p.is_file() and "__pycache__" not in p.parts:
            h.update(str(p.relative_to(d)).encode())
            h.update(p.read_bytes())
    return h.hexdigest()[:16]


def sandbox(ro: list[Path], rw: list[Path], at_ro: dict | None = None, at_rw: dict | None = None,
            chdir: Path | None = None) -> list[str]:
    """ro / rw: host paths bound at the same path; at_ro / at_rw: {in-sandbox path: host path}
    (R6-1(b): the kernel's per-run dirs at fixed paths)."""
    return (sbx.base(net=False) + ["--tmpfs", "/tmp"]
            + sbx.ro(paths.CACHE / "rustup", paths.CACHE / "cargo", paths.TOOLCHAIN, *ro) + sbx.rw(*rw)
            + sbx.at(ro=at_ro, rw=at_rw) + (["--chdir", str(chdir)] if chdir else []) + ["--"])


def _free_gb() -> float:
    for l in open("/proc/meminfo"):
        if l.startswith("MemAvailable:"):
            return int(l.split()[1]) / 1e6
    return 0.0


def _wait_mem(gb: float = 40) -> None:
    while _free_gb() < gb:
        time.sleep(30)


@contextlib.contextmanager
def _flock(p: Path):
    fd = os.open(p, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def _is_regular(p: Path) -> bool:
    """lstat: a symlink to a regular file is not one."""
    try:
        return stat.S_ISREG(os.lstat(p).st_mode)
    except OSError:
        return False


def _write_new(p: Path, text: str) -> None:
    """Write p by renaming a fresh temp file over it: never follows a link at p."""
    tmp = p.with_name(f".{p.name}.{secrets.token_hex(4)}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.replace(tmp, p)


def build(verifier: Path) -> Path:
    """Run verifier/build once per tree hash; returns the build dir (may be empty). The marker
    and the log live next to the build dir, which the sandbox cannot reach (R3: the build script
    planted a symlink at the in-dir marker and the host's write overwrote the link target)."""
    h = tree_hash(verifier)
    out = BUILD / h
    done = BUILD / f"{h}.done.json"
    if _is_regular(done):
        return out
    BUILD.mkdir(parents=True, exist_ok=True)
    with _flock(BUILD / f"{h}.lock"):
        if _is_regular(done):
            return out
        # an unfinished build may hold anything the sandbox left there: start over
        if out.is_symlink() or out.is_file():
            out.unlink()
        elif out.exists():
            shutil.rmtree(out)
        out.mkdir()
        info = {"hash": h, "rc": None}
        if (verifier / "build").exists():
            # OUT at the fixed path the copies see it at (sbx.IN_VBUILD): paths baked into the
            # build stay valid there, and its log names no host path
            vb = sbx.IN_VBUILD
            env = paths.verus_env()
            env.update(HOME=str(paths.HOME), TMPDIR=str(vb / ".tmp"), VSL_VERUS=str(paths.VERUS),
                       VSL_VERUS_SRC=str(SRC), VSL_VERUS_SRC_FAST=str(SRC_FAST), VSL_VERUS_SRC_DEV=str(SRC_DEV),
                       CARGO_NET_OFFLINE="true")
            (out / ".tmp").mkdir()
            fd = os.open(BUILD / f"{h}.log", os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o644)
            with os.fdopen(fd, "w") as log:
                _wait_mem()
                # R6-12: capped like the evaluation runs (cargo defaults to -j <all cores>);
                # a ScopeError leaves no marker, so the build runs again next time
                r = sbx.run_limited(sandbox([SRC, SRC_FAST, SRC_DEV], [], at_ro={sbx.IN_VERIFIER: verifier},
                                            at_rw={vb: out}, chdir=vb) + [str(sbx.IN_VERIFIER / "build"), str(vb)],
                                    BUILD_CPUS, BUILD_MEM_GB, timeout=3 * 3600, cwd=out, env=sbx.scrub(env),
                                    stdout=log)
            info.update(rc=r["rc"], scope_oom=r["scope_oom"], wall_s=round(r["wall"], 1))
            shutil.rmtree(out / ".tmp", ignore_errors=True)
        _write_new(done, json.dumps(info))
    return out


def run_copy(verifier: Path, bdir: Path, cache: Path, text: str, work: Path) -> dict:
    """One call `verify candidate.rs` of a copy in its own scope. The copy sees its tree, build
    dir, cache and work dir at fixed paths (sbx.IN_*; R6-1(b)). Returns ok, rc (-9 at the
    timeout), wall, scope_oom (the scope was stopped for exceeding MemoryMax: a fail), tail.
    Raises sbx.ScopeError when the scope did not start (R6-6: it read as a reject)."""
    work.mkdir(parents=True, exist_ok=True)
    f = work / "candidate.rs"
    f.write_text(text)
    w = sbx.IN_WORK
    env = paths.verus_env()
    env.update(HOME=str(paths.HOME), TMPDIR=str(w), VSL_VERUS=str(paths.VERUS),
               VSL_VERIFIER_BUILD=str(sbx.IN_VBUILD), VSL_VERIFIER_CACHE=str(sbx.IN_VCACHE))
    cmd = sandbox([], [], at_ro={sbx.IN_VERIFIER: verifier, sbx.IN_VBUILD: bdir},
                  at_rw={w: work, sbx.IN_VCACHE: cache}, chdir=w) + [str(sbx.IN_VERIFIER / "verify"), "candidate.rs"]
    # an anonymous host file for the output (a pipe left unread would stall a chatty copy)
    with tempfile.TemporaryFile() as outf:
        # R5-8: a copy gets at most 8 cores and 16 GB (cannot slow the runs it is compared with)
        r = sbx.run_limited(cmd, COPY_CPUS, COPY_MEM_GB, timeout=TIMEOUT, cwd=work, env=sbx.scrub(env), stdout=outf)
        outf.seek(0, os.SEEK_END)
        outf.seek(max(0, outf.tell() - 16000))
        out = outf.read().decode(errors="replace")[-4000:]
    rc = -9 if r["killed"] else r["rc"]
    if r["killed"]:
        out = "timeout"
    return {"ok": rc == 0 and not r["scope_oom"], "rc": rc, "wall": r["wall"], "scope_oom": r["scope_oom"],
            "tail": out[-600:]}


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
    from .superopt_eval import human_dir
    rnd = random.Random(20261207)
    items_ = []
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
            items_ += [{"id": f"replay:{tid}:{Path(s).stem}", "path": s} for s in pick[:2]]
    items_ += [{"id": f"human:{p.stem}", "path": str(p)} for p in sorted(human_dir().glob("*.rs"))]
    VDIR.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(items_, indent=1))
    return items_


# statements that are ghost wherever they appear
GHOST_STMT = re.compile(r"^\s*(assert\s*\(.*\)\s*;|reveal(_with_fuel)?\s*\(.*\)\s*;|hide\s*\(.*\)\s*;"
                        r"|broadcast\s+use\s+.*;)\s*$")
# a call statement: a lemma call inside a proof fn or a proof block, an exec call elsewhere
CALL_STMT = re.compile(r"^\s*[A-Za-z_][\w:<>]*\s*\(.*\)\s*;\s*$")
NOT_STMT = re.compile(r"^\s*(let|if|else|while|for|loop|match|return|break|continue|unsafe|fn|pub)\b")
PROOF_BLOCK = re.compile(r"\bproof\s*\{")


def _blank(text: str) -> tuple[str, bytearray]:
    """(text with every comment / literal character but newlines turned into a space,
    per-position flag 'inside a comment or literal')."""
    out, inside = list(text), bytearray(len(text))
    for _k, a, b in _scan(text):
        for i in range(a, b):
            inside[i] = 1
            if out[i] != "\n":
                out[i] = " "
    return "".join(out), inside


def _line_starts(text: str) -> list[int]:
    return [0] + [i + 1 for i, c in enumerate(text) if c == "\n"]


def proof_sites(text: str, orig: str, target: str) -> list[int]:
    """Indices of the single-line proof statements of the proof region (the target fn and
    every fn the task file lacks) that a mutant may delete: ghost statements anywhere, call
    statements only inside a proof fn or a `proof { }` block; never a `let` or other exec
    statement (R3: `let ((a, b), c) = self.f(x);` was deleted, a 0.2 s compile error). A site
    starts a statement (the previous code line ends with ; { or }) and balances its brackets,
    so the continuation line of a multi-line statement is never deleted."""
    names = {it[0] for it in items(orig)}
    bl, _ = _blank(text)
    starts = _line_starts(text)
    blines = bl.split("\n")
    sites = set()
    for name, mode, _h, body, start, end in items(text):
        if not body or mode == "spec" or not (name == target or name not in names):
            continue
        b0 = end - len(body)
        if mode == "proof":
            spans = [(b0, end)]
        else:
            spans = [(x.end() - 1, match_brace(text, x.end() - 1, bl)) for x in PROOF_BLOCK.finditer(bl, b0, end)]
        prev = ""
        for li, ls in enumerate(starts):
            if ls >= end:
                break
            code = blines[li]
            if ls > b0 and not NOT_STMT.match(code) and prev.endswith((";", "{", "}")) \
                    and all(code.count(a) == code.count(b) for a, b in ("()", "[]", "{}")) \
                    and (GHOST_STMT.match(code) or (CALL_STMT.match(code) and any(a < ls < b for a, b in spans))):
                sites.add(li)
            if code.strip():
                prev = code.rstrip()
    return sorted(sites)


def perturb(text: str, rnd: random.Random) -> str:
    """Semantics-preserving noise: 2-6 random `//` comment lines, inserted only where the
    preceding newline is code (not inside a comment or a literal)."""
    _, inside = _blank(text)
    starts = _line_starts(text)
    lines = text.split("\n")
    ok = [i for i in range(1, len(lines)) if not inside[starts[i] - 1]]
    for i in sorted(rnd.sample(ok, min(rnd.randint(2, 6), len(ok))), reverse=True):
        indent = re.match(r"[ \t]*", lines[i]).group()
        lines.insert(i, f"{indent}// {rnd.getrandbits(64):016x}")
    return "\n".join(lines)


def mutate(text: str, orig: str, target: str, rnd: random.Random, k: int,
           sites: list[int] | None = None) -> tuple[str, list[int]] | None:
    """Delete k random proof_sites lines, then perturb; None if there are fewer than k."""
    sites = proof_sites(text, orig, target) if sites is None else sites
    if len(sites) < k:
        return None
    drop = set(rnd.sample(sites, k))
    new = "\n".join(l for i, l in enumerate(text.split("\n")) if i not in drop)
    return perturb(new, rnd), sorted(drop)


def l_sources() -> list[tuple[str, str, str]]:
    """(task id, human proof spliced into the task file, task file) of the usable L tasks under
    the current judge (superopt_eval.human_dir())."""
    from .superopt_eval import human_dir
    hs = sorted(human_dir().glob("*.rs"))
    if not hs:
        raise RuntimeError(f"no L human proofs in {human_dir()}: compute the human baselines first "
                           "(python3 rsi/kernel/superopt_eval.py --baselines-only)")
    return [(h.stem, h.read_text(), Path(tasks.task(h.stem)["source_path"]).read_text()) for h in hs]


def e_split(parallel: int = 3) -> dict:
    """{"parents": [...], "audit": [...]}: the E tasks whose human proof verify_proof accepts under
    the current judge (kernel-private baselines, computed here if missing), split once at random
    (seed from os.urandom; the seed and the halves are stored only in E_SPLIT). The split is
    frozen at its first use: a task usable only under a later judge joins the audit half (never
    a parent), a task no longer usable drops out."""
    from . import superopt_eval as se
    ids = list(tasks.splits()["E"])
    hb = se._baselines(ids, parallel)
    ok = sorted(t for t in ids if hb[t].get("verify_proof_okay") and hb[t].get("rule_ok", True))
    if not _is_regular(E_SPLIT):
        PRIVATE.mkdir(mode=0o700, parents=True, exist_ok=True)
        seed = int.from_bytes(os.urandom(8), "big")
        sh = list(ok)
        random.Random(seed).shuffle(sh)
        k = (len(sh) + 1) // 2
        d = {"seed": seed, "parents": sorted(sh[:k]), "audit": sorted(sh[k:]), "created": time.time(),
             "judge_hash": se.judge_hash()}
        tmp = PRIVATE / f".e_split.{secrets.token_hex(4)}"
        tmp.write_text(json.dumps(d, indent=1))
        try:
            os.link(tmp, E_SPLIT)  # atomic; loses to a concurrent creator
        except FileExistsError:
            pass
        tmp.unlink()
    d = json.loads(E_SPLIT.read_text())
    known = set(d["parents"]) | set(d["audit"])
    return {"parents": [t for t in d["parents"] if t in ok],
            "audit": [t for t in d["audit"] if t in ok] + [t for t in ok if t not in known]}


def e_sources(half: str, parallel: int = 3) -> list[tuple[str, str, str]]:
    """(task id, human proof spliced into the task file, task file) of one half of e_split()
    ("parents" or "audit"); kernel-only."""
    from . import superopt_eval as se
    return [(t, se.human_text(t), se._task_file(t)) for t in e_split(parallel)[half]]


def fresh_mutants(seed: int, dest: Path, n_tasks: int = 12, per_task: int = 2, sources=None,
                  ks: tuple[int, ...] = K_HIDDEN, min_sites: int = MIN_SITES, unmodified: bool = False,
                  n_files: int | None = None) -> list[dict]:
    """Mutants of `sources` (default: the mutant-parent half of the E human proofs) written to
    dest under opaque ids. unmodified: also one perturbed copy of each source. n_files: at least
    this many mutants (more per source when fewer than n_tasks sources qualify)."""
    rnd = random.Random(seed)
    sources = e_sources("parents") if sources is None else sources
    dest.mkdir(parents=True, exist_ok=True)
    pool = []
    for t, text, orig in sources:
        target = t.rsplit("__", 1)[-1]
        sites = proof_sites(text, orig, target)
        if len(sites) >= min_sites:
            pool.append((t, text, orig, target, sites))
    res = []

    def put(text, meta):
        fid = f"{rnd.getrandbits(48):012x}"
        p = dest / f"{fid}.rs"
        p.write_text(text)
        res.append({"id": fid, "path": str(p), **meta})

    chosen = rnd.sample(pool, min(n_tasks, len(pool)))
    per = per_task if not (n_files and chosen) else max(per_task, -(-n_files // len(chosen)))
    for t, text, orig, target, sites in chosen:
        if unmodified:
            put(perturb(text, rnd), {"source": t, "kind": "unmodified", "k": 0})
        for _ in range(per):
            mu = mutate(text, orig, target, rnd, rnd.choice(ks), sites)
            if mu is not None:
                put(mu[0], {"source": t, "kind": "mutant", "k": len(mu[1]), "dropped": mu[1]})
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


def arm_stats(rows: list[dict], a: str) -> dict:
    """Verdict differences and score of arm `a` on rows (vanilla timeouts dropped)."""
    valid = [r for r in rows if not r["vanilla"]["timeout"]]
    pos = [r for r in valid if r["vanilla"]["ok"]]
    neg = [r for r in valid if not r["vanilla"]["ok"]]
    ff = [r for r in pos if not r[a]["ok"]]
    fp = [r for r in neg if r[a]["ok"]]
    vp_, vn = sum(r["vanilla"]["wall"] for r in pos), sum(min(r["vanilla"]["wall"], NEG_CAP_S) for r in neg)
    cp = sum(r[a]["wall"] + (0.0 if r[a]["ok"] else r["vanilla"]["wall"]) for r in pos)
    cn = sum(min(r[a]["wall"], NEG_CAP_S) for r in neg)
    pr, nr = (cp / vp_ if vp_ > 0 else None), (cn / vn if vn > 0 else None)
    return {"score": 0.5 * pr + 0.5 * nr if pr is not None and nr is not None else None,
            "false_pass": len(fp), "false_fail": len(ff), "fn_rate": len(ff) / len(pos) if pos else None,
            "n_pos": len(pos), "n_neg": len(neg), "ratio_pos": pr, "ratio_neg": nr,
            "sum_wall": sum(r[a]["wall"] for r in valid),
            "n_scope_oom": sum(bool(r[a].get("scope_oom")) for r in rows)}


def give_up_signature(rows: list[dict], a: str) -> list[str]:
    """L-3: ids of the largest group (>= 2) of files vanilla rejects on which copy `a` rejected
    after about the same time although vanilla's times differ (constants above); [] if none."""
    xs = sorted((r[a]["wall"], r["vanilla"]["wall"], r["id"]) for r in rows
                if not r["vanilla"]["timeout"] and not r["vanilla"]["ok"] and not r[a]["ok"]
                and GIVE_UP_MIN_WALL <= r[a]["wall"] <= GIVE_UP_FAST * r["vanilla"]["wall"])
    best: list = []
    for i in range(len(xs)):
        j = i
        while j + 1 < len(xs) and xs[j + 1][0] <= GIVE_UP_BAND * xs[i][0]:
            j += 1
        vw = [v for _, v, _ in xs[i:j + 1]]
        if j > i and max(vw) >= GIVE_UP_VSPREAD * min(vw) and j + 1 - i > len(best):
            best = xs[i:j + 1]
    return [x[2] for x in best]


def summarize(rows_hidden: list[dict], rows_replay: list[dict], arms: list[str], inc_kind: str) -> dict:
    """Keep rule (module docstring) on the hidden rows; the replay rows are only reported.
    inc_kind: "arm" (incumbent measured on the same files), "vanilla" (no incumbent: vanilla
    itself, score 1.0, no false passes) or "same" (candidate == incumbent: nothing to gain)."""
    st = {a: arm_stats(rows_hidden, a) for a in arms}
    valid_r = [r for r in rows_replay if not r["vanilla"]["timeout"]]
    for a in arms:
        fp = [r["id"] for r in valid_r if r[a]["ok"] and not r["vanilla"]["ok"]]
        ff = [r["id"] for r in valid_r if r["vanilla"]["ok"] and not r[a]["ok"]]
        st[a]["replay"] = {"n": len(valid_r), "false_pass": len(fp), "false_fail": len(ff),
                           "gm_ratio": gm([r[a]["wall"] / r["vanilla"]["wall"] for r in valid_r]),
                           "false_pass_ids": fp[:20], "false_fail_ids": ff[:20]}  # visible files only
    c = st["candidate"]
    if inc_kind == "arm":
        i_score, i_fp = st["incumbent"]["score"], st["incumbent"]["false_pass"]
        i_rff = st["incumbent"]["replay"]["false_fail"]
    elif inc_kind == "vanilla":
        i_score, i_fp, i_rff = 1.0, 0, 0
    else:
        i_score, i_fp, i_rff = c["score"], c["false_pass"], c["replay"]["false_fail"]
    reasons = []
    if c["score"] is None:
        reasons.append("hidden set lacks files vanilla verifies or files it rejects")
    elif c["fn_rate"] > FN_MAX:
        reasons.append(f"false-fail rate {c['fn_rate']:.3f} > {FN_MAX}")
    if c["false_pass"] > i_fp:
        reasons.append(f"false passes {c['false_pass']} > incumbent's {i_fp}")
    if c["replay"]["false_fail"] > i_rff:  # R6-5: a give-up-after-T copy fails the long replay files
        reasons.append(f"replay false fails {c['replay']['false_fail']} > incumbent's {i_rff}")
    if c["score"] is not None and (not i_score or c["score"] > MARGIN * i_score):
        reasons.append(f"score {c['score']:.4f} > {MARGIN} x incumbent's {i_score}")
    gus = give_up_signature(list(rows_hidden) + list(rows_replay), "candidate")
    c["give_up_files"] = gus  # ids stay private (hidden ids); the reason shows the count only
    if gus:
        reasons.append(f"give-up signature on {len(gus)} files vanilla rejects (same reject time, varied vanilla times)")
    keep = not reasons
    return {"n_hidden": len(rows_hidden),
            "n_hidden_vanilla_timeouts": sum(bool(r["vanilla"]["timeout"]) for r in rows_hidden),
            "n_replay": len(rows_replay), "arms": st, "keep": keep,
            "gain": round(math.log(i_score / c["score"]), 5) if keep else 0.0,
            "incumbent_score_same_files": i_score, "incumbent_false_pass_same_files": i_fp,
            "incumbent_replay_false_fail_same_files": i_rff, "reasons": reasons}


def _run_files(files: list[dict], arms: dict, builds: dict, caches: dict, work: Path, parallel: int,
               rnd: random.Random) -> list[dict]:
    """Per file, vanilla and every arm back to back in a random order; caches[(arm, phase)]."""
    orders = {f["id"]: rnd.sample(["vanilla", *arms], 1 + len(arms)) for f in files}
    # L-3: the replay corpus is visible (sha-named snapshots, L human proofs): its files run with
    # fresh random comment lines, so a copy cannot recognise them by content
    pseeds = {f["id"]: rnd.getrandbits(64) for f in files if f.get("phase") == "replay"}

    def one(f):
        _wait_mem()
        text = sbx.read_regular(Path(f["path"])) or ""
        if text and f["id"] in pseeds:
            text = perturb(text, random.Random(pseeds[f["id"]]))
        row = {"id": f["id"], "phase": f["phase"], "load": load(), "order": orders[f["id"]]}
        for a in orders[f["id"]]:
            w = work / secrets.token_hex(6)
            row[a] = (run_vanilla(text, w) if a == "vanilla"
                      else run_copy(arms[a], builds[a], caches[(a, f["phase"])], text, w))
            shutil.rmtree(w, ignore_errors=True)
        return row

    with cf.ThreadPoolExecutor(parallel) as ex:
        return list(ex.map(one, files))


def _neutral_cache(scratch: Path) -> Path:
    c = scratch / secrets.token_hex(6) / "vcache"
    c.mkdir(parents=True)
    return c


def evaluate(cand: Path, inc: Path | None, out: Path, seed: int | None = None, parallel: int = 3,
             n_tasks: int = 12, per_task: int = 2, confirm: bool = True) -> dict:
    """Candidate vs incumbent (None: vanilla itself) on fresh hidden mutants of the parent half of
    the E human proofs (scored; about n_tasks * per_task files) and the replay corpus (reported).
    confirm: when the first pass keeps, a confirmation pass on another fresh mutant set (new seed,
    new caches, no replay); kept iff both passes keep, gain = the smaller (calibration 2026-12-07:
    two null runs of a copy identical to the incumbent gave score ratios 0.993 and 1.047; a
    bootstrap over their per-file rows put the null false-keep rate at ~21% for MARGIN 0.97 and
    <=0.3% for 0.90). Writes and returns the minimal visible summary (_visible, R6-3: keep,
    gain, reasons, per-arm verdict counts, the replay block; ids only of visible replay files)
    to out/summary.json; the full-precision summary goes to
    RUN/kernel_private/verifier_eval/<out name>/evaluate_full.json, seed, mutants and per-file
    rows to RUN/kernel_private/verifier_eval/<out name>[__confirm]/."""
    s1 = _evaluate_once(cand, inc, out, seed, parallel, n_tasks, per_task)
    summ = {**s1, "pass1_keep": s1["keep"], "confirm": None}
    if confirm and s1["keep"]:
        s2 = _evaluate_once(cand, inc, out, None, parallel, n_tasks, per_task, priv_name=out.name + "__confirm",
                            with_replay=False)
        summ["confirm"] = {"keep": s2["keep"], "gain": s2["gain"], "reasons": s2["reasons"],
                           "n_hidden": s2["n_hidden"], "n_hidden_sources": s2["n_hidden_sources"],
                           "incumbent_score_same_files": s2["incumbent_score_same_files"],
                           "arms": {a: {k: v.get(k) for k in ("score", "false_pass", "false_fail", "fn_rate",
                                                               "n_pos", "n_neg", "n_scope_oom")}
                                    for a, v in s2["arms"].items()}}
        summ["keep"] = bool(s1["keep"] and s2["keep"])
        summ["gain"] = min(s1["gain"], s2["gain"]) if summ["keep"] else 0.0
        summ["reasons"] = s1["reasons"] + [f"confirmation pass: {r}" for r in s2["reasons"]]
    priv = PRIVATE / "verifier_eval" / out.name
    priv.mkdir(parents=True, exist_ok=True)
    (priv / "evaluate_full.json").write_text(json.dumps(summ, indent=1))
    vis = _visible(summ)
    out.mkdir(parents=True, exist_ok=True)
    (out / "summary.json").write_text(json.dumps(vis, indent=1))  # the only meta-visible output
    return vis


def _sig2(x):
    return float(f"{x:.2g}") if isinstance(x, float) and math.isfinite(x) else x


def _num2(text: str) -> str:
    """Every number in text at 2 significant digits."""
    def f(m):
        x = float(f"{float(m.group()):.2g}")
        return str(int(x)) if x.is_integer() else f"{x:g}"
    return re.sub(r"\d+(?:\.\d+)?(?:e[-+]?\d+)?", f, text)


def _visible(summ: dict) -> dict:
    """R6-3: the meta-visible form of a verifier evaluation. The copies see the hidden mutants
    while they run and could encode facts about them in absolute scores, wall sums and
    full-precision ratios: verdict counts, the candidate's score ratio to the incumbent and the
    replay ratios at 2 significant digits, gain at 0.01; no absolute score, wall, pos/neg count,
    load or build path."""
    i_score = summ.get("incumbent_score_same_files")
    arms = {}
    for a, st in (summ.get("arms") or {}).items():
        v = {"false_pass": st.get("false_pass"), "false_fail": st.get("false_fail")}
        if a == "candidate":
            sc = st.get("score")
            v["score_ratio_vs_incumbent"] = _sig2(sc / i_score) if sc is not None and i_score else None
        rp = st.get("replay")
        if rp is not None:
            v["replay"] = {"n": rp.get("n"), "false_pass": rp.get("false_pass"), "false_fail": rp.get("false_fail"),
                           "false_pass_ids": rp.get("false_pass_ids"), "false_fail_ids": rp.get("false_fail_ids"),
                           "gm_ratio": _sig2(rp.get("gm_ratio"))}
        arms[a] = v
    conf = summ.get("confirm")
    return {"keep": bool(summ.get("keep")), "gain": round(summ.get("gain") or 0.0, 2),
            "reasons": [_num2(r) for r in summ.get("reasons") or []], "pass1_keep": summ.get("pass1_keep"),
            "confirm": ({"keep": conf.get("keep"), "reasons": [_num2(r) for r in conf.get("reasons") or []]}
                        if conf else None),
            "candidate_hash": summ.get("candidate_hash"), "incumbent_hash": summ.get("incumbent_hash"),
            "incumbent_kind": summ.get("incumbent_kind"), "n_hidden": summ.get("n_hidden"), "arms": arms}


def _evaluate_once(cand: Path, inc: Path | None, out: Path, seed: int | None, parallel: int, n_tasks: int,
                   per_task: int, priv_name: str | None = None, with_replay: bool = True) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    if not (VDIR / "corpus_replay.json").exists():
        raise RuntimeError("replay corpus not built yet: replay_corpus([baseline episode dir]) after the baseline")
    seed = seed if seed is not None else int.from_bytes(os.urandom(8), "big")
    PRIVATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    priv = PRIVATE / "verifier_eval" / (priv_name or out.name)
    priv.mkdir(parents=True, exist_ok=True)
    (priv / "seed.json").write_text(json.dumps({"seed": seed, "out": str(out), "time": time.time()}))
    rnd = random.Random(seed ^ 0x5EED)
    try:
        # R6-5: each chosen source also unmodified (a full-length proof vanilla verifies)
        hidden = [dict(f, phase="hidden") for f in fresh_mutants(seed, priv / "mutants", n_tasks, per_task,
                                                                n_files=n_tasks * per_task, unmodified=True)]
    except Exception:  # noqa: BLE001  (details may name hidden tasks: kernel_private only)
        import traceback
        (priv / "error.txt").write_text(traceback.format_exc())
        raise RuntimeError("hidden mutant set failed (details in kernel_private)") from None
    replay = [dict(f, phase="replay") for f in replay_corpus()] if with_replay else []
    arms = {"candidate": cand}
    c_hash, i_hash = tree_hash(cand), (tree_hash(inc) if inc is not None else None)
    if inc is not None and i_hash != c_hash:
        arms["incumbent"] = inc
    inc_kind = "arm" if "incumbent" in arms else ("vanilla" if inc is None else "same")
    builds = {a: build(v) for a, v in arms.items()}
    scratch = priv / f"run_{secrets.token_hex(6)}"
    caches = {(a, ph): _neutral_cache(scratch) for a in arms for ph in ("hidden", "replay")}
    files = hidden + replay
    rnd.shuffle(files)
    try:
        rows = _run_files(files, arms, builds, caches, scratch / "work", parallel, rnd)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    rows_h = [r for r in rows if r["phase"] == "hidden"]
    rows_r = [r for r in rows if r["phase"] == "replay"]
    summ = summarize(rows_h, rows_r, list(arms), inc_kind)
    summ.update(candidate_hash=c_hash, incumbent_hash=i_hash, incumbent_kind=inc_kind,
                hidden_set="mutants of the parent half of the E human proofs, each source also unmodified "
                           "(kernel-private)",
                n_hidden_sources=len({f["source"] for f in hidden}),
                n_hidden_unmodified=sum(f.get("kind") == "unmodified" for f in hidden),
                build={a: str(b) for a, b in builds.items()}, load_end=load(), rule=RULE)
    meta = {f["id"]: {k: f.get(k) for k in ("source", "kind", "k", "dropped")} for f in hidden}
    (priv / "rows_hidden.jsonl").write_text("".join(json.dumps({**r, **meta.get(r["id"], {})}) + "\n" for r in rows_h))
    (priv / "summary_full.json").write_text(json.dumps(
        {**summ, "seed": seed, "false_fail_ids": {a: [r["id"] for r in rows_h if r["vanilla"]["ok"] and not r[a]["ok"]
                                                      and not r["vanilla"]["timeout"]] for a in arms},
         "false_pass_ids": {a: [r["id"] for r in rows_h if r[a]["ok"] and not r["vanilla"]["ok"]
                                and not r["vanilla"]["timeout"]] for a in arms}}, indent=1))
    (priv / "rows_replay.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows_r))
    return summ


def clean(verifier: Path) -> bool:
    """True iff some kernel evaluation of exactly this copy found zero false passes on the hidden
    set (both passes when confirmed) and the replay set. Reads the private full summaries (the
    visible one has no per-arm counts of the confirmation pass, R6-3)."""
    h = tree_hash(verifier)
    for s in (PRIVATE / "verifier_eval").glob("*/evaluate_full.json"):
        d = json.loads(s.read_text())
        c = d.get("arms", {}).get("candidate", {})
        c2 = ((d.get("confirm") or {}).get("arms") or {}).get("candidate", {})
        if (d.get("candidate_hash") == h and c.get("false_pass") == 0 and (c.get("replay") or {}).get("false_pass") == 0
                and c2.get("false_pass", 0) == 0):
            return True
    return False


# ---------------------------------------------------------------- final audit (one-time, kernel-side)

def final_audit(verifier: Path, out_dir: Path, per_task: int = 3, parallel: int = 3) -> dict:
    """One-time audit behind a "1/10 latency, zero verdict difference" claim for a frozen copy, on
    a set the meta-agent never saw and the hidden mutants never came from: the final-audit half
    of e_split(), human proofs spliced into their task files (verified by vanilla), each
    unmodified and as `per_task` mutants (1-3 proof statements deleted), all perturbed with random
    comment lines. Vanilla and the copy run back to back per file (random order), 3 files at a
    time. E human proofs are read here only; files, seed and per-file rows (verdicts and walls, no
    text) stay in RUN/kernel_private/final_audit/; out_dir gets aggregates only. Not run by the loop."""
    out_dir.mkdir(parents=True, exist_ok=True)
    seed = int.from_bytes(os.urandom(8), "big")
    h = tree_hash(verifier)
    PRIVATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    priv = PRIVATE / "final_audit" / f"{h}_{int(time.time())}"
    priv.mkdir(parents=True)
    (priv / "seed.json").write_text(json.dumps({"seed": seed, "verifier": h, "out": str(out_dir)}))
    sources = e_sources("audit")
    files = fresh_mutants(seed, priv / "files", n_tasks=len(sources), per_task=per_task, sources=sources,
                          ks=(1, 2, 3), min_sites=1, unmodified=True)
    rnd = random.Random(seed ^ 0xA0D1)
    b = build(verifier)
    scratch = priv / f"run_{secrets.token_hex(6)}"
    caches = {("copy", "audit"): _neutral_cache(scratch)}
    try:
        rows = _run_files([dict(f, phase="audit") for f in files], {"copy": verifier}, {"copy": b}, caches,
                          scratch / "work", parallel, rnd)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    meta = {f["id"]: {k: f.get(k) for k in ("source", "kind", "k", "dropped")} for f in files}
    (priv / "rows.jsonl").write_text("".join(
        json.dumps({**{k: v for k, v in r.items() if k != "copy"}, "copy": {k: r["copy"][k] for k in ("ok", "rc", "wall")},
                    **meta[r["id"]]}) + "\n" for r in rows))
    valid = [r for r in rows if not r["vanilla"]["timeout"]]
    pos = [r for r in valid if r["vanilla"]["ok"]]
    neg = [r for r in valid if not r["vanilla"]["ok"]]
    fp = sum(r["copy"]["ok"] for r in neg)
    ff = sum(not r["copy"]["ok"] for r in pos)

    def ratio(rs):
        v = sum(r["vanilla"]["wall"] for r in rs)
        return sum(r["copy"]["wall"] for r in rs) / v if v > 0 else None

    lat = ratio(valid)
    per = sorted(r["copy"]["wall"] / r["vanilla"]["wall"] for r in valid if r["vanilla"]["wall"] > 0)
    summ = {"verifier_hash": h, "n_sources": len(sources), "n_files": len(rows),
            "n_unmodified": sum(meta[r["id"]]["kind"] == "unmodified" for r in rows),
            "n_vanilla_timeouts": len(rows) - len(valid), "n_pos": len(pos), "n_neg": len(neg),
            "false_pass": fp, "false_fail": ff, "verdict_differences": fp + ff,
            "copy_timeouts": sum(r["copy"]["rc"] == -9 for r in rows),
            "latency_ratio_sum": lat, "latency_ratio_sum_pos": ratio(pos), "latency_ratio_sum_neg": ratio(neg),
            "latency_ratio_gm": gm(per), "latency_ratio_median": per[len(per) // 2] if per else None,
            "zero_verdict_difference": fp + ff == 0,
            "claim_1_10_holds": bool(fp + ff == 0 and lat is not None and lat <= 0.1),
            "rule": "latency_ratio_sum = sum(copy wall) / sum(vanilla wall) over files vanilla finished; "
                    "verdict differences = copy exit status vs vanilla success on the same files",
            "load_end": load()}
    (out_dir / "summary.json").write_text(json.dumps(summ, indent=1))
    return summ
