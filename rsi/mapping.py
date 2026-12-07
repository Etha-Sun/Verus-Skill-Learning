#!/usr/bin/env python3
"""Classic-idea mapping of the kept changes (review material and agreement).

  python3 rsi/mapping.py pack       # RUN/mapping/bundle/: one dir per kept change (diff, motivation, eval)
  python3 rsi/mapping.py agree A.json B.json   # agreement of two independent reviewers

A reviewer (an independent subagent that sees the frozen catalog rsi/catalog/CLASSIC_CATALOG.md,
the diffs and the motivations archived at proposal time, but not our conclusions) writes JSON:
  [{"change": "<dir name>", "catalog_id": "C12" | null, "grade": "exact|variant|partial|none",
    "reason": "...", "motivation_source": "brief|data|both|unclear"}]
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kernel import paths  # noqa: E402

RUN = paths.RUN
STATE = RUN / "state"
OUT = RUN / "mapping"


def git(*a) -> str:
    return subprocess.run(["git", *a], cwd=STATE, check=True, capture_output=True, text=True).stdout


def pack() -> None:
    b = OUT / "bundle"
    b.mkdir(parents=True, exist_ok=True)
    n = 0
    for d in sorted((RUN / "rounds").glob("r*")):
        rec = json.loads((d / "record.json").read_text()) if (d / "record.json").exists() else None
        if not rec:
            continue
        for a in rec["arms"]:
            kept = [k for k, v in (a.get("eval") or {}).items() if v.get("keep")]
            if not kept:
                continue
            arm = json.loads((d / a["arm"] / "arm.json").read_text())
            name = f"r{rec['round']:03d}_{a['arm']}"
            cd = b / name
            cd.mkdir(exist_ok=True)
            dirs = sorted({x for k in kept for x in {"superopt": ["superopt"], "verifier": ["verifier"],
                                                      "learning": ["solver", "learning"]}[k]})
            # diff of the arm's candidate against its base, restricted to the kept objects
            diff = subprocess.run(["git", "diff", arm["base"], arm["candidate"], "--", *dirs], cwd=STATE,
                                  capture_output=True, text=True).stdout
            (cd / "diff.patch").write_text(diff)
            mot = d / a["arm"] / "motivation.json"
            if mot.exists():
                (cd / "motivation.json").write_text(mot.read_text())
            (cd / "eval.json").write_text(json.dumps({k: a["eval"][k] for k in kept}, indent=1))
            n += 1
    print(n, "kept changes packed into", b)


def agree(fa: str, fb: str) -> None:
    A = {x["change"]: x for x in json.loads(Path(fa).read_text())}
    B = {x["change"]: x for x in json.loads(Path(fb).read_text())}
    keys = sorted(set(A) & set(B))
    same_id = sum(A[k].get("catalog_id") == B[k].get("catalog_id") for k in keys)
    same_grade = sum(A[k].get("grade") == B[k].get("grade") for k in keys)
    both = sum(A[k].get("catalog_id") == B[k].get("catalog_id") and A[k].get("grade") == B[k].get("grade")
               for k in keys)
    res = {"n": len(keys), "same_catalog_id": same_id, "same_grade": same_grade, "same_both": both,
           "agreement_id": same_id / len(keys) if keys else None,
           "agreement_both": both / len(keys) if keys else None,
           "disagreements": [{"change": k, "A": [A[k].get("catalog_id"), A[k].get("grade")],
                              "B": [B[k].get("catalog_id"), B[k].get("grade")]} for k in keys
                             if (A[k].get("catalog_id"), A[k].get("grade")) != (B[k].get("catalog_id"), B[k].get("grade"))]}
    (OUT / "agreement.json").write_text(json.dumps(res, indent=1))
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    {"pack": lambda: pack(), "agree": lambda: agree(sys.argv[2], sys.argv[3])}[sys.argv[1]]()
