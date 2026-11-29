#!/bin/bash
# s2n-tls CBMC replay. For each commit C that changes both tests/cbmc and
# library code: (strip) C's library code with tests/cbmc taken from the
# parent; (base) C as is. Runs every CBMC proof in both trees with the CBMC
# version pinned in C's own proof_ci config. One summary line per proof.
# Usage: replay_cbmc_s2n.sh WORKTREE COMMITS_FILE OUT_DIR CBMC_ROOT [JOBS]
set -u
WT=$1; COMMITS=$2; OUT=$3; D=$4; J=${5:-32}
mkdir -p "$OUT"
run() {  # $1 = label
  local v
  local v; v=$(grep -oE 'cbmc-version: *"?[0-9.]+' "$WT/.github/workflows/proof_ci_resources/config.yaml" 2>/dev/null | grep -oE '[0-9.]+$')
  [ -d "$D/$v" ] || { echo "no cbmc $v" > "$1.err"; return; }
  ( cd "$WT/tests/cbmc/proofs" && git -C "$WT" clean -fdxq tests/cbmc/proofs >/dev/null 2>&1
    PATH=$D/$v/usr/bin:$D/litani/usr/libexec/litani:$D/venv/bin:$PATH \
    timeout 7200 python3 run-cbmc-proofs.py -j "$J" --no-coverage > "$1.run.log" 2>&1
    # A proof whose Makefile no longer configures (e.g. it names a deleted
    # source file) aborts the whole run: record it and run the others.
    bad=$(sed -n '/Failed to configure the following proofs/,$p' "$1.run.log" | grep -oE "proofs/[A-Za-z0-9_]+$" | sed 's|proofs/||')
    if [ -n "$bad" ]; then
      echo "$bad" > "$1.configfail"
      ok=$(for d in */; do d=${d%/}; [ -f "$d/cbmc-proof.txt" ] && ! echo "$bad" | grep -qx "$d" && echo "$d"; done)
      git -C "$WT" clean -fdxq tests/cbmc/proofs >/dev/null 2>&1
      PATH=$D/$v/usr/bin:$D/litani/usr/libexec/litani:$D/venv/bin:$PATH \
      timeout 7200 python3 run-cbmc-proofs.py -j "$J" --no-coverage -p $ok > "$1.run2.log" 2>&1
    fi )
  collect "$1"
  [ -f "$1.configfail" ] && while read -r b; do sed -i "s/^$b noresult$/$b CONFIGFAIL/" "$1.results"; done < "$1.configfail"
  echo "cbmc $v" > "$1.meta"
}
collect() {  # $1 = label; one line per proof: name status failed_properties
  for d in "$WT"/tests/cbmc/proofs/*/; do
    [ -f "$d/cbmc-proof.txt" ] || continue
    local p x s f; p=$(basename "$d"); x="$d/logs/result.xml"
    if [ ! -f "$x" ]; then echo "$p noresult"; continue; fi
    s=$(grep -oE "<cprover-status>[A-Z]+" "$x" | tail -1 | sed 's/.*>//')
    f=$(grep -c 'status="FAILURE"' "$d/logs/property.xml" 2>/dev/null)
    echo "$p ${s:-ERROR} ${f:-0}"
  done > "$1.results"
}
[ "${COLLECT_ONLY:-}" ] && { collect "$COLLECT_ONLY"; exit 0; }
while read -r c; do
  s=${c:0:10}
  [ -f "$OUT/$s.base.results" ] && continue
  git -C "$WT" checkout -q -f "$c" && git -C "$WT" submodule update -q --init --recursive
  git -C "$WT" checkout -q "$c^1" -- tests/cbmc
  git -C "$WT" diff --cached --stat > "$OUT/$s.strip.diffstat"
  [ -f "$OUT/$s.strip.results" ] || run "$OUT/$s.strip"
  git -C "$WT" checkout -q -f "$c"
  run "$OUT/$s.base"
done < "$COMMITS"
echo done > "$OUT/DONE"
