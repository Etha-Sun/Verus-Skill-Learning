#!/usr/bin/env python3
"""Repo-level proof-repair episodes on packaged Verus tasks (Anvil first).

Workspace = the task's start state (parent + start.patch: the upstream code
change with the proof edits reverted), copied WITHOUT .git so later commits
(which contain the answer) are not visible. The agent must make the CI
targets verify again.

Conditions:
  full    .ci_tools/verify.sh <target>                 (whole target only)
  scoped  + --verify-module / --verify-function scoping (strong baseline)
  impact  scoped + IMPACT.md: changed definitions and the functions whose
          sliced SMT queries changed (our method's localisation)

Integrity gate (host side, after the agent stops): relative to the start
state, only lines labelled proof or lemma_sig by churn.classify may change;
no new assume/admit/external_body/axiom; trusted/ directories unchanged.

Agent: Codex CLI driving DeepSeek (as scripts/proof_time/e2e_codex.py), inside
bwrap: every home directory and /tmp are hidden (benchmark, reference
patches, upstream git history, research notes, Codex/Claude state); only the
toolchains, the Verus release and Codex itself are re-exposed read-only; the
episode directory is the only writable path. Codex's own workspace-write
sandbox keeps the agent's shell commands off the network.

Spend guard: the DeepSeek account balance is read before the run and every
minute during it; when the run has spent --max-usd, the running episodes are
killed and no new ones start. Spend is logged to OUT_DIR/SPEND_LOG.tsv.

This script spends API money when run without --dry-run.
"""
from __future__ import annotations

import argparse, json, os, re, shutil, signal, subprocess, sys, threading, time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from churn import classify  # noqa: E402

PROMPT = """An upstream change was merged into this verified Rust/Verus repository and
some proofs no longer verify. Restore verification of the CI targets listed in
TASK.md.

Rules:
- You may edit proof code only: proof blocks, assert/assume-free proof
  statements, lemma bodies, and lemma statements. Do not change executable
  code, spec functions, requires/ensures of exec functions, or anything under
  a trusted/ directory.
- Do not add assume, admit, external_body, axioms, or new trusted helpers.
- Use ./.ci_tools/verify.sh to check your work (see TASK.md for usage).
- Finish only when every listed target verifies, or state the precise blocker.
"""

SCOPED_HELP = """
A full target check takes several minutes. You can scope a check:
  .ci_tools/verify.sh <target> --verify-function <fn name>
  .ci_tools/verify.sh <target> --verify-module <module path, e.g. a::b::c>
Scoped checks are only a development aid; the listed full checks decide.
"""

IMPACT_HELP = """
IMPACT.md lists the definitions the upstream change edited and, per target,
the functions whose verification query changed. Functions not listed there
verify exactly as before the change.
"""

BANNED = re.compile(r"\b(assume|admit)\s*\(|external_body|#\[verifier::axiom|\baxiom\b")


def git(repo, *a):
    return subprocess.run(["git", "-C", str(repo), *a], capture_output=True, text=True, errors="replace").stdout


def make_start(task_dir: Path, repo: Path, dst: Path) -> dict:
    meta = json.loads((task_dir / "task.json").read_text())
    tmp = dst.parent / "wt_tmp"
    subprocess.run(["git", "-C", str(repo), "worktree", "add", "-q", "--detach", str(tmp), meta["parent"]], check=True)
    subprocess.run(["git", "-C", str(tmp), "apply", "--whitespace=nowarn", str((task_dir / "start.patch").resolve())], check=True)
    shutil.copytree(tmp, dst, ignore=shutil.ignore_patterns(".git", "target"))
    subprocess.run(["git", "-C", str(repo), "worktree", "remove", "--force", str(tmp)], check=True)
    return meta


