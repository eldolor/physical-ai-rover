#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
# 3.385.E criterion 7: 3.33's headroom on JetPack 7.2.1. The stack and the
# loads are tools/jetson/headroom_identity.sh's (3.33's ~/headroom20.sh):
# the split simulator, the robot server's 20 Hz wheel loop on the fake
# ESP32, the brain, the ROS container with SLAM + nav2, nav2 goals round the
# scaled house, ONE perception pipeline at 4 Hz on real frames, desktop
# off, 15 W, picar-stack and picar-ngrok stopped. No VLM (3.33 had none;
# picar-local-vlm is disabled since 3.385.D). The window is WINDOW_S
# (600) of wall clock in place of the identity bench. Run on the board from
# the repo root, under the board lock:
#
#   PICAR_BOARD_TOKEN=... IMAGE=vision-picar-ros:dev-<sha12> bash headroom.sh <out-dir>
set -u
source tools/jetson/board_lock_check.sh
OUT="${1:?out dir}"; mkdir -p "$OUT"
IMAGE="${IMAGE:?image}"; NAME="${NAME:-picar-ros-385e}"; WINDOW_S="${WINDOW_S:-600}"
source .venv/bin/activate
set -a; source ~/.vision-picar-local-secrets; set +a
export APP_SHARED_SECRET="$LOCAL_SECRET"
H=(-H "x-app-secret: $LOCAL_SECRET")
wheel() { curl -s "${H[@]}" localhost:8000/health | python3 -c 'import sys,json; w=json.load(sys.stdin)["wheel_loop"]; print(w["moving_ticks"], w["late_ticks"], w["max_dt_s"])'; }
oom() { sudo dmesg | grep -ciE "killed process" || true; }
waitfor() {
  local s=$1 what=$2; shift 2
  local end=$(( $(date +%s) + s ))
  until "$@" 2>/dev/null; do
    [ "$(date +%s)" -ge "$end" ] && { echo "STOP: $what not reached in ${s}s" | tee -a "$OUT/run.log"; exit 3; }
    sleep 1
  done
}
STACK_WAS=$(systemctl is-active picar-stack); NGROK_WAS=$(systemctl is-active picar-ngrok)
teardown() {
  kill $PERC $MEM $WHL $NAV 2>/dev/null; sudo pkill tegrastats 2>/dev/null
  docker rm -f "$NAME" >/dev/null 2>&1
  pids="$(pgrep -f 'bash service/tunnel/run.sh'; for p in 8000 8001 8002 8003 8004 8080; do lsof -nP -tiTCP:$p -sTCP:LISTEN; done)"
  [ -n "$pids" ] && kill $pids 2>/dev/null; sleep 3
  pids="$(for p in 8000 8001 8002 8003 8004 8080; do lsof -nP -tiTCP:$p -sTCP:LISTEN; done)"
  [ -n "$pids" ] && kill -9 $pids 2>/dev/null
  sudo systemctl isolate graphical.target
  [ "$STACK_WAS" = active ] && sudo systemctl start picar-stack
  [ "$NGROK_WAS" = active ] && sudo systemctl start picar-ngrok
  echo "== torn down; desktop: $(systemctl is-active gdm); stack $(systemctl is-active picar-stack) ngrok $(systemctl is-active picar-ngrok) vlm $(systemctl is-active picar-local-vlm)" | tee -a "$OUT/run.log"
}
PERC=; MEM=; WHL=; NAV=
trap teardown EXIT
sudo systemctl isolate multi-user.target; sleep 5
sudo systemctl stop picar-stack picar-ngrok; sleep 3
{ echo "== desktop: $(systemctl is-active gdm); twin units: $(systemctl is-active picar-stack) $(systemctl is-active picar-ngrok); vlm $(systemctl is-active picar-local-vlm)"
  echo "== headroom $(date +%T) rev $(git rev-parse --short HEAD) image $IMAGE $(sudo nvpmodel -q | head -1)"
  echo "== MemAvailable before anything: $(awk '/MemAvailable/{print int($2/1024)}' /proc/meminfo) MB"; } | tee "$OUT/run.log"
OOM0=$(oom)
docker rm -f "$NAME" >/dev/null 2>&1
SIM_MAP=scaled_house ROBOT_DRIVE=ros WORLD_MODE=ros ROBOT_MODE=hardware SIM_MOTOR_BOARD=fake \
  bash service/tunnel/restart.sh >> "$OUT/run.log" 2>&1 || { echo "STOP: restart.sh failed" | tee -a "$OUT/run.log"; exit 2; }
waitfor 60 "wheels usable" sh -c "curl -s -H 'x-app-secret: $LOCAL_SECRET' localhost:8000/wheels | grep -q '\"usable\": *true'"
{ ! command -v ss >/dev/null || ss -ltnH "sport = :8090" | grep -q .; } && { echo "STOP: :8090 is already in use" | tee -a "$OUT/run.log"; exit 2; }
docker run -d --name "$NAME" --network host \
  -e APP_SHARED_SECRET -e ROBOT_URL=http://127.0.0.1:8000 -e BRAIN_URL=http://127.0.0.1:8001/brain \
  "$IMAGE" ros2 launch picar_bringup picar.launch.py >/dev/null
