# Improver procedure (v0, seed; you may rewrite this file — that is an improver change)

This is how the seed improver works through a round. It is a starting point,
not a rule; replace any step that does not pay off.

1. Orient (keep it short): read the round CONTEXT.md, `notes/NOTES.md` (your notebook),
   and `improver/BRIEF.md`. Check what the previous rounds tried, what was kept and what
   was reverted, and why.
2. Pick where the next gain most likely is. Look at the incumbent numbers in CONTEXT.md:
   per-task superopt ratios (which tasks are far from 1/10, which were killed at the
   deadline, which pruner outputs were rejected), solver episode results and traces
   (failure classes, where the time went), the verifier-copy numbers (latency vs vanilla,
   false passes / fails), and the remaining DeepSeek budget. Pruner and verifier rounds
   are free; learning rounds cost money and have a coarse paired test.
3. Diagnose with evidence before changing anything: profile costs (rlimit per function,
   QI per definition), read the concrete proofs or trajectories involved, and state the
   failure or cost class you are attacking.
4. Make the change(s). You decide how much to bundle. Bundled changes are fine; the kernel
   ablates kept bundles later, so list each change separately in ROUND.json.
5. Test cheaply yourself before submitting: e.g. run your pruner on 2-3 L tasks in your
   scratch directory and compare rlimit with `smt_replay.cost`; check that outputs still
   verify. Do not run the full L set yourself (the kernel does that).
6. Write ROUND.json (see the contract): for each change the motivation (written now, never
   edited later), which BRIEF items inspired it (or why none), the evidence, the failure
   class and the expected effect. Add `brief_feedback` for BRIEF items that earlier results
   supported or refuted.
7. Append to `notes/NOTES.md`: what you tried, what you expect, what to look at next round.

On the improver itself: if you notice that rounds keep failing in the same way (same kind
of change reverted, analysis that takes long but does not lead to kept changes), change
this procedure, the brief, or write a tool under `improver/tools/` — and say in ROUND.json
what you expect it to improve, so the duel can test it.