def write_tools(ws: Path, verus_dir: Path, scoped: bool, threads: int) -> None:
    rel = verus_dir / "source/target-verus/release"
    verus_bin = rel if (rel / "verus").exists() else verus_dir
    base = Path.home() / ".cache/verus-skill"
    tools = ws / ".ci_tools"; tools.mkdir()
    extra = '' if scoped else 'if [ $# -gt 1 ]; then echo "extra verifier arguments are not available in this condition"; exit 2; fi\n'
    (tools / "verify.sh").write_text(
        "#!/usr/bin/env bash\n# usage: .ci_tools/verify.sh <target> [extra verus args, e.g. --verify-function f]\n"
        "# runs the CI command for <target> from .github/workflows/ci.yml\n"
        f'export RUSTUP_HOME="{base}/rustup" CARGO_HOME="{base}/cargo" PATH="{verus_bin}:{base}/cargo/bin:$PATH" VERUS_DIR="{verus_dir}"\n'
        + extra + f'cd "{ws}"\nt=${{1%.rs}}; shift\n'
        'line=$(grep -oE "\\./build\\.sh $t\\.rs[^|]*" .github/workflows/ci.yml | head -1)\n'
        '[ -n "$line" ] || { echo "unknown target $t"; exit 2; }\n'
        '# scoping: Verus wants exactly one module flag, and --verify-only-module with --verify-function\n'
        'mod=$(echo "$line" | grep -oE -- "--verify-module [^ ]+" | cut -d" " -f2)\n'
        'case " $* " in *" --verify-function "*|*" --verify-module "*|*" --verify-only-module "*)\n'
        '  line=$(echo "$line" | sed -E "s/ --verify-module [^ ]+//")\n'
        '  case " $* " in *" --verify-function "*)\n'
        '    set -- $(echo " $* " | sed "s/ --verify-module / --verify-only-module /g")\n'
        '    case " $* " in *" --verify-only-module "*) ;; *) [ -n "$mod" ] && set -- "$@" --verify-only-module "$mod" ;; esac ;;\n'
        '  esac ;;\n'
        'esac\n'
        f'eval "$line --num-threads {threads} $*"\n')
    (tools / "verify.sh").chmod(0o755)


def gate(start: Path, cand: Path) -> list[str]:
    errs = []
    for f in start.rglob("*.rs"):
        rel = f.relative_to(start)
        g = cand / rel
        old = f.read_text(errors="replace")
        new = g.read_text(errors="replace") if g.exists() else ""
        if old == new:
            continue
        if "trusted" in rel.parts:
            errs.append(f"trusted file changed: {rel}"); continue
        ol, _ = classify(old); nl, _ = classify(new)
        import difflib
        sm = difflib.SequenceMatcher(a=old.split("\n"), b=new.split("\n"), autojunk=False)
        for tag, i1, i2, j1, j2 in sm.get_opcodes():
            if tag == "equal":
                continue
            bad = [ol[i] for i in range(i1, i2) if ol[i] not in ("proof", "lemma_sig", "blank")] + \
                  [nl[j] for j in range(j1, j2) if nl[j] not in ("proof", "lemma_sig", "blank")]
            if bad:
                errs.append(f"non-proof edit in {rel} near line {j1 + 1}: {sorted(set(bad))}")
            added = "\n".join(new.split("\n")[j1:j2])
            if BANNED.search(added):
                errs.append(f"banned construct added in {rel} near line {j1 + 1}")
    return errs


def balance_usd(key: str) -> float:
    rq = urllib.request.Request("https://api.deepseek.com/user/balance", headers={"Authorization": "Bearer " + key})
    d = json.loads(urllib.request.urlopen(rq, timeout=30).read())
    return float(next(b["total_balance"] for b in d["balance_infos"] if b["currency"] == "USD"))


class Guard:
    """Stops the run once the account balance has dropped by max_usd."""

    def __init__(self, key: str, max_usd: float, log: Path):
        self.key, self.max, self.log = key, max_usd, log
        self.start = balance_usd(key)
        self.spent, self.stop = 0.0, threading.Event()
        self.procs: set = set()
        if self.start <= 0:
            raise SystemExit(f"DeepSeek balance is {self.start} USD; top up first")
        threading.Thread(target=self.loop, daemon=True).start()

    def loop(self):
        while True:
            time.sleep(60)
            try:
                self.spent = max(self.spent, self.start - balance_usd(self.key))
            except Exception:
                continue
            if self.spent >= self.max and not self.stop.is_set():
                self.stop.set()
                for p in list(self.procs):
                    try:
                        os.killpg(p.pid, signal.SIGTERM)
                    except ProcessLookupError:
                        pass

    def record(self, what: str):
        try:
            self.spent = max(self.spent, self.start - balance_usd(self.key))
        except Exception:
            pass
        with self.log.open("a") as f:
            f.write(f"{time.strftime('%Y-%m-%dT%H:%MZ', time.gmtime())}\t{what}\tspent_so_far_usd={self.spent:.4f}\n")


def sandbox_prefix(edir: Path, verus_dir: Path, codex_root: Path) -> list[str]:
    base = Path.home() / ".cache/verus-skill"
    out = ["bwrap", "--ro-bind", "/", "/"]
    for h in sorted({str(Path.home().resolve().parent), "/home"}):
        out += ["--tmpfs", h]
    out += ["--tmpfs", "/tmp", "--dev", "/dev", "--proc", "/proc"]
    for ro in (base / "rustup", base / "cargo", verus_dir.resolve(), codex_root):
        out += ["--ro-bind", str(ro), str(ro)]
    return out + ["--bind", str(edir), str(edir), "--setenv", "HOME", str(edir / "home"), "--die-with-parent", "--"]


