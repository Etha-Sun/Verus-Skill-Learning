# Evolutionary proof rewriting on heavy tasks for cost-skill learning: design

## Metadata

- project: `verus_self_evolving`
- kind: `experiments`
- created_at: `2026-11-09T00:19:11`
- status: `evocards_e2e_done_negative`
- motivating meeting: `../../meetings/20261109-001634-proof-time-progress-update-and-evolutionary-rewrite-direction-chat-with-kexin-pe/ENTRY.md`
- builds on: `../20261106-160045-verus-proof-time-measurement-and-proof-speed-learning-study/ENTRY.md`
- reuses: `smt_replay.py` (exact cost), `proof_guard.py` (proof-only check),
  `speed_search.py` (deterministic edits), `optimize_proof.py` (DeepSeek
  calls)

## Question

1. Can evolutionary rewriting (program + parent proof -> child proof,
   verifier as a hard filter, exact rlimit as fitness) make heavy proofs
   cheaper than pruning alone (search 0.781 on human heavy proofs)?
2. Do the accepted parent -> child pairs, which have small attributable
   diffs, teach a skill that transfers to held-out heavy tasks, where
   independent-sample pairs did not?

Why this differs from what failed before: earlier pairs were independent
samples (program -> proof), so two proofs differed in many places and the
learned cards could not tell which change mattered. Rewrite pairs isolate one
change against a fixed parent.

## Tasks and splits

- Heavy set: 68 tasks (human-proof SMT > 2 s).
- Held out, never evolved: the 10 heavy-e2e test tasks (7 OS, 3 NR), fixed on
  2026-11-07, plus the 4 heavy tasks inside the 80-task fixture (so test-20
  stays untouched).
- Evolution pool: the remaining 54 (OS 23, NR 20, AC 11). Drop tasks whose
  seed proof takes more than 35 s or fails the guard; expect about 45.
- Seeds per task: the human proof, its search-pruned version, and any
  verified DeepSeek proofs (9 tasks have 4-10).

## Evolution loop (per task)

- Population: verified proofs with exact cost. Keep diversity with a small
  MAP-Elites grid (number of helper lemmas added x proof-region size bucket)
  and 2 islands (human-seeded and DeepSeek-seeded) with rare migration.
- Parent selection: 70% best-in-cell, 30% random cell.
- Mutation operators (each child records which one produced it):
  - `cost_guided`: LLM sees program, parent proof, per-function rlimit and
    top quantifier/definition instantiation counts; asked for a cheaper proof
    of the same functions.
  - `restructure`: LLM asked to prove the costly function with a different
    strategy (e.g. helper lemmas, different lemma calls, case structure),
    without the cost table, to explore beyond pruning.
  - `crossover`: LLM sees the parent and one "inspiration" proof from another
    cell and combines their cheaper parts.
  - `prune` (no LLM): one greedy pass of `speed_search` deletions and spinoff
    toggles, so pruning is inside the loop as a baseline operator.
- Edits are returned as search/replace blocks on the proof region; the child
  must pass `proof_guard` and verify on seed 0, then exact cost is measured.
  Survivors entering the elite archive are re-verified on seeds 1 and 2.
- Budget: pilot 2 tasks x 20 children; main about 40 children per task.
- Every child is logged: parent id, operator, diff, verified or failure
  kind, cost per function, QI summary.

## Pair extraction and skill learning

- Pairs: each verified child vs its parent. Improving if the cost ratio is
  0.9 or lower, worsening if 1.1 or higher, neutral otherwise. Failed children
  are kept as "breaks the proof" evidence.
- Learning: cluster pairs by diff type (deletion, helper-lemma extraction,
  lemma swap, decomposition of a predicate, case-split change, spinoff, other).
  A card is allowed only if its edit type improves cost on at least 3 tasks
  and its improving pairs outnumber worsening pairs of the same type by 2:1
  over ALL pairs, not only extremes (lesson from the pair-card audit).
- Cards are written as rewrite guidance: "when you see X in a verified proof,
  rewrite to Y".

## Evaluation (held-out 10 heavy tasks)

- Primary, low-noise: one-shot rewrite eval. Start from fixed verified proofs
  of each held-out task (human proof, plus DeepSeek proofs where they exist);
  DeepSeek rewrites each once with vs without the cards, 3 repeats. Metric:
  paired cost ratio of verified rewrites, plus the share of rewrites that
  still verify. Same starting proof removes path variance.
- Secondary: compare against `speed_search` on the same proofs, so a card
  effect is not just rediscovered pruning.
- Optional, later: end-to-end solving with the cards, only if the rewrite
  eval shows an effect, because earlier e2e tests had only 4-9 paired tasks.

## Expectations, written before running

- Child verify rate about 30-50% for LLM operators on heavy proofs (the
  earlier optimizer failed many rounds); `prune` almost always verifies.
- Evolution beats pruning modestly: per-task best about 0.65-0.75 of the
  seed's cost (geomean) vs 0.78 for search.
