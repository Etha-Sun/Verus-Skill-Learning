#!/bin/bash
# Build one oss-verify project at a sequence of upstream commits.
# For each commit: a standard plain build (S) and, from the second commit on,
# an append build (A) that keeps unchanged functions at the parent's addresses.
# Usage: build_seq.sh OSSVERIFY_REPO PROJECT REPO_URL COMMITS_FILE WORK_DIR
set -u
OV=$1; PROJ=$2; URL=$3; COMMITS=$4; W=$5
cd "$OV"
i=0; prev=""
while read -r c; do
  for kind in S A; do
    [ "$kind" = A ] && [ -z "$prev" ] && continue
    P=$W/$kind$i
    [ -f "$P/work/manifest.yaml" ] && continue
    rm -rf "$P"; mkdir -p "$P/$PROJ"; cp -r "projects/$PROJ/." "$P/$PROJ/"
    sed -i "s|^repo: .*|repo: $URL#$c|" "$P/$PROJ/project.yaml"
    extra=""; [ "$kind" = A ] && extra="--base-layout $prev"
    uv run oss-verify check --no-shell --build plain --dir "$P/work" --layout-out "$P/layout" $extra "$P/$PROJ" > "$P/build.log" 2>&1
    echo "$kind$i $c exit $?"
  done
  prev=$W/S$i/layout; i=$((i+1))
done < "$COMMITS"
