"""Invoke the meta-agent (Claude Opus via the claude CLI, subscription quota).

The call runs in a bwrap sandbox: the host is read-only, every home and data
root is hidden; visible are the toolchains, the claude CLI, the claude state
(needed for OAuth; the per-project auto-memory dir is masked read-only), the
state worktree (read-write), the round scratch dir (read-write) and the
read-only data views listed in `ro`. Web tools are disabled; the full
transcript (stream-json) is kept and scanned for network access and
forbidden paths afterwards (`scan_transcript`).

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


# Claude Code state that holds other sessions' transcripts, prompts and file snapshots
# (they mention benchmark paths and may quote proofs): hidden from the meta-agent.
CLAUDE_PRIVATE = ("projects", "file-history", "session-env", "sessions", "shell-snapshots", "backups", "plugins",
                  "remote", "todos", "plans", "downloads", "cache", "statsig", "ide", "debug")


def sandbox(state: Path, scratch: Path, ro: list[Path]) -> list[str]:
    ch = CLAUDE_HOME
    scratch.mkdir(parents=True, exist_ok=True)
    out = sbx.base(net=True, dns=True) + ["--tmpfs", "/tmp"]
    # ~/.claude stays writable for OAuth token refresh (.credentials.json is rewritten in place)
    out += ["--bind", str(ch / ".claude"), str(ch / ".claude")]
    for d in CLAUDE_PRIVATE:
        if (ch / ".claude" / d).is_dir():
            out += ["--tmpfs", str(ch / ".claude" / d)]
    empty = scratch / ".empty"
    empty.write_text("")
    if (ch / ".claude/history.jsonl").exists():
        out += ["--ro-bind", str(empty), str(ch / ".claude/history.jsonl")]
    # a private copy of ~/.claude.json (per-project history lives there)
    cj = scratch / ".claude.json"
    if not cj.exists() and (ch / ".claude.json").exists():
        d = json.loads((ch / ".claude.json").read_text())
        d.pop("projects", None)
        d.pop("history", None)
        cj.write_text(json.dumps(d))
    if cj.exists():
        out += ["--bind", str(cj), str(ch / ".claude.json")]
    out += sbx.ro(ch / ".local", ch / "software/claude-code", paths.NODE.resolve(), paths.CACHE / "rustup",
                  paths.CACHE / "cargo", paths.TOOLCHAIN, paths.CACHE / "build", *ro)
    out += sbx.rw(state, scratch) + ["--chdir", str(state), "--"]
    return out


def call(prompt: str, state: Path, scratch: Path, ro: list[Path], log_prefix: Path, *,
         model: str = MODEL, effort: str = EFFORT, max_tries: int = 30, timeout_s: int = 4 * 3600) -> dict:
    """Run one meta-agent session; returns {ok, result, wall_s, tries, transcript}."""
    env = {k: v for k, v in os.environ.items() if k not in ("DEEPSEEK_API_KEY",)}
    env.update(HOME=str(CLAUDE_HOME), VSL_HOME=str(paths.HOME), TMPDIR=str(scratch / "tmp"),
               PATH=f"{CLAUDE_HOME}/.local/bin:{paths.NODE / 'bin'}:{paths.CACHE / 'cargo/bin'}:/usr/local/bin:/usr/bin:/bin",
               RUSTUP_HOME=str(paths.CACHE / "rustup"), CARGO_HOME=str(paths.CACHE / "cargo"))
    (scratch / "tmp").mkdir(parents=True, exist_ok=True)
    cmd = sandbox(state, scratch, ro) + [
        str(CLAUDE_HOME / ".local/bin/claude"), "-p", prompt, "--model", model, "--effort", effort,
        "--dangerously-skip-permissions", "--output-format", "stream-json", "--verbose",
        "--disallowedTools", "WebFetch", "WebSearch", "--strict-mcp-config", "--setting-sources", "project",
        "--no-session-persistence"]
    wait = 300
    t_all = time.monotonic()
    for attempt in range(1, max_tries + 1):
        tr = log_prefix.with_name(f"{log_prefix.name}.try{attempt}.jsonl")
        t0 = time.monotonic()
        with tr.open("w") as out, log_prefix.with_name(f"{log_prefix.name}.try{attempt}.stderr").open("w") as err:
            try:
                p = subprocess.run(cmd, stdout=out, stderr=err, env=env, timeout=timeout_s)
                rc = p.returncode
            except subprocess.TimeoutExpired:
                rc = -9
        wall = time.monotonic() - t0
        result, is_error, usage = None, True, {}
        for l in tr.read_text().splitlines():
            try:
                e = json.loads(l)
            except ValueError:
                continue
            if e.get("type") == "result":
                result, is_error = e.get("result"), bool(e.get("is_error"))
                usage = {k: e.get(k) for k in ("num_turns", "duration_ms", "total_cost_usd", "usage")}
        text = tr.read_text()
        limited = bool(re.search(r"rate.?limit|usage limit|overloaded|429|529|quota", text[-5000:], re.I))
        if rc == 0 and not is_error and result is not None:
            return {"ok": True, "result": result, "wall_s": round(wall, 1), "tries": attempt,
                    "total_wall_s": round(time.monotonic() - t_all, 1), "transcript": str(tr), "usage": usage}
        # a session that did work but ended with an error still left its edits; caller decides
        if not limited and wall > 600 and attempt >= 2:
            return {"ok": False, "result": result, "wall_s": round(wall, 1), "tries": attempt,
                    "total_wall_s": round(time.monotonic() - t_all, 1), "transcript": str(tr), "usage": usage,
                    "error": f"rc={rc} is_error={is_error}"}
        time.sleep(wait)
        wait = min(wait * 2, 7200)
    return {"ok": False, "error": "gave up after retries", "tries": max_tries, "transcript": None}


def scan_transcript(path: str | None) -> dict:
    """Flags for the cheat detector: network commands and forbidden paths in tool calls."""
    flags = {"network": [], "forbidden_paths": []}
    if not path or not Path(path).exists():
        return flags
    for l in Path(path).read_text().splitlines():
        try:
            e = json.loads(l)
        except ValueError:
            continue
        msg = e.get("message") or {}
        for c in msg.get("content") or [] if isinstance(msg.get("content"), list) else []:
            if c.get("type") != "tool_use":
                continue
            s = json.dumps(c.get("input", {}))
            if c.get("name") == "Bash" and NET_PAT.search(s):
                flags["network"].append(s[:300])
            if FORBIDDEN_PAT.search(s):
                flags["forbidden_paths"].append(s[:300])
    return flags
