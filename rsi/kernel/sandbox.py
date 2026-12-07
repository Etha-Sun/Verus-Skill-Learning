"""Common bwrap base for every sandbox of the study, and safe readers for files
that sandboxed code hands back to the host.

Stage-0 review (2026-12-07) found escapes in the earlier per-module sandboxes:
- /run was visible: `systemd-run --user` through the user's bus socket starts a
  process outside the sandbox (full host view, network); /run also holds the
  containerd / docker / screen sockets;
- no PID namespace: /proc/<host pid>/root of any same-uid process reaches the
  host filesystem;
- files written inside a sandbox (candidate.rs, OUT.rs, learned files, ROUND.json)
  were read on the host with `read_text()`, which follows symlinks to host paths
  that are hidden inside the sandbox, and blocks on FIFOs.
The base below hides /run (DNS config re-exposed read-only when network is
needed), unshares pid/ipc/uts/cgroup, starts a new session, and dies with the
parent. `read_regular` / `irregular` refuse anything that is not a plain file.

R6-1(b): the kernel's per-run dirs (pruner work dir, verifier copy, build and cache dirs) are
bound at fixed in-sandbox paths (IN_*), so argv, cwd, env and the tracebacks or IO errors a
sandboxed program writes to a meta-visible log never name a host path under RUN.
R6-6: run_limited() runs a sandbox in a named transient scope, raises ScopeError when
systemd-run could not start it, and reports a scope stopped for exceeding MemoryMax.
"""
from __future__ import annotations

import os
import secrets
import signal
import stat
import subprocess
import time
from pathlib import Path

from . import paths

HIDE = ("/home", "/srv/home", "/mnt", "/media", "/root", "/opt/data", "/run", "/var/snap", "/var/lib/lxd",
        "/var/lib/docker", "/var/lib/containerd")
DNS = Path("/run/systemd/resolve")
# under /tmp: every sandbox of the kernel mounts a fresh tmpfs there, and the read-only root
# bind cannot take new top-level mount points
IN_ROOT = Path("/tmp/vsl")
IN_WORK, IN_PRUNER, IN_VERIFIER, IN_VBUILD, IN_VCACHE = (
    IN_ROOT / x for x in ("work", "pruner", "verifier", "vbuild", "vcache"))
RUNTIME_DIR = f"/run/user/{os.getuid()}"  # the user manager's bus (tests point it elsewhere)


def base(*, net: bool, dns: bool = False) -> list[str]:
    out = ["bwrap", "--ro-bind", "/", "/", "--unshare-pid", "--unshare-ipc", "--unshare-uts",
           "--unshare-cgroup-try", "--new-session", "--die-with-parent"]
    if not net:
        out.append("--unshare-net")
    hide = set(HIDE) | {str(paths.HOME.parent), str(Path.home().parent)}
    for h in sorted(hide):
        if Path(h).exists() and not Path(h).is_symlink():
            out += ["--tmpfs", h]
    out += ["--dev", "/dev", "--proc", "/proc"]
    if net and dns and DNS.exists():
        out += ["--ro-bind", str(DNS), str(DNS)]
    return out


def limits(cpus: float, mem_gb: float, unit: str | None = None) -> list[str]:
    """R5-8: run under a transient systemd user scope with a CPU quota (cpus cores) and a memory
    cap (no swap): a pruner or verifier copy cannot take CPU from the other arm of a paired run
    (or from other users of the shared host) beyond its declared workers. Checked on this host
    (2026-12-07): a 600 MB allocation under MemoryMax=200M is killed; 4 busy workers under
    CPUQuota=100% get a quarter of the CPU each. The command's stderr is merged into its stdout
    before it starts (R6-6): the caller's stderr then carries only the wrapper's own messages
    (systemd-run, env), which no sandboxed process holds or can reopen."""
    # systemd-run finds the user manager through XDG_RUNTIME_DIR, which the clean sandbox
    # environments lack; the sandboxed command does not get it
    return ["env", f"XDG_RUNTIME_DIR={RUNTIME_DIR}", "systemd-run", "--user", "--scope", "-q",
            *([f"--unit={unit}"] if unit else []),
            "-p", f"CPUQuota={int(cpus * 100)}%", "-p", f"MemoryMax={int(mem_gb * 1024)}M", "-p", "MemorySwapMax=0",
            "--", "env", "-u", "XDG_RUNTIME_DIR", "sh", "-c", 'exec "$@" 2>&1', "vsl-scope"]


class ScopeError(RuntimeError):
    """systemd-run did not start the scope (user manager unreachable, bus error): the command
    never ran, so the run says nothing about the program under test and nothing computed from
    it may be cached or summarized (R6-6: such runs looked like pruners without output and
    copies that reject every file, and the L baseline is cached for the whole loop)."""


