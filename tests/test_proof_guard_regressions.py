"""Regression tests for scripts/proof_time/proof_guard.py (stage-0 harness fixes, 2026-12-07).

1. A `requires` clause containing `if .. { .. } else { .. }` (or `match`) must not
   be taken for the fn body (false rejection "non-fn text changed" of a correct proof).
2. A ghost statement containing a bracket inside a char/string literal must not
   make the statement scanner swallow the following exec code (bypass of the
   "exec body changed" check).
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
