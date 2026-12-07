#!/usr/bin/env python3
"""Conservative proof-only edit guard (local substitute for Lynette).

Checks that `new` differs from `ref` only in proof content:
  * every fn in `ref` still exists with an identical header (attributes,
    signature, requires/ensures/decreases), compared modulo whitespace;
  * spec fn bodies are identical; exec fn bodies are identical after removing
    proof blocks and assert statements;
  * proof fn bodies may change freely;
  * every fn of `ref` stays in the same scope (enclosing verus!/mod/impl blocks);
  * new fns must be `proof fn` lemmas or `spec fn`s whose name the original
    never mentions (a new spec fn may not shadow anything);
  * text outside fn items is identical apart from `use` / `broadcast use` items
    (removed item by item, never a whole line);
  * `#[verifier::spinoff_prover]` and `#[verifier::rlimit(..)]` may be added or
    removed anywhere (they only tune the solver);
  * no new trust escape (see `escape_problems`, shared with
    verus-speed/verify_proof.py): the scan runs on a lexed token stream, so
    strings, comments, raw identifiers and aliases cannot hide one.

It errs on the side of rejecting. It is not a full Rust parser.
"""
from __future__ import annotations

import bisect
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

FN_RE = re.compile(
    r"(?m)^[ \t]*((?:#\[[^\]]*\]\s*|#!\[[^\]]*\]\s*)*)"            # attributes
    r"((?:pub(?:\([^)]*\))?\s+)?(?:(?:open|closed|uninterp)\s+)*"
    r"(?:(?:spec|proof|exec)(?:\(checked\))?\s+)?(?:const\s+|unsafe\s+|broadcast\s+)*fn\s+(\w+))"
)
SPINOFF = r"#\s*\[\s*verifier\s*(::\s*spinoff_prover|\(\s*spinoff_prover\s*\))\s*\]"
RLIMIT = r"#\s*\[\s*verifier\s*(::\s*rlimit\s*\(\s*\w*\s*\)|\(\s*rlimit\s*\(\s*\w*\s*\)\s*\))\s*\]"


_CHAR_LIT = re.compile(r"'(?:\\(?:x[0-9a-fA-F]{2}|u\{[0-9a-fA-F]{1,6}\}|.)|[^\\'\n])'")


_BRACES = re.compile(r"[{}]")
_INTERESTING = re.compile(r"[/\"'rbc]")


def _scan(s: str):
    """Yield (kind, start, end) for comments ('c') and string/char literals ('l').
    Handles nested block comments, raw strings (r"..", r#".."#, br"..", cr".."), byte
    strings, escapes and char literals (a lifetime such as `'a` is not a literal)."""
    i, n = 0, len(s)
    while i < n:
        nxt = _INTERESTING.search(s, i)
        if not nxt:
            return
        i = nxt.start()
        c = s[i]
        if c == "/" and s.startswith("//", i):
            j = s.find("\n", i)
            j = n if j < 0 else j
            yield ("c", i, j)
            i = j
        elif c == "/" and s.startswith("/*", i):
            depth, j = 1, i + 2
            while j < n and depth:
                if s.startswith("/*", j):
                    depth, j = depth + 1, j + 2
                elif s.startswith("*/", j):
                    depth, j = depth - 1, j + 2
                else:
                    j += 1
            yield ("c", i, j)
            i = j
        elif c in "rbc" and (i == 0 or not (s[i - 1].isalnum() or s[i - 1] == "_")):
            m = re.match(r'(?:br|rb|cr|r)(#*)"', s[i:i + 300])
            if m:
                close = '"' + m.group(1)
                j = s.find(close, i + m.end())
                j = n if j < 0 else j + len(close)
                yield ("l", i, j)
                i = j
            elif s.startswith('b"', i):
                j = i + 2
                while j < n and s[j] != '"':
                    j += 2 if s[j] == "\\" else 1
                yield ("l", i, min(j + 1, n))
                i = j + 1
            else:
                i += 1
        elif c == '"':
            j = i + 1
            while j < n and s[j] != '"':
                j += 2 if s[j] == "\\" else 1
            yield ("l", i, min(j + 1, n))
            i = j + 1
        elif c == "'":
            m = _CHAR_LIT.match(s, i)
            if m:
                yield ("l", i, m.end())
                i = m.end()
            else:
                i += 1  # lifetime or label
        else:
            i += 1


def strip_comments(s: str) -> str:
    """Remove comments (string and char literals are kept intact)."""
    out, last = [], 0
    for kind, a, b in _scan(s):
        if kind == "c":
            out.append(s[last:a])
            out.append(" ")
            last = b
    out.append(s[last:])
    return "".join(out)


