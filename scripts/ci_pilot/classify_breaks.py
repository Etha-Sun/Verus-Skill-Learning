#!/usr/bin/env python3
"""Heuristic split of compile-time proof breaks into mechanical vs substantive.

For each replayed commit that failed at compile time with its proof edits
reverted, look at the reverted proof hunks (old text vs reference text) and
count hunks whose change is a small token edit (<= MAX_TOK tokens changed,
same number of lines or one line added/removed): renames, an extra argument,
a changed path. A commit is "mechanical" if all of its reverted hunks are.

Usage: classify_breaks.py REPO REPLAY_JSONL...
"""
import difflib, json, re, sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from churn import HUNK_RE, classify, git, show
MAX_TOK = 6
TOK = re.compile(r"\w+|[^\w\s]")

def hunks(repo, sha):
    parent = git(repo, "rev-parse", f"{sha}^1").strip()
    for row in git(repo, "diff", "--name-status", "--no-renames", parent, sha, "--", "src").splitlines():
        st, path = row.split("\t", 1)
        if st != "M" or not path.endswith(".rs"):
            continue
        old, new = show(repo, parent, path), show(repo, sha, path)
        ol, oo = classify(old); nl, no = classify(new)
        O, N = old.split("\n"), new.split("\n")
        fns = set(x for x in oo if x)
        for line in git(repo, "diff", "-U0", "--no-renames", parent, sha, "--", path).splitlines():
            m = HUNK_RE.match(line)
            if not m: continue
            a, an = int(m.group(1)), int(m.group(2) if m.group(2) is not None else 1)
            b, bn = int(m.group(3)), int(m.group(4) if m.group(4) is not None else 1)
            dl = [i for i in range(a-1, a-1+an) if ol[i] != "blank"]
            al = [i for i in range(b-1, b-1+bn) if nl[i] != "blank"]
            if not dl and not al: continue
            if not (all(ol[i] == "proof" for i in dl) and all(nl[i] == "proof" for i in al)): continue
            if not (dl or all(no[i] in fns for i in al)): continue
            yield "\n".join(O[a-1:a-1+an]), "\n".join(N[b-1:b-1+bn]), an, bn

def small(o, n, an, bn):
    if abs(an - bn) > 1: return False
    to, tn = TOK.findall(o), TOK.findall(n)
    sm = difflib.SequenceMatcher(a=to, b=tn, autojunk=False)
    changed = sum(max(i2-i1, j2-j1) for tag, i1, i2, j1, j2 in sm.get_opcodes() if tag != "equal")
    return changed <= MAX_TOK

repo = sys.argv[1]
rows = [json.loads(l) for p in sys.argv[2:] for l in open(p)]
ok = lambda d: all(v[0] == 0 for v in d.values())
tot = {"mechanical": 0, "substantive": 0}
for r in rows:
    if r["strip"] is None or not ok(r["base"]) or ok(r["strip"]): continue
    if any(v[2] > 0 for v in r["strip"].values()): continue
    hs = list(hunks(repo, r["sha"]))
    k = sum(small(*h) for h in hs)
    lab = "mechanical" if hs and k == len(hs) else "substantive"
    tot[lab] += 1
    print(r["sha"], lab, f"{k}/{len(hs)} small hunks")
print(tot)