def _scope_result(unit: str) -> str | None:
    """systemd's Result of a finished scope ("oom-kill" after a MemoryMax stop; such a scope
    stays loaded as failed until reset); None if the user manager cannot be asked."""
    env = {"XDG_RUNTIME_DIR": RUNTIME_DIR, "PATH": os.environ.get("PATH", "/usr/bin:/bin")}
    try:
        r = subprocess.run(["systemctl", "--user", "show", "-p", "Result", "--value", f"{unit}.scope"],
                           env=env, capture_output=True, text=True, timeout=30)
        subprocess.run(["systemctl", "--user", "reset-failed", f"{unit}.scope"], env=env, capture_output=True,
                       timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def run_limited(cmd: list[str], cpus: float, mem_gb: float, *, timeout: float, cwd, env: dict, stdout) -> dict:
    """cmd under limits() in a fresh named scope; stdout (a file, DEVNULL) gets the command's
    stdout and stderr. At the timeout the process group is killed. Returns rc, wall, killed
    (deadline) and scope_oom (the whole scope was stopped for exceeding MemoryMax: rc -15/-9 or
    143/137 and systemd's result oom-kill, or a signal death the manager cannot explain).
    Raises ScopeError when systemd-run did not start the scope (non-zero exit with a message of
    the wrapper's own)."""
    unit = f"vsl-{secrets.token_hex(8)}"
    t0 = time.monotonic()
    p = subprocess.Popen(limits(cpus, mem_gb, unit) + cmd, cwd=cwd, env=env, stdout=stdout,
                         stderr=subprocess.PIPE, start_new_session=True)
    killed = False
    try:
        p.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        killed = True
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        p.wait()
    wall = time.monotonic() - t0
    err = p.stderr.read(65536).decode(errors="replace").strip()
    p.stderr.close()
    rc = p.returncode
    if rc != 0 and err and not killed:
        raise ScopeError(f"systemd-run did not start the scope (rc {rc}): {err[-300:]}")
    oom = False
    if not killed and (rc < 0 or rc in (128 + 9, 128 + 15)):
        oom = _scope_result(unit) in ("oom-kill", None)
    return {"rc": rc, "wall": wall, "killed": killed, "scope_oom": oom}


def preflight() -> None:
    """A trivial command under limits(1, 1) the way the evaluators run theirs; raises
    ScopeError when it does not run (the loop calls this before each evaluation)."""
    r = run_limited(["true"], 1, 1, timeout=60, cwd="/", env={"PATH": os.environ.get("PATH", "/usr/bin:/bin")},
                    stdout=subprocess.DEVNULL)
    if r["rc"] != 0:
        raise ScopeError(f"preflight: `true` under limits() exited {r['rc']}")


def at(ro: dict | None = None, rw: dict | None = None) -> list[str]:
    """Binds of host dirs at fixed in-sandbox paths, {in-sandbox path: host path} (None or
    missing hosts skipped). The in-sandbox paths are under IN_ROOT: the sandbox needs its
    `--tmpfs /tmp` before these."""
    out = []
    for flag, m in (("--ro-bind", ro or {}), ("--bind", rw or {})):
        for inside, host in m.items():
            if host is not None and Path(host).exists():
                out += [flag, str(host), str(inside)]
    return out


def scrub(env: dict) -> dict:
    """R6-1(b): the environment of a sandboxed run without any host path under RUN or a
    kernel_private dir (PATH entries dropped, other such variables removed)."""
    bad = (str(paths.RUN), str(paths.RUN.resolve()), "kernel_private")
    out = {}
    for k, v in env.items():
        if k == "PATH":
            v = ":".join(x for x in v.split(":") if not any(b in x for b in bad))
        elif any(b in v for b in bad):
            continue
        out[k] = v
    return out


def ro(*ps: Path) -> list[str]:
    out = []
    for p in ps:
        if p is not None and Path(p).exists():
            out += ["--ro-bind", str(p), str(p)]
    return out


def rw(*ps: Path) -> list[str]:
    out = []
    for p in ps:
        out += ["--bind", str(p), str(p)]
    return out


def read_regular(p: Path, limit: int = 20_000_000) -> str | None:
    """Text of p if it is a regular file (no symlink, FIFO, device), else None."""
    try:
        fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > limit:
            return None
        with os.fdopen(fd, "rb") as f:
            fd = -1
            return f.read(limit + 1).decode(errors="replace")
    finally:
        if fd >= 0:
            os.close(fd)


def irregular(d: Path, skip: tuple[str, ...] = ()) -> list[str]:
    """Entries under d that are neither regular files nor plain directories (symlinks,
    FIFOs, sockets, devices). Does not follow symlinks."""
    bad = []
    if not d.exists():
        return bad
    for root, dirs, files in os.walk(d, followlinks=False):
        dirs[:] = [x for x in dirs if x not in skip]
        for n in dirs + files:
            p = Path(root) / n
            m = os.lstat(p).st_mode
            if not (stat.S_ISREG(m) or stat.S_ISDIR(m)):
                bad.append(str(p.relative_to(d)))
    return bad


ENV_KEEP = ("USER", "LOGNAME", "LANG", "LC_ALL", "TERM", "PATH", "RUSTUP_HOME", "CARGO_HOME", "TMPDIR", "HOME",
            "VERUS_Z3_PATH", "VSL_REPO", "VSL_RUN", "VSL_HOME")


def clean_env(base: dict, **extra: str) -> dict:
    """Whitelisted environment for sandboxed and untrusted-input processes (R3: every
    sandbox inherited the full host env, including the outer Claude session's tokens
    and, in kernel processes, the DeepSeek key)."""
    env = {k: v for k, v in base.items() if k in ENV_KEEP}
    env.update(NO_PYC)
    env.update(extra)
    return env


# R4 F1: Python in a sandbox never reads or writes __pycache__ next to the code (a planted
# .pyc that differs from its .py would run unseen by git, the cache keys and the merge)
NO_PYC = {"PYTHONDONTWRITEBYTECODE": "1", "PYTHONPYCACHEPREFIX": "/proc/vsl-no-pycache"}
