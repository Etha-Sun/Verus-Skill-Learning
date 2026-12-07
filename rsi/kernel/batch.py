#!/usr/bin/env python3
"""Run a batch of solver episodes for one solver config (kernel).

  python3 -m kernel.batch --config DIR --tasks E|E_old16|ID,ID.. --reps 0 1 2 --out RUN/episodes/NAME \
      [--workers 8] [--budget 1200] [--model deepseek-v4-pro] [--effort max] --label TEXT --cap-usd 100

- A usage proxy counts tokens of every episode (also timed-out ones).
- DeepSeek spend: USD balance before/after the batch -> SPEND_LOG.tsv; the
  batch stops launching new episodes when the study's total spend reaches
  --cap-usd (study start balance in RUN/spend_start.json).
- Free RAM is checked before each launch (>= 40 GB + 3 GB per running episode).
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kernel import episode as ep, paths, tasks  # noqa: E402

SPEND_LOG = paths.RUN / "SPEND_LOG.tsv"
_lock = threading.Lock()


def load_key() -> None:
    if os.environ.get("DEEPSEEK_API_KEY"):
        return
    for l in paths.SECRETS.read_text().splitlines():
        l = l.strip()
        if l.startswith("export "):
            l = l[7:]
        if "=" in l and not l.startswith("#"):
            k, v = l.split("=", 1)
            os.environ[k.strip()] = v.strip().strip('"').strip("'")


def balance_usd() -> float | None:
    load_key()
    req = urllib.request.Request("https://api.deepseek.com/user/balance",
                                 headers={"Authorization": f"Bearer {os.environ['DEEPSEEK_API_KEY']}"})
    try:
        d = json.load(urllib.request.urlopen(req, timeout=30))
        return float([b["total_balance"] for b in d["balance_infos"] if b["currency"] == "USD"][0])
    except Exception:
        return None


def study_spend() -> float | None:
    start = json.loads((paths.RUN / "spend_start.json").read_text())["usd"]
    b = balance_usd()
    return None if b is None else round(start - b, 4)


# Conservative per-million-token prices for the spend cap (the USD balance lags by minutes,
# so a cap on the balance alone overshoots). Calibrated against balance differences of large
# batches; override in RUN/budget.json {"price_usd_per_mtok": {...}}.
PRICES = {"cached": 0.15, "uncached": 0.90, "output": 3.00}  # aborted baseline v1: estimate x1.4 of balance diff


def prices() -> dict:
    b = paths.RUN / "budget.json"
    return {**PRICES, **(json.loads(b.read_text()).get("price_usd_per_mtok", {}) if b.exists() else {})}


def token_cost(u: dict) -> float:
    pr = prices()
    cached = u.get("cached_tokens", 0)
    return (cached * pr["cached"] + max(0, u.get("input_tokens", 0) - cached) * pr["uncached"]
            + u.get("output_tokens", 0) * pr["output"]) / 1e6


def log_cost_since(log: Path, t0: float) -> float:
    """Estimated cost of every response recorded in a proxy log after t0 (all tags)."""
    tot = 0.0
    if not log.exists():
        return tot
    for l in log.read_text().splitlines():
        try:
            x = json.loads(l)
        except ValueError:
            continue
        if x.get("t", 0) < t0:
            continue
        u = x.get("usage") or {}
        tot += token_cost({"input_tokens": u.get("input_tokens", 0), "output_tokens": u.get("output_tokens", 0),
                           "cached_tokens": (u.get("input_tokens_details") or {}).get("cached_tokens", 0)})
    return tot


def spend_row(purpose: str, model: str, usage: dict, usd: float | str, bal: float | None,
              est: float | str = "-") -> None:
    new = not SPEND_LOG.exists()
    with _lock, SPEND_LOG.open("a") as f:
        if new:
            f.write("date\tpurpose\tmodel\tinput_tokens\tcached_tokens\toutput_tokens\tusd\tbalance_after"
                    "\tusd_token_estimate\n")
        f.write(f"{time.strftime('%Y-%m-%dT%H:%M')}\t{purpose}\t{model}\t{usage.get('input_tokens', '-')}\t"
                f"{usage.get('cached_tokens', '-')}\t{usage.get('output_tokens', '-')}\t{usd}\t{bal}\t{est}\n")


def free_gb() -> float:
    for l in open("/proc/meminfo"):
        if l.startswith("MemAvailable:"):
            return int(l.split()[1]) / 1e6
    return 0.0


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def proxy_usage(log: Path, tag: str) -> dict:
    pu = {"input_tokens": 0, "cached_tokens": 0, "output_tokens": 0, "reasoning_tokens": 0, "responses": 0,
          "model_wall_s": 0.0}
    if not log.exists():
        return pu
    for l in log.read_text().splitlines():
        try:
            x = json.loads(l)
        except ValueError:
            continue
        if x.get("tag") != tag:
            continue
        u = x["usage"]
        pu["input_tokens"] += u.get("input_tokens", 0)
        pu["cached_tokens"] += (u.get("input_tokens_details") or {}).get("cached_tokens", 0)
        pu["output_tokens"] += u.get("output_tokens", 0)
        pu["reasoning_tokens"] += (u.get("output_tokens_details") or {}).get("reasoning_tokens", 0)
        pu["responses"] += 1
        if x.get("t0"):
            pu["model_wall_s"] += x["t"] - x["t0"]
    pu["model_wall_s"] = round(pu["model_wall_s"], 1)
    return pu


def resolve_tasks(spec: str) -> list[str]:
    s = tasks.splits()
    if spec in s and spec not in ("H",):
        return s[spec]
    return [t for t in spec.split(",") if t]


def run_batch(config: Path, task_ids: list[str], reps: list[int], out: Path, *, workers: int, budget: int,
              model: str, effort: str, label: str, cap_usd: float) -> list[dict]:
    load_key()
    ep.prepare_kernel_ro()
    out.mkdir(parents=True, exist_ok=True)
    (out / "batch.json").write_text(json.dumps({"config": str(config), "tasks": task_ids, "reps": reps,
                                                "budget": budget, "model": model, "effort": effort,
                                                "label": label}, indent=1))
    if (config / "config.json").exists() or (config / "SKILL.md").exists():
        snap = out / "config_snapshot"
        if not snap.exists():
            subprocess.run(["cp", "-r", str(config), str(snap)])
    port = free_port()
    log = out / "usage.jsonl"
    px = subprocess.Popen([sys.executable, str(paths.REPO / "verus-speed/usage_proxy.py"), "--port", str(port),
                           "--log", str(log), "--inject-auth-env", "DEEPSEEK_API_KEY"],
                          stdout=(out / "proxy.log").open("a"), stderr=subprocess.STDOUT)
    time.sleep(1.0)
    bal0 = balance_usd()
    sp0 = study_spend()
    if bal0 is None or sp0 is None:
        px.terminate()
        raise RuntimeError("DeepSeek balance unavailable: refusing to start a batch without a spend reference")
    t_start = time.time()
    stop = threading.Event()
    running = [0]

    def one(job):
        t, r = job
        edir = out / tasks.edir_name(t, r)
        if (edir / "result.json").exists():
            res = json.loads((edir / "result.json").read_text())
            if res.get("kernel_hash") == ep.kernel_hash():
                res["_reused"] = True
                return res
            # produced by different episode/verdict code: keep it aside, run again
            stale = out / "stale" / f"{edir.name}__{res.get('kernel_hash')}"
            stale.parent.mkdir(exist_ok=True)
            shutil.move(str(edir), str(stale))
        while True:
            if stop.is_set():
                return None
            with _lock:
                ok = free_gb() >= 40 + 3 * running[0]
                if ok:
                    running[0] += 1
            if ok:
                break
            time.sleep(30)
        try:
            # cap on the larger of the (lagging) balance difference and the token estimate
            sp_bal = study_spend()
            sp = max(sp0 + log_cost_since(log, t_start), sp_bal if sp_bal is not None else 0.0)
            if sp >= cap_usd:
                stop.set()
                print(json.dumps({"stopped": "spend cap", "spend_estimate": round(sp, 2)}), flush=True)
                return None
            res = ep.episode(tasks.task(t), config, r, out, budget=budget, model=model, effort=effort,
                             proxy=f"http://127.0.0.1:{port}")
            res["proxy_usage"] = proxy_usage(log, res["proxy_tag"])
            (out / tasks.edir_name(t, r) / "result.json").write_text(json.dumps(res, indent=1))
            return res
        finally:
            with _lock:
                running[0] -= 1

    jobs = [(t, r) for r in reps for t in task_ids]
    results = []
    try:
        with cf.ThreadPoolExecutor(workers) as pool:
            for res in pool.map(one, jobs):
                if res:
                    results.append(res)
                    print(json.dumps({k: res.get(k) for k in ("task_id", "repeat", "solved", "final_rlimit",
                                                                "actor_wall")}), flush=True)
    finally:
        px.terminate()
        bal1 = balance_usd()
        tot = {"input_tokens": 0, "cached_tokens": 0, "output_tokens": 0}
        fresh = [r for r in results if not r.get("_reused")]
        for r in fresh:
            for k in tot:
                tot[k] += (r.get("proxy_usage") or {}).get(k, 0)
        usd = round(bal0 - bal1, 2) if (bal0 is not None and bal1 is not None) else "?"
        spend_row(f"{label} ({len(fresh)} new eps, {len(results) - len(fresh)} reused)", model, tot, usd, bal1,
                  round(log_cost_since(log, t_start), 2))
    return results


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", type=Path, required=True)
    ap.add_argument("--tasks", required=True)
    ap.add_argument("--reps", type=int, nargs="+", default=[0])
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--budget", type=int, default=1200)
    ap.add_argument("--model", default="deepseek-v4-pro")
    ap.add_argument("--effort", default="max")
    ap.add_argument("--label", required=True)
    ap.add_argument("--cap-usd", type=float, required=True)
    a = ap.parse_args()
    run_batch(a.config.resolve(), resolve_tasks(a.tasks), a.reps, a.out.resolve(), workers=a.workers,
              budget=a.budget, model=a.model, effort=a.effort, label=a.label, cap_usd=a.cap_usd)


if __name__ == "__main__":
    main()
