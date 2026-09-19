# VeruSAGE proof-oriented obfuscation exploration

## Metadata

- project: verus_self_evolving
- kind: ideas
- created_at: 2026-09-17T08:00:13
- revised_at: 2026-09-19
- status: revised research plan; no transformer, certificate, transformed task, or live result yet

## Corrected Research Question

This branch is only for obfuscation research. The earlier hindsight-rescue and
eight-trace batching proposal is historical here.

The first plan treated whole-context renaming as the main experiment. That is
incomplete. We now distinguish:

1. **lexical/cue obfuscation**: preserve the AST modulo binder names while
   removing names, comments, paths, and labels that an agent can use as clues;
2. **proof-oriented obfuscation**: preserve the theorem or observable program
   behavior while changing the logical, dependency, representation, or
   control-flow form that Verus/Z3 and a proof-synthesis agent must handle.

Both are forms of obfuscation. They answer different questions. Renaming can
make an LLM less successful, but it should not change the mathematical proof,
the completed proof's structure, or the VC except for symbol names. It measures
cue reliance. A proof-oriented transform may change VC shape and proof search,
but is admissible only with an independent equivalence certificate.

The supporting literature review and examples are in:
`research_memory/projects/verus_self_evolving/literature/20260919-001522-obfuscation-equivalence-and-proof-difficulty-for-verusage/ENTRY.md`.

## Why ExVerus Is A Starting Point, Not The Validator

ExVerus ObfsBench uses identifier renaming, dead variables, instruction
substitution, dead code, opaque predicates, and control-flow changes. An LLM
generates verified and unverified variants; if the known proof fails, a repair
loop uses diagnostics and the original proof. Its prompt requests semantic
equivalence and unchanged observable behavior. The paper reports 266 admitted
tasks.

That workflow gives us useful proposals and a transformed known proof. It does
not by itself establish that a proof benchmark still asks the same theorem. A
fresh Verus pass proves the transformed claims only. Runtime equivalence is
also too weak when ghost specifications change. We can imitate ExVerus's LLM
proposal-and-repair stage only after adding translation validation for each
pair.

This matters more in VeruSAGE than in VerusBench. VeruSAGE tasks are extracted
standalone dependency closures averaging 947 lines, including 496 lines of
specification, while loops are rare. Therefore loop flattening cannot be the
main track. Whole-context specs, predicate definitions, quantifiers, triggers,
and helper dependencies are the relevant surface.

## What “Difficulty” Means

| Dimension | Expected effect of renaming | Expected effect of logical/structural obfuscation |
|---|---|---|
| Theorem truth | none | none; must be certified |
| Completed proof existence/size | same proof under renaming | may require a different bridge or strategy |
| Verus/Z3 difficulty | ideally unchanged modulo noise | may change through unfolding, triggers, quantifiers, or VC structure |
| Agent synthesis difficulty | may increase because cues disappear | may increase because both representation and search change |

We will not call a lower solve rate after renaming “a harder theorem.” We will
call it name/cue sensitivity. We will reserve proof-oriented difficulty claims
for certificate-backed transforms and report verifier and agent effects
separately.

## Transformation Families

Run one family at a time before any composition.

| Family | Example | Role | Required evidence |
|---|---|---|---|
| T0 layout calibration | whitespace or formatting | Pipeline/noise control | normalized AST equality |
| T1 capture-avoiding renaming and provenance masking | `in_range(index, length)` to `f0(x0, x1)` across the full dependency closure | Lexical/cue obfuscation | inverse/canonical AST equality plus clean leakage audit |
| T2 definitional abstraction | introduce a transparent predicate wrapper or factor/unfactor a predicate | First proof-oriented family | extensional equality or bidirectional proposition proof |
| T3 logical and quantifier rewrite | `P ==> Q` to `!P || Q`; `forall P` to `!exists !P` | Stronger proof-oriented family | two-way Verus certificate under identical assumptions; explicit trigger manifest |
| T4 conservative dependency refactoring | inline or split definitions without adding facts | Later proof-context family | conservative-extension proof and identical trusted assumption inventory |
| T5 representation/control-flow transformation | encoded flags, instruction substitution, opaque branches, flattening | Later executable family | relational refinement covering return, state, side effects, termination, and panics |

Do not insert extra helper lemmas into the actor-visible context. Even a true
new lemma changes the information available to the proof search. Equivalence
lemmas belong in a separate certificate file hidden from the actor.

## Equivalence Admission Gates

Every variant has a manifest containing its parent task, seed, transformation
family, hashes, tool versions, changed symbols or formulas, trusted construct
inventory, and certificate hashes.

### Lexical variants

Use a Verus-aware parser, a scope graph, and binder/reference resolution.
Canonicalize user-defined binders to stable scope-indexed names and require the
source and transformed ASTs to match. This is the alpha-equivalence certificate.
Regex or token replacement is forbidden because it can miss references or
capture variables. Parsing and dual Verus verification are additional sanity
checks, not the certificate.

### Specification variants

For every changed `requires`, `ensures`, invariant, or spec-function body, emit
a separate module proving both directions or extensional equality. Preserve the
same assumptions. Record triggers separately because equivalent formulas can
produce very different SMT instantiation behavior. Reject weaker or stronger
contracts, changed recommends/domain conditions, new axioms, `assume`, `admit`,
or added `external_body` facts.

### Executable variants

