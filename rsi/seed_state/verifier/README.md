# verifier/ — your own copy of the verifier

Contract (fixed by the kernel, `rsi/kernel/verifier_eval.py`):

- `verify FILE [ARGS]` is a drop-in for `verus FILE [ARGS]`: diagnostics on stdout/stderr,
  exit status 0 iff it judges FILE verified. No network. Env: `VSL_VERUS` (vanilla verus),
  `VSL_VERIFIER_BUILD` (output of `build`, read-only), `VSL_VERIFIER_CACHE` (writable,
  shared by the calls of one evaluation arm or one solver episode, starts empty).
- `build OUT` (optional) runs once per content hash of this directory, no network, up to 3 h.
  Read-only inputs: `VSL_VERUS_SRC` (vanilla Verus source, bb1f342), `VSL_VERUS_SRC_DEV`
  (the starting point: the latest tree with the E3-E12 engineering changes, all opt-in by env,
  0 verdict differences; `git -C $VSL_VERUS_SRC_DEV diff` or the repo patch
  `verus-speed/patches/verus-dev-bb1f342-E3-E12.patch`; a release build is in its
  `source/target-verus/release/`), `VSL_VERUS_SRC_FAST` (an older fast tree), toolchains,
  cargo cache (offline). Copy what you need into OUT and build there; never modify the source trees.

Where the copy is used:

- the pruner gets it as `VSL_FAST_VERIFY` (fast screening; the kernel judges the final output
  with vanilla Verus);
- the solver gets it through `solver/common/check` (`VSL_VERIFIER`), its `run_verus.sh` backend.
  No correctness gate: vanilla Verus audits every episode's final proof; the verdict differences
  are recorded per episode and per version.

Evaluation (kernel/verifier_eval.py): replay corpus (visible) + fresh hidden mutants of E human
proofs you never see (one half of a kernel-private split; 2-5 proof statements deleted, random
comments inserted; only aggregates are shown). The copy runs capped at 8 cores and 16 GB.
score = 0.5 x (copy time / vanilla time on files vanilla passes) + 0.5 x (same on files vanilla
fails, each file counted at most 30 s on both sides), a false fail charged copy time + vanilla
time. Not kept either when the copy rejects >= 2 files vanilla rejects at about the same time
although vanilla's times on them differ by >= 1.5x (a give-up timer). Replay files run with fresh
random comment lines. (The 30 s cap, the give-up check and the comment lines apply from round 3.)
Kept iff the false-fail rate on files
vanilla passes is <= 5%, there are no more false passes than the incumbent has, and the score is
<= 0.90 x the incumbent's on the same files, in the first pass and again in a confirmation pass
on another fresh mutant set (run only when the first pass keeps; gain = the smaller of the two).
A copy identical to the incumbent scores 0.99-1.05 of it (timing noise); with two passes a 12%
speedup is kept about half the time and 15% about 90%. Also kept only if it has no more false
fails on the replay set than the incumbent (it holds files vanilla verifies in 50-240 s), and the
hidden set holds one unmutated copy of each parent proof. You see keep, reasons, false pass /
false fail counts, the score ratio (2 significant digits) and the replay results. Your build runs
at /tmp/vsl/vbuild (also its path in episodes and evaluations), capped at 16 cores and 48 GB. A one-time audit on mutants of the other half decides any final latency claim.
