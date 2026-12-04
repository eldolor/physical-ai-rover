#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
# evaluations/vlm-frame-3308/lat_a2.sh -- 3.308.A (A2, P7 at 480 image tokens) on the board. 3.136.C's
# lat.sh line for line (its conditions: the desktop off, the twin's units
# stopped, the board's own VLM unit left running as found, 15 W recorded),
# but for the one python line, which runs this section's lat_p7.py (lat.py
# on the timestamp shim, on procthor:val:0's pairs). board_3308.py runs it
# through 3.136's board_run, from the bench checkout ~/bench-3308.
#
#   bash evaluations/vlm-frame-3308/lat_a2.sh <out-dir> [lat.py args...]
set -uo pipefail
source tools/jetson/board_lock_check.sh
OUT="${1:?out dir}"; shift; mkdir -p "$OUT"; OUT="$(cd "$OUT" && pwd)"
oom() { sudo -n dmesg | grep -ciE "killed process" || true; }
teardown() {
  # lat.py's own teardown removes these; this is for a lat.py killed hard.
  docker rm -f "${LAT_CONTAINER:-picar-ros-3136}" >/dev/null 2>&1
  pids="$(for p in ${PICAR_ROBOT_PORT:-10350} ${PICAR_BRAIN_PORT:-10351} ${PICAR_BODY_PORT:-10352} ${PICAR_SENSOR_PORT:-10353} ${PICAR_SENSOR2_PORT:-10354} 8099; do lsof -nP -tiTCP:$p -sTCP:LISTEN; done)"
  [ -n "$pids" ] && { kill $pids 2>/dev/null; sleep 3; kill -9 $pids 2>/dev/null; }
  pkill -f "jetson-perf-3136/lat_body.py|sim.fake_lidar --link $OUT|tools/jetson/perception_loop.py" 2>/dev/null
  echo "$(oom)" > "$OUT/oom_end"
  sudo -n dmesg | grep -iE "killed process|oom-kill|invoked oom-killer" > "$OUT/oom.log"
  sudo -n systemctl isolate "$FOUND_TARGET"
  echo "== torn down $(date +%T); desktop: $(systemctl is-active gdm); vlm: $(systemctl is-active picar-local-vlm)" | tee -a "$OUT/run.log"
}
[ "$(systemctl is-active picar-local-vlm)" = active ] || { echo "STOP: picar-local-vlm is not active (VE must be resident as found)" | tee "$OUT/run.log"; exit 2; }
sudo -n true || { echo "STOP: no passwordless sudo on the board" | tee "$OUT/run.log"; exit 2; }
FOUND_TARGET=multi-user.target
[ "$(systemctl is-active graphical.target)" = active ] && FOUND_TARGET=graphical.target
echo "$FOUND_TARGET" > "$OUT/found_target"
trap teardown EXIT
sudo -n systemctl isolate multi-user.target; sleep 5
sudo -n systemctl stop picar-stack picar-ngrok; sleep 3
{ echo "== lat $(date +%T) rev $(git rev-parse --short HEAD) image ${LAT_IMAGE:-vision-picar-ros:latest} ($(docker image inspect -f '{{.Id}}' "${LAT_IMAGE:-vision-picar-ros:latest}" | cut -c8-19))"
  echo "== $(sudo -n nvpmodel -q | head -1); boot $(uptime -s); uptime $(cut -d' ' -f1 /proc/uptime) s"
  echo "== desktop: $(systemctl is-active gdm); twin units: $(systemctl is-active picar-stack) $(systemctl is-active picar-ngrok); vlm: $(systemctl is-active picar-local-vlm)"
  echo "== MemAvailable before anything: $(awk '/MemAvailable/{print int($2/1024)}' /proc/meminfo) MB"; } | tee "$OUT/run.log"
sudo -n nvpmodel -q 2>&1 | grep -m1 'NV Power Mode' > "$OUT/nvpmodel.txt"
uptime -s > "$OUT/boot"; cut -d' ' -f1 /proc/uptime > "$OUT/uptime_start"
echo "$(oom)" > "$OUT/oom_start"
.venv/bin/python evaluations/vlm-frame-3308/lat_a2.py "$OUT" "$@" >> "$OUT/run.log" 2>&1
rc=$?
for f in "$OUT"/s*/truth.jsonl "$OUT"/s*/lat_shim.jsonl "$OUT"/s*/pace.jsonl "$OUT/perception.log"; do
  [ -f "$f" ] && gzip -f "$f"
done
echo "== lat.py exit $rc $(date +%T); MemAvailable $(awk '/MemAvailable/{print int($2/1024)}' /proc/meminfo) MB" | tee -a "$OUT/run.log"
exit $rc
