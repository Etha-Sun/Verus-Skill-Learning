#!/usr/bin/env python3
"""Extended greedy pruning of a proof region (no LLM).

Classic-idea operators on the human proof region of an evolution task dir:
  context pruning (premise selection, as in Shake / unsat cores, done by
  measured deletion):
    del_assert / del_assert_by / del_assert_forall   (old operators)
    del_reveal, del_broadcast_use                    (old operators)
    del_call         delete one call statement, e.g. a lemma call
                     `cluster.lemma_always_x(spec);` or `seq_push_lemma::<T>();`
    del_conjunct     delete one single-line `&&& ...` conjunct
    empty_arm        replace one `Pat => { ... }` match-arm body by `{}`
    del_arm          delete one such arm when a later `_ =>` arm catches it
  splitting:
    add_spinoff      #[verifier::spinoff_prover] on one region fn (old operator)
Exec code, specs and signatures are protected by the proof-only guard; a
variant that changes them is rejected. Phase 1 measures every single
operator on the human proof; phase 2 applies the beneficial ones greedily
(best first, kept only if still verified and cheaper); phase 3 re-verifies
the final region on seeds 1 and 2. --ops picks the operator set, so the old
operator set can be rerun under the same measurement.

usage: prune_ext.py --out OUT [--ops old|ext] [--workers 6] TASK_DIR ...
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

from evaluator import region_cost, splice  # noqa: E402
from optimize_proof import verify  # noqa: E402
from proof_guard import check as guard_check, items, strip_comments  # noqa: E402
from prune_proof import assert_spans, match_brace  # noqa: E402

OLD = {"del_assert", "del_assert_by", "del_assert_forall", "del_reveal", "del_broadcast_use", "add_spinoff"}
CALL_START = re.compile(r"(?m)^[ \t]*(?!let\b|assert\b|return\b|if\b|match\b|while\b|for\b|loop\b|else\b)"
                        r"[A-Za-z_][\w:<>]*(\s*\.\s*[A-Za-z_]\w*(::<[^>]*>)?)*\s*\(")
ARM = re.compile(r"(?m)^[ \t]*[A-Za-z_][\w:]*(\s*\([^\n]*\))?\s*=>\s*\{[ \t]*$")
CONJ = re.compile(r"(?m)^[ \t]*&&&[^\n]*$")


def balanced(s: str) -> bool:
    return all(s.count(o) == s.count(c) for o, c in ("()", "[]", "{}"))


def call_end(text: str, s: int) -> int | None:
    j, depth = text.index("(", s), 0
    while j < len(text):
        c = text[j]
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
            if depth < 0:
                return None
        elif c == ";" and depth == 0:
            return j + 1
        elif c == "\n" and depth == 0 and not text[s:j].rstrip().endswith((")", ",")):
            return None
        j += 1
    return None


def variants(text: str, ops: set[str]) -> list[dict]:
    out = []
    def add(kind, fn, s, e, repl=""):
        if kind in ops:
            out.append({"kind": kind, "fn": fn, "stmt": text[s:e].strip(), "text": text[:s] + repl + text[e:]})
    for it in items(text):
        fs, fe = it[4], it[5]
        for s, e in assert_spans(text, [(fs, fe)]):
            st = text[s:e]
            kind = ("del_assert_forall" if re.match(r"\s*assert\s+forall", st) else
                    "del_assert_by" if re.search(r"\)\s*by\s*(\(|\{)", st) else "del_assert")
            add(kind, it[0], s, e)
        body = text[fs:fe]
        for m in re.finditer(r"(?m)^[ \t]*reveal(_with_fuel)?\s*\([^;]*\);[ \t]*$", body):
            add("del_reveal", it[0], fs + m.start(), fs + m.end())
        for m in CALL_START.finditer(body):
            s = fs + m.start()
            e = call_end(text, s)
            if e and e <= fe and not text[s:e].lstrip().startswith("reveal"):
                add("del_call", it[0], s, e)
        for m in CONJ.finditer(body):
            if balanced(m.group(0)):
                add("del_conjunct", it[0], fs + m.start(), fs + m.end())
        for m in ARM.finditer(body):
            b = fs + m.end() - 1
            while text[b] != "{":
                b -= 1
            e = match_brace(text, b)
            if e <= fe and text[b + 1:e - 1].strip():
                add("empty_arm", it[0], b, e, "{}")
                if re.search(r"(?m)^[ \t]*_\s*=>", text[e:fe]):  # case falls through to the wildcard arm
                    k = re.match(r"[ \t]*,?[ \t]*\n?", text[e:])
                    add("del_arm", it[0], fs + m.start(), e + k.end())
        if "spinoff_prover" not in text[max(0, fs - 200): fs + 200] and "add_spinoff" in ops:
            out.append({"kind": "add_spinoff", "fn": it[0], "stmt": f"spinoff {it[0]}",
                        "text": text[:fs] + "#[verifier::spinoff_prover]\n" + text[fs:]})
    for m in re.finditer(r"(?m)^[ \t]*broadcast\s+use\s[^;]*;[ \t]*$", text):
        add("del_broadcast_use", None, m.start(), m.end())
    return out


def key(v):
    return (v["kind"], v["fn"], " ".join(v["stmt"].split()))


def measure(td: Path, task: dict, region: str, seed: int = 0) -> dict:
    full = splice((td / "template.rs").read_text(), region)
    try:
        names = {it[0] for it in items(strip_comments(region))}
    except ValueError as e:
        return {"verified": False, "failure": f"malformed: {e}"}
    if task["target_function"] not in names:
        return {"verified": False, "failure": "target missing"}
    if guard_check(Path(task["source_path"]).read_text(), full):
        return {"verified": False, "failure": "guard"}
    r = verify(full, seed=seed, timeout=task["timeout"])
    if not r["success"]:
        return {"verified": False, "failure": "timeout" if r.get("timed_out") else "verify"}
    return {"verified": True, "cost": region_cost(r["functions"], names)}


def run(td: Path, a) -> dict:
    task = json.loads((td / "task.json").read_text())
    od = a.out / task["task_id"]
    od.mkdir(parents=True, exist_ok=True)
    if (od / "final.json").exists():
        return json.loads((od / "final.json").read_text())
    text = strip_comments((td / "seeds" / "human.rs").read_text())
    base = measure(td, task, text)
    if not base["verified"]:
        out = {"task_id": task["task_id"], "skipped": base["failure"]}
        (od / "final.json").write_text(json.dumps(out))
        return out
    vs = variants(text, a.ops)
    with ThreadPoolExecutor(a.workers) as pool:
        res = list(pool.map(lambda v: measure(td, task, v["text"]), vs))
    singles = []
    for v, r in zip(vs, res):
        singles.append({"kind": v["kind"], "fn": v["fn"], "stmt": v["stmt"][:1500], **r,
                        "ratio": r["cost"] / base["cost"] if r["verified"] else None})
    with (od / "singles.jsonl").open("w") as f:
        for s in singles:
            f.write(json.dumps(s) + "\n")
    good = sorted([s for s in singles if s["ratio"] is not None and s["ratio"] < 0.995], key=lambda s: s["ratio"])
    cur, cur_cost, applied = text, base["cost"], []
    for s in good:
        k = (s["kind"], s["fn"], " ".join(s["stmt"].split()))
        match = [v for v in variants(cur, a.ops) if key(v) == k]
        if len(match) != 1:
            continue
        r = measure(td, task, match[0]["text"])
        if r["verified"] and r["cost"] < cur_cost:
            cur, cur_cost = match[0]["text"], r["cost"]
            applied.append({"kind": s["kind"], "stmt": s["stmt"][:300], "single_ratio": s["ratio"],
                            "cum_ratio": cur_cost / base["cost"]})
    seeds_ok = all(measure(td, task, cur, seed=sd)["verified"] for sd in (1, 2)) if applied else True
    (od / "best.rs").write_text(cur)
    by_kind = {}
    for s in singles:
        d = by_kind.setdefault(s["kind"], {"n": 0, "verified": 0, "cheaper": 0})
        d["n"] += 1
        d["verified"] += bool(s["ratio"])
        d["cheaper"] += bool(s["ratio"] and s["ratio"] < 0.995)
    out = {"task_id": task["task_id"], "human_cost": base["cost"], "best_cost": cur_cost,
           "ratio": cur_cost / base["cost"], "n_singles": len(singles), "by_kind": by_kind,
           "applied": applied, "seeds_ok": seeds_ok}
    (od / "final.json").write_text(json.dumps(out, indent=1))
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--ops", choices=["old", "ext"], default="ext")
    ap.add_argument("--workers", type=int, default=6, help="variants in parallel per task")
    ap.add_argument("--tasks-parallel", type=int, default=2)
    ap.add_argument("dirs", nargs="+", type=Path)
    a = ap.parse_args()
    a.ops = OLD if a.ops == "old" else OLD | {"del_call", "del_conjunct", "empty_arm", "del_arm"}
    a.out.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(a.tasks_parallel) as pool:
        for out in pool.map(lambda td: run(td, a), a.dirs):
            print(json.dumps({k: out.get(k) for k in ("task_id", "ratio", "n_singles", "seeds_ok", "skipped")}), flush=True)


if __name__ == "__main__":
    main()
