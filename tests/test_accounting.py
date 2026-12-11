#!/usr/bin/env python3
"""Accounting tests (R3): usage proxy, spend cap, result reuse, infra errors, keep rule,
episode dir names, groups bookkeeping. Plain python3, no pytest, no DeepSeek: the proxy
talks to a fake upstream started here, the batch runs with a stubbed episode.

  python3 tests/test_accounting.py
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
TMP = Path(tempfile.mkdtemp(prefix="test_accounting_"))
FAKE_KEY = "sk-fake-" + "0123456789abcdef" * 2
KEYFILE = TMP / "deepseek.env"
KEYFILE.write_text(f'# test key\nexport DEEPSEEK_API_KEY="{FAKE_KEY}"\n')
os.environ["VSL_RUN"] = str(TMP / "run")
os.environ["VSL_SECRETS"] = str(KEYFILE)
(TMP / "run").mkdir()
sys.path.insert(0, str(REPO / "rsi"))
sys.path.insert(0, str(REPO / "verus-speed"))

from kernel import batch, groups, learning_eval as le, paths, tasks  # noqa: E402
import usage_proxy  # noqa: E402

PROXY = REPO / "verus-speed/usage_proxy.py"
RESULTS = []


# ---------------------------------------------------------------- fake upstream

class Upstream(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    seen: list = []

    def log_message(self, *a):
        pass

    def _json(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def _sse(self, events, delay=0.0):
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.end_headers()
        for e in events:
            self.wfile.write(b"data: " + (e if isinstance(e, bytes) else json.dumps(e).encode()) + b"\n\n")
            self.wfile.flush()
            time.sleep(delay)

    def do_GET(self):
        Upstream.seen.append({"method": "GET", "path": self.path, "auth": self.headers.get("Authorization")})
        self._json(200, {"balance_infos": []})

    def do_POST(self):
        n = int(self.headers.get("content-length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        Upstream.seen.append({"method": "POST", "path": self.path, "auth": self.headers.get("Authorization")})
        if body.get("fail"):
            return self._json(int(body["fail"]), {"error": "unavailable"})
        ru = {"input_tokens": 1000, "input_tokens_details": {"cached_tokens": 600}, "output_tokens": 50,
              "output_tokens_details": {"reasoning_tokens": 7}, "total_tokens": 1050}
        cu = {"prompt_tokens": 2000, "completion_tokens": 300, "total_tokens": 2300, "prompt_cache_hit_tokens": 1500,
              "prompt_cache_miss_tokens": 500, "completion_tokens_details": {"reasoning_tokens": 11}}
        if self.path == "/v1/responses":
            if not body.get("stream"):
                return self._json(200, {"object": "response", "id": "r1", "usage": ru})
            evs = [{"type": "response.created", "response": {"id": "r1"}}]
            evs += [{"type": "response.output_text.delta", "delta": "x" * 200} for _ in range(body.get("deltas", 1))]
            evs.append({"type": "response.completed", "response": {"id": "r1", "usage": ru}})
            return self._sse(evs, delay=body.get("delay", 0.0))
        if self.path == "/v1/chat/completions":
            if not body.get("stream"):
                return self._json(200, {"object": "chat.completion", "id": "c1", "usage": cu})
            evs = [{"object": "chat.completion.chunk", "choices": [{"delta": {"content": "hi"}}], "usage": None},
                   {"object": "chat.completion.chunk", "choices": [], "usage": cu}, b"[DONE]"]
            return self._sse(evs)
        self._json(404, {"error": "no such path"})


def start_upstream() -> tuple[ThreadingHTTPServer, int]:
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, srv.server_address[1]


def start_proxy(log: Path, upstream: int, token: str, extra: list[str] = ()) -> tuple[subprocess.Popen, int]:
    port = batch.free_port()
    out = (TMP / f"proxy_{port}.out").open("w")
    p = subprocess.Popen([sys.executable, "-I", str(PROXY), "--port", str(port), "--log", str(log), "--key-file",
                          str(KEYFILE), "--token-env", "TEST_PROXY_TOKEN", "--upstream", f"http://127.0.0.1:{upstream}",
                          *extra], stdout=out, stderr=subprocess.STDOUT,
                         env={"PATH": os.environ.get("PATH", ""), "TEST_PROXY_TOKEN": token})
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
            return p, port
        except OSError:
            time.sleep(0.1)
    raise RuntimeError("proxy did not start")


def call(port, path, body=None, token=None, method="POST"):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, method=method)
    if data is not None:
        req.add_header("content-type", "application/json")
    if token is not None:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def recs(log: Path) -> list[dict]:
    return list(batch.records(log))


def wait_for(cond, timeout=15.0):
    t = time.time() + timeout
    while time.time() < t:
        if cond():
            return True
        time.sleep(0.1)
    return False


def check(c, msg):
    if not c:
        raise AssertionError(msg)


# ---------------------------------------------------------------- proxy tests

def test_proxy_auth_allowlist_usage():
    up, uport = start_upstream()
    tok = "t" * 48
    log = TMP / "proxy_a.jsonl"
    p, port = start_proxy(log, uport, tok, ["--model", "m-test"])
    try:
        env = Path(f"/proc/{p.pid}/environ").read_bytes()
        check(FAKE_KEY.encode() not in env, "key in the proxy's environment")
        check(FAKE_KEY not in json.dumps(dict(os.environ)), "key in the test (kernel) environment")
        n0 = len(Upstream.seen)
        # token required
        check(call(port, "/e/t1/v1/responses", {"model": "m-test"})[0] == 403, "no token accepted")
        check(call(port, "/e/t1/v1/responses", {"model": "m-test"}, token="wrong" * 10)[0] == 403, "wrong token accepted")
        check(call(port, "/e/t1/v1/responses", {"model": "m-test"}, token=FAKE_KEY)[0] == 403, "real key as token")
        # allowlist: path, method, model
        check(call(port, "/e/rj/user/balance", None, token=tok, method="GET")[0] == 403, "balance path forwarded")
        check(call(port, "/e/rj/v1/models", None, token=tok, method="GET")[0] == 403, "GET models forwarded")
        check(call(port, "/e/rj/v1/chat/completions", {"model": "m-test"}, token=tok)[0] == 403, "chat forwarded")
        check(call(port, "/e/rj/v1/responses?x=1", {"model": "m-test"}, token=tok)[0] == 403, "query forwarded")
        check(call(port, "/v1/responses", {"model": "m-test"}, token=tok)[0] == 403, "untagged forwarded")
        check(call(port, "/e/rj/v1/responses", {"model": "other"}, token=tok)[0] == 403, "other model forwarded")
        check(len(Upstream.seen) == n0, "a rejected request reached the upstream")
        rej = [x for x in recs(log) if x.get("kind") == "rejected"]
        check(len(rej) == 9, f"rejections logged: {len(rej)}")
        check({x["reason"] for x in rej} == {"token", "path", "tag", "model"}, f"reasons {set(x['reason'] for x in rej)}")
        check(FAKE_KEY not in log.read_text() and tok not in log.read_text(), "key or token in the log")
        # allowed: JSON body and SSE stream
        st, _ = call(port, "/e/t1/v1/responses", {"model": "m-test"}, token=tok)
        check(st == 200, f"allowed request: {st}")
        check(Upstream.seen[-1]["auth"] == f"Bearer {FAKE_KEY}" and Upstream.seen[-1]["path"] == "/v1/responses",
              "upstream did not get the key / path")
        st, body = call(port, "/e/t2/v1/responses", {"model": "m-test", "stream": True}, token=tok)
        check(st == 200 and b"response.completed" in body, "stream not passed through")
        check(wait_for(lambda: batch.proxy_requests(log, "t2")["requests"] == 1), "no request record")
        for tag in ("t1", "t2"):
            u = batch.proxy_usage(log, tag)
            check((u["input_tokens"], u["cached_tokens"], u["output_tokens"], u["reasoning_tokens"], u["responses"])
                  == (1000, 600, 50, 7, 1), f"usage {tag}: {u}")
            pr = batch.proxy_requests(log, tag)
            check(pr["ok"] == 1 and batch.infra_error(pr) is None, f"infra {tag}: {pr}")
        # upstream failure: logged status, infra_error
        st, _ = call(port, "/e/t3/v1/responses", {"model": "m-test", "fail": 503}, token=tok)
        check(st == 503, "503 not passed through")
        wait_for(lambda: batch.proxy_requests(log, "t3")["requests"] == 1)
        pr = batch.proxy_requests(log, "t3")
        check(pr["statuses"] == {"503": 1} and "503" in (batch.infra_error(pr) or ""), f"503 not infra: {pr}")
        check(batch.infra_error(batch.proxy_requests(log, "never")) == "no successful API request", "no-request case")
        # authenticated requests the proxy rejected make the episode an infra error; requests
        # without the token (anyone can name a tag) do not
        check("rejected" in (batch.infra_error(batch.proxy_requests(log, "rj")) or ""), "rejection not infra")
        check(batch.proxy_requests(log, "t1")["n_rejected_unauthenticated"] == 3, "unauthenticated count")
    finally:
        p.terminate()
        up.shutdown()


def test_proxy_chat_and_stream_usage():
    up, uport = start_upstream()
    tok = "c" * 48
    log = TMP / "proxy_b.jsonl"
    p, port = start_proxy(log, uport, tok, ["--allow", "POST /v1/responses", "--allow", "POST /v1/chat/completions"])
    try:
        check(call(port, "/e/c1/v1/chat/completions", {"model": "x"}, token=tok)[0] == 200, "chat json")
        check(call(port, "/e/c2/v1/chat/completions", {"model": "x", "stream": True}, token=tok)[0] == 200, "chat sse")
        wait_for(lambda: batch.proxy_requests(log, "c2")["requests"] == 1)
        for tag in ("c1", "c2"):
            u = batch.proxy_usage(log, tag)
            check((u["input_tokens"], u["cached_tokens"], u["output_tokens"], u["reasoning_tokens"], u["responses"])
                  == (2000, 1500, 300, 11, 1), f"chat usage {tag}: {u}")
        # cost of a chat record = cost of the same tokens in the Responses shape
        c = batch.log_cost_since(log, 0)
        want = 2 * batch.token_cost({"input_tokens": 2000, "cached_tokens": 1500, "output_tokens": 300}, time.time())
        check(abs(c - want) < 1e-12, f"chat cost {c} != {want}")
        # client disconnects mid-stream: the response is still read and counted
        s = socket.create_connection(("127.0.0.1", port))
        body = json.dumps({"model": "x", "stream": True, "deltas": 12, "delay": 0.15}).encode()
        s.sendall(b"POST /e/d1/v1/responses HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer " + tok.encode()
                  + b"\r\nContent-Type: application/json\r\nContent-Length: " + str(len(body)).encode()
                  + b"\r\n\r\n" + body)
        got = b""
        while b"output_text.delta" not in got:
            got += s.recv(4096)
        s.close()
        check(wait_for(lambda: batch.proxy_requests(log, "d1")["requests"] == 1), "no record after disconnect")
        r = [x for x in recs(log) if x.get("kind") == "request" and x.get("tag") == "d1"][0]
        check(r["client_gone"] is True, f"client_gone not detected: {r}")
        check(batch.proxy_usage(log, "d1")["input_tokens"] == 1000, "usage of a disconnected stream lost")
        check(batch.infra_error(batch.proxy_requests(log, "d1")) is None, "a killed client is not an API failure")
    finally:
        p.terminate()
        up.shutdown()


def test_proxy_connection_error_and_refusals():
    tok = "e" * 48
    log = TMP / "proxy_c.jsonl"
    dead = batch.free_port()
    p, port = start_proxy(log, dead, tok)
    try:
        check(call(port, "/e/x1/v1/responses", {"model": "m"}, token=tok)[0] == 502, "connection error not 502")
        pr = batch.proxy_requests(log, "x1")
        check(pr["requests"] == 1 and batch.infra_error(pr), f"connection error not infra: {pr}")
    finally:
        p.terminate()
    # short or missing token: refuse to start
    r = subprocess.run([sys.executable, "-I", str(PROXY), "--port", "0", "--log", str(log), "--key-file", str(KEYFILE),
                        "--token-env", "NOPE"], env={"PATH": os.environ["PATH"]}, capture_output=True, timeout=20)
    check(r.returncode != 0, "proxy started without a token")
    check(usage_proxy.read_key(str(KEYFILE)) == FAKE_KEY, "key file parsing")


def test_kernel_never_exports_key():
    check(not hasattr(batch, "load_key"), "batch.load_key still exists")
    seen = {}

    class R:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return json.dumps({"balance_infos": [{"currency": "USD", "total_balance": "12.5"}]}).encode()

    orig = urllib.request.urlopen
    urllib.request.urlopen = lambda req, timeout=None: (seen.setdefault("auth", req.get_header("Authorization")), R())[1]
    try:
        b = batch.balance_usd()
    finally:
        urllib.request.urlopen = orig
    check(b == 12.5 and seen["auth"] == f"Bearer {FAKE_KEY}", f"balance query: {b}")
    check(all(FAKE_KEY not in v for v in os.environ.values()), "key exported to os.environ")
    # the batch's proxy: key from the file, only the token in its environment
    up, uport = start_upstream()
    d = TMP / "sp"
    d.mkdir()
    px, port, token = batch.start_proxy(d / "usage.jsonl", "m-test", upstream=f"http://127.0.0.1:{uport}")
    try:
        env = Path(f"/proc/{px.pid}/environ").read_bytes()
        check(FAKE_KEY.encode() not in env and f"VSL_PROXY_TOKEN={token}".encode() in env, "proxy env")
        check(len(token) >= 32, "token too short")
        check(call(port, "/e/k1/v1/responses", {"model": "m-test"}, token=token)[0] == 200, "batch proxy")
        check(Upstream.seen[-1]["auth"] == f"Bearer {FAKE_KEY}", "batch proxy did not inject the key")
    finally:
        px.terminate()
        up.shutdown()


# ---------------------------------------------------------------- spend cap

FLAT = {"cached": 0.15, "uncached": 0.9, "output": 3.0}  # flat test prices (budget.json override)


def write_usage(log: Path, tag: str, usd_uncached_mtok: float, t: float | None = None) -> None:
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("a") as f:
        f.write(json.dumps({"tag": tag, "t": t or time.time(), "t0": None,
                            "usage": {"input_tokens": int(usd_uncached_mtok * 1e6), "output_tokens": 0}}) + "\n")


def setup_run(start_t="2026-01-01T00:00:00Z") -> Path:
    run = paths.RUN
    for p in ("episodes", "groups", "inflight"):
        (run / p).mkdir(parents=True, exist_ok=True)
    (run / "spend_start.json").write_text(json.dumps({"usd": 400.0, "t": start_t}))
    return run


def test_spend_cap_arithmetic():
    check(batch.admit(97.0, None, 1.75, 0, 100.0), "97 + 1.75 must be admitted")
    check(not batch.admit(97.0, None, 1.75, 1, 100.0), "97 + 2 x 1.75 must be refused")
    check(not batch.admit(90.0, 98.5, 1.75, 0, 100.0), "the lagging balance difference is ignored")
    check(not batch.admit(98.5, 90.0, 1.75, 0, 100.0), "the token estimate is ignored")
    check(batch.admit(0.0, None, 1.75, 56, 100.0) and not batch.admit(0.0, None, 1.75, 57, 100.0), "reserve per ep")
    run = setup_run()
    batch._scan_cache.clear()
    old = batch.study_spend
    batch.study_spend = lambda: 1.0
    try:
        # every log of the study counts (another batch's log, a groups log, a ledger entry), records before
        # the study start do not
        (run / "budget.json").write_text(json.dumps({"price_usd_per_mtok": FLAT}))
        write_usage(run / "episodes/a/usage.jsonl", "a1", 10.0)
        write_usage(run / "episodes/a/usage.jsonl", "a0", 50.0, t=1000.0)
        write_usage(run / "groups/g/episodes/usage.jsonl", "g1", 20.0)
        elsewhere = TMP / "elsewhere/usage.jsonl"
        write_usage(elsewhere, "x1", 30.0)
        batch.register_log(elsewhere)
        est = batch.study_token_estimate()
        check(abs(est - 0.9 * 60) < 1e-6, f"study estimate {est}")
        check(batch.episode_reserve_usd() == batch.EP_RESERVE_USD, "default reserve")
        (run / "budget.json").write_text(json.dumps({"episode_reserve_usd": 2.0, "price_usd_per_mtok": FLAT}))
        check(batch.episode_reserve_usd() == 2.0, "reserve override")
        # 54 spent + 2 x (in flight + 1): a slot at cap 57, two in flight (this pid) refuse it
        s1, info = batch.reserve_slot(57.0, "t")
        check(s1 is not None and info["in_flight"] == 0, f"first slot {info}")
        s2, info = batch.reserve_slot(57.0, "t")
        check(s2 is None and info["in_flight"] == 1, f"second slot must wait: {info}")
        s1.unlink()
        dead = run / "inflight/999999999_x.json"  # a dead batch's slot does not count
        dead.write_text(json.dumps({"pid": 999999999}))
        s3, info = batch.reserve_slot(57.0, "t")
        check(s3 is not None and not dead.exists(), f"stale slot: {info}")
        s3.unlink()
        batch.study_spend = lambda: 56.0  # balance difference above the token estimate
        s4, info = batch.reserve_slot(57.0, "t")
        check(s4 is None, f"balance difference ignored: {info}")
    finally:
        batch.study_spend = old
        (run / "budget.json").unlink(missing_ok=True)


# ---------------------------------------------------------------- batch: reuse, infra errors, cap

class FakeProc:
    pid = 0

    def terminate(self):
        pass

    def wait(self, timeout=None):
        return 0

    def kill(self):
        pass


def run_stubbed(out: Path, jobs_tasks: list[str], behaviour: dict, *, model="deepseek-v4-pro", effort="max", budget=1200,
                cap=1000.0, workers=1, reps=(0,)):
    """run_batch with a stubbed episode that writes proxy records like the real proxy."""
    calls = []
    seq = [0]

    def fake_episode(task, cfg, rep, out_dir, *, budget, model, effort, proxy, proxy_token):
        t = task["task_id"]
        check(proxy_token == "tok" * 16, "episode did not get the batch token")
        calls.append((t, rep))
        seq[0] += 1
        edir = out_dir / tasks.edir_name(t, rep)
        edir.mkdir(parents=True)
        tag = f"{out_dir.name}__{edir.name}__a{seq[0]}"
        b = behaviour.get(t, "ok")
        if b == "fail_once":
            b = "fail" if sum(1 for c in calls if c[0] == t) == 1 else "ok"
        status = 503 if b == "fail" else 200
        # the batch's log (decision 50: models other than deepseek-v4-pro log to usage__MODEL.jsonl)
        log = out_dir / ("usage.jsonl" if model == batch.DEFAULT_LOG_MODEL else f"usage__{model}.jsonl")
        with log.open("a") as f:
            f.write(json.dumps({"kind": "start", "id": seq[0], "tag": tag, "t": time.time()}) + "\n")
            if status == 200:
                f.write(json.dumps({"tag": tag, "t": time.time(), "t0": time.time() - 1,
                                    "usage": {"input_tokens": 1_000_000, "output_tokens": 0}}) + "\n")
            f.write(json.dumps({"kind": "request", "id": seq[0], "tag": tag, "t": time.time(), "status": status,
                                "error": None, "client_gone": False}) + "\n")
        res = {"task_id": t, "repeat": rep, "config": cfg.name, "solved": b == "ok", "model": model,
               "effort": effort, "budget": budget, "kernel_hash": "khtest", "proxy_tag": tag, "actor_wall": 1.0}
        batch.ep.host_write(edir / "result.json", json.dumps(res))
        return res

    saved = (batch.ep.episode, batch.ep.kernel_hash, batch.ep.prepare_kernel_ro, batch.start_proxy,
             batch.balance_usd, batch.study_spend, batch.free_gb, tasks.task, batch.INFRA_BACKOFF_S)
    batch.ep.episode = fake_episode
    batch.ep.kernel_hash = lambda: "khtest"
    batch.ep.prepare_kernel_ro = lambda: None
    batch.start_proxy = lambda log, model, upstream=None: (FakeProc(), 1, "tok" * 16)
    batch.balance_usd = lambda: 400.0
    batch.study_spend = lambda: 0.0
    batch.free_gb = lambda: 1000.0
    tasks.task = lambda t: {"task_id": t, "source_path": "/dev/null"}
    batch.INFRA_BACKOFF_S = 0
    cfg = TMP / "cfg_test"
    cfg.mkdir(exist_ok=True)
    try:
        res = batch.run_batch(cfg, jobs_tasks, list(reps), out, workers=workers, budget=budget, model=model,
                              effort=effort, label="test", cap_usd=cap)
    finally:
        (batch.ep.episode, batch.ep.kernel_hash, batch.ep.prepare_kernel_ro, batch.start_proxy, batch.balance_usd,
         batch.study_spend, batch.free_gb, tasks.task, batch.INFRA_BACKOFF_S) = saved
    return res, calls


def test_reuse_and_infra_errors():
    setup_run(start_t="2099-01-01T00:00:00Z")  # nothing counts against the cap here
    out = paths.RUN / "episodes/reuse_test"
    ok = {"kernel_hash": "khtest", "deps_hash": batch.deps_hash(), "model": "deepseek-v4-pro", "effort": "max",
          "budget": 1200}
    check(batch.reuse_refusal(ok, kernel_hash="khtest", model="deepseek-v4-pro", effort="max", budget=1200) is None,
          "match")
    for k, v in (("model", "deepseek-flash"), ("effort", "low"), ("budget", 300), ("kernel_hash", "x"), ("deps_hash", "y")):
        why = batch.reuse_refusal({**ok, k: v}, kernel_hash="khtest", model="deepseek-v4-pro", effort="max",
                                  budget=1200)
        check(why == f"{k} differs", f"reuse with other {k}: {why}")
    check(batch.reuse_refusal({**ok, "infra_error": "x"}, kernel_hash="khtest", model="deepseek-v4-pro", effort="max",
                              budget=1200) == "infra_error", "infra_error reused")
    # first run: T1 ok, T2 fails once then succeeds, T3 always fails (bounded retries)
    res, calls = run_stubbed(out, ["T1", "T2", "T3"], {"T2": "fail_once", "T3": "fail"})
    check([c[0] for c in calls].count("T1") == 1 and [c[0] for c in calls].count("T2") == 2, f"calls {calls}")
    check([c[0] for c in calls].count("T3") == batch.INFRA_ATTEMPTS, "retries not bounded")
    by = {r["task_id"]: r for r in res}
    check(not by["T2"].get("infra_error") and len(by["T2"]["infra_previous"]) == 1, f"T2 {by['T2']}")
    check(by["T3"]["infra_error"] and not res.complete and len(res.infra) == 1, "T3 not flagged / batch complete")
    check(by["T1"]["proxy_usage"]["input_tokens"] == 1_000_000, "proxy usage not attached")
    st = json.loads((out / "batch_status.json").read_text())
    check(st["complete"] is False and st["infra_error"][0][0] == "T3", f"status {st}")
    check(len(list((out / "infra_failed").iterdir())) == 1 + (batch.INFRA_ATTEMPTS - 1), "failed attempts kept")
    # second run, same parameters: T1, T2 reused; T3 (infra_error) is not reused
    res, calls = run_stubbed(out, ["T1", "T2", "T3"], {})
    check(sorted(c[0] for c in calls) == ["T3"], f"rerun calls {calls}")
    check(res.complete and all(r.get("_reused") for r in res if r["task_id"] != "T3"), "reuse")
    # other model / effort / budget: nothing reused, old results set aside
    for kw in ({"model": "deepseek-flash"}, {"effort": "low"}, {"budget": 300}):
        res, calls = run_stubbed(out, ["T1"], {}, **kw)
        check(calls == [("T1", 0)] and not res[0].get("_reused"), f"reused under {kw}")
        r = res[0]
        check(all(r[k] == v for k, v in kw.items()), f"result fields {kw}")
    check(len(list((out / "stale").iterdir())) == 3, "stale results not kept aside")


def test_cap_stops_and_flags_missing():
    run = setup_run()
    batch._scan_cache.clear()
    (run / "budget.json").write_text(json.dumps({"episode_reserve_usd": 1.0, "price_usd_per_mtok": FLAT}))
    for f in run.glob("episodes/*/usage.jsonl"):
        f.unlink()
    for f in run.glob("groups/*/episodes/usage.jsonl"):
        f.unlink()
    batch.ledger().unlink(missing_ok=True)
    try:
        out = run / "episodes/cap_test"
        # each episode costs 0.9 (1M uncached); cap 2.5: 0+1 ok, 0.9+1 ok, 1.8+1 > 2.5 stop
        res, calls = run_stubbed(out, ["A", "B", "C", "D"], {}, cap=2.5)
        check(len(calls) == 2 and len(res) == 2, f"cap: {calls}")
        check(not res.complete and len(res.missing) == 2 and res.stopped, "missing jobs not flagged")
        d = le.keyed(res, ["A", "B", "C", "D"], [0], "spend cap")
        check(set(le.incomplete(d)) == {("C", 0), ("D", 0)}, f"placeholders {le.incomplete(d)}")
        check(all(d[k]["incomplete"] == "spend cap" for k in le.incomplete(d)), "reason")
    finally:
        (run / "budget.json").unlink(missing_ok=True)


# ---------------------------------------------------------------- keep rule

def ep_(t, rep, solved, tok=1000, **kw):
    return {"task_id": t, "repeat": rep, "solved": solved, "proxy_usage": {"input_tokens": tok}, **kw}


def test_keep_rule():
    ks = [(f"T{i}", r) for i in range(21) for r in (0, 1)]
    cand = {k: ep_(*k, True, 500) for k in ks}
    inc = {k: ep_(*k, i % 2 == 0, 1000) for i, k in enumerate(ks)}
    c = le.compare(cand, inc)
    check(c["pairs"] == 42 and not c["incomplete"] and c["reps_per_task_min"] == 2, f"compare {c}")
    check(le.keep(c) and le.promising(c), "clear improvement not kept")
    # the same data with one candidate episode missing (spend cap) or one infra_error: refused
    for bad in ({"incomplete": "spend cap"}, {"infra_error": "upstream status {'503': 1}"}):
        c2 = le.compare({**cand, ks[0]: {**cand[ks[0]], **bad}}, inc)
        check(c2["incomplete"] and c2["pairs"] == 41, f"incomplete not flagged: {bad}")
        check(not le.keep(c2) and not le.promising(c2), f"kept on incomplete data: {bad}")
    c3 = le.compare({k: v for k, v in cand.items() if k != ks[0]}, inc)
    check(c3["incomplete"] and not le.keep(c3), "missing key not flagged")
    # incomplete marks survive the loop's dict merges
    a = le.keyed([ep_("X", 0, True)], ["X", "Y"], [0], "spend cap")
    merged = {**a, **le.keyed([ep_("Z", 0, True)], ["Z"], [0])}
    check(le.compare(merged, {k: ep_(*k, False) for k in merged})["incomplete"], "merge lost the flag")
    # delta_solved >= 2 without significance (3 wins, 1 loss: one-sided p = 5/16) is no longer kept
    base = {k: ep_(*k, i < 20) for i, k in enumerate(ks)}
    cand2 = dict(base)
    for k in ks[20:23]:
        cand2[k] = ep_(*k, True)
    cand2[ks[0]] = ep_(*ks[0], False)
    c4 = le.compare(cand2, base)
    check(c4["delta_solved"] == 2 and abs(c4["sign_p_better"] - 0.3125) < 1e-4, f"sign test {c4}")
    check(not le.keep(c4) and le._keep_v0(c4), "insignificant delta kept")
    check(abs(le.sign_p_greater(9, 2) - 67 / 2048) < 1e-12, "one-sided sign test")


# ---------------------------------------------------------------- names and groups

def test_edir_names_unique():
    s = tasks.splits()
    for split in ("E", "L"):
        names = [tasks.edir_name(t, r) for t in s[split] for r in (0, 1, 100, 101)]
        check(len(set(names)) == len(names), f"edir names collide in {split}")
    names = [tasks.edir_name(t, 0) for t in s["E"] + s["L"]]
    check(len(set(names)) == len(names), "edir names collide across E and L")


def test_groups_bookkeeping():
    cfgs = {g: Path(f"/c/{g}") for g in ("G1", "G2", "G3", "G4")}
    outs = {g: Path(f"/o/{g}") for g in cfgs}
    jobs = groups.interleave(cfgs, outs, ["A", "B"], [100, 101])
    check(len(jobs) == 16, "jobs")
    firsts = set()
    for i in range(4):
        blk = jobs[4 * i:4 * i + 4]
        check(len({(j[2], j[3]) for j in blk}) == 1, "a (task, rep) is not scheduled together")
        check(sorted(j[0].name for j in blk) == ["G1", "G2", "G3", "G4"], "a group missing in a slot")
        firsts.add(blk[0][0].name)
    check(firsts == {"G1", "G2", "G3", "G4"}, f"order not rotated: firsts {firsts}")
    # decision 50: task-major, both reps of A before B
    check([(j[2], j[3]) for j in jobs[::4]] == [("A", 100), ("A", 101), ("B", 100), ("B", 101)],
          f"queue not task-major: {[(j[2], j[3]) for j in jobs[::4]]}")
    one_rep = {(t, 100): ep_(t, 100, True, actor_wall=1.0) for t in "ABC"}
    r = groups.paired(one_rep, {k: ep_(*k, False, actor_wall=1.0) for k in one_rep})
    check("refused" in r and r["dropped_tasks"] == ["A", "B", "C"], f"comparison on 1 rep per task not refused: {r}")
    two = {(t, rp): ep_(t, rp, True, actor_wall=1.0) for t in "ABC" for rp in (100, 101)}
    other = {**{k: ep_(*k, False, actor_wall=1.0) for k in two}, ("A", 100): {"task_id": "A", "repeat": 100,
                                                                               "solved": False, "incomplete": "spend cap"}}
    r = groups.paired(two, other)
    check("refused" not in r and r["dropped_tasks"] == ["A"] and r["pairs"] == 4 and r["n_tasks"] == 2
          and r["reps_per_task_min"] == 2 and r["wins"] == 4 and r["before_drop"]["incomplete"],
          f"A has one usable rep: dropped, B and C compared: {r}")
    # a task missing from one group entirely (never queued before the cap) is dropped too
    r = groups.paired(two, {k: v for k, v in other.items() if k[0] != "C"})
    check("refused" not in r and r["dropped_tasks"] == ["A", "C"] and r["pairs"] == 2, f"C missing: {r}")
    s = groups.summarize({"G2": two, "G3": other})
    check(s["_grid"]["keys_usable_in_all"] == 5 and s["_grid"]["incomplete"], f"summary grid {s['_grid']}")
    check(s["G2"]["episodes"] == s["G3"]["episodes"] == 5, "groups summarized on different keys")
    # decision 50: learning samples, rep i takes sample i mod K
    cf2 = {"G2": [Path("/c/G2s0"), Path("/c/G2s1")], "G4": Path("/c/G4")}
    ou2 = {"G2": [Path("/o/G2s0"), Path("/o/G2s1")], "G4": Path("/o/G4")}
    j2 = groups.interleave(cf2, ou2, ["A"], [100, 101, 102, 103])
    got = sorted((j[0].name, j[1].name, j[3]) for j in j2 if j[0].name.startswith("G2"))
    check(got == [("G2s0", "G2s0", 100), ("G2s0", "G2s0", 102), ("G2s1", "G2s1", 101), ("G2s1", "G2s1", 103)],
          f"samples by rep: {got}")
    check(all(j[0].name == "G4" for j in j2 if j[1].name == "G4"), "single config group")
    # post-hoc reads final_judged.rs and checks its sha
    d = TMP / "ph_eps"
    texts = {"A": "fn a() {}\n", "B": "fn b() {}\n"}
    res = {}
    for t, txt in texts.items():
        e = d / tasks.edir_name(t, 100)
        (e / "workspace").mkdir(parents=True)
        (e / "workspace/candidate.rs").write_text("// replaced by a hook\n")
        (e / "final_judged.rs").write_text(txt)
        res[(t, 100)] = ep_(t, 100, True, candidate_sha=hashlib.sha256(texts["A"].encode()).hexdigest()[:16])
    e = d / tasks.edir_name("C", 100)
    e.mkdir(parents=True)
    os.symlink(d / tasks.edir_name("A", 100) / "final_judged.rs", e / "final_judged.rs")
    res[("C", 100)] = ep_("C", 100, True, candidate_sha=res[("A", 100)]["candidate_sha"])
    seen = []
    saved = (groups.se.eval_task, groups.se.pruner_key)
    groups.se.pruner_key = lambda p, v: "pk"
    groups.se.eval_task = lambda pruner, key, t, text, out, w, dl, verifier=None, cache_root=None: (
        seen.append((t, text)), {"input_rlimit": 10.0, "rlimit": 5.0, "accepted": True, "prune_wall_s": 1})[1]
    try:
        ph = groups.post_hoc(res, d, Path("/p"), Path("/v"), TMP / "ph_out")
        ph2 = groups.post_hoc(res, {100: d}, Path("/p"), Path("/v"), TMP / "ph_out2")
    finally:
        groups.se.eval_task, groups.se.pruner_key = saved
    check(seen == [("A", texts["A"])] * 2, f"post-hoc inputs {seen}")
    check(set(ph["skipped"]) == {"B__r100", "C__r100"} and ph["n"] == 1, f"post-hoc skipped {ph['skipped']}")
    check(ph2["skipped"] == ph["skipped"] and ph2["n"] == 1, "post-hoc with per-rep episode dirs")


def test_groups_learned_samples():
    """decision 50: both kinds of a learning sample are learned together, never one cached alone."""
    run = setup_run()
    mats = {}
    for kind in ("raw", "min"):
        m = TMP / f"mat_{kind}"
        (m / "T1").mkdir(parents=True, exist_ok=True)
        (m / "T1/proof.rs").write_text(f"proof {kind}\n")
        mats[kind] = m
    state = TMP / "gstate"
    (state / "learning").mkdir(parents=True, exist_ok=True)
    (state / "learning/learn").write_text("#!/bin/sh\n")
    calls, mode = [], {"void": None}

    def fake_learn(learning, mat, out, scratch, timeout_s=7200):
        kind = "raw" if mat == mats["raw"] else "min"
        calls.append(kind)
        out.mkdir(parents=True, exist_ok=True)
        if mode["void"] == kind:
            return {"void": ["network"], "has_skill": False, "rc": 0}
        (out / "SKILL.md").write_text(f"skill from {kind} #{len(calls)}\n")
        return {"void": [], "has_skill": True, "rc": 1 if mode.get("rc_fail") == kind else 0}

    saved = groups.le.run_learn
    groups.le.run_learn = fake_learn
    try:
        mode["void"] = "min"
        try:
            groups.learned_for(state, mats, 0)
            check(False, "a void min run was accepted")
        except RuntimeError:
            pass
        root = run / "groups" / "learned"
        check(not any(p.is_dir() and (p / "SKILL.md").exists() for p in root.glob("*_s0")),
              "the raw skill of a failed sample stayed cached")
        check(calls == ["min", "raw"] or calls == ["raw", "min"], f"both kinds run: {calls}")
        mode["void"], calls[:] = None, []
        r0 = groups.learned_for(state, mats, 0)
        check(sorted(calls) == ["min", "raw"] and set(r0) == {"raw", "min"}, f"sample 0 {calls}")
        first0 = calls[0]
        calls[:] = []
        r0b = groups.learned_for(state, mats, 0)
        check(calls == [] and r0b["raw"][1]["hash"] == r0["raw"][1]["hash"], "cached sample relearned")
        r1 = groups.learned_for(state, mats, 1)
        check(calls[0] != first0, f"order does not alternate with the sample: {first0} then {calls}")
        check(r1["min"][0] != r0["min"][0], "samples share a dir")
        # one kind's cache lost: both relearned
        import shutil as _sh
        _sh.rmtree(r1["raw"][0])
        calls[:] = []
        groups.learned_for(state, mats, 1)
        check(sorted(calls) == ["min", "raw"], f"a lost cache relearned only one kind: {calls}")
        # records of two different pairs: both relearned
        r1 = groups.learned_for(state, mats, 1)
        info = Path(str(r1["raw"][0]) + ".json")
        rec = json.loads(info.read_text())
        info.write_text(json.dumps({**rec, "pair_id": "other"}))
        calls[:] = []
        r1b = groups.learned_for(state, mats, 1)
        check(sorted(calls) == ["min", "raw"] and r1b["raw"][1]["pair_id"] == r1b["min"][1]["pair_id"],
              f"mixed pair accepted: {calls}")
        # a non-zero exit fails the sample, nothing cached
        mode["rc_fail"] = "raw"
        _sh.rmtree(r1b["min"][0])
        try:
            groups.learned_for(state, mats, 1)
            check(False, "rc 1 accepted")
        except RuntimeError:
            pass
        check(not (r1b["raw"][0] / "SKILL.md").exists(), "a failed sample left a cached kind")
        try:
            groups.learned_for(state, {"raw": mats["raw"]}, 0)
            check(False, "one kind learned alone")
        except ValueError:
            pass
    finally:
        groups.le.run_learn = saved



def test_list_prices_and_transient_resets():
    """DeepSeek list prices by time of day; transient connection resets are not infra errors."""
    run = setup_run()
    (run / "budget.json").unlink(missing_ok=True)
    import calendar
    mon_peak = calendar.timegm((2026, 12, 7, 7, 30, 0))     # Monday 07:30 UTC
    mon_off = calendar.timegm((2026, 12, 7, 12, 0, 0))      # Monday 12:00 UTC
    sat = calendar.timegm((2026, 12, 12, 7, 30, 0))         # Saturday
    check(batch.is_peak(mon_peak) and not batch.is_peak(mon_off) and not batch.is_peak(sat), "peak hours")
    u = {"input_tokens": 3_000_000, "cached_tokens": 2_900_000, "output_tokens": 50_000}
    pk = batch.token_cost(u, mon_peak)
    check(abs(pk - (2.9 * 0.044 + 0.1 * 1.32 + 0.05 * 3.96)) < 1e-9, f"peak cost {pk}")
    check(abs(batch.token_cost(u, mon_off) - pk / 2) < 1e-9, "off-peak is half")
    check(abs(batch.token_cost(u) - pk) < 1e-9, "unknown time is priced as peak")
    # decision 50: per-model prices; a log's model is recorded next to it
    fk = batch.token_cost(u, mon_peak, "deepseek-flash")
    check(abs(fk - (2.9 * 0.006 + 0.1 * 0.30 + 0.05 * 1.20)) < 1e-9, f"flash peak cost {fk}")
    check(abs(batch.token_cost(u, mon_off, "deepseek-v4-flash") - fk / 2) < 1e-9, "legacy flash name, off-peak")
    check(abs(batch.token_cost(u, mon_peak, "some-new-model") - pk) < 1e-9, "unknown model: dearest prices")
    lg = TMP / "permodel" / "usage.jsonl"
    check(batch.log_model(lg) == "deepseek-v4-pro", "unrecorded log is v4-pro")
    batch.set_log_model(lg, "deepseek-flash")
    check(batch.log_model(lg) == "deepseek-flash", "recorded model")
    batch.set_log_model(lg, "deepseek-flash")
    try:
        batch.set_log_model(lg, "deepseek-v4-pro")
        check(False, "a log took a second model")
    except RuntimeError:
        pass
    lg.write_text(json.dumps({"tag": "x", "t": mon_off, "t0": mon_off,
                              "usage": {"input_tokens": 3_000_000, "output_tokens": 50_000,
                                        "input_tokens_details": {"cached_tokens": 2_900_000}}}) + "\n")
    check(abs(batch.log_cost_since(lg, 0) - fk / 2) < 1e-9, "flash log priced at flash prices")
    check(abs(batch._scan_log(lg, 0)[0] - fk / 2) < 1e-9, "flash log scanned at flash prices")
    old = TMP / "permodel_old" / "usage.jsonl"
    old.parent.mkdir(parents=True)
    old.write_text(lg.read_text())
    try:
        batch.set_log_model(old, "deepseek-flash")
        check(False, "flash recorded on a log with unrecorded (v4-pro) records")
    except RuntimeError:
        pass
    check(abs(batch._scan_log(old, 0)[0] - pk / 2) < 1e-9, "unrecorded log priced as v4-pro")
    log = TMP / "transient.jsonl"
    recs = [{"kind": "start", "id": 1, "tag": "e"}, {"kind": "request", "id": 1, "tag": "e", "t0": 10.0, "t": 10.1,
                                                     "status": None, "error": "ConnectionResetError: [Errno 104] x"},
            {"kind": "start", "id": 2, "tag": "e"}, {"kind": "request", "id": 2, "tag": "e", "t0": 12.0, "t": 40.0,
                                                     "status": 200, "error": None}]
    log.write_text("".join(json.dumps(r) + "\n" for r in recs))
    pr = batch.proxy_requests(log, "e")
    check(pr["transient"] == 1 and batch.infra_error(pr) is None, f"retried reset is transient: {pr}")
    # the same reset as the last request (no later success), or a slow one: infrastructure failure
    log.write_text("".join(json.dumps(r) + "\n" for r in [recs[2], recs[3], recs[0],
                                                           {**recs[1], "t0": 50.0, "t": 50.1}]))
    check(batch.infra_error(batch.proxy_requests(log, "e")) is not None, "reset at the end is an infra error")
    log.write_text("".join(json.dumps(r) + "\n" for r in [recs[0], {**recs[1], "t": 30.0}, recs[2], {**recs[3], "t0": 31.0, "t": 60.0}]))
    check(batch.infra_error(batch.proxy_requests(log, "e")) is not None, "a slow reset is an infra error")

def test_flash_batch_end_to_end():
    """decision 50 / review D50 F6: a flash batch logs to its own file at flash prices; the study
    estimate adds pro and flash logs each at its own prices; an unknown model is refused."""
    run = setup_run()
    batch._scan_cache.clear()
    (run / "budget.json").unlink(missing_ok=True)
    for f in list(run.glob("episodes/*/usage*.jsonl")):
        f.unlink()
    batch.ledger().unlink(missing_ok=True)
    out = run / "episodes/flash_test"
    res, calls = run_stubbed(out, ["A", "B"], {}, model="deepseek-flash", cap=1000.0)
    flog = out / "usage__deepseek-flash.jsonl"
    check(flog.exists() and not (out / "usage.jsonl").exists(), "flash did not get its own log")
    check(batch.log_model(flog) == "deepseek-flash" and str(flog.resolve()) in batch.ledger().read_text(),
          "flash log not recorded / registered")
    # each stub episode: 1M uncached input; the stub's t0 is now (peak or not): price both ways
    pk = batch.prices(time.time(), "deepseek-flash")["uncached"] * 2
    est = batch.study_token_estimate()
    check(abs(est - pk) < 1e-6, f"flash estimate {est} vs {pk}")
    res2, _ = run_stubbed(out, ["C"], {}, model="deepseek-v4-pro", cap=1000.0)
    est2 = batch.study_token_estimate()
    check(abs(est2 - pk - batch.prices(time.time(), "deepseek-v4-pro")["uncached"]) < 1e-6,
          f"pro + flash estimate {est2}")
    try:
        run_stubbed(out, ["D"], {}, model="no-such-model", cap=1000.0)
        check(False, "unknown model admitted")
    except ValueError:
        pass
    # a model record that appears late invalidates the scan cache
    lg = run / "episodes/late/usage.jsonl"
    lg.parent.mkdir(parents=True, exist_ok=True)
    lg.write_text(json.dumps({"tag": "x", "t": time.time(), "t0": time.time(),
                              "usage": {"input_tokens": 1_000_000, "output_tokens": 0}}) + "\n")
    a = batch._scan_log(lg, 0)[0]
    batch.log_model_file(lg).write_text("deepseek-flash\n")
    b = batch._scan_log(lg, 0)[0]
    check(abs(b * batch.MODEL_PRICES["deepseek-v4-pro"]["uncached"] - a * 0.30) < 1e-9, f"late record: {a} -> {b}")
    # flat override: deepseek-v4-pro only, or per model
    (run / "budget.json").write_text(json.dumps({"price_usd_per_mtok": FLAT}))
    check(batch.prices(None, "deepseek-v4-pro")["uncached"] == FLAT["uncached"]
          and batch.prices(None, "deepseek-flash")["uncached"] == 0.30, "flat override applied to flash")
    (run / "budget.json").write_text(json.dumps({"price_usd_per_mtok": {"deepseek-flash": {"uncached": 9.0}}}))
    check(batch.prices(None, "deepseek-flash")["uncached"] == 9.0
          and batch.prices(None, "deepseek-v4-pro")["uncached"] == 1.32, "per-model override")
    (run / "budget.json").unlink()


def test_run_learn_staging():
    """decision 50 / review D50 F2, F6: the procedure gets kind-neutral paths, no meta.json, no
    original mtimes; the output moves to the caller's dir; the copy is removed even on error."""
    run = setup_run()
    mat = TMP / "materials" / "min_abc123"
    for tk in ("T1", "T2"):
        (mat / tk).mkdir(parents=True, exist_ok=True)
        (mat / tk / "proof.rs").write_text(f"proof {tk}\n")
        (mat / tk / "meta.json").write_text('{"ratio_vs_human": 0.3}')
        os.utime(mat / tk / "proof.rs", (1_000_000, 1_000_000))
    seen = {}

    def fake_sandboxed(cmd_tail, state, scratch, ro, *, stdout, stderr, timeout_s, nested=None, **kw):
        seen.update(cmd=cmd_tail, state=state, scratch=scratch, ro=ro, tmp=scratch / "tmp")
        smat = Path(cmd_tail[1])
        seen["files"] = sorted(str(f.relative_to(smat)) for f in smat.rglob("*") if f.is_file())
        seen["mtime"] = (smat / "T1/proof.rs").stat().st_mtime
        (Path(cmd_tail[2]) / "SKILL.md").write_text("skill\n")
        if seen.get("boom"):
            raise OSError("boom")
        return 0, []

    saved = (le.meta.run_sandboxed, le.meta.scan_transcript)
    le.meta.run_sandboxed = fake_sandboxed
    le.meta.scan_transcript = lambda nested: {"network": [], "forbidden_paths": [], "exfil": []}
    try:
        out, scr = TMP / "learned" / "min_x", TMP / "learn_scratch_min"
        info = le.run_learn(TMP / "learning", mat, out, scr)
        shown = " ".join(map(str, [*seen["cmd"], seen["state"], seen["scratch"], *seen["ro"], seen["tmp"]]))
        check(not any(w in shown for w in ("min", "raw")), f"kind visible to the procedure: {shown}")
        check(seen["files"] == ["T1/proof.rs", "T2/proof.rs"], f"staged files {seen['files']}")
        check(seen["mtime"] != 1_000_000, "mtime kept")
        check((out / "SKILL.md").read_text() == "skill\n" and info["rc"] == 0, "output not moved")
        stage = Path((scr / "run_dir.txt").read_text().strip())
        check(stage.parent == run / "learn_runs" and not (stage / "mat").exists(), "staged copy left behind")
        seen["boom"] = True
        try:
            le.run_learn(TMP / "learning", mat, TMP / "learned" / "min_y", TMP / "learn_scratch_min2")
            check(False, "error swallowed")
        except OSError:
            pass
        stage2 = Path((TMP / "learn_scratch_min2" / "run_dir.txt").read_text().strip())
        check(not (stage2 / "mat").exists(), "staged copy left behind after an error")
    finally:
        le.meta.run_sandboxed, le.meta.scan_transcript = saved


