# Certificate-gated implication obfuscation prototype

## Scope

This is the first implementation step for proof-oriented VeruSAGE obfuscation.
It tests the validator architecture with one deliberately small rule:

```text
P ==> Q  ->  !(P) || (Q)
```

The result is an offline engineering smoke test. It does not establish that the
rule survives Verus/VIR/Z3 normalization, increases proof difficulty, improves
agent robustness, or benefits downstream training.

## Astra review incorporated

Astra found no user-level decision blocker and recommended implementation with a
narrower boundary. The review required:

- independent precondition and postcondition equivalence under one frozen
  context, without calling old/new targets or borrowing their ensures;
- no claim that a parser alone provides full Rust/Verus name resolution;
- a single whitelist AST rule before wrapper extraction or renaming;
- an assumption-free rule lemma plus per-instance structural validation;
- clean, transformed, and certificate Verus runs with nonzero checked functions;
- frozen proof/trust interface, fail-closed unsupported syntax, source-bound
  hashes, tool identity, and explicit `effective_triggers_unobserved` status;
- treating implication rewriting as a pipeline smoke until normalized VC or
  solver evidence shows a material change.

## Implementation

The implementation is under `obfuscation-verusage/`:

- `src/main.rs`: `syn_verus` candidate inventory, exact one-span transformation,
  structural manifest, and independent pair checker;
- `certificates/implication_equiv.rs`: assumption-free Verus lemma over arbitrary
  booleans;
- `scripts/validate_pair.py`: structural validation plus three Verus checks,
  canonical-certificate/hash/toolchain binding, logs, and nonzero-check
  enforcement;
- `scripts/configure_parser.py`: creates ignored machine-local links to a
  matching Verus parser checkout without committing absolute paths;
- `tests/test_validate_pair.py`: validation-summary negative tests.

The transform is eligible only in a `spec fn` body or `ensures`. It freezes
`requires`, proof/exec bodies, attributes, and every byte outside the selected
AST span. Comment-bearing candidates, selected-span macros, source-observing
macros, and unknown attributes are rejected. Macros elsewhere in the file are
inventoried and frozen byte-for-byte without expansion; this refinement was
reviewed and accepted by Astra because unrelated project macros otherwise
excluded every AC train file.
The structural manifest status is `structurally_certified_unverified`; only the
separate validation record may say `admitted_offline_prototype`.

## Verification

Toolchain:

- Verus: `0.2025.09.12.bb1f342`
- bundled Rust toolchain: `1.88.0-x86_64-unknown-linux-gnu`
- parser: `syn_verus 2.0.96`

Automated checks:

- Rust unit tests: 9 passed, covering context selection, exact rewriting,
  selected-span macro, source-observer, unknown-attribute and comment
  rejection, frozen outside macros, unrelated-edit rejection, and stale hashes;
- Python validation tests: 5 passed, covering successful nonzero verification,
  zero-check rejection, missing summary, nonzero return code, and unrelated
  certificate rejection;
- `cargo check --offline`: passed;
- `git diff --check`: passed at closeout.
- `cargo clippy`: unavailable because the bundled Rust toolchain does not include
  the `clippy` component; the offline test build and Verus checks passed.

The smoke source was the reviewed compact artifact
`docs/deepseekv4pro-augmentation-20260911/proofs/AL/original_final.rs`. The
selected expression is the body of `TempPred::implies`. Structural validation
confirmed that the only source change was:

```rust
self.satisfied_by(ex) ==> other.satisfied_by(ex)
```

becoming:

```rust
!(self.satisfied_by(ex)) || (other.satisfied_by(ex))
```

Fresh Verus results:

| Check | Result |
|---|---|
| clean AL endpoint | 1 verified, 0 errors |
| transformed AL endpoint | 1 verified, 0 errors |
| assumption-free rule certificate | 1 verified, 0 errors |

A read-only inventory over the fixed 40 train inputs found at least one
supported candidate in all 12 AC tasks, 8/14 AL tasks, and 6/14 IR tasks. Six
AL/IR tasks had no candidate and four IR tasks were conservatively rejected.
This is a feasibility/selection audit only; it does not admit unverified inputs
or establish equivalent verified endpoints.

Development outputs and logs are under
`/tmp/verusage-obfuscation-smoke/`. They are intentionally not committed and
are not a formal experiment run because `VERUS_SKILL_RUN_ROOT` is not configured
in this worktree. The validation runner rejects non-temporary output when that
environment root is absent.

## Caveats and next action

The certificate is a rule proof plus exact per-instance structural evidence,
not a general original-versus-transformed relational proof. Effective triggers
were not exported. The rule may normalize to the same VIR/AIR/SMT expression,
so it cannot yet be called proof-hardening. The reviewed AL artifact is a train
source's verified endpoint, but the planned IR/AL/AC three-project dry run is
not complete.

Next, locate reviewed verified IR and AC train endpoints without reading or
modifying sealed data, run the same gate below `VERUS_SKILL_RUN_ROOT`, and
compare normalized VIR/AIR/SMT or stable verifier resource evidence. Do not run
paid agents until that audit establishes what representation difference remains.

No raw dataset, sealed data, benchmark source, or historical run was modified.
