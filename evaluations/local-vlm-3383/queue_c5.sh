#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
# evaluations/local-vlm-3383/queue_c5.sh -- amendment 5's reported runs: MiniCPM
# and InternVL on T with frames scaled to a 640 px longest side, at their
# frozen D gates. Run from the repo root after queue_c.sh.
set -uo pipefail
S=evaluations/local-vlm-3383; PY=/home/anshu/vision-picar/.venv/bin/python; LOG="$S/logs/queue_c.log"
B378=/home/picar/bench-378/llama.cpp/build/bin/llama-server; M8=/home/picar/models-380M
rows() { [ -e "$1" ] || { echo 0; return; }
  $PY -c "import sys; sys.path.insert(0,'$S'); import harness3383 as H
keys={f.key for f in H.checked_sets()['T']}; print(len(keys & set(H.load_answers(sys.argv[1]))))" "$1"; }
for spec in "minicpm-v4.q4km.board $M8/ggml-model-Q4_K_M.gguf $M8/mmproj-model-f16.gguf" \
            "internvl35-4b.q4km.board $M8/OpenGVLab_InternVL3_5-4B-Q4_K_M.gguf $M8/mmproj-OpenGVLab_InternVL3_5-4B-f16.gguf"; do
  read -r base model mmproj <<<"$spec"; nm="$base.t640"; ans="$S/answers/$nm.box.T.jsonl"
  [ "$(rows "$ans")" -ge 1962 ] && { echo "$(date +%T) $nm: complete, skipped" | tee -a "$LOG"; continue; }
  echo "$(date +%T) $nm on T at 640 px" | tee -a "$LOG"
  LLBIN=$B378 $PY tools/jetson/board_lock.py run --why "3.383.C amendment 5: $nm on T" -- \
    bash "$S/board_d.sh" "$nm" "$model" "$mmproj" -- --set T --form box --coords norm1000 \
    --longest 640 --choice "$base" > "$S/logs/$nm.T.log" 2>&1
  rc=$?; got=$(rows "$ans"); echo "$(date +%T) $nm: rc=$rc, $got of 1962 rows" | tee -a "$LOG"
  [ "$rc" = 0 ] && [ "$got" -ge 1962 ] || { echo "$(date +%T) STOP at $nm" | tee -a "$LOG"; exit 3; }
done
echo "$(date +%T) amendment 5 runs done" | tee -a "$LOG"
