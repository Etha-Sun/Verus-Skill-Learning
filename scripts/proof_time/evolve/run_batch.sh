#!/usr/bin/env bash
# Run run.py on every prepared task dir under OUT, JOBS tasks at a time.
# usage: run_batch.sh OUT ITERATIONS [JOBS]
# Needs DEEPSEEK_API_KEY in the environment and the OpenEvolve venv in OE_PY
# (default ~/.cache/verus-skill/venvs/openevolve/bin/python).
set -u
OUT=$1; ITERS=$2; JOBS=${3:-5}
HERE=$(cd "$(dirname "$0")" && pwd)
PY=${OE_PY:-$HOME/.cache/verus-skill/venvs/openevolve/bin/python}
one() {
  td=$1
  [ -f "$td/task.json" ] || return 0
  # done = full trace; a killed run still writes best/, so do not use that
  if [ -f "$td/trace.jsonl" ] && [ "$(wc -l < "$td/trace.jsonl")" -ge "$ITERS" ]; then
    echo "skip $(basename "$td") (done)"; return 0
  fi
  ( cd "$td" && timeout 14400 "$PY" "$HERE/run.py" seeds/human.rs "$HERE/evaluator.py" \
      --config config.yaml --output "$td/oe_out" --iterations "$ITERS" > "$td/run.log" 2>&1 )
  echo "$(basename "$td") exit=$?"
}
export -f one; export HERE PY ITERS
ls -d "$OUT"/*/ | xargs -P "$JOBS" -I{} bash -c 'one "${1%/}"' _ {}