def test_groups_pairing_rules():
    """decision 50 / review D50 F1, F4, N1, N3, N4: refusals, rerun of incomplete slots, G2/G3
    order balance."""
    for gs, reps, k, ok in ((["G2", "G4"], [100, 101], 2, False), (["G3"], [100, 101], 2, False),
                            (["G1", "G4"], [100, 101, 102], 2, True), (["G2", "G3"], [100, 101], 1, False),
                            (["G2", "G3"], [100, 102], 2, False), (["G2", "G3"], [100, 100, 101, 101], 2, False),
                            (["G1", "G2", "G3", "G4"], [100, 101], 2, True),
                            (["G2", "G3"], [100, 101, 102, 103], 2, True)):
        try:
            groups.check_groups(gs, reps, k)
            check(ok, f"accepted {gs} {reps} K={k}")
        except SystemExit:
            check(not ok, f"refused {gs} {reps} K={k}")
    cfgs = {g: Path(f"/c/{g}") for g in ("G1", "G2", "G3", "G4")}
    ids = [f"T{i}" for i in range(30)]
    jobs = groups.interleave(cfgs, {g: Path(f"/o/{g}") for g in cfgs}, ids, [100, 101])
    for rep in (100, 101):
        first = []
        for i in range(0, len(jobs), 4):
            blk = [j[0].name for j in jobs[i:i + 4]]
            if jobs[i][3] == rep:
                first.append(blk.index("G2") < blk.index("G3"))
        check(14 <= sum(first) <= 16, f"rep {rep}: G2 before G3 in {sum(first)}/30 slots")
    fc = {g: sum(1 for i in range(0, len(jobs), 4) if jobs[i][0].name == g) for g in cfgs}
    check(max(fc.values()) - min(fc.values()) <= 2, f"first position unbalanced: {fc}")
    # incomplete slots are rerun whole
    root = TMP / "slots"
    outs = {"G2": [root / "G2s0", root / "G2s1"], "G3": [root / "G3s0", root / "G3s1"]}
    for g, o in outs.items():
        for d in o:
            d.mkdir(parents=True, exist_ok=True)
    have = {("G2", "A", 100), ("G3", "A", 100), ("G2", "B", 101)}
    for g, t_, r in have:
        e = groups._pick(outs[g], r) / tasks.edir_name(t_, r)
        e.mkdir(parents=True)
        (e / "result.json").write_text("{}")
    reusable = lambda o, t_, r: (o / tasks.edir_name(t_, r) / "result.json").exists()  # noqa: E731
    reset = groups.reset_incomplete_slots(outs, ["A", "B"], [100, 101], reusable)
    check(reset == [["B", 101]], f"slots reset {reset}")
    check(not (outs["G2"][1] / tasks.edir_name("B", 101)).exists(), "the old half of B/101 kept")
    check((outs["G2"][0] / tasks.edir_name("A", 100) / "result.json").exists(), "a complete slot was reset")


