# Proof Carrying LLM Rewrites and Translation Validation for VeruSAGE

## Scope and correction

This pass answers whether a model can propose non-template obfuscations while
an independent, machine-checked per-pair certificate preserves the original
theorem or behavior. The previous review covered ExVerus and Alive2, but missed
directly relevant LLM-plus-certificate work and a theorem-augmentation study.
That omission made the first implementation plan too rule-centric.

This is a literature/design review, not a claim that a general Verus validator
has been implemented or that any obfuscation improves proof difficulty.

## Primary sources and practical relevance

| Work | Verified mechanism | What we can use | Boundary |
|---|---|---|---|
| [What are the Right Symmetries for Formal Theorem Proving?](https://arxiv.org/html/2605.22257), 2026; [code](https://github.com/kolejnyy/rw-ensembles) | GPT-5.4 proposes Lean theorem reformulations; premise/goal bridge subgoals and Lean certificates establish both directions. The paper reports 5,726 certified miniF2F-rw variants and measures large representation sensitivity. | Closest precedent for proof-problem augmentation with LLM proposals, certificate gating, and paired evaluation. Generate a fixed Verus bridge between original and transformed contracts. | Lean theorem statements, with manual filtering and proof-model repair; its repository is a Lean evaluation stack, not a drop-in Verus validator. Its theorem-transfer notion also needs strengthening for changed spec-function definitions and trusted contexts. |
| [Trivet: LLVM Translation Validation Automated with Large Language Models and Lean](https://arxiv.org/html/2609.19583v1), submitted 2026-09-17 | Deterministically extracts source/target refinement theorem and typed proof scaffold; LLM fills transformation-specific holes or proposes a counterexample; Lean checks accepted verdicts. Paper reports 147/148 LLVM instances resolved. | Best architecture for a trusted pair-specific obligation builder, constrained proof holes, feedback loop, and rejection/counterexample path. | LLVM IR semantics and Lean kernel, not Verus source. Reported results do not transfer to VeruSAGE or Verus. |
| [LLMLift: Verified Code Transpilation with LLMs](https://arxiv.org/html/2406.03003v1), 2024 | LLM proposes target DSL program and proof/invariants; both are translated into an automated theorem prover obligation for all states/inputs. | Supports using an LLM for both candidate rewrite and certificate proof, rather than a closed rewrite catalogue. Separate candidate generation from formal admission. | Domain-specific lifting via a semantic IR; it is not a general Rust/Verus whole-file equivalence checker. |
| [Alive2](https://github.com/AliveToolkit/alive2/blob/master/README.md), PLDI 2021 | Checks each concrete LLVM source/target IR pair for refinement and can return counterexamples. | Translation-validation contract: the transformation generator is untrusted; each produced pair is checked. Useful for an eventual restricted executable/LLVM subset. | LLVM IR only; the README explicitly says interprocedural transformations are unsupported. It cannot certify changed Verus ghost specifications or whole dependency closures. |
| [ExVerus / ObfsBench](https://arxiv.org/html/2603.25810v2), 2026; [artifact](https://github.com/claudeyj/exverus) | LLM generates obfuscated verified/unverified Verus tasks; failed verified variants are repaired with original proof and Verus diagnostics; 266 verifiable tasks are reported. | Reuse proposal categories, repair loop, and paired task packaging. | The reported admission is transformed-endpoint verification; no per-pair bidirectional theorem-equivalence certificate is reported. This is an inference from the documented construction method, not a claim that all variants are inequivalent. |

## Synthesis for VeruSAGE

The right next architecture combines the first three papers rather than
limiting generation to predefined AST rules:

1. Freeze the original dependency closure, original task, trusted-construct
   inventory, and known verified endpoint. Let an LLM propose one changed spec
   function or contract and optionally a proof sketch. The model cannot edit
   the frozen checker template or certificate theorem statement.
2. A deterministic builder extracts old and new definitions into a separate
   certificate context and generates obligations. For a changed spec function,
   prove pointwise equality or extensional equality under identical arguments
   and frozen assumptions. For `requires A; ensures Q` versus `A'; Q'`, prove
   `Gamma |- A <==> A'` and `Gamma, A |- Q <==> Q'` separately. Changed
   invariants and `recommends` need their own explicit obligations or rejection.
3. The LLM may fill only proof steps or auxiliary lemmas that add no trust.
   Reject new `assume`, `admit`, `external_body`, `external_fn_specification`,
   weaker contracts, changed opaque/reveal/fuel behavior, and unresolved
   macros/attributes. Hash the exact source, candidate, template, proof, and
   pinned Verus/vstd/Z3 identity; independently re-run the checker.
4. Verify original endpoint, transformed endpoint, and certificate. A failed
   equivalence proof remains **unresolved**, not evidence of inequivalence;
   use a counterexample only when independently checked. Keep certificates and
   original proofs hidden from the proof-solving actor.
5. Measure three distinct quantities: semantic admission, verifier-level
   effect (VIR/AIR/SMT, triggers, resources), and actor solve rate at matched
   budget. An equivalent rewrite can change actor difficulty without changing
   mathematical truth. A verifier pass alone does not establish either
   equivalence or difficulty.

This permits free-form LLM proposals for **specification-level** changes before
building a rule for each rewrite. It does **not** make unrestricted Rust/Verus
whole-program equivalence automatic. Executable rewrites need relational
observational equivalence, including return, state, panic, and termination;
stateful and interprocedural transformations remain a later scope.

## Suggested first pilot

Use reviewed verified train endpoints only. Ask the model to rewrite one
`open spec fn` body in its frozen context, with no signature or `recommends`
change. The trusted builder creates a pointwise-equivalence lemma; LLM fills
the lemma body. Admit only pairs with unchanged trusted inventory, successful
three-way Verus runs, and exact hash/provenance binding. Include one deliberate
non-equivalent candidate as a negative control and report unresolved cases.
Then compare the actor-visible theorem and verifier representation with the
single-rule prototype before any paid proof-agent evaluation.

## Open limitations

- A certificate only proves the generated formal statement; source extraction
  and frozen-context fidelity are part of the trusted boundary and need tests.
- Verus uses SMT-backed verification rather than Lean's small proof kernel, so
  Trivet's kernel-level trust claim cannot be copied verbatim.
- `open`/`closed`/`opaque` visibility, triggers, recommend checks, macros,
  traits, and associated items complicate generalization beyond a restricted
  spec-function pilot.
- No retrieved work is a ready-made, full-context Verus source-to-source
  equivalence validator. Reusable code is currently strongest for Lean
  augmentation (`rw-ensembles`) and LLVM refinement (Alive2), not VeruSAGE.

No raw data, sealed input, or generated experiment run was modified.