For pure functions, prove old and new returns equal for all legal inputs and
match panic behavior. For stateful code, use a product/relational proof over the
initial and final observable states. Two implementations passing the same weak
postcondition is not enough unless the postcondition uniquely specifies all
observations.

### Endpoint and actor isolation

Transform the known verified endpoint and the proof-hole input using the same
manifest. Verify the transformed endpoint independently. Lynette still checks
that the actor only edits the allowed proof region, but Lynette is not a
source-to-transformed equivalence checker. The source proof, original names,
inverse map, and certificate never enter the evaluation workspace.

## PL Implementation Route

No PL transformation was run in the earlier review or in this revision. The
repository currently has no obfuscation pass. The proposed PL route is now
concrete:

1. Parse Verus syntax with a Verus-capable Rust AST frontend and build a scoped
   symbol table. Reject macros or paths whose resolution cannot be established.
2. Implement deterministic AST-to-AST passes, beginning with T1 and then a
   small whitelist of T2/T3 rules. Pretty-print from the transformed AST.
3. Build a canonical alpha-equivalence checker for T1.
4. Generate per-instance Verus equivalence harnesses for T2/T3. This follows
   the translation-validation pattern used by Alive2: validate each produced
   pair before trying to prove the transformer correct for all programs.
5. Verify transformed known proofs and certificate modules. Audit contract and
   trust inventories. Only then create actor inputs.
6. Allow an LLM to propose richer T3-T5 variants in an ExVerus-style loop, but
   accept them only through the deterministic gates above.

A local Verus bundle was located, but it cannot run in the current environment
because its required Rust toolchain and shared compiler libraries are absent.
No example in this plan is reported as machine-checked yet.

## Examples

### T1: cue removal

```rust
// source
spec fn in_range(index: int, length: nat) -> bool {
    0 <= index && index < length
}

// transformed
spec fn f0(x0: int, x1: nat) -> bool {
    0 <= x0 && x0 < x1
}
```

A source proof can be renamed mechanically. If an agent now struggles, the
result says it relied on semantic names or retrieval cues. It does not show
that the underlying theorem is more difficult.

### T2/T3: same theorem, different proof surface

```rust
// source
ensures forall|i: int| 0 <= i < n ==> good(a[i])

// transformed
open spec fn inside(i: int, n: int) -> bool {
    0 <= i && i < n
}
ensures forall|i: int| !inside(i, n) || good(a[i])
```

A hidden certificate must prove the quantified propositions equivalent for all
inputs. The wrapper and disjunctive form can change unfolding and quantifier
triggering, so this can alter real SMT and proof-search difficulty while keeping
the theorem fixed.

A stronger variant is:

```rust
// source
forall|i: int| domain(i) ==> safe(i)

// transformed
!(exists|i: int| domain(i) && !safe(i))
```

This is admitted only when the two-way Verus certificate succeeds with the
same domain assumptions. The transformation manifest records trigger changes.

## Paired Experiment

Use four arms:

| Arm | Input | What it isolates |
|---|---|---|
| C0 | clean | baseline |
| C1 | T1 whole-closure rename plus provenance masking | semantic-name and retrieval-cue reliance |
| C2 | T2/T3 certificate-backed rewrite with original names retained | equivalent proof/VC presentation |
| C3 | C1 plus C2 | interaction, only after C1 and C2 are understood |

The first dry run uses three task-disjoint examples from the fixed train split,
one each from IR, AL, and AC. It transforms verified endpoints first and spends
no model tokens. Admission requires all relevant equivalence gates, fresh Verus
verification, unchanged trusted-assumption inventory, and no target
trivialization. If the dry run works, strip the target proof and run the same
actor, tool access, verifier release, sampling policy, wall-time, and token
budget on C0-C3. All variants of a source task remain in one split.

Report these separately:

- equivalence certificate status and trust inventory;
- completed-proof Verus success, resources, and repeated wall time;
- agent solve status and total cost to first independent Verus+Lynette pass;
- tokens, verifier calls, wall time, proof size, dependency use, and strategy;
- paired per-source deltas, with source tasks as the independent units.

A C1 drop supports a cue-sensitivity claim. A C2 drop, after equivalence passes,
supports a representation-sensitive proof-search claim. An obfuscated-training
gain must later transfer to task-disjoint clean and obfuscated evaluation before
it supports any data-augmentation benefit claim.

## Immediate Deliverable

The next bounded implementation is an offline three-task manifest plus T1
parser/scope/canonical-AST validator, followed by one T2 predicate-abstraction
rule and its generated equivalence harness. Do not start paid agent rollouts
until these gates work on verified endpoints.

No raw benchmark, sealed data, historical run, or generated output was modified
in this review.

## Sources

- ExVerus paper: https://arxiv.org/pdf/2603.25810
- ExVerus category examples: https://github.com/claudeyj/exverus/blob/master/Benchmarks/Obfuscated_Verusbench/catagory.md
- VeruSAGE paper: https://arxiv.org/pdf/2512.18436
- ClassEval-Obf: https://arxiv.org/pdf/2510.03178
- Verus quantifier triggers: https://verus-lang.github.io/verus/guide/forall.html
- Verus extensional equality: https://verus-lang.github.io/verus/guide/extensional_equality.html
- Alive2 translation validation: https://github.com/AliveToolkit/alive2/blob/master/README.md
- CompCert semantic preservation: https://compcert.org/man/manual001.html