def test_groups_leak_relearn():
    """HANDOFF decision 53: a learned pair with a verbatim human-proof line in either kind is
    discarded whole (moved kernel-private, logged by hash) and relearned, at most 3 pairs; a
    cached leaking pair is discarded too; 3 leaking pairs in a row stop the run."""
    run = setup_run()
    mats = {}
    for kind in ("raw", "min"):
        m = TMP / f"lmat_{kind}"
        (m / "T1").mkdir(parents=True, exist_ok=True)
        (m / "T1/proof.rs").write_text(f"proof {kind} (leak test)\n")  # own cache key
        mats[kind] = m
    state = TMP / "lstate"
    (state / "learning").mkdir(parents=True, exist_ok=True)
    (state / "learning/learn").write_text("#!/bin/sh\n")
    calls, mode = [], {"leak_raw_calls": 1}

    def fake_learn(learning, mat, out, scratch, timeout_s=7200):
        kind = "raw" if mat == mats["raw"] else "min"
        calls.append(kind)
        out.mkdir(parents=True, exist_ok=True)
        n_raw = calls.count("raw")
        leak = kind == "raw" and n_raw <= mode["leak_raw_calls"]
        (out / "SKILL.md").write_text(f"skill from {kind} #{len(calls)}{' LEAK' if leak else ''}\n")
        return {"void": [], "has_skill": True, "rc": 0}

    def fake_leak(d, allow_l=False):
        return [f"SKILL.md: L-human line #x"] if "LEAK" in (d / "SKILL.md").read_text() else []

    saved = (groups.le.run_learn, groups.materials.leak_check)
    groups.le.run_learn, groups.materials.leak_check = fake_learn, fake_leak
    try:
        r = groups.learned_for(state, mats, 0)
        root = run / "groups" / "learned"
        check(len(calls) == 4 and sorted(calls) == ["min", "min", "raw", "raw"], f"one relearned pair: {calls}")
        check("LEAK" not in (r["raw"][0] / "SKILL.md").read_text(), "leaking skill kept")
        check(r["raw"][1]["pair_id"] == r["min"][1]["pair_id"] and r["raw"][1]["leaked_pairs_discarded"] == 1,
              f"pair record {r['raw'][1]}")
        log = [json.loads(l) for l in (root / "leaked_s0.jsonl").read_text().splitlines()]
        check(len(log) == 1 and log[0]["kinds_leaking"] == ["raw"], f"leak log {log}")
        moved = list((run / "kernel_private" / "groups_leaked").glob("s0_*/*"))
        check(len([m for m in moved if m.is_dir()]) == 2, f"discarded pair not moved whole: {moved}")
        # a cached leaking pair (e.g. from before decision 53) is discarded, not reused
        (r["raw"][0] / "SKILL.md").write_text("cached LEAK\n")
        calls[:] = []
        mode["leak_raw_calls"] = 0
        r2 = groups.learned_for(state, mats, 0)
        check(sorted(calls) == ["min", "raw"] and "LEAK" not in (r2["raw"][0] / "SKILL.md").read_text(),
              f"cached leak reused: {calls}")
        # 3 leaking pairs in a row: stop
        calls[:] = []
        mode["leak_raw_calls"] = 99
        try:
            groups.learned_for(state, mats, 1)
            check(False, "3 leaking pairs accepted")
        except RuntimeError:
            pass
        check(calls.count("raw") == 3, f"tries {calls}")
    finally:
        groups.le.run_learn, groups.materials.leak_check = saved


