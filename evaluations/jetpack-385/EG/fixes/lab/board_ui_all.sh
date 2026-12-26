#!/usr/bin/env bash
# 3.385 fix (d): every tests/test_ui*.py on the Jetson, serial, in suite order
# (pytest's own order for the glob, as in `pytest tests/`), with the fixed
# test_ui_lab.py and test_ui_room_names.py copied over the checkout's and put
# back (git checkout) at the end. Services as found.
set -u
cd ~/bench-385EG/repo
D=~/bench-385EG/fix; OUT=$D/out-d; mkdir -p $OUT
[ -z "$(git status --porcelain)" ] || { echo "== the checkout is not clean; stop"; exit 1; }
cleanup() { git checkout -- tests/test_ui_lab.py tests/test_ui_room_names.py; }
trap cleanup EXIT
cp $D/test_ui_lab.py tests/test_ui_lab.py || exit 1
cp $D/test_ui_room_names.py tests/test_ui_room_names.py || exit 1
echo "== start $(date -Is) $(sudo nvpmodel -q | head -1) stack $(systemctl is-active picar-stack) gdm $(systemctl is-active gdm); sha256 lab $(sha256sum tests/test_ui_lab.py | cut -c1-16) room $(sha256sum tests/test_ui_room_names.py | cut -c1-16)" | tee $OUT/run.log
.venv/bin/python -m pytest tests/test_ui*.py -q -rs -p no:cacheprovider > $OUT/pytest.log 2>&1
echo "== rc=$? $(tail -1 $OUT/pytest.log)" | tee -a $OUT/run.log
.venv/bin/python -m pytest tests/test_ui*.py --collect-only -q -p no:cacheprovider 2>/dev/null | grep -n "test_a_video_plays_in_place_from_a_fresh_link\|test_the_editors_states_meet_3132s_bars" | tee -a $OUT/run.log
cleanup
echo "== end $(date -Is) git status: $(git status --short | wc -l) changed" | tee -a $OUT/run.log
