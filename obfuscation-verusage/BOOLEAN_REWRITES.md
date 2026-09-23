# Certified Boolean abstraction

The implementation restructures the Boolean composition of a shared `spec fn`
while keeping its business predicates, signature and callers fixed. Changing
the shared definition changes what its callers unfold throughout the file.
Multiple changes can be composed by validating each source-to-output step.
This is an engineering contribution to our augmentation pipeline; Shannon
expansion and Boolean abstraction themselves are established methods, not a
new PL algorithm.

## Example

Suppose `owner`, `api`, `request` and `external` stand for existing domain
predicates. This expression:

```rust
owner && ((api && request) || (!api && external))
```

can become:

```rust
if !api {
    owner && external
} else {
    owner && request
}
```

It can also become a distributed expression or a nested decision tree. The
generator uses Shannon cofactors: replace one atom with `false` and `true`,
simplify each branch, then select the appropriate branch. Different pivot
orders change the structure. The default generator uses one or two pivots.

The proposal boundary supports arbitrary equivalent formulas within its small
grammar, not just the generator's rule family. For example, an external model
can return this distributed variant using the atom indices from its packet:

```json
["or",
  ["and", ["and", ["atom", 0], ["atom", 1]], ["atom", 2]],
  ["and", ["and", ["atom", 0], ["not", ["atom", 1]]], ["atom", 3]]
]
```

The example above is the `formula` field. The complete proposal also includes
`schema_version`, `source_sha256` and the byte-offset `site`, copied from the
inventory packet. No external model API is invoked by this package. The pilot
tests an authored non-Shannon proposal through this same boundary.

## Why this fits large files

The model receives a selected function's Boolean skeleton and frozen atoms.
The independent certificate quantifies over fresh Boolean arguments, so it
does not need thousands of lines of project context or trusted proof stubs.
The original and rewritten files still undergo full Verus verification.

For example, the real AC function `request_sent_by_controller_with_key`
combines five atoms: controller origin, API destination, API request kind,
external destination, and external request kind. Its formula is:

```text
origin && ((api_destination && api_request)
           || (external_destination && external_request))
```

The pilot restructures that complete formula, then also rewrites
`resp_msg_matches_req_msg` and `has_pending_req_msg` in the same large file.
No caller renaming or project-wide name resolution is needed because every
frozen atom is substituted at its original lexical scope without new binders.
Changing a shared definition does not by itself prove that a particular
target's solver query changes; this remains an evaluation question.

## What the certificate establishes

1. The trusted `syn_verus` adapter identifies the original Boolean composition
   and exact source slices for its atoms. Every byte outside the selected body
   expression stays fixed.
2. The builder rejects any proposal that differs under any valuation of its
   independent atoms. With at most 12 atoms this checks at most 4,096 cases.
   A rejected valuation need not be reachable in the actual program; this is
   deliberately stronger and more conservative than domain-specific equality.
3. The builder generates an assumption-free Verus lemma asserting
   `old_formula(a0, ...) <==> new_formula(a0, ...)`. Neither benchmark target,
   target contract nor project proof stub is imported into this certificate.
4. `typed_source.rs` inserts `let _: bool = (original_atom);` for every atom in
   the original scope. This prevents interpreting an overloaded/integer `!`
   as Boolean negation or overlooking an atom dropped by the proposal.
5. `bool-check` regenerates the output, type witness, certificate and manifest
   from the frozen source plus proposal, and compares their exact bytes.
   Hashes bind the source, artifacts and toolchain to one validation run.
6. The validator requires nonzero successful Verus checks for the clean
   endpoint, type witness, equivalence certificate and transformed endpoint.
   Failed and timed-out runs never receive admission; output directories must
   be fresh, preventing stale success records.

The certificate is replayable proof source plus checked structural evidence.
It is **not** a portable kernel proof object for all of Rust: the trusted base
includes the AST adapter, Verus, its libraries and SMT solver. The independent
certificate uses no benchmark assumptions. Endpoint verification retains the
benchmark's existing trusted stubs unchanged. The pilot does not establish
consistency of those pre-existing assumptions.

## Commands