- Most improving pairs will still be deletions; strategy-level changes
  (helper lemmas, different lemmas) will be under 25% of improving pairs but
  carry the largest single savings.
- Rewrite eval with cards: about 0.90-0.95 vs no cards on held-out tasks.
  A null result is plausible; a result above 1.0 would mean the cards push
  harmful rewrites.
- Program rewriting (advisor's second idea) is out of scope here.

## Cost estimate

- Pilot: 2 tasks x 20 children, about 40 DeepSeek calls, about $2-4, about
  1 h wall (verification is 3-30 s per call plus replay).
- Main: about 45 tasks x 40 children, about 1,500 LLM calls (some are
  `prune` with no LLM), about $40-70 at off-peak pricing, about 6-10 h with
  8 parallel workers.
- Rewrite eval: 10 tasks x about 3 starting proofs x 2 arms x 3 repeats,
  about 180 calls, about $6-10.

## Open decisions for the user

1. Implementation: the advisor asked to use open-source tooling, so the
   default is now OpenEvolve (public AlphaEvolve implementation, Apache-2.0;
   `pip install openevolve`, needs the user's OK to install). Fit, checked
   against its README and configuration docs on 2026-11-09:
   - The evaluator is a Python function, so it can wrap `proof_guard`,
     Verus verification and `smt_replay`. Score = seed cost / child cost,
     0 if the child fails the guard or does not verify.
   - `feature_dimensions` accepts custom metrics from the evaluator, so the
     MAP-Elites grid can use helper-lemma count and proof size.
   - Islands, inspiration programs (our `crossover`), SEARCH/REPLACE diffs,
     prompt template variations (our `restructure` vs `cost_guided`) and
     artifact feedback (per-function cost and Verus errors in the next
     prompt) are built in.
   - Gaps: one initial program per run (one run per task, seeded with the
     human proof; extra seeds need manual database setup); no non-LLM
     `prune` operator (run pruning separately as the baseline); heavy files
     are 4-5k lines, so either raise the code-length limit and pay for long
     prompts, or evolve only the proof region and let the evaluator splice
     it back, putting the needed spec definitions in the system prompt.
   - A small in-repo loop remains the fallback if these gaps block the pilot.
2. Approve the pilot (about $2-4) before the main run.

## Infrastructure (2026-11-09)

- OpenEvolve 0.4.1 installed in a separate venv
  (`~/.cache/verus-skill/venvs/openevolve`), not in the repo.
- `scripts/proof_time/evolve/prepare.py`: per task, template = task source
  with the target fn replaced by a marker; seeds = proof regions of the human
  proof, its search-pruned version and the cheapest DeepSeek proof (one per
  island); each seed is spliced back, guard-checked and verified; writes the
  OpenEvolve config (DeepSeek V4 Pro effort high, 3 islands, features
  `helpers` x `region_lines`, evolution trace with code).
- `scripts/proof_time/evolve/evaluator.py`: splice, guard, verify, exact
  region rlimit; score = human cost / cost, 0 on failure; artifacts carry the
  per-function cost profile or the Verus error blocks.
- Evolved program = proof region only; the full file goes once into the
  system message (constant per task, so DeepSeek prefix caching applies).
- Pilot tasks prepared (all seeds verify after splicing):
  - run_blocked_thread: human 8.70M, pruned 3.98M, best DeepSeek 4.30M.
  - shootdown: human 9.69M, pruned 9.69M (search found nothing), best
    DeepSeek 1.20M.
- Evaluator smoke test (no LLM): the human seed scores 1.0; an exec-code edit
  is rejected by the guard; `assert(false)` returns the Verus error block.

## Result: pilot (2026-11-17)

Setup: OpenEvolve, DeepSeek V4 Pro effort high, 2 tasks x 20 iterations,
4 parallel, 3 islands (human / DeepSeek best / pruned). Run dir
`$RUN/evolve_pilot/<task>/` (trace.jsonl with prompts and code,
eval_log.jsonl). A 2-iteration smoke run came first (pipeline OK).

| | run_blocked_thread (OS) | shootdown (NR) |
|---|---|---|
| seeds (human / pruned / DeepSeek) | 8.70M / 3.98M / 4.30M | 9.69M / 9.69M / 1.20M |
| children verified | 14/20 (4 failed verify, 2 guard) | 19/20 |
| best child evolved from the human line | 6.16M (0.708 of human) | 6.28M (0.649) |
| search pruning on the human proof | 0.458 | 1.000 (nothing found) |
| best overall vs best seed | 3.98M = pruned seed, no gain | 1.20M = DeepSeek seed, no gain |
| exact duplicates / copies of a seed | 4 / 4 | 3 / 1 |

- Verify rate 33/40 = 82%, above the expected 30-50%: most edits are small.
- Beyond pruning: on shootdown the human proof is 9 lines (reveal + two
  broadcast lemmas) and deletion search finds nothing. The LLM dropped the
  `next_preserves_inv` broadcast and the reveal and instead asserted the 4
  conjuncts of `s1.inv(c)` the goal needs (9.69M -> 6.28M). Deleting alone
  fails; deleting plus exposing the needed facts works. Moving those facts
  into a helper lemma made it worse (6.28M -> 10.11M, 1.61x).
- run_blocked: replacing the `container_no_change_to_tree_fields_imply_wf`
  lemma call with frame equalities (`=~=` on perms, old wf) gave 7.85M ->
  6.16M (0.785); adding `spinoff_prover` + one queue assert gave 0.902.
- No child beat the best seed on either task: the island starting from the
  cheap DeepSeek proof (1.20M) only produced 1.20-1.90M; the pruned island
  produced 4.3-5.1M.
- Waste: 12/40 children are exact duplicates or copies of a seed. Failed
  programs are sometimes picked as parents and the LLM just reverts to a
  seed. The same rewrite (6.28M, 6.16M) was rediscovered several times.
- Cost: balance 2448.97 -> 2443.85, $5.12 for 42 calls, about $0.12 per
  call (about 23k completion tokens per call, mostly reasoning; about 12 min
  per call). The main run as designed (about 1,800 calls) would be about
  $220, not $40-70.

Against expectations: verify rate higher than expected; per-task best vs
seed did not improve (expected 0.65-0.75 of the seed, got 1.0 vs the best
seed, 0.65-0.71 vs the human proof); strategy-level edits did appear
(drop broadcast + expose conjuncts; lemma call -> frame equalities).

Fixes before a main run: dedupe children (skip LLM-reproduced seeds and
exact duplicates, do not pick failed programs as parents), lower reasoning
effort or cap tokens to cut cost, and decide whether fitness should be
relative to the parent so islands starting from cheap seeds still get
pressure.

## Result: pilot 2, greedy parent selection (2026-11-17)

Change (`scripts/proof_time/evolve/run.py`, wraps `openevolve-run`): parents
only from verified, deduplicated programs, pooled across islands; 90% from
the 3 cheapest (weights 0.5/0.3/0.2), 10% from the rest; the parent's earlier
children (diff + outcome) are added to its artifacts as `already_tried`.
Same tasks, model, effort, 20 iterations each. Output in
`$RUN/evolve_pilot/<task>/pilot2/`; pilot 1 moved to `pilot1/`.

| | run_blocked_thread | shootdown |
|---|---|---|
| best seed | 3.98M (pruned) | 1.20M (DeepSeek) |
| children verified | 16/20 | 14/20 |
| best child | 3.98M (= seed) | 1.205M (= seed) |
| children cheaper than their parent, excluding copies of a seed | 0 | 0 (1 from the human proof: 9.69M -> 6.92M) |
| copies of a seed (reverts) | 0 | 4 |

- No gain over the best seed on either task: every rewrite of a cheap
  proof was more expensive (1.03x to 2.5x).
- The edits mostly ADD facts: on run_blocked 13 of 16 verified children of
  the pruned proof add asserts, and all cost more; on shootdown children add
  up to 35 asserts or extra helper lemmas (1.07x to 1.62x). The model's prior
  "spell out more facts to help the solver" holds for the bloated human
  proofs (pilot 1, 0.65-0.71) but hurts on proofs that are already lean.
- Pruned and best-sampled proofs look like local optima for LLM rewriting
  at this budget; deletion search reaches them, LLM edits do not go below.
- Cost: $2.52 (2443.75 -> 2441.23), about $0.06 per call (shorter answers
  than pilot 1).

Implications: the improving pairs come from rewriting unoptimized proofs
(human or first-sample proofs), which is also the realistic use case (a
proof already written, make it cheaper). Rewriting the cheapest known proof
mainly yields "adding asserts to a lean proof costs more" pairs, which are a
useful negative lesson but not new savings. Do not put that lesson in the
evolution prompt, since it is what the cards should learn.

## Run 3: evolve from human proofs only (design and expectations, 2026-11-17)

- Approved by the user ("Evolve from human proofs").
- Tasks: 20 of the 30 heavy-e2e pool tasks that are neither held-out test,
  fixture, nor piloted. Rule: all 4 NR, the 6 AC and 10 OS with the largest
  human-proof rlimit. List in `$RUN/evolve_human_tasks.txt`.
- Population starts from the human proof only (one island); the pruned and
  best DeepSeek proofs are measured as references, not seeds. Greedy parent
  selection from `run.py`; DeepSeek V4 Pro effort high; 20 iterations per
  task, 4 parallel per task, 5 tasks at a time. Output
  `$RUN/evolve_human/<task>/`.
- Compare: per-task best evolved cost / human cost vs search pruning
  (`search_heavy/<task>/final.json` ratio).
- Expectations, written before running:
  - verify rate about 75-85%;
  - per-task best vs human geomean about 0.70 (pilot 1: 0.65-0.71);
  - beats pruning on about a third of tasks, mostly where pruning finds
    little (ratio >= 0.9, 10 of the 20); loses where pruning is strong
    (<= 0.6);
  - about 3-5 distinct improving pairs (ratio <= 0.9) per task, 60-100
    in total; most are deletions or "drop a broadcast/lemma and assert the
    needed facts"; added-assert children on lean parents mostly worsen;
  - cost about $25-50 (400 calls at $0.06-0.12), about 5 h.
- Run notes (2026-11-18):
  - `tlb_inv` skipped: its human proof fails right after splicing.
  - The first batch was killed when the agent session ended, after 3 of 19
    tasks; partial runs are archived in `<task>/killed_partial/`. Relaunched
    detached (setsid nohup). The done check now uses the trace length,
    because a killed run still writes `best/`.
  - Real cost was about $0.20 per call: AC prompts average 45k tokens and
    completions 28k. The full 19 tasks would cost about $85, so at the
    user's request the run was capped at 12 tasks (6 AC, 3 NR, 3 OS:
    new_endpoint, new_thread, send_pages). The other 7 OS tasks were moved
    to `$RUN/evolve_human_deferred/` (prepared, not run). Expected total
    about $50. The 2 pilot tasks add human-seeded data from pilot 1.

## Run 3 analysis: how the big drops happened (2026-11-18, first 8 tasks)

Script: `scripts/proof_time/evolve/analyze.py` (pairs in
`$RUN/evolve_analysis/pairs.jsonl`, per-task log in `summary.txt`).

Overall (8 tasks, 159 children): 82 verified (52%, below the expected
75-85%), 77 failed (68 verification, 9 guard). Of the verified: 37 improve
(<= 0.9x parent), 24 neutral, 21 worse (>= 1.1x). 26 of the 37 improvements
are rewrites of the human proof itself. The path from the human proof to the
best child is 1-2 steps on every task; 4 of 8 tasks were within 5% of their
final best after the first 4 children, the others needed up to iteration 16.

How the large drops were made:

1. Trim the invariant bundle (AC, the main lever there). AC liveness/safety
   proofs build `stronger_next` / `invariant` as a conjunction of many
   `Cluster::...` invariants, each with a `lemma_always_*` call and a
   `lift_state(...)` argument to `combine_spec_entails_always_n!`. Dropping
   the conjuncts the goal does not use (and their lemma calls and macro
   arguments) gave guarantee 0.29x in one step (-25 lines), create_pod 0.705x
   (-12 lines, no additions), garbage_collector 0.566x of its parent.
   Statement-level pruning cannot do this: the units are conjuncts inside a
   closure and macro arguments, not statements.
2. Drop whole unneeded case arms, e.g. the `APIServerStep` arm with its
   `assert forall ... by` in guarantee and interferes_with_itself.
3. Scope axiom-like lemma calls to the branch that needs them:
   `marshal_preserves_integrity()` x3 moved from the top of the proof into
   the controller-step case only (interferes_with_itself, 0.42x together with
   a split into 2 per-step-kind helper lemmas with minimal `requires`).
4. Opposite direction on NR concurrent_trs_no_lock (0.026x, 57M -> 1.5M,
   found independently 3 times): the human proof is 25 lines and relies on
   `broadcast use to_rl1::next_refines` inside one big `assert forall ... by`.
   The rewrite ADDS 190-270 lines: per-level helper lemmas
   (`lemma_rl1_next_preserves_pml4`, rl3, os step), each `spinoff_prover`,
   with an explicit `match` over the step kind. Just moving the `by` body
   into one spinoff helper with `step` as a parameter already gave 0.295x.
5. Non-monotone paths: on ok_resp and garbage_collector the best child
   descends from a child that was WORSE than the human proof (2.2x and
   1.12x): first a helper-lemma split, then trimming its context. Keeping
   worse verified children as parents mattered on 2 of 8 tasks.

Unifying view: cost follows the size of each SMT query's context, not proof
length. AC proofs carry too much context (trim it); the NR proof put
everything into one automated query (split it into small isolated queries).
Pilot 1 shootdown fits too (drop a broadcast lemma, assert the 4 needed
conjuncts).

Risks: edits that drop invariant conjuncts were tried 96 times: 27 improve,
11 neutral, 16 worse, 42 fail. Which conjuncts are unnecessary is task
specific; dropping a used one either breaks the proof or makes Z3 work
harder. Rewrites are not small: improving pairs have median +10/-20 lines
and bundle several edits, so a pair alone does not attribute the gain.
Next step for attribution: split each improving diff into hunks and measure
each hunk alone and in leave-one-out (no LLM, verification only).

Transferable vs task-specific:
- Transferable as guidance: minimize per-query context; for AC-style
  temporal proofs, start the invariant bundle minimal and add conjuncts only
  on failure; scope `marshal_preserves_integrity`/broadcasts/reveals to the
  case that needs them; delete case arms whose goal is trivial; for
  state-machine refinement proofs relying on broadcast + one big forall,
  choose the step and split per step kind into spinoff helper lemmas; do not
  pad lean proofs with asserts (pilot 2).
- Task-specific: which conjuncts and lemmas are unnecessary, the specific
  facts to assert, the per-step helper statements, and the size of the gain
  (35x on concurrent_trs is a property of that proof).

## Run 3 final result (12 tasks, 2026-11-18)

| task | evolution / human | pruning / human | verified children | verifier wall human -> best |
|---|---|---|---|---|
| NR concurrent_trs_no_lock | 0.026 | 0.416 | 12/19 | 25.6s -> 1.5s |
| AC guarantee_condition_holds | 0.213 | 0.425 | 18/20 | 7.8s -> 3.2s |
| NR inv_allocated_mem | 0.236 | 0.941 | 15/20 | 9.9s -> 2.6s |
| AC interferes_with_itself | 0.406 | 0.977 | 14/20 | 5.4s -> 2.5s |
| OS new_thread | 0.433 | 0.616 | 13/20 | 13.5s -> 6.1s |
| OS send_pages | 0.685 | 0.940 | 6/20 | 6.4s -> 4.3s |
| AC send_create_pod_req | 0.705 | 0.821 | 9/20 | 5.9s -> 4.1s |
| AC ok_resp..to_done | 0.833 | 0.974 | 18/20 | 4.3s -> 3.0s |
| NR next_step_refines_hl_next_step | 0.898 | 0.915 | 1/20 | 8.7s -> 8.7s |
| AC send_delete_pod_req | 0.864 | 0.866 | 2/20 | 6.9s -> 5.5s |
| AC garbage_collector | 0.636 | 0.566 | 8/20 | 28.4s -> 16.2s |
| OS new_endpoint | 0.731 | 0.680 | 19/20 | 13.4s -> 9.5s |

- Geomean 0.424 (evolution) vs 0.730 (pruning); evolution better on 9,
  tie on 1, worse on 2. The 2 losses are the 2 tasks where pruning is strong
  (0.566, 0.680), as expected. Verify rate 135/239 = 56% (expected 75-85%).
- Wall times are single runs under different machine load; only a sanity
  check of the rlimit ratios.
- Spend: 2441.15 -> 2396.88, $44.3 for run 3 including the killed partial
  runs (cap decision: about $50).
- Against expectations: geomean 0.42 vs expected 0.70; beats pruning on 9/12
  vs expected about a third.

## Hunk ablation (first 8 tasks, 2026-11-18)

Script `scripts/proof_time/evolve/ablate.py`: every improving pair
(<= 0.9x parent, 37 distinct) is split into edit groups (changed-line runs,
unioned when they share a specific identifier, so an invariant's conjunct,
`lemma_always_*` call and `lift_state` argument form one group). Each group
is measured alone (parent + group) and leave-one-out (child - group).
Results: `$RUN/evolve_analysis/ablation.jsonl`, `ablation_summary.txt`.

- 125 groups: 53 work alone and leave-one-out, 40 fail alone (coupled to
  another group), 24 fail leave-one-out, 8 pairs are a single group.
  In 14 of 29 multi-group pairs one group alone gives >= 70% of the gain.
- Correction to the earlier reading of guarantee: the gain does NOT come from
  trimming the invariant bundle. Dropping the two conjuncts alone is 1.09x
  (worse). The gain comes from (a) deleting the whole `Step::APIServerStep`
  match arm with its `assert forall` (alone 0.305x) and (b) deleting the
  `marshal_preserves_integrity()` calls (alone 0.309x). (a) and (b) are
  substitutes, not additive (together 0.407x in it5).
- Invariant-conjunct removal is conjunct specific: dropping
  `vrs_in_ongoing_reconciles_does_not_have_deletion_timestamp` 0.843x
  (create_pod) and 0.887x (ok_resp); dropping `desired_state_is` and others
  0.740x (ok_resp); dropping `every_in_flight_msg_has_unique_id` carries 96%
  of the garbage_collector gain; but dropping `req_drop_disabled` +
  `pod_monkey_disabled` is 1.187x and `there_is_the_controller_state` +
  `crash_disabled` 1.145x (worse).
- The same deletion can help or hurt depending on the rest of the proof:
  deleting the APIServerStep arm is 0.729x in interferes it2 but 1.222x in
  it3.
- Adding targeted instance facts helps in a large quantified proof
  (garbage_collector: two asserts about owner reference and uid, 0.900x and
  0.802x alone), so "do not add asserts" only holds for lean proofs.
- Structural rewrites are all-or-nothing single groups: the per-step helper
  lemma splits (interferes 0.42x, 0.51x; guarantee 0.257x; concurrent_trs
  0.027-0.295x) cannot be decomposed into smaller verified steps.
- next_step_refines: 12 groups, most fail alone; not attributable.

What pruning missed: `speed_search` only deletes `assert`, `assert forall`,
`assert ... by`, `reveal`, `broadcast use` and adds `spinoff_prover`. It
never deletes lemma-call statements, whole match arms, or conjuncts inside
closures/macro arguments; deleting the `assert forall` inside the
APIServerStep arm fails while deleting the whole arm works. Several of the
atomic wins above (marshal calls, match arms, single conjuncts) are
deterministic deletions, so an extended pruning search could capture part of
the evolution gain without an LLM; the helper-lemma restructurings cannot.

Atomic, attributable pairs for skill learning: the alone-verified groups
(53 + 8 single) with their cost ratio; positive and negative examples of
the same edit type (conjunct removal, arm removal) exist, so cards must
state conditions, not just the edit.

## Hunk ablation, last 4 tasks (2026-11-18)

Results `$RUN/evolve_analysis/b/ablation.jsonl` and `ablation_summary.txt`.
24 improving pairs, 128 edit groups; 117 groups verify both alone and
leave-one-out (OS/NR proofs are much less coupled than AC). In 16 of 22
multi-group pairs one group alone gives >= 70% of the gain (first 8 tasks:
14 of 29).

Atomic edits that carry the gain:
- send_pages: delete `assert(self.wf())` (0.745x, 0.861x alone), the
  "assert a large predicate the goal does not need" pattern from the
  2026-11-08 case study, now confirmed by ablation.
- new_endpoint: delete `seq_push_lemma` / `seq_push_unique_lemma` calls
  (0.889x); pruning never tries lemma-call deletions. Rewriting
  `assert forall` trigger sets was worse alone (1.05-1.46x).
- new_thread: replace the function-wide `broadcast use
  ProcessManager::reveal_process_manager_wf` with explicit
  `old(self).reveal_process_manager_wf(); self.reveal_process_manager_wf()`
  in a local proof block (0.617x); move `seq_push_lemma` into a narrow proof
  block (0.788x); add targeted facts about
  `thread_perms@[thread_ptr].value().endpoint_descriptors.wf()` (0.435x
  alone, the largest single edit on this task).
- inv_allocated_mem: one structural group, a `spinoff_prover` helper lemma
  for the unchanged-memory case (0.248x), not decomposable.

Across all 12 tasks the attributable edits fall into 3 recurring kinds:
1. remove or narrow global context: big `wf()` asserts, function-wide
   `broadcast use`/reveal, unneeded lemma calls (`marshal_preserves_integrity`,
   `seq_push_lemma`), vacuous match arms, specific invariant conjuncts;
2. add targeted instance facts in large quantified proofs (garbage_collector
   0.80x, new_thread 0.435x), while padding lean proofs is harmful;
3. structural splits into `spinoff_prover` helper lemmas per case
   (concurrent_trs, allocated_mem, interferes, guarantee), all-or-nothing.
Kinds 1 and 2 have both positive and negative instances (which conjunct,
which fact), so cards need conditions; kind 1 deletions are mostly
mechanical and could be added to the pruning search.

## Evolution cards, end-to-end A/B: design and expectations (2026-11-18, written before running)

- Approved by the user (budget about $10-12; "start, details checked later").
- Cards: `scripts/proof_time/evolve/learn_cards.py` -> `skills/evo_cards.md`
  (7 structured cards, When / Do / Why / Check / Avoid / Evidence, 695
  words). Input: 52 ablated single edits measured alone on their parent
  (31 helpful <= 0.92x, 12 harmful >= 1.08x, 9 structural single-group
  rewrites) from 11 evolved tasks; examples from the 7 test tasks are
  excluded (only new_endpoint had any). One DeepSeek call, effort max. Leak
  check: no test target name in the cards. Cards name generic and project
  lemmas (e.g. `reveal_*`, `marshal_preserves_integrity`, `seq_push_lemma`).
- Test set `$RUN/e2e_evocards_test.jsonl`, 7 OS tasks, all solved before in
  the same harness, none evolved in run 3 (OOD w.r.t. the AC-heavy training
  edits; within-project for OS):
  run_blocked_thread (pilot task, not in the ablation), new_endpoint
  (excluded from card learning), block_running_..._set_trap_frame,
  set_container_mem_quota_mem_4k, syscall_receive_pages,
  syscall_receive_endpoint, block_running_thread_and_change_queue_state.
  run_blocked and new_endpoint had the largest earlier cost spread (5x,
  2.5x). NR/AC are excluded because they were (almost) never solved in 1200 s.
- Harness as before: `e2e_codex.py --sandbox --hide /srv/share`, Codex CLI
  driving DeepSeek V4 Pro effort max, 1200 s, conditions base vs evocards
  (base SKILL.md + cards), 3 repeats, 42 episodes, 7 workers.
- Metrics: target-region exact rlimit (per-task median over solved repeats,
  paired over tasks solved in both arms), solve rate, actor time.
- Expectations:
  - solve rate similar (base about 2/3 on these tasks); the longer skill
    could cost some time;
  - paired cost about 0.85-0.95x, direction only (7 tasks, path variance
    p75 1.5x); the largest effects, if any, on run_blocked and new_endpoint
    where earlier base proofs asserted large `wf` predicates;
  - a result above 1.0x would mean the cards push costly shapes (e.g. the
    targeted-fact card leading to padding).
  - cost about $10-12 (about $0.24 per episode before).

## Evolution cards, end-to-end A/B: result (2026-11-19)

- Finished, 42/42 episodes. Spend $9.84 (balance 2396.88 -> 2387.04).
- Solve rate: base 19/21, evocards 18/21. Median actor wall: 441 s vs 534 s.
- Paired per-task median target rlimit (evocards / base), all 7 tasks
  solved in both arms:

  | task | base | evocards | ratio |
  |---|---|---|---|
  | syscall_receive_endpoint | 5.90M | 5.90M | 1.000 |
  | syscall_receive_pages | 6.90M | 7.28M | 1.056 |
  | block_running_..._change_queue_state | 14.68M | 27.64M | 1.882 |
  | block_running_..._set_trap_frame | 12.96M | 14.41M | 1.112 |
  | new_endpoint | 27.67M | 68.05M | 2.460 |
  | run_blocked_thread | 15.57M | 20.45M | 1.313 |
  | set_container_mem_quota_mem_4k | 16.18M | 13.18M | 0.814 |

  Geomean 1.286x, 6 of 7 not cheaper, exact sign-flip p = 0.16.
- Against expectations: the opposite direction (expected 0.85-0.95x).
  This is the "> 1.0x" case written above: the cards seem to push costly
  shapes on proofs written from scratch. Not yet inspected which card;
  first suspects are the targeted-fact card (padding with asserts) and the
  spinoff-helper card (extra lemmas). The cards were learned from edits on
  already-verified, mostly AC proofs; the test is OS proofs written from
  scratch, so "edit an existing proof" knowledge may not transfer to
  "write a proof".

## Next round: idea cards + extended pruning (design and expectations, 2026-11-19, written before running)

See `classic_smt_ideas_map.md` for the literature map.

### A. Idea-level cards e2e
- `scripts/proof_time/skills/idea_cards.md`: 5 hand-written cards (336
  words), one per classic idea that evolution rediscovered or the survey
  ranks high: minimal context + refine on failure (premise selection /
  CEGAR), scope facts locally, split by case (spinoff per case), narrow
  triggers, isolate arithmetic. Procedural, no project lemma names, explicit
  "no just-in-case asserts" (the one evo-card kind with more harmful than
  helpful evidence).
- Same 7 OS tasks, same harness, 3 repeats, new arm `ideacards` only (21
  episodes, about $5); the base arm is reused from the evo-cards run (same
  out dir, run 1 day earlier). Caveat: arms are not run concurrently.
- Expectations: solve rate similar to base (18-20/21); paired cost
  0.9-1.05x vs base (direction only, n = 7), and clearly below evocards
  (1.29x). If it is also > 1.1x, card text in general (not the specific
  cards) pushes the agent to costlier proofs and skill-level cost guidance
  needs a measured procedure (cost tool) instead.

### B. Extended pruning (no LLM)
- `scripts/proof_time/evolve/prune_ext.py` on the 12 run-3 tasks, starting
  from the human proof, same region-cost measurement as evolution. New
  context-pruning operators: delete one call statement (lemma calls),
  delete one single-line `&&&` conjunct, empty one match-arm body; plus the
  old operators. Run also with old operators only, same code, as control.
- Expectations: the new operators recover a large part of the evolution gain
  on AC tasks where it came from deleting lemma calls / the APIServerStep arm
  (guarantee: evolution 0.21x, old pruning 0.43x; expect extended pruning
  about 0.3x), and little on tasks where evolution's gain came from spinoff
  splits or added targeted facts (concurrent_trs, new_thread). Overall
  geomean between old pruning (0.73x) and evolution (0.42x), e.g. 0.55x.

## Concrete small edits: seed stability (2026-11-19)

`scripts/proof_time/evolve/edit_stability.py`: one ablation hunk applied alone
to its parent, parent vs edit on Z3 seeds 0-4 (region rlimit, Verus wall).
The ablation used seed 0 only; seeds 1-4 show which effects are real.

| edit (card) | rlimit ratio per seed | cheaper | wall ratio median |
|---|---|---|---|
| send_pages: delete `assert(self.wf());` parent A (evo card 3 / idea 1) | 0.73-0.75 | 5/5 | ~0.8 |
| send_pages: same edit, other parent B | 0.77 | 5/5 | ~0.85 |
| garbage: add `assert(s.resources()[..].metadata.uid == Some(..))` (evo card 5) | 0.80-0.89 | 5/5 | ~0.93 |
| ok_resp: drop one unused conjunct + its `lift_state` (evo card 3) | 0.73-1.06 | 4/5 | ~0.94 |
| guarantee: delete `marshal_preserves_integrity()` call (evo card 6), 2 parents | 0.82-1.16 | 4/5, 3/5 | ~1.0 |
| guarantee: `APIServerStep(_)` instead of unused binding (evo card 2) | 0.72-1.07 | 3/5 | ~0.94 |
| new_thread: add `spinoff_prover` (evo card 1) | 0.87 then 1.02-1.07 | 1/5 | ~1.0 |

Stable: deleting an unused `assert(self.wf())` and adding one targeted
equality. Seed-0 artifacts: the marshal-call deletion, unused binding and the
single spinoff attribute (their seed-0 gains of 12-18% do not hold). Ablation
results from one seed overstate small effects; cards should only use
multi-seed-stable evidence.

e2e example traceable to a card (set_container_mem_quota_mem_4k): with cards,
2 of 5 solved episodes extracted a `#[verifier::spinoff_prover]` frame lemma
"`wf()` is preserved when only one container's quota changes" (requires: all
other fields unchanged; body: reveal + per-sub-predicate asserts + an
existing tree lemma), called once in a `proof` block. Total rlimit 16.18M
(base, only solved base episode) -> 2.86M (idea cards r0) and 9.25M (evo
cards r2); Verus wall 10.2 s -> 2.6 s (SMT 8.6 s -> 1.7 s); identical on
seeds 0-4. Matches evo card 1 / idea card 3 (split into a spinoff lemma with
only the needed requires). Not triggered reliably: 3 of 5 card episodes on
this task did not do it.

Pattern counts in e2e final proofs (added vs input, solved episodes): asserts
per proof base 19.4, evocards 6.6, ideacards 3.8 (partial); `wf()` asserts
8.3 / 1.8 / 2.4. The cards do change behaviour (far fewer asserts), but
fewer asserts is not always cheaper: new_endpoint base proofs with ~21 wf
sub-asserts cost ~28M, evocards proofs with 0-1 cost 68-141M.

## Extended pruning result (2026-11-19)

`prune_ext.py`, 12 run-3 tasks from the human proof, seed 0 + final check
on seeds 1-2 (all pass). Cost relative to human:

| task | old ops | extended | evolution |
|---|---|---|---|
| guarantee | 0.393 | 0.292 (del_arm APIServerStep + one conjunct) | 0.213 |
| interferes | 0.977 | 0.740 (del_arm + one assert) | 0.406 |
| create_pod | 0.821 | 0.717 (one conjunct) | 0.705 |
| ok_resp | 0.974 | 0.887 (three conjuncts) | 0.833 |
| delete_pod | 0.866 | 0.855 | 0.864 |
| garbage, refines, concurrent_trs, allocated_mem, send_pages, new_endpoint, new_thread | unchanged | unchanged | |

Geomean: old 0.725, extended 0.677, evolution 0.424. First run without
`del_arm` gave 0.707: emptying an arm body never verifies (the case then
needs no proof but loses the wildcard arm's reasoning), deleting the arm so
it falls to `_ =>` does. Deleting a single lemma call almost never verifies
on its own (a lemma call, its conjunct and its `lift_state` argument must go
together), so greedy one-at-a-time deletion cannot reach those gains.
Versus expectations: the AC part matched (guarantee about 0.3x as
predicted); the overall 0.677 is above the predicted 0.55. The OS/NR gains
of evolution (spinoff splits, targeted facts, scoped reveal) are not
reachable by deletion.

## Idea cards e2e result (2026-11-19)

21 episodes, spend $8.97 (2387.04 -> 2378.07; above the $5 estimate because
episodes ran longer). Base arm reused from the evo-cards run.

| arm | solved | median actor wall | paired cost vs base (geomean, n=7) |
|---|---|---|---|
| base | 19/21 | 440 s | 1 |
| evocards | 18/21 | 533 s | 1.286 (p = 0.16) |
| ideacards | 19/21 | 819 s | 0.942 (p = 0.88) |

Per task (median rlimit, base / evocards / ideacards): receive_endpoint
5.9/5.9/5.9M; receive_pages 6.9/7.3/7.0M; block_running_change_queue
14.7/27.6/16.8M; block_running_set_trap_frame 13.0/14.4/10.9M; new_endpoint
27.7/68.1/77.0M; run_blocked 15.6/20.5/7.2M (ideacards solved 1/3);
set_container 16.2/13.2/8.5M.
Versus expectations: inside the predicted 0.9-1.05x and well below
evocards, but not significant; the spread is large in both directions
(run_blocked 0.46x, set_container 0.52x, new_endpoint 2.78x). Both card arms
make new_endpoint much costlier: dropping the per-sub-predicate `wf` asserts
hurts there. Idea cards nearly double agent time (minimal-first then refine
costs iterations).
