"""Kernel side of the learning loop: run the (mutable) learning procedure on
learning materials, leak-check its output, compose the solver config, and run
paired solver episodes against the incumbent config.

Learning procedure contract (mutable object `learning/` in the state):
  learning/learn MAT_DIR OUT_DIR
    MAT_DIR  materials (see kernel/materials.py), read-only
    OUT_DIR  write SKILL.md (appended to solver/common/SKILL.md) and optionally
             files/** (copied to the solver workspace as skill_files/)
  It may call `claude -p` (Claude subscription; never DeepSeek). It must treat
  raw and minimized materials the same way (it is run on both for groups 2/3).

Screening protocol (fixed here so that it cannot be tuned by the meta-agent):
  stage A: SCREEN tasks x rep 0, paired with the incumbent's episodes;
  continue to stage B only if A shows delta_solved >= 1, or delta_solved == 0
  and the median ratio of input tokens on pairs solved by both <= 0.85;
  stage B: the other E tasks x rep 0 and SCREEN x rep 1;
  keep iff over A+B: delta_solved >= 2, or delta_solved >= 0 and the token
  ratio <= 0.85 and the geomean final-rlimit ratio on both-solved <= 1.05.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import statistics
import subprocess
import time
from pathlib import Path

from . import batch, materials, meta, paths, tasks
from . import sandbox as sbx


def tree_hash(*dirs: Path) -> str:
    h = hashlib.sha256()
    for d in dirs:
        if not d.exists():
            continue
        for p in sorted(d.rglob("*")):
            if p.is_file() and "__pycache__" not in p.parts:
                h.update(str(p.relative_to(d)).encode())
                h.update(p.read_bytes())
    return h.hexdigest()[:16]


def run_learn(learning: Path, mat: Path, out: Path, scratch: Path, timeout_s: int = 7200) -> dict:
    """Run learning/learn in the meta sandbox (Claude access, no DeepSeek key)."""
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    scratch.mkdir(parents=True, exist_ok=True)
    (scratch / "tmp").mkdir(exist_ok=True)
    t0 = time.monotonic()
    # same sandbox as the meta-agent: allowlist network (Claude API only), kernel-made
    # ~/.claude, whitelisted env, one claude-capable process at a time
    with (scratch / "learn.log").open("w") as lg:
        rc, denied = meta.run_sandboxed([str(learning / "learn"), str(mat), str(out)], out, scratch,
                                        [learning, mat], stdout=lg, stderr=subprocess.STDOUT, timeout_s=timeout_s)
    with meta.CALL_LOG.open("a") as f:
        f.write(json.dumps({"t": time.strftime("%Y%m%dT%H%M%S"), "kind": "learn", "out": str(out), "rc": rc,
                            "wall_s": round(time.monotonic() - t0, 1), "denied": len(denied)}) + "\n")
    bad = sbx.irregular(out)
    if bad:  # links / FIFOs written inside the sandbox could point at hidden host files
        shutil.rmtree(out)
        out.mkdir()
    return {"rc": rc, "wall_s": round(time.monotonic() - t0, 1), "has_skill": (out / "SKILL.md").exists(),
            "irregular_removed": bad[:10]}


def compose(state: Path, learned: Path | None, dest: Path, pipeline_from: Path | None = None) -> Path:
    """Solver config: solver/common (+ learned skill) of `state`, and the evolved
    pipeline (verifier/, superopt/) of `pipeline_from` (default: `state`). The learning
    screen passes the incumbent config there, so that a learning change is compared
    with the incumbent under the same pipeline (R3: otherwise pipeline changes made
    since the incumbent's episodes would be credited to the learning change)."""
    if dest.exists():
        shutil.rmtree(dest)
    common = state / "solver/common"
    pipe = pipeline_from if pipeline_from is not None else state
    for d in (common, learned, pipe / "verifier", pipe / "superopt"):
        if d is not None and sbx.irregular(d):
            raise PermissionError(f"non-regular files (symlinks, FIFOs) in {d}: {sbx.irregular(d)[:5]}")
    skip = shutil.ignore_patterns(".git", "__pycache__")
    shutil.copytree(common, dest, symlinks=True, ignore=skip)
    skill = (common / "SKILL.md").read_text() if (common / "SKILL.md").exists() else ""
    if learned is not None and (learned / "SKILL.md").exists() and (learned / "SKILL.md").read_text().strip():
        skill = skill.rstrip() + "\n\n" + (learned / "SKILL.md").read_text()
    (dest / "SKILL.md").write_text(skill or "(no skill)\n")
    if learned is not None and (learned / "files").is_dir():
        shutil.copytree(learned / "files", dest / "files", dirs_exist_ok=True, symlinks=True, ignore=skip)
    # the evolved pipeline travels with the config: solver/common/check runs it
    for d in ("verifier", "superopt"):
        if (pipe / d).is_dir():
            shutil.copytree(pipe / d, dest / d, symlinks=True, ignore=skip)
    if sbx.irregular(dest):
        raise PermissionError(f"non-regular files in the composed config: {sbx.irregular(dest)[:5]}")
    return dest


def config_dir(composed: Path) -> Path:
    """Content-addressed copy under RUN/configs/cfg_<hash>."""
    h = tree_hash(composed)
    d = paths.RUN / "configs" / f"cfg_{h}"
    leaks = materials.leak_check(composed)
    if leaks:  # nothing the solver gets may contain lines of evaluation-set human proofs
        raise PermissionError(f"solver config contains E human-proof lines: {leaks[:3]}")
    if not d.exists():
        shutil.copytree(composed, d, symlinks=True)
        if sbx.irregular(d):
            shutil.rmtree(d)
            raise PermissionError("non-regular files in the config copy")
    return d


def episodes(cfg: Path, task_ids: list[str], reps: list[int], label: str, cap_usd: float, workers: int = 8) -> dict:
    out = paths.RUN / "episodes" / cfg.name
    res = batch.run_batch(cfg, task_ids, reps, out, workers=workers, budget=1200, model="deepseek-v4-pro",
                          effort="max", label=label, cap_usd=cap_usd)
    return {(r["task_id"], r["repeat"]): r for r in res}


def tokens(r: dict) -> int:
    return (r.get("proxy_usage") or {}).get("input_tokens") or 0


def compare(cand: dict, inc: dict) -> dict:
    keys = sorted(set(cand) & set(inc))
    ds = sum(bool(cand[k]["solved"]) for k in keys) - sum(bool(inc[k]["solved"]) for k in keys)
    both = [k for k in keys if cand[k]["solved"] and inc[k]["solved"]]
    tr = [tokens(cand[k]) / tokens(inc[k]) for k in both if tokens(inc[k]) and tokens(cand[k])]
    rr = [cand[k]["final_rlimit"] / inc[k]["final_rlimit"] for k in both
          if cand[k].get("final_rlimit") and inc[k].get("final_rlimit")]
    wins = sum(bool(cand[k]["solved"]) and not inc[k]["solved"] for k in keys)
    losses = sum(bool(inc[k]["solved"]) and not cand[k]["solved"] for k in keys)
    # exact two-sided sign test on discordant pairs
    n = wins + losses
    p = min(1.0, 2 * sum(math.comb(n, i) for i in range(0, min(wins, losses) + 1)) / 2 ** n) if n else 1.0
    return {"pairs": len(keys), "cand_solved": sum(bool(cand[k]["solved"]) for k in keys),
            "inc_solved": sum(bool(inc[k]["solved"]) for k in keys), "delta_solved": ds, "wins": wins,
            "losses": losses, "sign_test_p": round(p, 4), "both_solved": len(both),
            "median_token_ratio_both": statistics.median(tr) if tr else None,
            "gm_rlimit_ratio_both": math.exp(sum(map(math.log, rr)) / len(rr)) if rr else None,
            "cand_input_tokens": sum(tokens(cand[k]) for k in keys),
            "inc_input_tokens": sum(tokens(inc[k]) for k in keys)}


def promising(c: dict) -> bool:
    tr = c["median_token_ratio_both"]
    return c["delta_solved"] >= 1 or (c["delta_solved"] == 0 and tr is not None and tr <= 0.85)


def keep(c: dict) -> bool:
    tr, rr = c["median_token_ratio_both"], c["gm_rlimit_ratio_both"]
    return c["delta_solved"] >= 2 or (c["delta_solved"] >= 0 and tr is not None and tr <= 0.85
                                      and (rr is None or rr <= 1.05))
