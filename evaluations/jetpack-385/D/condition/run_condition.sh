#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
# 3.385.D's condition, on the board: criterion 7's headroom.sh with the local
# VLM resident on the retry's engines and a closed-loop client asking it the
# whole time (NOTES.md beside this file). Run from a repo root on the board
# under tools/jetson/board_lock.py:
#
#   PICAR_BOARD_TOKEN=... IMAGE=vision-picar-ros:dev-<sha12> bash run_condition.sh <out-dir>
#
# The board is put back on any exit: the VLM stopped, its runtime enable and
# drop-in removed, the env file's sha256 checked, graphical.target, the
# twin's units as found.
set -u
source tools/jetson/board_lock_check.sh
OUT="${1:?out dir}"; mkdir -p "$OUT"; OUT=$(cd "$OUT" && pwd)
HERE=$(cd "$(dirname "$0")" && pwd)
ENVF=~/.vision-picar-local-vlm.env
ENV_SHA=ff3bc8ec763c3d3379ce4d9c3e2f164a3e10a83cbb0d26b9b538c07a25841cf9
DROP=/run/systemd/system/picar-local-vlm.service.d
COND=~/bench-385D2/condition.env
unset EDGELLM_ENCODER_CACHE_MB
log() { echo "== $(date +%T) $*" | tee -a "$OUT/condition.log"; }
state() {
  log "$1: default $(systemctl get-default); graphical $(systemctl is-active graphical.target); stack $(systemctl is-active picar-stack) ngrok $(systemctl is-active picar-ngrok) metrics $(systemctl is-active picar-metrics) backup $(systemctl is-active picar-backup); vlm $(systemctl is-active picar-local-vlm) $(systemctl is-enabled picar-local-vlm); drop-in $(ls $DROP 2>/dev/null | tr '\n' ' ')[end]; $(sudo nvpmodel -q | head -1); claude-desktop $(pgrep -xc claude-desktop); env sha256 $(sha256sum $ENVF | cut -c1-16); MemAvailable $(awk '/MemAvailable/{print int($2/1024)}' /proc/meminfo) MB"
}
STACK_WAS=$(systemctl is-active picar-stack); NGROK_WAS=$(systemctl is-active picar-ngrok)
SP=; CL=
putback() {
  rm -f "$OUT/client.run"; [ -n "$CL" ] && { sleep 6; kill $CL 2>/dev/null; }
  [ -n "$SP" ] && kill $SP 2>/dev/null
  log "VLM before stop: NRestarts $(systemctl show -p NRestarts --value picar-local-vlm) MainPID $(systemctl show -p MainPID --value picar-local-vlm) health $(curl -s -m 2 localhost:8005/health)"
  sudo systemctl stop picar-local-vlm
  sudo systemctl disable --runtime picar-local-vlm 2>&1 | tee -a "$OUT/condition.log"
  sudo rm -rf "$DROP"; rm -f "$COND"; sudo systemctl daemon-reload
  [ "$(systemctl is-active graphical.target)" = active ] || sudo systemctl isolate graphical.target
  [ "$STACK_WAS" = active ] && [ "$(systemctl is-active picar-stack)" != active ] && sudo systemctl start picar-stack
  [ "$NGROK_WAS" = active ] && [ "$(systemctl is-active picar-ngrok)" != active ] && sudo systemctl start picar-ngrok
  for u in picar-metrics picar-backup; do systemctl is-active $u >/dev/null || sudo systemctl start $u; done
  sleep 5
  [ "$(sha256sum $ENVF | cut -d' ' -f1)" = "$ENV_SHA" ] && log "env file sha256 matches" || log "ENV FILE SHA256 CHANGED"
  state "put back"
}
# The preconditions run before the trap, so a board found otherwise is left as found (review, 2026-12-19).
[ "$(systemctl is-enabled picar-local-vlm)" = disabled ] || { log "STOP: VLM not disabled as expected"; exit 2; }
[ -e /run/picar-vlm-hold ] && { log "STOP: the VLM hold flag is set"; exit 2; }
trap putback EXIT
state "found"
# The drop-in: a second EnvironmentFile; the env file itself is not touched.
printf 'LOCAL_VLM_ENGINES=/home/picar/bench-385D2/VE/engines\nLOCAL_VLM_EDGELLM=/home/picar/bench-385D/ell121\nLOCAL_VLM_DRIVER_LOG=%s/vlm_driver.log\n' "$OUT" > "$COND"; chmod 600 "$COND"
sudo mkdir -p "$DROP"
printf '[Service]\nEnvironmentFile=%s\n' "$COND" | sudo tee "$DROP/385d-condition.conf" >/dev/null
sudo systemctl daemon-reload
sudo systemctl enable --runtime picar-local-vlm 2>&1 | tee -a "$OUT/condition.log"
log "MemAvailable before the VLM: $(awk '/MemAvailable/{print int($2/1024)}' /proc/meminfo) MB"
( while :; do echo "$(date +%s.%N | cut -c1-14) $(awk '/^MemAvailable/{print int($2/1024)}' /proc/meminfo)"; sleep 0.5; done ) > "$OUT/mem_all.log" & SP=$!
sudo systemctl start picar-local-vlm
end=$(( $(date +%s) + 240 ))
until curl -s -m 2 localhost:8005/health | grep -q '"ready": *true'; do
  [ "$(date +%s)" -ge "$end" ] && { log "STOP: VLM not ready in 240 s"; exit 3; }
  sleep 2
