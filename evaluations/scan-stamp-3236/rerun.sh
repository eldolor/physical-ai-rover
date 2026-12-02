#!/usr/bin/env bash
# 3.236.A6: criterion 6 under the accepted amendment. Run under the exclusive
# desktop lock, after `eval "$(python tools/plan_section.py env 3.236)"`, with
# PICAR_ROS_NETWORK=host, PY set, OUT = an existing directory.
set -u
H=$(cd "$(dirname "$0")" && pwd)
R=$(cd "$H/../.." && pwd)
cd "$R"
export SCAN3236_OUT=$OUT SIM_MAP=scaled_house
# the lock is held, but the previous holder's load decays slowly: start under 2.5
for _ in $(seq 1 120); do
  awk '{exit !($1 < 2.5)}' /proc/loadavg && break
  sleep 10
done
echo "load1 before up:$(cut -d' ' -f1 /proc/loadavg)" | tee "$OUT/load.txt"
$PY "$H/live.py" up || { $PY "$H/live.py" down rerun; exit 1; }
T0=$(date +%s.%N)
echo "$T0" > "$OUT/t0.txt"
echo "load1 at up: $(cut -d' ' -f1 /proc/loadavg)" | tee -a "$OUT/load.txt"
$PY "$H/live.py" probe 60 "$OUT/run-ros-probe.json" > "$OUT/probe-summary.json"
curl -s "$PICAR_BRIDGE_URL/health" > "$OUT/bridge-health.json"
echo "load1 after probe: $(cut -d' ' -f1 /proc/loadavg)" | tee -a "$OUT/load.txt"
for i in 1 2 3; do
  echo "load1 before nav $i: $(cut -d' ' -f1 /proc/loadavg)" | tee -a "$OUT/load.txt"
  $PY -m pytest tests/test_nav_live.py -v -p no:cacheprovider > "$OUT/nav-run$i.txt" 2>&1
  echo "nav $i exit $?" | tee -a "$OUT/load.txt"
  echo "load1 after nav $i: $(cut -d' ' -f1 /proc/loadavg)" | tee -a "$OUT/load.txt"
done
docker logs -t "$PICAR_ROS_CONTAINER" > "$OUT/ros-container-timestamped.log" 2>&1
$PY "$H/amended_grep.py" "$OUT/ros-container-timestamped.log" "$T0" "$OUT/log-grep" | tee "$OUT/grep-summary.txt"
$PY "$H/live.py" down rerun
echo DONE