def run_agent(edir: Path, ws: Path, prompt: str, a, guard: Guard) -> dict:
    codex = Path(a.codex).resolve()
    codex_root = Path(a.node).resolve().parents[1]  # node install prefix; codex is installed under it
    (edir / "home").mkdir(); (edir / "codex_home").mkdir()
    cmd = sandbox_prefix(edir.resolve(), a.verus_dir, codex_root) + [
        a.node, str(codex), "-a", "never", "exec", "--ignore-user-config", "--ephemeral", "--json",
        "--skip-git-repo-check", "-C", str(ws), "-s", "workspace-write", "-m", a.model,
        "-c", 'model_provider="deepseek_direct"',
        "-c", 'model_providers.deepseek_direct.name="DeepSeek"',
        "-c", f'model_providers.deepseek_direct.base_url="{a.base_url}"',
        "-c", 'model_providers.deepseek_direct.env_key="DEEPSEEK_API_KEY"',
        "-c", 'model_providers.deepseek_direct.wire_api="responses"',
        "-c", "model_providers.deepseek_direct.request_max_retries=4",
        "-c", "model_providers.deepseek_direct.stream_max_retries=4",
        "-c", f'model_reasoning_effort="{a.effort}"',
        "-c", "model_context_window=1048576",
        "-c", "model_max_output_tokens=8192",
        prompt]
    env = dict(os.environ, CODEX_HOME=str(edir.resolve() / "codex_home"), DEEPSEEK_API_KEY=guard.key)
    t0 = time.monotonic()
    timed_out = False
    with (edir / "codex_events.jsonl").open("w") as out, (edir / "codex_stderr.log").open("w") as err:
        p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=out, stderr=err, start_new_session=True,
                             cwd=ws, env=env)
        guard.procs.add(p)
        try:
            p.wait(timeout=a.budget)
        except subprocess.TimeoutExpired:
            timed_out = True
            os.killpg(p.pid, signal.SIGTERM); time.sleep(5)
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            p.wait()
        guard.procs.discard(p)
    usage, calls = {}, []
    for l in (edir / "codex_events.jsonl").read_text(errors="replace").splitlines():
        try:
            e = json.loads(l)
        except Exception:
            continue
        if e.get("type") == "turn.completed":
            for k, v in (e.get("usage") or {}).items():
                if isinstance(v, int):
                    usage[k] = usage.get(k, 0) + v
        it = e.get("item") or {}
        if e.get("type") == "item.completed" and it.get("type") == "command_execution" and "verify.sh" in it.get("command", ""):
            calls.append({"scoped": "--verify-" in it.get("command", ""), "exit_code": it.get("exit_code")})
    return {"actor_wall_s": round(time.monotonic() - t0, 1), "timed_out": timed_out,
            "killed_by_budget": guard.stop.is_set(), "usage": usage,
            "verify_calls": len(calls), "scoped_calls": sum(c["scoped"] for c in calls)}


def host_check(ws: Path, targets: list[str]) -> dict:
    out = {}
    for t in targets:
        t0 = time.monotonic()
        p = subprocess.run([str(ws / ".ci_tools/verify.sh"), t], capture_output=True, text=True, errors="replace")
        txt = p.stdout + p.stderr
        m = re.search(r"verification results:: (\d+) verified, (\d+) errors", txt)
        out[t] = {"rc": p.returncode, "wall_s": round(time.monotonic() - t0, 1),
                  "verified": int(m.group(1)) if m else None, "errors": int(m.group(2)) if m else None,
                  "pass": p.returncode == 0 and bool(m) and m.group(2) == "0"}
    return out


def prebuild(ws: Path, verus_dir: Path) -> None:
    """Build Anvil-style deps_hack once so the agent's first check is not a cargo build."""
    d = ws / "src/deps_hack"
    if (d / "Cargo.toml").exists():
        base = Path.home() / ".cache/verus-skill"
        env = dict(os.environ, RUSTUP_HOME=str(base / "rustup"), CARGO_HOME=str(base / "cargo"),
                   PATH=f"{verus_dir}:{base}/cargo/bin:{os.environ['PATH']}")
        subprocess.run(["cargo", "build", "-q"], cwd=d, env=env, capture_output=True)


