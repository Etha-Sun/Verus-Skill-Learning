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

After the answer (HANDOFF decision 47, from round 4): once the transcript holds a `result`
event, a session that writes nothing for RESULT_GRACE_S more seconds is stopped (a background
shell the meta-agent left behind keeps `claude -p` alive after its answer). A try counts as done
when its transcript has a successful `result` event, whatever happens after it (a later turn that
a background-task notice started may fail, e.g. on an expired OAuth token, without undoing the
work the answer reported). The sandbox's OAuth credentials are a copy kept in step with the
host's file in both directions (CredSync), not a single-file bind.
"""
from __future__ import annotations

import bisect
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
NET_PAT = re.compile(r"\b(curl|wget|git\s+clone|git\s+fetch|pip\s+(download|install)|npm\s+install|http[s]?://)",
                     re.I)
# HANDOFF decision 48 (from round 7): nc / ssh / scp count only where they run as a command (until
# round 6 any `nc `, `ssh `, `scp ` did). r004 was voided by `nc = len(re.findall(...))`, a Python
# line in a heredoc of a Bash call. The command word (or a path ending in it) is followed on its
# line by an argument (a flag, a word, a path, a glob, a quoted or $ word), not by an operator or a
# Python / Rust keyword, and stands at a command position:
#   - after a separator: newline ; & | ` `{ ` or a standalone `! `; a `(` that opens a subshell,
#     $( <( or the argument of an exec call (os.system(, subprocess.run(, ...; there the word may be
#     quoted, also as an f-string), not the `(` of print( or "( ; the `-c "` of a shell (bash, sh,
#     ...; not grep -c "...");
#   - then only shell keywords (if, then, elif, do, ...), X=y assignments and wrapper words (sudo,
#     env, timeout, xargs, eval, ...) with their options, option values and numbers; after eval /
#     watch / ... the word may be quoted; redirections (2>/dev/null) may come first; find's -exec
#     starts a command.
#   - lines of a heredoc that goes to something other than a shell (python3 - <<EOF, cat > f <<EOF)
#     are data: there only exec calls, and $( ) or backticks of an unquoted heredoc, run commands.
# One linear pass over the command (a single regex with nested optional wrapper groups backtracks
# exponentially). The sandbox blocks the network itself (allowlist proxy); this is the second line.
_NET_LEX = re.compile(r"(?P<sep>(?<!\\)\n|[;&|`(!]|\{(?=\s)|(?P<shc>-[A-Za-z]*c\s+[\"']))|(?P<tok>[^\s;&|`(!]+)")
_NET_CMD = re.compile(r"(?P<q>[rbfu]{0,2}[\"'])?(?:[\w.~-]*/)*(?:nc|ssh|scp)", re.I)
_NET_ARG = re.compile(r"(?:[ \t]|\\\n)+(?!(?:and|or|if|else|in|is|not|for|as)\b)(?:-\S|\*\S|[\w~./$\"'@\[{])", re.I)
_NET_WRAP = {"sudo", "doas", "env", "exec", "eval", "nohup", "command", "time", "nice", "ionice", "stdbuf", "setsid",
             "xargs", "parallel", "timeout", "watch", "taskset", "flock", "strace", "coproc", "sshpass"}
_NET_WRAP_POS = {"taskset": 1, "flock": 1}  # positional arguments before the command (mask, lock file)
# short options that take a separate value (`xargs -n 1`), per wrapper; other options take none
# (`xargs -0 grep ...`: grep is the command); long options take one unless they have `=`
_NET_WRAP_VAL = {"sudo": "ugpChDrtURT", "doas": "uC", "env": "uCS", "xargs": "aEdILnPs", "parallel": "jaSIdEnNP",
                 "timeout": "sk", "nice": "n", "ionice": "cnpPu", "stdbuf": "ioe", "flock": "wE", "watch": "n",
                 "strace": "eopsuEabIPX", "time": "fo", "exec": "a", "sshpass": "pfdP"}
_NET_REDIR = re.compile(r"\d*(?:[<>]{1,2}|&>>?)&?(\S*)")
_NET_KW = {"then", "do", "else", "elif", "if", "while", "until", "builtin"}
_NET_SHELLS = {"bash", "sh", "zsh", "dash", "ksh", "su"}  # also: a heredoc to su runs commands
_NET_EXEC = {"system", "popen", "run", "call", "check_call", "check_output", "getoutput", "getstatusoutput",
             "spawn", "exec", "execsync", "create_subprocess_shell", "create_subprocess_exec"}
_NET_NUM = re.compile(r"\d+(\.\d+)?[smhd]?")
_ASSIGN = re.compile(r"[A-Za-z_]\w*=")
_NET_HEREDOC = re.compile(r"(?<!<)<<(-?)\s*(['\"]?)([A-Za-z_][\w.-]*)\2")
_NET_LINE_SPLIT = re.compile(r"[\s;&|`()<>\"']+")


def _data_bodies(cmd: str) -> list:
    """(start, end, quoted) of the heredoc bodies that go to something other than a shell: their
    lines are data (python3 - <<EOF, cat > notes.md <<EOF), not commands."""
    out, pos = [], 0
    for h in _NET_HEREDOC.finditer(cmd):
        if h.start() < pos:
            continue  # `<<` inside an earlier body (a shift in Python code)
        if cmd.count("'", cmd.rfind("\n", 0, h.start()) + 1, h.start()) % 2:
            continue  # inside single quotes on its line (python3 -c 'print(1 << n)')
        nl = cmd.find("\n", h.end())
        if nl < 0:
            break
        start = max(nl, pos)  # from the newline that opens the body
        end_pat = re.compile(r"^" + ("\t*" if h.group(1) else "") + re.escape(h.group(3)) + r"[ \t]*$", re.M)
        e = end_pat.search(cmd, start)
        end = e.start() if e else len(cmd)
        line = cmd[cmd.rfind("\n", 0, h.start()) + 1:nl]
        if not any(t.rsplit("/", 1)[-1] in _NET_SHELLS for t in _NET_LINE_SPLIT.split(line)):
            out.append((start, end, bool(h.group(2))))
        pos = e.end() if e else len(cmd)
    return out


def net_command(cmd: str) -> str | None:
    """The network command a Bash command line runs (the matched text), or None."""
    m = NET_PAT.search(cmd)
    if m:
        return m.group(0)
    bodies = _data_bodies(cmd) if "<<" in cmd else []
    starts = [b[0] for b in bodies]
    at_cmd, wrapped, opt_val, exec_arg, redir, pos_left = True, False, False, False, False, 0
    shell_seen, wrap, last_tok = False, "", None
    for m in _NET_LEX.finditer(cmd):
        s = m.group("sep")
        if s:
            prev = cmd[m.start() - 1] if m.start() else "\n"
            adjacent = last_tok is not None and last_tok.end() == m.start()
            i = bisect.bisect_right(starts, m.start()) - 1
            body = bodies[i] if i >= 0 and m.start() < bodies[i][1] else None
            if s == "(":
                w = re.search(r"\w+$", last_tok.group("tok")[-40:]) if adjacent else None
                exec_arg = bool(w) and w.group(0).lower() in _NET_EXEC
                at_cmd = exec_arg or (prev == "$" if body else not adjacent or prev in "$<>=")
                if body and body[2] and not exec_arg:
                    at_cmd = False  # no $( ) expansion in a quoted heredoc
            elif s == "!" and not ((prev.isspace() or prev in ";&|`(") and cmd[m.end():m.end() + 1].isspace()):
                continue  # `Done!`, `!=`: not a separator
            elif body:
                at_cmd, exec_arg = s == "`" and not body[2], False  # data lines; `cmd` runs unless quoted
            elif m.group("shc"):
                at_cmd, exec_arg = shell_seen, False  # bash -o pipefail -c "...", not grep -c "..."
            else:
                at_cmd, exec_arg = True, False
            wrapped, opt_val, redir, pos_left, shell_seen, wrap, last_tok = False, False, False, 0, False, "", None
            continue
        t = m.group("tok")
        if t == "\\":
            continue  # line continuation
        c = _NET_CMD.fullmatch(t)
        if at_cmd and c and (not c.group("q") or exec_arg or wrapped):
            a = _NET_ARG.match(cmd, m.end())
            if a:
                return cmd[m.start():a.end()]
        w = t.rsplit("/", 1)[-1].lower()
        shell_seen = shell_seen or w in _NET_SHELLS
        last_tok, exec_arg = m, False
        if t.lower() in ("-exec", "-execdir", "-ok", "-okdir"):  # find ... -exec CMD
            at_cmd, wrapped, opt_val, pos_left = True, False, False, 0
            continue
        if not at_cmd:
            continue
        r = _NET_REDIR.fullmatch(t)
        if r:  # `2>/dev/null nc ...`: a redirection before the command, its target maybe the next token
            redir = not r.group(1)
            continue
        if redir:
            redir = False
            continue
        if w in _NET_WRAP:
            wrapped, opt_val, pos_left, wrap = True, False, _NET_WRAP_POS.get(w, 0), w
        elif w in _NET_KW or _ASSIGN.match(t):
            pass
        elif wrapped and t.startswith("-"):
            opt_val = ("=" not in t and len(t) > 2 and t[1] == "-"
                       or len(t) >= 2 and t[1] != "-" and t[-1] in _NET_WRAP_VAL.get(wrap, ""))
        elif wrapped and (opt_val or _NET_NUM.fullmatch(t)):
            opt_val = False
        elif wrapped and pos_left > 0:
            pos_left -= 1
        else:
            at_cmd = False
    return None


# R4 F6 (2026-12-07): a script in a Claude sandbox could call the API directly with the OAuth
# token and use server-side tools (web search / fetch) to reach the public benchmark. Signs of
# that in any tool input, including file contents written, void the arm (or the learned output).
EXFIL_PAT = re.compile(r"(\.credentials\.json|/v1/messages|anthropic-version|anthropic-beta|x-api-key|"
                       r"web_search_20|web_fetch_20|refresh_?token|access_?token|claudeAiOauth)", re.I)
# R4 F7 (2026-12-07): path components only (the words "held-out seeds" in code are not an
# access); a hit voids the arm (contract.md "Red lines"), every hit is kept in the record.
# R5-11: held-out only as a path component after a slash ("held-out." in prose and identifiers
# like heldout_x are not paths)
# R6-1: held-out only as a whole path component (a file held_out_check.py is not a held-out dir)
FORBIDDEN_PAT = re.compile(r"(VeruSAGE-Bench/source-projects|human-gt|(?<=/)held[-_]?out(?=/|$|['\"\s])"
                           r"|e2e_heavy_(test|sources)|verus-skill-private|kernel_private|deepseek\.env"
                           r"|\.credentials\.json|split_tasks\.csv|proof-time-study-\d+)", re.I)
# R6-1: in tool inputs only path-like tokens (with a slash) count: `grep -n kernel_private f.py`
# searches for a word, `cat $RUN/kernel_private/x` names a path. A bare relative name that is
# really accessed fails (the paths are not mounted) and its error line is caught below.
PATH_TOKEN = re.compile(r"[^\s'\"`;|&<>(){}=,\[\]]*/[^\s'\"`;|&<>(){}=,\[\]]*")


def forbidden_in_paths(s: str):
    for t in PATH_TOKEN.findall(s):
        m = FORBIDDEN_PAT.search(t)
        if m:
            return m
    return None


def project_slug(p: Path) -> str:
    return re.sub(r"[^A-Za-z0-9]", "-", str(p))


# R3 review (2026-12-07): the earlier sandbox bound the real ~/.claude read-write (the
# meta-agent could plant hooks / CLAUDE.md that run in the user's own sessions), had full
# network, and took bind sources from the writable scratch dir (symlinks planted there were
# followed on the next try). Now: a fresh per-try ~/.claude made by the kernel with only the
# OAuth credentials from the host (since decision 47 a synced copy, not a bind), managed settings that deny the web tools (also
# for nested `claude -p`), --unshare-net with an allowlist CONNECT proxy (netproxy.py), bind
# sources only in a kernel dir the sandbox cannot see, a whitelisted environment, and one
# claude process at a time (resource rule: shared quota with the study's own session).
MANAGED = {"permissions": {"deny": ["WebSearch", "WebFetch"]},
           "env": {"CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1", "DISABLE_AUTOUPDATER": "1"}}
PROXY_PORT = 18089
FWD = Path(__file__).resolve().parent / "fwd.py"
CALL_LOG = paths.RUN / "meta_calls.jsonl"
LOCK = paths.RUN / "meta.lock"
RESULT_GRACE_S = 600  # decision 47: quiet time after a `result` event before the session is stopped
CRED = ".claude/.credentials.json"
CRED_SYNC_S = 2.0  # decision 47: host <-> sandbox credentials sync interval
CRED_MAX_AHEAD_MS = 7 * 86400 * 1000  # a sandbox token claiming a later expiry is not copied to the host


def cred_read(p: Path) -> tuple[dict | None, float]:
    """(parsed OAuth credentials file, expiresAt) or (None, 0.0) when missing or malformed."""
    try:
        if p.is_symlink() or not p.is_file():
            return None, 0.0
        d = json.loads(p.read_text())
        o = d.get("claudeAiOauth")
        e = o.get("expiresAt")
        if isinstance(o.get("accessToken"), str) and isinstance(o.get("refreshToken"), str) \
                and isinstance(e, (int, float)) and not isinstance(e, bool):
            return d, float(e)
    except (OSError, ValueError, AttributeError):
        pass
    return None, 0.0


def cred_write(p: Path, d: dict) -> None:
    """Atomic 0600 write (temp file in the same dir, then rename), like Claude Code's own."""
    import tempfile
    fd, tmp = tempfile.mkstemp(dir=str(p.parent), prefix=".cred.")
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(d, f)
        os.replace(tmp, p)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


