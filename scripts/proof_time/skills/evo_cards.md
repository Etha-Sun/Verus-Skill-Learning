## Writing proofs that are cheap for the solver (learned from measured proof rewrites)

- **When:** proving preservation of a state component across a multi-constructor `next` relation.  
- **Do:** add `#[verifier::spinoff_prover] proof fn lemma_next_preserves_X` with only the needed preconditions; get the step via `let step = choose |step| next_step(...)`, then `match step` and discharge each constructor.  
- **Why:** isolates the expensive step case-split from the main query; callers see only the lemma’s ensures, so Z3 does not re-split every step.  
- **Check:** lemma verifies standalone; caller uses only its `ensures`.  
- **Avoid:** huge precondition bundles, bundling many invariants, re-inlining or deleting a working extraction.  
Evidence: helpful 14, harmful 1

- **When:** the proof matches a global `next`/`Step`, but the target predicate only concerns one step kind, e.g. controller step rather than API-server step.  
- **Do:** skip the irrelevant `Step::APIServerStep` or non-actor branch. Do not assert `forall msg ...` there. Bind a payload only if a later assertion uses it; otherwise use `_`.  
- **Why:** unused branch asserts re-open the next relation and instantiate quantifiers that cannot affect the goal.  
- **Check:** proof still verifies; no ensures/fact comes from the deleted branch.  
- **Avoid:** deleting branches whose assumptions constrain other cases, or dropping guards that supply message facts.  
Evidence: helpful 4, harmful 0

- **When:** writing `requires`/`lift_state` sets or choosing invariant/marshal/`lemma_always_*` calls before the main proof.  
- **Do:** keep only facts that later assertions actually use. Remove unused `let`, `unwrap`, `assert(wf())`, and call only the specific temporal invariant lemmas needed for the current property.  
- **Why:** every extra hypothesis or global invariant lemma inserts quantifiers/triggers; unused ones increase e-matching and case splitting.  
- **Check:** remove one at a time; each retained fact is used by a later assert/ensures.  
- **Avoid:** batch-removing `each_object_in_etcd...`, crash/fairness assumptions, or adding extra `lemma_always_custom...` beyond the two required invariants.  
Evidence: helpful 8, harmful 4

- **When:** needing to know a message is new, or proving a universal on the poststate.  
- **Do:** use direct membership `!s.in_flight().contains(msg)` instead of `s_prime.in_flight().sub(s.in_flight()).contains(msg)`. If `post(s_prime)` is already implied, use `assert(post(s_prime))`, not `assert_by` with an explicit `forall i` expansion.  
- **Why:** set subtraction and expanded index universals create intermediate terms and quantifier instantiations; direct predicates reuse known triggers.  
- **Check:** proof verifies; if not, assert only the missing index/case.  
- **Avoid:** abandoning a needed expansion before Z3 has the facts to close the goal.  
Evidence: helpful 3, harmful 0

- **When:** a goal depends on owner references, queue-head membership, reverse pointers, or a scheduler/`wf()` conclusion.  
- **Do:** assert the exact fact just before use, e.g. `owner_references[idx] == ...`, `metadata.uid == ...`, queue-head domain, reverse-pointer equalities; use small `proof { seq_push_lemma::<ThreadPtr>(); }` blocks then assert only the final `schedulers_wf()`.  
- **Why:** broad `wf()`/container-invariant facts unfold many conjoined quantifiers; small equalities provide direct triggers for the single needed goal.  
- **Check:** each added equality is used by a later assert/ensures, with no redundant assertions.  
- **Avoid:** restating preconditions, extra equalities before already-working asserts, or duplicating asserts in both `if`/`else` branches.  
Evidence: helpful 6, harmful 3

- **When:** a generic reveal/well-formedness lemma is useful and you are tempted to expose it globally.  
- **Do:** place `old(self).reveal_X()` / `self.reveal_X()` inside a local `proof { ... }`; move top-level `marshal_preserves_integrity()` calls into the branch that needs them.  
- **Why:** `broadcast use` or top-level calls export quantified formulas to the whole query; local proof blocks keep those instances small.  
- **Check:** the revealed fact is visible only where needed; proof verifies.  
- **Avoid:** broadcasting facts needed in many branches, or replacing a scoped reveal with `broadcast use`.  
Evidence: helpful 3, harmful 1

- **When:** a universal compares two states or whole map records, causing too many instantiations.  
- **Do:** set the trigger to the actually-changed field, e.g. `#![trigger self.get_proc(p_ptr).owned_threads]`, and compare only that field (`old(self).get_proc(...).owned_threads =~= self...`) instead of the whole record.  
- **Why:** whole-record triggers instantiate on any touched component; field triggers restrict instantiation to relevant updates.  
- **Check:** the proof still gets the equality after a state update; other proofs do not lose needed instances.  
- **Avoid:** adding a new trigger while removing the supporting fact that made it hold, or triggering on a removed assumption.  
Evidence: helpful 3, harmful 1
