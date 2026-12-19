#!/usr/bin/env bash
# 3.385.G board: E's criteria on Jazzy, in order, stopping on the first failure.
# Run from ~/bench-385G/repo (0cda50523) with PICAR_BOARD_TOKEN set. Logs in ~/bench-385G/out.
cd ~/bench-385G/repo
S=evaluations/jetpack-385/E/live_runs.sh
O=~/bench-385G/out
export PICAR_BOARD_TOKEN IMAGE=vision-picar-ros:plan-3.385-jazzy FIRMWARE=fork
step() { echo "$1 $(date +%T) rc=$2" | tee -a $O/series-times; }
RUNS=20 SIM_MAP=scaled_house bash $S $O/g1 tests/test_urdf.py tests/test_ros_chain_live.py; r=$?; step g1 $r; [ $r = 0 ] || exit 1
RUNS=5 SIM_MAP=scaled_house bash $S $O/g4 tests/test_ros_chain_live.py tests/test_nav_live.py; r=$?; step g4 $r; [ $r = 0 ] || exit 1
RUNS=3 SIM_MAP=starter_house bash $S $O/r5 tests/test_slam_live.py; r=$?; step r5 $r; [ $r = 0 ] || exit 1
MODE=python RUNS=2 SIM_MAP=scaled_house bash $S $O/r6 -m tests.demo_nav_goals; r=$?; step r6 $r; [ $r = 0 ] || exit 1
for i in 1 2; do MODE=python RUNS=1 SIM_MAP=scaled_house bash $S $O/g3-run$i evaluations/jetpack-385/E/g3_live.py; r=$?; step g3-run$i $r; [ $r = 0 ] || exit 1; done
bash evaluations/jetpack-385/E/headroom.sh $O/headroom; r=$?; step headroom $r; [ $r = 0 ] || exit 1
mkdir -p ~/bench-385G/maps
for ph in save reload; do
  PICAR_BRIDGE_URL=http://127.0.0.1:8090 PICAR_BRAIN_URL=http://127.0.0.1:8001/brain \
  EXTRA_DOCKER_ARGS="-v $HOME/bench-385G/maps:/maps" MODE=python RUNS=1 SIM_MAP=scaled_house \
    bash evaluations/jetpack-385/G/board/live_runs_maps.sh $O/reload-$ph evaluations/jetpack-385/G/reload_live.py $ph
  r=$?; step reload-$ph $r; [ $r = 0 ] || exit 1
done
echo "series done $(date +%T)" | tee -a $O/series-times
