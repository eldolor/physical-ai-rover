#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
# 3.178.B5 and B6 on the board: per-frame perception time and MemAvailable,
# list off then on, over the 2,261 pinned frames; then the first frame after
# a new target with an empty text cache, off and on.
#
#   PICAR_BOARD_TOKEN=... bash evaluations/watch-list-3178/run_b56.sh OUT_DIR
#
# Run from a checkout with .venv, recordings/, yoloe-11s-seg.pt and
# mobileclip_blt.ts beside it (keys.json is built from set.json below). Like
# tools/jetson/headroom_mission.sh: the board lock, the desktop and the twin's
# units stopped, the VLM held off (3.108), all put back as found.
set -u
cd "$(dirname "${BASH_SOURCE[0]}")/../.."
OUT="${1:?OUT_DIR}"; mkdir -p "$OUT"
source tools/jetson/board_lock_check.sh
source tools/jetson/vlm_hold.sh || { echo "STOP: no vlm_hold.sh"; exit 2; }
PY=.venv/bin/python
"$PY" -c "import json; d=json.load(open('evaluations/visual-promise-3177/set.json')); assert d['n']==2261; json.dump({f['key']:1 for f in d['frames']}, open('keys.json','w'))" || { echo "STOP: no keys.json"; exit 2; }
SAMPLER=
teardown() {
  [ -n "$SAMPLER" ] && kill "$SAMPLER" 2>/dev/null
  sudo systemctl isolate graphical.target
  vlm_restore | tee -a "$OUT/run.log"
  echo "== torn down $(date +%T); gdm $(systemctl is-active gdm) stack $(systemctl is-active picar-stack) ngrok $(systemctl is-active picar-ngrok) vlm $(systemctl is-active picar-local-vlm)" | tee -a "$OUT/run.log"
}
trap teardown EXIT
vlm_hold "$OUT/vlm_hold.log" || { vlm_restore; trap - EXIT; exit 2; }
sudo systemctl isolate multi-user.target; sleep 5
sudo systemctl stop picar-stack picar-ngrok picar-local-vlm 2>/dev/null; sleep 3
{ echo "== $(date +%T) rev $(cat REV 2>/dev/null) $(sudo nvpmodel -q | head -1) gdm $(systemctl is-active gdm) stack $(systemctl is-active picar-stack)"
  echo "== MemAvailable before: $(awk '/MemAvailable/{print int($2/1024)}' /proc/meminfo) MB"
  echo "== oom kills before: $(sudo dmesg | grep -ci 'out of memory\|oom-kill')"; } | tee -a "$OUT/run.log"

# One arm: a 1 Hz MemAvailable sampler around one scoring run.
arm() {  # name, extra args...
  local name="$1"; shift
  ( while :; do echo "$(date +%s.%N) $(awk '/MemAvailable/{print int($2/1024)}' /proc/meminfo)"; sleep 1; done ) > "$OUT/mem-$name.txt" &
  SAMPLER=$!
  sleep 3
  echo "== arm $name start $(date +%T)" | tee -a "$OUT/run.log"
  "$PY" -m control.perception_eval score --recordings recordings --frames-from keys.json \
      --detector crops:yoloe --device cuda --save "$OUT/$name.json" "$@" > "$OUT/score-$name.log" 2>&1
  echo "== arm $name exit $? $(date +%T)" | tee -a "$OUT/run.log"
  sleep 3; kill "$SAMPLER" 2>/dev/null; SAMPLER=
  sudo nvpmodel -q | head -1 | tee -a "$OUT/run.log"
}
[ -z "${FIRST_ONLY:-}" ] && arm off
[ -z "${FIRST_ONLY:-}" ] && arm on --watch default

# First frame after a new target, empty text cache (a fresh dir each).
for mode in off on; do
  d=$(mktemp -d "$HOME/tc-1202-XXXX") || { echo "STOP: mktemp"; exit 2; }
  echo "== first $mode cold cache $(date +%T)" | tee -a "$OUT/run.log"
  PYTHONPATH=. PICAR_TEXT_CACHE="$d" "$PY" evaluations/watch-list-3178/board_b56.py first "$mode" 2>"$OUT/first-$mode-cold.err" | tee "$OUT/first-$mode-cold.json"
  echo "== first $mode warm cache $(date +%T)" | tee -a "$OUT/run.log"
  PYTHONPATH=. PICAR_TEXT_CACHE="$d" "$PY" evaluations/watch-list-3178/board_b56.py first "$mode" 2>"$OUT/first-$mode-warm.err" | tee "$OUT/first-$mode-warm.json"
  rm -rf "$d"
done
echo "== oom kills after: $(sudo dmesg | grep -ci 'out of memory\|oom-kill')" | tee -a "$OUT/run.log"
echo "== done $(date +%T)" | tee -a "$OUT/run.log"