waitfor 180 "bridge up" curl -sf localhost:8090/health -o /dev/null
waitfor 120 "start_truth" sh -c "curl -s -H 'x-app-secret: $LOCAL_SECRET' localhost:8090/slam/pose | grep -q '\"start_truth\": {'"
echo "== stack up $(date +%T)" | tee -a "$OUT/run.log"
SIM_MAP=scaled_house python - <<'PY' >> "$OUT/run.log" 2>&1
from tests import demo_nav_goals as nav
nav.map_first(nav.client())
PY
echo "== mapped $(date +%T); MemAvailable with the stack: $(awk '/MemAvailable/{print int($2/1024)}' /proc/meminfo) MB" | tee -a "$OUT/run.log"
sudo tegrastats --interval 1000 --logfile "$OUT/tegrastats.log" &
( while true; do echo "$(date +%s) $(awk '/MemAvailable/{print int($2/1024)}' /proc/meminfo)"; sleep 1; done ) > "$OUT/mem.log" &
MEM=$!
PYTHONPATH=. python tools/jetson/perception_loop.py 3600 > "$OUT/perception.log" 2> "$OUT/perception.err" &
PERC=$!
waitfor 180 "perception loaded" grep -q "loaded 1 pipeline" "$OUT/perception.log"
waitfor 300 "perception's first frame" grep -qE '^[0-9:]{8} [0-9]+ ' "$OUT/perception.log"
( while true; do echo "$(date +%T) $(wheel)"; sleep 5; done ) > "$OUT/wheel.log" &
WHL=$!
touch "$OUT/nav.run"
SIM_MAP=scaled_house python - "$OUT/nav.run" <<'PY' > "$OUT/nav.log" 2>&1 &
import os, sys, time
from tests import demo_nav_goals as nav
flag, robot, n, ok = sys.argv[1], nav.client(), 0, 0
while os.path.exists(flag):
    for name, x, y in nav.GOALS:
        if not os.path.exists(flag):
            break
        try:
            r = nav.run_goal(robot, x, y)
        except Exception as e:  # noqa: BLE001
            r = {"state": f"error {type(e).__name__}"}
        n += 1; ok += r["state"] == "succeeded"
        if r["state"] == "not_sent" or r["state"].startswith("error"):
            time.sleep(5)
        err = r.get("end_error_m")
        print(f"{time.strftime('%T')} {name}: {r['state']} "
              f"{'' if err is None else f'{err:.2f} m'}", flush=True)
print(f"goals {ok}/{n} succeeded", flush=True)
PY
NAV=$!
W0=$(wheel); T0=$(date +%s)
echo "== window start $(date +%T); wheel (moving late max_dt): $W0" | tee -a "$OUT/run.log"
sleep "$WINDOW_S"
W1=$(wheel); T1=$(date +%s)
rm -f "$OUT/nav.run"; wait $NAV 2>/dev/null; NAV=
echo "== window end $(date +%T); wheel: $W1" | tee -a "$OUT/run.log"
kill $PERC $MEM $WHL 2>/dev/null; PERC=; MEM=; WHL=; sudo pkill tegrastats
OOM1=$(oom)
python3 - "$OUT" "$T0" "$T1" "$W0" "$W1" "$OOM0" "$OOM1" <<'PY' | tee -a "$OUT/run.log"
import json, re, sys, time as _t
out, t0, t1 = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
w0, w1 = sys.argv[4].split(), sys.argv[5].split()
mem = [int(l.split()[1]) for l in open(f"{out}/mem.log")
       if len(l.split()) == 2 and t0 <= int(l.split()[0]) <= t1]
day = _t.strftime("%Y-%m-%d", _t.localtime(t0))
def _at(hms):
    return _t.mktime(_t.strptime(f"{day} {hms}", "%Y-%m-%d %H:%M:%S"))
perc = [int(m.group(2)) for m in
        (re.fullmatch(r"(\d\d:\d\d:\d\d) (\d+) \w+", l.strip()) for l in open(f"{out}/perception.log"))
        if m and t0 <= _at(m.group(1)) <= t1]
s = sorted(perc)
p90 = s[max(0, -(-len(s) * 9 // 10) - 1)] if s else None
med = s[len(s) // 2] if s else None
nav = open(f"{out}/nav.log").read().strip().splitlines()
temps = []
for line in open(f"{out}/tegrastats.log"):
    t = [float(x) for x in re.findall(r"(?:cpu|gpu|tj)@([\d.]+)C", line)]
    if t: temps.append(max(t))
print("SUMMARY " + json.dumps({
    "window_s": t1 - t0,
    "mem_available_min_mb": min(mem) if mem else None, "mem_samples": len(mem),
    "oom_events": int(sys.argv[7]) - int(sys.argv[6]),
    "wheel_moving_ticks": int(w1[0]) - int(w0[0]), "wheel_late_ticks": int(w1[1]) - int(w0[1]),
    "wheel_late_ticks_since_start": int(w1[1]), "wheel_moving_ticks_since_start": int(w1[0]),
    "wheel_max_dt_since_start_s": float(w1[2]),
    "perception_frames": len(perc), "perception_median_ms": med, "perception_p90_ms": p90,
    "nav": nav[-1] if nav else None,
    "max_temp_c": max(temps) if temps else None,
}))
PY
