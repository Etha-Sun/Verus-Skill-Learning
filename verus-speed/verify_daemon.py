#!/usr/bin/env python3
"""Per-episode resident verifier daemon for sandboxed agents.

Runs outside the agent sandbox and serves requests dropped as files into a
directory of the agent's workspace (sockets are blocked by the Codex sandbox). Each request {"cwd": DIR, "file": NAME} is verified by
one resident `rust_verify --internal-serve` process (vstd import cache, plus
whatever opt-in flags the experimental build gets via --env), and the reply is
the same text the agent's normal `run_verus.sh` would print, plus the rc.
The result is advisory for the agent; the episode's final verdict is always a
fresh normal Verus run on the host.

2026-12-07 fixes: warnings are kept by default (dropping them hid the Verus
note about `==>` in `assert forall`); a request is cancelled when its client
goes away (Ctrl-C / kill: the client writes RID.cancel, and it refreshes
RID.alive while waiting, so a SIGKILLed client is detected within ~3 s);
`--tmp-map DIR` maps /tmp/... paths of a sandboxed agent to the host directory
bound as its /tmp.

  python3 verify_daemon.py --rpc-dir WS/.verus_rpc --rust-verify PATH [--env K=V ...]
Client (stdlib only, used by tools/run_verus.sh):
  python3 -I client.py WS/.verus_rpc candidate.rs
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from serve_bench import Z3  # noqa: E402
from verus_serve import Pool  # noqa: E402

def drop_warning_blocks(text: str) -> str:
    """Remove rustc/Verus warning diagnostics: a block starts at a line
    `warning...` and runs until the next line starting with a letter."""
    out, skip = [], False
    for ln in text.splitlines(keepends=True):
        if ln[:1].isalpha():
            skip = ln.startswith("warning")
        if not skip:
            out.append(ln)
    return "".join(out)

CLIENT = r'''
import json, os, sys, time, uuid
rpc = sys.argv[1]
f = sys.argv[2] if len(sys.argv) > 2 else "candidate.rs"
import signal
rid = uuid.uuid4().hex
alive = os.path.join(rpc, rid + ".alive")
def _cancel(*_):
    open(os.path.join(rpc, rid + ".cancel"), "w").close()
    sys.exit(130)
for _s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
    signal.signal(_s, _cancel)
open(alive, "w").close()
tmp = os.path.join(rpc, rid + ".tmp")
with open(tmp, "w") as fh:
    json.dump({"cwd": os.getcwd(), "file": f}, fh)
os.rename(tmp, os.path.join(rpc, rid + ".req"))
resp = os.path.join(rpc, rid + ".resp")
t0 = last = time.time()
while not os.path.exists(resp):
    if time.time() - t0 > 900:
        sys.stdout.write("verifier daemon did not answer\n"); _cancel()
    if time.time() - last > 0.5:
        os.utime(alive, None); last = time.time()
    time.sleep(0.005)
r = json.load(open(resp)); os.unlink(resp)
try:
    os.unlink(alive)
except OSError:
    pass
sys.stdout.write(r["output"]); sys.exit(r["rc"])
'''


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rpc-dir", required=True, help="directory the client drops requests into")
    ap.add_argument("--rust-verify", required=True)
    ap.add_argument("--env", nargs="*", default=[])
    ap.add_argument("--toolchain", default="1.88.0")
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--drop-warnings", action="store_true",
                    help="old behaviour (hid Verus notes from the agent); not used since 2026-12-07")
    ap.add_argument("--tmp-map", help="host dir bound as the sandboxed agent's /tmp")
    a = ap.parse_args()
    env = {"VERUS_Z3_PATH": str(Z3), **dict(e.split("=", 1) for e in a.env)}
    pool = Pool(["rustup", "run", a.toolchain, a.rust_verify], size=1, env=env)
    rpc = Path(a.rpc_dir)
    rpc.mkdir(parents=True, exist_ok=True)
    print("listening", flush=True)

    def host_path(p: str) -> str:
        if a.tmp_map and (p == "/tmp" or p.startswith("/tmp/")):
            return a.tmp_map + p[4:]
        return p

    def handle(req_path: Path) -> None:
        req = json.loads(req_path.read_text())
        req_path.unlink()
        rid = req_path.stem
        cancel_f, alive_f = rpc / (rid + ".cancel"), rpc / (rid + ".alive")

        def cancelled() -> bool:
            if cancel_f.exists():
                return True
            try:
                return time.time() - alive_f.stat().st_mtime > 3.0
            except FileNotFoundError:
                return True

        cwd = host_path(req["cwd"])
        f = req.get("file", "candidate.rs")
        if f.startswith("/"):
            f = host_path(f)
        x = pool.run(cwd, [f, "--multiple-errors", "8"], a.timeout, cancelled)
        for g in (cancel_f, alive_f):
            g.unlink(missing_ok=True)
        if x.get("cancelled"):
            print(f"cancelled {rid}", flush=True)
            return
        out = x.get("stdout", "") + x.get("stderr", "")
        if a.drop_warnings:
            # same filter as solve_agent.run_verus: warning blocks are most of the
            # output (deprecation notes) and carry no proof information
            out = drop_warning_blocks(out)
            out = re.sub(r"(?m)^error: aborting due to.*\n?", "", out)
        if x.get("timed_out"):
            out += "\nVerus timed out.\n"
        rc = x["rc"] if x.get("rc") is not None else 1
        tmp = req_path.with_suffix(".rtmp")
        tmp.write_text(json.dumps({"output": out, "rc": rc}))
        tmp.rename(req_path.with_suffix(".resp"))

    try:
        while True:
            reqs = sorted(rpc.glob("*.req"), key=lambda p: p.stat().st_mtime)
            if not reqs:
                time.sleep(0.005)
                continue
            handle(reqs[0])  # one at a time: the agent runs one verifier call at a time
    finally:
        pool.close()


if __name__ == "__main__":
    main()
