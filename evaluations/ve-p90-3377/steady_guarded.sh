#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
# evaluations/ve-p90-3377/steady_guarded.sh -- 3.136's steady.sh with a floor
# under the board's memory. On JetPack 7.2.1 the full load with the local VLM
# left 119 MB (3.385.D's condition) and the board has no swap. Under FLOOR_MB
# for two samples in a row the local VLM is killed and the window is void,
# rather than leaving a stalled board nobody is beside.
#   bash evaluations/ve-p90-3377/steady_guarded.sh <out-dir>
set -uo pipefail
OUT="${1:?out dir}"; mkdir -p "$OUT"
FLOOR_MB="${FLOOR_MB:-60}"
mem() { awk '/^MemAvailable/{print int($2/1024)}' /proc/meminfo; }
(
  low=0 min=999999
  while sleep 0.5; do
    m=$(mem); [ "$m" -lt "$min" ] && { min=$m; echo "$(date +%s) min $m MB"; }
    if [ "$m" -lt "$FLOOR_MB" ]; then low=$((low + 1)); else low=0; fi
    if [ "$low" -ge 2 ]; then
      echo "$(date +%s) VOID: $m MB, under $FLOOR_MB twice; killing the local VLM"
      pkill -9 -f 'service[.]local_vlm[.]server'; pkill -9 -f 'examples/llm/edgellm_identit[y]'
      low=0
    fi
  done
) > "$OUT/guard.log" 2>&1 &
G=$!
trap 'kill $G 2>/dev/null' EXIT
bash evaluations/jetson-perf-3136/steady.sh "$OUT" &
S=$!
trap 'kill $S 2>/dev/null; wait $S; exit 143' TERM INT
wait $S
