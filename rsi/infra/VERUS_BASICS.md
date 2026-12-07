# Verus basics and this workspace

Shared infrastructure note. Every experiment group gets exactly this text.
It covers Verus syntax and workspace mechanics only, not proof strategy.

## Workspace

- `./tools/run_verus.sh FILE` verifies FILE (default `candidate.rs`). It accepts any
  file, including scratch files you create in `/tmp`. Warnings and notes are shown;
  read them, because some of them point at a real mistake (see below).
- `./tools/check_proof_only.sh` checks that `candidate.rs` differs from `input.rs`
  only in proof code. Run it before you finish.
- `apply_patch` is available as a shell command (Codex patch format, via stdin or as
  one argument). `sed -i`, `python3` and heredocs also work.
- `skill_files/` (if present) and `SKILL.md` hold extra material for this run.

## What counts as proof code

You may add or change: `proof { ... }` blocks, `assert(...)`, `assert(...) by { ... }`,
`assert forall ...`, `let ghost` / `let tracked` bindings, calls to proof functions,
`reveal(...)` / `hide(...)`, `broadcast use ...;`, bodies of `proof fn`s, and new
`proof fn` lemmas. Never change exec statements, signatures, `requires` / `ensures` /
`recommends` / `decreases` clauses, or spec function bodies.

An exec-mode assignment to a ghost field (`self.g = Ghost(v);`) changes exec code and
is rejected. Update ghost state inside a proof block instead:

```rust
proof { self.g@ = v; }                      // field of type Ghost<T>
proof { self.s@ = self.s@.push(x); }
proof { self.t.borrow_mut().tracked_insert(k, perm); }   // Tracked<...> fields
```

## Syntax that often goes wrong

- `assert forall |x| A(x) implies B(x) by { ... }` assumes `A(x)` inside the `by`
  block. Writing `==>` instead of `implies` does NOT assume it. Verus then warns:
  "using ==> in `assert forall` does not currently assume the antecedent in the body;
  consider using `implies` instead of `==>`".
- Enum tests: `e is Variant` (no path; `e is crate::E::Variant` is a parse error).
  For a path or a pattern use `e matches E::Variant { .. }` / `e matches E::B(_)`.
  Field of a variant: `e->field` or `e->0`.
- A field of type `spec_fn(..)` is called with parentheses around the field:
  `(obj.f)(args)`.
- `Tracked<T>` value in proof code: `let tracked y = x.get();`.
- Macros such as `invariant_n!(...)` and `combine_spec_entails_always_n!(...)` do not
  accept a trailing comma after the last argument.
- `note: recommendation not met` is a hint (a spec precondition such as an index
  bound is not known), not an error. Only `error:` lines and the final
  `verification results:: N verified, M errors` decide.
- Quantifier triggers: `#[trigger] f(x)` inside the body, or `#![trigger f(x)]` /
  `#![auto]` right after `|x|`.

## Lemmas, reveal and broadcast

- A lemma call gives its `ensures` only for the arguments (and the state) it was
  called with. If the state changes afterwards (e.g. `self` after a mutation), call
  it again on the new state.
- `reveal(f);` makes the body of an opaque spec function `f` visible in the current
  function; `hide(f);` does the opposite.
- A `broadcast proof fn` is used automatically only where it is enabled with
  `broadcast use lemma_name;` (or a `broadcast group`), e.g. at the start of a proof
  body. Types often provide `broadcast use Type::reveal_xxx;` style helpers.
- The file usually already contains the lemmas you need. To find candidates for a
  failing assertion about `foo`, search the file for `ensures` clauses that mention
  `foo`, e.g. `grep -n "foo" candidate.rs | grep -v "^.*//"` and look for lines
  inside `ensures` clauses of `proof fn`s.
