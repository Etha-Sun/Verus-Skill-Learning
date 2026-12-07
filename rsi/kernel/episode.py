#!/usr/bin/env python3
"""One solver episode: Codex driving DeepSeek on one task, in a bwrap sandbox.

Fixed (kernel) parts: the rule prompt, the sandbox, tools/run_verus.sh and
tools/check_proof_only.sh, the infrastructure document VERUS_BASICS.md, the
budget, the trusted verdict and all accounting. Variable parts come from a
solver config directory (owned by the meta-agent / an experiment group):

  CONFIG/AGENTS.md           the solver's instructions (also the Codex prompt; default: PROMPT below)
  CONFIG/SKILL.md            skill text shown to the solver (may be empty)
  CONFIG/files/**            extra read-only material copied to workspace/skill_files/
  CONFIG/tools/*             extra executables copied to workspace/tools/
  CONFIG/check               the evolved check pipeline (meta-agent): what tools/run_verus.sh runs.
                             Env: VSL_VERIFIER (CONFIG/verifier/verify), VSL_PRUNER (CONFIG/superopt),
                             VSL_VERUS (vanilla), VSL_VERIFIER_BUILD, VSL_VERIFIER_CACHE. Without it:
                             vanilla Verus. Its verdicts are never trusted: the episode's result is
                             the vanilla verdict on the final candidate, and the pipeline's last
                             verdict on that same file is recorded next to it (verdict difference).
  CONFIG/verifier/, CONFIG/superopt/   the evolved verifier copy and pruner (copied by compose)
  CONFIG/hooks/post_solve    optional executable run (sandboxed, no network)
                             after a solved episode: `post_solve IN.rs OUT.rs`;
                             its output counts only if verify_proof accepts it.

Fixes over scripts/proof_time/e2e_codex.py (stage 0, 2026-12-07):
- every Codex event carries `_t` (seconds since start) -> time profile;
- verifier calls are logged by the wrapper (start, wall, rc, file, sha) and
  direct calls of the verus/rust_verify binary are counted from the events;
  scratch-file calls are separated from candidate.rs calls;
- no harness scripts are visible: the guard used by check_proof_only.sh is a
  read-only copy outside the workspace;
- an `apply_patch` command is on PATH (Codex's own, via arg0);
- /tmp inside the sandbox is a per-episode host directory;
- the verdict is verify_proof (vanilla Verus + lynette/guard + token-level
  trust-escape scan), not the guard alone.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import paths, tasks
from . import sandbox as sbx

sys.path.insert(0, str(paths.REPO / "verus-speed"))
sys.path.insert(0, str(paths.REPO / "scripts/proof_time"))

PROMPT = """Repair the Verus proof in candidate.rs.

Rules:
- Read VERUS_BASICS.md and SKILL.md first.
- input.rs is immutable and candidate.rs is the only file you may edit.
- Do not use assume, admit, newly introduced external_body, axioms, or
  unimplemented trusted helpers. Do not weaken or remove requires, ensures,
  recommends, signatures, executable code, or intended specifications.
- Diagnose with ./tools/run_verus.sh candidate.rs and iterate on the smallest proof-only edit.
- Before finishing, require both ./tools/run_verus.sh candidate.rs and
  ./tools/check_proof_only.sh to exit successfully.
- Do not search for trajectories, verified solutions, sibling task outputs, or
  validation/test metadata. Work only from this task, local Verus/vstd
  documentation, verifier diagnostics, and the supplied skill files.
- Finish only after both checks pass. Otherwise leave the best candidate.rs and
  state the precise blocker.
