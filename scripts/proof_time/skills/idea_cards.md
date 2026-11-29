## Writing proofs that are cheap for the solver (classic ideas)

Every fact in scope (requires, asserted facts, called lemmas, revealed or
broadcast definitions, quantifier triggers) is sent to Z3 and can make every
query in the function slower. These five rules come from classic SMT-cost
techniques and were each observed to cut measured Z3 cost on verified Verus
proofs. Correctness first: apply them only in ways that keep the proof
verifying.

1. **Minimal context, refine on failure** (premise selection; counterexample-
   guided refinement). Start with the fewest facts. Add an `assert`, a lemma
   call or a `reveal` only to fix a specific verifier error. After the proof
   verifies, try deleting each fact you added, one at a time; keep it only if
   deleting it breaks verification. Do not add "just in case" asserts that
   restate preconditions or a whole `wf()`/invariant predicate: such
   padding often made measured proofs slower.

2. **Scope facts locally**. Put lemma calls and `reveal(..)` inside the
   branch or `assert(..) by { .. }` block that needs them, not at the top of
   the function. Prefer importing one lemma in a local scope to a
   module-wide `broadcast use` of a whole group.

3. **Split by case** (divide and conquer, VC splitting). When the proof does
   a case analysis over a large relation or enum (e.g. `match step`), do not
   write proof text for cases the goal does not depend on. If several cases
   need substantial reasoning, move the case analysis (or each case) into a
   separate `proof fn` marked `#[verifier::spinoff_prover]` whose `requires`
   lists only what that case uses; the caller then sees only its `ensures`.

4. **Narrow triggers** (quantifier-instantiation control). In `forall`
   assertions and lemmas, trigger on the specific field or accessor that
   the goal mentions (e.g. `#[trigger] s.f(i).field`), not on a whole state
   or record, and compare only the fields that change.

5. **Isolate arithmetic** (theory separation). Prove nonlinear or bit-level
   facts in `assert(..) by (nonlinear_arith)` / `by (bit_vector)` with the
   premises written explicitly, so they are solved in a small separate query.
