#!/usr/bin/env bash
# 3.385 fix (d): every tests/test_ui*.py on the Jetson, serial, in pytest's order
# for the glob (the suite's order), from a clean clone of the branch HEAD at
# ~/bench-385EG/fixd. Services as found. Output to a file, never to the ssh pipe
# alone, so a dropped connection cannot cut the record.
set -u
cd ~/bench-385EG/fixd
OUT=~/bench-385EG/fix/out-d2; mkdir -p $OUT
{
echo "== start $(date -Is) $(sudo nvpmodel -q | head -1) stack $(systemctl is-active picar-stack) gdm $(systemctl is-active gdm) HEAD $(git rev-parse --short HEAD) changed $(git status --porcelain | grep -v '^?? .venv$' | wc -l)"
.venv/bin/python -m pytest tests/test_ui*.py -q -rs -p no:cacheprovider > $OUT/pytest.log 2>&1
echo "== rc=$? $(tail -1 $OUT/pytest.log)"
.venv/bin/python -m pytest tests/test_ui*.py --collect-only -q -p no:cacheprovider 2>/dev/null | grep -n "test_a_video_plays_in_place_from_a_fresh_link\|test_the_editors_states_meet_3132s_bars"
echo "== end $(date -Is) changed $(git status --porcelain | grep -v '^?? .venv$' | wc -l)"
} >> $OUT/run.log 2>&1
cat $OUT/run.log