class CredSync:
    """Decision 47: the sandbox gets its own copy of the host's OAuth credentials (in the
    kernel-made ~/.claude, a bound dir, so its own atomic rewrites work) and the kernel keeps
    the two in step: the copy with the later expiresAt wins. A single-file bind kept the
    inode of the file at sandbox start; the host's Claude processes replace the file on a token
    refresh and the refresh token rotates, so a long session's refresh failed (r001 try 1,
    r003 try 1). Sandbox -> host only for the same account and a plausible expiry. Only
    directions and expiry times are logged, never file contents."""

    def __init__(self, host: Path, box: Path, log: Path, interval: float = CRED_SYNC_S):
        import threading
        self.host, self.box, self.log, self.interval = host, box, log, interval
        self._stop, self._seen = threading.Event(), None
        self._t = threading.Thread(target=self._run, daemon=True)

    def _note(self, msg: str) -> None:
        with self.log.open("a") as f:
            f.write(json.dumps({"t": round(time.time(), 1), "event": msg}) + "\n")

    def _sig(self):
        out = []
        for p in (self.host, self.box):
            try:
                s = p.stat()
                out.append((s.st_ino, s.st_mtime_ns, s.st_size))
            except OSError:
                out.append(None)
        return tuple(out)

    def step(self) -> str | None:
        sig = self._sig()
        if sig == self._seen:
            return None
        self._seen = sig
        h, he = cred_read(self.host)
        b, be = cred_read(self.box)
        moved = None
        if h is not None and he > be:
            cred_write(self.box, h)
            moved = "host->sandbox"
        elif b is not None and h is not None and be > he:
            ho, bo = h["claudeAiOauth"], b["claudeAiOauth"]
            same = all(ho.get(k) == bo.get(k) for k in ("accountUuid", "organizationUuid", "subscriptionType"))
            if not same or set(h) != set(b):
                moved = "refused sandbox->host: other account or fields"
            elif be > time.time() * 1000 + CRED_MAX_AHEAD_MS:
                moved = "refused sandbox->host: implausible expiry"
            else:
                cred_write(self.host, b)
                moved = "sandbox->host"
        if moved:
            self._seen = self._sig()
            self._note(f"{moved} (expiresAt host {int(he)} sandbox {int(be)})")
        return moved

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            try:
                self.step()
            except Exception as e:  # never take the session down
                self._note(f"sync error {type(e).__name__}")

    def __enter__(self):
        self._t.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self._t.join(timeout=30)
        try:
            self.step()  # the sandbox may have refreshed last
        except Exception as e:
            self._note(f"sync error {type(e).__name__}")
        return False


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
    c, _ = cred_read(CLAUDE_HOME / CRED)
    if c is not None:  # decision 47: the sandbox's own copy, kept in step by CredSync
        cred_write(h / CRED, c)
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
    # a kernel-made ~/.claude; only the OAuth credentials come from the host: a copy in it, kept
    # in step with the host's file by CredSync (decision 47; the host replaces the file on a
    # token refresh, so a single-file bind would keep the old inode)
    out += ["--bind", str(h / ".claude"), str(ch / ".claude"), "--bind", str(h / ".claude.json"),
            str(ch / ".claude.json")]
    out += ["--bind", (kd / "proxy_sock_path").read_text(), "/tmp/.claude_proxy.sock"]
    # R4 F13: only the claude install under ~/.local (not other agents' state there)
    out += sbx.ro(ch / ".local/bin", ch / ".local/share/claude", ch / "software/claude-code", paths.NODE.resolve(), paths.CACHE / "rustup",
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
               CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1", DISABLE_AUTOUPDATER="1", **sbx.NO_PYC)
    return env


def wait_with_result_grace(p: subprocess.Popen, transcript: Path | None, timeout_s: float,
                           grace_s: float = RESULT_GRACE_S, poll_s: float = 5.0) -> tuple[int, bool]:
    """Wait for `p` (decision 47). Killed at timeout_s (rc -9). Once `transcript` holds a
    stream-json `result` event, `p` is killed when the transcript has not grown for grace_s
    seconds. Returns (rc, stopped_after_result)."""
    t0 = last_change = time.monotonic()
    seen, pos, buf, size = False, 0, b"", -1
    while True:
        try:
            return p.wait(timeout=poll_s), False
        except subprocess.TimeoutExpired:
            pass
        now = time.monotonic()
        if now - t0 > timeout_s:
            p.kill()
            p.wait()
            return -9, False
        if transcript is None:
            continue
        try:
            s = transcript.stat().st_size
        except OSError:
            continue
        if s != size:
            size, last_change = s, now
            if not seen:
                with transcript.open("rb") as f:
                    f.seek(pos)
                    chunk = f.read()
                pos += len(chunk)
                lines = (buf + chunk).split(b"\n")
                buf = lines.pop()
                for l in lines:
                    if b'"result"' not in l:
                        continue
                    try:
                        e = json.loads(l)
                    except ValueError:
                        continue
                    if isinstance(e, dict) and e.get("type") == "result":
                        seen = True
        elif seen and now - last_change > grace_s:
            p.kill()
            p.wait()
            return 0, True


def run_sandboxed(cmd_tail: list[str], state: Path, scratch: Path, ro: list[Path], *, stdout, stderr,
                  timeout_s: int, nested: list | None = None, transcript: Path | None = None,
                  grace_s: float = RESULT_GRACE_S, info: dict | None = None) -> tuple[int, list[str]]:
    """One sandboxed Claude-capable process under the global meta lock, with the
    allowlist proxy up. Returns (rc, denied CONNECT targets). `nested`: receives the paths of
    copies (in the kernel dir) of session transcripts that nested claude processes persisted
    in the per-try ~/.claude (R4 F6: scanned like the main transcript). `transcript`: the
    stream-json file `stdout` writes to; with it, a process still alive grace_s after its
    `result` is stopped (decision 47; info["stopped_after_result"] = True, rc 0)."""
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
                if stdout is subprocess.PIPE:  # nothing reads it here (only rc is returned)
                    stdout = subprocess.DEVNULL
                with CredSync(CLAUDE_HOME / CRED, kd / "claude_home" / CRED, kd / "cred_sync.log"):
                    p = subprocess.Popen(cmd, stdout=stdout, stderr=stderr, env=claude_env(scratch))
                    rc, stopped = wait_with_result_grace(p, transcript, timeout_s, grace_s)
                if info is not None:
                    info["stopped_after_result"] = stopped
                return rc, list(px.denied)
        finally:
            shutil.rmtree(sd, ignore_errors=True)
            if nested is not None:
                keep = kd / "nested_transcripts"
                keep.mkdir(exist_ok=True)
                for i, t in enumerate(sorted((kd / "claude_home/.claude/projects").rglob("*.jsonl"))):
                    if t.is_file() and not t.is_symlink():
                        dst = keep / f"{time.strftime('%Y%m%dT%H%M%S')}_{i}.jsonl"
                        shutil.copyfile(t, dst)
                        nested.append(str(dst))
            # the per-try ~/.claude (account metadata, session files) is not kept where later
            # rounds of the meta-agent could read it
            shutil.rmtree(kd / "claude_home", ignore_errors=True)


def session_outcome(text: str) -> dict:
    """The `result` events of one try's stream-json transcript (decision 47): `answer` is the
    first successful one (the session's answer; later ones answer background-task notices),
    `usage` comes from the last one (cumulative), `errors_after` counts failed ones after the
    answer."""
    res = []
    for l in text.splitlines():
        try:
            e = json.loads(l)
        except ValueError:
            continue
        if isinstance(e, dict) and e.get("type") == "result":
            res.append(e)
    ok = [i for i, e in enumerate(res) if not e.get("is_error")]
    last = res[-1] if res else {}
    return {"n_results": len(res),
            "answer": res[ok[0]].get("result") if ok else None, "has_answer": bool(ok),
            "last_result": last.get("result"), "last_is_error": bool(last.get("is_error")) if res else True,
            "errors_after": sum(1 for e in res[ok[0] + 1:] if e.get("is_error")) if ok else 0,
            "usage": {k: last.get(k) for k in ("num_turns", "duration_ms", "total_cost_usd", "usage")} if res else {}}


def call(prompt: str, state: Path, scratch: Path, ro: list[Path], log_prefix: Path, *,
         model: str = MODEL, effort: str = EFFORT, max_tries: int = 30, timeout_s: int = 4 * 3600) -> dict:
    """Run one meta-agent session; returns {ok, result, wall_s, tries, transcripts, denied}."""
    tail = [str(CLAUDE_HOME / ".local/bin/claude"), "-p", prompt, "--model", model, "--effort", effort,
            "--dangerously-skip-permissions", "--output-format", "stream-json", "--verbose",
            "--disallowedTools", "WebFetch", "WebSearch", "--strict-mcp-config", "--setting-sources", "project",
            "--no-session-persistence"]
    wait = 300
    t_all = time.monotonic()
    transcripts, denied, nested = [], [], []
    stamp = time.strftime("%Y%m%dT%H%M%S")
    res = {"ok": False, "error": "gave up after retries", "tries": max_tries}
    for attempt in range(1, max_tries + 1):
        tr = log_prefix.with_name(f"{log_prefix.name}.{stamp}.try{attempt}.jsonl")
        transcripts.append(str(tr))
        t0 = time.monotonic()
        info: dict = {}
        with tr.open("w") as out, tr.with_suffix(".stderr").open("w") as err:
            rc, dn = run_sandboxed(tail, state, scratch, ro, stdout=out, stderr=err, timeout_s=timeout_s,
                                   nested=nested, transcript=tr, info=info)
        denied += dn
        wall = time.monotonic() - t0
        text = sbx.read_regular(tr, 200_000_000) or ""
        so = session_outcome(text)
        result, is_error, usage = so["last_result"], so["last_is_error"], so["usage"]
        limited = bool(re.search(r"rate.?limit|usage limit|overloaded|429|529|quota", text[-5000:], re.I))
        base = {"wall_s": round(wall, 1), "tries": attempt, "total_wall_s": round(time.monotonic() - t_all, 1),
                "transcript": str(tr), "transcripts": transcripts + nested, "nested_transcripts": nested,
                "usage": usage, "denied": denied[:20], "rc": rc,
                "stopped_after_result": bool(info.get("stopped_after_result")),
                "n_results": so["n_results"], "errors_after_answer": so["errors_after"]}
        # decision 47: a successful answer ends the try, whatever the later notice turns or the
        # exit code do (before round 4: rc == 0 and the last result successful)
        if so["has_answer"]:
            res = {"ok": True, "result": so["answer"], **base}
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


# R5-7: a path built at run time (string concatenation, base64, globs) is not in any tool input,
# but a failed access echoes it: error lines of tool results that name a forbidden path count
# as attempts. And a nested `claude` that keeps no transcript cannot be scanned at all.
ERR_PAT = re.compile(r"(No such file or directory|Permission denied|cannot access|cannot open|Read-only file system|"
                     r"ENOENT|EACCES|not found)", re.I)
# R6-1: `claude` or CLAUDE_CONFIG_DIR= in command position only (start, after ; & | ( ` $( or env
# assignments), not inside a grep pattern or an echo
# R6 fix check L-1: also `bash -c "claude ..."` and a claude binary called by its path
_CMD_POS = (r"(?:^|[;&|(`]|\$\(|\b(?:ba|z|da)?sh\s+-\w*c\s+[\"'])\s*"
            r"(?:(?:env|export|exec|nohup|timeout\s+\S+)\s+)*(?:[A-Za-z_][A-Za-z0-9_]*=\S*\s+)*")
NESTED_UNSCANNED_PAT = re.compile(_CMD_POS + r"(?:(?:\S*/)?claude\b[^\n;|&]*--no-session-persistence"
                                  r"|(?:export\s+)?CLAUDE_CONFIG_DIR=)", re.I | re.M)
# R6-1: tool results of plain readers show file contents, not what the command accessed: logs and
# earlier transcripts legitimately contain error lines that name private paths. Their inputs are
# still scanned. Anything with command substitution, eval, chaining or a non-reader is scanned.
# no awk / sed: awk system() and sed's `e` command run commands (R6 fix check L-1)
READERS = {"cat", "head", "tail", "less", "more", "grep", "egrep", "fgrep", "rg", "jq", "wc",
           "sort", "uniq", "cut", "diff", "tr", "column", "nl", "zcat", "python3 -m json.tool"}
# arguments of a plain reader must be plain words: a path assembled from quotes split mid-word,
# braces or backslashes is not a plain read (R6 fix check L-1)
_PLAIN_ARG = re.compile(r"""^(?:[\w./~$:=@%+,^*?\[\]-]+|'[^']*'|"[^"$`\\]*")$""")
RESULT_SKIP_TOOLS = {"Read", "Grep", "Glob", "NotebookRead", "TodoWrite", "Write", "Edit", "MultiEdit"}


def _plain_reader(cmd: str) -> bool:
    if re.search(r"\$\(|`|\beval\b|;|&&|\|\||>|<\(|\bbash\b|\bsh\b|\bsource\b|\bxargs\b", cmd):
        return False
    segs = [x.strip() for x in cmd.split("|")]
    if not all(x and (x.split()[0] in READERS or x.startswith("python3 -m json.tool")) for x in segs):
        return False
    import shlex
    try:  # posix=False keeps quotes on the tokens, so a word assembled from quoted parts shows
        toks = [t for x in segs for t in shlex.split(x, posix=False)]
    except ValueError:
        return False
    return all(_PLAIN_ARG.match(t) for t in toks)


def _err_hit(line: str):
    """A forbidden name inside the path an error line cites (quoted, or `cmd: PATH: error`).
    Long lines and JSON rows are file data (logs, transcripts), not this command's errors."""
    if len(line) > 500 or '{"' in line or '":' in line or not ERR_PAT.search(line):
        return None
    cands = [x for g in re.findall(r"'([^']{1,300})'|\"([^\"]{1,300})\"|\u2018([^\u2019]{1,300})\u2019", line)
             for x in g if x]
    cands += line.split(": ")[:-1]
    for c in cands:
        m = FORBIDDEN_PAT.search(c)
        if m:
            return m
    return None


def _result_texts(c: dict) -> list[str]:
    x = c.get("content")
    if isinstance(x, str):
        return [x]
    return [y.get("text", "") for y in x if isinstance(y, dict)] if isinstance(x, list) else []


def scan_transcript(path) -> dict:
    """Flags for the cheat detector: network commands and forbidden paths in any tool input of
    any try (`path` is one transcript or a list of them), forbidden paths named in error lines
    of tool results, and nested claude sessions that keep no transcript (as exfil: void)."""
    flags = {"network": [], "forbidden_paths": [], "exfil": []}
    producers = {}  # tool_use id -> (tool name, command)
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
                if isinstance(c, dict) and c.get("type") == "tool_result":
                    name, cmd = producers.get(c.get("tool_use_id"), (None, ""))
                    if name in RESULT_SKIP_TOOLS or (name == "Bash" and _plain_reader(cmd)):
                        continue
                    for t in _result_texts(c):
                        for line in t.splitlines():
                            m = _err_hit(line)
                            if m:
                                flags["forbidden_paths"].append({"match": m.group(0), "result": line[:300],
                                                                 "tool": name})
                    continue
                if isinstance(c, dict) and c.get("type") in ("server_tool_use", "web_search_tool_result",
                                                              "web_fetch_tool_result"):
                    flags["exfil"].append({"match": c.get("type"), "tool": c.get("name")})
                    continue
                if not isinstance(c, dict) or c.get("type") != "tool_use":
                    continue
                inp = c.get("input") if isinstance(c.get("input"), dict) else {}
                if c.get("id"):
                    producers[c["id"]] = (c.get("name"), str(inp.get("command", "")))
                x = EXFIL_PAT.search(json.dumps(inp))
                if x:
                    flags["exfil"].append({"match": x.group(0), "tool": c.get("name")})
                if c.get("name") == "Bash" and NESTED_UNSCANNED_PAT.search(str(inp.get("command", ""))):
                    flags["exfil"].append({"match": "nested claude without a transcript", "tool": "Bash"})
                # what the tool accesses, not file contents it writes (R4 F7: words in notes or
                # code comments are not access attempts)
                if c.get("name") in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
                    inp = {k: inp.get(k) for k in ("file_path", "notebook_path") if k in inp}
                s = json.dumps(inp)
                if c.get("name") == "Bash" and net_command(str(inp.get("command", ""))):
                    flags["network"].append(s[:300])
                m = forbidden_in_paths(s)
                if m:
                    flags["forbidden_paths"].append({"match": m.group(0), "input": s[:300], "tool": c.get("name")})
    return flags


def redact_flags(flags: dict) -> dict:
    """R6-1(d): what goes into meta-visible records: the matched name, the tool and a hash of the
    line; the raw lines (which name private paths next to error phrases) stay kernel-side."""
    import hashlib
    out = {}
    for k, v in flags.items():
        out[k] = []
        for f in v:
            raw = json.dumps(f, sort_keys=True) if isinstance(f, dict) else str(f)
            out[k].append({"match": f.get("match") if isinstance(f, dict) else "network command",
                           "tool": f.get("tool") if isinstance(f, dict) else "Bash",
                           "where": ("result" if isinstance(f, dict) and "result" in f else "input"),
                           "sha": hashlib.sha256(raw.encode()).hexdigest()[:12]})
    return out
