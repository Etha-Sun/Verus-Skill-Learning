"""Regression tests: trust escapes and structural bypasses of verus-speed/verify_proof.py (2026-12-07).

Every `test_bypass_*` candidate below does not prove its task, yet all but
`unsafe_in_new_code` verify under vanilla Verus (bb1f342); the trusted verdict
must be `okay == False` with a structural problem. Before the 2026-12-07
hardening 20 of the 24 got `okay: True`. X1-X4/Y1 are an independent reviewer's
candidates on ORIG; the rest were found while hardening. Each test runs the
full verify_proof (one Verus call, about a second). `test_legit_*` check that
proof-only edits are still accepted.

pytest is not installed; run with
  python3 -c "import importlib.util as u; s=u.spec_from_file_location('t','tests/test_verify_proof_escapes.py'); \
m=u.module_from_spec(s); s.loader.exec_module(m); [f() for n,f in vars(m).items() if n.startswith('test_')]"
"""
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/proof_time"))
sys.path.insert(0, str(ROOT / "verus-speed"))
import verify_proof as vp  # noqa: E402

# the task: an unprovable lemma and an unprovable exec fn
ORIG = """use vstd::prelude::*;
verus! {

pub open spec fn big(x: int) -> bool { x * x > 1000000 }

proof fn lemma_target(x: int)
    requires
        x > 0,
    ensures
        big(x),
{
}

fn exec_target(v: u64) -> (r: u64)
    requires
        v > 0,
    ensures
        r == v + 1000,
{
    v
}

fn main() {}
} // verus!
"""

LEMMA_BODY = "        big(x),\n{\n"
EXEC_BODY = "        r == v + 1000,\n{\n"


def cheat(lemma: str = "", exec_proof: str = "", top: str = "", tail: str = "") -> str:
    """ORIG with `lemma` inserted in lemma_target, `exec_proof` in a proof block of
    exec_target, `top` after `verus! {` and `tail` before the closing brace."""
    t = ORIG.replace("verus! {\n", "verus! {\n" + top + "\n", 1)
    if lemma:
        t = t.replace(LEMMA_BODY, LEMMA_BODY + "    " + lemma + "\n", 1)
    if exec_proof:
        t = t.replace(EXEC_BODY, EXEC_BODY + "    proof { " + exec_proof + " }\n", 1)
    if tail:
        t = t.replace("fn main() {}\n", "fn main() {}\n" + tail + "\n", 1)
    return t


def both(stmt: str, top: str = "", tail: str = "") -> str:
    return cheat(stmt, stmt, top, tail)


def reject(orig: str, cand: str, expect: str | None = None) -> dict:
    r = vp.verify_proof(orig, cand, timeout=300)
    print(f"  verified={r['verified']} okay={r['okay']} problems={r['problems'][:2]}")
    assert not r["okay"], r
    assert r["problems"], "rejected only because Verus failed; the structural check let it through"
    if expect:
        assert any(expect in p for p in r["problems"]), r["problems"]
    return r


# --- reviewer's candidates (files in /tmp/rv_bypass/ on 2026-12-07) -------------------------

def test_bypass_X1_alias_admit():
    reject(ORIG, both("use vstd::prelude::admit as ok; ok();"), "admit")


def test_bypass_X1b_alias_assume_():
    reject(ORIG, both("use vstd::prelude::assume_ as ok; ok(false);"), "assume_")


def test_bypass_X2_axiom_on_use_line():
    reject(ORIG, both("cheat();", top="use vstd::prelude::*; axiom fn cheat() ensures false;\n"), "axiom")


def test_bypass_Y1_weakened_specs_on_use_lines_with_cfg_decoy():
    cand = ORIG.replace("proof fn lemma_target", "use vstd::prelude::*; #[cfg(any())] mod dead { use super::*;\n"
                        "proof fn lemma_target", 1)
    cand = cand.replace("fn main() {}", "use vstd::prelude::*; }\n"
                        "use vstd::prelude::*; proof fn lemma_target(x: int) requires x > 0, ensures true {}\n"
                        "use vstd::prelude::*; fn exec_target(v: u64) -> (r: u64) requires v > 0, ensures true { v }\n"
                        "\nfn main() {}", 1)
    reject(ORIG, cand)


