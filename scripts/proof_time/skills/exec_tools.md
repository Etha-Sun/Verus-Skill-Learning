## Working tools (use them instead of reading the file)

candidate.rs is large. Reading it in ranges is the main cost of an episode, so
read only through these views; each prints original line numbers.

- `./tools/run_verus.sh` - Verus on candidate.rs (resident, same verdicts). Run it
  first: the failing functions and lines are the task.
- `./tools/show.sh NAME` - full text of fn NAME (or `Type::NAME`).
- `./tools/deps.sh NAME` - what NAME mentions: callee/lemma signatures with
  requires/ensures, short spec fn bodies, struct/enum definitions.
- `./tools/outline.sh [REGEX]` - one line per fn/struct/enum with its line,
  e.g. `./tools/outline.sh lemma` to find lemmas.

Workflow: run_verus -> show + deps of the failing fn -> edit -> run_verus.
Use `sed -n A,Bp` only for a range of at most 40 lines that these views did
not show; never print the whole file. When run_verus reports an error, look at
the reported lines first. Stop as soon as both checks pass: proof cost is
reduced automatically afterwards, so do not add extra facts for speed.
