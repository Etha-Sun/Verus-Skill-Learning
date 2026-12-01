# Paper decision: fast, trustworthy Verus verification for LLM proving

Status 2026-11-29. Evidence: `README.md` sections 7-9; claim map and review
verdicts: `RESEARCH_PLAN.md`. Review so far is same-family only.

## Thesis

LLM proving loops call Verus thousands of times on mostly light or failing
files, and every call pays a fixed cost that no Verus state survives; at
repository scale every call also re-checks the whole crate. Keeping the
verifier resident, scoping repository checks with a body-stub slice, and
caching exact repeats remove most of that cost without changing a single
verdict, and a structural acceptance check closes a bypass in a widely used
benchmark checker. This is the AXLE recipe (warm environment, cache, trusted
check) carried to Verus, with measurements of where it does and does not pay.

## Contributions and headline numbers

1. Resident verifier (patch for Verus 0.2025.09.12 and 0.2026.11.02):
   - single files: 0.53x / 0.49x median latency (old), 0.41x / 0.35x (new);
   - under load (160 tasks, concurrency 1-16): 0.57x latency, 0.80x CPU on the
     old version; 2.1-2.3x throughput and 0.45x CPU on the new version;
   - replay of 370 recorded agent episodes (2943 real calls): per-episode
     verifier time 0.50x, 0.34x with an exact response cache;
   - zero verdict mismatches over all paired runs (about 25,000 paired calls);
   - long-lived workers: glibc arena fragmentation (21.8 GB after 2000 calls)
     found and fixed (flat 430 MB).
2. Scoped repository checks: body-stub slice as a filter, 0.25-0.52x latency
   on 7 projects; exact agreement with the full in-repository check on 81/81
   and 44/44 (tuned set) and 90/90 held out on real agent candidates, 70 of
   them failing proofs.
3. Trusted check: VeruSAGE's checker accepts `assume (false)` (45/45);
   Verus `--no-cheating` misses 24 spec-weakening cheats and rejects 80/101
   honest task files; the SeVerus anticheater misses 62 attribute-form
   `external_body` cheats; ours misses none and rejects 35/101.
4. Measurement lessons (negative or cautionary, worth a section):
   - fixed cost dominates only light/failing calls; SMT is 64% of total time
     over all files, so heavy proofs see little gain;
   - in interactive single-file episodes Verus is about 1% of episode wall,
     so the gain matters for parallel rollouts / batch evaluation and
     repository-scale checks, not for one interactive agent;
   - per-function proof cost moves up to about 2x between task, repository
     and full-check contexts although the mean shift is under 8%; naive
     per-function costs include module solver setup;
   - cost-guided proof rewriting saves only 7-8% at repository scale;
     hoisting `assert ... by` into lemmas does not reduce cost (1.06x).

## Venue

Recommended: a workshop paper in the AXLE mould (AI-for-math / LLM-for-code
/ formal-methods-and-AI workshops), system plus measurements, contributions
1-3 with 4 as the lessons section. A tool-track paper (CAV/TACAS) becomes
realistic if the patch and tools are released (needs the user's decision)
and the gaps below are closed. An empirical paper on context dependence
alone is too thin (n = 27-43 functions, cause not identified).

## Gaps a reviewer will hit, and the plan

| Gap | Status / next step |
|---|---|
| No effect on agent throughput or solve rate | Replay shows verifier time per episode; an RL-style parallel-rollout throughput estimate from the replay is cheap (no API); a real agent run needs the user's go-ahead |
| Baselines | `--verify-function` (9.7) and batching (section 3) done; SeVerus anticheater done (9.10, built from source) |
| Slicer generality | 7 projects plus a held-out set; more projects with agent candidates would help |
| Same-family review only | an external or cross-model review before submission |
| Artifact | patch is in the user's own repository; upstream submission is ruled out |

## Decision needed from the user later

Whether to target a workshop deadline with the current scope, and whether
the patch and tools may be released as an artifact.
