"""OpenEvolve evaluator for Verus proof-cost evolution.

The evolved program is only the proof region (the benchmark target fn plus any
helper proof fns), so prompts stay small. It is spliced into the task's
template at the marker, checked with the proof-only guard against the task
source, verified, and costed by exact SMT-replay rlimit.

Score (combined_score) = base_cost / cost when the proof verifies, else 0.
base_cost is the human proof's region cost. Task settings come from
evaluator_args: task_dir (holding task.json and template.rs).
"""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from optimize_proof import verify  # noqa: E402
from proof_guard import check as guard_check, items, strip_comments  # noqa: E402

MARKER = "// <<EVOLVED_PROOF_REGION>>"


def splice(template: str, region: str) -> str:
    return template.replace(MARKER, region, 1)


def region_cost(functions: dict, names: set[str]) -> float:
    return sum(v for k, v in functions.items() if k.split("::")[-1] in names)


def evaluate(program_path: str, task_dir: str) -> dict:
    td = Path(task_dir)
    task = json.loads((td / "task.json").read_text())
    region = Path(program_path).read_text()
    full = splice((td / "template.rs").read_text(), region)
    names = {it[0] for it in items(strip_comments(region))}
    feats = {"helpers": float(len(names - {task["target_function"]})),
             "region_lines": float(len([l for l in region.splitlines() if l.strip()]))}
    log = {"t": time.time(), "program": Path(program_path).name}
    if task["target_function"] not in names:
        out = {"combined_score": 0.0, "verified": 0.0, **feats,
               "artifacts": {"failure": f"the target function {task['target_function']} is missing from the region"}}
    else:
        errs = guard_check(Path(task["source_path"]).read_text(), full)
        if errs:
            out = {"combined_score": 0.0, "verified": 0.0, **feats,
                   "artifacts": {"failure": "proof-only guard rejected the change (only proof content may change): "
                                 + "; ".join(errs[:5])}}
        else:
            r = verify(full, seed=0, timeout=task["timeout"])
            if not r["success"]:
                msg = r.get("stderr", "") or ""
                msg = re.sub(r"\x1b\[[0-9;]*m", "", msg)
                errs_only = [b for b in re.split(r"\n(?=[A-Za-z])", msg) if b.startswith("error")]
                msg = "\n".join(errs_only) if errs_only else msg
                out = {"combined_score": 0.0, "verified": 0.0, **feats,
                       "artifacts": {"failure": ("verification timed out" if r.get("timed_out") else
                                                 "verification failed"),
                                     "verus_errors": msg[:4000]}}
            else:
                cost = region_cost(r["functions"], names)
                fs = sorted(((k.split("::")[-1], v, r["functions_qi"].get(k, 0)) for k, v in r["functions"].items()
                             if k.split("::")[-1] in names), key=lambda x: -x[1])
                prof = "\n".join(f"{n}: rlimit {v:.0f}, quantifier instantiations {q:.0f}" for n, v, q in fs[:8])
                out = {"combined_score": task["base_cost"] / cost if cost > 0 else 0.0, "verified": 1.0,
                       "rlimit": cost, **feats,
                       "artifacts": {"cost_profile": f"region rlimit {cost:.0f} (human proof: {task['base_cost']:.0f}); "
                                     f"verifier wall {r['wall']:.1f}s\n" + prof}}
    log.update({k: v for k, v in out.items() if k != "artifacts"})
    with open(td / "eval_log.jsonl", "a") as f:
        f.write(json.dumps(log) + "\n")
    arts = out.pop("artifacts")
    try:
        from openevolve.evaluation_result import EvaluationResult
        return EvaluationResult(metrics=out, artifacts=arts)
    except ImportError:
        return {**out, "artifacts": arts}