def mask(s: str) -> str:
    """Same-length copy of `s` with every comment and literal replaced by `_`,
    so bracket and keyword scans never see text inside a string or char."""
    out, last = [], 0
    for _kind, a, b in _scan(s):
        out.append(s[last:a])
        out.append("_" * (b - a))
        last = b
    out.append(s[last:])
    return "".join(out)


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def match_brace(s: str, i: int, m: str | None = None) -> int:
    """Index just past the brace block opening at s[i] == '{' (literals and
    comments are skipped; `m` is mask(s) when the caller has it)."""
    m = mask(s) if m is None else m
    depth = 0
    for x in _BRACES.finditer(m, i):
        if x.group() == "{":
            depth += 1
        else:
            depth -= 1
            if depth == 0:
                return x.end()
    raise ValueError("unbalanced braces")


# a brace block at depth 0 of a fn header is an expression (part of a
# requires/ensures/decreases clause such as `if c { a } else { b }` or
# `match x { .. }`), not the fn body, when one of these follows it
_EXPR_FOLLOW = re.compile(
    r"(else|as|is|matches|requires|ensures|recommends|decreases|opens_invariants|"
    r"no_unwind|returns|when|via|with)\b|[,{.&|=<>!+\-*/%?^)\]]")


def items(text: str):
    """Yield (name, mode, header, body, start, end) for every fn with a body."""
    out = []
    mtext = mask(text)
    for m in FN_RE.finditer(mtext):
        start = m.start()
        sig_kw = re.sub(r"\([^()]*\)", " ", m.group(2))  # `pub(in crate::proof)`, `spec(checked)`
        mode = "proof" if re.search(r"\bproof\b", sig_kw) else (
            "spec" if re.search(r"\bspec\b", sig_kw) else "exec")
        # find body: first '{' at paren depth 0 after the name, skipping
        # brace blocks belonging to requires/ensures expressions is hard; we
        # take the first '{' that follows a line break or ')' / type at depth 0.
        j = m.end()
        par = 0
        body_start = None
        while j < len(mtext):
            c = mtext[j]
            if c in "([":
                par += 1
            elif c in ")]":
                par -= 1
            elif c == ";" and par == 0:
                break  # declaration without body
            elif c == "{" and par == 0:
                e = match_brace(text, j, mtext)
                if _EXPR_FOLLOW.match(mtext[e:].lstrip()):
                    j = e  # block inside a clause expression: keep scanning
                    continue
                body_start = j
                break
            j += 1
        if body_start is None:
            out.append((m.group(3), mode, norm(text[start:j]), "", start, j))
            continue
        end = match_brace(text, body_start, mtext)
        out.append((m.group(3), mode, norm(text[start:body_start]), text[body_start:end], start, end))
    # drop fns nested inside other fns (keep outermost)
    out.sort(key=lambda t: t[4])
    keep, last_end = [], -1
    for it in out:
        if it[4] >= last_end:
            keep.append(it)
            last_end = it[5]
    return keep


class Unbalanced(ValueError):
    pass


_LOOP_CLAUSE = re.compile(r"\b(invariant_except_break|invariant_ensures|invariant|ensures|decreases)\b")


