#!/bin/bash
# 3.446.C bar 5: bash run.sh <clean branch tree> <rows folder>. Three runs alone, then one in the timing pass
# (the `timing` tests as `plan_section.py ready` picks them, serially). Nothing is run twice.
set -u
here=$(cd "$(dirname "$0")" && pwd); tree=$1; mkdir -p "$2"; out=$(cd "$2" && pwd)
[ -z "$(ls "$out")" ] || { echo "$out is not empty: bar 5 has run"; exit 2; }
cd "$tree" || exit 2
[ -z "$(git status --porcelain)" ] || { echo "$tree is not clean"; exit 2; }
git rev-parse HEAD > "$out/commit"; nproc >> "$out/commit"
export PYTHONPATH=$here
for i in 1 2 3; do
  BAR5_OUT=$out/alone-$i.jsonl python -m pytest -p bar5_record -p no:cacheprovider -q tests/test_wheels_command.py -k criterion_1 \
    > "$out/alone-$i.txt" 2>&1; echo "alone $i: pytest exit $?"
done
mapfile -t slow < <(python -c 'import sys; sys.path.insert(0, "."); from tools.plan_section import SLOW_TESTS; print("\n".join(SLOW_TESTS))')
BAR5_OUT=$out/timing.jsonl python -m pytest -p bar5_record -p no:cacheprovider -q tests/ "${slow[@]}" -m timing \
  > "$out/timing.txt" 2>&1; echo "timing pass: pytest exit $?"
