#!/usr/bin/env python3
"""Digest of the solver episodes for the meta-agent (script, no LLM).

Resource rule (2026-12-07): the meta-agent's input is summaries and profiles, not
whole raw logs. The loop refreshes RUN/digest/ at every round start and binds
only it (not RUN/episodes) into the meta-agent's sandbox.

  python3 rsi/digest.py

RUN/digest/
  README.md                 what is here
  episodes.tsv              one line per episode (all configs)
  configs.json              per-config aggregates (solved, tokens per solve, time split)
  profiles/<cfg>/<ep>.md    per-episode profile: timeline of commands / edits /
                            verification calls with exit codes and the first error
                            lines, the model's short messages, the final diff

R4 F5 (2026-12-07): a solved episode's profile has its statistics and the exit codes of its
verification calls only, no commands, no model messages, no final diff (they would hand
the meta-agent the solver's answers to E tasks); the verifier replay corpus (solver files,
including passing ones) is no longer copied here.
"""
from __future__ import annotations

import difflib
import json
import re
import shutil
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kernel import paths, sandbox as sbx, tasks  # noqa: E402

RUN = paths.RUN
OUT = RUN / "digest"
FIELDS = ["config", "kernel_hash", "task_id", "repeat", "solved", "timed_out", "infra_error", "actor_wall", "first_edit_t",
          "commands", "wrapper_calls", "wrapper_verus_wall_s", "input_tokens", "cached_tokens", "output_tokens",
          "final_rlimit", "pipeline_vs_vanilla", "problems"]
ERR = re.compile(r"(error|failed|panicked|assertion|postcondition|precondition|invariant)", re.I)


def short(s: str, n: int) -> str:
    s = " ".join(str(s).split())
    return s if len(s) <= n else s[: n - 3] + "..."


def profile(ep: Path, res: dict) -> str:
    lines = [f"# {res.get('task_id')} rep {res.get('repeat')} (config {res.get('config')})", "",
             f"solved={res.get('solved')} timed_out={res.get('timed_out')} wall={round(res.get('actor_wall') or 0)}s "
             f"first_edit={res.get('first_edit_t')}s commands={res.get('commands')} "
             f"verification calls={res.get('wrapper_calls')} ({res.get('wrapper_verus_wall_s')}s) "
             f"tokens={json.dumps(res.get('proxy_usage') or res.get('codex_usage'))[:200]}",
             f"problems={res.get('problems')}", "", "## Timeline (commands truncated; outputs: first error lines only)"]
    ev = sbx.read_regular(ep / "codex_events.jsonl", 500_000_000) or ""
    if res.get("solved"):
        codes = []
        for l in ev.splitlines():
            try:
                e = json.loads(l)
            except ValueError:
                continue
            it = e.get("item") or {}
            if e.get("type") == "item.completed" and it.get("type") == "command_execution" \
                    and "run_verus" in (it.get("command") or ""):
                codes.append(f"t={e.get('_t')}s exit {it.get('exit_code')}")
        lines[-1] = "## Solved: verification calls (exit codes only; commands, messages and the answer are withheld)"
        lines += [f"- {c}" for c in codes[:200]]
        return "\n".join(lines) + "\n"
    n = 0
    for l in ev.splitlines():
        try:
            e = json.loads(l)
        except ValueError:
            continue
        it = e.get("item") or {}
        t = e.get("_t")
        if e.get("type") != "item.completed":
            continue
        if it.get("type") == "agent_message":
            lines.append(f"- t={t}s  model: {short(it.get('text', ''), 240)}")
        elif it.get("type") == "command_execution":
            out = it.get("aggregated_output") or ""
            errs = [x for x in out.splitlines() if ERR.search(x)][:6]
            lines.append(f"- t={t}s  cmd (exit {it.get('exit_code')}, {len(out)} B out): {short(it.get('command', ''), 200)}")
            lines += [f"    | {short(x, 200)}" for x in errs]
        elif it.get("type") == "file_change":
            lines.append(f"- t={t}s  edit: {', '.join(Path(c.get('path', '')).name for c in it.get('changes', []))}")
        n += 1
        if n > 400:
            lines.append("- (timeline truncated at 400 items)")
            break
    fin = sbx.read_regular(ep / "final_judged.rs") or sbx.read_regular(ep / "workspace/candidate.rs") or ""
    try:
        src = Path(tasks.task(res["task_id"])["source_path"]).read_text()
    except Exception:
        src = ""
    diff = list(difflib.unified_diff(src.splitlines(), fin.splitlines(), "task.rs", "final.rs", lineterm="", n=1))
    lines += ["", f"## Final candidate vs task file ({len(diff)} diff lines; first 200)", "```diff", *diff[:200], "```"]
    return "\n".join(lines) + "\n"


def main() -> None:
    tmp = OUT.with_name("digest.tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    (tmp / "profiles").mkdir(parents=True)
    rows, by_cfg = [], {}
    for rj in sorted(RUN.glob("episodes/*/*/result.json")):
        res = json.loads(sbx.read_regular(rj) or "{}")
        if not res.get("task_id"):
            continue
        ep = rj.parent
        u = res.get("proxy_usage") or {}
        row = {**{k: res.get(k) for k in FIELDS}, "input_tokens": u.get("input_tokens"),
               "cached_tokens": u.get("cached_tokens"), "output_tokens": u.get("output_tokens"),
               "config": res.get("config") or ep.parent.name}
        rows.append(row)
        by_cfg.setdefault(row["config"], []).append(row)
        d = tmp / "profiles" / ep.parent.name
        d.mkdir(exist_ok=True)
        (d / f"{ep.name}.md").write_text(profile(ep, res))
    with (tmp / "episodes.tsv").open("w") as f:
        f.write("\t".join(FIELDS) + "\n")
        for r in rows:
            f.write("\t".join(short(r.get(k), 120) if k == "problems" else str(r.get(k)) for k in FIELDS) + "\n")
    agg = {}
    for c, rs in by_cfg.items():
        ok = [r for r in rs if r["solved"] and not r.get("infra_error")]
        valid = [r for r in rs if not r.get("infra_error")]
        tok = [r["input_tokens"] for r in ok if r.get("input_tokens")]
        agg[c] = {"episodes": len(rs), "valid": len(valid), "solved": len(ok),
                  "solved_fraction": round(len(ok) / len(valid), 3) if valid else None,
                  "median_input_tokens_per_solve": statistics.median(tok) if tok else None,
                  "median_wall_solved_s": statistics.median([r["actor_wall"] for r in ok]) if ok else None,
                  "verify_share_of_wall": round(sum(r["wrapper_verus_wall_s"] or 0 for r in valid) /
                                                max(1e-9, sum(r["actor_wall"] or 0 for r in valid)), 3) if valid else None}
    (tmp / "configs.json").write_text(json.dumps(agg, indent=1))
    (tmp / "README.md").write_text(__doc__)
    shutil.rmtree(OUT, ignore_errors=True)
    tmp.rename(OUT)
    print(f"digest: {len(rows)} episodes, {len(agg)} configs -> {OUT}")


if __name__ == "__main__":
    main()
