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

This script spends API money when run without --dry-run. Ask first.
"""
from __future__ import annotations

import argparse, json, os, re, shutil, signal, subprocess, sys, time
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


def write_tools(ws: Path, verus_dir: Path, scoped: bool) -> None:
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
        'eval "$line $*"\n')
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


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tasks", type=Path, nargs="+", required=True, help="task directories")
    ap.add_argument("--repo", type=Path, required=True)
    ap.add_argument("--verus-dir", type=Path, required=True)
    ap.add_argument("--out-dir", type=Path, required=True)
    ap.add_argument("--conditions", nargs="+", default=["full", "scoped", "impact"])
    ap.add_argument("--impact-dir", type=Path, help="per-task IMPACT.md files (impact condition)")
    ap.add_argument("--budget", type=int, default=3600)
    ap.add_argument("--dry-run", action="store_true", help="build workspaces and gate only, no agent")
    a = ap.parse_args()
    for t in a.tasks:
        for cond in a.conditions:
            edir = a.out_dir / cond / t.name
            if (edir / "result.json").exists():
                continue
            shutil.rmtree(edir, ignore_errors=True); edir.mkdir(parents=True)
            ws = edir / "workspace"
            meta = make_start(t, a.repo, ws)
            shutil.copytree(ws, edir / "start", ignore=shutil.ignore_patterns("target"))
            targets = sorted(meta["failing_units"])
            (ws / "TASK.md").write_text("Targets that must verify:\n" + "".join(f"- .ci_tools/verify.sh {x}\n" for x in targets))
            (ws / "AGENTS.md").write_text(PROMPT)
            if cond == "impact" and a.impact_dir and (a.impact_dir / f"{t.name}.md").exists():
                shutil.copy(a.impact_dir / f"{t.name}.md", ws / "IMPACT.md")
            write_tools(ws, a.verus_dir, cond != "full")
            res = {"task": t.name, "condition": cond, "dry_run": a.dry_run}
            if not a.dry_run:
                raise SystemExit("agent launch not wired yet: reuse e2e_codex.py's Codex command and sandbox_prefix; ask before spending")
            res["gate_errors"] = gate(edir / "start", ws)[:10]
            (edir / "result.json").write_text(json.dumps(res, indent=1))
            print(json.dumps(res))


if __name__ == "__main__":
    main()
