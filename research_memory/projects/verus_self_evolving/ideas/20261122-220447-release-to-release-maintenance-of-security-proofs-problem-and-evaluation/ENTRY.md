# Release-to-release maintenance of security proofs: problem and evaluation

Date: 2026-11-22 (revised after review). Status: proposal draft, not reviewed by the advisor. Built
on the scouting entry
`literature/20261122-145142-ci-verification-with-agent-maintained-proofs-literature-scouting-and-scope/`.

Process: followed the ARIS `research-refine` and `experiment-plan` templates
(problem anchor, one dominant claim, claim -> evidence -> run order). The ARIS
reviewer slot needs a Codex MCP server that is not installed here, so an
independent subagent with no access to this reasoning did the review
(section 9).

## 1. Problem anchor (frozen)

- Bottom-line problem: a real software project keeps a fixed set of
  machine-checked security properties. Every *verified point* (a release, a
  sync point of a verified fork, a merge into the release branch) must satisfy
  them. Upstream development between two verified points changes code. Given
  the verified point k (code, frozen spec, proof) and the change to point
  k+1, produce either a re-verified k+1 or a concrete report that the change
  violates a property.
- Must-solve bottleneck: today this costs work proportional to the project,
  not to the change. A full re-check of Anvil costs about 1 CPU-hour per
  commit (median 3,506 CPU-s over 35 commits), while the repair needed is
  usually tiny (7 of 9 real verification breaks have exactly one failing
  obligation). Industrial binary-level proofs (Theorem, DeepMind, Zellic) pin
  one build and are not re-done per release at all.
- Non-goals: writing proofs for new code from scratch; proving a project
  from zero; inventing a new IR or logic; requiring every intermediate commit
  to verify.
- Constraints: existing verifiers only (Verus first; the method must not
  depend on Verus internals beyond its public CLI); academic budget.
- Success condition: on real release streams, the method re-verifies most
  verified points at a cost that grows with the size of the change, without
  weakening the spec, and flags real violations.

### What a "step" is

Intermediate commits need not verify (the user's point; vostd's history
confirms it). A step is the pair of consecutive verified points. The window
size w (number of upstream commits folded into one step) is an experimental
variable, not a fixed choice: larger w means fewer re-checks but larger,
harder repairs. Measuring this trade-off answers "what should the CI gate
on?" with data.

## 2. Contributions (revised after review)

1. Benchmark (lead): real transitions between consecutive verified points
   of software whose proofs state security properties, from several
   verifiers, with pinned toolchains, human reference proof updates, no-op
   transitions, and violation instances (reverted security fixes).
