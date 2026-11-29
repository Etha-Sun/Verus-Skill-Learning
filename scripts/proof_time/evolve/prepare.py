#!/usr/bin/env python3
"""Prepare OpenEvolve runs for Verus proof-cost evolution, one dir per task.

Per task it writes:
  template.rs   task source (comments stripped) with the target fn replaced
                by the region marker
  seeds/*.rs    proof regions: human proof, its search-pruned version, and
                the cheapest verified DeepSeek proof (if any); each seed is
                spliced back and must verify
  task.json     target fn, source path, base (human) cost, eval timeout
  config.yaml   OpenEvolve config (DeepSeek, 3 islands, custom features)

usage: prepare.py --run-root R --tasks ID [ID ...] --out-dir D [--iterations N] [--island-seeds S]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from evaluator import MARKER, region_cost, splice  # noqa: E402
from optimize_proof import verify  # noqa: E402
from proof_guard import check as guard_check, items, strip_comments  # noqa: E402
from speed_search import region_fns  # noqa: E402

SYSTEM = """You are an expert in Verus (verified Rust) and the Z3 SMT solver.
You improve ONE verified proof so the solver does less work, measured by Z3's
exact resource count (rlimit) of the target function `{target}` plus any helper
proof functions in the evolved region. Fitness = (human proof cost) / (your
cost); a proof that fails verification or changes non-proof code scores 0.

Rules:
- The evolved program is only the proof region: `{target}` and helper
  `proof fn` lemmas you add next to it. It is pasted into the file below at
  the marker `{marker}`.
- Do not change the signature, requires/ensures, or any executable code of
  `{target}`; change only proof content (assert, assert ... by, assert forall,
  proof blocks, lemma calls, reveal, ghost/tracked bookkeeping, helper proof
  fns, #[verifier::spinoff_prover]). No assume, admit, external_body or rlimit.
- Ideas that reduce solver work: avoid asserting large predicates the goal does
  not need; prove only the instance needed; call an existing lemma instead of
  manual unfolding; move invariant reasoning into small helper lemmas or use
  spinoff_prover to shrink each query's context; choose a different proof
  strategy when the current one forces heavy unfolding. The cost profile of
  the current program, when shown, lists rlimit per function.

The full file (read-only context; the evolved region goes at the marker):
```rust
{template}
```
"""


def region_of(text: str, source: str, target: str) -> str:
    t = strip_comments(text)
    names = region_fns(t, source, target)
    return "\n\n".join(t[it[4]:it[5]] for it in items(t) if it[0] in names) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-root", type=Path, required=True)
    ap.add_argument("--tasks", nargs="+", required=True)
    ap.add_argument("--out-dir", type=Path, required=True)
    ap.add_argument("--iterations", type=int, default=20)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--model", default="deepseek-v4-pro")
    ap.add_argument("--effort", default="high")
    ap.add_argument("--island-seeds", default="deepseek_best,pruned",
                    help="extra seeds that start their own island; '' = human proof only "
                         "(other seeds are still measured as references)")
    a = ap.parse_args()
    R = a.run_root
    human = {json.loads(l)["task_id"]: json.loads(l) for l in (R / "search_heavy_tasks.jsonl").read_text().splitlines()}
    src = {json.loads(l)["task_id"]: json.loads(l) for l in (R / "e2e_heavy_all.jsonl").read_text().splitlines()}
    pool = [json.loads(l) for l in (R / "pairs/pool.jsonl").read_text().splitlines()]
    for t in a.tasks:
        td = a.out_dir / t
        (td / "seeds").mkdir(parents=True, exist_ok=True)
        target = human[t]["target_function"]
        source_path = src[t]["source_path"]
        source = Path(source_path).read_text()
        s = strip_comments(source)
        it = [x for x in items(s) if x[0] == target]
        assert len(it) == 1, f"{t}: target found {len(it)} times"
        template = s[:it[0][4]] + MARKER + s[it[0][5]:]
        (td / "template.rs").write_text(template)
        cands = {"human": human[t]["candidate_path"]}
        pruned = R / "search_heavy" / t / "best.rs"
        if pruned.exists():
            cands["pruned"] = str(pruned)
        ds = sorted((x for x in pool if x["task_id"] == t and x["cost"] > 0), key=lambda x: x["cost"])
        if ds:
            cands["deepseek_best"] = ds[0]["proof_path"]
        seeds, base, timeout = {}, None, 900
        for name, path in cands.items():
            reg = region_of(Path(path).read_text(), source, target)
            full = splice(template, reg)
            errs = guard_check(source, full)
            r = verify(full, seed=0, timeout=timeout)
            names = {x[0] for x in items(reg)}
            cost = region_cost(r.get("functions", {}), names) if r["success"] else None
            print(f"{t[-45:]:45} {name:14} guard={'ok' if not errs else errs[:2]} verified={r['success']} "
                  f"cost={cost} wall={r.get('wall', 0):.1f}s")
            if r["success"] and not errs:
                (td / "seeds" / f"{name}.rs").write_text(reg)
                seeds[name] = {"cost": cost, "wall": r["wall"]}
                if name == "human":
                    base, timeout = cost, int(max(60, 4 * r["wall"]))
        if base is None:
            print(f"SKIP {t}: human seed does not verify after splicing")
            continue
        (td / "task.json").write_text(json.dumps({"task_id": t, "target_function": target, "source_path": source_path,
                                                  "base_cost": base, "timeout": timeout, "seeds": seeds}, indent=1))
        extra = [n for n in a.island_seeds.split(",") if n]
        islands = [None] + [str(td / "seeds" / f"{n}.rs") for n in extra if n in seeds]
        cfg = {
            "max_iterations": a.iterations, "checkpoint_interval": 5, "log_level": "INFO",
            "random_seed": 0, "language": "rust", "file_suffix": ".rs",
            "diff_based_evolution": True, "max_code_length": 60000,
            "llm": {"api_base": "https://api.deepseek.com", "api_key": "${DEEPSEEK_API_KEY}",
                    "models": [{"name": a.model, "weight": 1.0}], "max_tokens": 64000,
                    "timeout": 900, "retries": 3, "retry_delay": 10, "reasoning_effort": a.effort},
            "prompt": {"system_message": SYSTEM.format(target=target, marker=MARKER, template=template),
                       "num_top_programs": 2, "num_diverse_programs": 1, "include_artifacts": True,
                       "max_artifact_bytes": 8192, "use_template_stochasticity": False},
            "database": {"population_size": 60, "archive_size": 30, "num_islands": len(islands),
                         "island_initial_programs": islands, "migration_interval": 8, "migration_rate": 0.1,
                         "feature_dimensions": ["helpers", "region_lines"], "feature_bins": 4},
            "evaluator": {"timeout": 2 * timeout + 120, "cascade_evaluation": False,
                          "parallel_evaluations": a.workers, "evaluator_args": {"task_dir": str(td)}},
            "evolution_trace": {"enabled": True, "format": "jsonl", "include_code": True,
                                "include_prompts": True, "include_failures": True,
                                "output_path": str(td / "trace.jsonl")},
        }
        import yaml  # available in the OpenEvolve venv
        (td / "config.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False, width=10**9))


if __name__ == "__main__":
    main()
