#!/usr/bin/env bash
# 3.399.N: each module as its own pytest run, in WebKit, under the shared
# desktop lock. Usage: run_modules.sh <module> [...]   (names without tests/test_ui_)
# PICAR_ENGINE=chromium runs the same in Chromium.
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../../.." && pwd)
py=${PICAR_PY:-/home/anshu/vision-picar/.venv/bin/python}
engine=${PICAR_ENGINE:-webkit}
out=${PICAR_RESULTS:-$here/results}   # 3.399.O: results/o keeps N's record as it was
mkdir -p "$out"
cd "$root" || exit 1
for m in "$@"; do
  PYTHONPATH="$here" PICAR_ENGINE="$engine" PICAR_WEBKIT_OUT="$out/$m.$engine.json" \
    "$py" tools/desktop_lock.py shared --priority normal --why "3.399.N webkit" -- \
    timeout 1500 "$py" -m pytest -p webkit_plugin "tests/test_ui_$m.py" -q -p no:cacheprovider \
    > "$out/$m.$engine.log" 2>&1
  echo "$m $engine exit=$?  $(tail -n1 "$out/$m.$engine.log")"
done
