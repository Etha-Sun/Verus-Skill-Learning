# Obfuscation Equivalence and Proof Difficulty for VeruSAGE

## Scope

This review separates three questions that the first obfuscation plan had
conflated:

1. Does a transformation preserve the theorem or executable behavior?
2. Does it change the verification condition (VC) seen by Verus/Z3?
3. Does it change how hard it is for an agent to synthesize a proof?

The distinction matters for VeruSAGE. A capture-avoiding rename preserves the
program and produces the same proof obligations modulo symbols. It can still
hurt an LLM by removing semantic and retrieval cues. That makes renaming a
valid lexical obfuscation and a useful cue-ablation control, but not evidence
that the mathematical proof or SMT problem became harder.

## Sources

| Source | Link | Result used here |
|---|---|---|
| Collberg, Thomborson, and Low, *A Taxonomy of Obfuscating Transformations* | https://profs.sci.univr.it/~giaco/download/Watermarking-Obfuscation/Obfuscation%20Taxonomy.pdf | Classical obfuscation includes layout, data, and control transformations; potency and semantic preservation are separate concerns. |
| ExVerus, ObfsBench construction and prompt | https://arxiv.org/pdf/2603.25810 | Uses identifier renaming, dead variables, instruction substitution, dead code, opaque predicates, and control-flow changes; an LLM generates verified/unverified variants and failed verified variants are repaired with the original proof. |
| ExVerus artifact categories | https://github.com/claudeyj/exverus/blob/master/Benchmarks/Obfuscated_Verusbench/catagory.md | Confirms the concrete category labels and examples. |
| VeruSAGE | https://arxiv.org/pdf/2512.18436 | Tasks are standalone dependency closures; they average 947 LoC and 496 spec LoC, while loops are rare. This changes which obfuscations are relevant. |
| ClassEval-Obf | https://arxiv.org/pdf/2510.03178 | Treats alpha-renaming, ambiguous names, cross-domain names, and misleading names as behavior-preserving obfuscations that diagnose reliance on the natural-language naming channel. |
| Verus guide: forall and triggers | https://verus-lang.github.io/verus/guide/forall.html | Logically equivalent formulas can behave differently in SMT because triggers control quantifier instantiation. |
| Verus guide: extensional equality | https://verus-lang.github.io/verus/guide/extensional_equality.html | Verus supports extensional equality for collections, functions, and nested structures, which can be used in equivalence certificates. |
| Alive2 | https://github.com/AliveToolkit/alive2/blob/master/README.md | Provides the relevant PL pattern: validate each concrete source-to-target translation with a refinement check. It is LLVM-specific and not directly applicable to Verus source. |
| CompCert semantic preservation | https://compcert.org/man/manual001.html | States preservation in terms of observable behaviors, motivating a relational criterion for executable transformations. |
| Blazy and Trieu, *Formal Verification of Control-flow Graph Flattening* | https://doi.org/10.1145/2854065.2854082 | Shows that a nontrivial control-flow obfuscation can be justified by a simulation proof rather than by testing alone. |

## What ExVerus Provides And What It Does Not

ExVerus is a useful source of transformation ideas and a generation workflow.
Its paper says the generation prompt requests a semantically equivalent proof
program, and its concrete guarantees require the same observable runtime
behavior, public signatures, and a file that compiles and can be verified. The
prompt also asks only that specifications remain satisfiable in principle.
ObfsBench admission repairs a transformed verified program until Verus accepts
it. The paper does not report a per-pair relational or bidirectional proof that
the original and transformed specifications mean the same thing.

This leaves a proof-benchmark gap. Verifying the transformed file proves its
new claims, not that those claims equal the source claims. Runtime equivalence
also does not preserve ghost specifications: two files can execute identically
while asking the agent to prove different theorems. We can copy ExVerus's
proposal-and-repair stage only if an independent equivalence validator is the
admission gate.

## Three Difficulty Axes

| Axis | Question | Evidence |
|---|---|---|
| Semantic/theorem identity | Is the same behavior or proposition being established? | Alpha-equivalence, bidirectional contract lemmas, or relational refinement certificate. |
| Verifier difficulty | Did the VC or SMT search become harder? | VC/trigger inventory where available, repeated verification time/resource counts, and timeout/failure rate for fixed completed proofs. |
| Agent synthesis difficulty | Is it harder to discover an acceptable proof? | Paired solve rate, tokens, wall time, verifier calls, and proof-strategy changes under an identical actor budget. |

