# verifier/ — your own copy of the verifier

Contract (fixed by the kernel, `rsi/kernel/verifier_eval.py`):

- `verify FILE [ARGS]` is a drop-in for `verus FILE [ARGS]`: diagnostics on stdout/stderr,
  exit status 0 iff it judges FILE verified. No network. Env: `VSL_VERUS` (vanilla verus),
  `VSL_VERIFIER_BUILD` (output of `build`, read-only), `VSL_VERIFIER_CACHE` (writable,
  shared by the calls of one evaluation arm or one solver episode, starts empty).
- `build OUT` (optional) runs once per content hash of this directory, no network, up to 3 h.
  Read-only inputs: `VSL_VERUS_SRC` (vanilla Verus source, bb1f342), `VSL_VERUS_SRC_FAST`
  (the earlier fast fork with opt-in env features, see BRIEF B6/B7 and its `git diff`),
  toolchains, cargo cache (offline). Copy what you need into OUT and build there.

Where the copy is used:

- the pruner gets it as `VSL_FAST_VERIFY` (fast screening; the kernel judges the final output
  with vanilla Verus);
- the solver gets it as its `run_verus.sh` backend when `solver/common/config.json` has
  `"verifier": "accel"` and a kernel evaluation of exactly this copy found zero false passes.

Evaluation: replay corpus (visible) + fresh hidden mutants of L human proofs; false pass must be
zero; score = geomean latency ratio vs vanilla on the mutants; see verifier_eval.py.
