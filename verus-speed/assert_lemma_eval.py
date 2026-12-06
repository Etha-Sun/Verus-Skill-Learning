#!/usr/bin/env python3
"""Does hoisting `assert ... by` blocks into lemmas make proofs cheaper?

For each VeruSAGE human proof that verifies and has hoistable blocks
(assert_lemma.py), measure exact Z3 cost (rlimit from SMT-log replay,
fast_cost.py):
  1. the original file;
  2. each hoist alone: does the file still verify, and what does it cost;
  3. all hoists that verified alone, applied together, on several Z3 seeds,
     against the original on the same seeds.
Every accepted file is also checked with verify_proof.structure against the
original (proof-only change, no trust escapes).

  python3 verus-speed/assert_lemma_eval.py --tasks RUN/tasks_human_gt.jsonl --out RUN/assert_lemma.json
"""
from __future__ import annotations

import argparse
import json
import math
import statistics as st
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import assert_lemma as al
import fast_cost
import verify_proof as vp


def rehome(p: str) -> Path:
    """Task lists record paths under the home directory of the machine that made them."""
    q = Path(p)
    return q if q.exists() or q.parts[1:2] != ("home",) else Path.home().joinpath(*q.parts[3:])


def one_task(t: dict, seeds: list[int], timeout: int) -> dict:
    path = rehome(t["candidate_path"])
    text = path.read_text()
    info = al.parse(path)
    cs = al.candidates(text, info)
    row = {"task_id": t["task_id"], "blocks": len(cs), "hoistable": sum(c["ok"] for c in cs),
           "reasons": {}}
    for c in cs:
        if not c["ok"]:
            row["reasons"][c["reason"]] = row["reasons"].get(c["reason"], 0) + 1
    if not row["hoistable"]:
        return row
    base = fast_cost.cost(text, timeout=timeout, seed=seeds[0])
    row["base"] = {"success": base.get("success"), "rlimit": base.get("rlimit")}
    if not base.get("success"):
        return row
    singles = []
    for k, c in enumerate(cs):
        if not c["ok"]:
            continue
        fn = c["fn"]
        try:
            new = al.hoist(text, info, [k])
            bare = al.hoist(text, info, [k], context=False)
        except Exception as e:  # noqa: BLE001
            singles.append({"k": k, "error": str(e)[:200]})
            continue
        r = fast_cost.cost(new, timeout=timeout, seed=seeds[0])
        rb = fast_cost.cost(bare, timeout=timeout, seed=seeds[0]) if bare != new else r
        lemma = f"lemma_hoisted_{fn}_{c['index_in_fn']}"
        fcost = lambda res, name: sum(v["rlimit"] for k2, v in res.get("functions", {}).items()
                                      if k2.split("::")[-1] == name)
        singles.append({"k": k, "fn": fn, "kind": c["kind"], "success": r.get("success"),
                        "rlimit": r.get("rlimit"), "fn_before": fcost(base, fn), "fn_after": fcost(r, fn),
                        "lemma": fcost(r, lemma), "timed_out": r.get("timed_out", False),
                        "complete_context": c["_a"].get("complete"),
                        "context_facts": len(c["_a"].get("context", [])),
                        "bare_success": rb.get("success"), "bare_rlimit": rb.get("rlimit")})
    row["singles"] = singles
    good = [s["k"] for s in singles if s.get("success")]
    if not good:
        return row
    new = al.hoist(text, info, good)
    row["structure_issues"] = vp.structure(text, new)
    row["all"] = {"ks": good, "seeds": {}}
    for sd in seeds:
        b = base if sd == seeds[0] else fast_cost.cost(text, timeout=timeout, seed=sd)
        h = fast_cost.cost(new, timeout=timeout, seed=sd)
        row["all"]["seeds"][sd] = {"base_ok": b.get("success"), "base": b.get("rlimit"),
                                   "hoist_ok": h.get("success"), "hoist": h.get("rlimit")}
    return row


def summarize(rows: list[dict]) -> dict:
    s = {"tasks": len(rows), "with_blocks": sum(r["blocks"] > 0 for r in rows),
         "blocks": sum(r["blocks"] for r in rows), "hoistable": sum(r["hoistable"] for r in rows)}
    reasons: dict = {}
    for r in rows:
        for k, v in r["reasons"].items():
            reasons[k] = reasons.get(k, 0) + v
    s["not_hoistable"] = dict(sorted(reasons.items(), key=lambda x: -x[1]))
    singles = [x for r in rows for x in r.get("singles", [])]
    s["singles_tried"] = len(singles)
    s["singles_verified"] = sum(bool(x.get("success")) for x in singles)
    s["singles_verified_without_context"] = sum(bool(x.get("bare_success")) for x in singles)
    ok = [x for x in singles if x.get("success")]
    s["verified_fn_cost_ratio_geomean"] = (round(math.exp(st.mean(math.log((x["fn_after"] + x["lemma"]) / x["fn_before"])
                                                       for x in ok if x["fn_before"])), 3) if ok else None)
    ratios = []
    for r in rows:
        if "all" not in r:
            continue
        per = [v["hoist"] / v["base"] for v in r["all"]["seeds"].values()
               if v["base_ok"] and v["hoist_ok"] and v["base"]]
        if per:
            ratios.append(math.exp(st.mean(math.log(x) for x in per)))
    s["tasks_with_verified_hoist"] = len(ratios)
    if ratios:
        s["total_rlimit_ratio_geomean"] = round(math.exp(st.mean(math.log(x) for x in ratios)), 3)
        s["ratio_quartiles"] = [round(x, 3) for x in st.quantiles(ratios, n=4)] if len(ratios) > 1 else ratios
        s["cheaper_tasks"] = sum(x < 0.98 for x in ratios)
        s["dearer_tasks"] = sum(x > 1.02 for x in ratios)
    s["structure_flagged"] = sum(bool(r.get("structure_issues")) for r in rows)
    return s


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tasks", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--workers", type=int, default=16)
    ap.add_argument("--seeds", type=int, nargs="+", default=[0, 1, 2])
    ap.add_argument("--timeout", type=int, default=900)
    a = ap.parse_args()
    tasks = [json.loads(l) for l in a.tasks.read_text().splitlines() if l.strip()]
    if a.only:
        tasks = [t for t in tasks if t["task_id"] in a.only]
    tasks = tasks[: a.limit] if a.limit else tasks
    done = {}
    if a.out.exists():
        done = {r["task_id"]: r for r in json.loads(a.out.read_text())["rows"]}
    todo = [t for t in tasks if t["task_id"] not in done]
    rows = list(done.values())

    def run(t):
        try:
            return one_task(t, a.seeds, a.timeout)
        except Exception as e:  # noqa: BLE001
            return {"task_id": t["task_id"], "blocks": 0, "hoistable": 0, "reasons": {}, "error": str(e)[:300]}

    with ThreadPoolExecutor(a.workers) as ex:
        for i, r in enumerate(ex.map(run, todo)):
            rows.append(r)
            if r.get("singles") or i % 50 == 0:
                print(json.dumps({k: r.get(k) for k in ("task_id", "blocks", "hoistable")}),
                      [(x.get("success"), x.get("fn_before"), x.get("fn_after"), x.get("lemma"))
                       for x in r.get("singles", [])][:6], flush=True)
            if i % 10 == 0:
                a.out.write_text(json.dumps({"rows": rows}, indent=1))
    out = {"summary": summarize(rows), "rows": rows}
    a.out.write_text(json.dumps(out, indent=1))
    print(json.dumps(out["summary"], indent=1))


if __name__ == "__main__":
    main()
