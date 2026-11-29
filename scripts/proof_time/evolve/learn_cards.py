#!/usr/bin/env python3
"""Learn proof-cost cards from ablated evolution rewrites.

Inputs are ablation.jsonl files from ablate.py. Each example is one edit
group measured ALONE on its parent proof (so its cost effect is attributable):
  - helpful:  alone cost <= HELP x parent
  - harmful:  alone cost >= HURT x parent (same kinds of edits that backfired)
  - structural: a rewrite that is a single edit group (cannot be split)
Examples from --exclude-tasks (held-out test tasks) are dropped. DeepSeek sees
the examples (diff text, project family, cost ratio) and writes structured,
conditional cards: When / Do / Why / Check / Avoid.

usage: learn_cards.py --ablation A.jsonl [B.jsonl ...] --exclude-tasks T.jsonl
                      --out-dir DIR --skill-out cards.md
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from optimize_proof import call_deepseek  # noqa: E402

HELP, HURT, MAX_LINES = 0.92, 1.08, 40

PROMPT = """You are studying which edits make verified Verus proofs cheaper for the SMT solver
(Z3). Cost is the exact, deterministic Z3 resource count (rlimit) of the proof
region. Each example below is ONE edit applied ALONE to a verified proof; the
result still verifies, and the ratio is new cost / old cost (< 1 is cheaper).
They come from evolutionary rewriting of heavy proofs in three projects:
AC (a Kubernetes controller proved with temporal-logic invariants), NR (a page
table / OS state-machine refinement) and OS (a verified microkernel with a
large well-formedness predicate). Both helpful and harmful edits are shown;
the same kind of edit can help in one proof and hurt in another.

Tasks:
1. Group the examples by the kind of edit and say, for each kind, when it
   helped and when it hurt (look at what the removed or added facts were and
   what the goal needed).
2. Write at most 7 CARDS for an agent that WRITES a proof from scratch, so it
   picks a cheap proof shape from the start. Each card has exactly these
   fields:
   - When: a situation recognizable while writing the proof;
   - Do: the proof shape to use (concrete Verus constructs are fine);
   - Why: the solver-cost mechanism;
   - Check: how to confirm it is safe (e.g. the proof still verifies, the
     fact is actually used);
   - Avoid: the conditions under which this backfired in the examples.
   End each card with "Evidence: helpful N, harmful M" counted from the
   examples. Drop ideas with no helpful example or with more harmful than
   helpful examples.
   You may name generic Verus constructs and library or project lemmas and
   predicates (e.g. a `wf()` predicate, `broadcast use`, `reveal`,
   `spinoff_prover`), but not the specific functions being proved.
Output a section "## Edit kinds", then a section "## Cards". Keep the Cards
section under 650 words.

{examples}
"""


def family(task: str) -> str:
    return task.split("__")[0]


def clip(text: str) -> str:
    lines = [l for l in text.splitlines() if l.strip()]
    if len(lines) > MAX_LINES:
        lines = lines[:MAX_LINES] + [f"... ({len(lines) - MAX_LINES} more lines)"]
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ablation", type=Path, nargs="+", required=True)
    ap.add_argument("--exclude-tasks", type=Path, nargs="*", default=[])
    ap.add_argument("--out-dir", type=Path, required=True)
    ap.add_argument("--skill-out", type=Path, required=True)
    ap.add_argument("--model", default="deepseek-v4-pro")
    ap.add_argument("--effort", default="max")
    a = ap.parse_args()
    banned = {json.loads(l)["task_id"] for f in a.exclude_tasks for l in f.read_text().splitlines()}
    ex, seen = [], set()
    for f in a.ablation:
        for l in f.read_text().splitlines():
            p = json.loads(l)
            if p["task"] in banned:
                continue
            for h in p["hunks"]:
                al = h.get("alone") or {}
                if not al.get("verified"):
                    continue
                r = al["cost"] / p["parent_cost"]
                kind = ("structural" if p["n_hunks"] == 1 else
                        "helpful" if r <= HELP else "harmful" if r >= HURT else None)
                if kind == "structural" and r > HELP:
                    continue
                key = " ".join(h["text"].split())
                if not kind or key in seen:
                    continue
                seen.add(key)
                ex.append({"task": p["task"], "family": family(p["task"]), "kind": kind, "ratio": r,
                           "text": clip(h["text"])})
    ex.sort(key=lambda e: (e["family"], e["ratio"]))
    blocks = [f"### Example {i} [{e['family']}, {e['kind']}] ratio {e['ratio']:.3f}\n```diff\n{e['text']}\n```"
              for i, e in enumerate(ex, 1)]
    a.out_dir.mkdir(parents=True, exist_ok=True)
    prompt = PROMPT.format(examples="\n\n".join(blocks))
    (a.out_dir / "prompt.md").write_text(prompt)
    (a.out_dir / "examples.json").write_text(json.dumps(ex, indent=1))
    n = {k: sum(e["kind"] == k for e in ex) for k in ("helpful", "harmful", "structural")}
    print(f"{len(ex)} examples {n}, tasks {len({e['task'] for e in ex})}, prompt {len(prompt)} chars", flush=True)
    reply, usage = call_deepseek([{"role": "user", "content": prompt}], a.model, a.effort, max_tokens=64000)
    (a.out_dir / "reply.md").write_text(reply)
    (a.out_dir / "usage.json").write_text(json.dumps(usage))
    m = re.search(r"##\s*Cards\s*\n(.*)", reply, re.S)
    if not m:
        raise SystemExit("no Cards section in reply; see reply.md")
    cards = m.group(1).strip()
    for t in banned:  # leak check: held-out target names must not appear
        if t.split("__")[-1] in cards:
            print(f"WARNING: card text mentions held-out target {t.split('__')[-1]}")
    a.skill_out.write_text("## Writing proofs that are cheap for the solver "
                           "(learned from measured proof rewrites)\n\n" + cards + "\n")
    print(cards)
    print("usage", usage)


if __name__ == "__main__":
    main()
