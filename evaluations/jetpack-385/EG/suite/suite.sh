#!/usr/bin/env bash
# 3.385.E criterion 9 and 3.385.G, judged together: the board suite ONCE on the Jazzy image (the amendment to criterion 9).
# A copy of E's suite4.sh. Changed: the checkout and output folders; PICAR_ROS_IMAGE names the Jazzy image (the only
# variable the suite's container-starting tests read: tests/test_urdf.py); a docker-events log proves which image started.
set -u
cd ~/bench-385EG/repo
source tools/jetson/board_lock_check.sh
OUT=~/bench-385EG/suite; mkdir -p "$OUT"
export PICAR_ROS_IMAGE=vision-picar-ros:plan-3.385-jazzy
STACK_WAS=$(systemctl is-active picar-stack); NGROK_WAS=$(systemctl is-active picar-ngrok)
EV=""
teardown() {
  [ -n "$EV" ] && kill "$EV" 2>/dev/null
  sudo systemctl isolate graphical.target
  [ "$STACK_WAS" = active ] && sudo systemctl start picar-stack
  [ "$NGROK_WAS" = active ] && sudo systemctl start picar-ngrok
  echo "== torn down $(date +%T); desktop $(systemctl is-active gdm); stack $(systemctl is-active picar-stack) ngrok $(systemctl is-active picar-ngrok) vlm $(systemctl is-active picar-local-vlm) containers [$(docker ps -aq)]" | tee -a "$OUT/series.log"
}
trap teardown EXIT
sudo systemctl isolate multi-user.target; sleep 5
sudo systemctl stop picar-stack picar-ngrok; sleep 3
left=$(for p in 8000 8001 8002 8003 8004 8080 8090; do lsof -nP -tiTCP:$p -sTCP:LISTEN; done; docker ps -q)
img=$(docker image inspect -f '{{.Id}}' "$PICAR_ROS_IMAGE" 2>/dev/null)
echo "== suite $(date -Is) rev $(git rev-parse --short HEAD) origin/dev $(git rev-parse --short origin/dev) $(sudo nvpmodel -q | head -1) desktop $(systemctl is-active gdm) stack $(systemctl is-active picar-stack) ngrok $(systemctl is-active picar-ngrok) vlm $(systemctl is-active picar-local-vlm) leftovers [$left] image $PICAR_ROS_IMAGE ${img:0:19} MemAvailable $(awk "/MemAvailable/{print int(\$2/1024)}" /proc/meminfo) MB" | tee "$OUT/series.log"
[ -n "$left" ] && { echo "STOP: a listener or container is up" | tee -a "$OUT/series.log"; exit 2; }
[ -z "$img" ] && { echo "STOP: no $PICAR_ROS_IMAGE" | tee -a "$OUT/series.log"; exit 2; }
docker events --filter type=container --filter event=start --format '{{.Time}} start image={{.Actor.Attributes.image}} name={{.Actor.Attributes.name}}' > "$OUT/docker-events.log" 2>&1 &
EV=$!
t0=$(date +%s)
.venv/bin/python -m pytest tests/ -q -rs > "$OUT/pytest.log" 2>&1
rc=$?
echo "== suite end $(date -Is) rc=$rc $(( $(date +%s) - t0 )) s: $(tail -1 "$OUT/pytest.log")" | tee -a "$OUT/series.log"
