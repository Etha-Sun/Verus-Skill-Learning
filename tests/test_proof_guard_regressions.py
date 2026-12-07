"""Regression tests for scripts/proof_time/proof_guard.py (stage-0 harness fixes, 2026-12-07).

1. A `requires` clause containing `if .. { .. } else { .. }` (or `match`) must not
   be taken for the fn body (false rejection "non-fn text changed" of a correct proof).
2. A ghost statement containing a bracket inside a char/string literal must not
   make the statement scanner swallow the following exec code (bypass of the
   "exec body changed" check).
3. (hardening of the trusted verdict) `use` items are dropped from the non-fn text
   one by one, never as whole lines (code after `use ..;` on the same line was
   invisible); a fn moved to another verus!/mod/impl block is rejected; trust
   escapes are found on lexed tokens (strings, raw identifiers, aliases).
4. Legitimate tuning the human proofs use is accepted: adding/removing/changing
   `#[verifier::spinoff_prover]` and `#[verifier::rlimit(..)]` (either spelling),
   and new `spec fn` helpers whose name the original never mentions.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/proof_time"))
from proof_guard import check, items, strip_comments  # noqa: E402

REQ_IF = '''use vstd::prelude::*;
verus! {
pub open spec fn p(x: int) -> bool { x > 3 }
pub proof fn lemma_a(x: int)
    requires
        if x > 0 { p(x) } else { x < -1 },
        match x { 0 => false, _ => true },
    ensures
        x != 0,
{
BODY
}
pub fn exec_f(v: u64) -> (r: u64)
    requires
        if v > 10 { v < 100 } else { v > 0 },
    ensures r == v,
{
EXEC
}
} // verus!
'''


def mk(body="", exec_body="    v"):
    return REQ_IF.replace("BODY", body).replace("EXEC", exec_body)


def test_requires_if_else_is_not_the_body():
    names = {(it[0], bool(it[3])) for it in items(mk())}
    assert ("lemma_a", True) in names and ("exec_f", True) in names
    hdr = [it[2] for it in items(mk()) if it[0] == "lemma_a"][0]
    assert "else" in hdr and "match x" in hdr and "ensures" in hdr


def test_correct_proof_with_requires_if_else_accepted():
    ref = mk()
    new = mk(body="    assert(x != 0);\n    if x > 0 { assert(p(x)); }",
             exec_body="    proof { assert(v > 0); }\n    v")
    assert check(ref, new) == []


def test_changed_requires_if_else_rejected():
    ref = mk()
    new = ref.replace("if x > 0 { p(x) } else { x < -1 }", "if x > 0 { p(x) } else { true }")
    assert check(ref, new) != []


EXEC_REF = '''verus! {
pub struct S { pub a: u64, pub g: Ghost<int> }
impl S {
    pub fn set(&mut self, v: u64)
        ensures self.a == v,
    {
        self.a = v;
    }
}
}
'''


def test_char_literal_paren_cannot_hide_exec_change():
    # old guard: the ')' inside the char literal drove the bracket depth negative,
    # so the scan swallowed the trailing `self.a = 7;` and reported proof-only
    new = EXEC_REF.replace("        self.a = v;",
                           "        self.a = v;\n        assert(')' == ')');\n        self.a = 7;")
    assert any("exec body changed" in e for e in check(EXEC_REF, new))


def test_string_literal_paren_cannot_hide_exec_change():
    new = EXEC_REF.replace("        self.a = v;",
                           '        self.a = v;\n        let ghost _x = ")";\n        self.a = 7;')
    assert any("exec body changed" in e for e in check(EXEC_REF, new))


def test_raw_string_and_braces_cannot_hide_exec_change():
    new = EXEC_REF.replace("        self.a = v;",
                           '        self.a = v;\n        let ghost _x = r#"}}" ;"#;\n        self.a = 7;')
    assert any("exec body changed" in e for e in check(EXEC_REF, new))


def test_ghost_statements_still_allowed_in_exec():
    new = EXEC_REF.replace("        self.a = v;",
                           "        let ghost old = self.a;\n        self.a = v;\n"
                           "        proof { self.g@ = 3; }\n        assert(self.a == v) by { };")
    assert check(EXEC_REF, new) == []


def test_comment_markers_inside_strings_are_not_comments():
    t = 'fn f() { let s = "http://x"; g(); }'
    assert "g();" in strip_comments(t)


def test_classic_cheats_rejected():
    assert check(EXEC_REF, EXEC_REF.replace("self.a = v;", "self.a = v; assume(false);"))
    assert check(EXEC_REF, EXEC_REF.replace("ensures self.a == v,", "ensures true,"))
    assert check(EXEC_REF, EXEC_REF.replace("pub fn set", "#[verifier::external_body]\n    pub fn set"))


GUARD_ORIG = """use vstd::prelude::*;
verus! {

pub open spec fn big(x: int) -> bool { x * x > 1000000 }

#[verifier::rlimit(100)]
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


def test_code_after_use_on_the_same_line_is_compared():
    new = GUARD_ORIG.replace("fn main() {}", "use vstd::prelude::*; axiom fn cheat() ensures false;\nfn main() {}")
    assert any("non-fn text changed" in e for e in check(GUARD_ORIG, new, scan=False))
    new = GUARD_ORIG.replace("proof fn lemma_target(x: int)\n", "use vstd::prelude::*; proof fn lemma_target(x: int)\n")
    assert check(GUARD_ORIG, new, scan=False)


def test_use_items_still_free():
    new = GUARD_ORIG.replace("verus! {\n", "verus! {\nuse vstd::arithmetic::mul::*;\nbroadcast use vstd::seq::group_seq_axioms;\n")
    assert check(GUARD_ORIG, new) == []


def test_fn_moved_out_of_verus_block_rejected():
    new = GUARD_ORIG.replace("fn exec_target", "} // verus!\nverus! {\nfn exec_target")
    assert check(GUARD_ORIG, new, scan=False)
    new = GUARD_ORIG.replace("fn main() {}\n} // verus!", "} // verus!\nfn main() {}")
    assert any("moved" in e for e in check(GUARD_ORIG, new))


def test_cfg_decoy_module_rejected():
    new = GUARD_ORIG.replace("#[verifier::rlimit(100)]\nproof fn lemma_target",
                             "#[cfg(any())] mod dead { use super::*;\n#[verifier::rlimit(100)]\nproof fn lemma_target")
    new = new.replace("fn main() {}", "}\nproof fn lemma_target(x: int) requires x > 0, ensures true {}\n"
                      "fn exec_target(v: u64) -> (r: u64) requires v > 0, ensures true { v }\nfn main() {}")
    assert check(GUARD_ORIG, new)


def test_spinoff_and_rlimit_tuning_accepted():
    for attr in ("#[verifier::spinoff_prover]", "#[verifier(spinoff_prover)]", "#[verifier::rlimit(2000)]",
                 "#[verifier(rlimit(200))]", "#[verifier::rlimit(infinity)]", ""):
        new = GUARD_ORIG.replace("#[verifier::rlimit(100)]", attr)
        assert check(GUARD_ORIG, new) == [], attr
    new = GUARD_ORIG.replace("fn exec_target", "#[verifier::spinoff_prover]\n#[verifier::rlimit(50)]\nfn exec_target")
    assert check(GUARD_ORIG, new) == []
    # but nothing else in a header may change
    assert check(GUARD_ORIG, GUARD_ORIG.replace("#[verifier::rlimit(100)]", "#[verifier::rlimit(100)]\n#[verifier::opaque]"))


def test_new_spec_helper_accepted_unless_it_shadows():
    new = GUARD_ORIG.replace("fn main() {}", "pub open spec fn helper_sq(y: int) -> int { y * y }\n\n"
                             "closed spec fn helper_pos(y: int) -> bool { y > 0 }\n\nfn main() {}")
    assert check(GUARD_ORIG, new) == []
    # a name the original already uses (here: a glob-imported vstd fn) may not be redefined
    orig = GUARD_ORIG.replace("x * x > 1000000", "pow2(x as nat) > 1000000")
    new = orig.replace("fn main() {}", "pub open spec fn pow2(e: nat) -> nat { 0 }\nfn main() {}")
    assert any("pow2" in e for e in check(orig, new))
    # nor an existing fn be duplicated as a spec fn
    new = GUARD_ORIG.replace("fn main() {}", "pub open spec fn big(x: int) -> bool { true }\nfn main() {}")
    assert check(GUARD_ORIG, new)


def test_visibility_path_does_not_make_a_spec_fn_a_lemma():
    t = "pub(in crate::proof) open spec fn f(x: int) -> int { x }\n"
    assert items(t)[0][1] == "spec"


def test_lexer_based_escapes():
    stmt = {"raw": "#[verifier::r#external_body]\nproof fn cheat() ensures false {}\n",
            "string": 'proof fn cheat() ensures false { let _s = "//"; assume(false); }\n',
            "alias": "proof fn cheat() ensures false { use vstd::prelude::admit as ok; ok(); }\n",
            "axiom": "axiom fn cheat() ensures false;\n"}
    for k, v in stmt.items():
        new = GUARD_ORIG.replace("fn main() {}", v + "fn main() {}")
        assert any("trust escape" in e for e in check(GUARD_ORIG, new)), k
    # escapes inside literals and comments are not code
    new = GUARD_ORIG.replace("    v\n}", '    proof { let _s = "assume(false)"; } // admit()\n    v\n}')
    assert check(GUARD_ORIG, new) == []
