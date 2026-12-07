#!/usr/bin/env python3
"""Pass-through HTTP proxy that records LLM token usage per episode.

Codex reports usage only in `turn.completed`, which never comes when the
episode hits its budget, so timed-out episodes had no token counts. Point the
provider base_url at http://127.0.0.1:PORT/e/<TAG>/v1: the request is forwarded
unchanged to UPSTREAM/v1/..., the response is streamed back unchanged, and the
`usage` object of every completed response (SSE `response.completed` / `incomplete` /
`failed`, or a JSON body) is appended to LOG as {"tag", "t", "t0", "usage"} (t0 = request start). Nothing else (no headers, no
prompt, no key) is logged.

  python3 verus-speed/usage_proxy.py --port 18555 --log RUN/usage.jsonl [--upstream https://api.deepseek.com]
"""
from __future__ import annotations

import argparse
import http.client
import json
import os
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers",
       "transfer-encoding", "upgrade", "host", "content-length", "accept-encoding"}


def make_handler(upstream: str, log_path: str, lock: threading.Lock, auth_env: str | None = None):
    up = urllib.parse.urlparse(upstream)

    def record(tag: str, usage: dict, t0: float | None = None) -> None:
        with lock, open(log_path, "a") as fh:
            fh.write(json.dumps({"tag": tag, "t": time.time(), "t0": t0, "usage": usage}) + "\n")

    def scan(tag: str, obj, t0: float | None = None) -> None:
        if not isinstance(obj, dict):
            return
        if obj.get("type") in ("response.completed", "response.incomplete", "response.failed") \
                and isinstance(obj.get("response"), dict):
            u = obj["response"].get("usage")
            if u:
                record(tag, u, t0)
        elif "usage" in obj and isinstance(obj["usage"], dict) and obj.get("object") in ("response", "chat.completion"):
            record(tag, obj["usage"], t0)

    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"

        def log_message(self, *a):  # keep stderr quiet
            pass

        def _do(self):
            parts = self.path.split("/", 3)  # ['', 'e', TAG, rest]
            if len(parts) < 4 or parts[1] != "e":
                self.send_error(404)
                return
            tag, rest = parts[2], "/" + parts[3]
            t_req = time.time()
            n = int(self.headers.get("content-length") or 0)
            body = self.rfile.read(n) if n else None
            hdrs = {k: v for k, v in self.headers.items() if k.lower() not in HOP}
            if auth_env:  # the client holds a dummy key; the real one never enters its environment
                hdrs = {k: v for k, v in hdrs.items() if k.lower() != "authorization"}
                hdrs["Authorization"] = f"Bearer {os.environ[auth_env]}"
            conn = http.client.HTTPSConnection(up.hostname, up.port or 443, timeout=900)
            try:
                conn.request(self.command, (up.path.rstrip("/") + rest), body=body, headers=hdrs)
                r = conn.getresponse()
                self.send_response(r.status, r.reason)
                for k, v in r.getheaders():
                    if k.lower() not in HOP:
                        self.send_header(k, v)
                self.send_header("Connection", "close")
                self.end_headers()
                sse = "text/event-stream" in (r.getheader("content-type") or "")
                buf = b""
                whole = []
                while True:
                    chunk = r.read1(65536) if hasattr(r, "read1") else r.read(65536)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    self.wfile.flush()
                    if sse:
                        buf += chunk
                        while b"\n" in buf:
                            line, buf = buf.split(b"\n", 1)
                            if line.startswith(b"data:"):
                                try:
                                    scan(tag, json.loads(line[5:].strip() or b"null"), t_req)
                                except ValueError:
                                    pass
                    else:
                        whole.append(chunk)
                if sse and buf.startswith(b"data:"):
                    try:
                        scan(tag, json.loads(buf[5:].strip() or b"null"), t_req)
                    except ValueError:
                        pass
                if not sse and whole:
                    try:
                        scan(tag, json.loads(b"".join(whole)), t_req)
                    except ValueError:
                        pass
            except Exception as e:  # upstream failure: report as 502 if headers not sent yet
                try:
                    self.send_error(502, str(e)[:200])
                except Exception:
                    pass
            finally:
                conn.close()

        do_GET = do_POST = _do

    return H


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=18555)
    ap.add_argument("--log", required=True)
    ap.add_argument("--upstream", default="https://api.deepseek.com")
    ap.add_argument("--inject-auth-env", help="replace the client's Authorization with Bearer $NAME")
    a = ap.parse_args()
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), make_handler(a.upstream, a.log, threading.Lock(),
                                                                  a.inject_auth_env))
    srv.daemon_threads = True
    print("listening", a.port, flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