def strip_proof(body: str) -> str:
    """Remove proof blocks and assert / ghost statements from an exec body.
    Scans run on a literal-masked copy; a ghost statement whose brackets do not
    balance raises Unbalanced (the caller rejects the body)."""
    s = body
    while True:
        ms = mask(s)
        m = re.search(r"\bproof\s*\{", ms)
        if not m:
            break
        e = match_brace(s, m.end() - 1, ms)
        s = s[: m.start()] + s[e:]
    # loop (and closure) specification clauses run from the keyword to the `{` of the
    # body at bracket depth 0; they are proof code, so adding or changing an invariant
    # is a proof-only change
    while True:
        ms = mask(s)
        m = _LOOP_CLAUSE.search(ms)
        if not m:
            break
        j, depth = m.end(), 0
        while j < len(ms):
            c = ms[j]
            if c in "([":
                depth += 1
            elif c in ")]":
                depth -= 1
                if depth < 0:
                    raise Unbalanced("unbalanced bracket in loop clause")
            elif c == "{" and depth == 0:
                break
            elif c in ";}" and depth == 0:
                raise Unbalanced("loop clause without a body")
            j += 1
        else:
            raise Unbalanced("loop clause does not end")
        s = s[: m.start()] + " " + s[j:]
    ms = mask(s)
    out = []
    i = 0
    for m in re.finditer(r"\bassert\b|\blet\s+(ghost|tracked)\b|\bbroadcast\s+use\b"
                         r"|\b(hide|reveal|reveal_with_fuel)\s*\(", ms):
        if m.start() < i:
            continue
        if m.group(2) and ms[: m.start()].rstrip()[-1:] not in (";", "{", "}"):
            # hide/reveal only count as ghost statements at statement start, so an
            # exec method call such as `x.hide(..)` is never stripped
            continue
        # skip to end of statement: matching ';' at depth 0, or the '}' closing a
        # `by { .. }` block when no ';' follows (Verus accepts both), so the scan
        # never swallows the next statement or the enclosing block's brace
        j, stack = m.start(), []
        pairs = {")": "(", "]": "[", "}": "{"}
        while j < len(ms):
            c = ms[j]
            if c in "({[":
                stack.append(c)
            elif c in ")]":
                if not stack or stack[-1] != pairs[c]:
                    raise Unbalanced(f"unbalanced '{c}' in ghost statement")
                stack.pop()
            elif c == "}":
                if not stack:
                    j -= 1  # end of the enclosing block
                    break
                if stack[-1] != "{":
                    raise Unbalanced("unbalanced '}' in ghost statement")
                stack.pop()
                if not stack:
                    k = len(ms[j + 1:]) - len(ms[j + 1:].lstrip())
                    if ms[j + 1 + k: j + 2 + k] == ";":
                        j += 1 + k
                    break
            elif c == ";" and not stack:
                break
            j += 1
        if stack:
            raise Unbalanced("ghost statement does not end")
        out.append(s[i: m.start()])
        i = j + 1
    out.append(s[i:])
    return norm("".join(out))


def _strip_or_none(body: str):
    try:
        return strip_proof(body)
    except (Unbalanced, ValueError):
        return None


# ---------------------------------------------------------------------------
# Token-level trust-escape scan (also the escape scan of verus-speed/verify_proof.py)
#
# The scan runs on `lex(text)`: comments, string/char literals and lifetimes are
# blanked, so `"//"`, `"/*"` or a quote in a char literal cannot hide code, and an
# escape cannot hide in a comment. Identifiers are tokenized like rustc does
# (Unicode, NFC; `r#name` is `name`), so neither `admit<U+200E>()` nor
# `#[verifier::r#external_body]` nor an alias (`use ..::admit as ok`) avoids the
# identifier. A candidate may not have MORE occurrences of an escape identifier
# than the original in any fn (or at top level): escapes the original already has
# (dependency stubs) may stay, but not move to another fn.

# Verus trust escapes and ways to make code invisible to the verifier, anywhere
ESCAPE_IDENTS = frozenset({
    "admit", "assume", "axiom", "external_body", "external_fn_specification",
    "external_type_specification", "external_trait_specification", "external_trait_extension",
    "external_trait_blanket", "external_derive", "exec_allows_no_decreases_clause",
    "inline_air_stmt", "type_invariant", "when_used_as_spec", "no_method_body",
    "erased_ghost_value", "dummy_capture_new", "dummy_capture_consume", "global_size_of",
    "opens_invariants"})  # lynette ignores an opens_invariants change of the target
# assume_, assume_new, assume_specification, assume_termination, admit_..; rustc_ attributes
# (e.g. rustc_diagnostic_item = "verus::verus_builtin::admit")
ESCAPE_PREFIXES = ("assume_", "admit_", "rustc_")
# keywords (a raw identifier such as `r#type` is not one): new unsafe/extern code and new
# items that change what existing code means (an inherent `impl` shadows trait methods, a new
# `mod`/`struct`/`trait` .. is never part of a proof)
ESCAPE_KEYWORDS = frozenset({"unsafe", "extern", "impl", "trait", "struct", "enum", "mod",
                             "static", "type", "macro"})
# identifiers that only matter inside an attribute (`#[..]` / `#![..]`, not a trigger)
ESCAPE_ATTR_IDENTS = frozenset({
    "external", "cfg", "cfg_attr", "trusted", "internal", "path", "feature", "test", "bench",
    "no_mangle", "export_name", "link", "link_name", "link_section", "used", "naked",
    "target_feature", "macro_export", "macro_use", "proc_macro", "proc_macro_derive",
    "proc_macro_attribute", "register_tool", "no_std", "no_core", "no_implicit_prelude",
    "allow_internal_unstable", "allow_internal_unsafe", "lang", "start", "panic_handler",
    "global_allocator", "verus_macro", "accept_recursive_types", "reject_recursive_types",
    "reject_recursive_types_in_ground_variants", "strictly_positive", "maybe_negative",
    "broadcast_forall", "allow_in_spec", "atomic", "verus_verify", "verus_impl", "verus_trait_impl",
    "verus_enum_synthesize"})