def test_material_rule():
    """HANDOFF decision 52: min materials = accepted, cheaper AND shorter than the human proof;
    the rule names the dirs; check() refuses dirs whose tasks differ from the rule's."""
    from kernel import materials as m
    pt = {"short": {"accepted": True, "improved": True, "ratio_vs_human": 0.6, "size_ratio_vs_human": 0.97},
          "long": {"accepted": True, "improved": True, "ratio_vs_human": 0.3, "size_ratio_vs_human": 1.03},
          "same_size": {"accepted": True, "improved": True, "ratio_vs_human": 0.3, "size_ratio_vs_human": 1.0},
          "costlier": {"accepted": True, "improved": False, "ratio_vs_human": 1.01, "size_ratio_vs_human": 0.9},
          "rejected": {"accepted": False, "improved": False, "ratio_vs_human": 1.0, "size_ratio_vs_human": 0.5},
          "no_size": {"accepted": True, "improved": True, "ratio_vs_human": 0.5}}
    check(m.selected(pt) == ["short"], f"rule selects {m.selected(pt)}")
    mind, rawd = m.dirs(TMP / "rule_run", "pk")
    check(mind.name == f"min_pk__{m.RULE}" and rawd.name == f"raw_pk__{m.RULE}", "rule not in the dir names")
    for d in (mind, rawd):
        (d / "short").mkdir(parents=True, exist_ok=True)
    check(m.check(mind, rawd, pt) == ["short"], "check")
    (mind / "long").mkdir()
    try:
        m.check(mind, rawd, pt)
        check(False, "check accepted a task outside the rule")
    except ValueError:
        pass


