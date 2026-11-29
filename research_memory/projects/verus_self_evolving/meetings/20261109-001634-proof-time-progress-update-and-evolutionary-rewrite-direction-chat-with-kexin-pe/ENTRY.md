# Proof-time progress update and evolutionary rewrite direction (chat with Kexin Pei)

## Metadata

- project: `verus_self_evolving`
- kind: `meetings`
- created_at: `2026-11-09T00:16:34`
- format: group chat, the user posted a progress update and Kexin Pei
  (advisor) replied; summary only, no transcript
- status: `direction_accepted_proof_evolution_pilot_running`
- related: `../../notes/20261107-135058-proof-time-as-metric-and-skill-learning-reward-stage-summary-report/ENTRY.md`,
  `../../experiments/20261106-160045-verus-proof-time-measurement-and-proof-speed-learning-study/ENTRY.md`

## What the user reported

- Measured all 800+ tasks. Only 12% spend more than 1 s in the solver; the 68
  above 2 s are the "heavy set", the rest the "light set". Longest is 142 s.
- Search pruning saves 22% (heavy) and 4% (light). Pruning as an agent skill
  saves 13% (heavy) and 5% (light) at 24% / 40% more agent time.
- Card learning (rules skill, target solver time only): light solve rate 64%
  -> 71%, cost -3%; heavy 64% -> 60%, cost +3%. Framed as "cards are not
  universally effective across light and heavy".
- Motivation: influence the model implicitly so it picks a cheap proof route
  from the start instead of writing heavy proofs and pruning.
- Same-task verified proofs differ by median 1.6x (up to 9.7x) on 9 heavy
  tasks, 1.1x on 52 light tasks.
- Metric is Z3 rlimit (deterministic step count, <0.5% variation vs 5-18% for
  seconds), so machine load does not affect it.

## Advisor feedback

1. **Self-evolve the proofs, AlphaEvolve-style** (OpenEvolve is the public
   implementation). Instead of relying on sampled pruning, broaden the space
   of rewrites of existing proofs, keep any that still pass the verifier, and
   learn skills from the before/after pairs of useful rewrites. The
   evolutionary algorithm matters because it keeps the population diverse.
2. Asked how our proof versions were obtained. Answer: independent sampling
   from the program only (program -> proof), not program + proof1 -> proof2.
   The user noted that independent trajectories differ a lot, which makes
   pairs hard to learn from. Implication: our pairs are not rewrites, so the
   learning signal mixes many differences; evolutionary rewrites would give
   small, attributable before/after diffs.
3. Was surprised that cards made the heavy set "so much worse".
4. **Rewrite the program, not only the proof**, so it becomes easier to
   prove, with semantic-equivalence checking to keep the rewrite valid
   (K framework KEQ: runtimeverification.com blog "semantic equivalence with
   the K framework"). Evidence it is feasible: Yu and Martins, "Diversifying
   to Verify: When Task-Equivalent Programs Differ in Verifiability",
   arXiv 2607.09366 (Why3; 73 tasks, 292 implementation variants; at least
   one variant verifies for 67% of tasks; task equivalence there is by
   generated tests, not formal checking). Idea: internalize valid code
   rewrites as skills. The user's first reaction: equivalence checking is
   itself hard.
5. Light tasks may be too noisy (machine load?); heavy tasks feel more
   meaningful. The user agreed heavy is more meaningful but argued light
   results are also valid because rlimit is load-independent.

## Follow-up in the same thread (2026-11-09 afternoon to 2026-11-16)

- KEQ (K framework) is likely not applicable to Verusage: it checks
  equivalence of executable Rust via rustc MIR, while Verus erases ghost code,
  requires and ensures before MIR, and Verusage relies on `external_body`
  trusted functions to make system proofs single-file. Other limits: loops
  are fully unrolled, Rust semantics incomplete, scalability. The user did
  get KEQ to check equivalence of obfuscated vs original VerusBench code (no
  external lemmas) in about 1 min.
- arXiv 2607.09366 (Yu and Martins): the four implementation variants
  (array/list x recursive/loop) are fixed up front and their equivalence is
  assumed; the spec is fixed per task. Main finding: recursive versions are
  easier to verify than loops. The advisor found this somewhat trivial and
  noted equivalence is the hard part for broader variants.
- **Advisor's conclusion: in our setting equivalence does not matter. As long
  as the program and spec stay fixed, the proof can be transformed
  arbitrarily as long as the verifier passes.** So proof rewriting comes
  first; program rewriting is deferred.
- 2026-11-16: the advisor asked for an update and asked how AlphaEvolve is
  implemented (OpenEvolve?) and whether interesting rewrites were found;
  the user replied that evolution on the heavy set is in progress. 

## Corrections to carry forward

- "Heavy so much worse" overstates the data: heavy rules cost 1.036x (n.s.,
  9 paired tasks) and 15/25 vs 16/25 solves. The correct reading is "no
  effect on heavy", not "harm". Light 51 -> 57 solves is also n.s. (p=0.27).
- Light-task noise is not machine noise (rlimit is deterministic). It is
  solution-path variance across agent runs (median 1.04-1.06x within a
  condition) plus tiny absolute costs (milliseconds).
- Existing rewrite-style data already exists and should seed the evolution
  design: the DeepSeek optimizer (program + proof -> proof2, 4 rounds,
  0.956 on light train) and the search pruning edits (heavy 0.781).

## Decision / Next Step

- Candidate next experiment (not started; needs the user's approval and
  written expectations): evolutionary proof rewriting on heavy tasks.
  Population = verified proofs per task; mutation = LLM rewrite given
  program + parent proof (+ its per-function cost); fitness = exact rlimit
  with verification as a hard constraint; keep diversity (e.g. islands or
  MAP-Elites over strategy features). Every accepted child gives a
  parent -> child pair with a small diff for skill learning.
- Program rewriting with equivalence checking is a larger, separate
  direction; Verus would need an equivalence argument (or the spec itself
  as the contract, since specs stay fixed). Check feasibility before
  committing.
