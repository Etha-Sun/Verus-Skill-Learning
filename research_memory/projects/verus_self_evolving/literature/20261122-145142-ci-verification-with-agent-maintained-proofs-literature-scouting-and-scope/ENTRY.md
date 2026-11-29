# CI verification with agent-maintained proofs: literature scouting and scope

Date: 2026-11-22. Status: scouting only, no experiments run, direction not yet
approved by the advisor.

## Scope

Question: can "formal verification as a CI/CD gate" (keep repo-level safety
properties across continuous merges; prove optimizations behaviour-preserving,
e.g. for AI infra) become a strong paper, and what should the research scope be?

Constraints set by the user: general rather than narrow; should address the
repeated-merge problem on GitHub; build on an existing semantic model (e.g. the
Linux process semantics behind the Anthropic/Theorem work, or the Zellic x86
model); do not invent a new IR.

Evidence quality: four parallel web-search passes (about 170 items). Most items
were confirmed from abstracts and search snippets only, not full text. The
pages fetched and read directly are marked [read]. Every number below must be
re-checked against the primary source before it is cited in a paper.

## Verdict

Yes, with a specific framing. Single-snapshot proof generation, function-level
equivalence checking, and one-off whole-binary proofs are all crowded. What no
one has published is verification that follows a repository through its stream
of pull requests: proof effort proportional to the change, old-vs-new
differential guarantees, and soundness under concurrent merges. All three
industrial binary-level efforts leave exactly this open, and the SIGPLAN blog
critique names it as the main weakness of the current approach.

Main risk is speed: Theorem, DeepMind, the KVerus authors and the Microsoft
Verus group are each one step away from this framing.

## Sources

### Seed efforts (binary + Linux process models, agent-written proofs)

| source | link | why it matters |
|---|---|---|
| Anthropic + Theorem, Oct 2026 [read] | https://www.anthropic.com/research/formal-verification | 239 OSS-Fuzz entry points, Rocq, RISC-V + Linux model; about 600k proof lines per target; hundreds of millions of tokens per hard proof; proofs pin one binary |
| Theorem LPS (rocq-linux-process-semantics) [read] | https://github.com/theorem-labs/rocq-linux-process-semantics | MIT; RV64GC + Linux 6.18; main statement `strong_universal_T` is already a two-binary trace equivalence; 45 CPU-min build; has CI |
| oss-verify-proofs | https://github.com/theorem-labs/oss-verify-proofs | Published proofs; reported as monolithic, lemmas shared only within a harness; no re-proof on upstream change |
| Theorem roadmap | https://theorem.dev/blog/verified-software-stack/ | Cost model (about $40 per KB of machine code); interface-level reuse is planned, not shown |
| Zellic + V12 x86-64 Lean model [read] | https://www.zellic.io/blog/x86-formal-verification-intro/ | Best reuse evidence (second program needed about 739 new lines); only model and proof terms are released, not proof sources or automation |
| DeepMind AlphaProof Code, Nov 2026 [read, first third] | https://google-deepmind.github.io/code-verification/ | Lean AArch64 Linux semantics with function-contract separation logic; 6.3M proof lines for libsignal; proofs tied to one SHA-256-pinned binary; spec guarded by held-out copy and mutants |
| Zilberstein, SIGPLAN blog, Nov 2026 [read] | https://blog.sigplan.org/2026/11/17/whats-going-on-with-program-verification/ | "any change to the code, the compiler, or build flags would require proof repair"; calls for compositional specs and source-level proofs |
| MachCSL (xv6 by agents) | https://arxiv.org/abs/2609.04043 | Iris over Sail RISC-V; documents agent cheating |

### Closest prior work (what each does not do)

