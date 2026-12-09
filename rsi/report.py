#!/usr/bin/env python3
"""Curves and tables from the loop's records (no plotting library needed: SVG).

  python3 rsi/report.py            # writes RUN/report/{curve_objects.svg, curve_improver.svg, rounds.md}

Curve 1 (objects, per round): incumbent superopt geomean rlimit ratio vs human (L tasks),
incumbent verifier-copy latency ratio vs vanilla, learning incumbent solved fraction.
The solved fraction is always on the same grid, E x rep 0 (30 episodes; a point with a
missing or infra_error episode is left out, not computed on fewer). For the stage-0 config
it is the baseline's own episodes; for a kept learning config those are the same episodes
its keep decision was made on (stage A screen x rep 0 + stage B rest x rep 0), so they are
drawn as a separate series labelled selection-biased (winner's curse). Unbiased numbers come
from the four groups' fresh episodes (reps >= 100), listed in rounds.md.
Curve 2 (improver, per version): downstream gain per round of each improver version, in the
order versions were created, with the duel outcomes; this is the recursion evidence.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kernel import paths, tasks  # noqa: E402

RUN = paths.RUN
OUT = RUN / "report"


def svg_lines(series: dict[str, list[tuple[float, float]]], title: str, xlabel: str, ylabel: str,
              w: int = 760, h: int = 420, ylog: bool = False) -> str:
    import math
    pts = [p for s in series.values() for p in s if p[1] is not None]
    if not pts:
        return f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="80"><text x="10" y="40">{title}: no data</text></svg>'
    f = (lambda v: math.log10(v)) if ylog else (lambda v: v)
    xs = [p[0] for p in pts]
    ys = [f(p[1]) for p in pts if p[1] > 0 or not ylog]
    x0, x1 = min(xs), max(xs) if max(xs) > min(xs) else min(xs) + 1
    y0, y1 = min(ys), max(ys)
    if y1 - y0 < 1e-9:
        y0, y1 = y0 - 0.5, y1 + 0.5
    pad = 0.05 * (y1 - y0)
    y0, y1 = y0 - pad, y1 + pad
    L, R, T, B = 70, 180, 40, 50
    X = lambda x: L + (x - x0) / (x1 - x0) * (w - L - R)
    Y = lambda y: h - B - (f(y) - y0) / (y1 - y0) * (h - T - B)
    colors = ["#2a6fdb", "#d1495b", "#00a37a", "#8a5cf6", "#e08a00", "#555555"]
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" font-family="sans-serif" font-size="12">',
           f'<text x="{L}" y="22" font-size="14">{title}</text>',
           f'<line x1="{L}" y1="{h - B}" x2="{w - R}" y2="{h - B}" stroke="#999"/>',
           f'<line x1="{L}" y1="{T}" x2="{L}" y2="{h - B}" stroke="#999"/>',
           f'<text x="{(L + w - R) / 2}" y="{h - 12}" text-anchor="middle">{xlabel}</text>',
           f'<text x="16" y="{(T + h - B) / 2}" transform="rotate(-90 16 {(T + h - B) / 2})" text-anchor="middle">{ylabel}</text>']
    for k in range(5):
        yv = y0 + (y1 - y0) * k / 4
        lab = 10 ** yv if ylog else yv
        yy = h - B - (yv - y0) / (y1 - y0) * (h - T - B)
        out.append(f'<text x="{L - 6}" y="{yy + 4}" text-anchor="end">{lab:.3g}</text>')
        out.append(f'<line x1="{L}" y1="{yy}" x2="{w - R}" y2="{yy}" stroke="#eee"/>')
    for xv in sorted(set(xs)):
        out.append(f'<text x="{X(xv)}" y="{h - B + 16}" text-anchor="middle">{xv:g}</text>')
    for i, (name, s) in enumerate(series.items()):
        c = colors[i % len(colors)]
        s = [p for p in s if p[1] is not None and (p[1] > 0 or not ylog)]
        if not s:
            continue
        out.append('<polyline fill="none" stroke="%s" stroke-width="2" points="%s"/>'
                   % (c, " ".join(f"{X(x):.1f},{Y(y):.1f}" for x, y in s)))
        for x, y in s:
            out.append(f'<circle cx="{X(x):.1f}" cy="{Y(y):.1f}" r="3" fill="{c}"/>')
        out.append(f'<text x="{w - R + 10}" y="{T + 16 * i + 10}" fill="{c}">{name}</text>')
    out.append("</svg>")
    return "\n".join(out)


def load_rounds() -> list[dict]:
    recs = []
    for d in sorted((RUN / "rounds").glob("r*")):
        r = d / "record.json"
        if r.exists():
            recs.append(json.loads(r.read_text()))
    return recs


def solved_on_grid(ep_dir: Path | None, rep: int = 0) -> dict:
    """Solved fraction of one config's episodes on the fixed grid E x rep; None unless every
    episode of the grid is there without infra_error (one denominator for every point)."""
    ids = tasks.splits()["E"]
    n = s = 0
    for t in ids:
        f = ep_dir / tasks.edir_name(t, rep) / "result.json" if ep_dir else None
        r = json.loads(f.read_text()) if f is not None and f.exists() else None
        if r is None or r.get("infra_error"):
            continue
        n += 1
        s += bool(r.get("solved"))
    return {"solved": s, "n": n, "grid": len(ids), "fraction": s / n if n == len(ids) else None}


def learning_curve(base: dict, recs: list[dict]) -> tuple[list, list, list[str]]:
    """(unselected points, selection-biased points, table rows)."""
    base_cfg = Path(base["config"]).name if base.get("config") else None
    base_dir = RUN / base["dir"] if base.get("dir") else None
    g0 = solved_on_grid(base_dir)
    unsel, biased = [(0, g0["fraction"])], []
    rows = [f"| 0 | {base_cfg} | {g0['solved']}/{g0['n']} of {g0['grid']} | {g0['fraction']} | no (stage-0 baseline) |"]
    cfg = base_cfg
    for r in recs:
        il = r.get("incumbent_learning") or {}
        if il.get("gate"):  # HANDOFF decision 49: a gated procedure has no episodes; the solver stays at G0
            cfg = base_cfg
        else:
            cfg = Path(il.get("config") or cfg or "").name or None
        sel = cfg is not None and cfg != base_cfg
        g = solved_on_grid(RUN / "episodes" / cfg if cfg else None) if sel else g0
        (biased if sel else unsel).append((r["round"], g["fraction"]))
        rows.append(f"| {r['round']} | {cfg} | {g['solved']}/{g['n']} of {g['grid']} | {g['fraction']} | "
                    f"{'YES: same episodes as its keep decision' if sel else 'no (stage-0 baseline)'} |")
    return unsel, biased, rows


def groups_tables() -> list[str]:
    """The four groups' fresh, paired episodes (the unbiased numbers)."""
    lines = []
    for f in sorted(RUN.glob("groups/*/summary_*.json")):
        sm = json.loads(f.read_text())
        gr = sm.get("groups", {})
        grid = gr.get("_grid", {})
        lines += [f"### {f.parent.name} ({sm.get('model')}, reps {sm.get('reps')}, complete: {sm.get('complete')})",
                  "", f"paired grid: {grid.get('keys_usable_in_all')} of {grid.get('keys_requested')} (task, rep) "
                      f"usable in every group", "", "| group | episodes | solved | input tokens / solved |",
                  "|---|---|---|---|"]
        lines += [f"| {g} | {v.get('episodes')} | {v.get('solved')} | {v.get('input_tokens_per_solved')} |"
                  for g, v in gr.items() if g != "_grid"]
        lines += ["", "| comparison | pairs | reps/task min | delta solved | wins/losses | sign p (one-sided) | "
                      "incomplete | refused |", "|---|---|---|---|---|---|---|---|"]
        for k, c in sm.items():
            if "_vs_" in k and isinstance(c, dict) and "posthoc" not in k:
                lines.append(f"| {k} | {c.get('pairs')} | {c.get('reps_per_task_min')} | {c.get('delta_solved')} | "
                             f"{c.get('wins')}/{c.get('losses')} | {c.get('sign_p_better')} | {c.get('incomplete')} | "
                             f"{c.get('refused', '')} |")
        lines.append("")
    return lines


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    recs = load_rounds()
    base = json.loads((RUN / "baseline.json").read_text()) if (RUN / "baseline.json").exists() else {}
    sup = [(0, base.get("superopt_gm"))] + [(r["round"], r.get("incumbent_superopt_gm")) for r in recs]
    ver = [(0, 1.0)] + [(r["round"], r.get("incumbent_verifier_score")) for r in recs]
    unsel, biased, lrn_rows = learning_curve(base, recs)
    (OUT / "curve_objects.svg").write_text(svg_lines(
        {"superopt rlimit vs human (L, gm)": sup, "verifier latency vs vanilla (gm)": ver,
         "solved fraction E x rep0, stage-0 config": unsel,
         "solved fraction E x rep0, kept config: SELECTION-BIASED": biased},
        "Per-round incumbents (lower is better for the first two)", "round", "ratio / fraction"))
    # improver versions: gain per round
    ls = json.loads((RUN / "loop_state.json").read_text()) if (RUN / "loop_state.json").exists() else {}
    scores = ls.get("improver_scores", {})
    order = sorted(scores, key=lambda v: int(v[1:]) if v[1:].isdigit() else 0)
    per_version = [(i, sum(x["gain"] for x in scores[v]) / max(1, len(scores[v]))) for i, v in enumerate(order)]
    champ = []
    for r in recs:
        for a in r["arms"]:
            if a["arm"] == "champion":
                champ.append((r["round"], a.get("gain")))
    (OUT / "curve_improver.svg").write_text(svg_lines(
        {"mean gain per round, by version (x = version index)": per_version},
        "Improver efficiency by version: " + ", ".join(f"{i}={v}" for i, v in enumerate(order)),
        "improver version index", "mean downstream gain per round"))
    (OUT / "curve_champion_gain.svg").write_text(svg_lines(
        {"champion arm gain": champ}, "Downstream gain of the champion arm per round", "round", "gain"))
    lines = ["| round | arm | improver | eval | decision | gain | summary |", "|---|---|---|---|---|---|---|"]
    for r in recs:
        for a in r["arms"]:
            lines.append(f"| {r['round']} | {a['arm']} | {a.get('improver')} | {a.get('requested_eval')} | "
                         f"{a.get('decision')} | {a.get('gain')} | {(a.get('summary') or '').replace('|', '/')[:200]} |")
    lines += ["", "## Learning incumbent: solved fraction on E x rep 0", "",
              "Kept configs are measured on the episodes their keep decision was made on: selection-biased. "
              "Unbiased: the four groups below.", "",
              "| round | config | solved | fraction | selection-biased |", "|---|---|---|---|---|"] + lrn_rows
    lines += ["", "## Four groups (fresh episodes, reps >= 100, paired over (task, rep))", ""] + groups_tables()
    lines += ["", "## Duels", ""] + [f"- round {d['round']}: {d['champion']} vs {d['challenger']}: "
                                      f"{d['score_champion']:.4f} vs {d['score_challenger']:.4f} -> {d['winner']}"
                                      for d in ls.get("duels", [])]
    (OUT / "rounds.md").write_text("\n".join(lines) + "\n")
    print("wrote", OUT)


if __name__ == "__main__":
    main()
