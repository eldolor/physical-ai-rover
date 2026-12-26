#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
# evaluations/local-vlm-3383/queue_c.sh -- 3.383.C's board runs, one after
# another, each under its own board lock (board_d.sh: the twin's units
# stopped and put back; the exclusive desktop lock for the asking side).
# Run from the repo root on the desktop:
#
#   bash evaluations/local-vlm-3383/queue_c.sh [step...]
#
# Steps (default: all, in this order):
#   ve-llama-d   VE's model, Qwen2.5-VL-3B Q4_K_M under llama.cpp, on D; its
#                choice frozen by the candidates' rule (reported, no bar)
#   ve-llama-t   the same on T
#   ve-edge-t    VE as deployed (Edge-LLM) on T through this harness
#   <cand>-u0    (minicpm, internvl: their D build is gone) the candidate's D again on the build its T runs on (C4's
#                agreement check; 3.80.U's U0), under NAME.u0
#   <cand>-t     T, at its frozen gate
#   <cand>-s1    S1 (C3)
# for cand in lfm3, minicpm, internvl, bonsai.
# A step whose answers file is complete is skipped (run.py resumes a partial
# one). The queue stops at the first failed step.
set -uo pipefail
S=evaluations/local-vlm-3383; PY=/home/anshu/vision-picar/.venv/bin/python
LOG="$S/logs/queue_c.log"
B378=/home/picar/bench-378/llama.cpp/build/bin/llama-server     # 7f51953d7
B3383=/home/picar/bench-3383/llama.cpp/build/bin/llama-server   # 08c00f2
PRISM=/home/picar/bench-380R/prism/build/bin/llama-server       # 118091848
QV=/home/picar/models-3383/Qwen2.5-VL-3B; LF=/home/picar/models-3383/LFM3-VL-2B
M8=/home/picar/models-380M; BO=/home/picar/models-380R/Ternary-Bonsai-2-2B-gguf

