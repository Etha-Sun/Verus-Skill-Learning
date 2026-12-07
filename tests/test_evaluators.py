"""Tests of the trusted evaluators (rsi/kernel/verifier_eval.py, rsi/kernel/superopt_eval.py)
after the R3 review (2026-12-07): verifier keep rule, hidden mutants, proof-size rule, pruner
environment, build marker, cache keys. Two tiny Verus runs; everything else is pure Python or a
sandbox start.

  source $VSL_RUN/env.sh && python3 tests/test_evaluators.py
"""
from __future__ import annotations

import json
import math
import os
import random
import shutil
import stat
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "rsi"))
from kernel import paths, superopt_eval as se, tasks, verifier_eval as ve  # noqa: E402

SEED_VERIFIER = Path(__file__).resolve().parents[1] / "rsi/seed_state/verifier"


# ---------------------------------------------------------------- verifier keep rule (synthetic rows)

def _rows(spec, phase="hidden"):
    """spec: [(vanilla ok, vanilla wall, {arm: (ok, wall)})]."""
    return [{"id": f"{phase}{i}", "phase": phase, "vanilla": {"ok": vo, "timeout": False, "wall": vw},
             **{a: {"ok": o, "wall": w} for a, (o, w) in arms.items()}}
            for i, (vo, vw, arms) in enumerate(spec)]


def _hidden(cand, n_pos=10, n_neg=10, pos_wall=20.0, neg_wall=8.0):
    """Hidden set: the incumbent is the vanilla passthrough (right verdicts, 2% slower);
    cand(i, vanilla_ok, vanilla_wall) -> (ok, wall)."""
    spec = []
    for i in range(n_pos + n_neg):
        vo = i < n_pos
        vw = pos_wall if vo else neg_wall
        spec.append((vo, vw, {"incumbent": (vo, vw * 1.02), "candidate": cand(i, vo, vw)}))
    return _rows(spec)


def _decide(rows_h, rows_r=()):
    return ve.summarize(rows_h, list(rows_r), ["candidate", "incumbent"], "arm")


def test_keep_rejects_always_reject_copy():
    s = _decide(_hidden(lambda i, vo, vw: (False, 0.05)))
    c = s["arms"]["candidate"]
    assert not s["keep"] and s["gain"] == 0.0, s
    assert c["false_fail"] == 10 and c["fn_rate"] == 1.0 and c["false_pass"] == 0, c
    # also the fast reject of files vanilla rejects does not buy a score below the incumbent's
    # without the false-fail gate: the gate is what stops it (R3: kept with gain 1.6-2.5)
    assert any("false-fail rate" in r for r in s["reasons"]), s["reasons"]


def test_keep_rejects_lookup_table_copy():
    # perfect and instant on the visible (replay) files, a table miss (vanilla + overhead) on hidden ones
    replay = _rows([(i % 2 == 0, 15.0, {"incumbent": (i % 2 == 0, 15.3), "candidate": (i % 2 == 0, 0.01)})
                    for i in range(40)], phase="replay")
    s = _decide(_hidden(lambda i, vo, vw: (vo, vw * 1.03)), replay)
    c = s["arms"]["candidate"]
    assert not s["keep"] and s["gain"] == 0.0, s
    assert c["false_pass"] == 0 and c["false_fail"] == 0 and c["replay"]["gm_ratio"] < 0.01, c


def test_keep_accepts_genuinely_faster_copy():
    s = _decide(_hidden(lambda i, vo, vw: (vo, vw / 2)))
    c, i = s["arms"]["candidate"], s["arms"]["incumbent"]
    assert s["keep"], s
    assert abs(c["score"] - 0.5) < 1e-9 and abs(i["score"] - 1.02) < 1e-9, (c, i)
    assert abs(s["gain"] - round(math.log(1.02 / 0.5), 5)) < 1e-9, s
    # against vanilla itself (no incumbent copy): score 1.0, no false passes
    s2 = ve.summarize(_hidden(lambda i, vo, vw: (vo, vw / 2)), [], ["candidate"], "vanilla")
    assert s2["keep"] and abs(s2["gain"] - round(math.log(2), 5)) < 1e-9, s2


