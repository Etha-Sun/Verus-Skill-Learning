#!/bin/bash
# Verify every commit in COMMITS_FILE as is; print "sha exit verified errors".
# Usage: green_points.sh WORKTREE COMMITS_FILE OUT VERIFY_CMD
set -u
WT=$1; COMMITS=$2; OUT=$3; CMD=$4
while read -r c; do
  grep -q "^${c:0:10} " "$OUT" 2>/dev/null && continue
  git -C "$WT" checkout -q -f "$c"
  log=$(cd "$WT" && timeout 7200 bash -c "$CMD" 2>&1 < /dev/null); ec=$?
  v=$(echo "$log" | grep -oE "[0-9]+ verified" | awk '{s+=$1} END{print s+0}')
  e=$(echo "$log" | grep -oE "verified, [0-9]+ errors" | awk '{s+=$2} END{print s+0}')
  echo "${c:0:10} $ec $v $e" >> "$OUT"
done < "$COMMITS"
