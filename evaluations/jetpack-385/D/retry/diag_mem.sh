#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
# 3.385.D diagnosis, on the board: where VE's memory goes under v0.12.1.
# The desktop off (multi-user.target, as 3.78 measured TVE-299.json), the
# twin's stack and ngrok stopped; everything put back as found. One walk of
# D through bench_identity_trt.py while a sampler logs /proc/meminfo every
# 0.2 s and the driver's nvmap (GPU) and RSS at each change. Not criterion 8.
# TAG names the run's files; INFO=1 first starts the driver once with the
# runtime's INFO log and asks it one frame (its allocation report), and the
# bench run then also dumps the driver's largest mappings 25 s in.
set -u
: "${PICAR_BOARD_TOKEN:?run under tools/jetson/board_lock.py}"
D=~/bench-385D; E=$D/ell121/build; V=$D/VE/engines; O=$D/retry; mkdir -p $O; T=${TAG:-diag}
TARGET=multi-user.target; [ "$(systemctl is-active graphical.target)" = active ] && TARGET=graphical.target
SW=$(systemctl is-active picar-stack); NW=$(systemctl is-active picar-ngrok)
teardown() {
  [ -n "${SP:-}" ] && kill $SP 2>/dev/null
  sudo systemctl isolate $TARGET; sleep 5
  [ "$SW" = active ] && sudo systemctl start picar-stack
  [ "$NW" = active ] && sudo systemctl start picar-ngrok
  sudo systemctl is-active picar-metrics >/dev/null || sudo systemctl start picar-metrics
  sudo systemctl is-active picar-backup >/dev/null || sudo systemctl start picar-backup
  echo "== torn down $(date +%T): $TARGET $(systemctl is-active $TARGET); stack $(systemctl is-active picar-stack) ngrok $(systemctl is-active picar-ngrok) metrics $(systemctl is-active picar-metrics) backup $(systemctl is-active picar-backup) vlm $(systemctl is-active picar-local-vlm)" | tee -a $O/$T.log
}
trap teardown EXIT
sudo systemctl isolate multi-user.target; sleep 5
sudo systemctl stop picar-stack picar-ngrok; sleep 20; sync
echo "== $(date +%T) found $TARGET; now graphical $(systemctl is-active graphical.target); claude-desktop $(pgrep -xc claude-desktop); swap [$(swapon --show=NAME --noheadings | tr '\n' ' ')]; $(nvpmodel -q 2>/dev/null | head -1)" | tee $O/$T.log
grep -E "MemTotal|MemFree|MemAvailable|^Cached|Buffers|AnonPages|Shmem:|SUnreclaim|SReclaimable|CmaFree" /proc/meminfo | tee -a $O/$T.log
ps -eo rss,comm --sort=-rss | head -12 | tee -a $O/$T.log
sudo cat /sys/kernel/debug/nvmap/iovmm/clients | tee -a $O/$T.log
if [ "${INFO:-0}" = 1 ]; then
  cd ~/vision-picar && .venv/bin/python -c "
import json,sys; from tools.jetson.bench_identity_trt import request_doc; from pathlib import Path
Path('$O/info-req.json').write_text(json.dumps(request_doc(Path('recordings/blue-bottle-20260907-142454/frame-0004.jpg').resolve(),'blue bottle')))"
  ( echo $O/info-req.json; sleep 15 ) | EDGELLM_IDENTITY_INFO=1 EDGELLM_PLUGIN_PATH=$E/libNvInfer_edgellm_plugin.so timeout 120 $E/examples/llm/edgellm_identity $V/llm $V/visual > $O/$T.info.log 2>&1
  echo "== info run exit $? $(date +%T)" | tee -a $O/$T.log; sleep 10
fi
( sleep 25; p=$(pgrep -x edgellm_identit | head -1); [ -n "$p" ] && { cat /proc/$p/smaps_rollup; sudo pmap -x $p | sort -k3 -n -r | head -25; } ) > $O/$T.pmap 2>&1 &
( while :; do
    p=$(pgrep -x edgellm_identit | head -1)
    g=; r=
    if [ -n "$p" ]; then g=$(sudo awk -v p=$p '$3==p{print $4}' /sys/kernel/debug/nvmap/iovmm/clients | head -1); r=$(awk '/VmRSS|RssAnon|RssFile/{printf "%s=%s ",$1,$2}' /proc/$p/status 2>/dev/null); fi
    echo "$(date +%s.%N | cut -c1-14) $(awk '/^MemAvailable|^MemFree|^Cached|^AnonPages/{printf "%s=%d ",$1,$2/1024}' /proc/meminfo) gpu=$g $r"
    sleep 0.2
  done ) > $O/$T.samples 2>&1 & SP=$!
cd ~/vision-picar && .venv/bin/python -m tools.jetson.bench_identity_trt \
  --driver $E/examples/llm/edgellm_identity --engine-dir $V/llm --visual-engine-dir $V/visual \
  --tokenizer $V/llm/tokenizer.json --plugin $E/libNvInfer_edgellm_plugin.so \
  --model-name Qwen2.5-VL-3B-Instruct --recordings recordings \
  --walk blue-bottle-20260907-142454 --out $O/$T-walk1.json > $O/$T.bench.log 2>&1
echo "== bench exit $? $(date +%T)" | tee -a $O/$T.log
