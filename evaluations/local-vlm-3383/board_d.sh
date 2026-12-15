#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
# evaluations/local-vlm-3383/board_d.sh -- 3.383 (amendment 2): one set asked
# of one quantized candidate served on the board. Run from the repo root on
# the desktop, under the board lock:
#
#   python tools/jetson/board_lock.py run --why "3.383: NAME on D" -- \
#     bash evaluations/local-vlm-3383/board_d.sh NAME MODEL MMPROJ -- <run.py args>
#
# MODEL and MMPROJ are paths on the board. VE=1 asks the board's production
# local VLM instead (board_serve.sh's VE mode: it stays up; MODEL names its
# engines directory, MMPROJ is ignored), through run.py's edge runtime, with
# the service's secret read from the board into this process's environment. LLBIN (board) picks the
# llama-server build. The board side (board_serve.sh) stops the twin's units
# and the local VLM and puts them back; this side asks through an ssh tunnel
# under the exclusive desktop lock (the user, 2026-12-15).
set -uo pipefail
NAME="${1:?name}"; MODEL="${2:?model}"; MMPROJ="${3:?mmproj}"; shift 3
[ "${1:-}" = "--" ] && shift
: "${PICAR_BOARD_TOKEN:?run me under tools/jetson/board_lock.py run}"
B=picar-jetson; SSHO=(-o ServerAliveInterval=15 -o ServerAliveCountMax=4); LPORT="${LPORT:-18383}"
# VE=1: the board's production local VLM (:8005) asked through the edge runtime.
if [ "${VE:-0}" = 1 ]; then BPORT=8005; RUNTIME=edge; else BPORT="${PORT:-8383}"; RUNTIME=llamacpp; fi
PY=/home/anshu/vision-picar/.venv/bin/python
LOG=evaluations/local-vlm-3383/logs; mkdir -p "$LOG"
ssh "$B" 'mkdir -p ~/bench-3383/tools/jetson'
scp -q evaluations/local-vlm-3383/board_serve.sh "$B:bench-3383/"
scp -q tools/jetson/board_lock_check.sh tools/jetson/vlm_hold.sh "$B:bench-3383/tools/jetson/"
ssh "${SSHO[@]}" "$B" "PICAR_BOARD_TOKEN=$PICAR_BOARD_TOKEN LLBIN=${LLBIN:-} PORT=$BPORT VE=${VE:-0} MAX_S=${MAX_S:-14400} bash ~/bench-3383/board_serve.sh $NAME $MODEL $MMPROJ ${SERVER_ARGS:-}" \
  > "$LOG/$NAME.board.log" 2>&1 &
SERVE=$!
TUN=
finish() {
  ssh "$B" "touch ~/bench-3383/stop-$NAME"
  for _ in $(seq 120); do kill -0 "$SERVE" 2>/dev/null || break; sleep 2; done
  [ -n "$TUN" ] && kill "$TUN" 2>/dev/null
  echo "== board log:"; tail -6 "$LOG/$NAME.board.log"
}
trap finish EXIT
# Longer than the board's own health loop (600 s) plus its preamble.
for _ in $(seq 450); do grep -qxF "READY $NAME" "$LOG/$NAME.board.log" && break
  kill -0 "$SERVE" 2>/dev/null || { echo "STOP: the board side ended"; tail -20 "$LOG/$NAME.board.log"; exit 3; }; sleep 2; done
grep -qxF "READY $NAME" "$LOG/$NAME.board.log" || { echo "STOP: the board never served"; exit 3; }
ssh -N "${SSHO[@]}" -o ExitOnForwardFailure=yes -L "$LPORT:127.0.0.1:$BPORT" "$B" &
TUN=$!
sleep 3
if [ "$RUNTIME" = edge ]; then HP='"service": *"local_vlm".*"ready": *true'; else HP='"status": *"ok"'; fi
kill -0 "$TUN" 2>/dev/null && curl -sf -m 10 "http://127.0.0.1:$LPORT/health" | grep -qE "$HP" \
  || { echo "STOP: the tunnel on :$LPORT is not this board's server"; exit 3; }
if [ "$RUNTIME" = edge ]; then
  # The service's own secret, read from the board into this process only.
  APP_SHARED_SECRET=$(ssh "$B" "sed -n 's/^APP_SHARED_SECRET=//p' /home/picar/.vision-picar-local-vlm.env" | tr -d "\"'")
  [ -n "$APP_SHARED_SECRET" ] || { echo "STOP: no APP_SHARED_SECRET for the board's VLM"; exit 3; }
  export APP_SHARED_SECRET
  DEVICE="jetson-orin-nano-super-15w (picar-local-vlm, TensorRT Edge-LLM; asked from the desktop over ssh)"
else
  DEVICE="jetson-orin-nano-super-15w (llama-server; asked from the desktop over ssh)"
fi
PICAR_RECORDINGS="${PICAR_RECORDINGS:-$HOME/vision-picar-data/recordings}" \
  $PY tools/desktop_lock.py exclusive --why "3.383: $NAME (served on the board)" -- \
  $PY evaluations/local-vlm-3383/run.py --runtime "$RUNTIME" --url "http://127.0.0.1:$LPORT" \
  --name "$NAME" --model "$B:$MODEL" --device "$DEVICE" \
  --no-hash "$@"
