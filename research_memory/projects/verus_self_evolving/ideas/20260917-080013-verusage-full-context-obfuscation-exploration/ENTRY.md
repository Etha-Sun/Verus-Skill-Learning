# VeruSAGE proof-oriented obfuscation exploration

## Metadata

- project: verus_self_evolving
- kind: ideas
- created_at: 2026-09-17T08:00:13
- revised_at: 2026-09-19
- status: first certificate-gated AST rule implemented and smoke-validated; no agent rollout yet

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

For an original task `requires A; ensures Q` and transformed task
`requires A'; ensures Q'`, freeze the dependency context `Γ` and separately
establish `Γ ⊢ A <==> A'` and `Γ, A ⊢ Q <==> Q'`. Do not assume both
preconditions at once, import the target implementations, call either target,
or reuse their `ensures`; each can make a circular or vacuous certificate pass.
For every changed invariant or spec-function body, prove both directions or
extensional equality under the same frozen context. Record triggers separately
because equivalent formulas can produce very different SMT instantiation
behavior. Reject weaker or stronger contracts, changed recommends/domain
conditions, new axioms, `assume`, `admit`, or added `external_body` facts.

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

The first PL transformation is now implemented below `obfuscation-verusage/`.
After Astra review, the implementation order was narrowed: full Rust/Verus
name resolution is not a credible first milestone because parsing alone does
not resolve traits, associated items, modules, patterns, attributes, or macro
expansion. The concrete route is:

1. Use the matching `syn_verus` AST to recognize one whitelisted boolean rule
   in a spec body or `ensures`: `P ==> Q` to `!P || Q`. Freeze `requires`, proof
   and executable bodies, attributes, and every byte outside the chosen AST
   span. Reject comments or macros inside the selected span, source-observing
   macros, and unknown attributes. Inventory and byte-freeze unrelated macros
   elsewhere without claiming to expand or understand them.
2. Prove the rewrite schema with an assumption-free lemma over arbitrary
   booleans. Independently bind each instance with source/output hashes and an
   exact structural certificate. This is rule proof plus instance validation,
   not a general relational checker.
3. Require nonzero successful Verus checks for the clean endpoint, transformed
   endpoint, and rule certificate. Record exact parser, Verus, vstd/Z3 bundle,
   hashes, and flags. Effective triggers are currently unobserved, so manifests
   say so explicitly.
4. Add wrapper extraction only after handling free variables, generics,
   visibility, `open`/`closed`/`opaque`, `recommends`, reveal/hide/fuel, and
   trusted attributes. Implement restricted binder renaming after that. Full
   dependency-closure renaming remains later work.
5. Permit LLM-proposed whole `open spec fn` rewrites in a restricted frozen
   context once a deterministic builder creates a source/target-specific
   pointwise-equivalence obligation and a model-editable proof hole. This
   follows certified theorem augmentation and Trivet-style translation
   validation, rather than requiring a rewrite rule for every candidate.
   Unrestricted contracts, dependency closures, and executable T5 changes
   still require broader validators and remain later work. See the
   [focused literature correction](../../literature/20260922-091023-proof-carrying-llm-rewrites-and-translation-validation-for-verusage/ENTRY.md).

The matching local Verus toolchain is runnable. Development validation used
Verus `0.2025.09.12.bb1f342` and `syn_verus 2.0.96`. The first reviewed AL
endpoint, its transformed endpoint, and the independent rule certificate each
passed with one verified function and zero errors. This is an engineering smoke
result, not an agent-difficulty or data-augmentation result.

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
trivialization. Report all candidates, including equivalence rejection,
endpoint failure, empty-proof verification, and repair-needed strata, so the
admission filter is visible. If the dry run works, strip the target proof and
run the same actor, tool access, verifier release, sampling policy, wall-time,
and token budget on C0-C3. All variants of a source task remain in one split.

All four arms use the same anonymous filenames, path exposure, and provenance
masking. C1 changes identifier cues in addition to that common baseline. C2
uses one rule family and fixed transform count/selection policy per comparison;
C3 fixes composition order and seeds. Record prompt/token length separately.

Report these separately:

- equivalence certificate status and trust inventory;
- completed-proof Verus success, resources, and repeated wall time;
- agent solve status and total cost to first independent Verus+Lynette pass;
- tokens, verifier calls, wall time, proof size, dependency use, and strategy;
- paired per-source deltas, with source tasks as the independent units.

A repeated paired C1 drop supports a cue-sensitivity claim; one three-task
pilot only demonstrates feasibility. A C2 drop, after equivalence passes,
supports a representation-sensitive proof-search claim. The implication rule
may be normalized away by Verus/VIR/Z3; until VIR/AIR/SMT or resource evidence
shows otherwise, it is a pipeline smoke transformation rather than a claim of
stronger proof obfuscation. An obfuscated-training gain must later transfer to
task-disjoint clean and obfuscated evaluation before it supports any
data-augmentation benefit claim.

## Immediate Deliverable

The first bounded implementation is complete: a fail-closed implication
rewriter, exact per-instance structural manifest, assumption-free Verus rule
certificate, and three-way validation runner. The next action is to locate one
reviewed verified endpoint each for IR and AC, run the same offline gate under
`VERUS_SKILL_RUN_ROOT`, and audit whether the rule survives into VIR/AIR/SMT.
Do not start paid agent rollouts before the three-project dry run and normalized
VC audit complete.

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
