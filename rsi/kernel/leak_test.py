#!/usr/bin/env python3
"""Leak test: the solver sandbox must not expose any human-written proof.

For every task in E and L (and, without reading them, the held-out e2e tasks)
we take distinctive lines of the human target proof that do not occur in the
task's input file, then search the whole filesystem visible inside the
episode sandbox for them (grep -rF over /, skipping /proc /sys /dev). Also
checks that agent commands have no network (Codex workspace-write sandbox)
and that known ground-truth locations are not visible.
Pass = 0 hits. Writes RUN/audit/leak_test.json.

Held-out proof lines are used only as grep needles inside this script; they
are never printed or stored (only per-task hit counts are).
"""
from __future__ import annotations

import json
import os
import random
import re
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kernel import episode as ep, paths, sandbox as sbx, tasks  # noqa: E402

sys.path.insert(0, str(paths.REPO / "scripts/proof_time"))
from proof_guard import items, strip_comments  # noqa: E402


def needles(task_id: str, human: str, source: str, k: int = 4) -> list[str]:
    name = task_id.rsplit("__", 1)[-1]
    src_lines = {l.strip() for l in source.splitlines()}
    body = "".join(it[3] for it in items(strip_comments(human)) if it[0] == name)
    cand = [l.strip() for l in body.splitlines()
            if len(l.strip()) >= 40 and l.strip() not in src_lines and re.search(r"[a-z_]{4,}", l)]
    random.Random(task_id).shuffle(cand)
    return cand[:k]


def main() -> None:
    s = tasks.splits()
    edir = Path(tempfile.mkdtemp(prefix="leaktest_", dir=paths.RUN))
    for d in ("tmp", "workspace"):
        (edir / d).mkdir()
    ep.prepare_kernel_ro()
    report = {"tasks": {}, "probes": {}}
    groups = {"E": s["E"], "L": s["L"], "H_e2e": s["H_e2e"]}
    all_needles = {}
    for g, ids in groups.items():
        for t in ids:
            src = Path(tasks.task(t)["source_path"]).read_text()
            hp = Path(tasks.human_index()[t]["human"])  # held-out: read only inside this script
            all_needles[t] = (g, needles(t, hp.read_text(), src))
    nfile = edir / "needles.txt"
    flat = sorted({n for _, ns in all_needles.values() for n in ns})
    nfile.write_text("\n".join(flat) + "\n")
    # one grep over the whole visible filesystem inside the sandbox
    pre = ep.sandbox_prefix(edir)
    # the needle file itself lives in the episode dir: exclude it
    cmd = pre + ["bash", "-c", f"grep -rIlF -f '{nfile}' / --exclude-dir=proc --exclude-dir=sys --exclude-dir=dev "
                                f"2>/dev/null | grep -v '^{edir}' | head -50"]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=7200)
    hits = [l for l in r.stdout.splitlines() if l.strip()]
    report["grep_hits"] = hits
    # positive control: the same needles must be found on the host in the benchmark sources
    pc = subprocess.run(["bash", "-c", f"grep -rIlF -f '{nfile}' '{paths.BENCH}/source-projects' 2>/dev/null | wc -l"],
                        capture_output=True, text=True)
    report["positive_control_host_files"] = int(pc.stdout.strip() or 0)
    report["n_needles"] = len(flat)
    report["tasks"] = {t: {"group": g, "needles": len(ns)} for t, (g, ns) in all_needles.items()}
    # direct probes of ground-truth and private locations
    probes = {
        "bench_source_projects": str(paths.BENCH / "source-projects"),
        "human_gt_candidates": str(paths.STUDY / "human-gt"),
        "run_root": str(paths.HOME / "verus-skill-runs"),
        "repo": str(paths.REPO),
        "private": str(paths.SECRETS.parent),
        "user_home": str(Path.home()),
        "claude_state": str(Path.home() / ".claude"),
    }
    # bound mount points (and their parent skeleton dirs) are expected to be visible
    allowed = [str(edir), str(ep.KERNEL_RO), str(paths.NODE.resolve()), str(paths.CACHE / "rustup"),
               str(paths.CACHE / "cargo"), str(paths.TOOLCHAIN)]

    def ok(path: str) -> bool:
        return any(path == a or path.startswith(a + "/") or a.startswith(path + "/") for a in allowed)

    for k, pth in probes.items():
        q = subprocess.run(pre + ["bash", "-c", f"find '{pth}' -maxdepth 4 2>/dev/null | head -2000"],
                           capture_output=True, text=True)
        extra = [l for l in q.stdout.splitlines() if l.strip() and not ok(l.strip())]
        report["probes"][k] = {"unexpected_visible": len(extra), "examples": extra[:3]}
    # network for agent commands: through Codex's own workspace-write sandbox, inside bwrap
    env = sbx.clean_env(dict(os.environ), CODEX_HOME=str(edir / "codex_home"))
    (edir / "codex_home").mkdir(exist_ok=True)
    q = subprocess.run(pre + [str(paths.NODE / "bin/codex"), "sandbox", "-c", 'sandbox_mode="workspace-write"', "--",
                              "bash", "-c", "curl -s -m 8 https://github.com >/dev/null && echo NET_OPEN || echo NET_BLOCKED"],
                       capture_output=True, text=True, env=env, cwd=edir / "workspace", timeout=60)
    report["agent_network"] = "blocked" if "NET_BLOCKED" in q.stdout else ("open" if "NET_OPEN" in q.stdout else q.stdout[-200:] + q.stderr[-200:])
    report["pass"] = (not hits) and report["positive_control_host_files"] > 0 and all(v["unexpected_visible"] == 0 for v in report["probes"].values()) \
        and report["agent_network"] == "blocked"
    nfile.unlink()
    out = paths.RUN / "audit" / "leak_test.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(report, indent=1))
    print(json.dumps({k: report[k] for k in ("n_needles", "grep_hits", "positive_control_host_files", "probes", "agent_network", "pass")}, indent=1))
    subprocess.run(["rm", "-rf", str(edir)])


if __name__ == "__main__":
    main()
