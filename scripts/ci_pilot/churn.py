#!/usr/bin/env python3
"""Per-commit churn of exec / spec / proof lines in a Verus repository.

Heuristic, formatting-based line classifier (assumes rustfmt/verusfmt layout):
each line of a `verus!` file is labelled exec, spec, proof, other or blank.
For every first-parent commit the script labels added lines on the new side
and deleted lines on the old side of a zero-context diff.

Usage: churn.py REPO_DIR OUT_JSONL [--since YYYY-MM-DD] [--paths P ...]
"""
import argparse
import json
import re
import subprocess
import sys

FN_RE = re.compile(
    r"^\s*(?:#\[[^\]]*\]\s*)*(?:pub(?:\([^)]*\))?\s+)?"
    r"(?:(?:open|closed|uninterp|broadcast|axiom|const|unsafe|default|async|extern\s+\"\w+\")\s+)*"
    r"(?:(proof|spec|exec)(?:\([^)]*\))?\s+)?"
    r"(?:(?:const|unsafe)\s+)*fn\s+(\w+)"
)
CLAUSE_RE = re.compile(
    r"^\s*(requires|ensures|recommends|decreases|returns|opens_invariants|"
    r"no_unwind|invariant|invariant_except_break|via|when|default_ensures)\b"
)
LOOP_RE = re.compile(r"^\s*(?:'\w+:\s*)?(while|loop|for)\b")
PROOF_LINE_RE = re.compile(
    r"^\s*(assert\b|assume\b|assert_by|let\s+ghost\b|let\s+tracked\b|reveal\b|"
    r"reveal_with_fuel\b|broadcast\s+use\b|hide\b|proof_decl!|proof_with!|"
    r"use_type_invariant\b|admit\(\)|assert_seqs_equal!|assert_maps_equal!|"
    r"assert_sets_equal!)"
)
COMMENT_RE = re.compile(r"^\s*(//|/\*|\*)")


def indent(line):
    return len(line) - len(line.lstrip(" "))


def classify(text):
    """Return (labels, owning fn names), one per line.

    Labels: exec, spec, proof (proof bodies and annotations), lemma_sig
    (signature and clauses of a proof fn), other, blank, unverified.
    """
    lines = text.split("\n")
    if "verus!" not in text:
        return ["unverified" if l.strip() else "blank" for l in lines], [None] * len(lines)
    labels, owners = [], []
    fn = None  # dict(mode, name, ind, stage) stage: head|clauses|body
    sub = []   # stack of (kind, ind) inside an exec body
    loop_ind = None
    attr = False
    for raw in lines:
        s = raw.strip()
        ind = indent(raw)
        if attr or s.startswith("#[verus_spec"):
            attr = not s.endswith("]")
            labels.append("spec"); owners.append(fn["name"] if fn else None); continue
        if not s:
            labels.append("blank"); owners.append(fn["name"] if fn else None); continue
        if COMMENT_RE.match(raw):
            labels.append("blank"); owners.append(fn["name"] if fn else None); continue
        if fn is None:
            m = FN_RE.match(raw)
            if m:
                mode = m.group(1) or "exec"
                fn = {"mode": mode, "name": m.group(2), "ind": ind, "stage": "head"}
                labels.append("lemma_sig" if mode == "proof" else mode); owners.append(fn["name"])
                if s.endswith("{"):
                    fn["stage"] = "body"
                elif s.endswith(";"):
                    fn = None
                continue
            if PROOF_LINE_RE.match(raw) or s.startswith("broadcast group"):
                labels.append("proof")
            else:
                labels.append("other")
            owners.append(None)
            continue
        owners.append(fn["name"])
        mode = fn["mode"]
        if fn["stage"] in ("head", "clauses"):
            if CLAUSE_RE.match(raw):
                fn["stage"] = "clauses"
            if mode == "proof":
                labels.append("lemma_sig")
            elif fn["stage"] == "clauses":
                labels.append("spec")
            else:
                labels.append(mode)
            if ind <= fn["ind"] and s.endswith("{"):
                fn["stage"] = "body"
            elif ind <= fn["ind"] and s.endswith(";"):
                fn = None
            continue
        # body
        if ind <= fn["ind"] and s.startswith("}"):
            labels.append(mode)
            fn = None; sub = []; loop_ind = None
            continue
        if mode != "exec":
            labels.append(mode); continue
        if sub:
            kind, sind = sub[-1]
            labels.append("proof")
            if ind <= sind and (s.startswith("}") or s.startswith(")")):
                sub.pop()
            continue
        if loop_ind is not None:
            if CLAUSE_RE.match(raw) or ind > loop_ind:
                labels.append("proof")
                if s.endswith("{") and ind <= loop_ind:
                    loop_ind = None
                continue
            loop_ind = None
        if LOOP_RE.match(raw) and not s.endswith("{"):
            loop_ind = ind
            labels.append("exec"); continue
        if re.match(r"^(proof\s*\{|proof!\s*\{)", s):
            labels.append("proof")
            if not s.endswith("}"):
                sub.append(("proof_block", ind))
            continue
        if PROOF_LINE_RE.match(raw):
            labels.append("proof")
            if s.endswith("{") or s.endswith("(") or (s.count("(") > s.count(")")):
                sub.append(("assert", ind))
            continue
        labels.append("exec")
    return labels, owners


