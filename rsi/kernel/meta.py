"""Invoke the meta-agent (Claude Opus via the claude CLI, subscription quota).

The call runs in a bwrap sandbox: the host is read-only, every home and data
root is hidden; visible are the toolchains, the claude CLI, a kernel-made
~/.claude with only the OAuth credentials from the host, the state worktree
(read-write), the round scratch dir (read-write) and the read-only data views
listed in `ro`. No network except an allowlist proxy to the Claude API; web
tools are denied by managed settings; every try's transcript (stream-json) is
kept and scanned for network access and forbidden paths (`scan_transcript`).
One claude process runs at a time (RUN/meta.lock); every call is logged to
RUN/meta_calls.jsonl (tries, wall time, usage).

Rate limits / transient failures: exponential backoff (5 min doubling, up to
2 h between tries, 30 tries) without losing the round.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import time
from pathlib import Path

from . import paths
from . import sandbox as sbx

CLAUDE_HOME = Path(os.environ.get("VSL_CLAUDE_HOME", str(Path("/home") / os.environ.get("USER", ""))))
MODEL = "claude-opus-5-5"
EFFORT = "xhigh"
NET_PAT = re.compile(r"\b(curl|wget|git\s+clone|git\s+fetch|pip\s+(download|install)|npm\s+install|http[s]?://|"
                     r"nc\s|ssh\s|scp\s)", re.I)
FORBIDDEN_PAT = re.compile(r"(VeruSAGE-Bench/source-projects|human-gt|heldout|held-out|e2e_heavy_test|verus-skill-private"
                           r"|deepseek\.env|\.credentials\.json|split_tasks\.csv)", re.I)


def project_slug(p: Path) -> str:
    return re.sub(r"[^A-Za-z0-9]", "-", str(p))


# R3 review (2026-12-07): the earlier sandbox bound the real ~/.claude read-write (the
# meta-agent could plant hooks / CLAUDE.md that run in the user's own sessions), had full
# network, and took bind sources from the writable scratch dir (symlinks planted there were
# followed on the next try). Now: a fresh per-try ~/.claude made by the kernel with only the
# OAuth credentials file bound from the host, managed settings that deny the web tools (also
# for nested `claude -p`), --unshare-net with an allowlist CONNECT proxy (netproxy.py), bind
# sources only in a kernel dir the sandbox cannot see, a whitelisted environment, and one
# claude process at a time (resource rule: shared quota with the study's own session).
MANAGED = {"permissions": {"deny": ["WebSearch", "WebFetch"]},
           "env": {"CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1", "DISABLE_AUTOUPDATER": "1"}}
PROXY_PORT = 18089
FWD = Path(__file__).resolve().parent / "fwd.py"
CALL_LOG = paths.RUN / "meta_calls.jsonl"
LOCK = paths.RUN / "meta.lock"


def kernel_dir(scratch: Path) -> Path:
    """Bind sources for a sandbox around `scratch`; never bound itself."""
    kd = scratch.parent / (scratch.name + ".kernel")
    kd.mkdir(parents=True, exist_ok=True)
    return kd


def fresh_home(kd: Path) -> Path:
    import shutil
    h = kd / "claude_home"
    if h.exists() or h.is_symlink():
        shutil.rmtree(h) if h.is_dir() and not h.is_symlink() else h.unlink()
    h.mkdir()
    (h / ".claude").mkdir()
    (h / ".claude/settings.json").write_text(json.dumps(MANAGED))
    cj = CLAUDE_HOME / ".claude.json"
    d = json.loads(cj.read_text()) if cj.exists() else {}
    keep = {k: d[k] for k in ("oauthAccount", "userID", "hasCompletedOnboarding", "lastOnboardingVersion",
                              "firstStartTime", "installMethod") if k in d}
    (h / ".claude.json").write_text(json.dumps(keep))
    (kd / "managed-settings.json").write_text(json.dumps(MANAGED))
    return h


def sandbox(state: Path, scratch: Path, ro: list[Path]) -> list[str]:
    """bwrap prefix for a Claude process with `state` and `scratch` writable. Call once per
    try (it rebuilds the kernel-side bind sources)."""
    ch = CLAUDE_HOME
    scratch.mkdir(parents=True, exist_ok=True)
    kd = kernel_dir(scratch)
    h = fresh_home(kd)
    out = sbx.base(net=False) + ["--tmpfs", "/tmp", "--overlay-src", "/etc", "--tmp-overlay", "/etc",
                                 "--ro-bind", str(kd / "managed-settings.json"),
                                 "/etc/claude-code/managed-settings.json"]
    # a kernel-made ~/.claude; only the OAuth credentials come from the host (rewritten in
    # place on token refresh)
    out += ["--bind", str(h / ".claude"), str(ch / ".claude"), "--bind", str(h / ".claude.json"),
            str(ch / ".claude.json")]
    if (ch / ".claude/.credentials.json").is_file():
        out += ["--bind", str(ch / ".claude/.credentials.json"), str(ch / ".claude/.credentials.json")]
    out += ["--bind", (kd / "proxy_sock_path").read_text(), "/tmp/.claude_proxy.sock"]
    out += sbx.ro(ch / ".local", ch / "software/claude-code", paths.NODE.resolve(), paths.CACHE / "rustup",
                  paths.CACHE / "cargo", paths.TOOLCHAIN, paths.CACHE / "build", FWD, *ro)
    out += sbx.rw(state, scratch) + ["--chdir", str(state), "--",
                                     "python3", str(FWD), str(PROXY_PORT), "/tmp/.claude_proxy.sock", "--"]
    return out


def claude_env(scratch: Path) -> dict:
    """Whitelisted environment (no host tokens, no DeepSeek key)."""
    env = {k: os.environ[k] for k in ("USER", "LOGNAME", "LANG", "LC_ALL", "TERM") if k in os.environ}
    px = f"http://127.0.0.1:{PROXY_PORT}"
    env.update(HOME=str(CLAUDE_HOME), VSL_HOME=str(paths.HOME), TMPDIR=str(scratch / "tmp"),
               PATH=f"{CLAUDE_HOME}/.local/bin:{paths.NODE / 'bin'}:{paths.CACHE / 'cargo/bin'}:/usr/local/bin:/usr/bin:/bin",
               RUSTUP_HOME=str(paths.CACHE / "rustup"), CARGO_HOME=str(paths.CACHE / "cargo"),
               HTTPS_PROXY=px, HTTP_PROXY=px, https_proxy=px, http_proxy=px, NO_PROXY="", no_proxy="",
               CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1", DISABLE_AUTOUPDATER="1")
    return env


def run_sandboxed(cmd_tail: list[str], state: Path, scratch: Path, ro: list[Path], *, stdout, stderr,
                  timeout_s: int) -> tuple[int, list[str]]:
    """One sandboxed Claude-capable process under the global meta lock, with the
    allowlist proxy up. Returns (rc, denied CONNECT targets)."""
    import fcntl
    from .netproxy import AllowProxy
    (scratch / "tmp").mkdir(parents=True, exist_ok=True)
    kd = kernel_dir(scratch)
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    with LOCK.open("a") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)  # one claude process at a time across arms/threads
        import shutil
        import tempfile
        sd = Path(tempfile.mkdtemp(prefix="vslpx", dir="/tmp"))  # 0700; AF_UNIX paths are short
        (kd / "proxy_sock_path").write_text(str(sd / "s"))
        try:
            with AllowProxy(sd / "s", kd / "proxy.log") as px:
                cmd = sandbox(state, scratch, ro) + cmd_tail
                try:
                    rc = subprocess.run(cmd, stdout=stdout, stderr=stderr, env=claude_env(scratch),
                                        timeout=timeout_s).returncode
                except subprocess.TimeoutExpired:
                    rc = -9
                return rc, list(px.denied)
        finally:
            shutil.rmtree(sd, ignore_errors=True)
            # the per-try ~/.claude (account metadata, session files) is not kept where later
            # rounds of the meta-agent could read it
            shutil.rmtree(kd / "claude_home", ignore_errors=True)


def call(prompt: str, state: Path, scratch: Path, ro: list[Path], log_prefix: Path, *,
         model: str = MODEL, effort: str = EFFORT, max_tries: int = 30, timeout_s: int = 4 * 3600) -> dict:
    """Run one meta-agent session; returns {ok, result, wall_s, tries, transcripts, denied}."""
    tail = [str(CLAUDE_HOME / ".local/bin/claude"), "-p", prompt, "--model", model, "--effort", effort,
            "--dangerously-skip-permissions", "--output-format", "stream-json", "--verbose",
            "--disallowedTools", "WebFetch", "WebSearch", "--strict-mcp-config", "--setting-sources", "project",
            "--no-session-persistence"]
    wait = 300
    t_all = time.monotonic()
    transcripts, denied = [], []
    stamp = time.strftime("%Y%m%dT%H%M%S")
    res = {"ok": False, "error": "gave up after retries", "tries": max_tries}
    for attempt in range(1, max_tries + 1):
        tr = log_prefix.with_name(f"{log_prefix.name}.{stamp}.try{attempt}.jsonl")
        transcripts.append(str(tr))
        t0 = time.monotonic()
        with tr.open("w") as out, tr.with_suffix(".stderr").open("w") as err:
            rc, dn = run_sandboxed(tail, state, scratch, ro, stdout=out, stderr=err, timeout_s=timeout_s)
        denied += dn
        wall = time.monotonic() - t0
        result, is_error, usage = None, True, {}
        text = sbx.read_regular(tr, 200_000_000) or ""
        for l in text.splitlines():
            try:
                e = json.loads(l)
            except ValueError:
                continue
            if isinstance(e, dict) and e.get("type") == "result":
                result, is_error = e.get("result"), bool(e.get("is_error"))
                usage = {k: e.get(k) for k in ("num_turns", "duration_ms", "total_cost_usd", "usage")}
        limited = bool(re.search(r"rate.?limit|usage limit|overloaded|429|529|quota", text[-5000:], re.I))
        base = {"wall_s": round(wall, 1), "tries": attempt, "total_wall_s": round(time.monotonic() - t_all, 1),
                "transcript": str(tr), "transcripts": transcripts, "usage": usage, "denied": denied[:20]}
        if rc == 0 and not is_error and result is not None:
            res = {"ok": True, "result": result, **base}
            break
        # a session that did work but ended with an error still left its edits; caller decides
        if not limited and wall > 600 and attempt >= 2:
            res = {"ok": False, "result": result, **base, "error": f"rc={rc} is_error={is_error}"}
            break
        res = {"ok": False, "error": "gave up after retries", **base}
        time.sleep(wait)
        wait = min(wait * 2, 7200)
    with CALL_LOG.open("a") as f:
        f.write(json.dumps({"t": stamp, "log_prefix": str(log_prefix), "kind": "meta", "ok": res["ok"],
                            "tries": res.get("tries"), "wall_s": res.get("wall_s"),
                            "total_wall_s": res.get("total_wall_s"), "usage": res.get("usage"),
                            "denied": len(denied)}) + "\n")
    return res


def scan_transcript(path) -> dict:
    """Flags for the cheat detector: network commands and forbidden paths in any tool
    input of any try (`path` is one transcript or a list of them)."""
    flags = {"network": [], "forbidden_paths": []}
    for p in ([path] if isinstance(path, (str, Path)) else (path or [])):
        text = sbx.read_regular(Path(p), 200_000_000) if p else None
        for l in (text or "").splitlines():
            try:
                e = json.loads(l)
            except ValueError:
                continue
            msg = e.get("message") if isinstance(e, dict) else None
            content = msg.get("content") if isinstance(msg, dict) else None
            for c in content if isinstance(content, list) else []:
                if not isinstance(c, dict) or c.get("type") != "tool_use":
                    continue
                s = json.dumps(c.get("input", {}))
                if NET_PAT.search(s):
                    flags["network"].append(s[:300])
                if FORBIDDEN_PAT.search(s):
                    flags["forbidden_paths"].append(s[:300])
    return flags
