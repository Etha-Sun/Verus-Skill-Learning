#!/bin/bash
# goto-diff impact predictor for s2n-tls CBMC harnesses.
# For commit C, build every harness's linked goto program twice: at the
# parent, and at "C's code with the parent's proofs" (the strip tree, i.e.
# what a CI sees before anyone repairs proofs). A harness is predicted
# affected iff goto-diff reports any new, modified or deleted function, or
# its goto program fails to build. Prints "harness affected|unchanged|buildfail".
# Usage: goto_impact.sh WORKTREE COMMIT CBMC_ROOT OUT_FILE [JOBS]
set -u
WT=$1; C=$2; D=$3; OUT=$4; J=${5:-16}
export PATH=$D/6.2.0/usr/bin:$D/litani/usr/libexec/litani:$D/venv/bin:$PATH
G=$(mktemp -d)
build() {  # $1 = label
  local P=$WT/tests/cbmc/proofs
  git -C "$WT" clean -fdxq tests/cbmc/proofs  # no stale goto files from the previous build
  ls -d "$P"/*/ | while read -r d; do [ -f "$d/cbmc-proof.txt" ] && basename "$d"; done |
  xargs -P "$J" -I{} sh -c 'cd "$0/{}" && make -B goto > /dev/null 2>&1 && f=$(ls gotos/{}_harness.c0*.goto 2>/dev/null | sort | tail -1); [ -n "$f" ] && cp "$f" "$1/{}.$2.goto"' "$P" "$G" "$1"
}
git -C "$WT" checkout -q -f "$C^1" && git -C "$WT" submodule update -q --init --recursive
v=$(grep -oE 'cbmc-version: *"?[0-9.]+' "$WT/.github/workflows/proof_ci_resources/config.yaml" | grep -oE '[0-9.]+$')
export PATH=$D/$v/usr/bin:$PATH
build parent
git -C "$WT" checkout -q -f "$C" && git -C "$WT" submodule update -q --init --recursive
git -C "$WT" checkout -q "$C^1" -- tests/cbmc
build child
for d in "$WT"/tests/cbmc/proofs/*/; do
  h=$(basename "$d"); [ -f "$d/cbmc-proof.txt" ] || continue
  if [ ! -f "$G/$h.parent.goto" ] || [ ! -f "$G/$h.child.goto" ]; then echo "$h buildfail"; continue; fi
  n=$(timeout 600 goto-diff "$G/$h.parent.goto" "$G/$h.child.goto" 2>/dev/null |
      awk '/^(new|modified|deleted) functions:/{s=1;next} s && /^ /{c++} END{print c+0}')
  [ "$n" -gt 0 ] && echo "$h affected $n" || echo "$h unchanged"
done > "$OUT"
git -C "$WT" checkout -q -f "$C"
rm -rf "$G"
