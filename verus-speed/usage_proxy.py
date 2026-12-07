#!/usr/bin/env python3
"""Authenticating pass-through proxy that holds the DeepSeek key and records token usage.

Codex reports usage only in `turn.completed`, which never comes when the episode hits its
budget, so the proxy counts every response. It is also the only holder of the API key:

- the key is read from --key-file (a `DEEPSEEK_API_KEY=...` line); it never enters an
  environment (neither this process's nor the kernel's nor the sandbox's);
- clients must send `Authorization: Bearer <TOKEN>`, TOKEN = $<--token-env> (a random
  per-batch token; the sandbox gets it as its DEEPSEEK_API_KEY). Anything else: 403;
- only allowlisted `METHOD /path` pairs are forwarded (default: `POST /v1/responses`, the only
  request Codex 0.172.0 makes with wire_api="responses": probe 2026-12-07 against a local
  fake upstream), optionally only for one model (--model, checked in the JSON body);
- every rejection is logged (R3: the meta/learn sandboxes share the host network and could
  reach 127.0.0.1; so could other users of the machine).

Point the provider base_url at http://127.0.0.1:PORT/e/<TAG>/v1. LOG gets JSON lines:
  {"tag", "t", "t0", "usage"}   one per response with usage; usage in the Responses shape
      (input_tokens, input_tokens_details.cached_tokens, output_tokens,
      output_tokens_details.reasoning_tokens, "format": "responses" | "chat"). Read from the
      Responses API (SSE response.completed / incomplete / failed, or a JSON body) and from
      Chat Completions (JSON body, or the SSE chunk that carries usage). If the client goes
      away mid-stream (episode killed at its budget) the upstream response is still read to
      the end, so its usage (billed anyway) is recorded.
  {"kind": "start", "id", "tag", "t"} when a forwarded request begins, and
  {"kind": "request", "id", "tag", "t", "t0", "method", "path", "status", "error",
   "client_gone", "usage_records"} when it ends (status: upstream HTTP status; null with
   "error" on connection errors);
  {"kind": "rejected", "t", "tag", "method", "path", "reason"} for every 403.
Nothing else (no headers, no prompt, no key, no token) is logged.

  VSL_PROXY_TOKEN=... python3 verus-speed/usage_proxy.py --port 18555 --log RUN/usage.jsonl \
      --key-file deepseek.env --token-env VSL_PROXY_TOKEN [--upstream https://api.deepseek.com] \
      [--allow 'POST /v1/responses' ...] [--model deepseek-v4-pro]
"""
from __future__ import annotations

import argparse
import hmac
import http.client
import itertools
import json
import os
import re
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers",
       "transfer-encoding", "upgrade", "host", "content-length", "accept-encoding"}
DEFAULT_ALLOW = ("POST /v1/responses",)
TAG_RE = re.compile(r"^[A-Za-z0-9_.\-]{1,300}$")
MAX_BODY = 64 * 1024 * 1024


def read_key(path: str, var: str = "DEEPSEEK_API_KEY") -> str:
    """The key from an env-style file (`[export ]VAR=value`, optional quotes)."""
    with open(path) as f:
        for line in f:
            line = line.strip()
            if line.startswith("export "):
                line = line[7:].lstrip()
            if line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip() == var:
                v = v.strip().strip('"').strip("'")
                if v:
                    return v
    raise SystemExit(f"{var} not found in the key file")


def _int(x) -> int:
    try:
        return int(x or 0)
    except (TypeError, ValueError):
        return 0


def normalize(u: dict) -> dict:
    """Usage in the Responses shape. Chat Completions: prompt_tokens / completion_tokens,
    cache hits as prompt_cache_hit_tokens (DeepSeek) or prompt_tokens_details.cached_tokens."""
    if "input_tokens" in u or "output_tokens" in u:
        return {**u, "format": "responses"}
    inp, out = _int(u.get("prompt_tokens")), _int(u.get("completion_tokens"))
    cached = u.get("prompt_cache_hit_tokens")
    if cached is None:
        cached = (u.get("prompt_tokens_details") or {}).get("cached_tokens")
    reas = (u.get("completion_tokens_details") or {}).get("reasoning_tokens")
    return {"input_tokens": inp, "input_tokens_details": {"cached_tokens": _int(cached)}, "output_tokens": out,
            "output_tokens_details": {"reasoning_tokens": _int(reas)}, "total_tokens": inp + out, "format": "chat"}


def usage_of(obj) -> dict | None:
    """The usage object of one parsed JSON body or SSE data payload, if it carries one."""
    if not isinstance(obj, dict):
        return None
    if obj.get("type") in ("response.completed", "response.incomplete", "response.failed") \
            and isinstance(obj.get("response"), dict):
        u = obj["response"].get("usage")
        return u if isinstance(u, dict) and u else None
    u = obj.get("usage")
    if isinstance(u, dict) and u and obj.get("object") in ("response", "chat.completion", "chat.completion.chunk"):
        return u
    return None