WT_LOCK = threading.Lock()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tasks", type=Path, nargs="+", required=True, help="task directories")
    ap.add_argument("--repo", type=Path, required=True)
    ap.add_argument("--verus-dir", type=Path, required=True)
    ap.add_argument("--out-dir", type=Path, required=True)
    ap.add_argument("--conditions", nargs="+", default=["full", "scoped", "impact"])
    ap.add_argument("--impact-dir", type=Path, help="per-task IMPACT.md files (impact condition)")
    ap.add_argument("--budget", type=int, default=3600, help="agent wall seconds per episode")
    ap.add_argument("--threads", type=int, default=16, help="verifier threads per check")
    ap.add_argument("--workers", type=int, default=3, help="episodes at once")
    ap.add_argument("--max-usd", type=float, default=9.0, help="stop the whole run after this spend")
    ap.add_argument("--deepseek-env", type=Path, default=Path(os.environ.get("DEEPSEEK_ENV", "deepseek.env")))
    ap.add_argument("--codex", default=shutil.which("codex") or "codex")
    ap.add_argument("--node", default=shutil.which("node") or "node")
    ap.add_argument("--base-url", default="https://api.deepseek.com/v1")
    ap.add_argument("--model", default="deepseek-v4-pro")
    ap.add_argument("--effort", default="high")
    ap.add_argument("--dry-run", action="store_true", help="build workspaces and gate only, no agent")
    a = ap.parse_args()
    a.out_dir = a.out_dir.resolve()
    a.out_dir.mkdir(parents=True, exist_ok=True)
    guard = None
    if not a.dry_run:
        key = [l.split("=", 1)[1].strip() for l in a.deepseek_env.read_text().splitlines()
               if l.startswith("DEEPSEEK_API_KEY=")][0]
        guard = Guard(key, a.max_usd, a.out_dir / "SPEND_LOG.tsv")
        guard.record(f"run start, balance {guard.start:.2f} USD, cap {a.max_usd}")
    jobs = [(t, c) for t in a.tasks for c in a.conditions]  # task-major: conditions of a task run together

    def one(job):
        t, cond = job
        edir = a.out_dir / cond / t.name
        if (edir / "result.json").exists() or (guard and guard.stop.is_set()):
            return None
        shutil.rmtree(edir, ignore_errors=True); edir.mkdir(parents=True)
        ws = edir / "workspace"
        with WT_LOCK:
            meta = make_start(t, a.repo, ws)
        shutil.copytree(ws, edir / "start", ignore=shutil.ignore_patterns("target"))
        targets = sorted(meta["failing_units"])
        prompt = PROMPT + ("" if cond == "full" else SCOPED_HELP) + (IMPACT_HELP if cond == "impact" else "")
        (ws / "TASK.md").write_text("Targets that must verify:\n" + "".join(f"- .ci_tools/verify.sh {x}\n" for x in targets))
        (ws / "AGENTS.md").write_text(prompt)
        if cond == "impact":
            src = (a.impact_dir / f"{t.name}.md") if a.impact_dir else None
            if not (src and src.exists()):
                raise SystemExit(f"no IMPACT.md for {t.name}")
            shutil.copy(src, ws / "IMPACT.md")
        write_tools(ws, a.verus_dir, cond != "full", a.threads)
        prebuild(ws, a.verus_dir)
        res = {"task": t.name, "condition": cond, "dry_run": a.dry_run, "kind": meta.get("kind"),
               "targets": targets}
        if not a.dry_run:
            res.update(run_agent(edir, ws, prompt, a, guard))
            res["host_check"] = host_check(ws, targets)
            res["gate_errors"] = gate(edir / "start", ws)[:10]
            res["solved"] = all(v["pass"] for v in res["host_check"].values()) and not res["gate_errors"]
            guard.record(f"{t.name}/{cond} solved={res['solved']} usage={res['usage']}")
            res["spent_so_far_usd"] = round(guard.spent, 4)
        else:
            res["gate_errors"] = gate(edir / "start", ws)[:10]
        for d in ("target",):
            for x in ws.rglob(d):
                if x.is_dir() and (x / "debug").exists():
                    shutil.rmtree(x, ignore_errors=True)
        (edir / "result.json").write_text(json.dumps(res, indent=1))
        print(json.dumps({k: v for k, v in res.items() if k not in ("host_check",)}), flush=True)
        return res

    with ThreadPoolExecutor(a.workers) as ex:
        list(ex.map(one, jobs))
    if guard:
        guard.record("run end")
        print(f"spent {guard.spent:.4f} USD (balance-based)")


if __name__ == "__main__":
    main()
