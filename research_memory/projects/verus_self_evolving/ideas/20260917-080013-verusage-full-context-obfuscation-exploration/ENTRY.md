# VeruSAGE full-context obfuscation exploration

## Metadata

- project: verus_self_evolving
- kind: ideas
- created_at: 2026-09-17T08:00:13
- status: active research plan; no transformed task or live result yet

## Scope and question

This branch is for obfuscation research. The earlier hindsight-rescue and
eight-trace batching proposal is historical, not the active experiment here.
The question is whether a VeruSAGE proof-repair agent or learned skill relies
on surface cues in the whole extracted task context: target, specifications,
helper contracts, types, comments, and file labels. Measure robustness under
verified transformations before claiming that obfuscation yields useful
training data. Keep the fixed train/val/test groups and original sources intact.

## Evidence and transfer from ExVerus

ExVerus ObfsBench generated 266 obfuscated verified/unverified pairs from
VerusBench. Its published categories include identifier renaming, dead
variables, instruction substitution, dead code, opaque predicates, and
redundant/equivalent branches. The paper's generation prompt also suggests
quantifier, arithmetic, representation, and abstraction rewrites. The verified
variant was repaired when needed. This is a useful transformation catalogue,
but the paper does not describe a formal certificate that every transformed
specification is equivalent to its source specification. A fresh verification
pass only proves the transformed claim.

VeruSAGE-Bench extracts each target with dependencies into a standalone file.
Its study reports 849 tasks from eight systems (nine project slices), averaging
947 lines per verified task, 496 lines of specification, and 2.4 helper lemmas;
loops are rare. In the fixed local split, an IronKV set_map_union input has
11 lines, an Anvil Library tla_exists_and_equality input has 85, and one Anvil
Controller liveness input has 4,316. The AL input exposes TempPred, tla_exists,
valid, witness choice, and helper contracts outside its empty target body.
Its File comments also reveal original module roles. Renaming only target
locals would leave much of the semantic and retrieval signal untouched. This
is an inference from task structure, not an observed robustness result.

## Transformation ladder

Apply one family at a time, then selected compositions. Each variant needs an
inverse map, deterministic seed, parent task ID, source/output hashes, changed
symbol inventory, and checker results. Keep official vstd and trusted tooling
outside the transformed source.

| Level | Transformation | Scope and acceptance evidence |
|---|---|---|
| L0 | Layout control | Change whitespace and formatting only; keep comments unchanged. Normalized AST must remain identical. Report token and length effects separately. |
| L1 | Capture-avoiding renaming | Compare target-local renaming with all user-defined symbols in the standalone dependency closure: spec/proof functions, types, fields, parameters, and references. Compare neutral with misleading names. Inverse-renamed AST must equal the source AST. |
| L2 | Context-cue masking | Anonymize actor-visible File comments, task basename, path, and prompt labels while retaining hidden stable IDs for scoring. Source AST and actor access profile must remain fixed; audit visible side files and diagnostics for leaks. |
| L3 | Proof-context structure | Reorder independent declarations or add small, proved irrelevant helper facts to test dependency selection. Use a length-matched control. Keep original contracts and add no new trusted axiom or external body. |
| L4 | Equivalent logic | Factor/unfactor predicates or rewrite quantifiers and implications across target/helper contracts only with machine-checked two-way equivalence under the same assumptions. |
| L5 | Executable control/data flow | Apply ExVerus-style substitution or branch reshaping only to tasks with executable targets and evidence for equal public behavior, including panics. |

L1-L2 are the first substantive VeruSAGE tests. L3-L5 are gated extensions.
The current fixture consists of standalone dependency extractions: whole-file
closure obfuscation must not be described as a verified upstream project-wide
rewrite. A project-wide rewrite requires original source and dependency-aware
validation as separate future work.

## Generation route: PL controls and ExVerus-style proposals

Use syntax-aware, capture-avoiding transformations for L0-L2. Binding and
resolution information must drive renaming; token substitution can rename the
wrong occurrence or capture a variable. Parsing, round-trip inverse mapping,
type checking, and dual verification are independent gates. These PL methods
are proposed, not implemented or run yet.

For richer L3-L5 exploration, follow ExVerus's useful generate-and-filter
pattern: provide examples and a specific transformation family to a generator,
produce matched verified/unverified variants, repair a failed transformed
verified proof using the original proof in the offline construction step, and
filter the pair. Add a stricter VeruSAGE gate: preservation of target and
dependency contracts must be certified separately from verification of the
transformed file. The original proof and inverse map must never enter the
repair actor's evaluation workspace. Do not mix transformation families in the
first pilot; otherwise the source of a robustness change is unclear.

## Pilot contract

1. Choose task-disjoint examples only from the fixed train split, stratified
   across IR, AL, and AC, including at least one large AC context. Count
   original tasks, not generated variants, as independent units. Do not tune
   on the recurring fixed test-20.
2. Transform a known verified endpoint and its unverified input with the same
   map. Keep both originals read-only. Renaming and reordering need reversible
   AST evidence; changed specs need bidirectional equivalence. Verus/Lynette
   pass alone is insufficient. Reject variants that become trivially verified
   without proof or add assume, admit, external_body, axioms, weakened
   contracts, or answer-bearing comments.
3. Run the same actor and fixed skill or blank condition, verifier release,
   tool/context access, wall-time and token budget, and sampling policy on
   clean and transformed versions. Start with L0-L2 paired diagnostics.
   Report independent Verus+Lynette solve rate, complete-ledger tokens, time
   to first verified proof, verifier calls, and per-task paired deltas.
   Record prompt length and diagnostic differences to separate cost from
   reasoning difficulty.
4. Only after the task fixture is valid, compare clean-trained and
   obfuscated-trained skills on task-disjoint clean/obfuscated evaluation.
   An obfuscated-only gain that harms clean tasks is not a general improvement.
   All variants of a source task remain in one split.

The next bounded deliverable is a dry-run manifest and validator for a small
train-only L0-L2 sample, then a paired robustness pilot. No model or optimizer
call was made in this review. Interpret a clean-to-obfuscated drop as surface
cue dependence. Alpha-renaming alone cannot establish memorization; a
behavioral memorization claim needs a separately validated semantics-changing
counterfactual, outside this initial obfuscation experiment.

## Sources and local anchors

- ExVerus paper, ObfsBench construction and prompt:
  https://arxiv.org/pdf/2603.25810
- ExVerus artifact, category list and examples:
  https://github.com/claudeyj/exverus/tree/master/Benchmarks/Obfuscated_Verusbench
- VeruSAGE paper, benchmark extraction and task characteristics:
  https://arxiv.org/pdf/2512.18436
- ClassEval-Obf, graduated name perturbations:
  https://arxiv.org/pdf/2510.03178
- Behavioral distinction between robustness and harmful memorization:
  https://arxiv.org/pdf/2503.02296
- Immutable local split contract:
  fixed-claude-stratified-80-seed20260814/README.md
- Prior two-task continuation study:
  docs/deepseekv4pro-augmentation-20260911/README.md

## Decision

Proceed with whole-standalone-context L0-L2 obfuscation as a train-only,
task-paired robustness study. Treat L3-L5 as gated extensions. Do not combine
this branch with hindsight hints, rescue-pair generation, or SkillOpt batch
curriculum. No raw benchmark, sealed data, historical run, or generated output
was modified in this review.
