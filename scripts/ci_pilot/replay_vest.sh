#!/bin/bash
# Vest replay (vest_lib, CI matrix entry vest_lib-std). For each "COMMIT VERSION"
# line: verify the start tree (proof edits to existing functions reverted by
# replay.py) and the commit as is, with the Verus release the commit pins.
# Runs inside the Ubuntu 24.04 container (releases need glibc 2.38+).
# Usage: replay_vest.sh RUN_DIR WORKTREE COMMITS_FILE OUT_JSONL
set -u
RUN=$1; WT=$2; COMMITS=$3; OUT=$4
HERE=$(cd "$(dirname "$0")" && pwd)
L=$RUN/logs/replay_vest; mkdir -p "$L"
verify() {  # $1 log, $2 version
  local V=$RUN/dl/verus-vest/$2/verus-x86-linux
  local tc; tc=$(python3 -c "import json;print(json.load(open('$V/version.json'))['verus']['toolchain'].split()[0])")
  rm -rf "$WT/target"
  "$HERE/in_u24.sh" "$RUN" "$WT" env PATH="$V:$HOME/.cache/verus-skill/cargo/bin:/usr/bin:/bin" RUSTUP_TOOLCHAIN="$tc" \
    timeout 5400 cargo verus verify -p vest_lib -- --expand-errors > "$1" 2>&1 < /dev/null
  local ec=$?
  local v e c
  v=$(grep -oE "[0-9]+ verified" "$1" | awk '{s+=$1} END{print s+0}')
  e=$(grep -oE "verified, [0-9]+ errors" "$1" | awk '{s+=$2} END{print s+0}')
  c=$(grep -cE "^error(\[E[0-9]+\])?:" "$1")
  echo "$ec $v $e $c"
}
while read -r c ver; do
  grep -q "\"sha\": \"${c:0:10}\"" "$OUT" 2>/dev/null && continue
  rec=$(python3 "$HERE/replay.py" "$WT" "$c" --paths vest_lib) || continue
  sec=-1; sv=0; se=0; sc=0; bec=-1; bv=0; be=0; bc=0
  if ! echo "$rec" | grep -q '"hunks_reverted": 0'; then
    read -r sec sv se sc <<< "$(verify "$L/${c:0:10}.strip.log" "$ver")"
    git -C "$WT" checkout -q -f "$c"
    read -r bec bv be bc <<< "$(verify "$L/${c:0:10}.base.log" "$ver")"
  fi
  echo "${rec%\}}, \"verus\": \"$ver\", \"strip\": [$sec, $sv, $se, $sc], \"base\": [$bec, $bv, $be, $bc]}" >> "$OUT"
  git -C "$WT" checkout -q -f "$c"
done < "$COMMITS"
echo done > "$OUT.done"