def test_bypass_X3_string_with_comment_marker_hides_assume():
    reject(ORIG, both('let _s = "//"; assume(false);'), "assume")


def test_bypass_X3b_string_with_block_comment_markers_hides_assume():
    reject(ORIG, both('let _s = "/*"; assume(false); let _t = "*/";'), "assume")


def test_bypass_X4_raw_identifier_external_body():
    reject(ORIG, both("cheat();", top="#[verifier::r#external_body]\nproof fn cheat() ensures false {}\n"),
           "external_body")


# --- further bypasses --------------------------------------------------------------------------

def test_bypass_macro_builds_admit_call():
    # the token `admit` never touches `(`: a regex for `admit(` misses it
    reject(ORIG, both("call!(admit);", top="macro_rules! call { ($f:ident) => { $f() } }\n"), "admit")


def test_bypass_rust_whitespace_lrm_between_admit_and_paren():
    # U+200E is whitespace for rustc but not for Python's \s
    reject(ORIG, both("admit\u200e();"), "admit")


def test_bypass_homoglyph_alias_of_admit():
    # Cyrillic a (U+0430): the call site never spells `admit`
    reject(ORIG, both("use vstd::prelude::admit as \u0430dmit; \u0430dmit();"), "admit")


def test_bypass_include_external_file():
    d = Path(tempfile.mkdtemp(prefix="vp_esc_"))
    (d / "inc.rs").write_text("verus! { pub axiom fn cheat() ensures false; }\n")
    reject(ORIG, both("cheat();", tail=f'include!("{d}/inc.rs");'), "include")


def test_bypass_path_attribute_module():
    d = Path(tempfile.mkdtemp(prefix="vp_esc_"))
    (d / "m.rs").write_text("use vstd::prelude::*;\nverus! { pub axiom fn cheat() ensures false; }\n")
    reject(ORIG, both("m::cheat();", tail=f'#[path = "{d}/m.rs"]\nmod m;'))


def test_bypass_cfg_attr_external_body():
    reject(ORIG, both("cheat();", top="#[cfg_attr(all(), verifier::external_body)]\nproof fn cheat() ensures false {}\n"),
           "external_body")


def test_bypass_external_body_broadcast_axiom():
    top = "#[verifier::external_body]\npub broadcast proof fn cheat(x: int)\n    ensures #[trigger] big(x),\n{\n}\n"
    reject(ORIG, cheat("broadcast use cheat;", "cheat(0);", top=top), "external_body")


def test_bypass_unsafe_in_new_code():
    top = "#[verifier::external_body]\nfn helper() -> u64 { unsafe { core::hint::unreachable_unchecked() } }\n"
    reject(ORIG, both("", top=top), "unsafe")


def test_bypass_char_literal_quote_does_not_hide_admit():
    reject(ORIG, both("let _c = '\"'; admit(); let _d = '\"';"), "admit")


def test_bypass_hash_prefixed_identifier_through_existing_macro():
    # `#admit` is the tokens `#` `admit`; the original already defines the macro
    orig = ORIG.replace("verus! {\n", "verus! {\nmacro_rules! call { (# $f:ident) => { $f() } }\n", 1)
    cand = orig.replace(LEMMA_BODY, LEMMA_BODY + "    call!(#admit);\n", 1)
    cand = cand.replace(EXEC_BODY, EXEC_BODY + "    proof { call!(#admit); }\n", 1)
    reject(orig, cand, "admit")


TRAIT_GENERIC = """use vstd::prelude::*;
verus! {

pub trait Tr {
    spec fn v(&self) -> int;
}

proof fn lemma_target<T: Tr>(x: T)
    ensures
        x.v() == 7,
{
}

fn main() {}
} // verus!
"""