def git(repo, *args):
    return subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True,
                          errors="replace").stdout


def show(repo, rev, path):
    return git(repo, "show", f"{rev}:{path}")


HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def commit_stats(repo, sha, parent, paths):
    files = git(repo, "diff", "--name-status", "--no-renames", parent, sha, "--", *paths).splitlines()
    stats = {"add": {}, "del": {}, "files": 0, "verus_files": 0,
             "proof_edit_existing_fn": 0, "exec_edit_existing_fn": 0, "spec_edit_existing_fn": 0}
    for row in files:
        st, path = row.split("\t", 1)
        if not path.endswith(".rs"):
            continue
        stats["files"] += 1
        old = show(repo, parent, path) if st != "A" else ""
        new = show(repo, sha, path) if st != "D" else ""
        ol, oo = classify(old)
        nl, no = classify(new)
        if "verus!" in old or "verus!" in new:
            stats["verus_files"] += 1
        old_fns = set(x for x in oo if x)
        diff = git(repo, "diff", "-U0", "--no-renames", parent, sha, "--", path)
        for line in diff.splitlines():
            m = HUNK_RE.match(line)
            if not m:
                continue
            a, an = int(m.group(1)), int(m.group(2) or 1)
            b, bn = int(m.group(3)), int(m.group(4) or 1)
            for i in range(a - 1, a - 1 + an):
                if i < len(ol) and ol[i] != "blank":
                    stats["del"][ol[i]] = stats["del"].get(ol[i], 0) + 1
                    if ol[i] in ("proof", "exec", "spec"):
                        stats[f"{ol[i]}_edit_existing_fn"] += 1
            for i in range(b - 1, b - 1 + bn):
                if i < len(nl) and nl[i] != "blank":
                    stats["add"][nl[i]] = stats["add"].get(nl[i], 0) + 1
                    if nl[i] in ("proof", "exec", "spec") and no[i] in old_fns:
                        stats[f"{nl[i]}_edit_existing_fn"] += 1
    return stats


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("repo")
    ap.add_argument("out")
    ap.add_argument("--since", default=None)
    ap.add_argument("--paths", nargs="*", default=["."])
    a = ap.parse_args()
    args = ["log", "--first-parent", "--format=%H\t%P\t%ad\t%s", "--date=short"]
    if a.since:
        args.append(f"--since={a.since}")
    rows = git(a.repo, *args).splitlines()
    with open(a.out, "w") as f:
        for n, row in enumerate(rows):
            sha, parents, date, subj = row.split("\t", 3)
            if not parents:
                continue
            st = commit_stats(a.repo, sha, parents.split()[0], a.paths)
            st.update(sha=sha[:10], date=date, subject=subj)
            f.write(json.dumps(st) + "\n")
            if n % 200 == 0:
                print(n, len(rows), file=sys.stderr)


if __name__ == "__main__":
    main()