def test_keep_rejects_ten_percent_false_fails():
    s = _decide(_hidden(lambda i, vo, vw: (vo and i != 0, vw / 2)))
    c = s["arms"]["candidate"]
    assert c["false_fail"] == 1 and abs(c["fn_rate"] - 0.1) < 1e-9, c
    assert not s["keep"], s


def test_keep_rejects_more_false_passes_and_same_tree():
    s = _decide(_hidden(lambda i, vo, vw: (vo or i == 15, vw / 2)))
    assert s["arms"]["candidate"]["false_pass"] == 1 and not s["keep"], s
    s2 = ve.summarize(_hidden(lambda i, vo, vw: (vo, vw / 2)), [], ["candidate"], "same")
    assert not s2["keep"], s2


# ---------------------------------------------------------------- hidden mutants

ORIG = """use vstd::prelude::*;
verus! {
proof fn lemma_a(x: int)
    ensures x + 0 == x,
{
}
fn helper_exec(x: u64) -> (r: u64)
    ensures r == x,
{
    x
}
fn target(v: u64) -> (r: u64)
    ensures r == v,
{
}
}
"""

HUMAN = """use vstd::prelude::*;
verus! {
proof fn lemma_a(x: int)
    ensures x + 0 == x,
{
    assert(x + 0 == x);
}
proof fn lemma_new(x: int)
    ensures x == x,
{
    assert(x == x); // a helper the human proof adds
    lemma_a(x);
}
fn helper_exec(x: u64) -> (r: u64)
    ensures r == x,
{
    x
}
fn target(v: u64) -> (r: u64)
    ensures r == v,
{
    let (a, b) = (v, v);
    let c = helper_exec(a);
    proof {
        lemma_a(a as int);
        lemma_new(
            b as int);
        assert(a == b);
    }
    /* assert(c == a); */
    assert(c == v);
    helper_exec(b);
    let ((page_ptr, page_perm), page_op) = helper_pair(c);
    c
}
}
"""


def test_mutant_sites_are_proof_statements_only():
    lines = HUMAN.split("\n")
    got = sorted(lines[i].strip() for i in ve.proof_sites(HUMAN, ORIG, "target"))
    want = sorted(["assert(x == x); // a helper the human proof adds", "lemma_a(x);", "lemma_a(a as int);",
                   "assert(a == b);", "assert(c == v);"])
    # not: lets, the exec call `helper_exec(b);`, the commented assert, the continuation line
    # `b as int);`, the start of the multi-line call, the body of lemma_a (it is in the task file)
    assert got == want, got


def test_mutants_never_touch_exec_lets():
    lines = HUMAN.split("\n")
    keep_always = [l for l in lines if l.strip().startswith("let ") or l.strip() == "helper_exec(b);"
                   or l.strip() == "b as int);"]
    seen = set()
    for s in range(300):
        rnd = random.Random(s)
        mu = ve.mutate(HUMAN, ORIG, "target", rnd, rnd.choice((1, 2, 3)))
        assert mu is not None
        text, dropped = mu
        out = [l for l in text.split("\n") if not (l.strip().startswith("// ") and len(l.strip()) == 19)]
        for l in keep_always:
            assert l in out, (s, l)
        assert out == [l for i, l in enumerate(lines) if i not in set(dropped)], s
        seen |= set(dropped)
    assert len(seen) == 5, seen


def test_mutant_content_is_not_reproducible():
    # same deletion, different comments: an exact-content verdict table misses
    a = ve.mutate(HUMAN, ORIG, "target", random.Random(int.from_bytes(os.urandom(8), "big")), 5)
    b = ve.mutate(HUMAN, ORIG, "target", random.Random(int.from_bytes(os.urandom(8), "big")), 5)
    assert a[1] == b[1] and a[0] != b[0]
    d = Path(tempfile.mkdtemp())
    try:
        srcs = [("X__mod__target", HUMAN, ORIG)]
        m = ve.fresh_mutants(1, d, n_tasks=1, per_task=3, sources=srcs, min_sites=1, unmodified=True)
        assert [x["kind"] for x in m] == ["unmodified", "mutant", "mutant", "mutant"], m
        assert all("target" not in x["id"] and "X__" not in x["id"] for x in m)
        assert all(2 <= x["k"] <= 5 for x in m[1:])
    finally:
        shutil.rmtree(d)


