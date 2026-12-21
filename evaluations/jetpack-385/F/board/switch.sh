#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
# 3.385.F: the board's :latest from Humble to Jazzy, by the plan's bars S1 to
# S3. Run on the board from ~/bench-385F/repo (a bundle checkout of the merged
# commit; this file and judge.py sit beside it) with PICAR_BOARD_TOKEN set.
# Logs in ~/bench-385F/out. Any miss, or a
# stack that does not come back, puts :latest back on Humble. Deletes nothing.
set -u
cd ~/bench-385F/repo || exit 2
export PICAR_BOARD_TOKEN
source tools/jetson/board_lock_check.sh
O=~/bench-385F/out; mkdir -p "$O"; T="$O/times"
R=vision-picar-ros; HUMBLE=1b6eefda80e3; NEW=$R:dev-$(git rev-parse --short=12 HEAD)
say() { echo "$(date +%T) $*" | tee -a "$T"; }
id() { docker images -q --no-trunc "$1" | sed 's/sha256://' | cut -c1-12; }
back() { docker tag $R:humble-3.385 $R:latest; say "ROLLED BACK: $1; :latest $(id $R:latest)"; exit 1; }

[ "$(id $R:latest)" = $HUMBLE ] || { say "STOP: :latest is $(id $R:latest), not $HUMBLE"; exit 2; }
[ "$(systemctl is-active picar-local-vlm)" = inactive ] || { say "STOP: the local VLM is up"; exit 2; }
say "build $NEW"
docker build -t "$NEW" service/slam > "$O/build.log" 2>&1 || { say "build FAILED; :latest untouched"; exit 1; }
D="$(docker run --rm "$NEW" printenv ROS_DISTRO)"
[ "$D" = jazzy ] || { say "STOP: $NEW is '$D'; :latest untouched"; exit 1; }
docker tag $HUMBLE $R:humble-3.385 && [ "$(id $R:humble-3.385)" = $HUMBLE ] || { say "STOP: no Humble tag"; exit 1; }
docker tag "$NEW" $R:latest
say "built $(id "$NEW") $D; :latest $(id $R:latest); humble-3.385 $(id $R:humble-3.385)"

export IMAGE=$R:latest FIRMWARE=fork SIM_MAP=scaled_house RUNS=1
S=evaluations/jetpack-385/E/live_runs.sh
bash $S "$O/s1" tests/test_urdf.py tests/test_ros_chain_live.py; r=$?; say "s1 rc=$r"; [ $r = 0 ] || back "S1"
MODE=python bash $S "$O/s2" -m tests.demo_nav_goals; r=$?; say "s2 rc=$r"; [ $r = 0 ] || back "S2 did not run"
python3 ~/bench-385F/judge.py "$O" | tee -a "$T"; [ "${PIPESTATUS[0]}" = 0 ] || back "a bar missed"
for _ in $(seq 1 60); do
  curl -sf -m 5 localhost:8000/health > "$O/robot-health.json" && curl -sf -m 5 localhost:8001/brain/health > "$O/brain-health.json" && break; sleep 2; done
[ "$(systemctl is-active picar-stack)" = active ] && grep -q '"status": *"ok"' "$O/robot-health.json" \
  && grep -q '"status": *"ok"' "$O/brain-health.json" || back "the stack did not come back"
say "DONE: :latest $(id $R:latest); stack active, both /health ok; vlm $(systemctl is-active picar-local-vlm)"
