#!/usr/bin/env bash
# The two tests, 20 runs of pytest each, four at a time. The verdict of a run is pytest's exit code.
# bash evaluations/twin-ux-3399/AA/count.sh <folder for each run's whole text>
set -u
cd "$(dirname "$0")/../../.."
export OUT="$1"
T=tests/test_ui_twin_status_3399.py
A=test_a_running_search_and_a_failed_stop_are_in_plain_words
B=test_a_stop_that_reached_neither_server_is_tapped_again_and_ends_the_search
one() {
  .venv/bin/python -m pytest "$3::$2" -q -rA -p no:cacheprovider --tracing off > "$OUT/$1-$2.txt" 2>&1
  code=$?
  echo "run $1 exit $code $(tail -1 "$OUT/$1-$2.txt") $2"
}
export -f one
echo "commit $(git rev-parse HEAD)"
for n in $(seq -w 1 20); do printf '%s %s %s\n' "$n" "$A" "$T" "$n" "$B" "$T"; done |
  xargs -P 4 -L 1 bash -c 'one "$@"' _ | tee "$OUT/runs.txt"
for t in "$A" "$B"; do
  echo "$(grep -c "exit 0 1 passed.* $t\$" "$OUT/runs.txt") of 20 $t"
done
