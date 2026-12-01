#!/usr/bin/env python3
"""IMPACT.md for a packaged Verus repair task: what the upstream change touched.

For each failing CI target, verify the parent commit (green) and the task's
start state (parent + start.patch) with `--log smt`, fingerprint every
function's query with its dependency-sliced context (smt_slice_reuse.py), and
list the functions whose sliced query changed: everything else has the same
query as on the green parent, so it still verifies and needs no attention.
Also lists the definitions whose text the upstream change edited. Uses only
the start state and its parent, never the reference fix.

  impact_repo.py --tasks T1 T2 --repo ANVIL_REPO --verus-dir VERUS --out-dir IMPACT_DIR
"""
from __future__ import annotations

import argparse, json, os, re, shutil, subprocess, sys, tempfile, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
_ns: dict = {}
exec((HERE / "smt_slice_reuse.py").read_text().split("\nap = argparse")[0], _ns)  # helpers only
load_fps = _ns["load"]


def env_for(verus_dir: Path) -> dict:
    base = Path.home() / ".cache/verus-skill"
    return dict(os.environ, RUSTUP_HOME=str(base / "rustup"), CARGO_HOME=str(base / "cargo"),
                PATH=f"{verus_dir}:{base}/cargo/bin:{os.environ['PATH']}", VERUS_DIR=str(verus_dir))


def checkout(repo: Path, commit: str, dst: Path, patch: Path | None) -> None:
    tmp = dst.parent / (dst.name + "_wt")
    subprocess.run(["git", "-C", str(repo), "worktree", "add", "-q", "--detach", str(tmp), commit], check=True)
    if patch:
        subprocess.run(["git", "-C", str(tmp), "apply", "--whitespace=nowarn", str(patch.resolve())], check=True)
    shutil.copytree(tmp, dst, ignore=shutil.ignore_patterns(".git", "target"))
    subprocess.run(["git", "-C", str(repo), "worktree", "remove", "--force", str(tmp)], check=True)


def ci_line(ws: Path, target: str) -> str:
    m = re.search(rf"\./build\.sh {re.escape(target)}\.rs[^|\n]*", (ws / ".github/workflows/ci.yml").read_text())
    return m.group(0).strip()


def run_logged(ws: Path, target: str, logdir: Path, env: dict, threads: int) -> dict:
    cmd = f"{ci_line(ws, target)} --num-threads {threads} --log smt --log-dir {logdir}"
    t0 = time.monotonic()
    p = subprocess.run(cmd, shell=True, cwd=ws, env=env, capture_output=True, text=True, errors="replace")
    out = p.stdout + p.stderr
    m = re.search(r"verification results:: (\d+) verified, (\d+) errors", out)
    return {"rc": p.returncode, "wall_s": round(time.monotonic() - t0, 1),
            "verified": int(m.group(1)) if m else None, "errors": int(m.group(2)) if m else None}


ITEM = re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:(?:open|closed|broadcast|uninterp)\s+)*"
                  r"(?:(?:spec|proof|exec)\s+)?(?:fn|struct|enum|trait|type|const)\s+(\w+)")


def changed_definitions(start: Path, patch: Path) -> list[str]:
    """Names of items enclosing the lines the upstream change edited (start-state side of start.patch)."""
    names, f, line = set(), None, 0
    for l in patch.read_text(errors="replace").splitlines():
        if l.startswith("+++ "):
            f = l[4:].split("/", 1)[1] if "/" in l[4:] else None
        elif l.startswith("@@"):
            line = int(re.search(r"\+(\d+)", l).group(1)) - 1
        elif f and f.endswith(".rs") and (start / f).exists():
            if l.startswith("+") or l.startswith("-"):
                src = (start / f).read_text(errors="replace").splitlines()
                for i in range(min(line if l.startswith("-") else line, len(src) - 1), -1, -1):
                    m = ITEM.match(src[i])
                    if m:
                        names.add(f"{m.group(1)} ({f})")
                        break
            if not l.startswith("-"):
                line += 1
    return sorted(names)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tasks", type=Path, nargs="+", required=True)
    ap.add_argument("--repo", type=Path, required=True)
    ap.add_argument("--verus-dir", type=Path, required=True)
    ap.add_argument("--out-dir", type=Path, required=True)
    ap.add_argument("--threads", type=int, default=32)
    a = ap.parse_args()
    a.out_dir.mkdir(parents=True, exist_ok=True)
    env = env_for(a.verus_dir)
    for t in a.tasks:
        if (a.out_dir / f"{t.name}.json").exists():
            continue
        meta = json.loads((t / "task.json").read_text())
        rec = {"task": t.name, "targets": {}}
        with tempfile.TemporaryDirectory(prefix="impact_", dir=a.out_dir) as td:
            td = Path(td)
            checkout(a.repo, meta["parent"], td / "parent", None)
            checkout(a.repo, meta["parent"], td / "start", t / "start.patch")
            rec["changed_definitions"] = changed_definitions(td / "start", t / "start.patch")
            for target in sorted(meta["failing_units"]):
                r = {}
                for side in ("parent", "start"):
                    r[side] = run_logged(td / side, target, td / f"log_{side}_{target}", env, a.threads)
                A, B = load_fps(td / f"log_parent_{target}"), load_fps(td / f"log_start_{target}")
                both = sorted(set(A) & set(B))
                r["functions"] = len(B)
                r["new"] = sorted(k for k in B if k not in A)
                r["exact_changed"] = sorted(k for k in both if A[k][0] != B[k][0])
                r["sliced_changed"] = sorted(k for k in both if A[k][1] != B[k][1])
                rec["targets"][target] = r
                print(t.name, target, {s: r[s] for s in ("parent", "start")}, "functions", len(B),
                      "exact_changed", len(r["exact_changed"]), "sliced_changed", len(r["sliced_changed"]),
                      "new", len(r["new"]), flush=True)
        (a.out_dir / f"{t.name}.json").write_text(json.dumps(rec, indent=1))
        write_md(rec, a.out_dir / f"{t.name}.md")


def short(k: str) -> str:
    mod, name = k.split("::", 1)
    return f"{name}  [{mod}]"


def write_md(rec: dict, path: Path, cap: int = 60) -> None:
    out = ["# Impact of the upstream change\n",
           "Computed from the green parent commit and this start state (no fix is known).\n",
           "## Definitions whose text the upstream change edited\n"]
    out += [f"- {d}\n" for d in rec["changed_definitions"]] or ["- (none found)\n"]
    for target, r in rec["targets"].items():
        ch = sorted(set(r["sliced_changed"]) | set(r["new"]))
        out.append(f"\n## Target `{target}`: {len(ch)} of {r['functions']} verified functions have a changed "
                   "or new SMT query (dependency-sliced)\n\n"
                   "Functions not listed here have exactly the same sliced query as on the green parent, "
                   "so they still verify; repairs are needed only among the listed ones (or in code they call).\n\n")
        out += [f"- {short(k)}\n" for k in ch[:cap]]
        if len(ch) > cap:
            out.append(f"- ... and {len(ch) - cap} more\n")
    path.write_text("".join(out))


if __name__ == "__main__":
    main()