# macro invocations that pull in or generate code the scan cannot see
ESCAPE_MACROS = frozenset({
    "include", "include_str", "include_bytes", "env", "option_env", "macro_rules", "concat_idents", "asm",
    "global_asm", "naked_asm", "verus", "verus_keep_ghost", "verus_erase_ghost",
    "fndecl", "state_machine", "tokenized_state_machine", "tokenized_state_machine_vstd",
    "struct_with_invariants"})
# a new import may bind a name the original uses only if it names a lemma: replacing a
# proof fn by another (verified) one cannot make anything easier to prove
SAFE_IMPORT_PREFIXES = ("lemma_", "axiom_")
# names that resolve through the std prelude or are primitive types: a glob import beats
# them, so a new glob import is suspicious when the original defines such a name itself
# (vstd defines none of them)
PRELUDE_NAMES = frozenset({
    "Option", "Some", "None", "Result", "Ok", "Err", "Vec", "Box", "String", "ToString",
    "ToOwned", "Clone", "Copy", "Default", "Iterator", "IntoIterator", "Extend", "Drop", "drop",
    "Fn", "FnMut", "FnOnce", "PartialEq", "Eq", "PartialOrd", "Ord", "Send", "Sync", "Sized",
    "Unpin", "AsRef", "AsMut", "Into", "From", "TryFrom", "TryInto", "FromIterator",
    "DoubleEndedIterator", "ExactSizeIterator", "bool", "char", "str", "u8", "u16", "u32",
    "u64", "u128", "usize", "i8", "i16", "i32", "i64", "i128", "isize", "f32", "f64"})

_RUST_SPACE = re.compile("[\u0085\u200e\u200f\u2028\u2029]")  # rustc whitespace beyond ASCII
_IDENT = re.compile(r"(?<!\w)(r#)?([^\W\d]\w*)")  # `#admit` (macro tokens) is `#` + `admit`
_LIFETIME = re.compile(r"'\w+")
_ATTR_OPEN = re.compile(r"#\s*!?\s*\[")
_GLOBAL_LAYOUT = re.compile(r"(?<!\w)global\s+(size_of|layout)\b")
_UNION_ITEM = re.compile(r"(?<![\w.])union\s+(?:r#)?[^\W\d]\w*\s*[<{]")  # `union` is a weak keyword
_BANG = re.compile(r"\s*!(?!=)")
_SQUARE = re.compile(r"[\[\]]")
_DEF = re.compile(r"(?<!\w)(fn|struct|enum|union|trait|type|const|static|mod)\s+(?:r#)?([^\W\d]\w*)")
_MACRO_DEF = re.compile(r"(?<!\w)macro_rules\s*!\s*(?:r#)?([^\W\d]\w*)\s*[\(\[{]")
_USE = re.compile(r"(?<!\w)(?:broadcast\s+)?use\b")
_USE_TREE = re.compile(r"(?:broadcast\s+)?use\s+[\w\s:{},*#]+;")
# every fn item at the start of a line, so that `items` sees fns written after other code
_FN_ITEM = re.compile(r"(?<!\w)((?:pub(?:\([^)]*\))?\s+)?(?:(?:open|closed|uninterp)\s+)*"
                      r"(?:(?:spec|proof|exec)(?:\(checked\))?\s+)?(?:const\s+|unsafe\s+|broadcast\s+)*fn\s)")
_KEYWORDS = frozenset({"as", "break", "const", "continue", "crate", "else", "enum", "extern", "false",
                       "fn", "for", "if", "impl", "in", "let", "loop", "match", "mod", "move", "mut",
                       "pub", "ref", "return", "self", "Self", "static", "struct", "super", "trait",
                       "true", "type", "unsafe", "use", "where", "while", "dyn", "union", "_"})


def lex(s: str) -> str:
    """Same-length copy of `s` for token scans: comments, string/char literals and
    lifetimes/labels blanked to spaces, Rust's non-ASCII whitespace turned into spaces."""
    out, last = [], 0
    for _kind, a, b in _scan(s):
        out.append(s[last:a])
        out.append(" " * (b - a))
        last = b
    out.append(s[last:])
    t = _RUST_SPACE.sub(" ", "".join(out))
    return _LIFETIME.sub(lambda m: " " * len(m.group()), t)


