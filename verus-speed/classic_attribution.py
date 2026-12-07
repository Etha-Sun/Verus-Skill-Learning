#!/usr/bin/env python3
"""Per-task attribution of proof-cost gains to classic transformations.

Sources (all dev tasks, human proof = 1.0):
  - E4 non-LLM pipeline (RUN/e4_pipeline/v1/*/summary.json): every greedy step
    has exact before/after region rlimit, so the gain is split exactly by
    family as log-shares. Steps are sequential, so a share is the step's gain in
    the context of the earlier steps (order-dependent, like any greedy path).
  - E2 hide-only search (RUN/e2_hide/v1/*/summary.json).
  - LLM evolution (proof-time-study evolve_human*/TASK/trace.jsonl): best
    verified child per task; its diff against the human region is classified by
    line heuristics (marked heuristic: no per-hunk costs for every task).

  python3 verus-speed/classic_attribution.py --out verus-speed/CLASSIC_ATTRIBUTION_20261206.md
"""
from __future__ import annotations

import argparse
import ast
import difflib
import glob
import json
import math
import os
import re
from collections import Counter, defaultdict
from pathlib import Path

RUNS = Path(os.environ.get("VERUS_SKILL_RUNS", Path.home() / "verus-skill-runs"))
RUN = RUNS / "aggressive-speed-20261206"
STUDY = RUNS / "proof-time-study-20261106"

# operator -> classic transformation
CLASSIC = {
    "hide": "opaque/reveal (definition-level premise selection)",
    "del_call": "premise pruning (lemma calls)",
    "del_assert": "fact pruning (assert hints, delta debugging)",
    "del_assert_by": "fact pruning (assert hints, delta debugging)",
    "del_assert_forall": "fact pruning (assert hints, delta debugging)",
    "del_conjunct": "invariant/goal conjunct pruning",
    "del_arm": "case-split pruning",
    "add_spinoff": "VC splitting (spinoff_prover)",
}
SHORT = {
    "opaque/reveal (definition-level premise selection)": "hide",
    "premise pruning (lemma calls)": "lemma-prune",
    "fact pruning (assert hints, delta debugging)": "assert-prune",
    "invariant/goal conjunct pruning": "conjunct-prune",
    "case-split pruning": "arm-prune",
    "VC splitting (spinoff_prover)": "VC-split",
    "case splitting (added)": "case-split+",
    "trigger selection": "trigger",
    "lemma extraction": "lemma-extract",
    "added hints": "assert+",
    "broadcast premise selection": "broadcast-",
    "broadcast added": "broadcast+",
}


def op_of(key: str) -> str:
    try:
        return ast.literal_eval(key)[0]
    except Exception:
        return key.split("'")[1]


def e4_rows() -> dict:
    out = {}
    for f in sorted(glob.glob(str(RUN / "e4_pipeline/v1/*/summary.json"))):
        s = json.loads(Path(f).read_text())
        fam = defaultdict(float)
        for a in s["applied"]:
            if a.get("before") and a.get("after"):
                fam[CLASSIC.get(op_of(a["key"]), op_of(a["key"]))] += math.log(a["after"] / a["before"])
        total = sum(fam.values())
        out[s["task_id"]] = {"ratio": s["ratio"], "confirmed": s["confirmed"], "base": s["base"],
                             "shares": {k: v / total for k, v in fam.items()} if total < 0 else {},
                             "n_steps": len(s["applied"])}
    return out


def e2_rows() -> dict:
    out = {}
    for f in sorted(glob.glob(str(RUN / "e2_hide/v1/*/summary.json"))):
        s = json.loads(Path(f).read_text())
        out[Path(f).parent.name] = s["ratio_seed0"]
    return out


def metrics(x) -> dict:
    if isinstance(x, dict):
        return x
    try:
        return ast.literal_eval(x)
    except Exception:
        return {}


ARM = re.compile(r"^(\}\s*)?(if\b|else\b|match\b)|=>\s*\{?\s*$|=>\s*\S")


def classify(human: str, child: str) -> Counter:
    """Changed-line counts per classic transformation (heuristic)."""
    c = Counter()
    for l in difflib.unified_diff(human.splitlines(), child.splitlines(), lineterm="", n=0):
        if l.startswith(("+++", "---")) or l[:1] not in "+-":
            continue
        sign, t = l[0], l[1:].strip()
        if not t or t.startswith("//"):
            continue
        if re.search(r"\b(hide|reveal|reveal_with_fuel)\s*\(|opaque", t):
            c["opaque/reveal (definition-level premise selection)"] += 1
        elif t.startswith("broadcast use"):
            c["broadcast premise selection" if sign == "-" else "broadcast added"] += 1
        elif "spinoff_prover" in t:
            c["VC splitting (spinoff_prover)"] += 1
        elif "#[trigger]" in t or "#![trigger" in t:
            c["trigger selection"] += 1
        elif sign == "+" and re.match(r"(pub\s+)?(proof\s+)?fn\s", t):
            c["lemma extraction"] += 1
        elif ARM.search(t):
            c["case splitting (added)" if sign == "+" else "case-split pruning"] += 1
        elif sign == "-" and t.startswith("assert"):
            c["fact pruning (assert hints, delta debugging)"] += 1
        elif sign == "+" and t.startswith("assert"):
            c["added hints"] += 1
        elif sign == "-" and t.startswith("&&&"):
            c["invariant/goal conjunct pruning"] += 1
        elif sign == "-" and re.search(r"(lemma_|::lemma|_preserves_|\w+\(.*\);$)", t):
            c["premise pruning (lemma calls)"] += 1
    return c