First configure/build the parser as described in [README.md](README.md).
Set `VERUS_BIN`, and create `VERUS_SKILL_RUN_ROOT` before writing outputs:

```bash
export OBFUSCATOR_BIN="$PWD/obfuscation-verusage/target/debug/verusage-obfuscator"

"$OBFUSCATOR_BIN" bool-inventory verified_endpoint.rs

# SITE is the selected packet's integer `site` field; 2 is the pivot seed.
"$OBFUSCATOR_BIN" bool-propose verified_endpoint.rs SITE 2 \
  > "$VERUS_SKILL_RUN_ROOT/proposal.json"

# Alternatively, use a model's proposal JSON with the same frozen source hash.
"$OBFUSCATOR_BIN" bool-bundle verified_endpoint.rs \
  "$VERUS_SKILL_RUN_ROOT/proposal.json" "$VERUS_SKILL_RUN_ROOT/new_bundle"

python3 obfuscation-verusage/scripts/validate_boolean.py \
  --source verified_endpoint.rs \
  --bundle "$VERUS_SKILL_RUN_ROOT/new_bundle" \
  --obfuscator-bin "$OBFUSCATOR_BIN" --verus-bin "$VERUS_BIN" \
  --output-dir "$VERUS_SKILL_RUN_ROOT/new_validation"
```

Only `validation.json` with `status: admitted_offline_boolean_rewrite`
indicates admission. Bundle creation alone has `verus_pending` status. For
another sequential edit, use the previous admitted `transformed.rs` as source;
the next source hash must equal the previous output hash. Retain every link.

The reproducible offline pilot reads only the fixed **train** fixtures, fills
one AC target's empty proof with the reviewed six-line
[`ac_stability.proof`](fixtures/ac_stability.proof), verifies the endpoint,
and applies three certified edits. This completion changes only the copied
target proof; it adds no assumptions. It also tests the custom formula and a
deliberately false equivalence:

```bash
python3 obfuscation-verusage/scripts/pilot_boolean.py \
  --obfuscator-bin "$OBFUSCATOR_BIN" --verus-bin "$VERUS_BIN" \
  --output-dir "$VERUS_SKILL_RUN_ROOT/new_pilot"
```

The output includes `train_inventory.json`, all source snapshots, per-step
`model_packet.json`, bundles, validation logs and `summary.json`. Keep
certificates, completed reference proofs and type witnesses private from the
proof-solving actor. Training-task export/proof stripping is not implemented.

## Verified result and limits

On Verus `0.2025.09.12.bb1f342`, the 4,863-line AC endpoint passed three
sequential rewrites with 5, 8 and 3 atoms respectively (32, 256 and 8 valuations).
At each step: clean, typed and transformed endpoints reported **2 verified,
0 errors**; the independent certificate reported **1 verified, 0 errors**.
The custom proposal on the two-caller fixture also passed all four checks.
There were no external model calls. The 15 Rust and 13 Python tests passed,
including changed certificates/outputs, stale source, invalid formulas,
conditional compilation, pattern binding, trusted definitions and failures.

The fixed 40-train-file inventory found candidates in 10/12 AC files
(64 sites), 0/14 AL files, and 1/14 IR files (one site). Inventory eligibility is
not verified-endpoint admission. AL predicates commonly return function-valued
temporal predicates or contain a single quantified atom, outside this subset.

This version accepts only single-expression Boolean spec bodies with 2–12
atoms, at most 511 formula nodes and depth 32. It bounds text expansion. It
rejects selected-body comments, macros, direct recursion, `recommends`,
`decreases`, proof/control effects, binding `matches`/`let` guards, `choose`,
attributed functions, conditional compilation, external source modules,
source-observing macros and non-ASCII source. Quantified Boolean expressions
may remain whole atoms; quantifier movement is not implemented. Trait methods,
arbitrary Rust rewrites, executable state transitions and temporal-predicate
extensionality are not supported.

Proof difficulty, normalized VC differences, effective triggers, model solving
rates and training benefit remain unmeasured. The AC endpoint relies on frozen
trusted library lemmas and is an engineering smoke, not a hardness benchmark.
The next useful experiment is to inspect VC changes and run paired proof
reconstruction on train tasks where the changed predicates are actually used.
