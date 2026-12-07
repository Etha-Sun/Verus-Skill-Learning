#!/usr/bin/env python3
"""Definition-level premise selection for a verified Verus proof (no LLM).

Classic idea: premise selection (MePo, SInE) with opaque/reveal as in IronFleet,
refined CEGAR-style. Heavy proofs spend most quantifier instantiations
unfolding spec fn definitions (and the quantifiers inside them). Verus lets a
proof hide an open spec fn for the rest of a function body (`hide(f);`, a
pure proof statement: it only removes facts, so it cannot make a wrong proof
pass) and reveal it again in a local block (`assert(P) by { reveal(f); }`).

Operators on the target function, per candidate spec fn f (ranked by the
instantiations attributed to f in a QI profile):
  G(f)  insert `hide(f);` at the start of the body
  L(f)  G(f) plus `reveal(f);` inside every assert that mentions f
        (plain asserts become `assert(P) by { reveal(f); }`)
Search: all singles in parallel with a cost cap, then greedy composition of
the winners (each step must verify and cut cost by >= MIN_GAIN), then a final
two-solve check on seeds 0-2 and the proof-only guard.

  python3 verus-speed/hide_search.py --task-dir EVOLVE_TASK_DIR --region seeds/human.rs --out OUT_DIR
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import json
import re
import subprocess
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts/proof_time"))
sys.path.insert(0, str(HERE.parent / "scripts/proof_time/evolve"))
sys.path.insert(0, str(HERE))

import fast_cost  # noqa: E402
from evaluator import splice  # noqa: E402
from measure_candidates import DEFAULT_VERUS, verus_env  # noqa: E402
from optimize_proof import verify as two_solve_verify  # noqa: E402
from proof_guard import check as guard_check, items, match_brace, strip_comments  # noqa: E402
from prune_proof import assert_spans  # noqa: E402

FNSPANS = Path.home() / ".cache/verus-skill/build/fnspans/release/fnspans"
Z3 = DEFAULT_VERUS.parent / "z3"
QI_LINE = re.compile(r"\[quantifier_instances\]\s+(\S+)\s+:\s+(\d+)")
MIN_GAIN = 0.02


def spec_fns(text: str) -> list[dict]:
    with tempfile.NamedTemporaryFile("w", suffix=".rs", delete=False) as f:
        f.write(text)
    out = json.loads(subprocess.run([str(FNSPANS), f.name], capture_output=True, text=True).stdout)
    Path(f.name).unlink()
    res, seen = [], set()
    for fn in out["functions"]:
        ty = fn.get("self_ty")
        if fn["mode"] != "spec" or (ty and ty.startswith("<")):
            continue
        ty = re.sub(r"\s*<.*", "", ty).strip() if ty else None
        path = f"{ty}::{fn['name']}" if ty else fn["name"]
        if path not in seen:
            seen.add(path)
            res.append({"name": fn["name"], "ty": ty, "path": path})
    return res


def qi_counts(text: str, timeout: int = 900) -> Counter:
    counts: Counter = Counter()
    with tempfile.TemporaryDirectory(prefix="hqi-") as tmp:
        (Path(tmp) / "candidate.rs").write_text(text)
        subprocess.run([str(DEFAULT_VERUS), "candidate.rs", "--log", "smt", "--log-dir", "lg"],
                       cwd=tmp, env=verus_env(), capture_output=True, timeout=timeout)
        for log in sorted((Path(tmp) / "lg").glob("*.smt2")):
            body = "\n".join(l for l in log.read_text().splitlines() if not l.strip().startswith("(get-info"))
            p = subprocess.run([str(Z3), "-in"], input="(set-option :smt.qi.profile true)\n" + body,
                               capture_output=True, text=True, timeout=timeout)
            for q, n in QI_LINE.findall(p.stdout + p.stderr):
                counts[q] += int(n)
    return counts


def attribute(fn: dict, counts: Counter) -> int:
    name, ty = fn["name"], fn["ty"]
    tot = 0
    for q, n in counts.items():
        if q.startswith("user_"):
            hit = f"__{name}_" in q and (ty is None or f"__{ty}__" in q)
        elif q.startswith("internal_"):
            hit = (f".{name}.?" in q or f"!{name}.?" in q) and (ty is None or f".{ty}." in q or f"!{ty}." in q)
        else:
            hit = False
        tot += n if hit else 0
    return tot


def target_body(text: str, target: str) -> tuple[int, int]:
    its = [it for it in items(text) if it[0] == target and it[3]]
    if len(its) != 1:
        raise ValueError(f"{len(its)} bodies named {target}")
    body_end = its[0][5]
    body_start = body_end - len(its[0][3])
    assert text[body_start] == "{", text[body_start:body_start + 20]
    return body_start, body_end


def op_hide(text: str, target: str, fn: dict, local: bool) -> str | None:
    bs, be = target_body(text, target)
    path = fn["path"]
    pat = re.compile(r"\b" + re.escape(fn["name"]) + r"\s*\(")
    new = text
    if local:
        spans = assert_spans(text, [(bs, be)])
        edits = []
        for s, e in spans:
            stmt = text[s:e]
            if not pat.search(stmt):
                continue
            if re.search(r"\)\s*by\s*\(", stmt):
                continue  # by (nonlinear_arith) etc.: separate query, leave alone
            m = re.search(r"\bby\s*\{", stmt)
            if m:
                edits.append((s + m.end(), s + m.end(), f" reveal({path}); "))
            else:
                k = stmt.rstrip().rstrip(";")
                if not k.endswith(")"):
                    continue
                edits.append((s, e, k + f" by {{ reveal({path}); }};\n"))
        if not edits:
            return None
        for s, e, rep in sorted(edits, reverse=True):
            new = new[:s] + rep + new[e:]
    return new[:bs + 1] + f"\n        hide({path});" + new[bs + 1:]


def region_cost(r: dict, names: set[str]) -> float:
    return sum(v["rlimit"] for k, v in r["functions"].items() if k.split("::")[-1] in names)


def measure(text: str, names: set[str], cap: float | None, timeout: int) -> dict:
    t0 = time.monotonic()
    r = fast_cost.cost(text, timeout=timeout, cap=cap)
    ok = bool(r.get("success"))
    return {"ok": ok, "cost": region_cost(r, names) if ok else None, "wall": time.monotonic() - t0,
            "capped": r.get("capped", False), "timed_out": r.get("timed_out", False)}


def search(full: str, source: str, target: str, names: set[str], out: Path, workers: int,
           top: int, timeout: int) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    log = (out / "log.jsonl").open("a")
    t_start = time.monotonic()
    base = measure(full, names, None, timeout)
    if not base["ok"]:
        return {"error": "input does not verify"}
    counts = qi_counts(full, timeout)
    fns = spec_fns(full)
    for f in fns:
        f["qi"] = attribute(f, counts)
    total_qi = sum(counts.values())
    cands = sorted((f for f in fns if f["qi"] > 0), key=lambda f: -f["qi"])[:top]
    singles = []
    for f in cands:
        for local in (False, True):
            t = op_hide(full, target, f, local)
            if t is not None:
                singles.append({"fn": f["path"], "qi": f["qi"], "local": local, "text": t})
    n_eval = 1

    def job(v):
        return {**{k: v[k] for k in ("fn", "qi", "local")}, **measure(v["text"], names, base["cost"], timeout)}

    with cf.ThreadPoolExecutor(workers) as pool:
        res = list(pool.map(job, singles))
    n_eval += len(res)
    for r in res:
        log.write(json.dumps({"phase": "single", **r}) + "\n")
    winners = sorted((r for r in res if r["ok"] and r["cost"] < base["cost"] * (1 - MIN_GAIN)),
                     key=lambda r: r["cost"])
    # greedy composition, best first; one operator per fn
    cur, cur_cost, applied, done = full, base["cost"], [], set()
    for w in winners:
        if w["fn"] in done:
            continue
        f = next(f for f in fns if f["path"] == w["fn"])
        t = op_hide(cur, target, f, w["local"])
        if t is None:
            continue
        m = measure(t, names, cur_cost, timeout)
        n_eval += 1
        log.write(json.dumps({"phase": "greedy", "fn": w["fn"], "local": w["local"], **m}) + "\n")
        if m["ok"] and m["cost"] < cur_cost * (1 - MIN_GAIN):
            cur, cur_cost = t, m["cost"]
            applied.append({"fn": w["fn"], "local": w["local"], "single_ratio": w["cost"] / base["cost"],
                            "cum_ratio": cur_cost / base["cost"]})
            done.add(w["fn"])
    log.flush()
    search_wall = time.monotonic() - t_start
    # confirm: proof-only guard against the task source, two-solve exact cost on seeds 0-2
    guard = guard_check(source, cur)
    conf = []
    for seed in (0, 1, 2):
        r = two_solve_verify(cur, seed=seed, timeout=timeout * 3)
        c = sum(v for k, v in r.get("functions", {}).items() if k.split("::")[-1] in names) if r["success"] else None
        conf.append({"seed": seed, "ok": r["success"], "cost": c, "wall": r.get("wall")})
    hb = two_solve_verify(full, seed=0, timeout=timeout * 3)
    hcost = sum(v for k, v in hb.get("functions", {}).items() if k.split("::")[-1] in names)
    (out / "final.rs").write_text(cur)
    summary = {"target": target, "base_fast": base["cost"], "base_two_solve": hcost,
               "final_fast": cur_cost, "ratio_fast": cur_cost / base["cost"],
               "confirm": conf, "guard_errors": guard,
               "ratio_seed0": (conf[0]["cost"] / hcost) if conf[0]["ok"] and hcost else None,
               "applied": applied, "n_candidates": len(cands), "n_eval": n_eval,
               "search_wall_s": round(search_wall, 1), "total_qi": total_qi,
               "cand_qi": [(f["path"], f["qi"]) for f in cands]}
    (out / "summary.json").write_text(json.dumps(summary, indent=1))
    return summary


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--task-dir", type=Path, required=True)
    ap.add_argument("--region", type=Path, required=True, help="proof region file (e.g. seeds/human.rs)")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--workers", type=int, default=24)
    ap.add_argument("--top", type=int, default=30)
    ap.add_argument("--timeout", type=int, default=300)
    a = ap.parse_args()
    task = json.loads((a.task_dir / "task.json").read_text())
    region = a.region.read_text()
    full = splice((a.task_dir / "template.rs").read_text(), region)
    names = {it[0] for it in items(strip_comments(region))}
    s = search(full, Path(task["source_path"]).read_text(), task["target_function"], names, a.out,
               a.workers, a.top, a.timeout)
    print(json.dumps({k: v for k, v in s.items() if k != "cand_qi"}, indent=1))


if __name__ == "__main__":
    main()
