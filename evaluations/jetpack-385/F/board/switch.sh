#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
# 3.385.F: the board's :latest from Humble to Jazzy, by the plan's bars S1 to
# S3. Run on the board from ~/bench-385F/repo (a bundle checkout of the merged
# commit, its .venv a link to ~/vision-picar/.venv; this file and judge.py
# sit beside it) with PICAR_BOARD_TOKEN set.
# Logs in ~/bench-385F/out. Any miss, or a
# stack that does not come back, puts :latest back on Humble. Deletes nothing.
set -u
cd ~/bench-385F/repo || exit 2
export PICAR_BOARD_TOKEN
[ -n "${PICAR_BOARD_TOKEN:-}" ] || { echo "STOP: hold the board first (board_lock.py hold)"; exit 2; }
source tools/jetson/board_lock_check.sh
O=~/bench-385F/out; mkdir -p "$O"; T="$O/times"
R=vision-picar-ros; HUMBLE=1b6eefda80e3; NEW=$R:dev-$(git rev-parse --short=12 HEAD)
say() { echo "$(date +%T) $*" | tee -a "$T"; }
id() { docker images -q --no-trunc "$1" | sed 's/sha256://' | cut -c1-12; }
SWITCHED=
undo() {   # any exit before DONE, a signal too, puts Humble back
  [ -n "$SWITCHED" ] || return 0
  SWITCHED=
  docker tag $HUMBLE $R:latest
  if [ "$(id $R:latest)" = $HUMBLE ]; then say "ROLLED BACK to $HUMBLE"
  else say "ROLLBACK FAILED: :latest is '$(id $R:latest)', not $HUMBLE"; exit 3; fi
}
trap undo EXIT; trap 'say "interrupted"; exit 130' HUP INT TERM
back() { say "$1"; exit 1; }
run() {    # 75 is the board lock's refusal, not a bar
  "$@"; local r=$?
  [ $r = 75 ] && back "NOT TESTED: the board lock refused the run"
  return $r
}

[ "$(id $R:latest)" = $HUMBLE ] || { say "STOP: :latest is $(id $R:latest), not $HUMBLE"; exit 2; }
[ "$(systemctl is-active picar-local-vlm)" = inactive ] || { say "STOP: the local VLM is up"; exit 2; }
[ "$(systemctl is-active picar-stack)" = active ] || { say "STOP: picar-stack is not active"; exit 2; }
[ -e .venv/bin/activate ] || { say "STOP: no .venv in the checkout"; exit 2; }
sudo nvpmodel -q | grep -q 15W || { say "STOP: not at 15 W"; exit 2; }
say "build $NEW"
docker build -t "$NEW" service/slam > "$O/build.log" 2>&1 || { say "build FAILED; :latest untouched"; exit 1; }
D="$(docker run --rm "$NEW" printenv ROS_DISTRO)"
[ "$D" = jazzy ] || { say "STOP: $NEW is '$D'; :latest untouched"; exit 1; }
docker tag $HUMBLE $R:humble-3.385 && [ "$(id $R:humble-3.385)" = $HUMBLE ] || { say "STOP: no Humble tag"; exit 1; }
SWITCHED=1
docker tag "$NEW" $R:latest
is_new() { [ -n "$(id "$NEW")" ] && [ "$(id $R:latest)" = "$(id "$NEW")" ]; }
is_new || back "the retag did not take"
say "built $(id "$NEW") $D; :latest $(id $R:latest); humble-3.385 $(id $R:humble-3.385)"

export IMAGE=$R:latest FIRMWARE=fork SIM_MAP=scaled_house RUNS=1
S=evaluations/jetpack-385/E/live_runs.sh
run bash $S "$O/s1" tests/test_urdf.py tests/test_ros_chain_live.py; r=$?; say "s1 rc=$r"; [ $r = 0 ] || back "S1 missed"
MODE=python run bash $S "$O/s2" -m tests.demo_nav_goals; r=$?; say "s2 rc=$r"; [ $r = 0 ] || back "S2 did not run"
python3 ~/bench-385F/judge.py "$O" | tee -a "$T"; [ "${PIPESTATUS[0]}" = 0 ] || back "a bar missed"
for _ in $(seq 1 60); do
  curl -sf -m 5 localhost:8000/health > "$O/robot-health.json" && curl -sf -m 5 localhost:8001/brain/health > "$O/brain-health.json" && break; sleep 2; done
[ "$(systemctl is-active picar-stack)" = active ] && grep -q '"status": *"ok"' "$O/robot-health.json" \
  && grep -q '"status": *"ok"' "$O/brain-health.json" || back "the stack did not come back"
is_new || back ":latest changed during the check"
SWITCHED=
say "DONE: :latest $(id $R:latest); stack active, both /health ok; vlm $(systemctl is-active picar-local-vlm)"
