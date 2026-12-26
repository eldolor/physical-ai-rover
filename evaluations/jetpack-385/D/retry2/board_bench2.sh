#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
# 3.385.D retry, on the board: bars D2 and D3. ../board_bench.sh's run (D's
# 299 frames through bench_identity_trt.py) under 6.2.1's conditions, as
# ../retry/diag_mem.sh set them: the desktop off (multi-user.target), the
# twin's stack and ngrok stopped, the encoder cache off (unset). Everything
# put back as found on any exit. A sampler logs MemAvailable every 0.5 s.
set -u
: "${PICAR_BOARD_TOKEN:?run under tools/jetson/board_lock.py}"
D=~/bench-385D2; E=~/bench-385D/ell121/build; V=$D/VE/engines; O=$D/out; mkdir -p $O
unset EDGELLM_ENCODER_CACHE_MB
TARGET=multi-user.target; [ "$(systemctl is-active graphical.target)" = active ] && TARGET=graphical.target
SW=$(systemctl is-active picar-stack); NW=$(systemctl is-active picar-ngrok)
teardown() {
  [ -n "${SP:-}" ] && kill $SP 2>/dev/null
  sudo systemctl isolate $TARGET; sleep 5
  [ "$SW" = active ] && sudo systemctl start picar-stack
  [ "$NW" = active ] && sudo systemctl start picar-ngrok
  sudo systemctl is-active picar-metrics >/dev/null || sudo systemctl start picar-metrics
  sudo systemctl is-active picar-backup >/dev/null || sudo systemctl start picar-backup
  echo "== torn down $(date +%T): $TARGET $(systemctl is-active $TARGET); stack $(systemctl is-active picar-stack) ngrok $(systemctl is-active picar-ngrok) metrics $(systemctl is-active picar-metrics) backup $(systemctl is-active picar-backup) vlm $(systemctl is-active picar-local-vlm) $(systemctl is-enabled picar-local-vlm)" | tee -a $O/bench.env
}
trap teardown EXIT
sudo systemctl isolate multi-user.target; sleep 5
sudo systemctl stop picar-stack picar-ngrok; sleep 20; sync
echo "== $(date +%T) found $TARGET; graphical now $(systemctl is-active graphical.target); units $(systemctl is-active picar-stack picar-ngrok picar-local-vlm | tr '\n' ' '); claude-desktop $(pgrep -xc claude-desktop); cache_mb [${EDGELLM_ENCODER_CACHE_MB:-unset}]; $(nvpmodel -q 2>/dev/null | head -1)" | tee $O/bench.env
( while :; do echo "$(date +%s) $(awk '/^MemAvailable/{print int($2/1024)}' /proc/meminfo)"; sleep 0.5; done ) > $O/bench.samples 2>&1 & SP=$!
cd ~/vision-picar && .venv/bin/python -m tools.jetson.bench_identity_trt \
  --driver $E/examples/llm/edgellm_identity --engine-dir $V/llm --visual-engine-dir $V/visual \
  --tokenizer $V/llm/tokenizer.json --plugin $E/libNvInfer_edgellm_plugin.so \
  --model-name Qwen2.5-VL-3B-Instruct --recordings recordings \
  --walk blue-bottle-20260907-142454 --walk blue-bottle-20260907-185007 \
  --walk blue-shoes-20260907-152528 --walk red-backpack-20260907-144856 \
  --out $O/TVE121b-299.json > $O/bench.log 2>&1
echo "== bench exit $? $(date +%T)" | tee -a $O/bench.env
