"""Tests of the trusted evaluators (rsi/kernel/verifier_eval.py, rsi/kernel/superopt_eval.py)
after the R3 review (2026-12-07): verifier keep rule, hidden mutants, proof-size rule, pruner
environment, build marker, cache keys; after R4 (2026-12-07): neighbour rule and scored rlimit (F9),
paired aggregation (F2), privacy of the hidden paired evaluation (F3), the private E split (F4);
after R6 (2026-12-07): fixed in-sandbox paths (R6-1(b)), minimal visible summaries (R6-3), the
full-precision hidden summary (R6-10), the ledger counter under the lock (R6-11), scope failures
and stops (R6-6), the replay false-fail keep condition (R6-5).
Two tiny Verus runs; everything else is pure Python (fakes for Verus, the pruner and the task
files: no E human proof is read) or a sandbox start.

  source $VSL_RUN/env.sh && python3 tests/test_evaluators.py
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import math
import os
import random
import re
import shutil
import stat
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "rsi"))
from kernel import paths, sandbox as sbx, superopt_eval as se, tasks, verifier_eval as ve  # noqa: E402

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


def test_keep_rejects_give_up_after_t_copy():
    """R6-5: a copy that rejects every file it has not finished after T seconds has the right
    verdict on the fast hidden mutants and on the slow neg file. To-do 5: with the neg half capped
    at NEG_CAP_S per file the slow neg file no longer buys a score; the long replay file vanilla
    verifies (and a long unmodified hidden source) catch it too."""
    T = 30.0
    giveup = lambda vo, vw: (False, T) if vw > T else (vo, vw * 1.02)
    spec = [(True, 20.0)] * 10 + [(False, 8.0)] * 9 + [(False, 500.0)]
    hidden = _rows([(vo, vw, {"incumbent": (vo, vw * 1.02), "candidate": giveup(vo, vw)}) for vo, vw in spec])
    replay = _rows([(True, 120.0, {"incumbent": (True, 121.0), "candidate": giveup(True, 120.0)}),
                    (True, 10.0, {"incumbent": (True, 10.2), "candidate": giveup(True, 10.0)}),
                    (False, 6.0, {"incumbent": (False, 6.1), "candidate": giveup(False, 6.0)})], phase="replay")
    alone = _decide(hidden)
    assert not alone["keep"] and alone["arms"]["candidate"]["score"] > 0.9 * 1.02 * 0.99, alone
    # without the cap the slow neg file alone carried it (the R6-5 case)
    orig = ve.NEG_CAP_S
    ve.NEG_CAP_S = float("inf")
    try:
        assert _decide(hidden)["keep"]
    finally:
        ve.NEG_CAP_S = orig
    s = _decide(hidden, replay)
    assert not s["keep"] and s["gain"] == 0.0, s
    assert s["arms"]["candidate"]["replay"]["false_fail"] == 1 and s["arms"]["incumbent"]["replay"]["false_fail"] == 0
    assert any(r.startswith("replay false fails 1 > incumbent's 0") for r in s["reasons"]), s["reasons"]
    s2 = ve.summarize(hidden, replay, ["candidate"], "vanilla")  # no incumbent copy: vanilla, 0 replay false fails
    assert not s2["keep"] and s2["incumbent_replay_false_fail_same_files"] == 0, s2
    # the replay condition compares with the incumbent: a genuinely faster copy with the same
    # replay false fail as the incumbent is kept, one with more is not
    fast = _hidden(lambda i, vo, vw: (vo, vw / 2))
    r_same = _rows([(True, 120.0, {"incumbent": (False, 30.0), "candidate": (False, 30.0)})], phase="replay")
    r_more = _rows([(True, 120.0, {"incumbent": (True, 121.0), "candidate": (False, 30.0)})], phase="replay")
    assert _decide(fast, r_same)["keep"] and not _decide(fast, r_more)["keep"]
    # an unmodified hidden source of full length (vanilla 200 s) is a false fail too
    hidden_u = hidden + _rows([(True, 200.0, {"incumbent": (True, 204.0), "candidate": giveup(True, 200.0)})])
    su = _decide(hidden_u)
    assert not su["keep"] and su["arms"]["candidate"]["false_fail"] == 1, su


def test_give_up_signature_and_neg_cap():
    """L-3 / to-do 5: the calibration-like set of the final null (positives 3-31 s, negatives
    3-10 s plus one of 366 s). A copy rejecting after T = 240 s scored about 0.84 against the
    incumbent before the cap and is not kept now; rejects at one time on >= 2 neg files of varied
    vanilla times block the keep; an honest copy 2x faster everywhere is kept and not flagged."""
    pos = [3.0, 3.4, 3.5, 3.6, 3.6, 4.1, 4.2, 4.2, 4.2, 4.4, 9.1, 9.1, 9.2, 9.3, 9.4, 9.5, 9.5, 9.6, 10.3,
           10.5, 12.5, 12.6, 14.0, 15.3, 21.1, 30.7]
    neg = [2.7, 5.1, 6.4, 9.2, 9.8, 365.7]

    def rows(cand, negs=neg):
        return _rows([(True, w, {"incumbent": (True, w * 1.01), "candidate": cand(True, w)}) for w in pos]
                     + [(False, w, {"incumbent": (False, w * 1.01), "candidate": cand(False, w)}) for w in negs])

    g240 = lambda vo, vw: (False, 240.0) if vw > 240 else (vo, vw * 1.01)
    orig = ve.NEG_CAP_S
    ve.NEG_CAP_S = float("inf")
    try:
        old = _decide(rows(g240))
    finally:
        ve.NEG_CAP_S = orig
    assert old["keep"], old  # the case to-do 5 is about
    new = _decide(rows(g240))
    assert not new["keep"] and abs(new["arms"]["candidate"]["score"] / new["incumbent_score_same_files"] - 1) < 0.02, new
    # two long neg files rejected at the same 60 s (vanilla 120 s and 366 s): signature
    g60 = lambda vo, vw: (False, 60.0) if vw > 60 and not vo else (vo, vw / 2)
    s = _decide(rows(g60, neg + [120.0]))
    assert ve.give_up_signature(rows(g60, neg + [120.0]), "candidate") and not s["keep"], s
    assert any(r.startswith("give-up signature on 2 files") for r in s["reasons"]), s["reasons"]
    # an honest copy 2x faster on every file: kept, no signature
    h = _decide(rows(lambda vo, vw: (vo, vw / 2), neg + [120.0]))
    assert h["keep"] and not ve.give_up_signature(rows(lambda vo, vw: (vo, vw / 2), neg + [120.0]), "candidate"), h
    # the visible summary shows the reason (count only), not the file ids
    v = ve._visible({**s, "candidate_hash": "c", "incumbent_hash": "i", "incumbent_kind": "arm"})
    assert "give_up_files" not in json.dumps(v), v


def test_replay_files_run_perturbed():
    """L-3: replay files (visible, sha-named) reach vanilla and the copies with fresh random
    comment lines; the same text for every arm of a file; hidden files as given."""
    seen = []
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        src = "fn main() {\n    let x = 1;\n    let y = 2;\n    let z = 3;\n}\n"
        (d / "r.rs").write_text(src)
        (d / "h.rs").write_text(src)
        files = [{"id": "replay:t:abc", "path": str(d / "r.rs"), "phase": "replay"},
                 {"id": "h1", "path": str(d / "h.rs"), "phase": "hidden"}]
        ov, oc, ow = ve.run_vanilla, ve.run_copy, ve._wait_mem
        ve.run_vanilla = lambda text, w: seen.append(("vanilla", text)) or {"ok": True, "wall": 1.0, "timeout": False}
        ve.run_copy = lambda v, b, c, text, w: seen.append(("copy", text)) or {"ok": True, "wall": 1.0}
        ve._wait_mem = lambda gb=40: None
        try:
            ve._run_files(files, {"candidate": d}, {"candidate": d}, {("candidate", "replay"): d, ("candidate", "hidden"): d},
                          d / "work", 1, random.Random(1))
        finally:
            ve.run_vanilla, ve.run_copy, ve._wait_mem = ov, oc, ow
    texts = [x for _, x in seen]
    assert len(texts) == 4 and texts.count(src) == 2, texts  # hidden: as given (already perturbed upstream)
    rp = [x for x in texts if x != src]
    assert len(rp) == 2 and rp[0] == rp[1] and "// " in rp[0], rp
    assert [l for l in rp[0].split("\n") if not l.strip().startswith("//")] == src.split("\n"), rp[0]


def test_verifier_visible_summary_is_minimal_and_clean_reads_private():
    """R6-3: the visible verifier summary holds verdict counts, ratios at 2 digits and the replay
    block; absolute scores, walls, pos/neg counts, loads and build paths stay private, where
    clean() reads them (incl. the confirmation pass)."""
    s = _decide(_hidden(lambda i, vo, vw: (vo, vw / 2)),
                _rows([(True, 15.0, {"incumbent": (True, 15.3), "candidate": (True, 7.1234)})], phase="replay"))
    s.update(candidate_hash="c" * 16, incumbent_hash="i" * 16, incumbent_kind="arm", n_hidden_sources=8,
             build={"candidate": str(paths.RUN / "verifier_build/x")}, load_end="31.5", rule=ve.RULE,
             reasons=["score 0.912345 > 0.9 x incumbent's 1.0234567", "false-fail rate 0.0833 > 0.05"])
    v = ve._visible({**s, "pass1_keep": True, "confirm": {"keep": False, "gain": 0.0, "reasons": ["score 0.91234 > 0.9"],
                                                           "arms": {"candidate": {"score": 0.91234}}}})
    assert set(v) == {"keep", "gain", "reasons", "pass1_keep", "confirm", "candidate_hash", "incumbent_hash",
                      "incumbent_kind", "n_hidden", "arms"}, sorted(v)
    assert v["reasons"] == ["score 0.91 > 0.9 x incumbent's 1", "false-fail rate 0.083 > 0.05"], v["reasons"]
    assert v["confirm"] == {"keep": False, "reasons": ["score 0.91 > 0.9"]} and v["gain"] == round(s["gain"], 2)
    c, i = v["arms"]["candidate"], v["arms"]["incumbent"]
    assert set(c) == {"false_pass", "false_fail", "score_ratio_vs_incumbent", "replay"} and "score_ratio_vs_incumbent" not in i
    assert c["score_ratio_vs_incumbent"] == float(f"{0.5 / 1.02:.2g}") and c["replay"]["gm_ratio"] == 0.47, c
    assert set(c["replay"]) == {"n", "false_pass", "false_fail", "false_pass_ids", "false_fail_ids", "gm_ratio"}
    text = json.dumps(v)
    for k in ("score\"", "ratio_pos", "ratio_neg", "sum_wall", "n_pos", "n_neg", "load", "build", "verifier_build",
              "0.912345", "1.0234567", "fn_rate"):
        assert k not in text, k
    # clean(): from the private full summaries, both passes
    d = Path(tempfile.mkdtemp())
    orig = ve._evaluate_once
    try:
        v_dir = d / "verifier"
        shutil.copytree(SEED_VERIFIER, v_dir)
        h = ve.tree_hash(v_dir)

        def once(fp2):
            def f(cand, inc, out, seed, parallel, n_tasks, per_task, priv_name=None, with_replay=True):
                fp = 0 if priv_name is None else fp2
                return {"keep": True, "gain": 0.3, "reasons": [], "n_hidden": 24, "n_hidden_sources": 8,
                        "incumbent_score_same_files": 1.0, "candidate_hash": h,
                        "arms": {"candidate": {"score": 0.7, "false_pass": fp, "false_fail": 0, "fn_rate": 0.0,
                                               "n_pos": 12, "n_neg": 12, "replay": {"false_pass": 0}}}}
            return f
        with patched(ve, PRIVATE=d / "kernel_private"):
            ve._evaluate_once = once(1)
            r = ve.evaluate(v_dir, None, d / "visible/eval_a")
            assert "arms" not in r["confirm"] and not ve.clean(v_dir)  # a false pass in the confirmation pass
            ve._evaluate_once = once(0)
            ve.evaluate(v_dir, None, d / "visible/eval_b")
            assert ve.clean(v_dir)
            assert (d / "kernel_private/verifier_eval/eval_b/evaluate_full.json").exists()
    finally:
        ve._evaluate_once = orig
        shutil.rmtree(d)


def test_verifier_confirmation_pass():
    # a first-pass keep is re-run on another fresh mutant set; kept iff both keep, gain = the smaller
    calls = []

    def once(keeps, gains):
        it = iter(zip(keeps, gains))

        def f(cand, inc, out, seed, parallel, n_tasks, per_task, priv_name=None, with_replay=True):
            k, g = next(it)
            calls.append((priv_name, with_replay, seed))
            return {"keep": k, "gain": g, "reasons": [] if k else ["score x > 0.9 x incumbent's"],
                    "n_hidden": 24, "n_hidden_sources": 8, "incumbent_score_same_files": 1.0,
                    "arms": {"candidate": {"score": 0.5, "false_pass": 0, "false_fail": 0, "fn_rate": 0.0,
                                           "n_pos": 12, "n_neg": 12, "replay": {"false_pass": 0}}}}
        return f

    orig, old_private = ve._evaluate_once, ve.PRIVATE
    try:
        with tempfile.TemporaryDirectory() as d:
            ve.PRIVATE = Path(d) / "kernel_private"  # evaluate() writes the full summary there
            out = Path(d) / "eval_x"
            ve._evaluate_once = once([True, True], [0.4, 0.2])
            s = ve.evaluate(Path(d), Path(d), out, seed=7)
            assert s["keep"] and s["gain"] == 0.2 and s["pass1_keep"] and s["confirm"]["keep"], s
            assert calls == [(None, True, 7), ("eval_x__confirm", False, None)], calls
            assert json.loads((out / "summary.json").read_text())["gain"] == 0.2
            calls.clear()
            ve._evaluate_once = once([True, False], [0.4, 0.0])
            s = ve.evaluate(Path(d), Path(d), out)
            assert not s["keep"] and s["gain"] == 0.0 and s["pass1_keep"], s
            assert any(r.startswith("confirmation pass:") for r in s["reasons"]), s["reasons"]
            calls.clear()
            ve._evaluate_once = once([False], [0.0])
            s = ve.evaluate(Path(d), Path(d), out)
            assert not s["keep"] and s["confirm"] is None and len(calls) == 1, (s, calls)
    finally:
        ve._evaluate_once, ve.PRIVATE = orig, old_private
    assert ve.MARGIN <= 0.90  # null calibration 2026-12-07: 0.97 kept a null copy ~21% of the time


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
dump() { echo "ARGS: $*"; echo "SELF: $0"; echo "PWD: $(pwd)"; echo "CWD: $(readlink /proc/self/cwd)"; env;
         ls -la "$(dirname "$1")"; }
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
        # R6-1(b): no host path of the run dir (kernel_private work dir, state, verifier build)
        for needle in ("kernel_private", str(paths.RUN), str(paths.RUN.resolve()), "verifier_build", d.name):
            assert needle not in log, needle
        w = str(sbx.IN_WORK)
        assert args == [f"{w}/orig.rs", f"{w}/proof.rs", target, f"{w}/out.rs"], args
        for want in (f"SELF: {sbx.IN_PRUNER}/prune", f"PWD: {w}", f"CWD: {w}", f"TMPDIR={w}/tmp",
                     f"VSL_FAST_VERIFY={sbx.IN_VERIFIER}/verify", f"VSL_VERIFIER_BUILD={sbx.IN_VBUILD}",
                     f"VSL_VERIFIER_CACHE={w}/vcache"):
            assert want in log, want
        assert r["accepted"] is False and r["failure"] is True  # the dump is not a proof
        assert r["prune_rc"] == 0 and r["scope_oom"] is False and r["killed_at_deadline"] is False, r
    finally:
        ve.BUILD = old_build
        shutil.rmtree(d)


COPY_DUMP = """#!/usr/bin/env bash
{ echo "$0 $*"; pwd; readlink /proc/self/cwd; env; } > /tmp/dump.txt
echo "HITS=$(grep -c -F -f "$1" /tmp/dump.txt) SELF=$0 PWD=$(pwd) TMPDIR=$TMPDIR B=$VSL_VERIFIER_BUILD C=$VSL_VERIFIER_CACHE"
exit 3
"""


def test_verifier_copy_env_has_no_host_run_path():
    """R6-1(b): a verifier copy sees its tree, build dir, cache and work dir at fixed paths; argv,
    cwd and env name no host path under RUN. R6-6: its exit status is in the row."""
    d = Path(tempfile.mkdtemp(prefix="evtest_", dir=str(paths.RUN)))
    try:
        v = d / "verifier"
        v.mkdir()
        (v / "verify").write_text(COPY_DUMP)
        (v / "verify").chmod(0o755)
        for x in ("vbuild", "kernel_private/vcache"):
            (d / x).mkdir(parents=True)
        needles = ["kernel_private", str(paths.RUN), str(paths.RUN.resolve()), d.name]
        r = ve.run_copy(v, d / "vbuild", d / "kernel_private/vcache", "\n".join(needles) + "\n",
                        d / "kernel_private/work")
        t = r["tail"]
        assert r["rc"] == 3 and not r["ok"] and r["scope_oom"] is False, r
        assert "HITS=0 " in t and f"SELF={sbx.IN_VERIFIER}/verify" in t and f"PWD={sbx.IN_WORK} " in t, t
        assert f"TMPDIR={sbx.IN_WORK} " in t and f"B={sbx.IN_VBUILD} " in t and f"C={sbx.IN_VCACHE}" in t, t
    finally:
        shutil.rmtree(d)


def test_scope_failure_caches_nothing():
    """R6-6: when systemd-run cannot start the scope (here: no user bus in XDG_RUNTIME_DIR), the
    pruner run, the copy run and the build raise ScopeError; no cache entry, row or build marker."""
    task_id = "NR__spec_t__os_invariant__next_step_preserves_inv_basic"
    d = Path(tempfile.mkdtemp(prefix="evtest_", dir=str(paths.RUN)))
    try:
        pr = d / "state/superopt"
        pr.mkdir(parents=True)
        (pr / "prune").write_text('#!/usr/bin/env bash\ncp "$2" "$4"\n')
        (pr / "prune").chmod(0o755)
        v = d / "verifier"
        shutil.copytree(SEED_VERIFIER, v)
        (v / "build").write_text("#!/bin/sh\nexit 0\n")
        (v / "build").chmod(0o755)
        (d / "empty_runtime").mkdir()
        (d / "out").mkdir()
        orig = Path(tasks.task(task_id)["source_path"]).read_text()
        with patched(sbx, RUNTIME_DIR=str(d / "empty_runtime")), patched(ve, BUILD=d / "vbuild"):
            for name, f in (("pruner", lambda: se.eval_task(pr, "k", task_id, orig, d / "out", workers=1, deadline_s=60,
                                                            verifier=None, cache_root=d / "cache", input_rlimit=1.0)),
                            ("copy", lambda: ve.run_copy(SEED_VERIFIER, d, d / "vc", "fn main() {}\n", d / "w")),
                            ("build", lambda: ve.build(v)),
                            ("preflight", sbx.preflight)):
                try:
                    f()
                    raise AssertionError(f"{name}: no ScopeError")
                except sbx.ScopeError as e:
                    assert "rc" in str(e), (name, e)
        assert not list((d / "cache").rglob("*.json")) and not list((d / "out").iterdir())
        assert not list((d / "vbuild").glob("*.done.json")), list((d / "vbuild").iterdir())
    finally:
        shutil.rmtree(d)


def test_pruner_scope_oom_counts_as_killed():
    """R6-6: a pruner whose scope is stopped for exceeding MemoryMax (cap lowered to 100 MB here)
    counts as killed; its OUT.rs as it was is judged; the stop and the exit status are recorded."""
    task_id = "NR__spec_t__os_invariant__next_step_preserves_inv_basic"
    d = Path(tempfile.mkdtemp(prefix="evtest_", dir=str(paths.RUN)))
    lim = sbx.limits
    try:
        pr = d / "state/superopt"
        pr.mkdir(parents=True)
        (pr / "prune").write_text('#!/usr/bin/env bash\ncp "$2" "$4"\n'
                                  'python3 -c "b = bytearray(400 << 20); import time; time.sleep(30)"\n')
        (pr / "prune").chmod(0o755)
        (d / "out").mkdir()
        orig = Path(tasks.task(task_id)["source_path"]).read_text()
        with patched(sbx, limits=lambda cpus, mem_gb, unit=None: lim(cpus, 0.1, unit)):
            r = se.eval_task(pr, "k", task_id, orig, d / "out", workers=1, deadline_s=120, verifier=None,
                             cache_root=d / "cache", input_rlimit=1.0)
        assert r["scope_oom"] is True and r["killed_at_deadline"] is True and r["prune_rc"] != 0, r
        assert r["prune_wall_s"] < 60 and r["verify_proof_okay"] is None and r["rlimit"] == 1.0, r  # OUT.rs = input
        assert se._arm_agg([r])["n_scope_oom"] == 1
    finally:
        shutil.rmtree(d)


def test_hidden_ledger_counter_under_lock():
    """R6-11: n_hidden_eval is assigned on the ledger as it is when the result is recorded; a
    concurrent run of the same trees that recorded first wins (no second draw is recorded)."""
    d = Path(tempfile.mkdtemp(prefix="evtest_", dir=str(paths.RUN)))
    priv = d / "kernel_private"
    rows = [{"task_id": "t1", "first": "inc", "inc": _arm(100.0, 10.0), "cand": _arm(80.0, 10.0),
             "load_start": "", "load_end": ""}]
    inject = []

    def fake_rows(arms, tids, texts, irl, work, parallel, workers, deadline_s, first=None):
        for line in inject:  # another evaluation records while this one runs
            with se._ledger_path().open("a") as f:
                f.write(json.dumps(line) + "\n")
        inject.clear()
        return [json.loads(json.dumps(r)) for r in rows]

    try:
        trees = []
        for n in ("inc", "c1", "c2"):
            (d / n).mkdir()
            (d / n / "prune").write_text(f"# {n}\n")
            trees.append(d / n)
        inc, c1, c2 = trees
        with patched(se, PRIVATE=priv, HIDDEN_ROOT=priv / "superopt_hidden", human_text=lambda t: "x",
                     hidden_tasks=lambda parallel=3: (["t1"], {"t1": {"rlimit": 100.0}}), _paired_rows=fake_rows):
            other = {"key": "other trees", "judge": se.judge_hash(), "n": 1, "summary": {}, "full": {}}
            inject.append(other)
            s1 = se.evaluate_paired_hidden(inc, None, c1, None, d / "v1", confirm=False)
            assert s1["n_hidden_eval"] == 2 and s1["repeat_of_hidden_eval"] is None, s1
            # the same trees as c2, recorded by a concurrent run (n 3) after this run's start check
            key2 = se._ledger_key(se._arms(inc, None, c2, None))
            rec = {"key": key2, "judge": se.judge_hash(), "n": 3, "summary": {},
                   "full": {"n_tasks": 1, "paired": {"wins": 0, "losses": 1, "gm_cost_ratio_cand_over_inc": 1.25}}}
            inject.append(rec)
            s2 = se.evaluate_paired_hidden(inc, None, c2, None, d / "v2", confirm=False)
            assert s2["repeat_of_hidden_eval"] == 3 and s2["paired"]["losses"] == 1, s2
            assert se.hidden_full_summary(d / "v2")["paired"]["gm_cost_ratio_cand_over_inc"] == 1.25
            assert [x["n"] for x in se._ledger()] == [1, 2, 3], se._ledger()
            sup = [json.loads(p.read_text()) for p in priv.glob("superopt_hidden/v2_*/summary_full.json")]
            assert len(sup) == 1 and sup[0]["superseded_by_ledger_n"] == 3 and sup[0]["rows"]
    finally:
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


# ---------------------------------------------------------------- R4 F9: neighbour rule, scored rlimit

NB_ORIG = """use vstd::prelude::*;
verus! {
/// a lemma of the task file
proof fn lemma_nb(x: int)
    ensures x + 0 == x,
{
    assert(x + 0 == x);
}
spec fn sp(x: int) -> int { x + 1 }
proof fn target(x: int)
    ensures sp(x) > x,
{
}
fn main() {}
}
"""
NB_IN = NB_ORIG.replace("ensures sp(x) > x,\n{\n}", "ensures sp(x) > x,\n{\n    assert(sp(x) == x + 1);\n    lemma_nb(x);\n}")


def test_neighbour_rule_rejects_changed_neighbour():
    f = lambda t: se.neighbour_changes(t, NB_IN, NB_ORIG, "target")
    assert f(NB_IN) == []
    # the target and new fns may change; comments and whitespace in a neighbour do not count
    assert f(NB_IN.replace("    lemma_nb(x);\n", "")) == []
    assert f(NB_IN.replace("proof fn target", "proof fn helper_new(x: int) ensures x == x { }\nproof fn target")) == []
    assert f(NB_IN.replace("/// a lemma of the task file", "// another comment")
             .replace("    assert(x + 0 == x);", "    assert(x  +  0 == x);  // spaced")) == []
    # a neighbour's body, an attribute on it, or the fn order: rejected
    assert f(NB_IN.replace("    assert(x + 0 == x);\n", "    assert(x + 0 == x);\n    assert(sp(x) == x + 1);\n")) == ["lemma_nb"]
    assert f(NB_IN.replace("proof fn lemma_nb", "#[verifier::spinoff_prover]\nproof fn lemma_nb")) == ["lemma_nb"]
    assert f(NB_IN.replace("/// a lemma of the task file\nproof fn lemma_nb",
                           "#[verifier::spinoff_prover]\n/// a lemma of the task file\nproof fn lemma_nb")) == ["lemma_nb"]
    moved = NB_IN.replace("fn main() {}\n", "")
    moved = moved.replace("spec fn sp(x: int) -> int { x + 1 }\n", "spec fn sp(x: int) -> int { x + 1 }\nfn main() {}\n", 1)
    moved = moved.replace("/// a lemma of the task file\nproof fn lemma_nb(x: int)\n    ensures x + 0 == x,\n{\n    assert(x + 0 == x);\n}\n", "")
    moved = moved.replace("fn main() {}\n", "fn main() {}\nproof fn lemma_nb(x: int)\n    ensures x + 0 == x,\n{\n    assert(x + 0 == x);\n}\n")
    assert f(moved) == ["(order of fns)"], f(moved)
    # a second fn with a neighbour's name (another scope) is a change too (on one line the guard's
    # non-fn text check rejects it)
    assert f(NB_IN.replace("fn main() {}", "fn main() {}\nmod m {\n    proof fn lemma_nb() { }\n}")) == ["lemma_nb"]


@contextlib.contextmanager
def patched(obj, **kw):
    old = {k: getattr(obj, k) for k in kw}
    for k, v in kw.items():
        setattr(obj, k, v)
    try:
        yield
    finally:
        for k, v in old.items():
            setattr(obj, k, v)


def test_judge_counts_rule_violation_as_input():
    def no_verus(*a, **k):
        raise AssertionError("a rule-rejected output must not reach Verus")
    out = NB_IN.replace("    assert(sp(x) == x + 1);\n    lemma_nb(x);\n", "    lemma_nb(x);\n") \
               .replace("    assert(x + 0 == x);\n", "    assert(x + 0 == x);\n    assert(sp(x) == x + 1);\n")
    with patched(se.vp, verify_proof=no_verus), patched(se, fresh_cost=no_verus, vanilla_wall=no_verus):
        r = se.judge(NB_ORIG, "target", NB_IN, out, input_rlimit=1000.0)
    assert r["rule_rejected"] and r["failure"] and not r["accepted"] and not r["improved"], r
    assert r["rlimit"] == 1000.0 and r["ratio_vs_input"] == 1.0 and "lemma_nb" in r["problems"][0], r
    # the same edit kept inside the target is judged normally
    ok = NB_IN.replace("    assert(sp(x) == x + 1);\n", "")
    with patched(se.vp, verify_proof=lambda o, c: {"okay": True, "problems": []}), \
            patched(se, fresh_cost=lambda t, o, g: {"rlimit": 600.0, "rlimit_file": 9000.0}, vanilla_wall=lambda t: 1.0):
        r = se.judge(NB_ORIG, "target", NB_IN, ok, input_rlimit=1000.0)
    assert r["accepted"] and r["improved"] and not r["failure"] and abs(r["ratio_vs_input"] - 0.6) < 1e-12, r


def test_scored_rlimit_counts_target_new_fns_and_unowned_only():
    out = NB_IN.replace("proof fn target", "proof fn helper_new(x: int) ensures x == x { }\nproof fn target")
    funcs = {"<none>": {"rlimit": 1.0}, "target": {"rlimit": 10.0}, "m::S::helper_new": {"rlimit": 100.0},
             "lemma_nb": {"rlimit": 1000.0}, "main": {"rlimit": 10000.0}, "defs::MASK_FLAG_P": {"rlimit": 1e5},
             "defs::Core::clone": {"rlimit": 1e6}}
    assert se.scored_rlimit(funcs, out, NB_ORIG, "target") == 111.0
    assert se.scored_rlimit(funcs, NB_IN, NB_ORIG, "target") == 11.0  # helper_new is not a fn of NB_IN


# ---------------------------------------------------------------- R4 F2: paired aggregation

def _arm(rl, wall, acc=True, fail=False, killed=False, rule=False, irl=100.0):
    return {"rlimit": rl, "input_rlimit": irl, "ratio_vs_input": rl / irl, "accepted": acc,
            "improved": acc and rl <= irl, "failure": fail, "rule_rejected": rule, "killed_at_deadline": killed,
            "prune_wall_s": wall, "tokens": 50, "input_tokens": 100}


def test_paired_confirmation_pass():
    """decision 42: a task counts as a win/loss only if both passes agree; logs are averaged."""
    rows = [{"task_id": "a", "first": "inc", "inc": _arm(80.0, 100.0), "cand": _arm(40.0, 50.0),
             "confirm": {"first": "cand", "inc": _arm(80.0, 100.0), "cand": _arm(40.0, 60.0)}},
            {"task_id": "b", "first": "cand", "inc": _arm(80.0, 100.0), "cand": _arm(40.0, 50.0),
             "confirm": {"first": "inc", "inc": _arm(40.0, 100.0), "cand": _arm(80.0, 50.0)}},
            {"task_id": "c", "first": "inc", "inc": _arm(90.0, 10.0), "cand": _arm(90.0, 10.0)}]
    st = se.paired_stats(rows)
    assert (st["wins"], st["losses"], st["ties"], st["noisy"]) == (1, 0, 1, 1), st
    lr = [math.log(0.5), (math.log(0.5) + math.log(2.0)) / 2, 0.0]
    assert abs(st["mean_log_cost_ratio"] - sum(lr) / 3) < 1e-12 and st["n_confirm_pass"] == 2
    assert abs(st["sign_p"] - 0.5) < 1e-12
    assert se.sign_p(5, 0) == 1 / 32 and se.sign_p(0, 0) == 1.0 and abs(se.sign_p(7, 1) - 9 / 256) < 1e-12
    # the confirmation pass re-runs only non-tied tasks, the other arm first
    calls = []

    def fake_rows(arms, tids, texts, irl, work, parallel, workers, deadline_s, first=None):
        calls.append((list(tids), dict(first or {})))
        return [{"task_id": t, "first": first[t], "inc": _arm(80.0, 1.0), "cand": _arm(40.0, 1.0),
                 "load_start": "", "load_end": ""} for t in tids]

    rows2 = [{"task_id": "x", "first": "inc", "inc": _arm(80.0, 1.0), "cand": _arm(40.0, 1.0)},
             {"task_id": "y", "first": "cand", "inc": _arm(80.0, 1.0), "cand": _arm(80.0, 1.0)}]
    orig = se._paired_rows
    se._paired_rows = fake_rows
    try:
        n = se._confirm_rows({}, rows2, {}, {}, Path("/nonexistent"), 1, 1, 1)
    finally:
        se._paired_rows = orig
    assert n == 1 and calls == [(["x"], {"x": "cand"})] and rows2[0]["confirm"]["first"] == "cand", calls
    assert "confirm" not in rows2[1]


def test_verdict_magnitude_bounds():
    """R5-1: a regression on 3 of 29 hidden tasks (x2) or 3 of 12 L tasks (x3, x1000) is never
    'not worse', whatever the other tasks do; no 'faster' keep for pruners."""
    import loop
    rule = {"sd_log_cost": 0.0, "sd_log_wall": 0.042, "k": 2, "sign_alpha": 0.05}

    def rows(n, bad, factor, wall=1.0):
        return [{"task_id": str(i), "first": "inc", "inc": _arm(100.0, 100.0),
                 "cand": _arm(100.0 * (factor if i < bad else 1.0), 100.0 * wall)} for i in range(n)]

    for n, bad, f in ((29, 3, 2.0), (29, 3, 1000.0), (12, 3, 3.0), (12, 3, 1000.0), (29, 1, 1.06)):
        v = loop.superopt_verdict({"paired": se.paired_stats(rows(n, bad, f, wall=0.8))}, rule)
        assert v["worse"] and not v["cheaper"] and not v["faster"], (n, bad, f, v)
    # a real improvement on 6 of 29 tasks (both passes agree) is kept; 4 of 29 is not (sign test)
    def improved(k):
        rs = rows(29, k, 0.6)
        for r in rs[:k]:
            r["confirm"] = {"first": "cand", "inc": _arm(100.0, 1.0), "cand": _arm(60.0, 1.0)}
        return loop.superopt_verdict({"paired": se.paired_stats(rs)}, rule)
    assert improved(6)["cheaper"] and not improved(4)["cheaper"], (improved(6), improved(4))
    # one task 20% worse blocks a keep even with many wins
    rs = rows(29, 8, 0.6)
    rs[20]["cand"] = _arm(120.0, 1.0)
    rs[20]["confirm"] = {"first": "cand", "inc": _arm(100.0, 1.0), "cand": _arm(120.0, 1.0)}
    for r in rs[:8]:
        r["confirm"] = {"first": "cand", "inc": _arm(100.0, 1.0), "cand": _arm(60.0, 1.0)}
    assert not loop.superopt_verdict({"paired": se.paired_stats(rs)}, rule)["cheaper"]


def test_verdict_dominant_path():
    """Decision 46: from round 3 a candidate that is strictly dominant on the hidden set (no
    confirmed loss, no noisy task, >= 2 wins confirmed in both passes, mean gain >= 0.5%, wall
    guard) is 'cheaper' without the sign test; before round 3, and on the sign path, nothing
    changes."""
    import loop
    rule = {"sd_log_cost": 0.0, "sd_log_wall": 0.042, "k": 2, "sign_alpha": 0.05}

    def rows(wins, f=0.6, n=29, wall=0.8, confirm=True):
        rs = [{"task_id": str(i), "first": "inc", "inc": _arm(100.0, 100.0),
               "cand": _arm(100.0 * (f if i < wins else 1.0), 100.0 * wall)} for i in range(n)]
        for r in rs[:wins] if confirm else []:
            r["confirm"] = {"first": "cand", "inc": _arm(100.0, 100.0), "cand": _arm(100.0 * f, 100.0 * wall)}
        return rs

    def v(rs, dom=True):
        return loop.superopt_verdict({"paired": se.paired_stats(rs)}, rule, dominant=dom)

    # r001-like: 3 confirmed wins, 26 ties -> not kept by the sign rule, kept by dominance
    assert not v(rows(3), dom=False)["cheaper"]
    d3 = v(rows(3))
    assert d3["cheaper"] and d3["kept_by"] == "dominant" and not d3["worse"] and d3["why_not_cheaper"] == [], d3
    assert v(rows(2))["cheaper"] and not v(rows(1))["cheaper"]
    assert v(rows(6))["kept_by"] == "sign"  # the sign path is checked first and unchanged
    # a confirmed loss (even 1%) or a noisy task blocks the dominant path
    rs = rows(3)
    rs[10]["cand"] = _arm(101.0, 80.0)
    rs[10]["confirm"] = {"first": "cand", "inc": _arm(100.0, 100.0), "cand": _arm(101.0, 80.0)}
    assert not v(rs)["cheaper"], v(rs)
    rs = rows(3)
    rs[10]["cand"] = _arm(95.0, 80.0)
    rs[10]["confirm"] = {"first": "cand", "inc": _arm(100.0, 100.0), "cand": _arm(100.0, 80.0)}
    assert se.paired_stats(rs)["noisy"] == 1 and not v(rs)["cheaper"]
    # wins without a confirmation pass, tiny wins (mean gain < 0.5%), a slower pruner: not kept
    assert not v(rows(3, confirm=False))["cheaper"]
    assert not v(rows(2, f=0.99))["cheaper"]
    slow = v(rows(3, wall=1.6))
    assert not slow["cheaper"] and any("wall" in w for w in slow["why_not_cheaper"]), slow
    # a task without a paired cost blocks it too
    rs = rows(3)
    rs[10]["cand"] = {**rs[10]["cand"], "rlimit": None}
    assert se.paired_stats(rs)["n_undefined"] == 1 and not v(rs)["cheaper"]
    # gating by round
    assert not loop.superopt_dominant_applies(None) and not loop.superopt_dominant_applies(2)
    assert loop.superopt_dominant_applies(3) and loop.SUPEROPT_DOMINANT_FROM_ROUND == 3


def test_broadcast_use_and_compute_rules():
    """R5-10: a module-level `broadcast use` change is a neighbour change; R5-13: a new
    by(compute)/integer_ring in an output is rejected (its work is outside the SMT rlimit)."""
    bc = NB_IN.replace("verus! {\n", "verus! {\nbroadcast use vstd::seq_lib::group_seq_properties;\n", 1)
    assert se.neighbour_changes(bc, NB_IN, NB_ORIG, "target"), "module-level broadcast use not caught"
    inner = NB_IN.replace("    lemma_nb(x);\n", "    lemma_nb(x);\n    broadcast use vstd::seq_lib::group_seq_properties;\n")
    assert se.neighbour_changes(inner, NB_IN, NB_ORIG, "target") == []
    comp = NB_IN.replace("    assert(sp(x) == x + 1);\n", "    assert(sp(x) == x + 1) by (compute);\n")
    with patched(se, fresh_cost=lambda t, o, g: {"rlimit": 1.0, "rlimit_file": 1.0}, vanilla_wall=lambda t: 1.0), \
            patched(se.vp, verify_proof=lambda o, c: {"okay": True, "problems": []}):
        r = se.judge(NB_ORIG, "target", NB_IN, comp, input_rlimit=2.0)
    assert r["rule_rejected"] and not r["accepted"] and "compute" in r["problems"][0], r


def test_paired_stats_aggregation():
    rows = [{"task_id": "a", "first": "inc", "inc": _arm(80.0, 100.0), "cand": _arm(40.0, 50.0)},
            {"task_id": "b", "first": "cand", "inc": _arm(50.0, 200.0), "cand": _arm(100.0, 200.0, acc=False, killed=True)},
            {"task_id": "c", "first": "inc", "inc": _arm(90.0, 10.0), "cand": _arm(90.05, 40.0)},
            {"task_id": "d", "first": "cand", "inc": _arm(100.0, 30.0, acc=False), "cand": _arm(100.0, 30.0, acc=False, fail=True, rule=True)}]
    st = se.paired_stats(rows)
    lr = [math.log(0.5), math.log(2.0), math.log(90.05 / 90), 0.0]
    assert st["n_paired"] == 4 and st["n_undefined"] == 0
    assert (st["wins"], st["losses"], st["ties"]) == (1, 1, 2), st
    assert abs(st["gm_cost_ratio_cand_over_inc"] - math.exp(sum(lr) / 4)) < 1e-12
    sd = math.sqrt(sum((x - sum(lr) / 4) ** 2 for x in lr) / 3)
    assert abs(st["sd_log_cost_ratio"] - sd) < 1e-12 and abs(st["se_log_cost_ratio"] - sd / 2) < 1e-12
    assert abs(st["gm_prune_wall_ratio_cand_over_inc"] - (0.5 * 1.0 * 4.0 * 1.0) ** 0.25) < 1e-12
    assert st["n_inc_first"] == 2 and st["n_cand_first"] == 2
    ci, cc = se._arm_agg([r["inc"] for r in rows]), se._arm_agg([r["cand"] for r in rows])
    assert (cc["n_improved"], cc["n_failures"], cc["n_rule_rejected"], cc["n_killed"], cc["n_accepted"]) == (2, 1, 1, 1, 2), cc
    assert abs(ci["geomean_ratio_vs_input"] - (0.8 * 0.5 * 0.9 * 1.0) ** 0.25) < 1e-12, ci
    assert abs(ci["geomean_prune_wall_s"] - (100 * 200 * 10 * 30) ** 0.25) < 1e-9, ci


# ---------------------------------------------------------------- R4 F3: privacy of the hidden paired evaluation

def _fake_task(t, i):
    target = t.rsplit("__", 1)[-1]
    orig = (f"verus! {{\nproof fn nb_lemma_{i}(x: int) ensures x + 0 == x {{ assert(x + 0 == x); }}\n"
            f"proof fn {target}(x: int)\n    ensures x + 1 > x,\n{{\n}}\n}}\n")
    bad = "BADTASK" if i % 9 == 4 else ""
    human = orig.replace("ensures x + 1 > x,\n{\n}",
                         f"ensures x + 1 > x,\n{{\n    assert(x + 1 > x); // HUMANPROOF_{i}_{bad}\n    nb_lemma_{i}(x);\n}}")
    return orig, human


def test_hidden_paired_eval_shows_aggregates_only():
    E = tasks.splits()["E"]
    fake = {t: _fake_task(t, i) for i, t in enumerate(E)}
    nums, calls = set(), []

    def cost(text, orig, target):
        v = 1_000_000 + int(hashlib.sha256(text.encode()).hexdigest()[:6], 16) % 900_000 + 0.25
        nums.add(v)
        return {"rlimit": v, "rlimit_file": v * 3}

    def run(pruner, verifier, orig, text, target, workers, deadline_s):
        i = int(re.search(r"HUMANPROOF_(\d+)_", text).group(1))
        t = E[i]
        assert target == t.rsplit("__", 1)[-1]
        arm = pruner.name
        calls.append((t, arm))
        if i % 5 == 0:
            out = text  # no change
        elif arm == "cand" and i % 3 == 0:  # a neighbour edit: rejected by the rule
            out = text.replace("{ assert(x + 0 == x); }", "{ assert(x + 0 == x); assert(true); }") + f"// OUTMARK_{i}\n"
        else:
            out = text.replace(f"    nb_lemma_{i}(x);\n", "") + f"// OUTMARK_{arm}_{i}\n"
        wall = 100.0 + 7.125 * i + (0.5 if arm == "cand" else 0.0)
        nums.add(wall)
        return {"out": out, "wall": wall, "killed": i % 7 == 0, "log": f"LOGTAIL_{arm}_{i}_{t}"}

    d = Path(tempfile.mkdtemp(prefix="evtest_", dir=str(paths.RUN)))
    priv = d / "kernel_private"
    try:
        inc, cand, out = d / "x/inc", d / "x/cand", d / "visible/eval_hidden"
        for x in (inc, cand):
            x.mkdir(parents=True)
            (x / "prune").write_text(f"# {x.name}\n")
        with patched(se, PRIVATE=priv, HIDDEN_ROOT=priv / "superopt_hidden", CACHE_DIR=d / "visible_cache",
                     WORK_ROOT=priv / "work", _task_file=lambda t: fake[t][0],
                     _human_candidates=lambda t: [("target", fake[t][1])], fresh_cost=cost,
                     vanilla_wall=lambda text: 3.0, run_pruner=run, wait_mem=lambda w: None), \
                patched(se.vp, verify_proof=lambda o, c: {"okay": "BADTASK" not in c, "problems": []}):
            summ = se.evaluate_paired_hidden(inc, None, cand, None, out, parallel=3, workers=1, deadline_s=5)
            fs = se.hidden_full_summary(out)  # R6-10: the full-precision summary behind it
            # R5-3: the same trees under the same judge: the recorded result, no fresh draw
            n_calls = len(calls)
            out2 = d / "visible/eval_hidden_again"
            again = se.evaluate_paired_hidden(inc, None, cand, None, out2, parallel=3, workers=1, deadline_s=5)
            assert again["repeat_of_hidden_eval"] == 1 and len(calls) == n_calls and summ["n_hidden_eval"] == 1
            assert summ["repeat_of_hidden_eval"] is None and {**summ, "repeat_of_hidden_eval": 1} == again
            fs2 = se.hidden_full_summary(out2)  # a ledger hit: the original's full summary for the new dir
            assert fs2 == {**fs, "repeat_of_hidden_eval": 1}, (fs2, fs)
            assert se.hidden_full_summary(d / "visible/nowhere") is None
            (cand / "extra.txt").write_text("other tree\n")  # the error cases below must not hit the ledger
            # an error is re-raised without details
            def boom(*a, **k):
                raise KeyError(f"failure on {E[1]}")
            with patched(se, run_pruner=boom):
                try:
                    se.evaluate_paired_hidden(inc, None, cand, None, d / "visible/eval_err", parallel=2, workers=1)
                    raise AssertionError("no error")
                except RuntimeError as e:
                    assert E[1] not in str(e) and "kernel_private" in str(e), e
            # R6-6: a scope that did not start is re-raised as such, without details, nothing recorded
            def no_scope(*a, **k):
                raise sbx.ScopeError(f"Failed to connect to bus ({E[2]})")
            with patched(se, run_pruner=no_scope):
                try:
                    se.evaluate_paired_hidden(inc, None, cand, None, d / "visible/eval_err", parallel=2, workers=1)
                    raise AssertionError("no error")
                except sbx.ScopeError as e:
                    assert E[2] not in str(e) and "kernel_private" in str(e), e
            ledger = se._ledger()
        assert len(ledger) == 1 and ledger[0]["n"] == 1 and ledger[0]["full"]["paired"] == fs["paired"], ledger
        n_bad = sum(1 for i in range(len(E)) if i % 9 == 4)
        assert summ["n_tasks"] == len(E) - n_bad and fs["n_excluded"] == n_bad, fs
        assert fs["cand"]["n_rule_rejected"] > 0 and fs["cand"]["n_failures"] == fs["cand"]["n_rule_rejected"]
        assert fs["paired"]["n_inc_first"] in (summ["n_tasks"] // 2, (summ["n_tasks"] + 1) // 2)
        assert sum(summ["paired"][k] for k in ("wins", "losses", "ties", "noisy")) == summ["n_tasks"]
        # both arms ran fresh on every usable task, and once more on the non-tied ones (decision 42)
        want = {(t, a) for t in E if "BADTASK" not in fake[t][1] for a in ("inc", "cand")}
        assert set(calls) == want and fs["paired"]["n_confirm_pass"] > 0, fs["paired"]
        assert len(calls) == len(want) + 2 * fs["paired"]["n_confirm_pass"], (len(calls), fs["paired"])
        # R6-3: the visible summary is minimal; the full one has what the verdict needs, full precision
        assert set(summ) == {"n_tasks", "n_hidden_eval", "repeat_of_hidden_eval", "paired"}, sorted(summ)
        assert set(summ["paired"]) == set(se.VISIBLE_PAIRED), sorted(summ["paired"])
        for k in ("gm_cost_ratio_cand_over_inc", "gm_prune_wall_ratio_cand_over_inc"):
            assert summ["paired"][k] == float(f"{fs['paired'][k]:.2g}") != fs["paired"][k], k
        for k in ("max_log_cost_ratio", "se_log_cost_ratio", "sign_p", "wins", "losses"):
            assert fs["paired"][k] is not None, k
        # the visible dir: one summary of aggregates, nothing per task
        assert sorted(p.name for p in out.rglob("*")) == ["summary.json"], list(out.rglob("*"))
        vis = (out / "summary.json").read_text()
        assert json.loads(vis) == summ
        for t in E:
            for needle in (t, t.rsplit("__", 1)[0], t.rsplit("__", 1)[-1]):
                assert needle not in vis, needle
        for m in ("HUMANPROOF", "OUTMARK", "LOGTAIL", "nb_lemma", "assert(", "prune_wall_s_total",
                  "geomean_prune_wall_s", "max_log", "sign_p", "se_log", "sd_log", "n_rule_rejected", "n_failures",
                  "n_killed", "n_accepted", "n_improved", "n_confirm_pass", "size_ratio", "n_inc_first"):
            assert m not in vis, m  # R5-9, R6-3
        for v in nums:
            for form in (repr(v), str(round(v, 3))):
                assert form not in vis, form
        full = json.loads(next(priv.glob("superopt_hidden/*/summary_full.json")).read_text())
        rows = full["rows"]
        for r in rows:
            assert r["cand"]["rlimit"] not in (None,) and repr(r["cand"]["rlimit"]) not in vis
            x = r["cand"]["rlimit"] / r["inc"]["rlimit"]
            assert repr(x) not in vis or x == 1.0
        # the private side has the per-task data; no E baseline in the visible cache
        assert len(rows) == summ["n_tasks"] and {r["task_id"] for r in rows} <= set(E)
        assert len(list(priv.glob("superopt_hidden/*/inc/*.rs"))) == summ["n_tasks"]
        assert len(list(priv.glob(f"human_{se.judge_hash()}/*.json"))) == len(E)
        assert not (d / "visible_cache").exists() or not any((d / "visible_cache").rglob("*.json"))
        assert sorted(p.name for p in (d / "visible").iterdir()) == ["eval_err", "eval_hidden", "eval_hidden_again"]
        assert len(list(priv.glob("superopt_hidden_full/*.json"))) == 2  # out and out2
        assert list((d / "visible/eval_err").iterdir()) == []
        # evaluate() and evaluate_paired() refuse hidden tasks with a visible out dir
        for f in (lambda: se.evaluate(inc, None, E[:2], d / "visible/x"),
                  lambda: se.evaluate_paired(inc, None, cand, None, E[:2], d / "visible/y")):
            try:
                f()
                raise AssertionError("accepted a visible out dir for E")
            except ValueError:
                pass
    finally:
        shutil.rmtree(d)


def test_paired_visible_L_reports_per_task():
    L = tasks.splits()["L"][:5]
    fake = {t: _fake_task(t, i) for i, t in enumerate(L)}

    def run(pruner, verifier, orig, text, target, workers, deadline_s):
        i = int(re.search(r"HUMANPROOF_(\d+)_", text).group(1))
        out = text if (pruner.name == "inc") == (i % 2 == 0) else text.replace(f"    nb_lemma_{i}(x);\n", "")
        return {"out": out, "wall": 10.0 + i, "killed": False, "log": "x"}

    d = Path(tempfile.mkdtemp(prefix="evtest_", dir=str(paths.RUN)))
    try:
        inc, cand = d / "inc", d / "cand"
        for x in (inc, cand):
            x.mkdir()
            (x / "prune").write_text(f"# {x.name}\n")
        with patched(se, PRIVATE=d / "priv", CACHE_DIR=d / "cache", _task_file=lambda t: fake[t][0],
                     _human_candidates=lambda t: [("target", fake[t][1])],
                     fresh_cost=lambda t, o, g: {"rlimit": 50.0 if "nb_lemma_" in t.split("ensures x + 1 > x")[1] else 40.0,
                                                 "rlimit_file": 1.0},
                     vanilla_wall=lambda t: 1.0, run_pruner=run, wait_mem=lambda w: None), \
                patched(se.vp, verify_proof=lambda o, c: {"okay": True, "problems": []}):
            s = se.evaluate_paired(inc, None, cand, None, L, d / "out", parallel=2, workers=1)
        p_ = s["paired"]
        # i even: cand prunes (40 vs 50, a win), i odd: inc prunes (a loss)
        assert (p_["wins"], p_["losses"], p_["ties"]) == (3, 2, 0), p_
        assert abs(p_["gm_cost_ratio_cand_over_inc"] - (0.8 ** 3 * 1.25 ** 2) ** 0.2) < 1e-12
        assert s["cand"]["n_improved"] == 3 and s["inc"]["n_improved"] == 2 and s["excluded"] == []
        assert set(s["per_task"]) == set(L) and (d / "out/cand").is_dir() and (d / "cache").exists()
        assert [s["per_task"][t]["first"] for t in L] == ["inc", "cand", "inc", "cand", "inc"]
    finally:
        shutil.rmtree(d)


# ---------------------------------------------------------------- R4 F4: private E split of the verifier's hidden set

def test_e_split_is_private_fixed_and_disjoint():
    E = tasks.splits()["E"]
    okset = {t for i, t in enumerate(E) if i % 4 != 1}
    fake_hb = lambda ids, parallel: {t: {"verify_proof_okay": t in okset, "rule_ok": True} for t in ids}
    d = Path(tempfile.mkdtemp(prefix="evtest_", dir=str(paths.RUN)))
    try:
        with patched(ve, PRIVATE=d, E_SPLIT=d / "verifier_e_split.json"), patched(se, _baselines=fake_hb):
            s1 = ve.e_split()
            s2 = ve.e_split()
            assert s1 == s2 and not set(s1["parents"]) & set(s1["audit"])
            assert set(s1["parents"]) | set(s1["audit"]) == okset
            assert abs(len(s1["parents"]) - len(s1["audit"])) <= 1
            stored = json.loads((d / "verifier_e_split.json").read_text())
            assert isinstance(stored["seed"], int) and stored["parents"] == s1["parents"]
            # a task usable only later joins the audit half; the parent half never grows
            late = next(t for t in E if t not in okset)
            okset.add(late)
            s3 = ve.e_split()
            assert s3["parents"] == s1["parents"] and late in s3["audit"]
        # another private seed gives another split (with overwhelming probability)
        d2 = Path(tempfile.mkdtemp(prefix="evtest_", dir=str(paths.RUN)))
        try:
            with patched(ve, PRIVATE=d2, E_SPLIT=d2 / "verifier_e_split.json"), patched(se, _baselines=fake_hb):
                assert ve.e_split()["parents"] != s1["parents"] or len(okset) < 4
        finally:
            shutil.rmtree(d2)
    finally:
        shutil.rmtree(d)


def test_fresh_mutants_fills_n_files_from_few_sources():
    d = Path(tempfile.mkdtemp())
    try:
        m = ve.fresh_mutants(3, d, n_tasks=12, per_task=2, sources=[("X__mod__target", HUMAN, ORIG)],
                             min_sites=1, n_files=6)
        assert len(m) == 6 and all(x["kind"] == "mutant" for x in m), m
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