def _name(m) -> str:
    return unicodedata.normalize("NFC", m.group(2))


def idents(text: str) -> Counter:
    """Identifier occurrences of `text` (lexed, NFC, raw prefix dropped)."""
    return Counter(_name(m) for m in _IDENT.finditer(lex(text)))


def _attr_spans(lx: str) -> list[tuple[int, int, bool]]:
    """(start, end, is_trigger) of every attribute in lexed text."""
    out = []
    for m in _ATTR_OPEN.finditer(lx):
        depth, end = 0, len(lx)
        for x in _SQUARE.finditer(lx, m.end() - 1):
            depth += 1 if x.group() == "[" else -1
            if depth == 0:
                end = x.end()
                break
        first = _IDENT.search(lx, m.end(), end)
        out.append((m.start(), end, bool(first) and first.group(2) in ("trigger", "auto", "all_triggers")))
    return out


class _Spans(list):
    """(start, body_start, end, name, mode) of the outermost fns of a lexed text."""

    def __init__(self, lx: str):
        try:
            its = items(lx)
        except ValueError:
            its = []
        super().__init__((it[4], it[5] - len(it[3]), it[5], it[0], it[1]) for it in its)
        self.starts = [sp[0] for sp in self]

    def at(self, pos: int):
        k = bisect.bisect_right(self.starts, pos) - 1
        return self[k] if k >= 0 and pos < self[k][2] else None


def _owner(spans: _Spans, pos: int) -> str:
    sp = spans.at(pos)
    return sp[3] if sp else "<top>"


def _scope_stacks(m: str, positions: list[int]) -> list[tuple]:
    """For each position: the opener texts (`verus!`, `mod a`, `impl X` ..) of the
    brace blocks enclosing it. `m` is a masked or lexed text."""
    order = sorted(range(len(positions)), key=lambda k: positions[k])
    out: list[tuple] = [()] * len(positions)
    stack, last, k = [], 0, 0
    for x in re.finditer(r"[{};]", m):
        while k < len(order) and positions[order[k]] < x.start():
            out[order[k]] = tuple(stack)
            k += 1
        if x.group() == "{":
            stack.append(norm(m[last:x.start()]))
        elif x.group() == "}" and stack:
            stack.pop()
        last = x.end()
    for kk in order[k:]:
        out[kk] = tuple(stack)
    return out


def _use_items(lx: str, spans) -> list[tuple[int, str, bool]]:
    """(position, normalized text, is `pub`) of the module-level `use ..;` items (not
    `broadcast use`; a `use` inside a fn body is block-scoped and cannot change other code)."""
    out = []
    for m in _USE.finditer(lx):
        if m.group().startswith("broadcast") or _owner(spans, m.start()) != "<top>":
            continue
        u = _USE_TREE.match(lx, m.start())
        if u:
            public = bool(re.search(r"\bpub\s*(\([^()]*\)\s*)?$", lx[max(0, m.start() - 40):m.start()]))
            out.append((m.start(), re.sub(r"\s*([:{},;*])\s*", r"\1", norm(u.group())), public))
    return out


_MOD_OPENER = re.compile(r"(^|\s)mod\s+\w+$")
_MEMBER_OPENER = re.compile(r"(^|\s)(impl|trait)\b")


def _module(stack: tuple) -> tuple:
    """The part of a scope stack that names the enclosing module (macro blocks such
    as verus! are not scopes)."""
    k = max((i for i, o in enumerate(stack) if _MOD_OPENER.search(o)), default=-1)
    return stack[:k + 1]


def _module_ranges(lx: str) -> dict:
    """{module stack: [(start, end)]} of every `mod x { .. }` block; () is the file."""
    out: dict = {(): [(0, len(lx))]}
    stack, last = [], 0
    for x in re.finditer(r"[{};]", lx):
        if x.group() == "{":
            stack.append((norm(lx[last:x.start()]), x.start()))
        elif x.group() == "}" and stack:
            key = tuple(o for o, _ in stack)
            opener, a = stack.pop()
            if _MOD_OPENER.search(opener):
                out.setdefault(key, []).append((a, x.end()))
        last = x.end()
    return out