Calling every decrease in agent success “harder proof” is too broad. For a pure
rename, the source proof can be renamed mechanically and retains the same size
and structure. Any agent degradation is evidence of cue dependence or search
fragility. For a logically equivalent spec rewrite, the theorem is the same
but the SMT presentation and the proof bridge can change, so both verifier and
agent difficulty may move.

## Equivalence Contract

Every generated pair must pass a transformation-specific certificate before it
can enter an experiment.

### E0: provenance and leakage

- Transform the unverified input and verified endpoint with the same manifest.
- Record parent task ID, seed, transform family, source/output hashes, tool
  versions, symbol map, and certificate hashes.
- Hide the source proof, inverse map, original paths, filenames, comments, and
  diagnostics from the evaluation actor.
- Keep every variant of one source task in the same data split.

### E1: lexical alpha-equivalence

For renaming and cue masking, use a Verus-aware parser and scoped name
resolution. Canonicalize every user-defined binder and reference to a stable
scope-indexed name. The canonical source and transformed AST must match. This
catches accidental capture, missed references, macro/string edits, and edits
to external APIs. Parsing and dual Verus verification remain sanity checks;
token substitution and compilation alone are insufficient.

### E2: theorem and contract equivalence

If any `requires`, `ensures`, invariant, or spec-function body changes, generate
a separate certificate module. Under the same assumptions, prove both
directions for propositions and extensional equality for spec functions and
collections. Explicitly preserve or record quantifier triggers: triggers do not
change mathematical truth, but they can change the VC's operational behavior.
The certificate is construction evidence and is never actor-visible.

For a proof target in frozen context `Γ`, with original `requires A; ensures Q`
and transformed `requires A'; ensures Q'`, check `Γ ⊢ A <==> A'` and
`Γ, A ⊢ Q <==> Q'` separately. Do not assume both preconditions, call either
target, or reuse either target's ensures in the certificate; those shortcuts
can make a strengthened precondition or circular argument pass. Merely proving
both old and new targets independently is also insufficient because the new
target could be weaker.

### E3: proof-environment equivalence

The transformed actor context may contain renamed or definitionally expanded
versions of the original declarations, but it must not gain stronger helper
contracts, axioms, `assume`, `admit`, or new `external_body` facts. A newly
introduced wrapper is acceptable only as a conservative definition. A newly
introduced proved lemma can still leak an extra useful fact to the actor, so
equivalence certificates stay outside the task context.

Lynette checks that an attempted proof edit stays within the task's allowed
proof region; it is not an original-versus-obfuscated semantic-equivalence
checker.

### E4: executable observational equivalence

For pure executable functions, prove `old(x) == new(x)` for every input under
the original precondition, including matching panic conditions. For stateful
code, use a product/relational proof that relates initial states and establishes
equal return values, visible final state, side effects, termination, and panic
behavior. Proving both implementations against a shared postcondition is only
sufficient when that postcondition fully determines observable behavior.

This follows the translation-validation pattern used by Alive2 and the
simulation criterion used in CompCert work. It is substantially more expensive
than E1/E2, so executable control-flow obfuscation should be a later phase.

## Concrete Examples

### Name obfuscation: useful control, unchanged VC

Source:

```rust
spec fn in_range(index: int, length: nat) -> bool {
    0 <= index && index < length
}
```

Renamed:

```rust
spec fn f0(x0: int, x1: nat) -> bool {
    0 <= x0 && x0 < x1
}
```

All call sites and binders are renamed consistently. The proof obligation is
identical modulo symbols, and the source proof has a mechanical renamed copy.
The agent has lost the clues `in_range`, `index`, and `length`. This is lexical
obfuscation and a direct test of name reliance, not proof-complexity
obfuscation.

### Predicate abstraction: same proposition, different SMT surface

Source target:

```rust
ensures forall|i: int| 0 <= i < n ==> good(a[i])
```

Transformed context and target:

```rust
open spec fn inside(i: int, n: int) -> bool {
    0 <= i && i < n
}

ensures forall|i: int| !inside(i, n) || good(a[i])
```

