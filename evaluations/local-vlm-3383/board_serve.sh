#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
# evaluations/local-vlm-3383/board_serve.sh -- 3.383 (amendment 2): serve one
# quantized candidate ON the board with llama-server on 127.0.0.1:$PORT,
# while the desktop's run.py asks it frames through an ssh tunnel. Frames go
# from the desktop to the board only.
#
# Copied to ~/bench-3383/ on the board beside tools/jetson/{board_lock_check,
# vlm_hold}.sh. Under the board lock (board_lock_check.sh holds it for as long
# as this runs). The twin's units and the local VLM are stopped, and put back
# as found on any exit. It serves until ~/bench-3383/stop-$NAME appears, or
# MAX_S seconds pass.
#
#   PICAR_BOARD_TOKEN=... LLBIN=... bash board_serve.sh NAME MODEL MMPROJ [extra llama-server args...]
#
# JOB mode: with JOB set (a command line run from ~/bench-3383), no server
# starts; the job runs in the foreground under the same stop and restore, and
# the wrapper ends when it does, with the job's exit code (MODEL is only
# logged). Both modes end after MAX_S seconds, or when the ssh session that
# started them is gone, so a hung job or a dropped link cannot keep the
# board's services down.
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
source tools/jetson/board_lock_check.sh
source tools/jetson/vlm_hold.sh || { echo "STOP: no vlm_hold.sh"; exit 2; }
NAME="${1:?name}"; MODEL="${2:?model gguf}"; MMPROJ="${3:?mmproj gguf}"; shift 3
LLBIN="${LLBIN:-$HOME/bench-378/llama.cpp/build/bin/llama-server}"
PORT="${PORT:-8383}"; MAX_S="${MAX_S:-7200}"
OUT="$HOME/bench-3383/out/$NAME"; mkdir -p "$OUT"
STOP="$HOME/bench-3383/stop-$NAME"; rm -f "$STOP"
mem() { awk '/MemAvailable/{print int($2/1024)}' /proc/meminfo; }
FOUND_TARGET=multi-user.target
[ "$(systemctl is-active graphical.target)" = active ] && FOUND_TARGET=graphical.target
STACK_WAS=$(systemctl is-active picar-stack); NGROK_WAS=$(systemctl is-active picar-ngrok)
SRV=; SAMPLER=; JOBPID=
PARENT=$PPID
# Ends a pid and everything in its process group, and waits for it, so no
# model still holds memory when the stack starts again.
stop_tree() {
  local pid=$1
  kill -TERM -- "-$pid" 2>/dev/null || kill -TERM "$pid" 2>/dev/null
  for _ in $(seq 20); do kill -0 "$pid" 2>/dev/null || break; sleep 1; done
  kill -KILL -- "-$pid" 2>/dev/null; kill -KILL "$pid" 2>/dev/null
  wait "$pid" 2>/dev/null
}
alive() { [ ! -e "$STOP" ] && kill -0 "$PARENT" 2>/dev/null && [ "$(date +%s)" -lt "$END" ]; }
teardown() {
  [ -n "$SAMPLER" ] && kill "$SAMPLER" 2>/dev/null
  [ -n "$JOBPID" ] && stop_tree "$JOBPID"
  [ -n "$SRV" ] && stop_tree "$SRV"
  sudo -n systemctl isolate "$FOUND_TARGET"; sleep 5
  # As found: the isolate starts every enabled unit, so a unit that was
  # stopped before the run is stopped again.
  for u in picar-stack:$STACK_WAS picar-ngrok:$NGROK_WAS; do
    unit=${u%%:*}; was=${u#*:}; now=$(systemctl is-active "$unit")
    if [ "$was" = active ]; then [ "$now" = active ] || sudo -n systemctl start "$unit"
    else [ "$now" = active ] && sudo -n systemctl stop "$unit"; fi
  done
  vlm_restore | tee -a "$OUT/run.log"
  echo "== torn down $(date +%T); stack $(systemctl is-active picar-stack) (was $STACK_WAS), ngrok $(systemctl is-active picar-ngrok) (was $NGROK_WAS), vlm $(systemctl is-active picar-local-vlm)" | tee -a "$OUT/run.log"
  rm -f "$STOP"
}
sudo -n true || { echo "STOP: no passwordless sudo on the board"; exit 2; }
trap teardown EXIT
vlm_hold "$OUT/vlm_hold.log" || { vlm_restore; trap - EXIT; exit 2; }
sudo -n systemctl isolate multi-user.target; sleep 5
sudo -n systemctl stop picar-stack picar-ngrok picar-local-vlm 2>/dev/null; sleep 3
{ echo "== 3.383 $NAME $(date +%T) $(sudo -n nvpmodel -q | head -1)"
  if [ -z "${JOB:-}" ]; then
    echo "== llama-server $LLBIN ($(git -C "$(dirname "$LLBIN")/../.." log -1 --format=%h 2>/dev/null))"
    echo "== mmproj $(sha256sum "$MMPROJ")"
  fi
  echo "== model $(sha256sum "$MODEL")"
  echo "== MemAvailable before: $(mem) MB"; } | tee "$OUT/run.log"
END=$(( $(date +%s) + MAX_S ))
if [ -n "${JOB:-}" ]; then
  ( low=999999; while :; do m=$(mem); [ "$m" -lt "$low" ] && { low=$m; echo "$low" > "$OUT/mem_low"; }; sleep 1; done ) &
  SAMPLER=$!
  echo "READY $NAME (job)"
  setsid bash -c "$JOB" > "$OUT/job.log" 2>&1 &
  JOBPID=$!
  while kill -0 "$JOBPID" 2>/dev/null && alive; do sleep 2; done
  if kill -0 "$JOBPID" 2>/dev/null; then
    echo "== job stopped $(date +%T): stop file, ssh gone or MAX_S ${MAX_S}s" | tee -a "$OUT/run.log"
    stop_tree "$JOBPID"; JOBPID=; jrc=124
  else
    wait "$JOBPID"; jrc=$?; JOBPID=
  fi
  echo "== job exit $jrc $(date +%T)" | tee -a "$OUT/run.log"
  echo "== MemAvailable lowest during the job: $(cat "$OUT/mem_low" 2>/dev/null) MB" | tee -a "$OUT/run.log"
  exit "$jrc"
fi
"$LLBIN" -m "$MODEL" --mmproj "$MMPROJ" -ngl 99 -c 4096 -np 1 --cache-ram 0 \
  --port "$PORT" --host 127.0.0.1 --image-min-tokens 128 --image-max-tokens 512 "$@" \
  > "$OUT/server.log" 2>&1 &
SRV=$!   # its own process, not a group leader: stop_tree falls back to the pid
ok=; for _ in $(seq 300); do curl -s "localhost:$PORT/health" | grep -q ok && ok=1 && break
  kill -0 "$SRV" 2>/dev/null || break; sleep 2; done
[ -n "$ok" ] || { echo "STOP: server never healthy" | tee -a "$OUT/run.log"; exit 3; }
echo "== MemAvailable with the model loaded: $(mem) MB" | tee -a "$OUT/run.log"
echo "READY $NAME" | tee -a "$OUT/run.log"
( low=999999; while :; do m=$(mem); [ "$m" -lt "$low" ] && { low=$m; echo "$low" > "$OUT/mem_low"; }; sleep 1; done ) &
SAMPLER=$!
while kill -0 "$SRV" 2>/dev/null && alive; do sleep 2; done
if ! kill -0 "$SRV" 2>/dev/null; then echo "== the server died $(date +%T)" | tee -a "$OUT/run.log"; exit 3
elif [ ! -e "$STOP" ]; then echo "== stopped serving $(date +%T): ssh gone or MAX_S ${MAX_S}s" | tee -a "$OUT/run.log"; fi
echo "== MemAvailable lowest while serving: $(cat "$OUT/mem_low" 2>/dev/null) MB" | tee -a "$OUT/run.log"