def _use_bindings(stmt: str) -> set[str]:
    """Names a normalized `use ..;` item brings into scope (over-approximated)."""
    toks = re.findall(r"::|[{},*;]|[^\W\d]\w*|\S", re.sub(r"(?<!\w)r#", "", stmt[3:]))
    names = set()
    for i, t in enumerate(toks):
        nxt = toks[i + 1] if i + 1 < len(toks) else ";"
        if t == "as":
            if nxt != "_":
                names.add(nxt)
        elif t == "self":  # `a::b::{self, ..}` binds b
            depth, j = 0, i - 1
            while j >= 0 and not (toks[j] == "{" and depth == 0):
                depth += {"}": 1, "{": -1}.get(toks[j], 0)
                j -= 1
            if j >= 2 and toks[j - 1] == "::":
                names.add(toks[j - 2])
        elif re.match(r"[^\W\d]\w*$", t) and t not in ("super", "crate", "as") and nxt in (",", "}", ";"):
            if i == 0 or toks[i - 1] != "as":
                names.add(t)
    return names


def _fn_mode(lx: str, pos: int) -> str:
    """Mode of the fn whose `fn` keyword is at `pos`: the qualifier right before `fn`
    (`pub(in crate::proof) spec fn` is spec, `proof const fn` is proof)."""
    k = max(lx.rfind(c, 0, pos) for c in ";{}]")
    words = re.findall(r"\w+", re.sub(r"\([^()]*\)", " ", lx[k + 1: pos]))
    while words and words[-1] in ("const", "unsafe", "async", "extern", "default", "broadcast"):
        words.pop()
    return words[-1] if words and words[-1] in ("axiom", "proof", "spec", "exec") else "exec"


def trust_scan(text: str, macros: frozenset = frozenset()) -> dict:
    """What `escape_problems` compares, for one text:
    escapes  {(kind, owner fn or "<top>"): n}
    defs     {(name, module scope, is impl/trait member): n} of the non-proof items
             outside fn bodies
    imports  {(scope stack, normalized `use` item, is pub): n} at module level
    macros   macro_rules names whose body contains an escape
    names    every item name defined outside fn bodies
    `macros`: further macro names whose invocations count as escapes (from the original)."""
    lx = lex(text)
    spans = _Spans(lx)
    attrs = _attr_spans(lx)
    astarts = [a[0] for a in attrs]
    esc: Counter = Counter()
    for m in _IDENT.finditer(lx):
        name, raw, pos = _name(m), bool(m.group(1)), m.start()
        kind = None
        if name in ESCAPE_IDENTS or name.startswith(ESCAPE_PREFIXES):
            kind = name
        elif name in ESCAPE_KEYWORDS and not raw:
            kind = name
        elif name in ESCAPE_ATTR_IDENTS:
            k = bisect.bisect_right(astarts, pos) - 1
            if k >= 0 and pos < attrs[k][1] and not attrs[k][2]:
                kind = f"#[{name}]"
        if kind is None and (name in ESCAPE_MACROS or name in macros) and _BANG.match(lx, m.end()):
            kind = f"{name}!"
        if kind:
            esc[(kind, _owner(spans, pos))] += 1
    for m in _GLOBAL_LAYOUT.finditer(lx):
        esc[(f"global {m.group(1)}", _owner(spans, m.start()))] += 1
    for m in _UNION_ITEM.finditer(lx):
        esc[("union", _owner(spans, m.start()))] += 1
    # non-proof definitions outside fn bodies, with their scope (module, or "member" of
    # an impl/trait: a method shadows by name across the whole crate)
    found, names = [], set()
    for m in _DEF.finditer(lx):
        kw, name, pos = m.group(1), unicodedata.normalize("NFC", m.group(2)), m.start()
        sp = spans.at(pos)
        if sp and sp[1] <= pos:
            continue  # item inside a fn body: block-scoped
        if name in _KEYWORDS or (kw == "const" and lx[:pos].rstrip()[-1:] in ("<", ",")):
            continue  # `const fn`, const generic parameter
        names.add(name)
        if kw == "fn" and _fn_mode(lx, pos) == "proof":
            continue  # a new lemma cannot change what anything means
        found.append((pos, name))
    stacks = _scope_stacks(lx, [p for p, _ in found])
    defs = Counter((name, _module(st), bool(st) and bool(_MEMBER_OPENER.search(st[-1])))
                   for (_, name), st in zip(found, stacks))
    uses = _use_items(lx, spans)
    scopes = _scope_stacks(lx, [p for p, _, _ in uses])
    imports = Counter((st, u, public) for st, (_, u, public) in zip(scopes, uses))
    # a proof fn declared without a body (a trait method that no impl has to prove
    # when the lemma is generic over the trait) is an axiom
    try:
        decls = items(_FN_ITEM.sub(lambda x: "\n" + x.group(1), lx))
    except ValueError:
        decls = []
    for it in decls:
        if not it[3] and it[1] == "proof":
            esc[("proof fn without body", it[0])] += 1
    bad_macros = set()
    for m in _MACRO_DEF.finditer(lx):
        opening = lx[m.end() - 1]
        close = {"(": ")", "[": "]", "{": "}"}[opening]
        depth, end = 0, len(lx)
        for x in re.compile(re.escape(opening) + "|" + re.escape(close)).finditer(lx, m.end() - 1):
            depth += 1 if x.group() == opening else -1
            if depth == 0:
                end = x.end()
                break
        body = lx[m.end(): end]
        if any(_name(t) in ESCAPE_IDENTS or _name(t).startswith(ESCAPE_PREFIXES) or _name(t) in ESCAPE_ATTR_IDENTS
               or _name(t) in ESCAPE_MACROS or (_name(t) in ESCAPE_KEYWORDS and not t.group(1))
               for t in _IDENT.finditer(body)):
            bad_macros.add(m.group(1))
    names |= {m.group(1) for m in _MACRO_DEF.finditer(lx)}
    return {"escapes": esc, "defs": defs, "imports": imports, "macros": frozenset(bad_macros),
            "names": names, "lexed": lx}