def evo_rows() -> dict:
    best = {}
    for f in glob.glob(str(STUDY / "evolve_human*/*/trace.jsonl")):
        task = Path(f).parent.name
        b = best.setdefault(task, {"human_rlimit": None, "best": None, "code": None, "human": None})
        for line in open(f):
            r = json.loads(line)
            pm, cm = metrics(r["parent_metrics"]), metrics(r["child_metrics"])
            if cm.get("verified") == 1.0 and cm.get("rlimit"):
                if b["best"] is None or cm["rlimit"] < b["best"]:
                    b["best"], b["code"] = cm["rlimit"], r["child_code"]
            if str(r["iteration"]) == "1" and pm.get("rlimit"):
                b["human_rlimit"], b["human"] = pm["rlimit"], r["parent_code"]
    out = {}
    for t, b in best.items():
        if b["best"] and b["human_rlimit"] and b["human"]:
            ratio = min(1.0, b["best"] / b["human_rlimit"])
            cls = classify(b["human"], b["code"]) if ratio < 1.0 else Counter()
            out[t] = {"ratio": ratio, "classes": cls}
    return out


def short_task(t: str) -> str:
    return t.rsplit("__", 1)[-1][:38]


def dominant(shares: dict) -> str:
    if not shares:
        return "-"
    k = max(shares, key=shares.get)
    return f"{SHORT.get(k, k)} {shares[k]:.0%}"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    e4, e2, evo = e4_rows(), e2_rows(), evo_rows()
    fams = [k for k in SHORT if any(k in r["shares"] for r in e4.values())]
    lines = ["| task | human Mrl | hide only | e4 pipeline | LLM evo | " + " | ".join(SHORT[f] for f in fams)
             + " | e4 carrier | evo edits present (changed lines, heuristic) |",
             "|---" * (7 + len(fams)) + "|"]
    agg = defaultdict(float)
    for t in sorted(e4, key=lambda t: e4[t]["ratio"]):
        r = e4[t]
        for k, v in r["shares"].items():
            agg[k] += -math.log(r["ratio"]) * v
        ev = evo.get(t)
        evc = "-"
        if ev and ev["classes"]:
            evc = ", ".join(f"{SHORT.get(k, k)} {n}" for k, n in ev["classes"].most_common(4))
        lines.append(f"| {short_task(t)} | {r['base'] / 1e6:.1f} | "
                     f"{e2.get(t, float('nan')):.3f} | {r['ratio']:.3f} | "
                     f"{ev['ratio']:.3f} | " if ev else
                     f"| {short_task(t)} | {r['base'] / 1e6:.1f} | {e2.get(t, float('nan')):.3f} | {r['ratio']:.3f} | - | ")
        lines[-1] += " | ".join(f"{r['shares'].get(f, 0):.0%}" if r["shares"].get(f) else "" for f in fams)
        lines[-1] += f" | {dominant(r['shares'])} | {evc} |"
    gm = lambda xs: math.exp(sum(map(math.log, xs)) / len(xs))
    both = [t for t in e4 if t in evo]
    tot = sum(agg.values())
    summary = [
        f"Tasks: {len(e4)} e4 (all confirmed seeds 0-2: {all(r['confirmed'] for r in e4.values())}); "
        f"{len(both)} also have LLM evolution.",
        f"Geomean ratio: hide only {gm([e2[t] for t in e4 if t in e2]):.3f}, e4 pipeline {gm([e4[t]['ratio'] for t in e4]):.3f}.",
        f"On the {len(both)} evolution tasks: hide only {gm([e2[t] for t in both if t in e2]):.3f}, "
        f"e4 {gm([e4[t]['ratio'] for t in both]):.3f}, LLM evolution {gm([evo[t]['ratio'] for t in both]):.3f}, "
        f"best of e4/evo per task {gm([min(e4[t]['ratio'], evo[t]['ratio']) for t in both]):.3f}.",
        "Share of total e4 log-gain over all tasks: "
        + ", ".join(f"{SHORT.get(k, k)} {v / tot:.0%}" for k, v in sorted(agg.items(), key=lambda x: -x[1])) + ".",
        f"e4 wins on {sum(e4[t]['ratio'] < evo[t]['ratio'] for t in both)}/{len(both)} shared tasks.",
    ]
    a.out.write_text("\n".join(lines) + "\n\n" + "\n".join("- " + s for s in summary) + "\n")
    print("\n".join(lines))
    print("\n".join(summary))


if __name__ == "__main__":
    main()