def test_groups_main_two_samples():
    """review D50 F6: groups.main end to end with K=2 learning samples (everything that would
    spend money or call claude stubbed): configs and out dirs per sample, reps per sample, the
    jobs, the pooled and per-sample comparisons, post-hoc dirs per rep."""
    run = setup_run()
    for kind in ("min", "raw"):
        for tk in ("A", "B", "C"):
            d = run / "materials" / f"{kind}_ph__{groups.materials.RULE}" / tk
            d.mkdir(parents=True, exist_ok=True)
            (d / "proof.rs").write_text(f"{kind} {tk}\n")
    ok = {"accepted": True, "improved": True, "ratio_vs_human": 0.5, "size_ratio_vs_human": 0.9}
    (run / "superopt/eval_ph").mkdir(parents=True, exist_ok=True)
    (run / "superopt/eval_ph/summary.json").write_text(json.dumps(
        {"pruner": "ph", "per_task": {"A": ok, "B": ok, "C": ok, "D": dict(ok, size_ratio_vs_human=1.2)}}))
    state = TMP / "mstate"
    (state / "learning").mkdir(parents=True, exist_ok=True)
    (state / "learning/learn").write_text("#!/bin/sh\n")
    n = [0]

    def fake_learn(learning, mat, out, scratch, timeout_s=7200):
        n[0] += 1
        out.mkdir(parents=True, exist_ok=True)
        (out / "SKILL.md").write_text(f"skill {mat.name} {n[0]}\n")
        return {"void": [], "rc": 0}

    def fake_compose(state_, ld, dest, pipeline_from=None):
        dest.mkdir(parents=True, exist_ok=True)
        (dest / "SKILL.md").write_text((ld / "SKILL.md").read_text() if ld else "none\n")
        return dest

    prepared, jobs_seen, ph_calls = [], [], []

    def fake_run_jobs(jobs, log_dir, **kw):
        jobs_seen.extend(jobs)
        done, items = {}, []
        for cfg, out, tk, r in jobs:
            g = out.name.split("_")[0]
            res = {"task_id": tk, "repeat": r, "solved": g == "G3" or (g == "G2" and tk == "A"),
                   "proxy_usage": {"input_tokens": 100}, "actor_wall": 1.0, "final_rlimit": 1.0}
            done[(str(out), tk, r)] = res
            items.append(res)
        return batch.Results(items, [], None, done)

    saved = (groups.se.pruner_key, groups.le.run_learn, groups.le.compose, groups.le.config_dir, groups.batch.prepare_out,
             groups.batch.run_jobs, groups.ep.kernel_hash, groups.post_hoc, sys.argv)
    groups.se.pruner_key = lambda p_, v_: "ph"
    groups.le.run_learn = fake_learn
    groups.le.compose = fake_compose
    groups.le.config_dir = lambda d: Path(f"/cfg/{d.name}")
    groups.batch.prepare_out = lambda c, ids, reps, o, **kw: prepared.append((c.name, o.name, list(reps)))
    groups.batch.run_jobs = fake_run_jobs
    groups.ep.kernel_hash = lambda: "kh"
    groups.post_hoc = lambda res, epd, pr, v, root: (ph_calls.append((sorted(epd), root.name)),
                                                    {"per_episode": {}, "n": 0})[1]
    sys.argv = ["groups", "--state", str(state), "--tag", "m2", "--groups", "G2,G3,G4", "--cap-usd", "10",
                "--tasks", "A,B,C", "--reps", "100", "101"]
    try:
        groups.main()
    finally:
        (groups.se.pruner_key, groups.le.run_learn, groups.le.compose, groups.le.config_dir, groups.batch.prepare_out,
         groups.batch.run_jobs, groups.ep.kernel_hash, groups.post_hoc, sys.argv) = saved
    s = json.loads((run / "groups/m2/summary_deepseek-v4-pro.json").read_text())
    check(s["configs"]["G2"] == ["/cfg/composed_G2_s0", "/cfg/composed_G2_s1"] and isinstance(s["configs"]["G4"], str),
          f"configs {s['configs']}")
    check(("composed_G3_s0", "G3_composed_G3_s0", [100]) in prepared and
          ("composed_G3_s1", "G3_composed_G3_s1", [101]) in prepared, f"prepare_out {prepared}")
    by = {(j[1].name, j[2], j[3]) for j in jobs_seen}
    check(("G2_composed_G2_s0", "A", 100) in by and ("G2_composed_G2_s1", "A", 101) in by
          and not any(o.endswith("_s1") and r == 100 for o, _, r in by), "a rep ran with the wrong sample")
    check(len(jobs_seen) == 3 * 2 * 3, f"jobs {len(jobs_seen)}")
    c = s["G3_vs_G2"]
    check(c["pairs"] == 6 and c["wins"] == 4 and "refused" not in c, f"pooled G3 vs G2 {c}")
    check(s["G3_vs_G2_samples"]["delta_solved"] == [2, 2] and s["G3_vs_G2_samples"]["same_sign_delta_solved"],
          f"per sample {s['G3_vs_G2_samples']}")
    check(len(s["learned"]["G2"]) == 2 and s["learned"]["G2"][0]["pair_id"] == s["learned"]["G3"][0]["pair_id"]
          and s["learned"]["G2"][0]["pair_id"] != s["learned"]["G2"][1]["pair_id"], "pair ids")
    check(n[0] == 4, f"learn runs {n[0]}")
    check(sorted(ph_calls) == [([100, 101], "G2"), ([100, 101], "G3"), ([100, 101], "G4")], f"post-hoc {ph_calls}")
    check(s["rep_sample"] == {"100": 0, "101": 1} and s["slots_rerun_whole"] == [], "rep/sample map")


def main() -> int:
    tests = [v for k, v in globals().items() if k.startswith("test_") and callable(v)]
    fails = 0
    for t in tests:
        t0 = time.time()
        try:
            t()
            print(f"PASS {t.__name__} ({time.time() - t0:.1f}s)", flush=True)
        except Exception:
            fails += 1
            print(f"FAIL {t.__name__}\n{traceback.format_exc()}", flush=True)
    print(f"{len(tests) - fails}/{len(tests)} passed")
    if not fails:
        shutil.rmtree(TMP, ignore_errors=True)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