def make_handler(upstream: str, log_path: str, lock: threading.Lock, key: str, token: str,
                 allow: set[tuple[str, str]], model: str | None = None):
    up = urllib.parse.urlparse(upstream)
    ids = itertools.count(1)
    want = f"Bearer {token}".encode()

    def write(rec: dict) -> None:
        with lock, open(log_path, "a") as fh:
            fh.write(json.dumps(rec) + "\n")

    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"

        def log_message(self, *a):  # keep stderr quiet
            pass

        def finish(self):
            try:
                super().finish()
            except OSError:  # client already gone
                pass

        def _reject(self, reason: str, tag: str | None, path: str) -> None:
            write({"kind": "rejected", "t": time.time(), "tag": (tag or "")[:300], "method": self.command[:16],
                   "path": path[:300], "reason": reason})
            try:
                self.send_error(403, reason)
            except OSError:
                pass

        def _do(self):
            parts = self.path.split("/", 3)  # ['', 'e', TAG, rest]
            tag = parts[2] if len(parts) == 4 and parts[1] == "e" else None
            split = urllib.parse.urlsplit("/" + parts[3] if tag is not None else self.path)
            got = (self.headers.get("Authorization") or "").encode()
            if not hmac.compare_digest(got, want):
                return self._reject("token", tag, split.path)
            if tag is None or not TAG_RE.match(tag):
                return self._reject("tag", tag, split.path)
            if (self.command, split.path) not in allow or split.query or split.fragment:
                return self._reject("path", tag, split.path)
            if (self.headers.get("transfer-encoding") or "").lower() not in ("", "identity"):
                return self._reject("transfer-encoding", tag, split.path)
            n = _int(self.headers.get("content-length"))
            if n > MAX_BODY:
                return self._reject("body too large", tag, split.path)
            body = self.rfile.read(n) if n else None
            if model is not None:
                try:
                    m = json.loads(body or b"null").get("model")
                except (ValueError, AttributeError):
                    m = None
                if m != model or (self.headers.get("content-encoding") or "identity") != "identity":
                    return self._reject("model", tag, split.path)
            rid = next(ids)
            t_req = time.time()
            write({"kind": "start", "id": rid, "tag": tag, "t": t_req})
            hdrs = {k: v for k, v in self.headers.items() if k.lower() not in HOP and k.lower() != "authorization"}
            hdrs["Authorization"] = f"Bearer {key}"
            conn_cls = http.client.HTTPConnection if up.scheme == "http" else http.client.HTTPSConnection
            conn = conn_cls(up.hostname, up.port or (80 if up.scheme == "http" else 443), timeout=900)
            st = {"status": None, "error": None, "client_gone": False, "usage_records": 0}

            def scan(obj) -> None:
                u = usage_of(obj)
                if u is not None:
                    write({"tag": tag, "t": time.time(), "t0": t_req, "usage": normalize(u)})
                    st["usage_records"] += 1

            def to_client(chunk: bytes) -> None:
                if st["client_gone"]:
                    return
                try:
                    self.wfile.write(chunk)
                    self.wfile.flush()
                except OSError:  # client killed (episode budget): keep reading upstream for the usage
                    st["client_gone"] = True

            try:
                conn.request(self.command, up.path.rstrip("/") + split.path, body=body, headers=hdrs)
                r = conn.getresponse()
                st["status"] = r.status
                try:
                    self.send_response(r.status, r.reason)
                    for k, v in r.getheaders():
                        if k.lower() not in HOP:
                            self.send_header(k, v)
                    self.send_header("Connection", "close")
                    self.end_headers()
                except OSError:
                    st["client_gone"] = True
                sse = "text/event-stream" in (r.getheader("content-type") or "")
                buf, whole, size = b"", [], 0
                while True:
                    chunk = r.read1(65536) if hasattr(r, "read1") else r.read(65536)
                    if not chunk:
                        break
                    to_client(chunk)
                    if sse:
                        buf += chunk
                        while b"\n" in buf:
                            line, buf = buf.split(b"\n", 1)
                            if line.startswith(b"data:"):
                                try:
                                    scan(json.loads(line[5:].strip() or b"null"))
                                except ValueError:
                                    pass
                    elif size < MAX_BODY:
                        whole.append(chunk)
                        size += len(chunk)
                if sse and buf.startswith(b"data:"):
                    try:
                        scan(json.loads(buf[5:].strip() or b"null"))
                    except ValueError:
                        pass
                if not sse and whole:
                    try:
                        scan(json.loads(b"".join(whole)))
                    except ValueError:
                        pass
            except Exception as e:  # upstream failure: 502 if the headers were not sent yet
                st["error"] = f"{type(e).__name__}: {str(e)[:200]}"
                if st["status"] is None:
                    try:
                        self.send_error(502, st["error"])
                    except OSError:
                        st["client_gone"] = True
            finally:
                conn.close()
                write({"kind": "request", "id": rid, "tag": tag, "t": time.time(), "t0": t_req,
                       "method": self.command, "path": split.path, **st})

        do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = do_HEAD = do_OPTIONS = _do

    return H


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=18555)
    ap.add_argument("--log", required=True)
    ap.add_argument("--upstream", default="https://api.deepseek.com")
    ap.add_argument("--key-file", required=True, help="env-style file with a DEEPSEEK_API_KEY=... line")
    ap.add_argument("--token-env", required=True, help="env var holding the client token (Bearer)")
    ap.add_argument("--allow", action="append", help=f"'METHOD /path' to forward (repeatable); default {DEFAULT_ALLOW}")
    ap.add_argument("--model", help="forward only requests whose JSON body has this model")
    a = ap.parse_args()
    token = os.environ.get(a.token_env, "")
    if len(token) < 16:
        sys.exit(f"--token-env {a.token_env}: missing or shorter than 16 characters")
    allow = {tuple(x.split(None, 1)) for x in (a.allow or DEFAULT_ALLOW)}
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), make_handler(a.upstream, a.log, threading.Lock(),
                                                                  read_key(a.key_file), token, allow, a.model))
    srv.daemon_threads = True
    print("listening", srv.server_address[1], flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