done
log "VLM ready: $(curl -s localhost:8005/health | sed 's#/home/picar#~#g'); MemAvailable $(awk '/MemAvailable/{print int($2/1024)}' /proc/meminfo) MB; Environment: $(systemctl show -p EnvironmentFiles --value picar-local-vlm | sed 's#/home/picar#~#g')"
set -a; source $ENVF; set +a
source .venv/bin/activate
# One check request (a short closed loop), then the run's client.
touch "$OUT/check.run"
PYTHONPATH=. python "$HERE/vlm_client.py" "$OUT/vlm_check.jsonl" "$OUT/check.run" ~/vision-picar/recordings > "$OUT/client_check.out" 2>&1 & CK=$!
sleep 15; rm -f "$OUT/check.run"; wait $CK
grep -q '"ok": true' "$OUT/vlm_check.jsonl" || { log "STOP: the check request did not answer"; tail -3 "$OUT/vlm_check.jsonl" >> "$OUT/condition.log"; exit 3; }
log "check: $(grep -c '"ok": true' "$OUT/vlm_check.jsonl") answered of $(wc -l < "$OUT/vlm_check.jsonl")"
NR0=$(systemctl show -p NRestarts --value picar-local-vlm); PID0=$(curl -s localhost:8005/health | python3 -c 'import sys,json; print(json.load(sys.stdin)["pid"])')
log "VLM NRestarts $NR0 pid $PID0; OOM in dmesg $(sudo dmesg | grep -ciE 'killed process')"
touch "$OUT/client.run"
PYTHONPATH=. python "$HERE/vlm_client.py" "$OUT/vlm_requests.jsonl" "$OUT/client.run" ~/vision-picar/recordings > "$OUT/client.out" 2>&1 & CL=$!
JSTART=$(date '+%Y-%m-%d %H:%M:%S')
bash evaluations/jetpack-385/E/headroom.sh "$OUT/headroom" > "$OUT/headroom.out" 2>&1
log "headroom.sh exit $?"
rm -f "$OUT/client.run"; wait $CL; CL=
NR1=$(systemctl show -p NRestarts --value picar-local-vlm); PID1=$(curl -s -m 2 localhost:8005/health | python3 -c 'import sys,json; print(json.load(sys.stdin)["pid"])' 2>/dev/null)
log "VLM NRestarts $NR1 pid $PID1 (was $NR0 $PID0); health $(curl -s -m 2 localhost:8005/health | sed 's#/home/picar#~#g')"
sudo journalctl -k --since "$JSTART" | grep -iE "oom|killed process" > "$OUT/kernel_oom.log"
log "kernel journal OOM lines since $JSTART: $(wc -l < "$OUT/kernel_oom.log")"
python3 - "$OUT" <<'PY' | tee -a "$OUT/condition.log"
import json, sys, time, collections
out = sys.argv[1]
run = open(f"{out}/headroom/run.log").read().splitlines()
summ = json.loads([l for l in run if l.startswith("SUMMARY ")][-1][8:])
day = time.strftime("%Y-%m-%d")
def at(tag):
    hms = [l for l in run if l.startswith(f"== window {tag} ")][-1].split()[3].rstrip(";")
    return time.mktime(time.strptime(f"{day} {hms}", "%Y-%m-%d %H:%M:%S"))
t0, t1 = at("start"), at("end")
rows = [json.loads(l) for l in open(f"{out}/vlm_requests.jsonl")]
win = [r for r in rows if t0 <= r["t"] <= t1]
def tally(rs):
    ms = sorted(r["ms"] for r in rs)
    return {"n": len(rs), "failed": sum(not r["ok"] for r in rs),
            "statuses": dict(collections.Counter(f'{r["http"]}/{r["status"]}' for r in rs)),
            "ms_p50": ms[len(ms) // 2] if ms else None,
            "ms_p90": ms[max(0, -(-len(ms) * 9 // 10) - 1)] if ms else None,
            "ms_max": ms[-1] if ms else None}
mem_all = [int(l.split()[1]) for l in open(f"{out}/mem_all.log") if len(l.split()) == 2]
mem_win = [int(l.split()[1]) for l in open(f"{out}/mem_all.log")
           if len(l.split()) == 2 and t0 <= float(l.split()[0]) <= t1]
print("CONDITION " + json.dumps({
    "window_s": t1 - t0, "headroom": summ,
    "vlm_window": tally(win), "vlm_rate_per_min_window": round(60 * len(win) / (t1 - t0), 1),
    "vlm_whole_run": tally(rows),
    "mem_0p5s_window_min_mb": min(mem_win) if mem_win else None, "mem_0p5s_window_samples": len(mem_win),
    "mem_0p5s_run_min_mb": min(mem_all) if mem_all else None, "mem_0p5s_run_samples": len(mem_all)}))
PY