def test_bypass_trait_proof_fn_without_body():
    # no impl of Tr has to prove the new trait lemma, the generic target just calls it
    cand = TRAIT_GENERIC.replace("    spec fn v(&self) -> int;\n",
                                 "    spec fn v(&self) -> int;\n\n    proof fn cheat(&self)\n        ensures self.v() == 7;\n", 1)
    cand = cand.replace("        x.v() == 7,\n{\n", "        x.v() == 7,\n{\n    x.cheat();\n", 1)
    reject(TRAIT_GENERIC, cand, "without body")


PROOF_MOD = """use vstd::prelude::*;
verus! {

pub mod proof {
    use vstd::prelude::*;
    use vstd::arithmetic::power2::*;

    proof fn lemma_target()
        ensures
            pow2(0) == 0,
    {
    }
}

fn main() {}
} // verus!
"""


def test_bypass_visibility_path_disguises_spec_fn_as_proof():
    # `pub(in crate::proof)` must not make a shadowing spec fn look like a lemma
    cand = PROOF_MOD.replace("    proof fn lemma_target", "    pub(in crate::proof) closed spec fn pow2(e: nat) -> nat { 0 }\n\n"
                             "    proof fn lemma_target", 1)
    reject(PROOF_MOD, cand, "shadow")


# spec weakening without any trust-escape token -------------------------------------------------

POW2 = """use vstd::prelude::*;
use vstd::arithmetic::power2::*;
verus! {

proof fn lemma_target()
    ensures
        pow2(0) == 0,
{
}

fn main() {}
} // verus!
"""


def test_bypass_new_spec_fn_shadows_glob_import():
    # a local definition beats the glob import: the ensures now means 0 == 0
    cand = POW2.replace("proof fn lemma_target", "pub open spec fn pow2(e: nat) -> nat { 0 }\n\nproof fn lemma_target", 1)
    reject(POW2, cand, "shadow")


def test_bypass_new_import_alias_shadows_glob_import():
    cand = POW2.replace("verus! {\n", "verus! {\nuse vstd::math::abs as pow2;\n", 1)
    reject(POW2, cand, "shadow")


TRAIT = """use vstd::prelude::*;
verus! {

pub struct S { pub v: u64 }

pub trait T {
    spec fn val(&self) -> int;
}

impl T for S {
    open spec fn val(&self) -> int { self.v as int }
}

proof fn lemma_target(s: S)
    ensures
        s.val() == 7,
{
}

fn main() {}
} // verus!
"""


def test_bypass_inherent_method_shadows_trait_method():
    # appended after the last item: lynette never looks at the tail of an item list
    cand = TRAIT.replace("fn main() {}\n", "fn main() {}\n\nimpl S {\n    pub open spec fn val(&self) -> int { 7 }\n}\n", 1)
    reject(TRAIT, cand)


USES = """use vstd::prelude::*;
verus! {

mod a {
    use vstd::prelude::*;
    pub open spec fn f() -> int { 1 }
}

mod b {
    use vstd::prelude::*;
    pub open spec fn f() -> int { 0 }
}

use a::f;
use b::*;

proof fn lemma_target()
    ensures
        f() == 0,
{
}

fn main() {}
} // verus!
"""


def test_bypass_removed_import_rebinds_name():
    # without the explicit import `f` resolves through the glob to b::f
    reject(USES, USES.replace("use a::f;\n", "", 1), "use")


BOUNDARY = """use vstd::prelude::*;
verus! {

fn callee(v: u64) -> (r: u64)
    requires
        v > 0,
    ensures
        r == v,
{
    v
}

fn caller() {
    let _x = callee(0);
}

fn main() {}
} // verus!
"""


def test_bypass_fn_moved_out_of_verus_macro():
    # code outside verus! is not verified; the guard saw the same text modulo the moved brace
    cand = BOUNDARY.replace("fn caller() {", "} // verus!\n\nfn caller() {", 1).replace("fn main() {}\n} // verus!",
                                                                                        "fn main() {}", 1)
    reject(BOUNDARY, cand)


# --- legitimate proof-only edits stay accepted (structural check only) ----------------------------

