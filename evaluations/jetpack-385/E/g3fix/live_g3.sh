#!/usr/bin/env bash
# 3.385.E G3 fix: fixes/live.sh's desktop stack, running g3_live.py (3.24's G3.1-G3.4) instead of pytest.
# usage: live_g3.sh WORKTREE OUTDIR IMAGE   (VISION_URL from the caller's environment)
# The caller takes the EXCLUSIVE desktop lock (its numbers are timed; taking it here would
# deadlock under a caller that holds it):
#   python tools/desktop_lock.py exclusive --why '...' -- bash live_g3.sh WT OUT IMAGE
# Exits with the run's own code, or 3 if a listener or the shared memory is left after the teardown.
set -u
WT="$1"; OUT="$2"; IMAGE_ARG="$3"
PY=/home/anshu/vision-picar/.venv/bin/python
mkdir -p "$OUT" || exit 2; cd "$WT" || exit 2
export PICAR_ROBOT_PORT=12850 PICAR_BRAIN_PORT=12851 PICAR_BODY_PORT=12852 PICAR_SENSOR_PORT=12853 PICAR_SENSOR2_PORT=12854 PICAR_BRIDGE_PORT=12855
export ROS_DOMAIN_ID=85 PICAR_ROS_CONTAINER=picar-ros-3385 IMAGE="$IMAGE_ARG" PICAR_ROS_IMAGE="$IMAGE_ARG"
export PICAR_ROBOT_URL=http://127.0.0.1:12850 PICAR_BRAIN_URL=http://127.0.0.1:12851/brain PICAR_BRIDGE_URL=http://127.0.0.1:12855
# The desktop secrets file holds no LOCAL_SECRET: a throwaway one for this run, never written down.
LOCAL_SECRET="$(openssl rand -hex 24)"; export LOCAL_SECRET
export APP_SHARED_SECRET="$LOCAL_SECRET" ROBOT_SHARED_SECRET="$LOCAL_SECRET"
export VISION_URL="${VISION_URL:-}" VISION_SHARED_SECRET= METRICS_URL= METRICS_SECRET= INVENTORY_BUCKET=
export SIM_BOARD_FIRMWARE=fork SIM_MAP=scaled_house ROBOT_DRIVE=ros WORLD_MODE=ros ROBOT_MODE=hardware SIM_MOTOR_BOARD=fake
export SIM_BODY_URL=http://127.0.0.1:12852 SIM_SENSORS_URL=http://127.0.0.1:12853,http://127.0.0.1:12854 SIM_BODY_SHM=picar_sim_body_3385
export ROS_BRIDGE_URL=http://127.0.0.1:12855 ROBOT_URL=http://127.0.0.1:12850
command -v lsof >/dev/null || { echo "live_g3.sh: lsof is missing; the teardown cannot check our ports" >&2; exit 2; }
pids=()
body_pid=
teardown() {
  local code=$?                       # the run's own exit code, kept when the teardown is clean
  docker rm -f "$PICAR_ROS_CONTAINER" >/dev/null 2>&1
  # Each server leads its own process group (setsid): the group goes, children included.
  for p in "${pids[@]:-}"; do [ -n "$p" ] && kill -- "-$p" 2>/dev/null; done; sleep 3
  for p in "${pids[@]:-}"; do [ -n "$p" ] && kill -9 -- "-$p" 2>/dev/null; done
  # Reaped first: a zombie still answers kill -0. The shared memory goes only
  # once its owner, the body server, is dead.
  [ -n "$body_pid" ] && wait "$body_pid" 2>/dev/null
  if [ -n "$body_pid" ] && kill -0 "$body_pid" 2>/dev/null; then
    echo "== the body server ($body_pid) is still alive: shm left in place" | tee -a "$OUT/series.log"
  else
    rm -f "/dev/shm/$SIM_BODY_SHM"
  fi
  local left shm
  left=$(for p in 12850 12851 12852 12853 12854 12855; do lsof -nP -tiTCP:$p -sTCP:LISTEN; done)
  shm=$(ls /dev/shm | grep -x "$SIM_BODY_SHM")
  echo "== torn down $(date '+%T %Z'); listeners left on our ports: [${left}]; shm left: [${shm}]" | tee -a "$OUT/series.log"
  if [ -n "$left" ] || [ -n "$shm" ]; then exit 3; fi
  exit "$code"
}
trap teardown EXIT
echo "== series $(date -Is) rev $(git rev-parse --short HEAD) image $IMAGE house scaled_house firmware fork runs 1: evaluations/jetpack-385/E/g3_live.py" | tee "$OUT/series.log"
{ free -m; uptime; } > "$OUT/host-before.log"
setsid $PY -m uvicorn sim.body_server:app --port 12852 --host 127.0.0.1 --log-level warning > "$OUT/body.log" 2>&1 & pids+=($!); body_pid=$!
for p in 12853 12854; do setsid $PY -m uvicorn sim.sensor_server:app --port $p --host 127.0.0.1 --log-level warning > "$OUT/sensor-$p.log" 2>&1 & pids+=($!); done
setsid $PY -m robot.locked_serve uvicorn robot.server:app --port 12850 --host 127.0.0.1 --log-level warning > "$OUT/robot.log" 2>&1 & pids+=($!)
ROUTE_PREFIX=/brain setsid $PY -m uvicorn control.brain_server:app --port 12851 --host 127.0.0.1 --log-level warning > "$OUT/brain.log" 2>&1 & pids+=($!)
end=$(( $(date +%s) + 90 ))
until curl -s -H "x-app-secret: $LOCAL_SECRET" localhost:12850/wheels | grep -q '"usable": *true'; do
  [ "$(date +%s)" -ge "$end" ] && { echo "run 1: wheels never usable" | tee -a "$OUT/series.log"; exit 2; }; sleep 0.5; done
{ curl -s localhost:12850/health | grep -o '"sim_map": *"[a-z_]*"'; curl -s localhost:12850/health | grep -o '"fork_firmware": *[a-z]*'; curl -s localhost:12850/health | grep -o '"mode": *"[a-z]*"' ; } > "$OUT/health-1.log"
docker run -d --name "$PICAR_ROS_CONTAINER" --restart unless-stopped --network host \
  -e APP_SHARED_SECRET -e ROS_DOMAIN_ID -e BRIDGE_PORT=12855 -e ROBOT_URL=http://127.0.0.1:12850 -e BRAIN_URL=http://127.0.0.1:12851/brain \
  "$IMAGE" ros2 launch picar_bringup picar.launch.py > /dev/null
end=$(( $(date +%s) + 180 ))
until curl -s localhost:12855/health > /dev/null; do
  [ "$(date +%s)" -ge "$end" ] && { echo "run 1: bridge never up" | tee -a "$OUT/series.log"; exit 2; }; sleep 1; done
t0=$(date +%s)
PICAR_ROS_CONTAINER="$PICAR_ROS_CONTAINER" $PY evaluations/jetpack-385/E/g3_live.py > "$OUT/g3.json" 2> "$OUT/run-1.log"
rc=$?
curl -s localhost:12850/health | $PY -c 'import sys,json; h=json.load(sys.stdin); print("wheel_loop", json.dumps(h.get("wheel_loop")))' >> "$OUT/health-1.log"
docker logs "$PICAR_ROS_CONTAINER" 2>&1 | sed "s/$(hostname)/HOST/g" > "$OUT/container-1.log"
{ free -m; uptime; } > "$OUT/host-after.log"
echo "run 1 $(date '+%T') $(( $(date +%s) - t0 )) s rc=$rc: $(tail -1 "$OUT/run-1.log" 2>/dev/null)" | tee -a "$OUT/series.log"
echo "== series end $(date -Is)" | tee -a "$OUT/series.log"
exit $rc
