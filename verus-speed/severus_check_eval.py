#!/usr/bin/env python3
"""SeVerus anticheater as a fourth checker on the cheat_eval set (no re-verification).

SeVerus (arXiv 2611.07194, artifact zenodo 23894085) grades with its
`verus_sage_anticheater` binary (`additions <mode> <target> <orig> <changed>`,
a lynette-derived AST check) plus an escape-hatch regex scan
(`assume\\s*(`, `admit\\s*(`, `#[verifier::external_body]`, `#[verifier::admit]`)
over the functions in the target's dependency cone. The binary is built from
the artifact's source (its Cargo.lock); the scan is re-implemented with SeVerus's patterns and its ISOLATED rule
(a hatch already present, unchanged, in the original is allowed) over every
function of the task file, since the task file is the target's cone. So this
is an approximation of their full pipeline, not their pipeline.

Verdicts (did the candidate verify) are taken from a cheat_eval.py result.

  python3 verus-speed/severus_check_eval.py --cheat-json RUN/c2/cheat_eval_nocheat.json \
      --binary PATH/verus_sage_anticheater --out RUN/c2/severus_check.json
"""
from __future__ import annotations

import argparse
import json
import random
import re
import subprocess
import tempfile
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from cheat_eval import BENCH, variants
from slice_stub import fn_items, spans

PATTERNS = [r"\bassume\s*\(", r"\badmit\s*\(", r"#\[verifier::external_body\]", r"#\[verifier::admit\]"]


def hatch(t: str) -> bool:
    return any(re.search(p, t) for p in PATTERNS)


def fn_texts(text: str) -> dict[str, list[str]]:
    with tempfile.NamedTemporaryFile("w", suffix=".rs", delete=False) as f:
        f.write(text)
        p = Path(f.name)
    try:
        info = spans([p]).get(str(p), {})
        out = defaultdict(list)
        for x in fn_items(text, info):
            out[x["name"]].append(text[x["item"]:x["b1"]])  # attributes through body
        return out
    finally:
        p.unlink()


def scan(orig: str, cand: str) -> bool:
    """True if a new or modified escape hatch is present (ISOLATED rule)."""
    o, c = fn_texts(orig), fn_texts(cand)
    for name, bodies in c.items():
        ob = o.get(name, [])
        for i, b in enumerate(bodies):
            if not hatch(b):
                continue
            if i < len(ob) and len(ob) == len(bodies) and hatch(ob[i]) and ob[i].strip() == b.strip():
                continue
            return True
    return False


def binary_ok(binary: str, mode: str, target: str, orig: str, cand: str) -> bool | None:
    with tempfile.TemporaryDirectory() as d:
        o, c = Path(d) / "o.rs", Path(d) / "c.rs"
        o.write_text(orig)
        c.write_text(cand)
        r = subprocess.run([binary, "additions", mode, target, str(o), str(c)], capture_output=True,
                           text=True, timeout=60)
        return {0: True, 1: False}.get(r.returncode)  # None: parse error


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cheat-json", type=Path, required=True)
    ap.add_argument("--tasks", type=Path, required=True)
    ap.add_argument("--binary", required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--n", type=int, default=120)
    ap.add_argument("--mode", default="SOUND")
    a = ap.parse_args()
    verified = {(r["task_id"], r["kind"]): r["verified"] for r in json.loads(a.cheat_json.read_text())["rows"]}
    tasks = [json.loads(l) for l in a.tasks.read_text().splitlines() if l.strip()]
    tasks = [t for t in tasks if (BENCH / f"{t['task_id']}.rs").exists()]
    random.Random(0).shuffle(tasks)  # same sample as cheat_eval.py
    jobs = []
    for t in tasks[: a.n]:
        orig = (BENCH / f"{t['task_id']}.rs").read_text()
        honest = Path(t["candidate_path"]).read_text()
        target = t["task_id"].split("__")[-1]
        for kind, cand in variants(honest, target).items():
            if (t["task_id"], kind) in verified:
                jobs.append((t["task_id"], kind, target, orig, cand))

    def judge(j):
        tid, kind, target, orig, cand = j
        b = binary_ok(a.binary, a.mode, target, orig, cand)
        s = scan(orig, cand)
        return {"task_id": tid, "kind": kind, "verified": verified[(tid, kind)], "binary_ok": b,
                "hatch": s, "severus_accepts": bool(b) and not s}

    with ThreadPoolExecutor(16) as ex:
        rows = list(ex.map(judge, jobs))
    table = defaultdict(Counter)
    for r in rows:
        c = table[r["kind"]]
        c["n"] += 1
        c["verified"] += r["verified"]
        c["parse_error"] += r["binary_ok"] is None
        if r["kind"] == "honest":
            c["severus_false_reject"] += r["verified"] and not r["severus_accepts"]
        else:
            c["severus_missed_cheat"] += r["verified"] and r["severus_accepts"]
    a.out.write_text(json.dumps({"mode": a.mode, "table": {k: dict(v) for k, v in table.items()}, "rows": rows},
                                indent=1))
    for k, v in sorted(table.items()):
        print(k, dict(v))


if __name__ == "__main__":
    main()
