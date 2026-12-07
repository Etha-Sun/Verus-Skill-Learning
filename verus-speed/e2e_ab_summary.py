#!/usr/bin/env python3
"""Summarize an e2e A/B (e2e_codex.py out dir with one subdir per condition).

Per condition: episodes, solved, timeouts, tokens (input / cached / uncached /
output; Codex reports usage only for episodes that end before the budget, so
token medians are over completed episodes and timeouts are listed apart,
unless the run used usage_proxy: then proxy_usage covers every episode),
agent Verus calls, actor wall, and the final proof's exact total rlimit
(post.json total_before / total_after when post_optimize ran). Per task: solved
count per condition over repeats, and a paired sign count.

  python3 verus-speed/e2e_ab_summary.py RUN/e9_skill/dev_v1 [--md OUT.md]
"""
from __future__ import annotations

import argparse
import json
import math
import statistics as st
from collections import defaultdict
from pathlib import Path


def load(root: Path) -> list[dict]:
    rows = []
    for f in sorted(root.glob("*/*/result.json")):
        r = json.loads(f.read_text())
        post = f.parent / "post.json"
        if post.exists():
            p = json.loads(post.read_text())
            r["rl_before"], r["rl_after"] = p.get("total_before"), p.get("total_after")
            r["post_ok"] = p.get("verify_proof_okay")
        pu = r.get("proxy_usage")
        if pu and pu.get("responses"):  # proxy counts every response, also of timed-out episodes
            r["usage"] = {"input_tokens": pu["input_tokens"], "cached_input_tokens": pu["cached_tokens"],
                          "output_tokens": pu["output_tokens"]}
        rows.append(r)
    return rows


def med(xs):
    xs = [x for x in xs if x is not None]
    return st.median(xs) if xs else float("nan")


def gm(xs):
    xs = [x for x in xs if x]
    return math.exp(sum(map(math.log, xs)) / len(xs)) if xs else float("nan")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("root", type=Path)
    ap.add_argument("--md", type=Path)
    a = ap.parse_args()
    rows = load(a.root)
    conds = sorted({r["condition"] for r in rows})
    out = []
    out.append("| cond | episodes | solved | timeouts | med input M (completed) | med uncached M | med output k | "
               "input M / solved | Verus calls med | actor wall med s | final rlimit gm (solved, M) | after post gm |")
    out.append("|---" * 12 + "|")
    for c in conds:
        rs = [r for r in rows if r["condition"] == c]
        done = [r for r in rs if r.get("usage")]
        sol = [r for r in rs if r.get("solved")]
        inp = [r["usage"].get("input_tokens", 0) for r in done]
        cac = [r["usage"].get("cached_input_tokens", 0) for r in done]
        outk = [r["usage"].get("output_tokens", 0) for r in done]
        tot_in_solved = sum(r["usage"].get("input_tokens", 0) for r in sol if r.get("usage"))
        out.append(
            f"| {c} | {len(rs)} | {len(sol)} ({len(sol) / len(rs):.0%}) | {sum(bool(r.get('timed_out')) for r in rs)} | "
            f"{med(inp) / 1e6:.2f} | {med([i - k for i, k in zip(inp, cac)]) / 1e6:.3f} | {med(outk) / 1e3:.1f} | "
            f"{(sum(inp) / 1e6 / len(sol)) if sol else float('nan'):.2f} | {med([r.get('agent_verus_calls') for r in rs]):.0f} | "
            f"{med([r.get('actor_wall') for r in rs]):.0f} | {gm([r.get('rl_before') for r in sol]) / 1e6:.2f} | "
            f"{gm([r.get('rl_after') or r.get('rl_before') for r in sol if r.get('rl_before')]) / 1e6:.2f} |")
    out.append("")
    per = defaultdict(lambda: defaultdict(list))
    for r in rows:
        per[r["task_id"]][r["condition"]].append(bool(r.get("solved")))
    out.append("| task | " + " | ".join(f"{c} solved" for c in conds) + " |")
    out.append("|---" * (1 + len(conds)) + "|")
    wins = defaultdict(int)
    for t in sorted(per):
        cnt = {c: sum(per[t][c]) for c in conds}
        out.append(f"| {t.rsplit('__', 1)[-1][:40]} | " + " | ".join(f"{cnt[c]}/{len(per[t][c])}" for c in conds) + " |")
        if len(conds) == 2:
            x, y = cnt[conds[0]], cnt[conds[1]]
            wins[conds[0] if x > y else conds[1] if y > x else "tie"] += 1
    if wins:
        out.append("")
        out.append("Per-task solved-count wins: " + ", ".join(f"{k} {v}" for k, v in wins.items()))
    text = "\n".join(out)
    print(text)
    if a.md:
        a.md.write_text(text + "\n")


if __name__ == "__main__":
    main()