The certificate proves, outside the actor's task, that the two quantified
propositions are equivalent for all `a` and `n`. The formulas use implication
versus disjunction and introduce a wrapper. They have the same truth
conditions, but unfolding and trigger matching can alter SMT behavior. This is
a first useful form of proof-oriented obfuscation.

### Quantifier duality: stronger perturbation with a hard gate

```rust
// Source
forall|i: int| domain(i) ==> safe(i)

// Transformed
!(exists|i: int| domain(i) && !safe(i))
```

The two are classically equivalent, but they invite different witness and
instantiation strategies. Admit this variant only when a two-way Verus proof
passes with the same domain assumptions. Keep explicit trigger changes in the
manifest because they are part of the intended verifier perturbation.

### Executable branch camouflage: later phase

```rust
// Source
if x >= 0 { x + 1 } else { 1 - x }

// Candidate shape
let nonnegative = !(x < 0);
if nonnegative { x + 1 } else { 1 - x }
```

A few tests are not an equivalence certificate. A relational proof must cover
all inputs and any overflow/panic behavior. More aggressive opaque predicates,
state encoding, and control-flow flattening require the same standard. Since
VeruSAGE contains few loop tasks and large ghost specifications, this family is
not the first priority even though it is central in ExVerus.

## PL Methods To Use

The first narrow PL transformer and checker have now been implemented. The
reviewed implementation order is:

1. **AST boolean rule.** Use matching `syn_verus` syntax to rewrite one selected
   spec implication and freeze every byte outside its AST span. This avoids
   claiming that parsing alone performs Rust name resolution.
2. **Rule and instance validation.** Prove the boolean schema independently,
   then bind the actual source/output pair with hashes and an exact structural
   certificate. This is more practical initially than proving a transformer
   correct for all programs.
3. **Parser and scope graph.** Only after the rule pipeline works, build the
   binder/reference machinery needed for a restricted renaming subset. Full
   trait, associated-item, module, pattern, attribute, and macro resolution is
   deferred rather than approximated with regex rewriting.
4. **Dual endpoint validation.** Verify the transformed known proof with Verus
   and apply Lynette to the proof-repair boundary. Reject any contract drift,
   added trust, trivialized target, or certificate failure.
5. **LLM only as proposer.** For richer variants, an ExVerus-style model may
   propose a rewrite or repair a transformed known proof. The deterministic
   validator, not the model's explanation, decides admission.

The VeruSAGE extraction log uses Verus AST information for dependency closure.
The matching local toolchain proved runnable after setting its bundled Rustup
and Cargo roots. The first implication-rule prototype and one reviewed AL
endpoint have now been machine-checked; this does not yet validate full-context
renaming, wrapper extraction, or stronger logical transformations.

## Revised Experiment

Use four paired arms so that cue removal and proof-structure effects are not
confounded:

| Arm | Change | Interpretation |
|---|---|---|
| C0 | Clean standalone task | Baseline. |
| C1 | Whole-closure capture-avoiding rename plus provenance masking | Name/retrieval-cue reliance; VC should be alpha-equivalent. |
| C2 | Certificate-backed logical or definitional rewrite, with names retained | Proof representation and SMT sensitivity. |
| C3 | C1 and C2 combined | Interaction after C1 and C2 effects are known. |

Start with three train-only tasks spanning IR, AL, and AC. First transform the
known verified endpoints and produce E1/E2 certificates; no model call is
needed. Measure whether the mapped completed proof still verifies and record
Verus time/resource variation. Only after these gates pass, strip the target
proof and run a fixed-budget paired agent pilot. Count source tasks, not
variants, as independent units.

Primary agent outcomes are paired solve status and total cost to first
independent Verus+Lynette pass. Secondary outcomes are tokens, verifier calls,
wall time, proof size/dependencies, and strategy class. Separately report the
completed-proof verifier measurements. A C1 decline means cue sensitivity; a
C2 decline with stable semantics is evidence that equivalent VC presentation
changes proof search. Neither result alone proves improved downstream training.

## Decision

Keep renaming, but label it `lexical/cue obfuscation` and use it as a control.
Make certificate-backed predicate abstraction, logical rewrites, and later
representation/control-flow transformations the substantive
`proof-oriented obfuscation` track. Do not admit any non-lexical variant on the
basis of compilation, tests, or successful verification of the transformed
file alone.

No raw dataset, sealed data, run directory, or benchmark source was modified in
this review.
