# Certified Boolean Abstraction for Shared VeruSAGE Predicates

## Result

A bounded, model-proposable Boolean restructuring method is implemented and
verified on a real 4,863-line AC train endpoint. It changes whole shared
predicate compositions, with a separate equivalence certificate for every
source-to-output link. It is not merely a rename or one hard-coded implication
rewrite. Shannon cofactors, Boolean abstraction and translation validation are
established ideas; the project contribution is their source-bound integration
with isolated certificates and full-file Verus admission.

Implementation and usage: [BOOLEAN_REWRITES.md](../../../../../obfuscation-verusage/BOOLEAN_REWRITES.md).
The preceding literature motivation is
[the proof-carrying rewrite review](../../literature/20260922-091023-proof-carrying-llm-rewrites-and-translation-validation-for-verusage/ENTRY.md).

## Contract and trust boundary

- Read only the fixed 40 train fixtures; no held-out tasks or sealed traces.
- Freeze business atoms, function signature, proof bodies, trusted declarations
  and all bytes outside the selected spec-body expression.
- Accept model JSON over atom/not/and/or/if/Boolean literals, not arbitrary Rust.
- Test all independent atom valuations; synthesize a separate Verus equivalence
  lemma with no project imports or assumptions.
- Reconstruct output and certificate deterministically; verify every atom's
  Boolean type in its original scope, including dropped atoms.
- Require clean endpoint, type witness, independent certificate and transformed
  endpoint to report nonzero successful verification.
- Bind artifacts and shipped verifier/library/solver identities with hashes.
  Failed or timed-out checks cannot leave a successful admission record.

The trusted adapter maps Rust/Verus ASTs to Boolean formulas. Its correctness,
Verus and the SMT solver remain in the trusted base; this is not a complete
kernel proof of arbitrary program equivalence. Full-file endpoint checks keep
the benchmark's existing trusted stubs, whereas the independent certificate
uses none of those stubs. The selected spec functions cannot themselves be
attributed/trusted bodies. Binding patterns, choice, macros, recommended or
recursive selected definitions, conditional compilation and unsupported source
contexts are rejected conservatively.

## Reproducible pilot

The pilot checks the original AC fixture hash, copies it into RUN_ROOT, then
fills only its empty target proof using the reviewed six-line
[proof patch](../../../../../obfuscation-verusage/fixtures/ac_stability.proof).
It adds no axiom or assumption. The target is
`AC__vreplicaset_controller__proof__liveness__spec__stable_spec_and_assumption_and_invariants_of_all_phases_is_stable`.
The source fixture has 4,857 lines; the completed endpoint has 4,863.

```bash
python3 obfuscation-verusage/scripts/pilot_boolean.py \
  --obfuscator-bin "$OBFUSCATOR_BIN" --verus-bin "$VERUS_BIN" \
  --output-dir "$VERUS_SKILL_RUN_ROOT/certified-predicate-pilot"
```

This development run explicitly set `VERUS_SKILL_RUN_ROOT` to
`/tmp/verus-obfuscation-runs`. Full snapshots, inventories, generated proposals,
certificates, type witnesses and logs are below its `certified-predicate-pilot`
directory. This temporary storage is not durable; the code, input hash, reviewed
proof patch and compact evidence here are durable and sufficient to replay it.
No external model calls were made. The small custom proposal exercises the
same proposal boundary intended for an LLM but was authored in the pilot.

| Sequential shared definition | Atoms | Valuations | Body bytes before / after |
|---|---:|---:|---:|
| request_sent_by_controller_with_key | 5 | 32 | 314 / 496 |
| resp_msg_matches_req_msg | 8 | 256 | 1374 / 1317 |
| has_pending_req_msg | 3 | 8 | 262 / 336 |

For each step, clean/type/transformed endpoints returned **2 verified,
0 errors**; the standalone certificate returned **1 verified, 0 errors**.
Each next source hash equals the previous output hash. The two-caller synthetic
fixture and a non-Shannon proposal also passed all four checks. A deliberately
wrong formula failed before creating any bundle. Verus version:
`0.2025.09.12.bb1f342`; parser: `syn_verus 2.0.96`.

The test suite passed 15 Rust and 13 Python tests, covering reconstruction,
changed output/type-witness/certificate/manifest, stale source, formula limits,
code injection, source observers, macro/trusted/recursive contexts, binding
patterns, conditional compilation, failed certificate admission and exclusive
output paths. The actual Verus runs above complement the mocked runner failure
test. Checks and hashes are summarized in `evidence.json` beside this entry.

## Coverage and interpretation

Train-only inventory: 10/12 AC files have eligible sites (64 sites), 0/14 AL,
and 1/14 IR (one site). Four IR inputs fail the pre-existing unknown-attribute
policy. Most AL Boolean functions have only one quantified atom or return
function-valued temporal predicates, which this version does not restructure.
Inventory is a feasibility audit, not admission of all those files.

The result establishes a practical equivalence gate at full-file scale.
It does not establish harder proofs, surviving VC changes, altered triggers,
better robustness or downstream learning. The pilot target can use frozen
trusted stability lemmas; successful proof replay here does not demonstrate
that the target actually unfolded every changed predicate. Certificate privacy
and proof stripping must be handled before exporting an actor training task.

Next: choose train targets with actual proof dependence on the changed
predicates, inspect normalized VIR/AIR/SMT, then run matched paired proof
reconstruction. Broaden to quantified/temporal predicates only with the correct
extensionality and binder-scope certificates. Arbitrary LLM Rust rewriting and
executable relational equivalence remain out of scope.

All 40 train source hashes were unchanged. No raw/sealed data, historical run,
or other worktree was modified. Only reviewed compact evidence is tracked.
