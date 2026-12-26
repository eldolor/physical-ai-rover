#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
# 3.385.G board: E/live_runs.sh with EXTRA_DOCKER_ARGS on the container (the saved-map reload). From E: criteria 1, 4 and 5: tools/jetson/README.md section 4's G4 block,
# repeated: a fresh stack (restart.sh) and a fresh container per run, then
# CMD. Desktop off, picar-stack and picar-ngrok stopped for the whole series
# and put back as found afterwards. Stops at the first run that is not
# clean (pytest's summary must show 0 failed, 0 skipped, 0 errors) unless
# KEEP_GOING=1. Run on the board from the repo root, under the board lock:
#
#   PICAR_BOARD_TOKEN=... IMAGE=vision-picar-ros:dev-<sha12> RUNS=20 SIM_MAP=scaled_house \
#     FIRMWARE=fork bash live_runs.sh <out-dir> <pytest or python args...>
set -u
source tools/jetson/board_lock_check.sh
OUT="${1:?out dir}"; shift; mkdir -p "$OUT"
IMAGE="${IMAGE:?image}"; RUNS="${RUNS:-1}"; HOUSE="${SIM_MAP:-scaled_house}"; FW="${FIRMWARE:-fork}"
MODE="${MODE:-pytest}"   # pytest: judged by its summary; python: the output is kept, judged later
source .venv/bin/activate
set -a; source ~/.vision-picar-local-secrets; set +a
export APP_SHARED_SECRET="$LOCAL_SECRET"
STACK_WAS=$(systemctl is-active picar-stack); NGROK_WAS=$(systemctl is-active picar-ngrok)
teardown() {
  docker rm -f picar-ros >/dev/null 2>&1
  pids="$(pgrep -f 'bash service/tunnel/run.sh'; for p in 8000 8001 8002 8003 8004 8080; do lsof -nP -tiTCP:$p -sTCP:LISTEN; done)"
  [ -n "$pids" ] && kill $pids 2>/dev/null; sleep 3
  pids="$(for p in 8000 8001 8002 8003 8004 8080; do lsof -nP -tiTCP:$p -sTCP:LISTEN; done)"
  [ -n "$pids" ] && kill -9 $pids 2>/dev/null
  sudo systemctl isolate graphical.target
  [ "$STACK_WAS" = active ] && sudo systemctl start picar-stack
  [ "$NGROK_WAS" = active ] && sudo systemctl start picar-ngrok
  echo "== torn down $(date +%T); desktop $(systemctl is-active gdm); stack $(systemctl is-active picar-stack) ngrok $(systemctl is-active picar-ngrok) vlm $(systemctl is-active picar-local-vlm)" | tee -a "$OUT/series.log"
}
trap teardown EXIT
sudo systemctl isolate multi-user.target; sleep 5
sudo systemctl stop picar-stack picar-ngrok; sleep 3
echo "== series $(date -Is) rev $(git rev-parse --short HEAD) image $IMAGE $(sudo nvpmodel -q | head -1) house $HOUSE firmware $FW runs $RUNS: $*" | tee "$OUT/series.log"
for i in $(seq 1 "$RUNS"); do
  docker rm -f picar-ros >/dev/null 2>&1
  SIM_BOARD_FIRMWARE=$FW SIM_MAP=$HOUSE ROBOT_DRIVE=ros WORLD_MODE=ros ROBOT_MODE=hardware SIM_MOTOR_BOARD=fake \
    bash service/tunnel/restart.sh > "$OUT/restart-$i.log" 2>&1 || { echo "run $i: restart.sh failed" | tee -a "$OUT/series.log"; exit 2; }
  end=$(( $(date +%s) + 60 ))
  until curl -s -H "x-app-secret: $LOCAL_SECRET" localhost:8000/wheels | grep -q '"usable": *true'; do
    [ "$(date +%s)" -ge "$end" ] && { echo "run $i: wheels never usable" | tee -a "$OUT/series.log"; exit 2; }; sleep 0.5; done
  { curl -s localhost:8000/health | grep -o '"sim_map": *"[a-z_]*"'; curl -s localhost:8000/health | grep -o '"fork_firmware": *[a-z]*'; } > "$OUT/health-$i.log"
  docker run -d --name picar-ros --restart unless-stopped --network host ${EXTRA_DOCKER_ARGS:-} \
    -e APP_SHARED_SECRET -e ROBOT_URL=http://127.0.0.1:8000 -e BRAIN_URL=http://127.0.0.1:8001/brain \
    "$IMAGE" ros2 launch picar_bringup picar.launch.py > /dev/null
  end=$(( $(date +%s) + 180 ))
  until curl -s localhost:8090/health > /dev/null; do
    [ "$(date +%s)" -ge "$end" ] && { echo "run $i: bridge never up" | tee -a "$OUT/series.log"; exit 2; }; sleep 1; done
  t0=$(date +%s)
  if [ "$MODE" = pytest ]; then
    SIM_MAP=$HOUSE python -m pytest "$@" -rs > "$OUT/run-$i.log" 2>&1
  else
    SIM_MAP=$HOUSE python "$@" > "$OUT/run-$i.log" 2>&1
  fi
  rc=$?
  curl -s localhost:8000/health | python3 -c 'import sys,json; h=json.load(sys.stdin); print("wheel_loop", json.dumps(h.get("wheel_loop")))' >> "$OUT/health-$i.log"
  docker logs picar-ros > "$OUT/container-$i.log" 2>&1
  summary=$(tail -1 "$OUT/run-$i.log")
  echo "run $i $(date +%T) $(( $(date +%s) - t0 )) s rc=$rc: $summary" | tee -a "$OUT/series.log"
  if [ "$MODE" = pytest ]; then
    if [ $rc -ne 0 ] || echo "$summary" | grep -qE "failed|skipped|error"; then
      echo "run $i NOT CLEAN" | tee -a "$OUT/series.log"
      [ "${KEEP_GOING:-0}" = 1 ] || exit 1
    fi
  fi
done
echo "== series end $(date -Is)" | tee -a "$OUT/series.log"
