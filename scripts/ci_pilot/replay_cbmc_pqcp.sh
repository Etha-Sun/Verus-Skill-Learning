#!/bin/bash
# CBMC replay for pq-code-package repos (mlkem-native, mldsa-native; set SRC_DIR=mldsa for the latter).
# proofs/cbmc and CBMC contract annotations in mlkem/src reverted to the
# parent (revert_c_contracts.py); (base) C as is. Proofs run inside the
# Ubuntu 24.04 container (CBMC 6.11 + bitwuzla/cvc5/z3 need glibc 2.38+).
# Usage: replay_cbmc_mlkem.sh RUN_DIR WORKTREE COMMITS_FILE OUT_DIR [JOBS]
set -u
RUN=$1; WT=$2; COMMITS=$3; OUT=$4; J=${5:-48}
HERE=$(cd "$(dirname "$0")" && pwd)
# CBMC version comes from the commit's own nix/cbmc/default.nix
cbmc_dir() { local v; v=$(grep -oE 'version = "[0-9.]+"' "$WT/nix/cbmc/default.nix" 2>/dev/null | head -1 | grep -oE '[0-9.]+')
  if [ "$v" = 6.11.0 ]; then echo "$RUN/dl/cbmc/6.11.0-u24"; else echo "$RUN/dl/cbmc/$v"; fi; }
mkdir -p "$OUT"
run() {
  local P; P=$RUN/dl/gccwrap:$(cbmc_dir)/usr/bin:$RUN/dl/solvers/bin:$RUN/dl/cbmc/litani/usr/libexec/litani:/usr/local/bin:/usr/bin:/bin
  basename "$(cbmc_dir)" > "$1.meta"
  git -C "$WT" clean -fdxq proofs/cbmc >/dev/null 2>&1
  "$HERE/in_u24.sh" "$RUN" "$WT/proofs/cbmc" env PATH="$P" MLKEM_K=3 MLD_CONFIG_PARAMETER_SET=65 \
    timeout 7200 python3 run-cbmc-proofs.py --summarize --no-coverage -j "$J" > "$1.run.log" 2>&1 < /dev/null
  for d in "$WT"/proofs/cbmc/*/; do
    ls "$d"/*harness.c >/dev/null 2>&1 || continue
    local p x s f; p=$(basename "$d"); x=$(ls "$d"/logs/*/*/result.xml "$d"/logs/result.xml 2>/dev/null | head -1)
    if [ -z "$x" ]; then echo "$p noresult"; continue; fi
    s=$(grep -oE "<cprover-status>[A-Z]+" "$x" | tail -1 | sed 's/.*>//')
    echo "$p ${s:-ERROR}"
  done > "$1.results"
}
while read -r c; do
  s=${c:0:10}
  [ -f "$OUT/$s.base.results" ] && continue
  if [ ! -f "$OUT/$s.strip.results" ]; then
    python3 "$HERE/revert_c_contracts.py" "$WT" "$c" proofs/cbmc "${SRC_DIR:-mlkem}" > "$OUT/$s.revert.json"
    run "$OUT/$s.strip"
  fi
  git -C "$WT" checkout -q -f "$c"
  run "$OUT/$s.base"
done < "$COMMITS"
echo done > "$OUT/DONE"
