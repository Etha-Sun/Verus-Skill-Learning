#!/usr/bin/env python3
"""Compiler-derived file dependencies of each CBMC harness at one commit.

Checks out COMMIT in WORKTREE, asks `make -n _goto` in every proof directory
for its goto-cc compile commands, turns each into `gcc -MM` with the same
-I/-D/-include flags, and prints JSON {harness: [repo-relative files]}: the
compiled .c files plus their full header closure.

Usage: cbmc_deps.py WORKTREE COMMIT PROOFS_SUBDIR > deps.json
"""
import json, os, re, shlex, subprocess, sys
from concurrent.futures import ThreadPoolExecutor

wt, commit, sub = sys.argv[1:4]
subprocess.run(["git", "-C", wt, "checkout", "-q", "-f", commit], check=True)
subprocess.run(["git", "-C", wt, "submodule", "update", "-q", "--init", "--recursive"], check=True)
root = os.path.join(wt, sub)
KEEP = re.compile(r"^(-I|-D|-U|-include$|-isystem$|-nostdinc$|-m32$|-m64$)")

def deps_for(d):
    out = subprocess.run(["make", "-n", "_goto"], cwd=os.path.join(root, d), capture_output=True,
                         text=True, env=dict(os.environ, MLKEM_K="3")).stdout
    files = set()
    for cmd in re.findall(r"goto-cc ([^']*)", out):
        args = shlex.split(cmd)
        srcs = [a for a in args if a.endswith(".c") and os.path.exists(a)]
        if not srcs:
            continue
        flags, i = [], 0
        while i < len(args):
            a = args[i]
            if a in ("-include", "-isystem"):
                flags += [a, args[i + 1]]; i += 2; continue
            if KEEP.match(a):
                flags.append(a)
            i += 1
        r = subprocess.run(["gcc", "-MM", "-fcf-protection=none", *flags, *srcs],
                           capture_output=True, text=True)
        for tok in r.stdout.replace("\\\n", " ").split():
            if tok.endswith(":"):
                continue
            p = os.path.realpath(tok)
            if p.startswith(os.path.realpath(wt) + "/"):
                files.add(os.path.relpath(p, os.path.realpath(wt)))
    return d, sorted(files)

dirs = [d for d in sorted(os.listdir(root))
        if os.path.isfile(os.path.join(root, d, "Makefile")) and
        (os.path.exists(os.path.join(root, d, "cbmc-proof.txt")) or
         any(f.endswith("harness.c") for f in os.listdir(os.path.join(root, d))))]
with ThreadPoolExecutor(32) as ex:
    print(json.dumps(dict(ex.map(deps_for, dirs))))
