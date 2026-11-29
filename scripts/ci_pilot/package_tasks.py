#!/usr/bin/env python3
"""Package replayed breaks as benchmark task instances (one directory each).

A task is: repo at commit C with C's proof edits reverted (the "start"
state a CI sees), a pinned toolchain, the failing check units, and the
human proof update as reference. Files per task:
  task.json       metadata (source, commit, parent, toolchain, kind, failing units)
  start.patch     parent..start (code change only; what the agent must cope with)
  reference.patch start..C (the human proof repair)

Usage:
  package_tasks.py anvil REPO REPLAY_JSONL_GLOB OUT_DIR
  package_tasks.py cbmc-s2n REPO RESULTS_DIR COMMITS OUT_DIR
  package_tasks.py cbmc-mlkem REPO RESULTS_DIR COMMITS OUT_DIR
"""
import glob, json, os, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))

def git(repo, *a, **kw):
    return subprocess.run(["git", "-C", repo, *a], capture_output=True, text=True, errors="replace", **kw).stdout

def start_tree(repo, sha, how, how_paths=("src",), base=None):
    """Return a temporary worktree holding the start state of commit sha."""
    wt = tempfile.mkdtemp(prefix="pkg_")
    subprocess.run(["git", "-C", repo, "worktree", "add", "-q", "--detach", wt, sha], check=True)
    if how == "anvil":
        subprocess.run([sys.executable, f"{HERE}/replay.py", wt, sha, "--paths", *how_paths,
                        *(["--base", base] if base else [])], check=True, capture_output=True)
    elif how == "cbmc-s2n":
        subprocess.run(["git", "-C", wt, "checkout", "-q", f"{sha}^1", "--", "tests/cbmc"], check=True)
    elif how in ("cbmc-mlkem", "cbmc-mldsa"):
        subprocess.run([sys.executable, f"{HERE}/revert_c_contracts.py", wt, sha, "proofs/cbmc", how.split("-")[1]], check=True, capture_output=True)
    return wt

def diffs(repo, sha, wt, base=None):
    subprocess.run(["git", "-C", wt, "add", "-A"], check=True)
    start = git(wt, "diff", "--cached", base or f"{sha}^1")
    ref = git(wt, "diff", "--cached", "-R", sha)  # start -> C
    return start, ref

def write(out, tid, meta, start, ref):
    d = os.path.join(out, tid); os.makedirs(d, exist_ok=True)
    json.dump(meta, open(f"{d}/task.json", "w"), indent=1)
    open(f"{d}/start.patch", "w").write(start)
    open(f"{d}/reference.patch", "w").write(ref)

def cleanup(repo, wt):
    subprocess.run(["git", "-C", repo, "worktree", "remove", "--force", wt], capture_output=True)

def anvil(repo, pattern, out, verus="0.2025.11.30.840fa61", rust="1.91.0", source="anvil", paths="src",
          prop="liveness/safety of k8s controllers (not security)", check="./build.sh <target>.rs per .github/workflows/ci.yml"):
    ok = lambda d: all(v[0] == 0 for v in d.values())
    n = 0
    for f in glob.glob(pattern):
        for line in open(f):
            r = json.loads(line)
            if r["strip"] is None or not ok(r["base"]) or ok(r["strip"]):
                continue
            sha = git(repo, "rev-parse", r["sha"]).strip()
            kind = "verification" if any(v[2] > 0 for v in r["strip"].values()) else "compile"
            fails = {k: {"verus_errors": v[2], "error_lines": v[3]} for k, v in r["strip"].items() if v[0] != 0}
            bp = git(repo, "rev-parse", r["base_point"]).strip() if r.get("base_point") else None
            wt = start_tree(repo, sha, "anvil", tuple(paths.split(",")), bp)
            start, ref = diffs(repo, sha, wt, bp); cleanup(repo, wt)
            meta = {"source": source, "property": prop,
                    "commit": sha, "parent": bp or git(repo, "rev-parse", f"{sha}^1").strip(),
                    "toolchain": {"verus": verus, "rust": rust},
                    "check": check,
                    "kind": kind, "failing_units": fails,
                    "date": git(repo, "log", "-1", "--format=%ad", "--date=short", sha).strip()}
            write(out, f"{source}-{r['sha'][:10]}", meta, start, ref); n += 1
    print(source, "tasks", n)

def cbmc(src, repo, res, commits, out):
    load = lambda p: dict(l.split()[:2] for l in open(p) if l.strip()) if os.path.exists(p) else None
    n = 0
    for c in open(commits).read().split():
        s = c[:10]
        st, ba = load(f"{res}/{s}.strip.results"), load(f"{res}/{s}.base.results")
        if st is None or ba is None:
            continue
        pdir = "tests/cbmc/proofs" if src == "cbmc-s2n" else "proofs/cbmc"
        existed = set(git(repo, "ls-tree", "-d", "--name-only", f"{c}^1:{pdir}").split())
        # a harness that did not exist at the parent is a newly added proof, not a break
        broken = {h: st.get(h, "missing") for h, v in ba.items()
                  if v == "SUCCESS" and st.get(h) not in ("SUCCESS", "TIMEOUT") and h in existed}
        if not broken:
            continue
        vals = set(broken.values())
        kind = "verification" if "FAILURE" in vals else ("config" if vals <= {"CONFIGFAIL"} else "build")
        wt = start_tree(repo, c, src)
        start, ref = diffs(repo, c, wt); cleanup(repo, wt)
        meta = {"source": src, "property": "memory safety / absence of UB (CBMC)",
                "commit": c, "parent": git(repo, "rev-parse", f"{c}^1").strip(),
                "toolchain": "cbmc " + open(f"{res}/{s}.base.meta").read().strip().replace("cbmc ", "").replace("-u24", "") if os.path.exists(f"{res}/{s}.base.meta") else "cbmc 6.11.0",
                "check": "run-cbmc-proofs.py --no-coverage", "kind": kind, "failing_units": broken,
                "date": git(repo, "log", "-1", "--format=%ad", "--date=short", c).strip()}
        write(out, f"{src}-{s}", meta, start, ref); n += 1
    print(src, "tasks", n)

mode = sys.argv[1]
if mode == "anvil":
    anvil(*sys.argv[2:])
else:
    cbmc(mode, *sys.argv[2:6])
