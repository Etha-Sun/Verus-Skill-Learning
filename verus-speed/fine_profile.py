#!/usr/bin/env python3
"""Fine phase profile (VERUS_FINE_TIMING marks) of warm resident calls.

Takes calls from an episode A/B result (episode_ab.py rows) whose native wall is
in [lo, hi) s, replays each one `--repeat` times in one fresh resident worker of
the given binary/env, and reports the median per-mark delta (ms) over the last
repeat of every call, plus wall. Marks are cumulative deltas from the previous
mark, so their sum + the client gap is the wall.

  python3 verus-speed/fine_profile.py --ab ep_v3_c4.jsonl --workload W.jsonl \
      --rust-verify BIN --env VERUS_LIFETIME_MEMO=1 ... --lo 0 --hi 0.4 --n 40
"""
from __future__ import annotations

import argparse
import json
import random
import re
import shutil
import statistics as st
import tempfile
from collections import defaultdict
from pathlib import Path

from ab_bench import BASE_ARGS
from serve_bench import Z3
from verus_serve import Pool

FINE = re.compile(r"^FINE (\S+) (\S+)", re.M)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ab", type=Path, required=True)
    ap.add_argument("--workload", type=Path, required=True)
    ap.add_argument("--rust-verify", required=True)
    ap.add_argument("--env", nargs="*", default=[])
    ap.add_argument("--lo", type=float, default=0.0)
    ap.add_argument("--hi", type=float, default=0.4)
    ap.add_argument("--n", type=int, default=40)
    ap.add_argument("--repeat", type=int, default=3)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out", type=Path)
    a = ap.parse_args()
    wl = {}
    for line in a.workload.open():
        r = json.loads(line)
        wl[f'{r["sha"]}#{r["i"]}'] = r["candidate_path"]
    calls = sorted({r["sha"] for r in map(json.loads, a.ab.open())
                    if r["arm"] == "native" and a.lo <= r["wall_s"] < a.hi and r["sha"] in wl})
    random.Random(a.seed).shuffle(calls)
    calls = calls[: a.n]
    env = {"VERUS_Z3_PATH": str(Z3), "VERUS_FINE_TIMING": "1", **dict(e.split("=", 1) for e in a.env)}
    marks, walls, rows = defaultdict(list), [], []
    for sha in calls:
        pool = Pool(["rustup", "run", "1.88.0", a.rust_verify], size=1, env=env, err_sentinel=True)
        try:
            d = Path(tempfile.mkdtemp(prefix="vefp_"))
            shutil.copy(wl[sha], d / "candidate.rs")
            for k in range(a.repeat):
                x = pool.run(str(d), ["candidate.rs", *BASE_ARGS], 300)
            shutil.rmtree(d, ignore_errors=True)
        finally:
            pool.close()
        m = defaultdict(float)
        for lab, v in FINE.findall(x.get("stderr", "")):
            if v != "start":
                m[lab] += float(v)
        walls.append(x["wall_s"] * 1e3)
        for lab, v in m.items():
            marks[lab].append(v)
        rows.append({"sha": sha, "wall_ms": x["wall_s"] * 1e3, "marks": m})
    print(f"calls {len(calls)}  wall median {st.median(walls):.1f} ms")
    tot = 0.0
    for lab, vs in sorted(marks.items(), key=lambda kv: -st.median(kv[1])):
        med = st.median(vs + [0.0] * (len(calls) - len(vs)))
        tot += med
        if med >= 0.3:
            print(f"  {lab:28s} {med:7.2f} ms")
    print(f"  sum of mark medians {tot:.1f} ms")
    if a.out:
        a.out.write_text("\n".join(json.dumps(r) for r in rows) + "\n")


if __name__ == "__main__":
    main()