| source | link | gap relative to our idea |
|---|---|---|
| KVerus, ASE 2026 [read abstract] | https://arxiv.org/abs/2605.03822 | Repo-level Verus agent, proofs merged into Asterinas, handles toolchain drift; not a CI gate, no PR-stream evaluation |
| Agentic Verified Optimization [read abstract] | https://arxiv.org/abs/2610.30188 | Agent proves faster rewrite equals original in Lean; code is ported to Lean and the port is only differentially tested; no PR stream |
| Partial Contracts Suffice | https://arxiv.org/abs/2607.10291 | LLM-inferred contracts + ESBMC patch regression verification; function-scale C, bounded, no merges |
| SafeMerge, OOPSLA 2018 | https://dl.acm.org/doi/10.1145/3276535 | Verified 3-way merge; Java intra-method, 52 cases, no LLM |
| SymDiff / Differential Assertion Checking | https://cs.stanford.edu/people/sharmar/pubs/dac.pdf | Right classical semantics for "no new assertion failures"; never combined with agent-written relational proofs |
| DiffKemp | https://github.com/diffkemp/diffkemp | Only repo-scale version-equivalence tool (Linux kernel); pattern-based, no proof artifact |
| SWE-Proof | https://arxiv.org/abs/2609.21190 | Formal specs for SWE-bench issues; offline oracle, no persistent proof base |
| CoqDev / PRISM / APE-Bench | https://arxiv.org/abs/2510.25103 | Commit-mined proof tasks; single commit, ITP libraries, no systems code or CI loop |
| RefactorProof | https://arxiv.org/abs/2610.36328 | Measures Lean proof survival under refactoring; no repair, small programs |
| Lean Pool | https://arxiv.org/abs/2609.25199 | Agents keep a proof archive green across Mathlib bumps; mathematics only |
| AWS s2n / AWS-LC / CBMC in CI | https://d1.awsstatic.com/Security/pdfs/Continuous_Formal_Verification_Of_Amazon_s2n.pdf | Real proof-gated CI; humans maintain proofs |
| Hickey, verification agents [read abstract] | https://arxiv.org/abs/2611.02285 | CI-gated zero-code-review vision; proposes a new verification IR (the route we want to avoid) |
| Passes Alone, Fails Together | https://arxiv.org/abs/2609.25396 | Parallel agent patches green alone, red together; test-graded only |

### AI-infra equivalence (crowded; use as a case study, not the framing)

TensorLean (Columbia + CertiK, about 2026-11-20, https://tensorlean.ai,
suggested by the user as a base): Lean 4 PTX semantics; compiled GPU kernels
checked against PyTorch-style tensor specs (race freedom, termination,
correctness within a floating-point tolerance); 149 kernel instances, 83
proved, 38 bugs; median about 10 minutes per kernel, mostly automation + SMT.
No CI integration, no re-verification after updates, no version-to-version
equivalence. Repository exists but is a placeholder (87 KB, no licence) and
the paper is not out, so it cannot be built on yet.

GPU kernel equivalence: Volta (2511.12638), Racer (2610.28429), DIRIGO
(2609.19611), LARK (2611.02028), ProofWright (2511.12294). Distributed-plan
graphs: TrainVerify (SOSP 2025, 2506.15961), Scalify (2509.10694), GraphGuard
(2508.09505), Aerify. Rewrite rules: TASO, TensorRight (POPL 2025), mlir-tv,
Alive2-based LLVM peephole work. All prove equality over reals or
uninterpreted functions; none works on framework PR diffs; none is a CI gate.

### Corrections found during scouting

- arXiv 2607.09366 (cited in the 2026-11-09 meeting note as rewriting with
  equivalence checking) is "Diversifying to Verify": LLM-generated task
  variants verified in Why3, equivalence only by tests.
- Anthropic "provable inference" (FlashProve) is a zkSNARK result, not
  optimization equivalence.

## Method Patterns

- Statement reuse without a new IR: LPS already phrases a theorem about two
  binaries. Old binary vs new binary is the same shape as plain vs ASan build.
- Old version as the specification (regression verification, DAC, 2610.30188):
  removes the need to write specs for refactor and optimization PRs.
- Differential rather than absolute properties: most PRs intend a behaviour
  change, so the property is "invariants kept, and behaviour unchanged outside
  the declared delta".
- Function-contract boundaries make proofs diff-local (DeepMind separation
  logic; Verus modular verification; RVT bottom-up equivalence).
- Gate integrity mechanisms that already exist: held-out spec plus comparator,
  mutation testing of specs, satisfiability checks on hypotheses, penalties
  for patching the program.

## Takeaways For This Project

Proposed framing: change-proportional verification for pull-request streams.

Research questions:
1. How much proof does a real PR break, at source level (Verus repos) and at
   binary level (recompile and diff)? No public data exists.
2. Can an agent keep the repair cost proportional to the diff rather than the
   repo, by reusing the parent proof and re-proving only behind changed
   contracts?
3. For optimization and refactor PRs, can old-vs-new equivalence be proved
   directly on an existing model (LPS two-binary statement at binary level;
   refinement lemmas in Verus at source level)?
4. Merges: when do two independently certified PRs compose without re-proof,
   and what must the merge queue re-check otherwise?
5. Gate integrity: stop the agent weakening specs or adding assumes; separate
   SMT flakiness from real breakage; bound latency and cost per PR.

Why this group: existing Verus agent harness and data; the exact proof-cost
metric from the proof-time study maps directly onto a per-PR budget and onto
flakiness detection.

Foundations (no new IR): Verus as the cheap source tier where proofs already
exist; LPS as the language-agnostic binary tier; DeepMind's Lean AArch64 stack
as a possible second binary target.

