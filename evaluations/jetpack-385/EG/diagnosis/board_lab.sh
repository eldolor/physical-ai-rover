#!/usr/bin/env bash
# 3.385 diagnosis: the Lab video test with the link-timing plugin, 10 idle, 10 under 6 busy loops.
set -u
cd ~/bench-385EG/repo
D=~/bench-385EG/diag; OUT=$D/lab; mkdir -p $OUT
T="tests/test_ui_lab.py::test_a_video_plays_in_place_from_a_fresh_link"
run() { for i in $(seq 1 $2); do DIAG385_OUT=$OUT/$1.jsonl PYTHONPATH=$D .venv/bin/python -m pytest -p diaglab -vv -p no:cacheprovider "$T" > $OUT/$1-$i.log 2>&1; echo "$1 $i rc=$? $(date +%T) load $(cut -d' ' -f1 /proc/loadavg)" | tee -a $OUT/runs.log; done; }
echo "== start $(date -Is) $(sudo nvpmodel -q | head -1)" | tee $OUT/runs.log
run idle 10
PIDS=""; for c in $(seq 1 $(nproc)); do bash -c 'while :; do :; done' & PIDS="$PIDS $!"; done
echo "== busy loops: $PIDS" | tee -a $OUT/runs.log; sleep 5
run loaded 10
kill $PIDS; sleep 1
echo "== loops killed; left: $(for p in $PIDS; do kill -0 $p 2>/dev/null && echo $p; done)" | tee -a $OUT/runs.log
