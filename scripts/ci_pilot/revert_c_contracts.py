#!/usr/bin/env python3
"""Revert CBMC proof edits of commit C in WORKTREE (checked out at C).

Proof edits = everything under PROOF_DIR, plus diff hunks in C sources whose
changed lines all lie inside CBMC contract annotations (`__contract__(...)`,
`__loop__(...)`, as used by mlkem-native). Prints a JSON record.

Usage: revert_c_contracts.py WORKTREE COMMIT PROOF_DIR SRC_DIR
"""
import json, re, subprocess, sys

HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
MACRO_RE = re.compile(r"__(contract|loop)__\s*\(")

def git(repo, *a):
    return subprocess.run(["git", "-C", repo, *a], capture_output=True, text=True, errors="replace").stdout

def labels(text):
    out, depth = [], 0
    for line in text.split("\n"):
        inside = depth > 0
        m = MACRO_RE.search(line)
        if m and depth == 0:
            inside = True
            seg = line[m.end() - 1:]
        else:
            seg = line if depth > 0 else ""
        for ch in seg:
            if ch == "(": depth += 1
            elif ch == ")": depth = max(0, depth - 1)
        out.append("proof" if inside else ("blank" if not line.strip() else "code"))
    return out

def main():
    wt, c, proof_dir, src_dir = sys.argv[1:5]
    parent = git(wt, "rev-parse", f"{c}^1").strip()
    subprocess.run(["git", "-C", wt, "checkout", "-q", "-f", c], check=True)
    subprocess.run(["git", "-C", wt, "checkout", "-q", parent, "--", proof_dir], check=True)
    rec = {"sha": c[:10], "hunks_reverted": 0, "lines_reverted": 0,
           "proof_dir_files": len(git(wt, "diff", "--name-only", parent, c, "--", proof_dir).split())}
    for row in git(wt, "diff", "--name-status", "--no-renames", parent, c, "--", src_dir).splitlines():
        st, path = row.split("\t", 1)
        if st != "M" or not re.search(r"\.[ch]$", path):
            continue
        old, new = git(wt, "show", f"{parent}:{path}"), git(wt, "show", f"{c}:{path}")
        ol, nl = labels(old), labels(new)
        O, N = old.split("\n"), new.split("\n")
        out, pos, n = [], 0, 0
        for line in git(wt, "diff", "-U0", "--no-renames", parent, c, "--", path).splitlines():
            m = HUNK_RE.match(line)
            if not m: continue
            a, an = int(m.group(1)), int(m.group(2) if m.group(2) is not None else 1)
            b, bn = int(m.group(3)), int(m.group(4) if m.group(4) is not None else 1)
            dl = [i for i in range(a-1, a-1+an) if ol[i] != "blank"]
            al = [i for i in range(b-1, b-1+bn) if nl[i] != "blank"]
            if not dl and not al: continue
            if not (all(ol[i] == "proof" for i in dl) and all(nl[i] == "proof" for i in al)): continue
            start = b - 1 if bn else b
            out.extend(N[pos:start]); out.extend(O[a-1:a-1+an] if an else []); pos = start + bn
            n += 1; rec["lines_reverted"] += len(dl) + len(al)
        if n:
            out.extend(N[pos:])
            open(f"{wt}/{path}", "w").write("\n".join(out))
            rec["hunks_reverted"] += n
    print(json.dumps(rec))

main()
