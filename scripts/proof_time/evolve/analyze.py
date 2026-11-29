#!/usr/bin/env python3
"""Summarize evolution runs: parent -> child pairs, diff sizes, best lineage.

For each task dir (with trace.jsonl and task.json) it prints:
  - every verified child: cost ratio vs parent, diff size (+/- lines),
    per-function cost changes from the cost profiles;
  - the lineage from the human proof to the best child;
and writes all pairs to OUT/pairs.jsonl (task, iteration, parent/child cost,
ratio, lines added/removed, diff text, per-function cost before/after).

usage: analyze.py --out OUT TASK_DIR [TASK_DIR ...]
"""
from __future__ import annotations

import argparse
import difflib
import json
import re
from pathlib import Path


def norm(c: str) -> str:
    return "\n".join(l.rstrip() for l in (c or "").strip().splitlines() if l.strip())


def diff(a: str, b: str):
    d = [l for l in difflib.unified_diff(norm(a).splitlines(), norm(b).splitlines(), lineterm="", n=0)
         if l[:1] in "+-" and not l.startswith(("+++", "---"))]
    return d, sum(l.startswith("+") for l in d), sum(l.startswith("-") for l in d)


def profile(arts) -> dict:
    out = {}
    for m in re.finditer(r"^(\w+): rlimit (\d+), quantifier instantiations (\d+)",
                         (arts or {}).get("cost_profile", ""), re.M):
        out[m.group(1)] = (int(m.group(2)), int(m.group(3)))
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("dirs", nargs="+", type=Path)
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    allp = []
    for td in a.dirs:
        if not (td / "trace.jsonl").exists():
            continue
        task = json.loads((td / "task.json").read_text())
        rows = [json.loads(l) for l in open(td / "trace.jsonl")]
        human = norm((td / "seeds" / "human.rs").read_text())
        by_code = {}
        prof = {}
        code = {d["child_id"]: d["child_code"] for d in rows}
        for d in rows:
            prof[d["child_id"]] = profile(d.get("artifacts"))
            if not d.get("parent_code"):  # parent left the archive; recover its code
                d["parent_code"] = code.get(d["parent_id"]) or (
                    human if d["parent_metrics"].get("rlimit") == task["base_cost"] else "")
        print(f"\n## {task['task_id']}  human {task['base_cost']/1e6:.2f}M")
        for d in sorted(rows, key=lambda d: d["iteration"]):
            pm, cm = d["parent_metrics"], d["child_metrics"]
            lines, add, rem = diff(d["parent_code"], d["child_code"])
            v = cm.get("verified", 0) >= 1
            ratio = cm["rlimit"] / pm["rlimit"] if v and pm.get("rlimit") else None
            rec = {"task": task["task_id"], "iteration": d["iteration"], "parent_id": d["parent_id"],
                   "child_id": d["child_id"], "parent_cost": pm.get("rlimit"),
                   "child_cost": cm.get("rlimit") if v else None, "verified": v, "ratio": ratio,
                   "added": add, "removed": rem, "parent_is_human": norm(d["parent_code"]) == human,
                   "child_profile": prof.get(d["child_id"]), "parent_profile": prof.get(d["parent_id"]),
                   "failure": (d.get("artifacts") or {}).get("failure"),
                   "diff": "\n".join(lines), "task_dir": str(td),
                   "parent_code": d["parent_code"], "child_code": d["child_code"]}
            allp.append(rec)
            by_code[d["child_id"]] = d
            print(f" it{d['iteration']:>2} {pm.get('rlimit',0)/1e6:6.2f}M -> "
                  f"{(cm['rlimit']/1e6 if v else 0):6.2f}M ratio={ratio and round(ratio,3)} +{add}/-{rem}"
                  f"{' FAIL' if not v else ''}")
        v = [d for d in rows if d["child_metrics"].get("verified")]
        if v:
            best = min(v, key=lambda d: d["child_metrics"]["rlimit"])
            chain = [best]
            while chain[-1]["parent_id"] in by_code:
                chain.append(by_code[chain[-1]["parent_id"]])
            print(" lineage to best:", " -> ".join(
                f"it{d['iteration']}({d['child_metrics']['rlimit']/1e6:.2f}M)" for d in reversed(chain)))
    with open(a.out / "pairs.jsonl", "w") as f:
        for r in allp:
            f.write(json.dumps(r) + "\n")


if __name__ == "__main__":
    main()
