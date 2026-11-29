#!/bin/bash
# goto-diff impact predictor for pq-code-package repos (mlkem-native,
# mldsa-native). Builds each harness's goto program at the parent and at the
# start tree (C's code, parent's proofs/cbmc, C's contract annotations
# reverted), inside the Ubuntu 24.04 container, then runs goto-diff.
# Prints "harness affected N | unchanged | buildfail" per harness.
# Usage: goto_impact_pqcp.sh RUN_DIR WORKTREE COMMIT SRC_DIR OUT_FILE [JOBS]
set -u
RUN=$1; WT=$2; C=$3; SRC=$4; OUT=$5; J=${6:-16}
HERE=$(cd "$(dirname "$0")" && pwd)
G=$RUN/tmp_goto_$$; mkdir -p "$G"
cbmc_dir() { local v; v=$(grep -oE 'version = "[0-9.]+"' "$WT/nix/cbmc/default.nix" | head -1 | grep -oE '[0-9.]+')
  [ "$v" = 6.11.0 ] && echo "$RUN/dl/cbmc/6.11.0-u24" || echo "$RUN/dl/cbmc/$v"; }
build() {  # $1 = label
  local P; P=$RUN/dl/gccwrap:$(cbmc_dir)/usr/bin:$RUN/dl/solvers/bin:$RUN/dl/cbmc/litani/usr/libexec/litani:/usr/local/bin:/usr/bin:/bin
  git -C "$WT" clean -fdxq proofs/cbmc
  "$HERE/in_u24.sh" "$RUN" "$WT/proofs/cbmc" env PATH="$P" MLKEM_K=3 MLD_CONFIG_PARAMETER_SET=65 bash -c '
    for d in */; do d=${d%/}; ls $d/*harness.c >/dev/null 2>&1 && echo $d; done |
    xargs -P '"$J"' -I{} sh -c "cd {} && make -B goto > /dev/null 2>&1 && f=\$(ls gotos/*/*/*harness*.goto gotos/*harness*.goto 2>/dev/null | sort | tail -1) && [ -n \"\$f\" ] && cp \$f '"$G"'/{}.'"$1"'.goto"' < /dev/null
}
GD() { "$HERE/in_u24.sh" "$RUN" "$RUN" "$(cbmc_dir)/usr/bin/goto-diff" "$@" < /dev/null; }
git -C "$WT" checkout -q -f "$C^1"; build parent
python3 "$HERE/revert_c_contracts.py" "$WT" "$C" proofs/cbmc "$SRC" > /dev/null
build child
for d in "$WT"/proofs/cbmc/*/; do
  h=$(basename "$d"); ls "$d"/*harness.c >/dev/null 2>&1 || continue
  if [ ! -f "$G/$h.parent.goto" ] || [ ! -f "$G/$h.child.goto" ]; then echo "$h buildfail"; continue; fi
  n=$(GD "$G/$h.parent.goto" "$G/$h.child.goto" 2>/dev/null | awk '/^(new|modified|deleted) functions:/{s=1;next} s && /^ /{c++} END{print c+0}')
  [ "$n" -gt 0 ] && echo "$h affected $n" || echo "$h unchanged"
done > "$OUT"
git -C "$WT" checkout -q -f "$C"; rm -rf "$G"
