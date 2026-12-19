#!/usr/bin/env bash
# 3.385.G: criterion 2 (G2) on the board, as E's first series ran it; no container.
cd ~/bench-385G/repo
export PICAR_BOARD_TOKEN=<token>
source tools/jetson/board_lock_check.sh
source .venv/bin/activate
O=~/bench-385G/out/g2; mkdir -p $O
echo "start $(date +%T)" > $O/times
python -m pytest tests/test_footprint_safety.py tests/test_pivot_safety.py tests/test_ros_verb_safety.py tests/test_ros_fallback.py -rs -q > $O/suites.log 2>&1; echo "suites rc=$? $(date +%T)" >> $O/times
python -m tests.demo_footprint_sweep > $O/footprint_sweep.log 2>&1; echo "sweep rc=$? $(date +%T)" >> $O/times
