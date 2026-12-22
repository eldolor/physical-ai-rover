#!/usr/bin/env bash
# 3.401: one arm, loaded: four busy processes (one per core of a 4-core
# container) beside the probe. usage, from the repo root:
#   bash evaluations/pivot-coast-3401/arm.sh OUT_JSONL [N=150]
set -u
out=$1; n=${2:-150}
pids=()
for _ in 1 2 3 4; do python3 -c 'while True: pass' & pids+=("$!"); done
# Every busy loop is killed by its own PID (3.397's trap left three running).
trap 'for p in "${pids[@]}"; do kill "$p" 2>/dev/null; done' EXIT
echo "start $(date -u +%FT%TZ) load $(cut -d' ' -f1 /proc/loadavg) busy ${pids[*]}"
python evaluations/pivot-coast-3401/probe.py "$out" "$n"
rc=$?
echo "end $(date -u +%FT%TZ) load $(cut -d' ' -f1 /proc/loadavg) rc $rc"
exit $rc
