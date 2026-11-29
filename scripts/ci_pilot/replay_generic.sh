#!/bin/bash
# Generic Verus replay: for each commit that edits proofs of pre-existing
# functions under PATHS, verify the start tree (those edits reverted by
# replay.py) and the commit as is, with VERIFY_CMD run in the worktree.
# Usage: replay_generic.sh WORKTREE COMMITS_FILE OUT_JSONL LOG_DIR PATHS VERIFY_CMD
set -u
WT=$1; COMMITS=$2; OUT=$3; L=$4; PATHS=$5; CMD=$6
HERE=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$L"
verify() {
  (cd "$WT" && timeout 7200 bash -c "$CMD") > "$1" 2>&1 < /dev/null
  local ec=$? v e c
  v=$(grep -oE "[0-9]+ verified" "$1" | awk '{s+=$1} END{print s+0}')
  e=$(grep -oE "verified, [0-9]+ errors" "$1" | awk '{s+=$2} END{print s+0}')
  c=$(grep -cE "^error(\[E[0-9]+\])?:" "$1")
  echo "$ec $v $e $c"
}
while read -r c; do
  grep -q "\"sha\": \"${c:0:10}\"" "$OUT" 2>/dev/null && continue
  rec=$(python3 "$HERE/replay.py" "$WT" "$c" --paths $PATHS) || continue
  s="null"; b="null"
  if ! echo "$rec" | grep -q '"hunks_reverted": 0'; then
    read -r sec sv se sc <<< "$(verify "$L/${c:0:10}.strip.log")"
    git -C "$WT" checkout -q -f "$c"
    read -r bec bv be bc <<< "$(verify "$L/${c:0:10}.base.log")"
    s="{\"main\": [$sec, $sv, $se, $sc]}"; b="{\"main\": [$bec, $bv, $be, $bc]}"
  fi
  echo "${rec%\}}, \"strip\": $s, \"base\": $b}" >> "$OUT"
  git -C "$WT" checkout -q -f "$c"
done < "$COMMITS"
echo done > "$OUT.done"
