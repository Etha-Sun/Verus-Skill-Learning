#!/bin/bash
# For each commit: verify it as is (baseline), then verify it with its proof
# edits to pre-existing functions reverted (replay.py). Appends JSON lines.
# Usage: replay_seq.sh RUN_DIR WORKTREE COMMITS_FILE OUT_JSONL
set -u
RUN=$1; WT=$2; COMMITS=$3; OUT=$4
HERE=$(cd "$(dirname "$0")" && pwd)
verify() {  # $1 = log file; prints "exit verified errors compile_errors"
  "$HERE/in_u24.sh" "$RUN" "$WT" cargo dv verify --package ostd --target x86_64-unknown-none > "$1" 2>&1 < /dev/null
  local ec=$?
  local v e c
  v=$(grep -oE "[0-9]+ verified" "$1" | awk '{s+=$1} END{print s+0}')
  e=$(grep -oE "verified, [0-9]+ errors" "$1" | awk '{s+=$2} END{print s+0}')
  c=$(grep -cE "^error(\[E[0-9]+\])?:" "$1")
  echo "$ec $v $e $c"
}
while read -r c; do
  grep -q "\"sha\": \"${c:0:10}\"" "$OUT" 2>/dev/null && continue
  git -C "$WT" checkout -q -f "$c" || continue
  L=$RUN/logs/replay; mkdir -p "$L"
  read -r bec bv be bc <<< "$(verify "$L/${c:0:10}.base.log")"
  rec=$(python3 "$HERE/replay.py" "$WT" "$c" --paths ostd verified_libs)
  sec=-1; sv=0; se=0; sc=0
  if [ "$bec" = 0 ] && ! echo "$rec" | grep -q '"hunks_reverted": 0'; then
    read -r sec sv se sc <<< "$(verify "$L/${c:0:10}.strip.log")"
  fi
  echo "${rec%\}}, \"base_exit\": $bec, \"base_verified\": $bv, \"strip_exit\": $sec, \"strip_verified\": $sv, \"strip_verus_errors\": $se, \"strip_error_lines\": $sc}" >> "$OUT"
  git -C "$WT" checkout -q -f "$c"
done < "$COMMITS"
