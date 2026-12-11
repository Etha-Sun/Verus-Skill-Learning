#!/usr/bin/env python3
"""Run a batch of solver episodes for one solver config (kernel).

  python3 -m kernel.batch --config DIR --tasks E|E_old16|ID,ID.. --reps 0 1 2 --out RUN/episodes/NAME \
      [--workers 8] [--budget 1200] [--model deepseek-v4-pro] [--effort max] --label TEXT --cap-usd 100

- The usage proxy (verus-speed/usage_proxy.py) is the only holder of the DeepSeek key: it
  reads the key file itself (--key-file); this process never puts the key in an environment
  (R3: load_key() exported it to os.environ, where every child inherited it). The proxy only
  accepts the batch's random token (secrets.token_hex), which the sandbox gets as its
  DEEPSEEK_API_KEY, only forwards POST /v1/responses for the batch's model, counts the tokens
  of every episode (also timed-out ones) and logs each request's upstream status.
- Spend cap (R3): before every launch, under a study-wide lock,
      max(token estimate over ALL usage logs of the study since its start, balance difference)
      + reserve x (episodes in flight in any batch of the study + 1)   must stay <= --cap-usd.
  Concurrent batches see each other through RUN/inflight/ and the usage-log ledger
  RUN/usage_logs.txt. Reserve = max(EP_RESERVE_USD, p95 of the per-episode estimates in the
  study's logs). EP_RESERVE_USD = 0.75: with DeepSeek's list prices (PRICES, peak) the heaviest
  of the study's first 30 episodes costs $0.54. The estimate matches the balance difference
  (2026-12-07 05:50: $8.60 vs $8.72); before, flat guessed prices overestimated it up to 3x.
- Episodes start only off-peak when RUN/budget.json has "offpeak_only" (peak costs 2x).
- A connection reset before any response that the agent's client retried successfully is
  transient (counted in proxy_requests, not an infrastructure failure).
- An episode whose proxy log shows an API / infrastructure failure (non-2xx upstream status,
  connection error, rejected request, no successful request) or that crashed is marked
  `infra_error` in result.json, retried up to INFRA_ATTEMPTS times in all, never reused, and
  is not an unsolved episode: callers get it in Results.infra and must treat the batch as
  incomplete. The retry does not depend on the outcome (solved episodes with an API failure
  are retried too), so it does not bias success rates.
- A stored result is reused only under the same kernel_hash, verdict-dependency hash
  (measure_candidates.py, lynette), model, effort and budget, and without infra_error.
- run_batch / run_jobs return Results (a list of result dicts) with .complete, .missing (jobs
  never run: spend cap), .infra and .stopped; also written to OUT/batch_status.json.
- Free RAM is checked before each launch (>= 40 GB + 3 GB per running episode).
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import contextlib
import datetime
import fcntl
import hashlib
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from functools import lru_cache
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kernel import episode as ep, paths, tasks  # noqa: E402
from kernel import sandbox as sbx  # noqa: E402

PROXY = paths.REPO / "verus-speed/usage_proxy.py"
EP_RESERVE_USD = 0.75  # peak-priced heaviest episode seen: $0.54 (2026-12-07 prices)
INFRA_ATTEMPTS = 3
INFRA_BACKOFF_S = 60  # x attempt number, before a retry
PROXY_DRAIN_S = 900  # proxy's upstream timeout: a killed episode's last response is read to its end
_lock = threading.Lock()


def spend_log() -> Path:
    return paths.RUN / "SPEND_LOG.tsv"


# ---------------------------------------------------------------- key and balance

def _api_key() -> str:
    """The key, read from the secrets file for a balance query only (never exported)."""
    sys.path.insert(0, str(PROXY.parent))
    from usage_proxy import read_key
    return read_key(str(paths.SECRETS))


def balance_usd() -> float | None:
    try:
        req = urllib.request.Request("https://api.deepseek.com/user/balance",
                                     headers={"Authorization": f"Bearer {_api_key()}"})
        d = json.load(urllib.request.urlopen(req, timeout=30))
        return float([b["total_balance"] for b in d["balance_infos"] if b["currency"] == "USD"][0])
    except (Exception, SystemExit):
        return None


def study_spend() -> float | None:
    """Balance difference since the study start (lags by minutes)."""
    start = json.loads((paths.RUN / "spend_start.json").read_text())["usd"]
    b = balance_usd()
    return None if b is None else round(start - b, 4)


def study_start_t() -> float:
    t = json.loads((paths.RUN / "spend_start.json").read_text()).get("t")
    if not t:
        return 0.0
    return datetime.datetime.strptime(t, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc).timestamp()


# ---------------------------------------------------------------- token estimate

# DeepSeek list prices of deepseek-v4-pro, USD per million tokens (api-docs.deepseek.com,
# read 2026-12-07): peak hours (01:00-04:00 and 06:00-10:00 UTC, Monday-Friday) cost twice
# the off-peak rate. Chinese public holidays (off-peak) are priced as peak: an overestimate.
# Checked against the balance: the aborted baseline v1 (peak) and the first 15 episodes of
# baseline G0 (off-peak).
# Override in RUN/budget.json {"price_usd_per_mtok": {"cached": .., "uncached": .., "output": ..}}
# (then a flat price at all hours for deepseek-v4-pro, the model it was measured on; other models
# keep their list prices) or {"price_usd_per_mtok": {MODEL: {"cached": .., ..}, ..}} (per model).
PRICES = {"cached": 0.044, "uncached": 1.32, "output": 3.96}  # peak
# Per-model prices (HANDOFF decision 49 B / 50, 2026-12-11): deepseek-flash list prices (same page,
# read 2026-12-11; same peak hours, off-peak half). Every usage log belongs to one model: run_jobs
# logs a model other than deepseek-v4-pro to usage__MODEL.jsonl, records the model next to the log
# (<log stem>.model) before its proxy starts and refuses a log that belongs to another model. A
# log without a record is priced as deepseek-v4-pro (every log before 2026-12-11 is); run_jobs
# refuses a model without list prices here (review D50 N10); model_prices() of an unknown model
# (a hand-made record) is the dearest known price of each kind.
MODEL_PRICES = {"deepseek-v4-pro": PRICES,
                "deepseek-flash": {"cached": 0.006, "uncached": 0.30, "output": 1.20}}  # peak
MODEL_ALIASES = {"deepseek-v4-flash": "deepseek-flash"}  # legacy name, served at flash prices
DEFAULT_LOG_MODEL = "deepseek-v4-pro"
PEAK_UTC_HOURS = ((1, 4), (6, 10))


def is_peak(t: float) -> bool:
    d = datetime.datetime.fromtimestamp(t, datetime.timezone.utc)
    return d.weekday() < 5 and any(a <= d.hour < b for a, b in PEAK_UTC_HOURS)


def budget_cfg() -> dict:
    b = paths.RUN / "budget.json"
    return json.loads(b.read_text()) if b.exists() else {}


def model_prices(model: str = DEFAULT_LOG_MODEL) -> dict:
    """Peak list prices of `model` (unknown: the dearest known price of each kind)."""
    m = MODEL_ALIASES.get(model, model)
    if m in MODEL_PRICES:
        return MODEL_PRICES[m]
    return {k: max(p[k] for p in MODEL_PRICES.values()) for k in PRICES}


def known_model(model: str) -> bool:
    return MODEL_ALIASES.get(model, model) in MODEL_PRICES


def prices(t: float | None = None, model: str = DEFAULT_LOG_MODEL) -> dict:
    flat = budget_cfg().get("price_usd_per_mtok")
    m = MODEL_ALIASES.get(model, model)
    if flat:
        if all(k in PRICES for k in flat):  # one flat price: deepseek-v4-pro's (review D50 N9)
            if m == DEFAULT_LOG_MODEL:
                return {**PRICES, **flat}
        elif isinstance(flat.get(m), dict):
            return {**model_prices(m), **flat[m]}
    f = 1.0 if t is None or is_peak(t) else 0.5
    return {k: v * f for k, v in model_prices(model).items()}


def log_model_file(log: Path) -> Path:
    return log.parent / (log.stem + ".model")


def log_model(log: Path) -> str:
    """The model whose requests `log` records (DEFAULT_LOG_MODEL where none was recorded)."""
    f = log_model_file(log)
    m = f.read_text().strip() if f.exists() else ""
    return m or DEFAULT_LOG_MODEL


def set_log_model(log: Path, model: str) -> None:
    """Record `model` as the model of `log`; a log belongs to one model (its prices)."""
    f = log_model_file(log)
    if f.exists():
        if f.read_text().strip() != model:
            raise RuntimeError(f"usage log {log} belongs to {f.read_text().strip()}, not {model}: use another log dir")
        return
    if log.exists() and log.stat().st_size and model != DEFAULT_LOG_MODEL:
        raise RuntimeError(f"usage log {log} has records of an unrecorded model (priced as {DEFAULT_LOG_MODEL})")
    log.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(model + "\n")


def token_cost(u: dict, t: float | None = None, model: str = DEFAULT_LOG_MODEL) -> float:
    pr = prices(t, model)
    cached = u.get("cached_tokens", 0)
    return (cached * pr["cached"] + max(0, u.get("input_tokens", 0) - cached) * pr["uncached"]
            + u.get("output_tokens", 0) * pr["output"]) / 1e6


def usage_cost(u: dict, t: float | None = None, model: str = DEFAULT_LOG_MODEL) -> float:
    """Cost of one logged usage object (Responses shape; the proxy normalizes Chat Completions),
    priced at the request's start time t (None: peak) at `model`'s prices."""
    return token_cost({"input_tokens": u.get("input_tokens", 0) or 0, "output_tokens": u.get("output_tokens", 0) or 0,
                       "cached_tokens": (u.get("input_tokens_details") or {}).get("cached_tokens", 0) or 0}, t, model)


def records(log: Path):
    if not log.exists():
        return
    for l in log.read_text(errors="replace").splitlines():
        try:
            x = json.loads(l)
        except ValueError:
            continue
        if isinstance(x, dict):
            yield x


def log_cost_since(log: Path, t0: float) -> float:
    """Estimated cost of every response recorded in a proxy log after t0 (all tags)."""
    m = log_model(log)
    return sum(usage_cost(x["usage"], x.get("t0") or x.get("t"), m) for x in records(log)
               if isinstance(x.get("usage"), dict) and x.get("t", 0) >= t0)


_scan_cache: dict[str, list] = {}  # log -> [offset, t0, usd, {tag: usd}, model] (logs are append-only)


def _scan_log(log: Path, t0: float) -> tuple[float, dict]:
    key = str(log)
    with _lock:
        c = _scan_cache.get(key)
        try:
            size = log.stat().st_size
        except FileNotFoundError:
            return 0.0, {}
        m = log_model(log)
        if c is None or c[1] != t0 or size < c[0] or c[4] != m:
            c = [0, t0, 0.0, {}, m]
        with open(log, "rb") as f:
            f.seek(c[0])
            data = f.read()
        end = data.rfind(b"\n") + 1
        for l in data[:end].splitlines():
            try:
                x = json.loads(l)
            except ValueError:
                continue
            if isinstance(x, dict) and isinstance(x.get("usage"), dict) and x.get("t", 0) >= t0:
                usd = usage_cost(x["usage"], x.get("t0") or x.get("t"), m)
                c[2] += usd
                c[3][x.get("tag")] = c[3].get(x.get("tag"), 0.0) + usd
        c[0] += end
        _scan_cache[key] = c
        return c[2], dict(c[3])


def ledger() -> Path:
    return paths.RUN / "usage_logs.txt"


def register_log(log: Path) -> None:
    with _study_lock():
        known = set(ledger().read_text().split("\n")) if ledger().exists() else set()
        if str(log.resolve()) not in known:
            with ledger().open("a") as f:
                f.write(str(log.resolve()) + "\n")


def study_logs() -> list[Path]:
    """Every proxy log of the study: the ledger, plus logs from before the ledger existed."""
    logs = set(paths.RUN.glob("episodes/*/usage.jsonl")) | set(paths.RUN.glob("groups/*/episodes/usage.jsonl"))
    if ledger().exists():
        logs |= {Path(l) for l in ledger().read_text().splitlines() if l.strip()}
    return sorted({p.resolve() for p in logs})


def study_token_estimate() -> float:
    t0 = study_start_t()
    return sum(_scan_log(p, t0)[0] for p in study_logs())


def study_spend_estimate() -> float | None:
    """max(balance difference, token estimate over every usage log of the study)."""
    b = study_spend()
    return max(b if b is not None else 0.0, study_token_estimate())


def episode_reserve_usd() -> float:
    """Reserve per in-flight episode: budget.json "episode_reserve_usd", else
    max(EP_RESERVE_USD, p95 of the per-episode estimates in the study's logs (>= 20 episodes))."""
    b = budget_cfg()
    if "episode_reserve_usd" in b:
        return float(b["episode_reserve_usd"])
    t0 = study_start_t()
    per: dict[str, list] = {}  # per model (review D50 N11: a cheap model must not lower the p95)
    for p in study_logs():
        per.setdefault(MODEL_ALIASES.get(log_model(p), log_model(p)), []).extend(_scan_log(p, t0)[1].values())
    p95s = [sorted(v)[int(0.95 * (len(v) - 1))] for v in per.values() if len(v) >= 20]
    return max([EP_RESERVE_USD] + p95s)


def admit(est_usd: float, bal_usd: float | None, reserve_usd: float, in_flight: int, cap_usd: float) -> bool:
    """May one more episode start? Spent so far (the larger of the token estimate and the
    lagging balance difference) plus a reserve for every running episode and the new one
    must stay within the cap."""
    return max(est_usd, bal_usd if bal_usd is not None else 0.0) + reserve_usd * (in_flight + 1) <= cap_usd


@contextlib.contextmanager
def _study_lock():
    paths.RUN.mkdir(parents=True, exist_ok=True)
    with open(paths.RUN / "spend.lock", "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def inflight_dir() -> Path:
    return paths.RUN / "inflight"


def inflight_count() -> int:
    n = 0
    for f in inflight_dir().glob("*.json"):
        try:
            pid = int(json.loads(f.read_text())["pid"])
        except (ValueError, KeyError, OSError):
            continue
        try:
            os.kill(pid, 0)
            n += 1
        except ProcessLookupError:  # batch process gone: its slot is stale
            f.unlink(missing_ok=True)
        except PermissionError:
            n += 1
    return n


def reserve_slot(cap_usd: float, label: str) -> tuple[Path | None, dict]:
    """Admit one episode under the study-wide lock; returns its in-flight file (None: cap)."""
    bal = study_spend()  # network call outside the lock
    with _study_lock():
        est = study_token_estimate()
        n = inflight_count()
        res = episode_reserve_usd()
        info = {"token_estimate": round(est, 3), "balance_diff": bal, "in_flight": n, "reserve": res,
                "cap": cap_usd}
        if not admit(est, bal, res, n, cap_usd):
            return None, info
        inflight_dir().mkdir(parents=True, exist_ok=True)
        f = inflight_dir() / f"{os.getpid()}_{threading.get_ident()}_{secrets.token_hex(4)}.json"
        f.write_text(json.dumps({"pid": os.getpid(), "t": time.time(), "label": label}))
        return f, info


# ---------------------------------------------------------------- per-episode accounting

def proxy_usage(log: Path, tag: str) -> dict:
    pu = {"input_tokens": 0, "cached_tokens": 0, "output_tokens": 0, "reasoning_tokens": 0, "responses": 0,
          "model_wall_s": 0.0}
    for x in records(log):
        if x.get("tag") != tag or not isinstance(x.get("usage"), dict):
            continue
        u = x["usage"]
        pu["input_tokens"] += u.get("input_tokens", 0) or 0
        pu["cached_tokens"] += (u.get("input_tokens_details") or {}).get("cached_tokens", 0) or 0
        pu["output_tokens"] += u.get("output_tokens", 0) or 0
        pu["reasoning_tokens"] += (u.get("output_tokens_details") or {}).get("reasoning_tokens", 0) or 0
        pu["responses"] += 1
        if x.get("t0"):
            pu["model_wall_s"] += x["t"] - x["t0"]
    pu["model_wall_s"] = round(pu["model_wall_s"], 1)
    return pu


TRANSIENT_MAX_S = 5.0
TRANSIENT_ERRORS = {"ConnectionResetError", "ConnectionRefusedError", "RemoteDisconnected", "SSLEOFError",
                    "SSLZeroReturnError", "BrokenPipeError", "ConnectionAbortedError"}


def proxy_requests(log: Path, tag: str) -> dict:
    """Requests of one episode attempt as the proxy saw them."""
    started, ended, rejected, unauth = set(), {}, [], 0
    for x in records(log):
        if x.get("tag") != tag:
            continue
        k = x.get("kind")
        if k == "start":
            started.add(x.get("id"))
        elif k == "request":
            ended[x.get("id")] = x
        elif k == "rejected" and x.get("reason") == "token":
            unauth += 1  # not the episode's client (it has the token): anyone could name the tag
        elif k == "rejected":
            rejected.append(x.get("reason"))
    statuses: dict[str, int] = {}
    ok, errors = 0, []
    pending = len(started - set(ended))
    # A connection reset before any response (status None, within TRANSIENT_MAX_S) that the
    # client retried successfully afterwards is transient: the agent lost a few seconds, not its
    # run. It is counted, not treated as an infrastructure failure (2026-12-07: 7 of 799 requests
    # of the baseline G0 were such resets, which made 3 of 15 episodes infra_error).
    good_t0 = sorted(e.get("t0", 0) for e in ended.values()
                     if isinstance(e.get("status"), int) and 200 <= e["status"] < 300 and not e.get("error"))
    transient = []
    for k, e in list(ended.items()):
        if (e.get("status") is None and e.get("error") and str(e["error"]).split(":")[0] in TRANSIENT_ERRORS
                and e.get("t", 0) - e.get("t0", 0) <= TRANSIENT_MAX_S and any(t > e.get("t", 0) for t in good_t0)):
            transient.append(e["error"])
            del ended[k]
    for e in ended.values():
        s = e.get("status")
        statuses[str(s)] = statuses.get(str(s), 0) + 1
        good = isinstance(s, int) and 200 <= s < 300
        # an error after the client went away (episode killed) does not affect the episode
        if good and (not e.get("error") or e.get("client_gone")):
            ok += 1
        elif e.get("error"):
            errors.append(e["error"])
    return {"requests": len(ended) + len(transient), "ok": ok, "pending": pending,
            "transient": len(transient), "transient_errors": transient[:3], "statuses": statuses,
            "errors": errors[:5], "rejected": rejected[:5], "n_rejected": len(rejected),
            "n_rejected_unauthenticated": unauth}


def infra_error(pr: dict) -> str | None:
    """Why an episode attempt's API traffic shows an infrastructure failure (None: it does not)."""
    if pr.get("n_rejected"):
        return f"proxy rejected {pr['n_rejected']} request(s): {pr['rejected'][:3]}"
    bad = {s: n for s, n in pr.get("statuses", {}).items() if not (s.isdigit() and 200 <= int(s) < 300)}
    if bad:
        return f"upstream status {bad}" + (f" {pr['errors'][:2]}" if pr.get("errors") else "")
    if pr.get("errors"):
        return f"connection error: {pr['errors'][:2]}"
    if not pr.get("ok"):
        return "no successful API request"
    return None


def wait_drained(log: Path, tag: str, timeout: float = PROXY_DRAIN_S) -> dict:
    """Wait until the proxy has finished every request of the tag (a killed episode's last
    response is still being read for its usage)."""
    t_end = time.time() + timeout
    while True:
        pr = proxy_requests(log, tag)
        if not pr["pending"] or time.time() > t_end:
            return pr
        time.sleep(2)


@lru_cache(None)
def deps_hash() -> str:
    """Verdict / cost code that kernel_hash() does not cover (R3): measure_candidates.py (Verus
    env and binary of smt_replay, i.e. final_rlimit) and the lynette binary."""
    h = hashlib.sha256()
    for f in (paths.REPO / "scripts/proof_time/measure_candidates.py", paths.CACHE / "build/lynette/release/lynette"):
        h.update(f.name.encode())
        h.update(f.read_bytes() if f.exists() else b"(missing)")
    return h.hexdigest()[:12]


def reuse_refusal(res: dict | None, *, kernel_hash: str, model: str, effort: str, budget: int) -> str | None:
    """None if a stored result may stand for an episode of this batch, else the reason."""
    if not isinstance(res, dict):
        return "unreadable result.json"
    if res.get("infra_error"):
        return "infra_error"
    for k, want in (("kernel_hash", kernel_hash), ("deps_hash", deps_hash()), ("model", model),
                    ("effort", effort), ("budget", budget)):
        if res.get(k) != want:
            return f"{k} differs"
    return None


def set_aside(out: Path, edir: Path, kind: str, why: str) -> None:
    """Move an episode dir out of the way (kept for the record), e.g. OUT/stale/, OUT/infra_failed/."""
    if not edir.exists():
        return
    d = out / kind
    d.mkdir(exist_ok=True)
    tag = "".join(c if c.isalnum() else "_" for c in why)[:40]
    shutil.move(str(edir), str(d / f"{edir.name}__{tag}__{int(time.time() * 1000)}"))


class Results(list):
    """Episode results of a batch (list of result dicts), with completeness information."""

    def __init__(self, items=(), missing=(), stopped: dict | None = None, done: dict | None = None):
        super().__init__(items)
        self.missing = list(missing)  # (out, task, rep) never run (spend cap)
        self.stopped = stopped
        self.done = done or {}  # (str(out), task, rep) -> result

    @property
    def infra(self) -> list[dict]:
        return [r for r in self if r.get("infra_error")]

    @property
    def complete(self) -> bool:
        return not self.missing and not self.infra

    def status(self) -> dict:
        return {"complete": self.complete, "results": len(self), "stopped": self.stopped,
                "missing": [[str(o), t, r] for o, t, r in self.missing],
                "infra_error": [[r.get("task_id"), r.get("repeat"), r.get("infra_error")] for r in self.infra]}


# ---------------------------------------------------------------- running

def spend_row(purpose: str, model: str, usage: dict, usd: float | str, bal: float | None,
              est: float | str = "-") -> None:
    f_ = spend_log()
    new = not f_.exists()
    with _lock, f_.open("a") as f:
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


def start_proxy(log: Path, model: str, upstream: str | None = None) -> tuple[subprocess.Popen, int, str]:
    """Start the usage proxy with a fresh token; the key stays in the key file (the proxy reads it)."""
    token = secrets.token_hex(24)
    port = free_port()
    plog = log.parent / "proxy.log"
    cmd = [sys.executable, "-I", str(PROXY), "--port", str(port), "--log", str(log), "--key-file",
           str(paths.SECRETS), "--token-env", "VSL_PROXY_TOKEN", "--model", model]
    if upstream:
        cmd += ["--upstream", upstream]
    with plog.open("a") as out:
        px = subprocess.Popen(cmd, stdout=out, stderr=subprocess.STDOUT,
                              env=sbx.clean_env(dict(os.environ), VSL_PROXY_TOKEN=token))
    for _ in range(100):
        if f"listening {port}" in plog.read_text(errors="replace"):
            return px, port, token
        if px.poll() is not None:
            break
        time.sleep(0.1)
    px.terminate()
    raise RuntimeError(f"usage proxy did not start (see {plog})")


def resolve_tasks(spec: str) -> list[str]:
    s = tasks.splits()
    if spec in s and spec not in ("H",):
        return s[spec]
    return [t for t in spec.split(",") if t]


def prepare_out(config: Path, task_ids: list[str], reps: list[int], out: Path, *, budget: int, model: str,
                effort: str, label: str) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / "batch.json").write_text(json.dumps({"config": str(config), "tasks": task_ids, "reps": reps,
                                                "budget": budget, "model": model, "effort": effort,
                                                "label": label}, indent=1))
    if (config / "config.json").exists() or (config / "SKILL.md").exists():
        snap = out / "config_snapshot"
        if not snap.exists():
            subprocess.run(["cp", "-r", str(config), str(snap)])


def run_jobs(jobs: list[tuple[Path, Path, str, int]], log_dir: Path, *, workers: int, budget: int, model: str,
             effort: str, label: str, cap_usd: float, allow_peak: bool | None = None) -> Results:
    """Run (config, out_dir, task_id, rep) jobs in the given order through one proxy (one pool:
    jobs listed together start together). Returns Results (see the module doc).
    allow_peak False (default: RUN/budget.json "offpeak_only"): no episode starts in DeepSeek's
    peak hours (twice the price); workers wait, running episodes finish."""
    if allow_peak is None:
        allow_peak = not budget_cfg().get("offpeak_only", False)
    ep.prepare_kernel_ro()
    log_dir.mkdir(parents=True, exist_ok=True)
    if not known_model(model):
        raise ValueError(f"no list prices for model {model!r} (batch.MODEL_PRICES): the spend cap cannot price it")
    # one usage log per model (decision 50): its records are priced at that model's prices
    log = log_dir / ("usage.jsonl" if model == DEFAULT_LOG_MODEL else f"usage__{model}.jsonl")
    set_log_model(log, model)  # before the first record
    register_log(log)
    px, port, token = start_proxy(log, model)
    bal0 = balance_usd()
    sp0 = study_spend()
    if bal0 is None or sp0 is None:
        px.terminate()
        raise RuntimeError("DeepSeek balance unavailable: refusing to start a batch without a spend reference")
    t_start = time.time()
    kh = ep.kernel_hash()
    stop = threading.Event()
    stopped = []
    running = [0]

    def attempt(cfg: Path, odir: Path, t: str, r: int, n: int) -> dict | None:
        while True:
            if stop.is_set():
                return None
            if not allow_peak and is_peak(time.time() + 60):
                time.sleep(60)
                continue
            with _lock:
                ok = free_gb() >= 40 + 3 * running[0]
                if ok:
                    running[0] += 1
            if ok:
                break
            time.sleep(30)
        slot = None
        try:
            slot, info = reserve_slot(cap_usd, label)
            if slot is None:
                stop.set()
                stopped.append(info)
                print(json.dumps({"stopped": "spend cap", **info}), flush=True)
                return None
            try:
                res = ep.episode(tasks.task(t), cfg, r, odir, budget=budget, model=model, effort=effort,
                                 proxy=f"http://127.0.0.1:{port}", proxy_token=token)
            except Exception as e:  # crashed attempt: infrastructure, not an unsolved episode
                res = {"task_id": t, "repeat": r, "config": cfg.name, "solved": False, "model": model,
                       "effort": effort, "budget": budget, "kernel_hash": kh, "proxy_tag": None,
                       "infra_error": f"episode crashed: {type(e).__name__}: {str(e)[:300]}"}
            tag = res.get("proxy_tag")
            if tag:
                pr = wait_drained(log, tag)
                res["proxy_usage"] = proxy_usage(log, tag)
                res["proxy_requests"] = pr
                res["infra_error"] = res.get("infra_error") or infra_error(pr)
            res["deps_hash"] = deps_hash()
            res["infra_attempt"] = n
            edir = odir / tasks.edir_name(t, r)
            edir.mkdir(parents=True, exist_ok=True)
            ep.host_write(edir / "result.json", json.dumps(res, indent=1))
            return res
        finally:
            if slot is not None:
                slot.unlink(missing_ok=True)
            with _lock:
                running[0] -= 1

    def one(job) -> dict | None:
        cfg, odir, t, r = job
        edir = odir / tasks.edir_name(t, r)
        if edir.exists():
            res = None
            if (edir / "result.json").exists():
                txt = sbx.read_regular(edir / "result.json")
                try:
                    res = json.loads(txt) if txt else None
                except ValueError:
                    res = None
            why = reuse_refusal(res, kernel_hash=kh, model=model, effort=effort, budget=budget)
            if why is None:
                res["_reused"] = True
                return res
            set_aside(odir, edir, "infra_failed" if why == "infra_error" else "stale", why)
        prev, res = [], None
        for n in range(1, INFRA_ATTEMPTS + 1):
            new = attempt(cfg, odir, t, r, n)
            if new is None:  # spend cap: keep the last failed attempt (flagged), if any
                return res
            res = new
            if not res.get("infra_error"):
                break
            prev.append({k: res.get(k) for k in ("infra_attempt", "infra_error", "proxy_tag", "proxy_usage")})
            print(json.dumps({"task_id": t, "repeat": r, "infra_error": res["infra_error"], "attempt": n}), flush=True)
            if n < INFRA_ATTEMPTS:
                set_aside(odir, edir, "infra_failed", f"a{n}")
                if stop.wait(INFRA_BACKOFF_S * n):
                    return res
        if prev and res is not None:
            res["infra_previous"] = prev[:-1] if res.get("infra_error") else prev
            ep.host_write(edir / "result.json", json.dumps(res, indent=1))
        return res

    results, missing, done = [], [], {}
    try:
        with cf.ThreadPoolExecutor(workers) as pool:
            for job, res in zip(jobs, pool.map(one, jobs)):
                if res is None:
                    missing.append((job[1], job[2], job[3]))
                    continue
                results.append(res)
                done[(str(job[1]), job[2], job[3])] = res
                print(json.dumps({k: res.get(k) for k in ("task_id", "repeat", "solved", "final_rlimit",
                                                            "actor_wall", "infra_error")}), flush=True)
    finally:
        px.terminate()
        try:
            px.wait(timeout=10)
        except subprocess.TimeoutExpired:
            px.kill()
        bal1 = balance_usd()
        tot = {"input_tokens": 0, "cached_tokens": 0, "output_tokens": 0}
        fresh = [r for r in results if not r.get("_reused")]
        for r in fresh:
            for k in tot:
                tot[k] += (r.get("proxy_usage") or {}).get(k, 0)
        usd = round(bal0 - bal1, 2) if (bal0 is not None and bal1 is not None) else "?"
        n_inf = sum(bool(r.get("infra_error")) for r in results)
        spend_row(f"{label} ({len(fresh)} new eps, {len(results) - len(fresh)} reused, {n_inf} infra_error, "
                  f"{len(jobs) - len(results)} not run)", model, tot, usd, bal1, round(log_cost_since(log, t_start), 2))
    return Results(results, missing, stopped[0] if stopped else None, done)


def run_batch(config: Path, task_ids: list[str], reps: list[int], out: Path, *, workers: int, budget: int,
              model: str, effort: str, label: str, cap_usd: float, allow_peak: bool | None = None) -> Results:
    prepare_out(config, task_ids, reps, out, budget=budget, model=model, effort=effort, label=label)
    res = run_jobs([(config, out, t, r) for r in reps for t in task_ids], out, workers=workers, budget=budget,
                   model=model, effort=effort, label=label, cap_usd=cap_usd, allow_peak=allow_peak)
    (out / "batch_status.json").write_text(json.dumps(res.status(), indent=1, default=str))
    return res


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
    ap.add_argument("--allow-peak", action="store_true", help="start episodes in DeepSeek peak hours too")
    a = ap.parse_args()
    res = run_batch(a.config.resolve(), resolve_tasks(a.tasks), a.reps, a.out.resolve(), workers=a.workers,
                    budget=a.budget, model=a.model, effort=a.effort, label=a.label, cap_usd=a.cap_usd,
                    allow_peak=True if a.allow_peak else None)
    print(json.dumps(res.status(), default=str)[:3000])


if __name__ == "__main__":
    main()
