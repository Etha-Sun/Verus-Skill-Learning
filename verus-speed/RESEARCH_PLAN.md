# Research plan: fast, trustworthy Verus verification for LLM proving

Goal (user, 2026-11-23): study this to the end, with a mature evaluation
system, novelty, measured speed-ups and a possible paper. Structure follows
the ARIS `experiment-plan` skill. Results so far: `README.md`; AXLE
inventory: `AXLE_FOR_VERUS.md`; idea rounds:
`../idea-stage/IDEA_REPORT_20261122_verus_speed.md`.

Constraints: no LLM-agent end-to-end runs for now (native Verus speed only);
no external PRs of the Verus patch; benchmark on Verus 0.2025.09.12, port
the resident patch to 0.2026.11.02.

## Claim map

| Claim | Kind | Status |
|---|---|---|
| C1 (revised 11-29 after review). For the light and failing calls that dominate LLM loops, fixed per-call cost dominates (in aggregate over all 802 files SMT is 64% of time, from heavy files). A resident verifier cuts it 2-3x with identical verdicts; a body-stub slice is a filter that matched the full in-repository check on all 125 non-trivial cases on 7 projects, with the final verdict still from a full check. | primary | single files 0.53x / 0.49x (old, not interleaved) and 0.41x / 0.35x (newer, interleaved), total wall 0.83x / 0.55x; sweep 0 mismatches in 5120 requests (README 9.1, 9.5); slicer 81/81 + 44/44 (tuned set) and 90/90 held out on real agent candidates incl. 70 failing (README 9.8) |
| C2 (revised 11-29). VeruSAGE's acceptance check has a trivially exploitable bypass (`assume (false)`, 45/45 such cheats accepted); a token-level structural check closes it, rejects all 11 synthetic cheat kinds, and wrongly rejects fewer honest files (35 vs 55 of 101; 1 vs 7 of 306 real finals). | supporting | cheat set is ours; no real cheats found in recorded finals; 35% honest still rejected; `--no-cheating` baseline: 24 missed, 80/101 honest rejected (README 9.9); SeVerus anticheat: artifact downloaded to scratch and `severus_check_eval.py` written, but running its prebuilt binary was blocked by the session safety check; needs the user's OK (or a rebuild from its source) |
| M (revised 11-29). Per-function proof cost moves between contexts (task, alone in repository, full check) by up to about 2x either way although the average shift is under 8%; single-function costs that include module solver setup are dominated by it for light functions. | supporting measurement | 3 projects, 45 functions, 5 seeds, setup separated (README 9.4) |

## Storyline

AXLE made Lean usable at RL scale by keeping Mathlib warm. Verus has the same
problem in a sharper form: no state survives between calls, and in
repositories each call re-checks the whole crate. We characterize where the
time goes across 8+ real projects and two Verus versions, build a resident
and scoped verifier that keeps verdicts identical, and add a trusted check
that closes holes in existing benchmark checkers.

## Experiment blocks

### B1. Workload characterization (mostly done)
- Per-phase breakdown for single files (802 proofs), failing attempts (200),
  repository single-function checks and full checks, on the project
  portfolio and both Verus versions.
- Output: the "where time goes" table and figure.
- Remaining: same breakdown on the newer Verus; repository single-function
  breakdown on all 8 projects.

### B2. Resident verifier
- Arms: native (cold, one process per request) vs resident pool; same
  binary, same flags, paired by request.
- Workloads: single files, failing attempts, repository single-function.
- Sweep: concurrency 1 / 4 / 8 / 16 (AXLE table 5 analogue); long runs for
  memory growth; both Verus versions.
- Metrics: latency median/p90, throughput, CPU seconds, verdict and
  per-function count agreement.

### B3. Scoped repository checks
- Arms: native single-function check; resident; resident without the
  lifetime pass (iteration mode); function slicer (to build) with the final
  in-repository check.
- Metrics: latency per edit, agreement of the fast verdict with the full
  in-repository verdict.

### B4. Trusted check
- Cheat suite: current 8 synthetic kinds, plus SeVerus categories, plus real
  cheating attempts mined from recorded agent trajectories already on disk
  (no new agent runs).
- Honest set: larger, by pairing tasks with proofs that are proof-only
  extensions.
- Baselines: VeruSAGE check, Verus `--no-cheating` where applicable,
  SeVerus `make anticheat` if its artifact runs.
- Metrics: missed cheats, false rejects, overhead.

### B5. Context dependence (measurement)
- Same edits measured in three contexts on 4 projects, with a multi-seed
  noise floor; diff the SMT queries to locate the cause.

## Baselines

1. Native Verus, one process per request (the default everyone uses).
2. Batching files into one crate (our earlier lever) and `--verify-function`
   scoping (Verus's own).
3. Existing acceptance checkers (VeruSAGE; SeVerus if runnable).

## Run order

Done: B1 (both versions), B2 on both versions incl. concurrency sweep and
long-run memory (README 9.1-9.2), B3 slicer (8.3), B4 with real trajectory
finals (8.4), B5 noise floor on 3 projects (9.4), hoisting tool (9.3,
negative for speed).
Next:
Same-family result-to-claim review (11-29): C1 partial, C2 partial, M partial;
realistic venue a workshop paper (system + measurements); biggest gap: no
end-to-end episode effect -> trace replay done (README 9.6: per-episode
verifier time 0.50x resident, 0.34x with cache, 0 mismatches over 17658
calls); --verify-function baseline done (9.7). Held-out slicer set with real agent
edits done (9.8, 90/90). C2 --no-cheating baseline done (9.9); SeVerus
anticheater blocked pending user OK. Next: paper-decision report.
Done since: full-check attribution checked (9.4: setup accounting), B2 on
0.2026.11.02 (9.5).
1. ARIS `result-to-claim` on C1, C2, M; narrative report for a paper decision.

## Paper options (decide after step 6)

- Workshop paper in the AXLE mould (AI for Math / LLM for code workshops):
  system plus measurements, C1 + C2.
- Tool paper (CAV / TACAS tool track): resident and scoped verifier plus
  trusted check, with the patch as artifact (the user's permission is needed
  before any release).
- Empirical paper on M if B5 holds up across projects.

## Risks

- Shared host (load 250-380): use paired interleaved arms, CPU time and
  exact rlimit, repeated runs; never compare runs taken at different times.
- The patch touches Verus internals; each Verus version needs its own port.
- Slicing can change verdicts (claim M); the slice is only a filter, and the
  final verdict always comes from the full in-repository check.

## Checklist before any claim

- Verdict agreement reported for every speed number.
- Every number traceable to a result file under the run root.
- Same-family review only so far; mark it as such.