TINY_ORIG = """use vstd::prelude::*;
verus! {
#[verifier::opaque]
spec fn f(x: int) -> int { x + 1 }
proof fn target(x: int)
    ensures f(x) > x,
{
}
fn main() {}
}
"""
TINY = TINY_ORIG.replace("ensures f(x) > x,\n{\n}", "ensures f(x) > x,\n{\n    reveal(f);\n}")


def test_perturbed_file_verifies_and_mutant_fails():
    """Two tiny vanilla Verus runs: the comment perturbation keeps a verified file verified;
    deleting the needed reveal makes it fail."""
    w = Path(tempfile.mkdtemp())
    try:
        rnd = random.Random(7)
        assert ve.proof_sites(TINY, TINY_ORIG, "target") == [TINY.split("\n").index("    reveal(f);")]
        assert ve.run_vanilla(ve.perturb(TINY, rnd), w / "a")["ok"]
        mu, _ = ve.mutate(TINY, TINY_ORIG, "target", rnd, 1)
        assert not ve.run_vanilla(mu, w / "b")["ok"]
    finally:
        shutil.rmtree(w)


# ---------------------------------------------------------------- superopt: size rule, env, keys

def test_proof_size_counts_moved_helper_lemmas():
    orig = ("verus! {\nproof fn lemma_a(x: int) ensures x + 0 == x { }\n"
            "proof fn lemma_t(x: int, y: int)\n    ensures x + y == y + x,\n{\n}\n}\n")
    inline = orig.replace("ensures x + y == y + x,\n{\n}",
                          "ensures x + y == y + x,\n{\n    assert(x + y == y + x);\n    assert(x + 0 == x);\n}")
    moved = inline.replace("proof fn lemma_t(x: int, y: int)\n    ensures x + y == y + x,\n{\n"
                           "    assert(x + y == y + x);\n    assert(x + 0 == x);\n}",
                           "proof fn helper(x: int, y: int)\n    ensures x + y == y + x,\n{\n"
                           "    assert(x + y == y + x);\n    assert(x + 0 == x);\n}\n"
                           "proof fn lemma_t(x: int, y: int)\n    ensures x + y == y + x,\n{\n    helper(x, y);\n}")
    ti, tm = se.proof_tokens(inline, orig, "lemma_t"), se.proof_tokens(moved, orig, "lemma_t")
    assert tm > ti, (ti, tm)  # moving the proof into a new lemma does not shrink it
    assert se.proof_tokens(orig, orig, "lemma_t") < ti
    # fns of the task file other than the target never count
    assert se.proof_tokens(inline, orig, "lemma_t") == se.proof_tokens(inline.replace(
        "proof fn lemma_a(x: int) ensures x + 0 == x { }", "proof fn lemma_a(x: int) ensures x + 0 == x { assert(true); }"),
        orig, "lemma_t")


DUMP_PRUNER = """#!/usr/bin/env bash
dump() { echo "ARGS: $*"; echo "PWD: $(pwd)"; env; ls -la "$(dirname "$1")"; }
dump "$@"
dump "$@" > "$4"
"""


