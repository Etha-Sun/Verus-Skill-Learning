#!/bin/bash
# Replay steps between consecutive verified (green) points. Each line of
# STEPS_FILE is "PREV NEXT"; NEXT is known to verify. The start tree is NEXT
# with every proof edit to functions that existed at PREV reverted to PREV's
# text (replay.py --base PREV). Records the start tree's verification result.
# Usage: replay_steps.sh WORKTREE STEPS_FILE OUT_JSONL LOG_DIR PATHS VERIFY_CMD
set -u
WT=$1; STEPS=$2; OUT=$3; L=$4; PATHS=$5; CMD=$6
HERE=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$L"
while read -r a b; do
  grep -q "\"sha\": \"${b:0:10}\"" "$OUT" 2>/dev/null && continue
  rec=$(python3 "$HERE/replay.py" "$WT" "$b" --base "$a" --paths $PATHS) || continue
  s="null"
  if ! echo "$rec" | grep -q '"hunks_reverted": 0'; then
    f="$L/${b:0:10}.step.log"
    (cd "$WT" && timeout 7200 bash -c "$CMD") > "$f" 2>&1 < /dev/null; ec=$?
    v=$(grep -oE "[0-9]+ verified" "$f" | awk '{s+=$1} END{print s+0}')
    e=$(grep -oE "verified, [0-9]+ errors" "$f" | awk '{s+=$2} END{print s+0}')
    c=$(grep -cE "^error(\[E[0-9]+\])?:" "$f")
    s="{\"main\": [$ec, $v, $e, $c]}"
  fi
  echo "${rec%\}}, \"base_point\": \"${a:0:10}\", \"strip\": $s, \"base\": {\"main\": [0, 0, 0, 0]}}" >> "$OUT"
  git -C "$WT" checkout -q -f "$b"
done < "$STEPS"
echo done > "$OUT.done"
