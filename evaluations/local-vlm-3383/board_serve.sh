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
# the wrapper ends when it does (MODEL and MMPROJ are only logged).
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
SRV=; SAMPLER=
teardown() {
  [ -n "$SAMPLER" ] && kill "$SAMPLER" 2>/dev/null
  [ -n "$SRV" ] && { kill "$SRV" 2>/dev/null; sleep 3; kill -9 "$SRV" 2>/dev/null; }
  sudo -n systemctl isolate "$FOUND_TARGET"; sleep 5
  [ "$STACK_WAS" = active ] && [ "$(systemctl is-active picar-stack)" != active ] && sudo -n systemctl start picar-stack
  [ "$NGROK_WAS" = active ] && [ "$(systemctl is-active picar-ngrok)" != active ] && sudo -n systemctl start picar-ngrok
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
  echo "== llama-server $LLBIN ($(git -C "$(dirname "$LLBIN")/../.." log -1 --format=%h 2>/dev/null))"
  echo "== model $(sha256sum "$MODEL")"; echo "== mmproj $(sha256sum "$MMPROJ")"
  echo "== MemAvailable before: $(mem) MB"; } | tee "$OUT/run.log"
if [ -n "${JOB:-}" ]; then
  ( low=999999; while :; do m=$(mem); [ "$m" -lt "$low" ] && { low=$m; echo "$low" > "$OUT/mem_low"; }; sleep 1; done ) &
  SAMPLER=$!
  echo "READY $NAME (job)"
  bash -c "$JOB" > "$OUT/job.log" 2>&1
  echo "== job exit $? $(date +%T)" | tee -a "$OUT/run.log"
  echo "== MemAvailable lowest during the job: $(cat "$OUT/mem_low" 2>/dev/null) MB" | tee -a "$OUT/run.log"
  exit 0
fi
"$LLBIN" -m "$MODEL" --mmproj "$MMPROJ" -ngl 99 -c 4096 -np 1 --cache-ram 0 \
  --port "$PORT" --host 127.0.0.1 --image-min-tokens 128 --image-max-tokens 512 "$@" \
  > "$OUT/server.log" 2>&1 &
SRV=$!
ok=; for _ in $(seq 300); do curl -s "localhost:$PORT/health" | grep -q ok && ok=1 && break
  kill -0 "$SRV" 2>/dev/null || break; sleep 2; done
[ -n "$ok" ] || { echo "STOP: server never healthy" | tee -a "$OUT/run.log"; exit 3; }
echo "== MemAvailable with the model loaded: $(mem) MB" | tee -a "$OUT/run.log"
echo "READY $NAME"
( low=999999; while :; do m=$(mem); [ "$m" -lt "$low" ] && { low=$m; echo "$low" > "$OUT/mem_low"; }; sleep 1; done ) &
SAMPLER=$!
end=$(( $(date +%s) + MAX_S ))
while [ ! -e "$STOP" ] && kill -0 "$SRV" 2>/dev/null && [ "$(date +%s)" -lt "$end" ]; do sleep 2; done
kill -0 "$SRV" 2>/dev/null || echo "== the server died $(date +%T)" | tee -a "$OUT/run.log"
echo "== MemAvailable lowest while serving: $(cat "$OUT/mem_low" 2>/dev/null) MB" | tee -a "$OUT/run.log"
