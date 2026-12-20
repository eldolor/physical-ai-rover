#!/usr/bin/env bash
# 3.385 diagnosis: the two UI failures, alone, 10 times idle and 10 times under 6 busy loops, -vv.
set -u
cd ~/bench-385EG/repo
OUT=~/bench-385EG/diag/ui; mkdir -p $OUT
A="tests/test_ui_lab.py::test_a_video_plays_in_place_from_a_fresh_link"
B="tests/test_ui_room_names.py::test_the_editors_states_meet_3132s_bars"
run() {  # label count
  for i in $(seq 1 $2); do
    for t in "$A" "$B"; do
      n=$(basename ${t%%::*} .py)
      .venv/bin/python -m pytest -vv -p no:cacheprovider "$t" > $OUT/$1-$n-$i.log 2>&1
      echo "$1 $n $i rc=$? $(date +%T) load $(cut -d' ' -f1 /proc/loadavg)" | tee -a $OUT/runs.log
    done
  done
}
echo "== start $(date -Is) $(sudo nvpmodel -q | head -1) stack $(systemctl is-active picar-stack) gdm $(systemctl is-active gdm)" | tee $OUT/runs.log
run idle 10
PIDS=""
for c in $(seq 1 $(nproc)); do bash -c 'while :; do :; done' & PIDS="$PIDS $!"; done
echo "== busy loops: $PIDS" | tee -a $OUT/runs.log
sleep 5
run loaded 10
kill $PIDS; sleep 1
echo "== loops killed; left: $(for p in $PIDS; do kill -0 $p 2>/dev/null && echo $p; done)" | tee -a $OUT/runs.log
echo "== end $(date -Is)" | tee -a $OUT/runs.log
