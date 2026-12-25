#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
# 3.373.M: the paired missions on the Jetson, one after another, detached.
# Run on the board. ROOT holds the two checkouts, `base` and `branch`; a
# copy of this file and of m_row.py stands in ROOT, outside both:
#
#   setsid nohup bash $ROOT/m_board.sh $ROOT <plan> > $ROOT/loop.log 2>&1 < /dev/null &
#
# <plan>: a file of lines `<run> <pair> <policy> <arm>`, in running order.
#
# The lock: this loop holds the board's lock itself (a hold by hand,
# tools/jetson/board_lock.py), for WAIT_S at most waiting behind a session's
# hold, and hands its own token to each run. Nothing outside the board keeps
# it alive. If the loop is killed (-9), the run in progress keeps the lock and
# puts the board back (board_lock_check.sh, headroom_mission.sh's teardown).
# A TERM waits for the run in progress to end; stop that run to stop sooner.
#
# It never starts a run twice: a run with a row in rows.jsonl is refused, and
# a killed loop leaves its run's `started` row with no `ended` one.
set -uo pipefail
ROOT="${1:?root}"; PLAN="${2:?plan}"
ROWS="$ROOT/rows.jsonl"
MAX_S="${MAX_S:-54000}"; WAIT_S="${WAIT_S:-300}"; RUN_MAX_S="${RUN_MAX_S:-3000}"
NAME=picar-ros-3373m
LOCK="$HOME/.picar-board.lock"; OWNER="$HOME/.picar-board.owner"
for arm in base branch; do
  [ -e "$ROOT/$arm/tools/jetson/headroom_mission.sh" ] || { echo "STOP: no checkout $ROOT/$arm"; exit 2; }
done
cmp "$ROOT/base/tools/jetson/headroom_mission.sh" "$ROOT/branch/tools/jetson/headroom_mission.sh" \
  || { echo "STOP: the two checkouts have different harnesses"; exit 2; }

VLM_WAS="$(systemctl is-active picar-local-vlm)"
STACK_WAS="$(systemctl is-active picar-stack)"; NGROK_WAS="$(systemctl is-active picar-ngrok)"
exec 9>>"$LOCK"
flock -w "$WAIT_S" 9 || { echo "STOP: the board is held: $(cat "$OWNER")"; exit 75; }
TOKEN="$(head -c 8 /dev/urandom | od -An -tx1 | tr -d ' \n')"
LINE="missions 3.373.M loop pid $$ (board): the tick's cost, since $(date -Iseconds), until $(date -Iseconds -d "+$MAX_S seconds"), token $TOKEN"
echo "$LINE" > "$OWNER.tmp" && mv "$OWNER.tmp" "$OWNER"
export PICAR_BOARD_TOKEN="$TOKEN"
END=$(( $(date +%s) + MAX_S ))
put_back() {
  # Each run's own teardown did all this already; again in case one was killed.
  docker rm -f "$NAME" >/dev/null 2>&1
  local p pids flag=/run/picar-vlm-hold
  # `activating` is the unit's own start, after a teardown's isolate.
  if ! systemctl is-active picar-stack | grep -qxE 'active|activating'; then
    pids="$(for p in 8000 8001 8002 8003 8004 8080; do lsof -nP -tiTCP:$p -sTCP:LISTEN; done)"
    [ -n "$pids" ] && { echo "== left behind, stopped: $pids"; kill $pids 2>/dev/null; sleep 3; }
  fi
  # A killed run's hold keeps the VLM off until the next boot (vlm_hold.sh).
  if [ -e "$flag" ] && [ ! -d "/proc/$(cut -d' ' -f1 "$flag")" ]; then sudo rm -f "$flag"; fi
  [ "$VLM_WAS" = active ] && sudo systemctl start picar-local-vlm
  [ "$(systemctl is-active gdm)" = active ] || sudo systemctl isolate graphical.target
  # A teardown's isolate starts both, whatever they were.
  if [ "$STACK_WAS" = active ]; then sudo systemctl start picar-stack; else sudo systemctl stop picar-stack; fi
  if [ "$NGROK_WAS" = active ]; then sudo systemctl start picar-ngrok; else sudo systemctl stop picar-ngrok; fi
  echo "== put back $(date -Iseconds): stack $(systemctl is-active picar-stack), ngrok $(systemctl is-active picar-ngrok), vlm $(systemctl is-active picar-local-vlm), desktop $(systemctl is-active gdm)"
  [ "$(cat "$OWNER")" = "$LINE" ] && : > "$OWNER"
}
trap put_back EXIT
trap 'exit 143' TERM INT HUP

echo "== loop $(date -Iseconds), $(grep -c . "$PLAN") runs"
unstarted=0
while read -r run pair policy arm || [ -n "$run" ]; do
  [ -n "$run" ] || continue
  if grep -qF "\"run\": \"$run\"," "$ROWS" 2>/dev/null; then echo "== $run has a row, not started again"; continue; fi
  [ $(( $(date +%s) + RUN_MAX_S )) -lt "$END" ] || { echo "STOP: no time left for $run under the hold"; break; }
  tree="$ROOT/$arm"; out="$ROOT/out/$run"
  [ -e "$out" ] && { echo "STOP: $out is there already, and its files would read as this run's"; break; }
  mkdir -p "$out" "$ROOT/kept/$run"
  # Every mission starts from the same recordings: the frame links alone. What
  # an earlier one learned (inventory, sightings) would steer the next.
  find "$tree/recordings" -mindepth 1 -maxdepth 1 ! -type l -exec mv -t "$ROOT/kept/$run" {} +
  rmdir "$ROOT/kept/$run" 2>/dev/null
  if [ -n "$(find "$tree/recordings" -mindepth 1 -maxdepth 1 ! -type l)" ]; then
    echo "STOP: $tree/recordings still holds an earlier mission's files"; break
  fi
  limit=; [ "$policy" = tiered ] && limit=600
  echo "{\"run\": \"$run\", \"pair\": $pair, \"policy\": \"$policy\", \"arm\": \"$arm\", \"event\": \"started\", \"at\": \"$(date -Iseconds)\"}" >> "$ROWS"
  echo "== $run ($policy, $arm) start $(date -Iseconds)"
  ( cd "$tree" && exec env IMAGE=vision-picar-ros:latest NAME="$NAME" \
      HOUSE=home_first_floor POLICY="$policy" CLOUD=off VLM=none PERCEPTION_LOOP=1 \
      MISSION_LIMIT_S="$limit" INVENTORY_BUCKET= LIMIT=1500 \
      timeout -k 120 "$RUN_MAX_S" bash tools/jetson/headroom_mission.sh "$out" \
  ) > "$out/harness.log" 2>&1 < /dev/null 9>&-
  rc=$?
  python3 "$ROOT/m_row.py" "$run" "$pair" "$policy" "$arm" "$rc" "$tree" "$out" >> "$ROWS" 2>> "$ROOT/row.err" \
    || echo "{\"run\": \"$run\", \"pair\": $pair, \"policy\": \"$policy\", \"arm\": \"$arm\", \"event\": \"ended\", \"rc\": $rc, \"valid\": false, \"why\": \"no row\"}" >> "$ROWS"
  echo "== $run end $(date -Iseconds) exit $rc"
  # A fault in the setup fails every run: stop before it uses up the plan.
  if [ -e "$out/mission_end.json" ]; then unstarted=0; else unstarted=$((unstarted + 1)); fi
  [ "$unstarted" -lt 2 ] || { echo "STOP: two runs in a row without a mission's end"; break; }
done < "$PLAN"
echo "== loop done $(date -Iseconds)"