def _uses_in_scope(lx: str, ranges, name: str, qualified: bool, dotted: bool = False) -> bool:
    """Does lexed text mention `name` inside `ranges`? A method/field access (`.name`)
    counts only if `dotted`, a path segment (`x::name`) only if `qualified`."""
    pat = re.compile(r"(?<!\w)(?:r#)?" + re.escape(name) + r"(?!\w)")
    for a, b in ranges:
        for m in pat.finditer(lx, a, b):
            k = m.start() - 1
            while k >= 0 and lx[k].isspace():
                k -= 1
            if not dotted and lx[k: k + 1] == "." and lx[k - 1: k] != ".":
                continue
            if not qualified and lx[k - 1: k + 1] == "::":
                continue
            return True
    return False


def escape_problems(ref_text: str, new_text: str) -> list[str]:
    """Trust escapes and scope tricks `new` adds to `ref` (empty list: none).

    * more occurrences of an escape identifier / keyword / attribute / macro in some
      fn (or at top level) than in `ref`;
    * a new non-proof definition (spec/exec fn, type, const, ..) whose name `ref`
      already mentions in that module (a local definition beats a glob import; a
      new method beats a trait method anywhere);
    * a new module-level import binding a name `ref` mentions in that module
      (explicit imports beat glob imports), unless the name is a lemma_/axiom_;
      a new glob import from outside vstd when `ref` defines a std-prelude or
      primitive-type name (a glob import beats the prelude);
    * a module-level import of `ref` removed or moved (a name falls back to a glob)."""
    r0 = trust_scan(ref_text)
    r = trust_scan(ref_text, r0["macros"]) if r0["macros"] else r0
    n = trust_scan(new_text, r0["macros"])
    probs = [f"new trust escape: {kind} in {owner} (x{c})"
             for (kind, owner), c in sorted((n["escapes"] - r["escapes"]).items())]
    lx, mods = r["lexed"], None
    for (name, module, member), c in sorted((n["defs"] - r["defs"]).items()):
        if member:
            hit = _uses_in_scope(lx, [(0, len(lx))], name, True, dotted=True)
        else:
            mods = _module_ranges(lx) if mods is None else mods
            hit = _uses_in_scope(lx, mods.get(module, []), name, True)
        if hit:
            probs.append(f"new definition shadows a name the original uses: {name}")
    for (scope, stmt, public), c in sorted((n["imports"] - r["imports"]).items()):
        mods = _module_ranges(lx) if mods is None else mods
        ranges = [(0, len(lx))] if public else mods.get(_module(scope), [])
        for name in sorted(_use_bindings(stmt)):
            if not name.startswith(SAFE_IMPORT_PREFIXES) and _uses_in_scope(lx, ranges, name, False):
                probs.append(f"new import shadows a name the original uses: {name} ({stmt})")
        prelude = sorted(r["names"] & PRELUDE_NAMES)
        if "*" in stmt and prelude and not stmt.startswith(("use vstd::", "use ::vstd::")):
            probs.append(f"new glob import may shadow a prelude name the original defines: {prelude[0]} ({stmt})")
    for (scope, stmt, public), c in sorted((r["imports"] - n["imports"]).items()):
        probs.append(f"original import removed or moved: {stmt}")
    return probs


