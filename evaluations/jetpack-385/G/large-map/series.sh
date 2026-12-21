#!/usr/bin/env bash
# 3.385.G: slam_toolbox bring-up on a large simulated map, on the board
# (the plan's bars L0 to L5). Run from ~/bench-385EG2/repo with
# PICAR_BOARD_TOKEN set. Logs and maps in ~/bench-385LM
# (the second run: out2 and maps2; the first, VOID under L0, is kept beside it).
# The cloud addresses point at a closed local port: no paid call, no upload.
set -u
cd ~/bench-385EG2/repo || exit 2
B=~/bench-385LM; O=$B/out2; M=$B/maps2; mkdir -p "$O" "$M"
[ -e "$M/current.json" ] && { echo "maps folder not empty"; exit 2; }
export PICAR_BOARD_TOKEN IMAGE=vision-picar-ros:plan-3.385-jazzy FIRMWARE=fork SIM_MAP=complex_house MODE=python
export VISION_URL=http://127.0.0.1:9 METRICS_URL=http://127.0.0.1:9 INVENTORY_BUCKET=
export PICAR_BRIDGE_URL=http://127.0.0.1:8090 PICAR_BRAIN_URL=http://127.0.0.1:8001/brain
export EXTRA_DOCKER_ARGS="-v $M:/maps" MAPS_DIR=$M MIN_BYTES=76000000
oom() { sudo dmesg | grep -ciE "killed process" || true; }
S=evaluations/jetpack-385/G/board/live_runs_maps.sh
echo "start $(date -Is) oom $(oom)" | tee "$O/times"
( while true; do echo "$(date +%s) $(awk '/MemAvailable/{print int($2/1024)}' /proc/meminfo)"; sleep 1; done ) > "$O/mem.log" & MEM=$!
trap 'kill $MEM 2>/dev/null' EXIT
RUNS=1 bash $S "$O/save" "$B/large_map_live.py" save; echo "save rc=$? $(date +%T)" | tee -a "$O/times"
ls -l "$M"/*/v*/ | tee "$O/map-files.log"
size=$(stat -c %s "$M"/*/v*/graph.posegraph 2>/dev/null | sort -n | tail -1)
echo "posegraph ${size:-0} bytes" | tee -a "$O/times"
if [ "${size:-0}" -lt 76000000 ]; then echo "L0: VOID, under 76 MB; no reloads" | tee -a "$O/times"
else RUNS=5 bash $S "$O/reload" "$B/large_map_live.py" reload; echo "reload rc=$? $(date +%T)" | tee -a "$O/times"; fi
echo "end $(date -Is) oom $(oom)" | tee -a "$O/times"
