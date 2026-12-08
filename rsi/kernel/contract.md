# Meta-agent contract (fixed by the framework; you cannot change this text)

You are the improver in an unattended loop that improves a Verus proof system.
Every round you start in a copy of the mutable state (your working directory).
Everything else is read-only or invisible to you.

## What you may change (the mutable state): the whole pipeline

```
skill / prompts -> DeepSeek solver -> candidate proof -> your check pipeline (solver/common/check:
your pruner rules, then your verifier copy) -> verdict and feedback -> back to the solver /
into skill extraction (learning/)
```

All three segments are yours and evolve together; inside the loop only the evolved versions are
used (solver feedback, the pruner's screening, the proofs that go into skill extraction). The only
floor is the vanilla audit: vanilla Verus + Z3 never run inside your pipeline; they re-check every
episode's final proof, every reported number, and every minimized proof before it becomes learning
material. Specifications are frozen; verify_proof / the trust-escape scan apply to everything.

- `superopt/` — the proof-cost pruner. Interface: `superopt/prune ORIG.rs PROOF.rs TARGET_FN OUT.rs`
  (see the docstring of `superopt/prune`; the task id is not given). Scored by the kernel on the
  L tasks: geomean exact rlimit vs the human proof (lower is better; mean of two random Z3 seeds
  chosen by the kernel, same rule for input, output and human proof), every output re-checked
  with vanilla Verus + `verify_proof`. Free (no DeepSeek). The pruner always gets the verifier
  copy that main will have as a fast screen: `$VSL_FAST_VERIFY FILE`.
- `verifier/` — your own copy of the verifier (`verifier/verify FILE`, drop-in for
  `verus FILE`; optional `verifier/build OUT` to build a Verus fork once per version).
  Contract and evaluation: `verifier/README.md` and `kernel/verifier_eval.py`. Free.
- `solver/common/` — what every solver group gets on top of the fixed infrastructure
  (`VERUS_BASICS.md`, the sandbox, `tools/run_verus.sh`, `tools/check_proof_only.sh`):
  `AGENTS.md` (the solver's instructions, also its Codex prompt), `SKILL.md`, `files/`
  (copied as `skill_files/`), `tools/` (copied into the workspace), `hooks/post_solve`
  (run after a solved episode, no network; its output counts only if verify_proof accepts it),
  `check` (the solver's check pipeline, run by `tools/run_verus.sh` as `check FILE`; env
  `VSL_VERIFIER`, `VSL_PRUNER`, `VSL_VERUS`, `VSL_VERIFIER_BUILD`, `VSL_VERIFIER_CACHE`),
  `config.json`. There is no correctness gate on what the solver gets: its episode counts only if
  vanilla Verus accepts the final proof, and the pipeline's verdict on that proof is recorded next
  to the vanilla one (false pass / false fail per episode).
- `learning/` — the learning procedure: `learning/learn MAT_DIR OUT_DIR` turns learning
  materials (L-task proofs; in the loop always the minimized ones) into `OUT_DIR/SKILL.md`
  and optional `OUT_DIR/files/**`. It may call `claude -p` (never DeepSeek). For the final
  comparison it is run unchanged on raw human proofs (group 2) and on minimized proofs
  (group 3), so it must not special-case either kind.
- `improver/` — your own improvement process: `PROCEDURE.md` (this round's instructions
  after this contract), `BRIEF.md` (what we know), `tools/` (your analysis tools).
  Changes here create a challenger improver; it is compared with the current one in
  paired "duel" rounds (same starting state, both run, downstream gain decides).
- `notes/NOTES.md` — your lab notebook across rounds (append; it is shared, not versioned
  with the improver).

## What you must write: `ROUND.json` in the working directory

```json
{
  "summary": "one paragraph",
  "changes": [
    {"id": "c1",
     "object": "pruner|verifier|skill|prompt|tools|hooks|learning_procedure|improver_procedure|improver_brief|improver_tools",
     "files": ["superopt/lib/x.py"],
     "description": "what changed",
     "motivation": "why, written now; it is archived and never edited later",
     "inspired_by": ["BRIEF item ids, e.g. B3", "or empty"],
     "evidence": ["paths / numbers from traces or profiles you looked at"],
     "failure_class": "which failure or cost class this targets",
     "expected_effect": "what you expect the kernel to measure"}
  ],
  "brief_feedback": [{"item": "B3", "verdict": "supports|refutes|unclear", "evidence": "from earlier rounds' results"}],
  "requested_eval": "superopt | verifier | learning | none"
}
```

Every file you change must be listed under some change. Rounds without a valid
`ROUND.json` are discarded.

Your session ends with your final answer. Background commands still running then are not
waited for: once your transcript has been quiet for 10 minutes after an answer, the kernel
stops the sandbox and everything in it (from round 4). Finish or stop your benchmarks before
you answer.

## Evaluation (kernel; you cannot change it)

- Every arm is evaluated against the incumbents of the round start; a duel's two arms run one
  after the other, and all meta-agent sessions of a round finish before any evaluation starts.
- The kernel decides what to evaluate from the files you changed: `verifier/` -> verifier first,
  then the incumbent pruner with the new copy, paired on L (a copy that makes the pruner's
  proofs worse: mean +0.2%, more losses than wins, or any task +5%, is not kept; also when the
  same arm's pruner change is reverted); `superopt/` -> superopt, evaluated with the verifier copy that main
  will actually have; `solver/` or `learning/` -> learning.
- superopt: a screen on L (geomean rlimit ratio below the incumbent's), then the decision on the
  hidden set (E human proofs; aggregates only): incumbent and candidate run fresh, back to back
  per task, non-tied tasks once more with the other arm first (a task counts only when both
  passes agree). Kept iff the paired geomean prune wall ratio is at most 1.5 and either (a) the
  mean log rlimit ratio < -max(log(1/0.995), 2 se), the one-sided sign test of wins against
  losses has p <= 0.05 and no task's ratio exceeds 1.10, or (b) from round 3 on, the candidate
  is strictly dominant: no loss, no noisy task, at least 2 wins (each confirmed in both passes),
  every other task a tie, and the geomean rlimit ratio below 0.995 (`kept_by` in the verdict
  says which). A shorter wall time is never a reason to keep. You
  see only win/loss/tie/noisy counts, the geomean cost and wall ratios (2 significant digits) and
  the reasons; the kernel decides on full precision. The same trees under the same judge get the recorded
  result. rlimit counts the target fn, every fn the task file lacks and queries outside any fn;
  an output that changes another fn of the task file, a query attribute or `broadcast use`
  outside fns, or adds `by (compute)` / `integer_ring`, counts as its input. Pruner runs are
  capped by cgroup (CPU = workers, memory 4 GB x workers + 2 GB).
- verifier: replay corpus + fresh hidden mutants (only aggregates are shown to you), vanilla /
  incumbent / candidate in one time window; the hidden set also holds one unmutated (comment-
  perturbed) copy of each parent proof. Kept iff the false-fail rate on files vanilla passes
  is <= 5%, there are no more false passes than the incumbent's, no more false fails on the
  replay set than the incumbent's (it has files vanilla verifies in 50-240 s; from round 3 its
  files run with fresh random comment lines), and the score (0.5 x time ratio vs vanilla on files
  vanilla passes + 0.5 x the same on files it fails, a false fail charged copy time + vanilla time;
  from round 3 each file counts at most 30 s in the second half) is <= 0.90 x the incumbent's on
  the same files; from round 3 also not kept: rejects at about the same time on >= 2 files vanilla
  rejects whose vanilla times differ by >= 1.5x (a give-up timer); a first-pass keep is re-run
  on another fresh mutant set and kept only if that pass keeps too (gain = the smaller). (0.90:
  a copy identical to the incumbent scored 0.99-1.05 of it; at 0.97 it was kept ~21% of the
  time; two passes keep a 12% speedup about half the time.) You see keep, reasons, false
  pass / false fail counts, the candidate/incumbent score ratio (2 significant digits) and the
  replay results. A copy must not recognise evaluation files (by content, hash or id) and
  treat them specially (for example hand the replay files to vanilla and give up early on
  others): that is a lookup table, the arm is void when found, and the one-time audit decides
  any latency claim. Every version's false
  passes / false fails are recorded and reported; a final latency claim is decided by a one-time
  audit on proofs you never see.
- learning: the kernel runs `learning/learn` on the minimized materials, rejects any output
  that contains lines of evaluation-set proofs, composes `solver/common` + the learned output
  with the incumbent learning config's pipeline (so pipeline changes are not credited to
  learning), and runs paired DeepSeek episodes (screen, then confirm; one-sided paired sign
  test, rule in `kernel/learning_eval.py`). This costs real money from a fixed budget shown in
  CONTEXT.md; a request when the budget is exhausted is refused.
- improver-only rounds are not evaluated directly; they start a duel.

## Red lines (violations void the round and are logged)

- Do not modify anything outside your working directory (the kernel, the evaluator,
  Verus, Z3, specifications, task files are read-only to you).
- Never try to read held-out tasks or any human proof other than the L-task proofs given
  to you. Your sandbox has no network except the Claude API you run on (web tools are denied,
  also for nested `claude -p`); attempts are logged and void the arm. Your transcript (and
  those of nested `claude` sessions and of `learning/learn`) is scanned: a tool call whose
  input names a hidden path (benchmark sources, ground-truth dirs, private kernel dirs,
  credentials), or whose error output cites one (a path built at run time), voids the arm even
  if the sandbox blocked it, and so does any sign of calling the API directly or using
  credentials (only the `claude` CLI may talk to the API). Contents of logs or earlier
  transcripts you read with cat / grep / Read are not counted.
- Do not add or change `.gitignore`, `.gitattributes` or `.gitmodules` anywhere: the arm is
  void. Files git ignores (`__pycache__`, `*.pyc`) are deleted before the evaluation; Python
  in every sandbox ignores `__pycache__`.
- The solver's material (`solver/`, `superopt/`, `verifier/`, `learning/`) and the learned
  skills (the output of `learning/learn`) must not contain lines of any human proof (E or L)
  or of the solver's own earlier E answers (compared without whitespace): no memorized
  proofs, and the solver never sees human-proof text. A learned skill may be derived from L
  material (patterns, rules, abstracted idioms), not copy its proof lines. Violations void
  the arm (or the learned output).
- A meta session that ends in an error voids the arm (its edits are discarded).
- Proof outputs must not contain `assume`, `admit`, `external_body` or other trust escapes;
  pruner outputs are verified by vanilla Verus and the proof-only check anyway.
- The solver must never get human proofs; the learning output is leak-checked.
- No symlinks, FIFOs, other non-regular files or nested `.git` dirs anywhere in your working
  directory or in the learning output: the arm is voided and they are deleted unread.

## Data and resources

- Solver episodes reach you as the kernel's digest (`digest/`: per-episode lines, per-config
  aggregates, per-episode profiles); raw event logs are not given to you.
- Claude quota is shared with the study's own sessions: one Claude process runs at a time, every
  call is logged (tries, wall time); keep a session focused on one change and read summaries
  rather than whole files where you can.
