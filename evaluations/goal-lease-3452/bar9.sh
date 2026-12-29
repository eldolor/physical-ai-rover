#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
# 3.452 bar 9: the new test file N times (20) beside 4 busy processes. A failure does not end it:
# every run's last line is printed, and the exit code says whether all passed.
#   bash evaluations/goal-lease-3452/bar9.sh [N]
busy=()
for _ in 1 2 3 4; do python -c "while True: pass" & busy+=($!); done
trap 'kill "${busy[@]}" 2>/dev/null' EXIT
bad=0
for i in $(seq "${1:-20}"); do
    out=$(python -m pytest -q -W ignore -p no:cacheprovider tests/test_goal_lease_end_3452.py 2>&1) || bad=$((bad + 1))
    echo "run $i: $(tail -1 <<<"$out")"
    grep '^FAILED\|^ERROR' <<<"$out"
done
echo "runs with a failure: $bad"
[ "$bad" = 0 ]