def _drop_uses(s: str) -> str:
    """`s` without its `use ..;` / `broadcast use ..;` items: exactly the item (from the
    keyword to its `;`), never other code on the same line. A `pub use`, or anything
    that does not lex as a plain use tree, stays and is compared."""
    m = mask(s)
    out, last = [], 0
    for x in _USE.finditer(m):
        if x.start() < last:
            continue
        k = x.start() - 1
        while k >= 0 and m[k].isspace():
            k -= 1
        if k >= 0 and m[k] not in ";{}]":
            continue
        u = _USE_TREE.match(m, x.start())
        if not u:
            continue
        out.append(s[last:x.start()])
        out.append(" ")
        last = u.end()
    out.append(s[last:])
    return "".join(out)


def outside(text: str, its) -> str:
    parts, i = [], 0
    for it in its:
        parts.append(text[i: it[4]])
        i = it[5]
    parts.append(text[i:])
    return norm(_drop_uses("".join(parts)))


def _drop_query_attrs(s: str) -> str:
    """Remove #[verifier::spinoff_prover] / #[verifier::rlimit(N)] attributes, but
    never text inside a string or char literal (located on the masked copy)."""
    m = mask(s)
    spans = sorted((x.start(), x.end()) for pat in (SPINOFF, RLIMIT) for x in re.finditer(pat, m))
    out, last = [], 0
    for a, b in spans:
        if a < last:
            continue
        out.append(s[last:a])
        last = b
    out.append(s[last:])
    return "".join(out)


def check(ref_text: str, new_text: str, scan: bool = True) -> list[str]:
    """Problems that make `new` not a proof-only change of `ref` ([] = accepted).
    scan=False skips the trust-escape scan (for callers that run `escape_problems`
    themselves)."""
    errs = escape_problems(ref_text, new_text) if scan else []
    # spinoff_prover and rlimit only change how / how long the query is sent to Z3,
    # never what is proved, so adding or removing them is a proof-only change.
    ref, new = (_drop_query_attrs(strip_comments(t)) for t in (ref_text, new_text))
    try:
        ri, ni = items(ref), items(new)
    except ValueError as e:
        return errs + [f"cannot parse: {e}"]
    rscope = dict(zip((it[4] for it in ri), _scope_stacks(mask(ref), [it[4] for it in ri])))
    nscope = dict(zip((it[4] for it in ni), _scope_stacks(mask(new), [it[4] for it in ni])))
    rmap, nmap = defaultdict(list), defaultdict(list)
    for it in ri:
        rmap[it[0]].append(it)
    for it in ni:
        nmap[it[0]].append(it)
    for name, rs in rmap.items():
        ns = nmap.get(name, [])
        if len(ns) < len(rs):
            errs.append(f"fn removed: {name}")
            continue
        for r in rs:
            same = [n for n in ns if n[2] == r[2]]
            # the same fn in the same verus!/mod/impl block: moving a fn out of
            # verus! (or into a cfg'd-out module) changes what is verified
            cands = [n for n in same if nscope[n[4]] == rscope[r[4]]]
            if not cands:
                errs.append(f"fn moved to another scope: {name}" if same else f"header changed: {name}")
                continue
            if r[1] == "proof":
                continue
            if r[1] == "spec" and not any(norm(n[3]) == norm(r[3]) for n in cands):
                errs.append(f"spec body changed: {name}")
            if r[1] == "exec" and not any(
                    _strip_or_none(n[3]) is not None and _strip_or_none(n[3]) == _strip_or_none(r[3])
                    for n in cands):
                errs.append(f"exec body changed: {name}")
    used = None
    for name, ns in nmap.items():
        extra = len(ns) - len(rmap.get(name, []))
        if extra > 0:
            new_modes = Counter(n[1] for n in ns) - Counter(r[1] for r in rmap.get(name, []))
            for mode in set(new_modes) - {"proof"}:
                if mode == "spec" and name not in rmap:
                    # a new spec helper is fine unless it shadows a name the original
                    # uses (a local definition beats a glob import / trait method)
                    used = idents(ref_text) if used is None else used
                    if not used[name]:
                        continue
                errs.append(f"new non-proof fn: {name}")
    if outside(ref, ri) != outside(new, ni):
        errs.append("non-fn text changed")
    return errs


if __name__ == "__main__":
    e = check(Path(sys.argv[1]).read_text(), Path(sys.argv[2]).read_text())
    print("OK" if not e else "\n".join(e))
    sys.exit(1 if e else 0)
