#!/usr/bin/env python3
"""Stage 3: the four-group test of the research claim on a frozen state.

  G1 infrastructure            = solver/common of the frozen state
  G2 infra + learn(raw)        = learning/learn on the human proofs of the materials tasks
  G3 infra + learn(min)        = learning/learn on the minimized proofs of the same tasks
  G4 infra + evolved pipeline  = G1 with the frozen verifier copy as the solver's verifier (if that
                                 copy is clean and not the seed; otherwise G4 episodes = G1 episodes),
                                 then every solved proof run through the frozen pruner (no LLM)

G2 and G3 use the same learning procedure, the same tasks and the same number of
proofs; the only difference is whether the proofs were minimized. Episodes are
paired by (task, repeat). The core comparison is G3 vs G2.

  python3 -m kernel.groups --state RUN/state --tasks E --reps 0 1 --model deepseek-v4-pro --tag main
"""
from __future__ import annotations

import argparse
import json
import math
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kernel import batch, learning_eval as le, materials, paths, superopt_eval as se, tasks  # noqa: E402
from kernel import verifier_eval as ve  # noqa: E402

SEED_VERIFIER = Path(__file__).resolve().parents[1] / "seed_state/verifier"


def learned_for(state: Path, mat: Path, tag: str, kind: str) -> Path:
    out = paths.RUN / "groups" / tag / f"learned_{kind}"
    if (out / "SKILL.md").exists():
        return out
    info = le.run_learn(state / "learning", mat, out, paths.RUN / "groups" / tag / f"learn_scratch_{kind}")
    (paths.RUN / "groups" / tag / f"learn_{kind}.json").write_text(json.dumps(info, indent=1))
    leaks = materials.leak_check(out)
    if leaks:
        raise RuntimeError(f"leak in learned {kind}: {leaks[:3]}")
    return out


def post_hoc(res: dict, ep_dir: Path, pruner: Path, tag: str) -> dict:
    """Run the frozen pruner on each solved episode's final proof (no LLM)."""
    out = {}
    for k, r in res.items():
        if not r.get("solved"):
            continue
        ep = ep_dir / f"{r['task_id'][:100]}__r{r['repeat']}"
        cand = (ep / "workspace/candidate.rs").read_text()
        d = paths.RUN / "groups" / tag / "posthoc"
        d.mkdir(parents=True, exist_ok=True)
        row = se.eval_task(pruner, se.pruner_key(pruner), r["task_id"], cand, d, workers=6, deadline_s=900)
        out[f"{k[0]}__r{k[1]}"] = {"before": row.get("input_rlimit"), "after": row.get("rlimit"),
                                   "accepted": row.get("accepted"), "prune_wall_s": row.get("prune_wall_s")}
    pairs = [(v["before"], v["after"]) for v in out.values() if v["before"] and v["after"]]
    return {"per_episode": out, "n": len(pairs),
            "gm_before": gm([b for b, _ in pairs]), "gm_after": gm([a for _, a in pairs]),
            "gm_ratio": gm([a / b for b, a in pairs])}


def gm(xs):
    xs = [x for x in xs if x and x > 0]
    return math.exp(sum(map(math.log, xs)) / len(xs)) if xs else None


def summarize(groups: dict) -> dict:
    out = {}
    for g, res in groups.items():
        solved = [r for r in res.values() if r.get("solved")]
        tok = sum(le.tokens(r) for r in res.values())
        out[g] = {"episodes": len(res), "solved": len(solved),
                  "input_tokens_per_solved": tok / len(solved) if solved else None,
                  "actor_wall_per_solved": sum(r["actor_wall"] for r in res.values()) / len(solved) if solved else None,
                  "gm_final_rlimit_solved": gm([r.get("final_rlimit") for r in solved])}
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--state", type=Path, required=True)
    ap.add_argument("--tasks", default="E")
    ap.add_argument("--reps", type=int, nargs="+", default=[0, 1])
    ap.add_argument("--model", default="deepseek-v4-pro")
    ap.add_argument("--tag", required=True)
    ap.add_argument("--groups", default="G1,G2,G3,G4")
    ap.add_argument("--cap-usd", type=float, required=True)
    ap.add_argument("--workers", type=int, default=10)
    a = ap.parse_args()
    state = a.state.resolve()
    gdir = paths.RUN / "groups" / a.tag
    gdir.mkdir(parents=True, exist_ok=True)
    pruner = state / "superopt"
    ph = se.pruner_key(pruner)
    mind, rawd = paths.RUN / "materials" / f"min_{ph}", paths.RUN / "materials" / f"raw_{ph}"
    if not mind.exists():
        raise SystemExit("materials for the frozen pruner missing; build them with loop.build_min_materials()")
    ids = tasks.splits()[a.tasks] if a.tasks in tasks.splits() else a.tasks.split(",")
    cfgs = {"G1": le.config_dir(le.compose(state, None, gdir / "composed_G1"))}
    if "G2" in a.groups:
        cfgs["G2"] = le.config_dir(le.compose(state, learned_for(state, rawd, a.tag, "raw"), gdir / "composed_G2"))
    if "G3" in a.groups:
        cfgs["G3"] = le.config_dir(le.compose(state, learned_for(state, mind, a.tag, "min"), gdir / "composed_G3"))
    if "G4" in a.groups:
        v = state / "verifier"
        if ve.tree_hash(v) != ve.tree_hash(SEED_VERIFIER) and ve.clean(v):
            c4 = le.compose(state, None, gdir / "composed_G4")
            cj = json.loads((c4 / "config.json").read_text()) if (c4 / "config.json").exists() else {}
            if cj.get("verifier") != "accel":
                cj["verifier"] = "accel"
                (c4 / "config.json").write_text(json.dumps(cj))
                shutil.copytree(v, c4 / "verifier", dirs_exist_ok=True)
                cfgs["G4"] = le.config_dir(c4)
    (gdir / "configs.json").write_text(json.dumps({g: str(c) for g, c in cfgs.items()}, indent=1))
    res, dirs = {}, {}
    for g in [x for x in ("G1", "G2", "G3", "G4") if x in cfgs and x in a.groups]:
        out = paths.RUN / "episodes" / (cfgs[g].name + ("" if a.model == "deepseek-v4-pro" else f"__{a.model}"))
        rr = batch.run_batch(cfgs[g], ids, a.reps, out, workers=a.workers, budget=1200, model=a.model,
                             effort="max", label=f"stage3 {a.tag} {g}", cap_usd=a.cap_usd)
        res[g], dirs[g] = {(r["task_id"], r["repeat"]): r for r in rr}, out
    summ = {"groups": summarize(res)}
    if "G2" in res and "G3" in res:
        summ["G3_vs_G2"] = le.compare(res["G3"], res["G2"])
    if "G1" in res:
        for g in ("G2", "G3"):
            if g in res:
                summ[f"{g}_vs_G1"] = le.compare(res[g], res["G1"])
    if "G4" in a.groups:
        g4 = "G4" if "G4" in res else "G1"  # same episodes when the verifier copy is not used
        summ["G4_episodes_from"] = g4
        if g4 in res:
            summ["G4_posthoc"] = post_hoc(res[g4], dirs[g4], pruner, a.tag)
            if g4 == "G4" and "G1" in res:
                summ["G4_vs_G1"] = le.compare(res["G4"], res["G1"])
    (gdir / f"summary_{a.model}.json").write_text(json.dumps(summ, indent=1, default=str))
    print(json.dumps(summ, indent=1, default=str)[:4000])


if __name__ == "__main__":
    main()
