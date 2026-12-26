#!/usr/bin/env bash
# 3.385.E second series: criteria 4 (G4) and 5 (R5, R6), in order; stop on the first failure.
cd ~/bench-385E/repo
S=evaluations/jetpack-385/E/live_runs.sh
O=~/bench-385E/series2
export PICAR_BOARD_TOKEN IMAGE=vision-picar-ros:dev-5dc263141dda FIRMWARE=fork
RUNS=5 SIM_MAP=scaled_house bash $S $O/g4 tests/test_ros_chain_live.py tests/test_nav_live.py || { echo "G4 stopped rc=$?"; exit 1; }
RUNS=3 SIM_MAP=starter_house bash $S $O/r5 tests/test_slam_live.py || { echo "R5 stopped rc=$?"; exit 1; }
MODE=python RUNS=2 SIM_MAP=scaled_house bash $S $O/r6 -m tests.demo_nav_goals || { echo "R6 stopped rc=$?"; exit 1; }
echo "c45 done $(date +%T)"
