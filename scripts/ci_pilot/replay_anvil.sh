#!/bin/bash
# Anvil replay: for each commit that edits proofs of pre-existing functions,
# verify it with those edits reverted (replay.py), then verify it as is.
# Verify targets are the `./build.sh ...` lines of the commit's own ci.yml.
# Needs `verus` (the release the commits pin) and cargo on PATH.
# Usage: replay_anvil.sh WORKTREE COMMITS_FILE OUT_JSONL LOG_DIR
set -u
WT=$1; COMMITS=$2; OUT=$3; LOGS=$4
HERE=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$LOGS"
verify() {  # $1 = log prefix; prints JSON object of per-target results
  local i=0 pids=() names=()
  (cd "$WT/src/deps_hack" && if [ -n "${DEPS_TOOLCHAIN:-}" ]; then rm -rf target; RUSTUP_TOOLCHAIN=$DEPS_TOOLCHAIN cargo build; else cargo build; fi > "$1.deps.log" 2>&1)
  while read -r line; do
    name=$(echo "$line" | awk '{print $2}' | sed 's/\.rs$//')
    names+=("$name")
    (cd "$WT" && timeout 3600 bash -c "$line" > "$1.$name.log" 2>&1; echo "exit $?" >> "$1.$name.log") &
    pids+=($!)
  done < <(grep -vE "^\s*#" "$WT/.github/workflows/ci.yml" | grep -oE "\./build\.sh [^|]*" | sed 's/ *$//' | sort -u)
  wait "${pids[@]}"
  local js="{"
  for n in "${names[@]}"; do
    f="$1.$n.log"
    ec=$(tail -1 "$f" | awk '{print $2}')
    v=$(grep -oE "[0-9]+ verified" "$f" | tail -1 | awk '{print $1+0}')
    e=$(grep -oE "verified, [0-9]+ errors" "$f" | tail -1 | awk '{print $2+0}')
    c=$(grep -cE "^error(\[E[0-9]+\])?:" "$f")
    js="$js\"$n\": [${ec:-99}, ${v:-0}, ${e:-0}, $c], "
  done
  echo "${js%, }}"
}
while read -r c; do
  grep -q "\"sha\": \"${c:0:10}\"" "$OUT" 2>/dev/null && continue
  rec=$(python3 "$HERE/replay.py" "$WT" "$c" --paths src) || continue
  strip=null; base=null
  if ! echo "$rec" | grep -q '"hunks_reverted": 0'; then
    strip=$(verify "$LOGS/${c:0:10}.strip")
    git -C "$WT" checkout -q -f "$c"
    base=$(verify "$LOGS/${c:0:10}.base")
  fi
  echo "${rec%\}}, \"strip\": $strip, \"base\": $base}" >> "$OUT"
  git -C "$WT" checkout -q -f "$c"
done < "$COMMITS"
echo done > "$OUT.done"
