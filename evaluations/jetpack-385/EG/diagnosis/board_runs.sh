#!/usr/bin/env bash
# 3.385 diagnosis: test_a_dead_route... alone, N times idle, N times with 6 busy loops. Observation plugin only.
set -u
cd ~/bench-385EG/repo
D=~/bench-385EG/diag; OUT=$D/out; mkdir -p $OUT
T="tests/test_board_http.py::test_a_dead_route_refuses_motion_and_the_heartbeat_stops_the_wheels"
run() {  # label count
  for i in $(seq 1 $2); do
    DIAG385_OUT=$OUT/$1.jsonl PYTHONPATH=$D .venv/bin/python -m pytest -p diag385 -q -m "" -p no:cacheprovider "$T" > $OUT/$1-$i.log 2>&1
    echo "$1 $i rc=$? $(date +%T) load $(cut -d' ' -f1 /proc/loadavg)" | tee -a $OUT/runs.log
  done
}
echo "== start $(date -Is) $(sudo nvpmodel -q | head -1) stack $(systemctl is-active picar-stack) gdm $(systemctl is-active gdm) MemAvailable $(awk '/MemAvailable/{print int($2/1024)}' /proc/meminfo) MB" | tee $OUT/runs.log
run idle 10
PIDS=""
for c in $(seq 1 $(nproc)); do bash -c 'while :; do :; done' & PIDS="$PIDS $!"; done
echo "== busy loops: $PIDS" | tee -a $OUT/runs.log
sleep 5
run loaded 10
run loaded-extra 40
kill $PIDS; sleep 1
echo "== loops killed; left: $(for p in $PIDS; do kill -0 $p 2>/dev/null && echo $p; done)" | tee -a $OUT/runs.log
run idle-extra 40
echo "== end $(date -Is)" | tee -a $OUT/runs.log