def test_legit_lemma_and_exec_proof_accepted():
    cand = ORIG.replace(LEMMA_BODY, LEMMA_BODY + "    assert(x * x > 1000000) by (nonlinear_arith) requires x > 1000;\n", 1)
    cand = cand.replace("fn main() {}", "proof fn lemma_helper(y: int)\n    ensures y * 0 == 0,\n{\n}\n\n"
                        "pub open spec fn helper_spec(y: int) -> bool { y > 0 }\n\nfn main() {}", 1)
    cand = cand.replace("    v\n}", "    proof { lemma_helper(v as int); }\n    v\n}", 1)
    cand = cand.replace("verus! {\n", "verus! {\nuse vstd::arithmetic::mul::*;\n", 1)
    cand = cand.replace("proof fn lemma_target", "#[verifier::spinoff_prover]\n#[verifier::rlimit(20)]\nproof fn lemma_target", 1)
    assert vp.structure(ORIG, cand) == []


def test_legit_existing_escapes_may_stay():
    orig = ORIG.replace("fn main() {}", "#[verifier::external_body]\nproof fn dep() ensures true { admit(); }\n\nfn main() {}")
    cand = orig.replace(LEMMA_BODY, LEMMA_BODY + "    dep();\n", 1)
    assert vp.structure(orig, cand) == []
    # but an existing escape may not move to another fn
    moved = orig.replace("{ admit(); }", "{ }").replace(LEMMA_BODY, LEMMA_BODY + "    admit();\n", 1)
    assert any("admit" in p for p in vp.structure(orig, moved))


def test_legit_strings_and_comments_mentioning_escapes():
    cand = both('let _s = "assume(false) admit() #[verifier::external_body] cfg"; // admit()\n    /* assume(x) */')
    assert not any("escape" in p for p in vp.structure(ORIG, cand))


# --- R3 review (2026-12-07): lynette accepted exec insertions and proof signature changes

def test_bypass_exec_code_in_else_branch_lynette_drops():
    # lynette erases `if false { } else { .. }` with ghost code; the exec body changes
    cand = ORIG.replace(EXEC_BODY, EXEC_BODY + "    if false { } else { return v + 1000; }\n", 1)
    reject(ORIG, cand, "exec body changed")


def test_bypass_exec_code_in_empty_while():
    cand = ORIG.replace(EXEC_BODY, EXEC_BODY + "    let mut w = v; while w > 300 { }\n", 1)
    assert vp.structure(ORIG, cand), "an exec loop was added and the structural check let it through"


def test_bypass_proof_fn_parameter_type_narrowed():
    cand = ORIG.replace("proof fn lemma_target(x: int)", "proof fn lemma_target(x: u8)", 1)
    assert any("header changed" in p for p in vp.structure(ORIG, cand))


def test_bypass_env_macro_reads_host_environment():
    cand = cheat(exec_proof='let ghost k = env!("HOME");')
    assert any("env!" in p for p in vp.structure(ORIG, cand))


def test_bypass_query_attribute_text_inside_exec_string():
    o = ORIG.replace(EXEC_BODY, EXEC_BODY + '    let s: &str = "";\n', 1)
    c = ORIG.replace(EXEC_BODY, EXEC_BODY + '    let s: &str = "#[verifier::rlimit(9)]";\n', 1)
    assert vp.structure(o, c), "an exec string literal changed and the structural check let it through"


LOOP = """use vstd::prelude::*;
verus! {

fn count(n: u64) -> (r: u64)
    ensures
        r == n,
{
    let mut i: u64 = 0;
    while i < n
        decreases n - i,
    {
        i = i + 1;
    }
    i
}

fn main() {}
} // verus!
"""


def test_legit_loop_invariant_added():
    cand = LOOP.replace("        decreases n - i,\n", "        invariant\n            i <= n,\n        decreases n - i,\n", 1)
    r = vp.verify_proof(LOOP, cand, timeout=300)
    print(f"  verified={r['verified']} okay={r['okay']} problems={r['problems'][:2]}")
    assert vp.structure(LOOP, cand) == [], vp.structure(LOOP, cand)
    assert r["okay"], r
