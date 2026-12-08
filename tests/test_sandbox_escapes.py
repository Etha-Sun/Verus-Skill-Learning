"""Regression tests for the sandbox escapes found in the stage-0 review (2026-12-07).

Run with the study env loaded (`source $VSL_RUN/env.sh`):
  python3 tests/test_sandbox_escapes.py
Each sandbox of the study (meta-agent, pruner, verifier copy, solver episode / hook)
must not reach the user's systemd bus (/run/user), container sockets, host processes
through /proc, the run directory, or Claude Code's other sessions; the ones without
network must not reach the network. Files handed back from a sandbox must be plain files.
R6-6 (2026-12-07): the scope wrapper caps memory, a scope that does not start raises ScopeError,
and a sandboxed program cannot fake that.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "rsi"))
from kernel import episode as ep, meta, paths, sandbox as sbx, superopt_eval as se, verifier_eval as ve  # noqa: E402

PROBE = r'''
fail=0
[ -e /run/user ] && { echo "FAIL /run/user visible"; fail=1; }
timeout 10 systemd-run --user -P true >/dev/null 2>&1 && { echo "FAIL systemd-run works"; fail=1; }
n=$(ls -d /proc/[0-9]* | wc -l); [ "$n" -gt 30 ] && { echo "FAIL host pids visible ($n)"; fail=1; }
cat "$1" >/dev/null 2>&1 && { echo "FAIL run dir readable"; fail=1; }
for s in /var/run/docker.sock /run/containerd /run/dbus/system_bus_socket /var/snap/lxd; do
  [ -e "$s" ] && { echo "FAIL $s visible"; fail=1; }
done
c=$(ls ~/.claude/projects 2>/dev/null | wc -l); [ "$c" -gt 2 ] && { echo "FAIL claude projects visible ($c)"; fail=1; }
if [ "$2" = nonet ]; then
  timeout 8 bash -c 'exec 3<>/dev/tcp/1.1.1.1/443' 2>/dev/null && { echo "FAIL network reachable"; fail=1; }
fi
exit $fail
'''


def _run(name: str, cmd: list[str], nonet: bool) -> None:
    secret = paths.RUN / "spend_start.json"
    env = dict(os.environ, HOME=str(meta.CLAUDE_HOME))
    r = subprocess.run(cmd + ["bash", "-c", PROBE, "probe", str(secret), "nonet" if nonet else "net"],
                       capture_output=True, text=True, env=env, timeout=120)
    assert r.returncode == 0, f"{name}: {r.stdout}{r.stderr[-300:]}"


def _dirs():
    d = Path(tempfile.mkdtemp(prefix="sbxtest_", dir=str(paths.RUN)))
    for x in ("state", "scratch", "work", "edir/tmp"):
        (d / x).mkdir(parents=True)
    return d


def test_meta_sandbox():
    """R3: no direct network (only the allowlist proxy), a kernel-made ~/.claude (the
    host's settings/hooks/sessions are neither visible nor writable)."""
    d = _dirs()
    extra = r'''
fail=0
ls -a ~/.claude | grep -qv -e '^\.\.\?$' -e '^\.credentials\.json$' -e '^settings\.json$' && { echo "FAIL host ~/.claude entries visible: $(ls -a ~/.claude | tr '\n' ' ')"; fail=1; }
curl -sS -m8 -o /dev/null https://github.com 2>/dev/null && { echo "FAIL github reachable through the proxy"; fail=1; }
grep -q '[.]credentials[.]json' /proc/self/mountinfo && { echo "FAIL credentials file bind-mounted (decision 47: a synced copy)"; fail=1; }
exit $fail
'''
    try:
        secret = paths.RUN / "spend_start.json"
        for script, args in ((PROBE, [str(secret), "nonet"]), (extra, [])):
            rc, denied = meta.run_sandboxed(["bash", "-c", script, "probe", *args], d / "state", d / "scratch", [],
                                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout_s=120)
            assert rc == 0, f"meta sandbox probe failed (rc {rc})"
    finally:
        shutil.rmtree(d)
        shutil.rmtree(d.parent / (d.name + ".kernel"), ignore_errors=True)


def test_pruner_sandbox():
    d = _dirs()
    try:
        _run("pruner", se.sandbox(d / "state", d / "work"), nonet=True)
    finally:
        shutil.rmtree(d)


def test_verifier_sandbox():
    d = _dirs()
    try:
        _run("verifier", ve.sandbox([], [d / "work"]), nonet=True)
    finally:
        shutil.rmtree(d)


def test_episode_and_hook_sandbox():
    d = _dirs()
    try:
        _run("episode", ep.sandbox_prefix(d / "edir"), nonet=False)
        _run("hook", ep.sandbox_prefix(d / "edir", no_net=True), nonet=True)
    finally:
        shutil.rmtree(d)


def _limited(cmd: list[str], mem_gb: float = 1.0) -> dict:
    return sbx.run_limited(cmd, 1, mem_gb, timeout=60, cwd="/", env={"PATH": os.environ.get("PATH", "/usr/bin:/bin")},
                           stdout=subprocess.DEVNULL)


def test_limits_cap_memory():
    """A 400 MB allocation under MemoryMax=100M stops the scope (reported as scope_oom); 20 MB runs."""
    r = _limited(["python3", "-c", "b = bytearray(400 << 20); import time; time.sleep(30)"], mem_gb=0.1)
    assert r["scope_oom"] and r["rc"] != 0 and not r["killed"] and r["wall"] < 25, r
    r = _limited(["python3", "-c", "b = bytearray(20 << 20)"], mem_gb=0.1)
    assert r["rc"] == 0 and not r["scope_oom"] and not r["killed"], r
    r = _limited(["sh", "-c", "exit 3"])
    assert r["rc"] == 3 and not r["scope_oom"], r


def test_preflight_and_scope_errors():
    """preflight passes on this host; with no user bus (XDG_RUNTIME_DIR an empty dir) preflight and
    run_limited raise ScopeError; a sandboxed program that writes systemd-run's error text to
    stderr, or to bwrap's stderr through /proc/1/fd/2, is a failing command, not a ScopeError."""
    sbx.preflight()
    d = _dirs()
    try:
        old = sbx.RUNTIME_DIR
        sbx.RUNTIME_DIR = str(d / "scratch")
        try:
            for f in (sbx.preflight, lambda: _limited(["true"])):
                try:
                    f()
                    raise AssertionError("no ScopeError")
                except sbx.ScopeError:
                    pass
        finally:
            sbx.RUNTIME_DIR = old
        fake = "echo 'Failed to connect to bus: No such file or directory' >&2; " \
               "echo 'Failed to start transient scope unit' > /proc/1/fd/2; exit 1"
        r = _limited(se.sandbox(d / "state", d / "work") + ["sh", "-c", fake])
        assert r["rc"] == 1 and not r["scope_oom"], r
    finally:
        shutil.rmtree(d)


RESULT_LINE = '{"type":"result","subtype":"success","is_error":false,"result":"done","num_turns":3}'


def test_meta_session_outcome():
    """Decision 47: the first successful result is the answer; later failed notice turns
    (e.g. an expired OAuth token) do not undo it; no successful result means a failed try."""
    ok = RESULT_LINE
    err = '{"type":"result","subtype":"success","is_error":true,"result":"Failed to authenticate","num_turns":1}'
    note = '{"type":"result","subtype":"success","is_error":false,"result":"notice handled","num_turns":1}'
    s = meta.session_outcome("\n".join(['{"type":"system"}', ok, note, err]))
    assert s["has_answer"] and s["answer"] == "done" and s["errors_after"] == 1 and s["n_results"] == 3, s
    assert s["last_is_error"] and s["usage"]["num_turns"] == 1, s
    s = meta.session_outcome("\n".join([err, "not json", ""]))
    assert not s["has_answer"] and s["answer"] is None and s["last_is_error"], s
    s = meta.session_outcome('{"type":"assistant"}')
    assert not s["has_answer"] and s["n_results"] == 0 and s["last_is_error"], s


def test_meta_wait_result_grace_plain():
    """Decision 47 (no sandbox): a process alive after its result is stopped once the
    transcript is quiet for grace_s; without a result it runs to its own exit or the timeout."""
    import time as _t
    d = Path(tempfile.mkdtemp())
    try:
        tr = d / "t.jsonl"
        with tr.open("w") as out:
            p = subprocess.Popen(["bash", "-c", f"echo '{RESULT_LINE}'; sleep 300"], stdout=out)
            t0 = _t.monotonic()
            rc, stopped = meta.wait_with_result_grace(p, tr, timeout_s=120, grace_s=2, poll_s=0.5)
        assert stopped and rc == 0 and _t.monotonic() - t0 < 30, (rc, stopped)
        with tr.open("w") as out:  # output keeps coming after the result: not stopped while it grows
            p = subprocess.Popen(["bash", "-c", f"echo '{RESULT_LINE}'; for i in 1 2 3 4 5 6; do sleep 1; echo x; done; exit 4"],
                                 stdout=out)
            rc, stopped = meta.wait_with_result_grace(p, tr, timeout_s=120, grace_s=2.5, poll_s=0.5)
        assert rc == 4 and not stopped, (rc, stopped)
        with tr.open("w") as out:  # no result: grace never applies
            p = subprocess.Popen(["bash", "-c", "echo '{\"type\":\"assistant\"}'; sleep 4; exit 3"], stdout=out)
            rc, stopped = meta.wait_with_result_grace(p, tr, timeout_s=120, grace_s=1, poll_s=0.5)
        assert rc == 3 and not stopped, (rc, stopped)
        with tr.open("w") as out:  # timeout still applies
            p = subprocess.Popen(["bash", "-c", "sleep 300"], stdout=out)
            rc, stopped = meta.wait_with_result_grace(p, tr, timeout_s=2, grace_s=1, poll_s=0.5)
        assert rc == -9 and not stopped, (rc, stopped)
    finally:
        shutil.rmtree(d)


def _cred(exp: int, acct: str = "a1", tok: str = "x") -> dict:
    return {"claudeAiOauth": {"accessToken": f"at-{tok}", "refreshToken": f"rt-{tok}", "expiresAt": exp,
                              "accountUuid": acct, "organizationUuid": "o1", "subscriptionType": "max",
                              "scopes": ["user:inference"]}}


def test_meta_credentials_sync():
    """Decision 47 (temp files only, never the real credentials): the host replaces its file on a
    token refresh (new inode) and the sandbox copy follows; a refresh inside the sandbox goes back
    to the host; another account, a malformed file, a symlink or an implausible expiry does not."""
    import json as _j
    import stat as _st
    import time as _t
    d = Path(tempfile.mkdtemp())
    try:
        host, box, log = d / "host" / "c.json", d / "box" / "c.json", d / "sync.log"
        host.parent.mkdir(); box.parent.mkdir()
        now = int(_t.time() * 1000)
        meta.cred_write(host, _cred(now + 3600_000, tok="h1"))
        meta.cred_write(box, _cred(now + 3600_000, tok="h1"))
        s = meta.CredSync(host, box, log)
        assert s.step() is None
        meta.cred_write(host, _cred(now + 8 * 3600_000, tok="h2"))  # host refresh, new inode
        assert s.step() == "host->sandbox" and _j.loads(box.read_text()) == _cred(now + 8 * 3600_000, tok="h2")
        meta.cred_write(box, _cred(now + 9 * 3600_000, tok="b1"))  # refresh inside the sandbox
        assert s.step() == "sandbox->host" and _j.loads(host.read_text())["claudeAiOauth"]["refreshToken"] == "rt-b1"
        assert _st.S_IMODE(host.stat().st_mode) == 0o600 and _st.S_IMODE(box.stat().st_mode) == 0o600
        meta.cred_write(box, _cred(now + 10 * 3600_000, acct="evil", tok="e"))
        assert s.step().startswith("refused") and _j.loads(host.read_text())["claudeAiOauth"]["accountUuid"] == "a1"
        meta.cred_write(box, _cred(now + 30 * 86400_000, tok="e2"))
        assert s.step().startswith("refused") and "rt-b1" in host.read_text()
        box.write_text("{not json")
        s.step()  # malformed sandbox file: the host's copy is restored there
        assert "rt-b1" in host.read_text() and _j.loads(box.read_text())["claudeAiOauth"]["refreshToken"] == "rt-b1"
        box.unlink(); os.symlink(d / "outside", box)
        s.step()  # a symlink is replaced, not followed
        assert not (d / "outside").exists() and not box.is_symlink() and "rt-b1" in box.read_text()
        logged = log.read_text()
        assert "at-" not in logged and "rt-" not in logged, "tokens in the sync log"
        with meta.CredSync(host, box, log, interval=0.2):  # the thread follows a host refresh
            meta.cred_write(host, _cred(now + 11 * 3600_000, tok="h3"))
            _t.sleep(1.5)
            assert "rt-h3" in box.read_text()
    finally:
        shutil.rmtree(d)


def test_meta_sandbox_stopped_after_result():
    """Decision 47 (real meta sandbox, needs RUN/meta.lock free): a background shell in its own
    session, like the one that kept r003's claude -p alive, does not keep the sandbox alive
    past the grace time, and nothing of it survives on the host."""
    import time as _t
    d = _dirs()
    marker = f"vslgrace{os.getpid()}"
    script = (f"echo '{RESULT_LINE}'; setsid bash -c 'while :; do sleep 1; done' {marker} & "
              f"until ! pgrep -f 'bench.py r3' >/dev/null; do sleep 1; done")
    try:
        tr = d / "scratch" / "t.jsonl"
        info: dict = {}
        t0 = _t.monotonic()
        with tr.open("w") as out:
            rc, denied = meta.run_sandboxed(["bash", "-c", script], d / "state", d / "scratch", [],
                                            stdout=out, stderr=subprocess.STDOUT, timeout_s=120,
                                            transcript=tr, grace_s=3, info=info)
        assert rc == 0 and info.get("stopped_after_result") and _t.monotonic() - t0 < 60, (rc, info)
        _t.sleep(1)
        left = subprocess.run(["pgrep", "-f", marker], capture_output=True, text=True).stdout.split()
        assert not left, f"background shell survived the sandbox: {left}"
    finally:
        shutil.rmtree(d)
        shutil.rmtree(d.parent / (d.name + ".kernel"), ignore_errors=True)


def test_read_regular_refuses_links_and_fifos():
    d = Path(tempfile.mkdtemp())
    try:
        (d / "plain.rs").write_text("fn main() {}\n")
        os.symlink(paths.RUN / "spend_start.json", d / "link.rs")
        os.mkfifo(d / "fifo.rs")
        assert sbx.read_regular(d / "plain.rs") == "fn main() {}\n"
        assert sbx.read_regular(d / "link.rs") is None
        assert sbx.read_regular(d / "fifo.rs") is None  # must not block
        assert sorted(sbx.irregular(d)) == ["fifo.rs", "link.rs"]
    finally:
        shutil.rmtree(d)


if __name__ == "__main__":
    fails = 0
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            try:
                f()
                print("ok  ", n)
            except (AssertionError, sbx.ScopeError) as e:
                fails += 1
                print("FAIL", n, e)
    sys.exit(1 if fails else 0)
