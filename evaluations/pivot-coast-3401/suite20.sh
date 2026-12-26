#!/usr/bin/env bash
# 3.401 criterion 5: the module's timing tests in their real order, loaded
# (four busy loops), N times. usage, from the repo root:
#   bash evaluations/pivot-coast-3401/suite20.sh LOG_DIR [N=20]
set -u
dir=$1; n=${2:-20}
mkdir -p "$dir"
pids=()
for _ in 1 2 3 4; do python3 -c 'while True: pass' & pids+=("$!"); done
trap 'for p in "${pids[@]}"; do kill "$p" 2>/dev/null; done' EXIT
for i in $(seq 1 "$n"); do
  t0=$(date -u +%FT%TZ); l0=$(cut -d' ' -f1 /proc/loadavg)
  python -m pytest tests/test_contact_runs_3331.py -m timing -q -p no:cacheprovider > "$dir/run$i.log" 2>&1
  rc=$?
  echo "run $i start $t0 load $l0 rc $rc $(tail -1 "$dir/run$i.log")"
done