Cheap pilots before committing:
- Replay commit histories of Verus projects (Asterinas vostd, Anvil,
  Atmosphere, verify-rust-std) with the parent commit's proofs; report
  breakage per commit.
- Build LPS; take the smallest target in oss-verify-proofs, rebuild at the
  next upstream commits, measure binary diff size and which lemmas survive.

## Gaps / Risks

- Binary diff amplification: a small source change can move layout, inlining
  and register allocation across the whole binary. The LPS coverage condition
  (no source execution reaches an unmodeled state) may also need whole-program
  reasoning. Both must be measured in the pilot before the binary tier is
  promised.
- Budget: whole-binary proofs cost hundreds of millions of tokens; the plan
  only works if relational proofs between adjacent versions are far cheaper.
  Unproven.
- Competition: an unconfirmed report of a Microsoft/GitHub Next
  "Proof-Driven Development Kit" (Verus proof as merge condition, Oct 2026)
  needs checking first.
- Benchmark size: Verus project histories may be short.
- Not yet read in full: KVerus v2, 2610.30188, 2607.10291, SafeMerge, the
  Anthropic appendix PDF, the remaining two thirds of the DeepMind page.

## Pilot results (2026-11-22)

Scripts: `scripts/ci_pilot/`. Outputs: run directory
`ci-verification-pilot-20261122/` under the local run root (not committed).
All numbers are pilot-scale and the line classifier is a formatting heuristic.

### Source tier: churn statistics (no toolchain needed)

Per first-parent commit, changed lines labelled exec / spec / proof.

| repo | commits touching Verus files | proof/exec churned lines | commits editing exec lines of existing fns | of those, also editing proof lines |
|---|---|---|---|---|
| Asterinas vostd (since 2025-01) | 548 | 5.88 | 327 | 279 (85%) |
| Anvil | 621 | 4.93 | 254 | 149 (59%) |
| Atmosphere | 256 | 1.46 | 147 | 86 (59%) |

### Source tier: replay with proof edits reverted (vostd)

Method: for commit C, revert every diff hunk that only touches proof lines of
functions that already existed in the parent, then run `cargo dv verify`.
Full verification of ostd takes about 2 minutes on this machine.

- Rust 1.100 window (5 commits, Verus rebuilt as of 2026-11-19): all 5
  baselines pass. 3 commits have no proof edit to existing functions. 2 do,
  and with those edits reverted both fail to compile: the old proofs reference
  spec functions or ghost parameters the commit removed or changed.
- Verifier drift dominates: vostd tracks Verus main. With today's Verus, a
  3-day-old vostd commit no longer compiles (vstd removed an axiom group on
  2026-11-20; the newest vostd commit exists only to follow that).
- Rust 1.99.1 window (14 commits): baselines fail even with upstream Verus of
  the same day plus the one Asterinas fork patch (the newest has about 16 real
  verification errors in range_alloc.rs). The fork state at each date cannot
  be reconstructed from the rebased fork branch. Not resolved; stopped here.
- On vostd no commit gave the "old proofs still pass" or "SMT verification
  fails" outcome; the Anvil replay below does.

### Source tier: replay on Anvil (pinned verifier)

Anvil's CI pinned Verus release 0.2025.11.30.840fa61 from 2025-12-10 to
2026-04-15: 74 commits, 63 touching `src`. Same method as above, run with
that release binary; verify targets are the `./build.sh` lines of each
commit's own ci.yml (up to 7 targets). 59 of 63 commits finished when this
was written (the other 4 were still running; results append to the run
directory).

| kind of commit (heuristic) | n | no proof edit to existing fns | old proofs still pass | compile fails | verification fails | baseline fails |
|---|---|---|---|---|---|---|
| edits exec lines of existing fns | 23 | 7 | 0 | 10 | 5 | 1 |
| changes spec or lemma statements only | 28 | 11 | 1 | 12 | 4 | 0 |
| other (no Verus line change) | 8 | 8 | 0 | 0 | 0 | 0 |

Reading: 58 of 59 baselines reproduce, so a pinned verifier makes the replay
workable. Of the 32 commits that edit proofs of existing functions and have a
green baseline, 31 fail once those edits are reverted (22 at compile time
because old proofs reference changed or removed definitions, 9 with real
verification errors, mostly a single failing obligation); 1 still passes.
Among commits editing existing exec code, 7 of 23 needed no proof edit.
Caveats: Anvil is mostly spec and proof (TLA-style liveness), so "exec" is a
small share and the commit-kind labels are noisy; a reverted hunk can be new
proof development rather than a repair, so "fails when reverted" is an upper
bound on breakage caused by the change.

### Binary tier: cJSON, 9 adjacent upstream commit pairs

