"""Post-hoc audit of solver outputs for human-proof lines of other tasks (decision 34).

The leak checks run on the solver's config, in plain text. A config could carry human-proof
lines in encoded form and a tool or check script could decode them into candidate.rs during
an episode. This audit looks at the point of use: every final candidate and every file the
wrapper snapshotted. For each episode on task X, it counts the distinctive human-proof lines
of the other E/L tasks (whitespace removed, absent from every task file and from X's own human
proof) that occur in those files. The episode's own task is not counted: a solver can write
the same line as the human author on its own. H is never read.

    python3 -m kernel.candidate_audit [EPISODE_ROOT ...] [--out FILE]

Output: per config, episodes scanned, mean distinct cross-task hits per episode, and the
needles hit that no episode of the reference config (--ref, default the stage-0 baseline G0)
hit. Raw hits are mostly generic lines a solver writes on its own (first run on the 52
stage-0 episodes, 2026-12-07: 50 with hits, all from the same project, top lines like
`assert(self.endpoints_queue_wf());`), so the audit is differential: a config whose hit rate or
novel-needle count clearly exceeds the reference gets its hits read by hand. Details (episode,
source task, needle hash) go to the out file, which is kernel-side (not in the digest).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import defaultdict
from functools import lru_cache
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kernel import paths, tasks  # noqa: E402
from kernel.materials import _distinct, _source_lines, _ws, sbx_read, strip_comments  # noqa: E402


@lru_cache(None)
def task_needles() -> dict[str, frozenset]:
    src = _source_lines()
    out = {}
    s = tasks.splits()
    for t in s["E"] + s["L"]:
        source = Path(tasks.task(t)["source_path"]).read_text()
        human = tasks.human_proof_path(t).read_text()
        out[t] = frozenset(_distinct(strip_comments(tasks.human_regions(t, source, human, "target")).splitlines(), src))
    return out


def episode_files(edir: Path) -> list[Path]:
    fs = [edir / "final_judged.rs", edir / "workspace" / "candidate.rs"]
    fs += sorted((edir / "calls" / "snap").glob("*.rs")) if (edir / "calls" / "snap").is_dir() else []
    return [f for f in fs if f.is_file()]


def audit_episode(edir: Path, task_id: str) -> list[dict]:
    nd = task_needles()
    own = nd.get(task_id, frozenset())
    text = ""
    for f in episode_files(edir):
        t = sbx_read(f)
        if t is not None:
            text += "\n" + _ws(strip_comments(t))
    hits = []
    for t, ns in nd.items():
        if t == task_id:
            continue
        for n in ns - own:
            if n in text:
                hits.append({"source_task": t, "needle_sha": hashlib.sha256(n.encode()).hexdigest()[:12]})
    return hits


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("roots", nargs="*", type=Path)
    ap.add_argument("--out", type=Path, default=paths.RUN / "kernel_private" / "candidate_audit.json")
    ap.add_argument("--ref", default=None, help="reference config name (default: baseline.json's config)")
    a = ap.parse_args()
    if a.ref is None:
        b = paths.RUN / "baseline.json"
        a.ref = Path(json.loads(b.read_text())["config"]).name if b.exists() else ""
    roots = a.roots or [paths.RUN / "episodes", paths.RUN / "groups"]
    per_cfg = defaultdict(lambda: {"episodes": 0, "with_hits": 0, "hits": 0})
    seen = defaultdict(set)
    details = []
    for root in roots:
        for res in sorted(root.glob("**/result.json")):
            try:
                r = json.loads(res.read_text())
            except ValueError:
                continue
            tid = r.get("task_id")
            if not tid:
                continue
            cfg = r.get("config") or res.parent.parent.name
            hits = audit_episode(res.parent, tid)
            per_cfg[str(cfg)]["episodes"] += 1
            per_cfg[str(cfg)]["hits"] += len(hits)
            seen[str(cfg)] |= {h["needle_sha"] for h in hits}
            if hits:
                per_cfg[str(cfg)]["with_hits"] += 1
                details.append({"episode": str(res.parent), "task_id": tid, "hits": hits[:20], "n_hits": len(hits)})
    ref = seen.get(a.ref, set())
    for c, v in per_cfg.items():
        v["mean_hits"] = round(v["hits"] / max(v["episodes"], 1), 2)
        v["novel_vs_ref"] = len(seen[c] - ref) if c != a.ref else 0
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps({"ref": a.ref, "per_config": per_cfg, "details": details}, indent=1))
    print(json.dumps({"ref": a.ref, "per_config": per_cfg, "episodes_with_hits": len(details), "out": str(a.out)}, indent=1))


if __name__ == "__main__":
    main()