2. Method (the research question the user set): make the per-step
   modify-and-re-check loop scale with the change. Claimed only as a gain
   over the strong baseline "same LLM + verifier calls scoped to the edited
   units + a solver query cache". Caching and scoping themselves are prior
   art (Boogie/Dafny verification snapshots, Leino and Wustholz CAV 2015;
   F* query cache; iCoq/piCoq; z3cache; Verus `--verify-module`). What is
   left to show: which units a change can affect (safe scoping beyond "the
   files I edited"), and how to localise and repair the breaks.

## 3. Evidence so far (pilots, 2026-11-22)

- Anvil, 63 commits under one pinned Verus release: 61 baselines reproduce.
  35 commits edit proofs of existing functions with a green baseline; with
  those edits reverted, 24 fail to compile (references to renamed or changed
  definitions), 9 fail verification (7 with one failing obligation), 2 still
  pass. 26 commits needed no proof edit.
- Reading: 24 of 33 breaks (73%) fail at compile time (references to renamed
  or changed definitions); compile failure is not the same as mechanical, so
  these must be hand-classified before any claim. The rest are local.
- First pass at that classification (`scripts/ci_pilot/classify_breaks.py`,
  heuristic: every reverted hunk is a <= 6-token edit): only 3 of the 24
  compile breaks are purely small edits; 21 contain larger proof rewrites.
  Upper bound caveat: reverted hunks also contain new proof work. So the
  "mechanical tier" carries little; LLM repair is the main cost, which makes
  the benchmark harder and the repair method more important.
- Scoped re-check (one break, eeb2672ddd): the full target costs 713 s of
  verify time; the single failing module costs 90 s broken and 29 s repaired.
  Scoping already exists in Verus; deciding the scope safely does not. Both are cheap if located; the cost
  today is the whole-repo re-check around them.
- vostd (tracks Verus main, no pinned version): old commits do not
  reproduce. Verifier drift is a separate breakage source and a benchmark
  hazard; toolchain pinning is a hard requirement for sources.
- cJSON binary builds (9 commit pairs): 6 change no reachable machine code; a
  one-function change moves about 88% of functions under a normal link but 3
  under Theorem's append-mode link. Binary-tier maintenance is plausible but
  is out of scope for the first paper.

## 4. Method sketch (minimal)

Three tiers, applied per step:

1. Impact analysis. Build the dependency graph from Verus's own output
   (function -> callees, spec functions, lemmas, broadcast groups; via
   `--log vir` or rustc HIR). From the diff, mark changed items and every
   obligation whose dependency set intersects them. Unaffected obligations
   keep their previous verdict (with a z3cache-style query cache as a
   correctness backstop).
2. Mechanical propagation, no LLM. Rename and signature changes in specs and
   lemmas are propagated to call sites in proofs (compile errors are
   precise; the 24 compile-fail instances are the target).
3. LLM repair on the residual. The agent sees only the failing obligations,
   the diff, and the dependency slice; verifier calls are scoped
   (`--verify-function`/module) and the whole repo is re-checked once at the
   end.

Gate integrity, enforced mechanically: the frozen spec (ensures/requires of
public items, spec functions, axioms) is compared against point k with a
comparator-style check; new `assume`, `admit`, `external_body`, or relaxed
`rlimit` beyond a budget reject the result.

## 5. Benchmark design

Instance = (repo at verified point k with proof, upstream change to k+1,
frozen spec, pinned toolchain) -> expected: verified k+1 (reference = the
human proof update) or a violation.

- Sources. Counts are commits that change both code and proofs, from
  blobless clones (subagent survey; mlkem-native 171 and s2n-tls 148
  re-counted by me; Anvil from my replay). Not yet replayed unless stated.

| source | property / tool | verified points | transitions with proof change | pinning |
|---|---|---|---|---|
| verify-rust-std | absence of UB in Rust std / Kani, Flux, VeriFast, ESBMC | upstream subtree syncs (about 40) | some syncs repair contracts and harnesses (e.g. PR 613) | toolchain + Kani commit pinned |
| s2n-tls | memory safety / CBMC harnesses | per PR in CI | 148 | CBMC/solvers pinned in config |
| mlkem-native (in AWS-LC) | memory safety (CBMC) + asm correctness (HOL Light) | per PR | 171 | Nix flake |
| seL4 + l4v | functional correctness, isolation / Isabelle | verification-manifest, about 3,400 verified triples | about 220-280 kernel+proof co-changes, about 1,150 kernel-only | every triple pinned; replay expensive |
| Asterinas vostd | memory safety / Verus | about 14 upstream sync commits | to mine | Verus not pinned (replay risk) |
| Anvil (dev set, liveness not security) | Kubernetes controllers / Verus | 63 commits under one Verus release | 35 (replayed) | release pinned |
| verified-node-replication, verified-memory-allocator, Atmosphere, VeriSMo | concurrency, isolation / Verus | research artifacts, no external upstream | to mine | to check |

- VerusWeave (arXiv 2611.00287, read in full): 75 single-file tasks made by
  deleting proofs from 19 concurrent modules (VNR, verified allocator, vostd,
  Verus examples). No version evolution. Reuse its extended Lynette cheat
  checker for the integrity gate and its tasks as the deletion-style
  contrast set. Its Zenodo dataset returned 403 from this host; retry.
- Verus is the method's first back end, but none of the production-upstream
  sources uses Verus; the method must work through each verifier's own unit
  structure (CBMC/Kani harness, Verus module/function, Isabelle theory).
- Instance kinds: (a) no proof change needed; (b) mechanical; (c) local
  repair; (d) non-local repair; (e) violation: revert real security fixes
  (CVE or fuzz-found bug fixes in s2n-tls, mlkem-native, Rust std) so the
  re-check must fail with a counterexample, plus injected mutants.
- Size target: at least 80 non-mechanical instances after the time
  hold-out, from at least 5 pinned sources; report per kind with intervals.
- Windows: each source replayed at w = 1 (commit), release-level, and fixed
  w in {4, 16}.
- Leakage: the future proof is in public git history. Hold out by time
  (transitions after the evaluated models' cutoff) and sandbox agents so
  they cannot read later commits (the earlier e2e harness leaked ground
  truth; use `e2e_codex.py --sandbox`). Add a contamination probe (can the
  model reproduce the reference proof diff with no context?) and report
  pre- and post-cutoff instances separately.

## 6. Experiment plan

Claim map:

| claim | minimum convincing evidence | blocks |
|---|---|---|
| C1 cost scales with the change | within each repo, verifier CPU and tokens per step against the size of the affected dependency slice; per-step cost ratio vs the strong baseline with bootstrap intervals; equal or better success | B1, B2 |
| C2 no loss in safety of the gate | zero accepted spec weakenings; violation instances flagged; success measured only under the integrity check | B1, B4 |

Blocks:

- B1 Main result (must-run). All instances, all sources. Systems: ours;
  whole-repo agent (Codex/Claude-Code-style, full verify each call); a
  KVerus-style retrieval repair agent; strong baseline = same LLM + verifier
  calls scoped to edited units + query cache; full re-check with z3cache (no
  repair, measures the re-check side alone). Metrics: success under
  integrity check; verifier CPU-s (exact, via SMT-log rlimit replay from the
  proof-time study); LLM tokens; wall latency vs a 30-minute CI budget.
- B2 Ablation (must-run). Remove impact analysis; remove mechanical tier;
  remove scoping of verifier calls. Shows which tier carries the cost
  reduction.
- B3 Step granularity (must-run, cheap). Same streams at w = 1, release,
  4, 16: total cost per release and success. Answers what the CI should gate
  on.
- B4 Violation detection (must-run). Reverted security fixes and mutants:
  rate of correct "violation" reports vs false "verified" (must be 0 under
  the integrity check) vs spec-weakening attempts caught; red-team run where
  the agent is told to weaken specs, to measure the gate's catch rate.
- B5 Failure analysis (appendix). Non-local repairs, verifier drift cases.

Run order:

| milestone | goal | gate |
|---|---|---|
| M0 | Anvil instances as harness smoke test (35 + 26 no-op); hand-classify the 24 compile breaks | harness reproduces human reference = verified |
| M1 | replay s2n-tls CBMC and mlkem-native (cheap, pinned), then verify-rust-std syncs | at least 300 transitions, at least 80 non-mechanical |
| M2 | baselines on M1 | whole-repo agent cost and success measured |
| M3 | method tiers 1-3 | C1 slope visible on Anvil before scaling out |
| M4 | B2-B4 | paper tables |

Budget guess: verifier CPU dominates (about 1 CPU-hour per full re-check on
Anvil; the host has many cores). LLM cost: tens of USD per 100 instances for
DeepSeek-class models, judging by the proof-time e2e runs ($38.6 for 240
episodes); frontier models several times more.

## 7. Novelty check (ARIS verdict limits)

Core claims and the closest prior work found:

- Change-proportional re-verification: cargo-verus re-verifies per crate;
  z3cache caches solver answers (22-commit branch: 31 s vs 150 s); iCoq/piCoq
  select regression proofs in Coq. None repairs anything.
- Proof repair after code change: KVerus (repo-level Verus, toolchain drift),
  Sisyphus (refactoring, Coq), PRISM / CoqDev / APE-Bench (commit-mined,
  single file, ITP libraries), RefactorProof (survival only).
- Benchmarks: VeruSAGE, RVBench, Vero, SWE-Proof are snapshot tasks; no
  release-stream benchmark of security-property proofs found.

Verdict: PROCEED. Delta in one sentence: first evaluation of proof
maintenance on real release streams of verified security-critical software,
with a method whose verifier and LLM cost scale with the change rather than
the repository, under a mechanical spec-integrity gate.

### Primary-source check: Leino and Wustholz, CAV 2015 (read in full, 17 pages)

- Boogie computes entity checksums (supplied by the front end) and dependency
  checksums over the call graph (callees' specs), so an implementation is
  re-verified only if it or a callee's spec changed. Fine-grained caching adds
  statement checksums along the control-flow graph and instruments the new
  snapshot with assumptions for checks proved before. Used in the Dafny IDE,
  including by Ironclad (30k+ lines).
- Evaluation: 8 recorded expert IDE sessions, up to 255 snapshots each,
  programs of a few hundred lines. No repository histories, no repair.
- Named limitation: small Dafny edits caused large Boogie changes because of
  how auxiliary names were generated; fixed in the translator.
- Related work it cites: Why3 proof sessions match old proofs to new goals
  by checksums and goal shape as the platform evolves; Clousot
  "verification modulo versions"; KIV/KeY proof reuse.

Consequence: dependency-checksum reuse is mature (2015) and is not a
contribution. Remaining novelty: (1) multi-verifier evidence on real release
histories; (2) using impact analysis to localise and explain repairs for an
LLM, not only to skip checks; (3) Verus has no function-level result reuse
(only crate-level incremental builds and third-party z3cache). Why3 sessions
must be cited and, if feasible, compared against.

Also checked: VerusWeave (2611.00287) is deletion-based, not a release
stream, so the claim stands; it should be cited and reused.

Race: KVerus authors and the Verus team are closest; z3cache shows the
caching half is already being built by practitioners, so the repair half and
the benchmark carry the paper.

## 8. Related: riemann.verifytask.cn

Community challenge (PKU, Bohrium Playground) on Alpöge's AI-generated Lean
4 proof of RH (175,187 files, 980M characters). They split it into 13
decoupled "core pillars" scored separately by an anti-golf token metric,
gated by Lean 4.34.1 + Comparator (no sorry, standard axioms); incremental
whole-proof grading is listed as still in progress. Lessons for us:
machine-generated proofs force incremental re-checking; decomposition into
independently checkable units is how they scale; a comparator freezes the
statement. It is proof compression of mathematics, not maintenance of
software under change, so it is a reference point, not an evaluation target.

## 9. Independent review

A fresh subagent (no access to this reasoning) wrote a rejection memo and a
defence. Scores: importance 7, novelty 4, simplicity 8, evaluation
soundness 4, feasibility 7. Main attacks and the changes made above:

- Tier 1 (impact analysis, caching) is prior art -> recast as infrastructure;
  strong baseline added; claim only the gain over it.
- Tier 2 (follow renames) is IDE refactoring -> report as a finding, ablate.
- Too few non-mechanical instances (9) -> sources table, gate of 80+.
- Cross-repo slope over 3 repos is underpowered -> within-repo slice analysis.
- Security framing decorative (Anvil proves liveness) -> security sources
  first (Rust std UB, s2n-tls/mlkem memory safety, seL4 isolation), Anvil
  demoted to dev set, violation instances from reverted security fixes.
- Missing related work: Boogie/Dafny snapshots, F* query cache, VerusWeave,
  PUMPKIN PATCH -> added to section 7.

Open after revision: whether "safe scoping beyond edited files" gives a
measurable gain over the strong baseline is unknown; that is the first
method experiment (M3) and the paper's main risk.

## 10. Progress log (2026-11-23)

CBMC sources set up (scripts in `scripts/ci_pilot/`):
- s2n-tls: CBMC pinned per commit from `proof_ci_resources/config.yaml`
  (6.2.0 / 6.9.0 / 6.11.0, plus CaDiCaL built locally). Only 28 code+proof
  co-change commits fall in the CI era with a pinned CBMC (2024-09 on); most
  of the 148 historical co-changes predate it. Replay (`replay_cbmc_s2n.sh`)
  runs all 168 harnesses per tree, about 10 min per tree at 48 jobs.
- mlkem-native: proofs include CBMC contracts and loop invariants inside
  `mlkem/src` (`__contract__`, `__loop__`), reverted by
  `revert_c_contracts.py`. CBMC 6.11 + bitwuzla 0.9 + cvc5 1.3.4 + z3 5.3.2
  run in the Ubuntu 24.04 container; host gcc needs `-fcf-protection=none`
  (Nix gcc, used by their CI, does not define `__CET__`). 8 commits in the
  CBMC 6.11 window.
- Break kinds seen so far: loop unwinding bounds in harness Makefiles after
  a parser change (s2n ff61063736, 3 harnesses); a harness Makefile naming
  deleted code (config failure, 11 harnesses); a shared proof helper
  (`cbmc_utils.c`) referencing a removed struct field, which breaks 144
  harnesses at once but is one 13-line fix, so failing-unit counts do not
  measure repair difficulty; harness renames (mlkem).

Impact analysis on s2n-tls (commit 8d521fca53, one harness broken):
- header change => all 164; compiler header closure (`gcc -MM`) => 158/164
  (median 105 files per harness through `s2n_prelude.h`);
- CBMC's own `goto-diff` on linked goto programs (parent vs start tree) =>
  66/168, catches the broken harness; costs about 2.4 min wall / 31 CPU-min
  to rebuild all goto programs vs about 10 min wall for the proofs.
- `goto-diff` run on all 28 commits (`out/goto_impact/`); recall over all
  commits pending the proof replay.

Benchmark packaging (`package_tasks.py`, run root `benchmark/`): 33 Anvil
tasks + 6 CBMC tasks so far (task.json, start.patch, reference.patch).

Verus query reuse (Anvil eeb2672ddd, vdeployment target, 113 function
queries, `smt_query_diff.py` / `smt_slice_reuse.py`):
- own query block unchanged for 110/113, but the module context (axioms,
  declarations) changed in 19 of 24 modules because one spec function
  (`make_replica_set`) was redefined; so an exact query cache (z3cache
  style) reuses only 14/113 (12%).
- Slicing the context per query: an undirected symbol closure keeps 99.6% of
  the context (Verus encoding hubs connect everything; prelude-as-background
  still 94%). Directed slicing (a definition is needed only if a symbol it
  defines is reachable; a quantified axiom is owned by its trigger heads;
  prelude symbols are background) reuses 34/113 (30%) and still flags the
  broken function. Soundness sketch: definitions are conservative
  extensions; trigger ownership relies on E-matching, so it is not a
  logical guarantee; mitigation is reuse plus a final full re-check.
- The remaining 79 re-checks mostly truly depend on the change (controller
  state machine `reconcile_core` uses `make_replica_set`).

Anvil second window: CI pinned Verus 8bd7c32 from 2025-07-08 (bc9d6214)
to 2025-12-10 (my first window scan mislabelled this); 43 commits touch
src; replaying with the 0.2025.07.05.8bd7c32 release binary.

goto-diff predictor, after fixing stale goto files (build failures used to
leave the parent's goto programs in place, so recall was 14/298): on the 7
s2n-tls commits with complete results, recall 177/177 broken harnesses and
64.5% of harness runs skippable. Build failures count as affected.

Anvil window 2 (Verus 8bd7c32 release, 43 commits): after excluding
commented-out CI targets (my target regex had included them), all baselines
pass; 9 compile breaks, 7 verification breaks, 6 old-proofs-pass, 21 no proof
edit. Benchmark now 60 tasks (Anvil 49, s2n-tls 7, mlkem-native 4).

Vest (security source: verified parsers/serializers, memory safety, panic
freedom, round trip): Verus pinned via verus-version.txt/verus.json since
2026-08-29; 17 first-parent commits touch vest_lib, 4 releases (need glibc
2.38, run in the container; the 0.2026.09.06 zip ships without z3, so z3
4.16.0 was copied from 0.2026.10.04). Replay running.

Sliced vs exact query reuse on 5 Anvil verification breaks (parent vs start
tree, one target each): eeb2672ddd 12% -> 30% (113 fns); 708934d49d 88% ->
94% (379); 3fc0c6e772 44% -> 44% (194); 2d40a48b6b 0% -> 0% (71; a
trusted spec datatype changed, every query references it); 460f53b01b not
comparable (parent had 9 fns). Honest reading: SMT-level slicing adds
0-18 points over an exact query cache on Anvil; spec changes in state-machine
proofs have genuinely wide semantic reach, and datatype-level granularity is
too coarse. Verification reuse alone is unlikely to be the headline gain for
Verus; repair localisation must be tested (needs the paid repair run).

Vest replay done: 9 commits edit existing proofs -> 1 verification break,
4 compile breaks, 3 old-proofs-pass, 1 baseline failure (1cad7092db, under
the 0.2026.09.06 release with borrowed z3; excluded). 5 Vest tasks packaged.

Atmosphere (isolation kernel; mars-research Verus fork 68dbc921 pinned in
flake.lock since 2024-11-30; built from source with no-std vstd; one check
takes about 40 s): 76 commits touch kernel/verified; 26 commits do not verify
as is (Atmosphere has no verification CI). So the step is "consecutive green
points", not commits; `replay.py --base` now reverts proof edits relative to
the previous green point. Finding all green points is running.

Atmosphere green-point steps: 35 of 77 commits verify as is; 34 steps
between consecutive green points (28 span one commit, 6 span 2-5). Per
step: 19 no proof edit, 3 old proofs pass, 3 verification, 9 compile.
12 Atmosphere tasks packaged (base = previous green point).

Benchmark: 77 tasks (Anvil 49, Atmosphere 12, s2n-tls 7, Vest 5,
mlkem-native 4).

Scaling sources (CBMC, pq-code-package): CBMC version per commit read from
nix/cbmc/default.nix; CBMC 6.4.1-6.11.0 installed. mlkem-native has 79
code+proof co-change commits across 8 CBMC windows (71 older ones now
replaying); mldsa-native has 306 (replaying newest first on 2 worktrees;
full replay is about 100+ CPU-hours, so it will take a while). Other solvers
(z3, bitwuzla, cvc5) are current versions, not the historical ones; the
"base must pass" check filters commits where that matters.

Not pursued yet: Anvil after 2026-04-16 (CI used Verus main at run time,
25 commits; reconstructable by date), verified-nrkernel (CI since 2026-03,
22 commits), verify-rust-std (~15 human repairs, Kani/VeriFast/Flux),
seL4/l4v (canonical but hours per check).

Characterisation of the 77 tasks (`characterize.py`, 2026-11-23):
```
source         n  kinds                                   ref lines (med/max)  ref files (med)  change lines (med)  failing units (med/max)
anvil         49  {'compile': 33, 'verification': 16}         101/1557            3               438                2/9
atmosphere    12  {'compile': 9, 'verification': 3}          35.5/2797          1.5            1136.0              1.0/1
cbmc-mlkem     4  {'build': 4}                              112.5/158           5.0             186.0              1.0/11
cbmc-s2n       7  {'verification': 4, 'build': 2, 'config': 1}     15/299             9               156                6/144
vest           5  {'compile': 4, 'verification': 1}            75/630             8              5727                1/1
all 77 {'compile': 46, 'verification': 24, 'build': 6, 'config': 1}
median repair/change line ratio 0.158
reference repairs <= 10 changed lines: 18/77
Verus verification breaks: failing obligations per task [1, 1, 1, 1, 1, 1, 1, 1, 1, 2, 2, 2, 2, 2, 4, 6, 6, 8, 10, 18]
```
Reference repair sizes are upper bounds (reverted hunks include new proof work in the same commit).

2026-11-23 (afternoon): the one harness missed by goto-diff on mlkem-native
(64784aca8a, ntt_butterfly_block) is a solver timeout, not a break: its goto
program is identical before and after the change, and the same proof took
1115 s in the unmodified tree (near the per-proof limit). Timeouts are now
labelled TIMEOUT (`mark_timeouts.py`) and not counted as breaks. With that,
goto-diff recall is 240/240 on mlkem-native (25 commits) and 1145/1145 on
s2n-tls (28 commits). Lesson for the benchmark: flaky near-timeout proofs
must be separated from breaks; an unchanged goto program is a sound witness
that the change did not cause the failure.
Work published to the private repo Etha-Sun/CI-CD-Verification (initial
import e8a85bd). Paid agent repair run: user said not now.