Built with Theorem's oss-verify builder (riscv64, musl, plain build; 150
functions, about 62 KB of .text), with the normal link and with the builder's
`--base-layout` append mode, which keeps unchanged functions at their base
addresses.

| case | pairs | normal link | append mode |
|---|---|---|---|
| no reachable machine code changed | 6 | all 150 functions byte-identical | same |
| one function changed | 2 | 129-135 functions moved, 3-6 fully stable | 0 moved, 147 stable, 2 relinked |
| read-only data grew, no code change | 1 | all 150 moved | falls back, all 150 moved |

Reading: most upstream commits do not touch the verified machine code at all;
when one function changes, a normal link relocates about 88% of functions but
Theorem's append mode confines the change to 3 functions. Layout stability is
therefore already being solved by Theorem; what is left open is the proof
side (re-prove only the changed function and its callers).

### Consequences for the plan

- Verifier and standard-library drift is a third source of proof breakage
  besides code changes and merges; it belongs in the research questions.
- A PR-stream benchmark on Verus repos must pin a verifier per commit. vostd
  does not record one; CI logs or Anvil/verify-rust-std may.
- The binary tier is more feasible than feared, given append-mode builds.

## Update 2026-11-23: deep related-work pass (academic, industry, Aug-Nov 2026)

Three parallel searches plus spot checks of primary sources. No published work
replays real commit/release histories of verified systems code with the
commit's proof edits reverted, asks an agent to re-verify or report a
violation, and measures cost against change size. Window is closing.

Nearest (checked = abstract opened by me):
- EquiVM, Lazaropoulos & Paraskevopoulou, arXiv 2607.26306 [checked]: Lean
  EVM refinement proofs; abstract says proofs are "repaired in a fraction of
  the original time when the source or the compiler configuration changes";
  per subagent, one contract and ~4 commits. Kills "first LLM proof repair
  across commits".
- APE-Bench 2504.19110, PRISM (ITP 2023), CoqDev 2510.25103: commit-mined
  proof tasks (Mathlib/Coq). Kills "first commit-mined proof benchmark".
- SWE-Proof 2609.21190: real PRs + per-task specs, no carried proof base.
- KVerus 2605.03822: "proof generation is also proof maintenance", but
  evolution = Verus toolchain drift.
- RefactorProof 2610.36328: synthetic refactors, stability only, no repair cost.
- Agentic proof harness engineering 2610.23241: CBMC + agent across
  revisions, 3 cases (curl, libuv).
- SeVerus 2611.07194 [checked], VerusWeave 2611.00287, VeruSAGE 2512.18436:
  snapshot Verus benchmarks; no commit history stated. Same Lisbon/Porto group
  for SeVerus/VerusWeave: likely fast followers.
- BMC in practice 2611.19267 [checked]: CBMC/Kani empirical study; abstract
  names no projects and does not study evolution.
- Lean Pool 2609.25199 [checked]: AI-maintained math archive; abstract gives
  no numbers (95/97 figure unverified).

Industry:
- MSR + GitHub Next PDD Kit (research preview, 2026-10-21; MSR blog
  2026-11-05) [checked via search]: intent -> Verus spec -> agent code+proof;
  pdd-ship adds Verus to CI so a broken proof fails the build. Automatic repair
  on later PRs not shown. Biggest competitive risk.
- Harmonic Aristotle for code (2026-10-27) [checked via search]: "proves it on
  every commit"; properties proved/refuted with counterexample. No
  incremental or cost-vs-diff story shown.
- Theorem + Anthropic (Oct 2026), DeepMind AlphaProof Code (Nov 2026), Zellic:
  single-binary proofs; maintenance not shown; Theorem promises periodic
  updates, no method published.
- mlkem-native already selects proofs in PR/merge-queue CI by a file-level
  dependency map (deps.yml: C sources, transitive headers, Makefiles); full
  run on release/** [checked README]. This is a production baseline for our
  goto-diff skip rule; compare against it.
- AWS s2n continuous verification (CAV 2018), CBMC workflow (ICSE-SEIP 2020),
  Cedar: proofs gated in CI, humans repair.
- DARPA PROVERS: FY2026 budget lists "proof maintenance and repair
  capabilities at a cost that is proportionate to code change" and
  quantitative models of that [checked via search snippet of budget book].
  Funded teams (CMU Parno/Heule et al., BAE) will publish on this.

Defensible claim: first benchmark + evaluation of release-stream proof
maintenance on real verified systems/security code across two verifier
paradigms (Verus/SMT, CBMC/BMC), outcomes re-verified or violation, cost vs
change size, with integrity gates and history-leakage control. Avoid "first
LLM proof repair across commits" and "first commit-mined proof benchmark".
