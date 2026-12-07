#!/usr/bin/env python3
"""Non-LLM proof-cost optimizer: classic operators, rlimit decides (no LLM).

Operator families (each can be switched off for ablation with --ops):
  hide     definition-level premise selection with CEGAR-style local reveal
           (MePo/SInE premise selection; opaque/reveal as in IronFleet):
           G(f) = `hide(f);` for the function, L(f) = G(f) + `reveal(f)` inside
           every assert that mentions f
  prune    context pruning by deletion (asserts, assert-by/forall blocks,
           reveals, lemma calls, single conjuncts, match arms that fall to `_`,
           `broadcast use`), i.e. removing facts that the goal does not need
  spinoff  `#[verifier::spinoff_prover]` on a region fn: its own solver query
           with a context pruned to what the fn reaches (VC splitting / theory
           isolation by query)
Search: rounds of (all singles in parallel with a cost cap) + greedy
composition of the winners; stop at a fixed point. Final proof is confirmed
with a normal two-solve replay on seeds 0-2 and the proof-only guard.

  python3 verus-speed/opt_pipeline.py --task-dir EVOLVE_TASK_DIR --region seeds/human.rs \
      --out OUT_DIR [--ops hide,prune,spinoff] [--workers 16]
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts/proof_time"))
sys.path.insert(0, str(HERE.parent / "scripts/proof_time/evolve"))
sys.path.insert(0, str(HERE))

import hide_search as hs  # noqa: E402
from evaluator import splice  # noqa: E402
from optimize_proof import verify as two_solve_verify  # noqa: E402
from proof_guard import check as guard_check, items, strip_comments  # noqa: E402
import prune_ext  # noqa: E402

MIN_GAIN = 0.02
PRUNE_OPS = {"del_assert", "del_assert_by", "del_assert_forall", "del_reveal", "del_call",
             "del_conjunct", "del_arm", "del_broadcast_use"}


def names_of(region: str) -> set[str]:
    return {it[0] for it in items(strip_comments(region))}


def gen_ops(region: str, target: str, fns: list[dict], families: set[str], hidden: set[str]) -> list[dict]:
    """Operator instances as {key, family, apply(region) -> region | None}."""
    ops = []
    if "hide" in families:
        for f in fns:
            if f["path"] in hidden:
                continue
            for local in (False, True):
                ops.append({"key": ("hide", f["path"], local), "family": "hide",
                            "apply": (lambda r, f=f, local=local: hs.op_hide(r, target, f, local))})
    pk = (PRUNE_OPS if "prune" in families else set()) | ({"add_spinoff"} if "spinoff" in families else set())
    if pk:
        for v in prune_ext.variants(region, pk):
            k = prune_ext.key(v)
            fam = "spinoff" if v["kind"] == "add_spinoff" else "prune"

            def apply(r, k=k, pk=pk):
                for w in prune_ext.variants(r, {k[0]}):
                    if prune_ext.key(w) == k:
                        return w["text"]
                return None
            ops.append({"key": k, "family": fam, "apply": apply})
    return ops


def run(td: Path, region0: str, out: Path, families: set[str], workers: int, top: int,
        max_rounds: int, timeout: int) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    task = json.loads((td / "task.json").read_text())
    template = (td / "template.rs").read_text()
    source = Path(task["source_path"]).read_text()
    target = task["target_function"]
    log = (out / "log.jsonl").open("w")
    t0 = time.monotonic()
    n_eval = 0

    def measure(region: str, cap: float | None) -> dict:
        full = splice(template, region)
        if guard_check(source, full):
            return {"ok": False, "cost": None, "guard": True}
        return hs.measure(full, names_of(region) | {target}, cap, timeout)

    base = measure(region0, None)
    n_eval += 1
    if not base["ok"]:
        return {"error": "seed does not verify"}
    fns = []
    if "hide" in families:
        full0 = splice(template, region0)
        counts = hs.qi_counts(full0, timeout)
        allf = hs.spec_fns(full0)
        for f in allf:
            f["qi"] = hs.attribute(f, counts)
        fns = sorted((f for f in allf if f["qi"] > 0), key=lambda f: -f["qi"])[:top]
    cur, cur_cost, applied, hidden = region0, base["cost"], [], set()
    for rnd in range(max_rounds):
        ops = gen_ops(cur, target, fns, families, hidden)
        cands = []
        for op in ops:
            t = op["apply"](cur)
            if t is not None and t != cur:
                cands.append((op, t))

        def job(c):
            return c[0], measure(c[1], cur_cost)

        with cf.ThreadPoolExecutor(workers) as pool:
            res = list(pool.map(job, cands))
        n_eval += len(res)
        for op, m in res:
            log.write(json.dumps({"round": rnd, "phase": "single", "key": str(op["key"]), "family": op["family"],
                                  **m}) + "\n")
        wins = sorted(((op, m) for op, m in res if m["ok"] and m["cost"] < cur_cost * (1 - MIN_GAIN)),
                      key=lambda x: x[1]["cost"])
        improved = False
        for op, m in wins:
            t = op["apply"](cur)
            if t is None or t == cur:
                continue
            mm = measure(t, cur_cost)
            n_eval += 1
            log.write(json.dumps({"round": rnd, "phase": "greedy", "key": str(op["key"]), "family": op["family"],
                                  **mm}) + "\n")
            if mm["ok"] and mm["cost"] < cur_cost * (1 - MIN_GAIN):
                applied.append({"round": rnd, "key": str(op["key"]), "family": op["family"],
                                "single_ratio": m["cost"] / base["cost"], "before": cur_cost, "after": mm["cost"]})
                cur, cur_cost, improved = t, mm["cost"], True
                if op["family"] == "hide":
                    hidden.add(op["key"][1])
        log.flush()
        if not improved:
            break
    search_wall = time.monotonic() - t0
    full = splice(template, cur)
    names = names_of(cur) | {target}
    conf = []
    for seed in (0, 1, 2):
        r = two_solve_verify(full, seed=seed, timeout=timeout * 3)
        c = sum(v for k, v in r.get("functions", {}).items() if k.split("::")[-1] in names) if r["success"] else None
        conf.append({"seed": seed, "ok": r["success"], "cost": c, "wall": r.get("wall")})
    (out / "final_region.rs").write_text(cur)
    (out / "final.rs").write_text(full)
    summary = {"task_id": task["task_id"], "families": sorted(families), "base": base["cost"],
               "final_fast": cur_cost, "ratio": cur_cost / base["cost"],
               "confirm": conf, "confirmed": all(c["ok"] for c in conf),
               "guard_errors": guard_check(source, full), "applied": applied,
               "n_eval": n_eval, "rounds": rnd + 1, "search_wall_s": round(search_wall, 1)}
    (out / "summary.json").write_text(json.dumps(summary, indent=1))
    return summary


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--task-dir", type=Path, required=True)
    ap.add_argument("--region", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--ops", default="hide,prune,spinoff")
    ap.add_argument("--workers", type=int, default=16)
    ap.add_argument("--top", type=int, default=30)
    ap.add_argument("--max-rounds", type=int, default=4)
    ap.add_argument("--timeout", type=int, default=300)
    a = ap.parse_args()
    s = run(a.task_dir, a.region.read_text(), a.out, set(a.ops.split(",")), a.workers, a.top,
            a.max_rounds, a.timeout)
    print(json.dumps({k: v for k, v in s.items() if k != "applied"}, indent=1))


if __name__ == "__main__":
    main()