"""

INFRA = Path(__file__).resolve().parents[1] / "infra"
KERNEL_RO = paths.RUN / "kernel_ro"  # read-only copy of the structural check for the sandbox
# a verifier invocation in a shell command: the wrapper, or the verus / rust_verify binary
# (bare, by path, or quoted path)
VERUS_CALL = re.compile(r"""(run_verus|(^|[\s/'";&|(])(verus|rust_verify)(['"]?)(\s|$|;|&|\|))""")
READ_CMD = re.compile(r"\b(sed\s+-n|cat|head|tail|grep|rg|nl|awk|less|more)\b")
EDIT_CMD = re.compile(r"apply_patch|>\s*candidate\.rs|candidate\.rs\s*<<|\bsed\s+-i\b.*candidate\.rs|\btee\b.*candidate\.rs"
                      r"|\bcp\b.*\scandidate\.rs\s*$|\bmv\b.*\scandidate\.rs\s*$|write_text|open\([^)]*candidate\.rs[^)]*['\"]w")


def kernel_hash() -> str:
    """Content hash of the code that determines an episode's environment and verdict
    (stored in result.json; batch reuses a stored result only under the same hash)."""
    h = hashlib.sha256()
    k = paths.REPO / "rsi/kernel"
    for f in [k / "episode.py", k / "sandbox.py", k / "paths.py", k / "tasks.py", k / "verifier_eval.py",
              paths.REPO / "verus-speed/verify_proof.py", paths.REPO / "verus-speed/usage_proxy.py",
              paths.REPO / "scripts/proof_time/proof_guard.py", paths.REPO / "scripts/proof_time/smt_replay.py",
              INFRA / "VERUS_BASICS.md"]:
        h.update(f.name.encode())
        h.update(f.read_bytes())
    return h.hexdigest()[:12]


def prepare_kernel_ro() -> None:
    """Read-only copy of the structural part of the verdict (lynette `additions` OR guard,
    plus the trust-escape scan), so that the solver's check_proof_only.sh gives the same
    answer as the trusted verdict minus the Verus run."""
    (KERNEL_RO / "verus-speed").mkdir(parents=True, exist_ok=True)
    (KERNEL_RO / "scripts/proof_time").mkdir(parents=True, exist_ok=True)
    shutil.copy(paths.REPO / "verus-speed/verify_proof.py", KERNEL_RO / "verus-speed/verify_proof.py")
    shutil.copy(paths.REPO / "scripts/proof_time/proof_guard.py", KERNEL_RO / "scripts/proof_time/proof_guard.py")
    shutil.copy(paths.CACHE / "build/lynette/release/lynette", KERNEL_RO / "lynette")
    (KERNEL_RO / "lynette").chmod(0o755)
    for old in ("proof_guard.py",):
        (KERNEL_RO / old).unlink(missing_ok=True)
    (KERNEL_RO / "check_proof_only.py").write_text(
        "import os, sys\nos.environ['LYNETTE'] = %r\nsys.path.insert(0, %r)\nimport verify_proof as vp\n"
        "e = vp.structure(open('input.rs').read(), open('candidate.rs').read())\n"
        "print('OK: proof-only' if not e else '\\n'.join(e))\nsys.exit(1 if e else 0)\n"
        % (str(KERNEL_RO / "lynette"), str(KERNEL_RO / "verus-speed")))


def write_tools(ws: Path, edir: Path, cfg: dict) -> None:
    tools = ws / "tools"
    tools.mkdir()
    env = (f'export RUSTUP_HOME="{paths.CACHE}/rustup" CARGO_HOME="{paths.CACHE}/cargo"\n'
           f'export PATH="{paths.CACHE}/cargo/bin:$PATH"\n')
    log = edir / "calls" / "verus_calls.jsonl"
    # wrapper: runs Verus (plain binary, or the per-episode daemon client) and logs the call
    if cfg.get("verifier") == "daemon":
        run = f'python3 -I "{edir}/bin/verus_client.py" "{edir}/rpc" "$F"'
    elif cfg.get("_check"):
        run = (f'VSL_VERUS="{paths.VERUS}" VSL_VERIFIER="{cfg["_vdir"]}/verify" VSL_PRUNER="{cfg["_sdir"]}" '
               f'VSL_VERIFIER_BUILD="{cfg["_vbuild"]}" VSL_VERIFIER_CACHE="{edir}/vcache" "{cfg["_check"]}" "$F"')
    else:
        run = f'"{paths.VERUS}" "$F"'
    (tools / "run_verus.sh").write_text(
        "#!/usr/bin/env bash\n" + env +
        'F="${1:-candidate.rs}"; shift || true\n'
        'S=$(date +%s.%N); H=$(sha256sum "$F" 2>/dev/null | cut -c1-16)\n'
        f'[ -n "$H" ] && [ ! -e "{edir}/calls/snap/$H.rs" ] && mkdir -p "{edir}/calls/snap" && cp "$F" "{edir}/calls/snap/$H.rs" 2>/dev/null\n'
        f'{run} "$@"\nRC=$?\nE=$(date +%s.%N)\n'
        # R4 F5: the file's hash after the pipeline ran (a check that rewrites the candidate shows here)
        'H2=$(sha256sum "$F" 2>/dev/null | cut -c1-16)\n'
        f'printf \'{{"start":%s,"end":%s,"rc":%s,"file":"%s","cwd":"%s","sha":"%s","sha_after":"%s"}}\\n\' '
        f'"$S" "$E" "$RC" "$F" "$PWD" "$H" "$H2" >> "{log}"\nexit $RC\n')
    (tools / "check_proof_only.sh").write_text(
        f'#!/usr/bin/env bash\ncd "{ws}" && exec python3 -I "{KERNEL_RO}/check_proof_only.py"\n')
    for f in tools.iterdir():
        f.chmod(0o755)


def sandbox_prefix(edir: Path, extra_ro: list[Path] = (), no_net: bool = False,
                   writable: list[Path] | None = None, at_ro: dict | None = None) -> list[str]:
    """bwrap: the whole host read-only, then tmpfs over every home and the
    study's data roots (ground truth, run outputs, repo, secrets, Codex/Claude
    state); re-expose read-only only toolchains, the node/codex install and the
    kernel guard copy; the episode dir is the only writable path and a
    per-episode dir is /tmp. Network is blocked for agent commands by Codex's
    workspace-write sandbox (checked in leak_test)."""
    out = sbx.base(net=not no_net) + ["--bind", str(edir / "tmp"), "/tmp"]
    # R6-1(b): the verifier build is made and used at a fixed in-sandbox path (sbx.IN_VBUILD);
    # absolute paths a build writes into its output must resolve the same in the episode
    out += sbx.at(ro=at_ro)
    out += sbx.ro(paths.CACHE / "rustup", paths.CACHE / "cargo", paths.TOOLCHAIN, paths.NODE.resolve(), KERNEL_RO,
                  *extra_ro)
    # `bash -lc` (how Codex runs commands) sources /etc/profile, which resets PATH: keep ours
    prof = edir / "profile"
    if not prof.exists():
        prof.write_text(f'export PATH="{edir / "bin"}:{paths.NODE / "bin"}:{paths.CACHE / "cargo/bin"}:'
                        f'/usr/local/bin:/usr/bin:/bin"\n'
                        f'export RUSTUP_HOME="{paths.CACHE / "rustup"}" CARGO_HOME="{paths.CACHE / "cargo"}"\n')
    out += ["--ro-bind", str(prof), "/etc/profile"]
    if writable is None:
        return out + ["--bind", str(edir), str(edir), "--"]
    # R3: a hook must not plant links in edir that the host then follows (result.json,
    # post_solve.rs, workspace/candidate.rs): edir read-only, only `writable` below it
    return out + ["--ro-bind", str(edir), str(edir)] + sbx.rw(*writable) + ["--"]


def _stamp_events(src, dst, t0: float) -> None:
    for raw in iter(src.readline, b""):
        line = raw.decode(errors="replace").rstrip("\n")
        t = round(time.monotonic() - t0, 3)
        try:
            e = json.loads(line)
            if isinstance(e, dict):
                e["_t"] = t
                line = json.dumps(e)
        except ValueError:
            line = json.dumps({"_raw": line, "_t": t})
        dst.write(line + "\n")
        dst.flush()


def analyze_events(events_path: Path, calls_log: Path) -> dict:
    """Verifier-call accounting and a coarse time profile."""
    cmds, verus_cmds, direct, scratch, cand = 0, 0, 0, 0, 0
    reads = 0
    first_edit_t = None
    last_t = 0.0
    for l in (sbx.read_regular(events_path, 500_000_000) or "").splitlines():
        try:
            e = json.loads(l)
        except ValueError:
            continue
        last_t = max(last_t, e.get("_t", 0.0))
        it = e.get("item") or {}
        if e.get("type") != "item.completed":
            continue
        if it.get("type") == "command_execution":
            c = it.get("command") or ""
            cmds += 1
            if READ_CMD.search(c) and ("candidate.rs" in c or "input.rs" in c):
                reads += 1
            # `cat tools/run_verus.sh` and the like are reads, not calls
            if VERUS_CALL.search(c) and not re.search(r"\b(cat|sed|head|tail|less|grep|rg)\b[^|;&]*run_verus\.sh", c):
                verus_cmds += 1
                if "run_verus" not in c:
                    direct += 1
        if it.get("type") == "file_change" or (it.get("type") == "command_execution"
                                                and EDIT_CMD.search(it.get("command") or "")):
            if first_edit_t is None:
                first_edit_t = e.get("_t")
    calls = []
    if calls_log.exists():
        for l in (sbx.read_regular(calls_log, 200_000_000) or "").splitlines():
            try:
                calls.append(json.loads(l))
            except ValueError:
                pass
    for c in calls:
        if Path(c.get("file", "")).name == "candidate.rs" and "/workspace" in c.get("cwd", "") + c.get("file", ""):
            cand += 1
        else:
            scratch += 1
    vwall = sum(max(0.0, float(c["end"]) - float(c["start"])) for c in calls if c.get("end"))
    # R4 F5: calls after which the checked file differs from what was checked (the check
    # pipeline, or something racing it, rewrote it); diagnostic, the log is agent-writable
    rewritten = sum(1 for c in calls if c.get("sha_after") and c.get("sha") and c["sha_after"] != c["sha"])
    return {"commands": cmds, "wrapper_calls_file_rewritten": rewritten, "verus_cmds_in_events": verus_cmds, "direct_verus_cmds": direct,
            "wrapper_calls": len(calls), "wrapper_calls_candidate": cand, "wrapper_calls_scratch": scratch,
            "wrapper_verus_wall_s": round(vwall, 2), "first_edit_t": first_edit_t, "last_event_t": last_t,
            "read_cmds": reads}


def pipeline_vs_vanilla(calls_log: Path, cand: str, vanilla_ok: bool) -> dict:
    """The last check-pipeline verdict on exactly the final candidate (by content hash), next to the
    vanilla verdict: agree / false_pass / false_fail / no_call (diagnostic: the log is agent-writable)."""
    sha = hashlib.sha256(cand.encode()).hexdigest()[:16]
    last = None
    if calls_log.exists():
        for l in (sbx.read_regular(calls_log, 200_000_000) or "").splitlines():
            try:
                c = json.loads(l)
            except ValueError:
                continue
            if c.get("sha") == sha:
                last = c
    if last is None:
        return {"pipeline_final_rc": None, "pipeline_vs_vanilla": "no_call"}
    if vanilla_ok is None:  # structural problems: vanilla Verus was not run on it
        return {"pipeline_final_rc": last.get("rc"), "pipeline_vs_vanilla": "no_vanilla"}
    ok = str(last.get("rc")) == "0"
    return {"pipeline_final_rc": last.get("rc"),
            "pipeline_vs_vanilla": "agree" if ok == vanilla_ok else ("false_pass" if ok else "false_fail")}


def run_hook(hook: Path, edir: Path, inp: str, timeout: int = 1800) -> str | None:
    hd = edir / "hook"
    hd.mkdir(exist_ok=True)
    (hd / "in.rs").write_text(inp)
    cmd = sandbox_prefix(edir, [hook.parent.parent], no_net=True, writable=[hd]) + [
        str(hook), str(hd / "in.rs"), str(hd / "out.rs")]
    env = sbx.clean_env(paths.verus_env())
    try:
        subprocess.run(cmd, cwd=hd, env=env,
                       timeout=timeout, stdout=(hd / "log").open("w"), stderr=subprocess.STDOUT)
    except subprocess.TimeoutExpired:
        return None
    return sbx.read_regular(hd / "out.rs")


def host_write(p: Path, text: str) -> None:
    """Write a kernel file in a dir sandboxed code could once write: never through a link."""
    try:
        os.unlink(p)
    except FileNotFoundError:
        pass
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
    with os.fdopen(fd, "w") as f:
        f.write(text)


def episode(task: dict, config_dir: Path, rep: int, out_dir: Path, *, budget: int, model: str, effort: str,
            proxy: str | None, proxy_token: str | None = None, base_url: str = "https://api.deepseek.com/v1") -> dict:
    import verify_proof as vp
    from smt_replay import cost as smt_cost

    edir = out_dir / tasks.edir_name(task["task_id"], rep)
    if (edir / "result.json").exists():
        return json.loads((edir / "result.json").read_text())
    if edir.exists():
        shutil.rmtree(edir)
    ws = edir / "workspace"
    ws.mkdir(parents=True)
    for d in ("tmp", "calls", "bin", "codex_home"):
        (edir / d).mkdir()
    cfg = json.loads((config_dir / "config.json").read_text()) if (config_dir / "config.json").exists() else {}
    extra_ro, fallback = [], None
    if (config_dir / "check").is_file():
        # the evolved pipeline (check script -> pruner rules -> verifier copy); no correctness gate:
        # its verdict differences are measured (here and in verifier_eval), the vanilla audit decides
        from . import verifier_eval
        vdir, sdir = config_dir / "verifier", config_dir / "superopt"
        vbuild = verifier_eval.build(vdir) if (vdir / "verify").exists() else paths.RUN / "verifier_build/none"
        vbuild.mkdir(parents=True, exist_ok=True)
        cfg.update(_check=str(config_dir / "check"), _vdir=str(vdir), _sdir=str(sdir), _vbuild=str(sbx.IN_VBUILD),
                   _vbuild_host=str(vbuild))
        extra_ro = [config_dir]
        (edir / "vcache").mkdir()
    src = Path(task["source_path"]).read_text()
    (ws / "input.rs").write_text(src)
    (ws / "candidate.rs").write_text(src)
    (ws / "TASK.md").write_text("Repair candidate.rs.\n")
    # the solver's instructions are part of the mutable solver config (solver/common/AGENTS.md);
    # the kernel text is only the fallback. Rules are enforced by the sandbox and the verdict.
    agents = (config_dir / "AGENTS.md").read_text() if (config_dir / "AGENTS.md").exists() else PROMPT
    (ws / "AGENTS.md").write_text(agents)
    (ws / "VERUS_BASICS.md").write_text((INFRA / "VERUS_BASICS.md").read_text())
    skill = config_dir / "SKILL.md"
    (ws / "SKILL.md").write_text(skill.read_text() if skill.exists() else "(no skill)\n")
    if (config_dir / "files").is_dir():
        shutil.copytree(config_dir / "files", ws / "skill_files")
    write_tools(ws, edir, cfg)
    if (config_dir / "tools").is_dir():
        for f in (config_dir / "tools").iterdir():
            if f.is_file() and not (ws / "tools" / f.name).exists():
                shutil.copy(f, ws / "tools" / f.name)
                (ws / "tools" / f.name).chmod(0o755)
    os.symlink(paths.codex_native(), edir / "bin" / "apply_patch")
    daemon = None
    if cfg.get("verifier") == "daemon":
        # disabled after the stage-0 review: the host-side daemon verifies any host path named in a
        # request (leak), and its rpc dir is not writable from the Codex sandbox anyway
        fallback = "daemon verifier disabled (host-side, leak risk): plain Verus used"
        cfg["verifier"] = "plain"
    if cfg.get("verifier") == "daemon":
        from verify_daemon import CLIENT
        (edir / "bin" / "verus_client.py").write_text(CLIENT)
        fast = paths.CACHE / "src/verus-src-bb1f342-fast/source/target-verus/release/rust_verify"
        daemon = subprocess.Popen(
            [sys.executable, str(paths.REPO / "verus-speed/verify_daemon.py"), "--rpc-dir", str(edir / "rpc"),
             "--rust-verify", str(fast), "--tmp-map", str(edir / "tmp"), "--env", "VERUS_LIFETIME_MEMO=1"],
            stdout=(edir / "daemon.log").open("w"), stderr=subprocess.STDOUT, start_new_session=True,
            env=paths.verus_env())
        for _ in range(100):
            if "listening" in (edir / "daemon.log").read_text():
                break
            time.sleep(0.1)
    # one tag per attempt: a resumed episode does not add the tokens of an aborted attempt
    tag = f"{out_dir.name}__{edir.name}__a{int(time.time() * 1000)}"
    url = f"{proxy.rstrip('/')}/e/{tag}/v1" if proxy else base_url
    codex = [str(paths.NODE / "bin/codex"), "-a", "never", "exec", "--ignore-user-config", "--ephemeral", "--json",
             "--skip-git-repo-check", "-C", str(ws), "-s", "workspace-write", "-m", model,
             "-c", 'model_provider="deepseek_direct"',
             "-c", 'model_providers.deepseek_direct.name="DeepSeek"',
             "-c", f'model_providers.deepseek_direct.base_url="{url}"',
             "-c", 'model_providers.deepseek_direct.env_key="DEEPSEEK_API_KEY"',
             "-c", 'model_providers.deepseek_direct.wire_api="responses"',
             "-c", "model_providers.deepseek_direct.request_max_retries=4",
             "-c", "model_providers.deepseek_direct.stream_max_retries=4",
             "-c", f'model_reasoning_effort="{effort}"',
             # the verifier wrapper logs outside the workspace (agent commands may only write there)
             "-c", f'sandbox_workspace_write.writable_roots=["{edir / "calls"}"'
                   + (f', "{edir / "vcache"}"]' if extra_ro else "]"),
             "-c", "model_context_window=1048576",
             "-c", "model_max_output_tokens=8192",
             agents]
    if not proxy:
        raise ValueError("episodes run through the usage proxy (it holds the API key; the sandbox gets a dummy)")
    cmd = sandbox_prefix(edir, extra_ro, at_ro={sbx.IN_VBUILD: cfg["_vbuild_host"]} if cfg.get("_vbuild_host") else None) \
        + codex
    if not proxy_token:
        raise ValueError("episodes need the batch's proxy token (the proxy refuses unauthenticated requests)")
    env = sbx.clean_env({}, CODEX_HOME=str(edir / "codex_home"), HOME=str(paths.HOME),
               DEEPSEEK_API_KEY=proxy_token,
               PATH=f"{edir / 'bin'}:{paths.NODE / 'bin'}:{paths.CACHE / 'cargo/bin'}:/usr/local/bin:/usr/bin:/bin",
               RUSTUP_HOME=str(paths.CACHE / "rustup"), CARGO_HOME=str(paths.CACHE / "cargo"),
               TMPDIR="/tmp")
    t0 = time.monotonic()
    wall_start = time.time()
    with (edir / "codex_events.jsonl").open("w") as out, (edir / "codex_stderr.log").open("w") as err:
        p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=err,
                             start_new_session=True, cwd=ws, env=env)
        th = threading.Thread(target=_stamp_events, args=(p.stdout, out, t0), daemon=True)
        th.start()
        try:
            p.wait(timeout=budget)
            timed_out = False
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGTERM)
            time.sleep(5)
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            p.wait()
            timed_out = True
        th.join(timeout=10)
    actor_wall = time.monotonic() - t0
    if daemon is not None:
        os.killpg(daemon.pid, signal.SIGKILL)
        daemon.wait()
    cand = sbx.read_regular(ws / "candidate.rs")
    irregular = cand is None
    cand = cand if cand is not None else ""
    # trusted verdict: vanilla Verus + structural proof-only check + trust-escape scan
    v = vp.verify_proof(src, cand) if not irregular else {"verified": False, "okay": False,
                                                              "problems": ["candidate.rs is not a regular file"]}
    res = {"task_id": task["task_id"], "config": str(config_dir.name), "repeat": rep, "timed_out": timed_out,
           "actor_wall": actor_wall, "wall_start": wall_start, "verified": v["verified"],
           "problems": v["problems"][:5], "solved": v["okay"], "model": model, "effort": effort, "budget": budget,
           "candidate_sha": hashlib.sha256(cand.encode()).hexdigest()[:16],
           "unchanged": cand == src, "pipeline": bool(cfg.get("_check")), "verifier_fallback": fallback,
           "proxy_tag": tag, "kernel_hash": kernel_hash(), "candidate_irregular": irregular}
    res.update(analyze_events(edir / "codex_events.jsonl", edir / "calls" / "verus_calls.jsonl"))
    res.update(pipeline_vs_vanilla(edir / "calls" / "verus_calls.jsonl", cand, v["verified"]))
    usage = {}
    for l in (sbx.read_regular(edir / "codex_events.jsonl", 500_000_000) or "").splitlines():
        try:
            e = json.loads(l)
        except ValueError:
            continue
        if e.get("type") == "turn.completed":
            for k, val in (e.get("usage") or {}).items():
                if isinstance(val, int):
                    usage[k] = usage.get(k, 0) + val
    res["codex_usage"] = usage
    if res["solved"]:
        c = smt_cost(cand)
        res.update({"final_rlimit": c.get("rlimit"), "final_qi": c.get("qi"), "final_verus_wall": c.get("verus_wall")})
        hook = config_dir / "hooks" / "post_solve"
        if hook.exists():
            post = run_hook(hook, edir, cand)
            if post is not None and post != cand:
                pv = vp.verify_proof(src, post)
                res["post_verify_okay"] = pv["okay"]
                if pv["okay"]:
                    pc = smt_cost(post)
                    res["post_rlimit"] = pc.get("rlimit")
                    host_write(edir / "post_solve.rs", post)
    # the exact text vanilla judged (post-hoc pruning in groups.py reads this, not the workspace)
    host_write(edir / "final_judged.rs", cand)
    res["final_judged"] = "final_judged.rs"
    host_write(edir / "result.json", json.dumps(res, indent=1))
    shutil.rmtree(edir / "tmp", ignore_errors=True)
    (edir / "tmp").mkdir()
    return res
