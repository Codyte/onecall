#!/usr/bin/env bash
# A/B: same task under arm A (one question per call) and arm B (one call per layer).
# Usage: run.sh <repo-dir> [runs] [model]. Sequential; results in out-<arm><run>.json here.
AB="$(cd "$(dirname "$0")" && pwd)"
REPO="${1:?repo dir}"; RUNS="${2:-2}"; MODEL="${3:-claude-opus-5}"
cd "$REPO" || exit 1
for run in $(seq 1 "$RUNS"); do
  for arm in A B; do
    claude -p "$(cat "$AB/task.txt" "$AB/arm$arm.txt")" --output-format json \
      --setting-sources project --no-session-persistence --model "$MODEL" \
      --allowedTools Bash --disallowedTools Edit Write PowerShell Agent \
      > "$AB/out-$arm$run.json" 2> "$AB/err-$arm$run.txt"
    echo "$arm$run exit=$?"
  done
done
python "$AB/report.py"
