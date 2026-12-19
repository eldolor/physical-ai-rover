#!/usr/bin/env bash
# 3.385.E criterion 9, fourth series (rerun after 3.385.H): the suite on the board, serially, as 3.33 ran it (pytest tests/ -q from the .venv),
# -rs added so every skip is named. Desktop off during the run; picar-stack and picar-ngrok stopped and put back.
set -u
cd ~/bench-385E/repo3
source tools/jetson/board_lock_check.sh
OUT=~/bench-385E/series4/suite; mkdir -p "$OUT"
STACK_WAS=$(systemctl is-active picar-stack); NGROK_WAS=$(systemctl is-active picar-ngrok)
teardown() {
  sudo systemctl isolate graphical.target
  [ "$STACK_WAS" = active ] && sudo systemctl start picar-stack
  [ "$NGROK_WAS" = active ] && sudo systemctl start picar-ngrok
  echo "== torn down $(date +%T); desktop $(systemctl is-active gdm); stack $(systemctl is-active picar-stack) ngrok $(systemctl is-active picar-ngrok) vlm $(systemctl is-active picar-local-vlm)" | tee -a "$OUT/series.log"
}
trap teardown EXIT
sudo systemctl isolate multi-user.target; sleep 5
sudo systemctl stop picar-stack picar-ngrok; sleep 3
left=$(for p in 8000 8001 8002 8003 8004 8080 8090; do lsof -nP -tiTCP:$p -sTCP:LISTEN; done; docker ps -q)
echo "== suite $(date -Is) rev $(git rev-parse --short HEAD) $(sudo nvpmodel -q | head -1) desktop $(systemctl is-active gdm) stack $(systemctl is-active picar-stack) ngrok $(systemctl is-active picar-ngrok) vlm $(systemctl is-active picar-local-vlm) leftovers [$left] MemAvailable $(awk "/MemAvailable/{print int(\$2/1024)}" /proc/meminfo) MB" | tee "$OUT/series.log"
[ -n "$left" ] && { echo "STOP: a listener or container is up" | tee -a "$OUT/series.log"; exit 2; }
t0=$(date +%s)
.venv/bin/python -m pytest tests/ -q -rs > "$OUT/pytest.log" 2>&1
rc=$?
echo "== suite end $(date -Is) rc=$rc $(( $(date +%s) - t0 )) s: $(tail -1 "$OUT/pytest.log")" | tee -a "$OUT/series.log"
