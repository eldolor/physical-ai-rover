#!/usr/bin/env bash
# 3.385 fix (c): the fixed room-names test, 20 idle then 20 under one busy loop per
# core, -vv; first the probe 3 times idle. The fixed test file replaces the
# checkout's for the run and is put back (git checkout) at the end.
set -u
cd ~/bench-385EG/repo
D=~/bench-385EG/fix; OUT=$D/out-c; mkdir -p $OUT
[ -z "$(git status --porcelain)" ] || { echo "== the checkout is not clean; stop"; exit 1; }
PIDS=""
cleanup() { [ -n "$PIDS" ] && kill $PIDS 2>/dev/null; git checkout -- tests/test_ui_room_names.py; rm -f tests/test_ui_room_names_probe385.py; }
trap cleanup EXIT
cp $D/test_ui_room_names.py tests/test_ui_room_names.py || exit 1
cp $D/test_ui_room_names_probe385.py tests/ || exit 1
echo "== test file sha256 $(sha256sum tests/test_ui_room_names.py | cut -c1-16)" | tee $OUT/sha.txt
T="tests/test_ui_room_names.py::test_the_editors_states_meet_3132s_bars"
run() {  # label count
  for i in $(seq 1 $2); do
    .venv/bin/python -m pytest -vv -m "" -p no:cacheprovider "$T" > $OUT/$1-$i.log 2>&1
    rc=$?
    echo "$1 $i rc=$rc $(date +%T) load $(cut -d' ' -f1 /proc/loadavg) $(tail -1 $OUT/$1-$i.log)" | tee -a $OUT/runs.log
    [ $rc -eq 0 ] && rm -f $OUT/$1-$i.log
  done
}
echo "== start $(date -Is) $(sudo nvpmodel -q | head -1) stack $(systemctl is-active picar-stack) gdm $(systemctl is-active gdm)" | tee $OUT/runs.log
for i in 1 2 3; do
  .venv/bin/python -m pytest -q -s -m "" -p no:cacheprovider tests/test_ui_room_names_probe385.py 2>&1 | grep -E "M7 at|after the wait|passed|failed" | cut -c1-400 | tee -a $OUT/runs.log
done
run idle 20
for c in $(seq 1 $(nproc)); do bash -c 'while :; do :; done' & PIDS="$PIDS $!"; done
echo "== busy loops: $PIDS" | tee -a $OUT/runs.log
sleep 5
run loaded 20
kill $PIDS; sleep 1
echo "== loops killed; left: $(for p in $PIDS; do kill -0 $p 2>/dev/null && echo $p; done)" | tee -a $OUT/runs.log
PIDS=""
cleanup
echo "== end $(date -Is) git status: $(git status --short | wc -l) changed" | tee -a $OUT/runs.log
