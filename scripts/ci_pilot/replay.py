#!/usr/bin/env python3
"""Proof-breakage replay for one commit of a Verus repository.

For commit C with first parent P, build the tree "C without its proof edits":
C's files, except that every zero-context diff hunk that only touches proof
lines of functions already present in P is reverted to P's text. If that tree
still verifies, the old proofs survived the change; if not, the change broke
them and the commit's proof edits were needed.

The script only rewrites files in WORKTREE (which it checks out at C first)
and prints a JSON record; the caller runs the verifier.

Usage: replay.py WORKTREE COMMIT [--paths P ...] [--base REV]
"""
import argparse
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from churn import HUNK_RE, classify, git, show  # noqa: E402


def strip_file(repo, parent, sha, path):
    old, new = show(repo, parent, path), show(repo, sha, path)
    if "verus!" not in old and "verus!" not in new:
        return None, 0, 0
    ol, oo = classify(old)
    nl, no = classify(new)
    old_lines, new_lines = old.split("\n"), new.split("\n")
    old_fns = set(x for x in oo if x)
    out, pos, reverted, lines = [], 0, 0, 0
    for line in git(repo, "diff", "-U0", "--no-renames", parent, sha, "--", path).splitlines():
        m = HUNK_RE.match(line)
        if not m:
            continue
        a, an = int(m.group(1)), int(m.group(2) if m.group(2) is not None else 1)
        b, bn = int(m.group(3)), int(m.group(4) if m.group(4) is not None else 1)
        dl = [i for i in range(a - 1, a - 1 + an) if ol[i] != "blank"]
        al = [i for i in range(b - 1, b - 1 + bn) if nl[i] != "blank"]
        if not dl and not al:
            continue
        proof_only = all(ol[i] == "proof" for i in dl) and all(nl[i] == "proof" for i in al)
        existing = bool(dl) or all(no[i] in old_fns for i in al)
        if not (proof_only and existing):
            continue
        start = b - 1 if bn else b  # with bn == 0 the hunk sits after new line b
        out.extend(new_lines[pos:start])
        out.extend(old_lines[a - 1:a - 1 + an] if an else [])
        pos = start + bn
        reverted += 1; lines += len(dl) + len(al)
    if not reverted:
        return None, 0, 0
    out.extend(new_lines[pos:])
    return "\n".join(out), reverted, lines


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("worktree")
    ap.add_argument("commit")
    ap.add_argument("--paths", nargs="*", default=["."])
    ap.add_argument("--base", help="previous verified point (default: first parent)")
    a = ap.parse_args()
    repo = a.worktree
    parent = git(repo, "rev-parse", a.base or f"{a.commit}^1").strip()
    subprocess.run(["git", "-C", repo, "checkout", "-q", "-f", a.commit], check=True)
    rec = {"sha": a.commit[:10], "files": [], "hunks_reverted": 0, "proof_lines_reverted": 0}
    names = git(repo, "diff", "--name-status", "--no-renames", parent, a.commit, "--", *a.paths)
    for row in names.splitlines():
        st, path = row.split("\t", 1)
        if st != "M" or not path.endswith(".rs"):
            continue
        text, n, lines = strip_file(repo, parent, a.commit, path)
        if text is None:
            continue
        with open(os.path.join(repo, path), "w") as f:
            f.write(text)
        rec["files"].append(path)
        rec["hunks_reverted"] += n; rec["proof_lines_reverted"] += lines
    print(json.dumps(rec))


if __name__ == "__main__":
    main()