# name model mmproj llbin coords extra
spec() {
  case "$1" in
    ve-llama) echo "ve.q4km.llamacpp.board $QV/Qwen2.5-VL-3B-Q4_K_M.gguf $QV/mmproj-Qwen2.5-VL-3B-F16.gguf $B378 none -";;
    lfm3)     echo "lfm3-vl-2b.q4km.board $LF/LFM3-VL-2B-Q4_K_M.gguf $LF/mmproj-LFM3-VL-2B-F16.gguf $B3383 norm1000 --no-thinking";;
    minicpm)  echo "minicpm-v4.q4km.board $M8/ggml-model-Q4_K_M.gguf $M8/mmproj-model-f16.gguf $B378 norm1000 -";;
    internvl) echo "internvl35-4b.q4km.board $M8/OpenGVLab_InternVL3_5-4B-Q4_K_M.gguf $M8/mmproj-OpenGVLab_InternVL3_5-4B-f16.gguf $B378 norm1000 -";;
    bonsai)   echo "bonsai2-2b.board $BO/Ternary-Bonsai-2-2B-PQ2_0.gguf $BO/Ternary-Bonsai-2-2B-mmproj-Q8_0.gguf $PRISM norm1000 --no-thinking";;
    *) echo "unknown model key $1" >&2; exit 2;;
  esac
}
frames_in() { $PY -c "import sys; sys.path.insert(0,'$S'); import harness3383 as H; print(len(H.checked_sets()['$1']))"; }
# distinct answered frames of the set, by the scorer's own reader (a key twice raises)
done_rows() { [ -e "$1" ] || { echo 0; return; }
  $PY -c "import sys; sys.path.insert(0,'$S'); import harness3383 as H
keys={f.key for f in H.checked_sets()[sys.argv[2]]}; print(len(keys & set(H.load_answers(sys.argv[1]))))" "$1" "$2" \
    || echo "unreadable"; }
# a count that is not a number stops the queue before the board is taken
# (called as `x=$(cnt ...) || exit 3`: an exit inside $(...) leaves only the subshell)
cnt() { local c; c=$(done_rows "$1" "$2"); [[ "$c" =~ ^[0-9]+$ ]] || { echo "$(date +%T) STOP: $1 unreadable" | tee -a "$LOG" >&2; return 3; }; echo "$c"; }
want_ok() { [[ "$1" =~ ^[1-9][0-9]*$ ]] || { echo "$(date +%T) STOP: frame count unreadable ('$1')" | tee -a "$LOG"; exit 3; }; }

# Seconds the board may serve: 10 s a frame, at least board_d.sh's 4 hours.
# InternVL's 1,962 frames at 7.8 s did not fit in 4 (logs/queue_c.log, 03:31).
serve_s() { local s=$(( $1 * 10 )); [ "$s" -ge 14400 ] || s=14400; echo "$s"; }

run() {  # step model-key set name-suffix
  local step=$1 key=$2 set=$3 suf=$4
  local sp; sp=$(spec "$key") || exit 2
  read -r name model mmproj llbin coords extra <<<"$sp"
  [ "$extra" = - ] && extra=
  local nm="$name$suf" ans="$S/answers/$name$suf.box.$set.jsonl"
  local want; want=$(frames_in "$set"); want_ok "$want"
  local have; have=$(cnt "$ans" "$set") || exit 3
  if [ "$have" -ge "$want" ]; then echo "$(date +%T) $step: complete, skipped" | tee -a "$LOG"; return 0; fi
  local max_s; max_s=$(serve_s "$want")
  echo "$(date +%T) $step: $nm on $set ($want frames)" | tee -a "$LOG"
  echo "== $(date '+%F %T') $step" >> "$S/logs/$nm.$set.log"
  LLBIN=$llbin MAX_S=$max_s $PY tools/jetson/board_lock.py run --max $((max_s + 1800)) --why "3.383.C: $nm on $set" -- \
    bash "$S/board_d.sh" "$nm" "$model" "$mmproj" -- --set "$set" --form box --coords "$coords" $extra \
    >> "$S/logs/$nm.$set.log" 2>&1
  local rc=$? got; got=$(cnt "$ans" "$set") || exit 3
  echo "$(date +%T) $step: rc=$rc, $got of $want rows" | tee -a "$LOG"
  [ "$rc" = 0 ] && [ "$got" -ge "$want" ] || { echo "$(date +%T) STOP at $step" | tee -a "$LOG"; exit 3; }
}

step() {
  case "$1" in
    ve-llama-d) run "$1" ve-llama D ""
                if [ ! -e "$S/choices/ve.q4km.llamacpp.board.json" ]; then
                  $PY "$S/score.py" d ve.q4km.llamacpp.board box | tee -a "$LOG"
                  [ "${PIPESTATUS[0]}" = 0 ] && [ -e "$S/choices/ve.q4km.llamacpp.board.json" ] || { echo "$(date +%T) STOP: D not frozen" | tee -a "$LOG"; exit 3; }
                fi;;
    ve-llama-t) run "$1" ve-llama T "";;
    ve-edge-t)
      local ans="$S/answers/ve.edge.board.box.T.jsonl" want; want=$(frames_in T); want_ok "$want"
      local have; have=$(cnt "$ans" T) || exit 3
      if [ "$have" -ge "$want" ]; then echo "$(date +%T) $1: complete, skipped" | tee -a "$LOG"; return 0; fi
      echo "$(date +%T) $1: ve.edge.board on T ($want frames)" | tee -a "$LOG"
      local max_s; max_s=$(serve_s "$want")
      echo "== $(date '+%F %T') $1" >> "$S/logs/ve.edge.board.T.log"
      VE=1 MAX_S=$max_s $PY tools/jetson/board_lock.py run --max $((max_s + 1800)) --why "3.383.C: VE (Edge-LLM) on T" -- \
        bash "$S/board_d.sh" ve.edge.board /home/picar/bench-378/ws91/q25VE/engines none -- \
        --set T --form box --coords qwen25_pixels >> "$S/logs/ve.edge.board.T.log" 2>&1
      local rc=$? got; got=$(cnt "$ans" T) || exit 3
      echo "$(date +%T) $1: rc=$rc, $got of $want rows" | tee -a "$LOG"
      [ "$rc" = 0 ] && [ "$got" -ge "$want" ] || { echo "$(date +%T) STOP at $1" | tee -a "$LOG"; exit 3; };;
    *-u0) run "$1" "${1%-u0}" D .u0;;
    *-t)  run "$1" "${1%-t}" T "";;
    *-s1) run "$1" "${1%-s1}" S1 "";;
    *) echo "unknown step $1"; exit 2;;
  esac
}

STEPS=("$@")
[ ${#STEPS[@]} -gt 0 ] || STEPS=(ve-llama-d ve-edge-t lfm3-t lfm3-s1 minicpm-u0 minicpm-t minicpm-s1
  internvl-u0 internvl-t internvl-s1 bonsai-t bonsai-s1 ve-llama-t)
for s in "${STEPS[@]}"; do step "$s"; done
echo "$(date +%T) queue done" | tee -a "$LOG"
