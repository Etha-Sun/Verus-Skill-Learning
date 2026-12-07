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

Evaluation: replay corpus (visible) + fresh hidden mutants of L human proofs; score = geomean
latency ratio vs vanilla on the mutants (a false fail charged the vanilla fallback); kept iff 3%
better than the incumbent on the same files with no more false passes; see verifier_eval.py.