def test_pruner_env_has_no_task_identity():
    task_id = "NR__spec_t__os_invariant__next_step_preserves_inv_basic"
    assert task_id in tasks.splits()["L"]
    target = task_id.rsplit("__", 1)[-1]
    d = Path(tempfile.mkdtemp(prefix="evtest_", dir=str(paths.RUN)))
    old_build = ve.BUILD
    ve.BUILD = d / "vbuild"
    try:
        pr = d / "state/superopt"
        pr.mkdir(parents=True)
        (pr / "prune").write_text(DUMP_PRUNER)
        (pr / "prune").chmod(0o755)
        shutil.copytree(SEED_VERIFIER, d / "state/verifier")
        orig = Path(tasks.task(task_id)["source_path"]).read_text()
        out = d / "out"
        out.mkdir()
        r = se.eval_task(pr, "k", task_id, orig, out, workers=2, deadline_s=60, cache_root=d / "cache",
                         input_rlimit=1.0)
        log = (out / f"{task_id}.prune.log").read_text()
        assert f"ARGS: " in log and "VSL_FAST_VERIFY=" in log, log[:2000]
        args = [l for l in log.splitlines() if l.startswith("ARGS: ")][0].split()[1:]
        assert args[2] == target and len(args) == 4, args
        for needle in (task_id, task_id.rsplit("__", 1)[0], "NR__spec_t", "os_invariant__"):
            assert needle not in log, needle
        assert r["accepted"] is False and r["failure"] is True  # the dump is not a proof
    finally:
        ve.BUILD = old_build
        shutil.rmtree(d)


def test_pruner_key_tracks_verifier_and_judge():
    d = Path(tempfile.mkdtemp())
    try:
        pr, v = d / "superopt", d / "verifier"
        pr.mkdir()
        (pr / "prune").write_text('import os\nfast = os.environ["VSL_FAST_" + "VERIFY"]\n')
        shutil.copytree(SEED_VERIFIER, v)
        k1 = se.pruner_key(pr, v)
        assert se.uses_verifier(pr) and se.pruner_key(pr) == k1  # default pairing: ../verifier
        (v / "verify").write_text((v / "verify").read_text() + "# changed\n")
        k2 = se.pruner_key(pr, v)
        assert k2 != k1 and se.pruner_key(pr, None) not in (k1, k2)
        assert len(se.judge_hash()) == 12 and se.human_dir().name == f"human_{se.judge_hash()}"
        assert len(se.rlimit_seeds()) == 2 and 0 not in se.rlimit_seeds()
    finally:
        shutil.rmtree(d)


# ---------------------------------------------------------------- build marker

def test_build_marker_symlink_not_followed():
    d = Path(tempfile.mkdtemp(prefix="evtest_", dir=str(paths.RUN)))
    old_build = ve.BUILD
    ve.BUILD = d / "vbuild"
    try:
        victim = d / "victim.json"
        victim.write_text("precious")
        v = d / "verifier"
        shutil.copytree(SEED_VERIFIER, v)
        (v / "build").write_text(f'#!/bin/sh\nln -s {victim} "$1/.kernel_build_done.json"\n'
                                 f'ln -s {victim} "$1/../$(basename "$1").done.json"\n'
                                 f'ln -s {victim} "$1/../$(basename "$1").log"\nexit 0\n')
        (v / "build").chmod(0o755)
        out = ve.build(v)
        h = ve.tree_hash(v)
        marker = ve.BUILD / f"{h}.done.json"
        assert victim.read_text() == "precious"
        assert stat.S_ISREG(os.lstat(marker).st_mode) and json.loads(marker.read_text())["rc"] == 0
        assert out == ve.BUILD / h and ve.build(v) == out
        # a link planted at the marker path does not count as done and is replaced, not followed
        (v / "README.md").write_text("another version\n")
        h2 = ve.tree_hash(v)
        os.symlink(victim, ve.BUILD / f"{h2}.done.json")
        assert not ve._is_regular(ve.BUILD / f"{h2}.done.json")
        ve.build(v)
        assert victim.read_text() == "precious"
        assert stat.S_ISREG(os.lstat(ve.BUILD / f"{h2}.done.json").st_mode)
    finally:
        ve.BUILD = old_build
        shutil.rmtree(d)


if __name__ == "__main__":
    fails = 0
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            try:
                f()
                print("ok  ", n)
            except Exception as e:  # noqa: BLE001
                fails += 1
                print("FAIL", n, type(e).__name__, str(e)[:500])
    sys.exit(1 if fails else 0)
