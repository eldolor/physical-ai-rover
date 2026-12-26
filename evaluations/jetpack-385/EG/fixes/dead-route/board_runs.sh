#!/usr/bin/env bash
# 3.385 fix (a): the fixed dead-route test alone, 100 idle then 100 with one busy
# loop per core. The fixed test is copied in as tests/test_board_http_fix385.py
# (removed at the end); the product is c0128cea1's, unchanged since. Plugin: fix385.
# Stop rule 1: a refusal above 0.40 s stops the runs.
set -u
cd ~/bench-385EG/repo
D=~/bench-385EG/fix; OUT=$D/out; mkdir -p $OUT
cp $D/test_board_http_fix385.py tests/test_board_http_fix385.py
T="tests/test_board_http_fix385.py::test_a_dead_route_refuses_motion_and_the_heartbeat_stops_the_wheels"
PIDS=""
cleanup() { [ -n "$PIDS" ] && kill $PIDS 2>/dev/null; rm -f tests/test_board_http_fix385.py; }
trap cleanup EXIT
STOP=0
run() {  # label count
  for i in $(seq 1 $2); do
    FIX385_OUT=$OUT/$1.jsonl PYTHONPATH=$D .venv/bin/python -m pytest -p fix385 -q -m "" -p no:cacheprovider "$T" > $OUT/$1-$i.log 2>&1
    rc=$?
    row=$(tail -1 $OUT/$1.jsonl)
    echo "$1 $i rc=$rc $(date +%T) load $(cut -d' ' -f1 /proc/loadavg) $row" | tee -a $OUT/runs.log
    [ $rc -eq 0 ] && rm -f $OUT/$1-$i.log
    if python3 -c "import json,sys; r=json.loads(sys.argv[1]); sys.exit(0 if (r.get('refusal_s') or 0) > 0.40 else 1)" "$row"; then
      echo "== STOP RULE 1: refusal above 0.40 s in $1 $i" | tee -a $OUT/runs.log; STOP=1; return
    fi
  done
}
echo "== start $(date -Is) $(sudo nvpmodel -q | head -1) stack $(systemctl is-active picar-stack) gdm $(systemctl is-active gdm) MemAvailable $(awk '/MemAvailable/{print int($2/1024)}' /proc/meminfo) MB" | tee $OUT/runs.log
run idle 100
if [ $STOP -eq 0 ]; then
  for c in $(seq 1 $(nproc)); do bash -c 'while :; do :; done' & PIDS="$PIDS $!"; done
  echo "== busy loops: $PIDS" | tee -a $OUT/runs.log
  sleep 5
  run loaded 100
  kill $PIDS; sleep 1
  echo "== loops killed; left: $(for p in $PIDS; do kill -0 $p 2>/dev/null && echo $p; done)" | tee -a $OUT/runs.log
  PIDS=""
fi
rm -f tests/test_board_http_fix385.py
echo "== end $(date -Is) git status: $(git status --short | wc -l) changed" | tee -a $OUT/runs.log
