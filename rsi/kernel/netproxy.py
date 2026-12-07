"""Network for the Claude sandboxes (meta-agent, learning procedure): allowlist only.

R3 review (2026-12-07): the meta-agent and the learning procedure had full network
access, and the benchmark (including the held-out human proofs) is public. Their
sandboxes now run with --unshare-net. The only way out is an HTTPS CONNECT proxy
in the kernel process that listens on a unix socket bound into the sandbox and
tunnels only to the Claude API hosts. Inside the sandbox `fwd.py` relays
127.0.0.1:PORT to that socket, so the claude CLI works with HTTPS_PROXY.
Server-side tools (WebSearch/WebFetch) are denied by managed settings (meta.py).

  with AllowProxy(sock_path) as px: ...    # px.log: one line per CONNECT
"""
from __future__ import annotations

import json
import os
import select
import socket
import threading
import time
from pathlib import Path

# R4 F6: claude.ai and mcp-proxy (account connectors) removed; the CLI with
# CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC only used api.anthropic.com in round 1. The console /
# platform hosts stay for OAuth token refresh.
ALLOW = {("api.anthropic.com", 443), ("console.anthropic.com", 443), ("platform.claude.com", 443)}


def _pipe(a: socket.socket, b: socket.socket) -> None:
    socks = [a, b]
    try:
        while True:
            r, _, x = select.select(socks, [], socks, 600)
            if x or not r:
                return
            for s in r:
                data = s.recv(65536)
                if not data:
                    return
                (b if s is a else a).sendall(data)
    except OSError:
        return
    finally:
        for s in socks:
            try:
                s.close()
            except OSError:
                pass


class AllowProxy:
    def __init__(self, sock_path: Path, log: Path | None = None):
        self.path, self.log = Path(sock_path), log
        self.srv: socket.socket | None = None
        self.denied: list[str] = []

    def _note(self, rec: dict) -> None:
        if self.log:
            with self.log.open("a") as f:
                f.write(json.dumps({"t": round(time.time(), 1), **rec}) + "\n")

    def _handle(self, c: socket.socket) -> None:
        try:
            c.settimeout(30)
            head = b""
            while b"\r\n\r\n" not in head and len(head) < 16384:
                d = c.recv(4096)
                if not d:
                    c.close()
                    return
                head += d
            line = head.split(b"\r\n", 1)[0].decode("latin-1")
            parts = line.split()
            ok = len(parts) == 3 and parts[0] == "CONNECT"
            host, port = "", 0
            if ok:
                host, _, p = parts[1].rpartition(":")
                ok = p.isdigit() and (host.lower(), int(p)) in ALLOW
                port = int(p) if p.isdigit() else 0
            self._note({"connect": parts[1] if len(parts) > 1 else line[:100], "allowed": ok})
            if not ok:
                self.denied.append(line[:200])
                c.sendall(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
                c.close()
                return
            u = socket.create_connection((host, port), timeout=30)
            c.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
            rest = head.split(b"\r\n\r\n", 1)[1]
            if rest:
                u.sendall(rest)
            c.settimeout(None)
            u.settimeout(None)
            _pipe(c, u)
        except OSError:
            try:
                c.close()
            except OSError:
                pass

    def _serve(self) -> None:
        while True:
            try:
                c, _ = self.srv.accept()
            except OSError:
                return
            threading.Thread(target=self._handle, args=(c,), daemon=True).start()

    def __enter__(self) -> "AllowProxy":
        if self.path.exists() or self.path.is_symlink():
            self.path.unlink()
        self.srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.srv.bind(str(self.path))
        os.chmod(self.path, 0o600)
        self.srv.listen(64)
        threading.Thread(target=self._serve, daemon=True).start()
        return self

    def __exit__(self, *a) -> None:
        try:
            self.srv.close()
        finally:
            try:
                self.path.unlink()
            except OSError:
                pass
