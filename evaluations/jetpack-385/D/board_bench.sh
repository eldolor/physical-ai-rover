#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
# 3.385.D, on the board: VE's v0.12.1 engines through bench_identity_trt.py on
# D's 299 frames, idle, as 3.78 measured TVE-299.json (bars D2, D3). The
# twin's units stop and are put back as found; the local VLM stays off.
set -u
: "${PICAR_BOARD_TOKEN:?run under tools/jetson/board_lock.py}"
D=~/bench-385D; E=$D/ell121/build; V=$D/VE/engines; O=$D/out
was=$(systemctl is-active picar-stack picar-ngrok | tr '\n' ' ')
sudo systemctl stop picar-stack picar-ngrok; sleep 5
echo "units [$was] -> $(systemctl is-active picar-stack picar-ngrok picar-local-vlm | tr '\n' ' '); claude-desktop $(pgrep -xc claude-desktop); $(cat /sys/devices/platform/17000000.gpu/devfreq/17000000.gpu/cur_freq 2>/dev/null) $(nvpmodel -q 2>/dev/null | head -1)" | tee $O/bench.env
cd ~/vision-picar && .venv/bin/python -m tools.jetson.bench_identity_trt \
  --driver $E/examples/llm/edgellm_identity --engine-dir $V/llm --visual-engine-dir $V/visual \
  --tokenizer $V/llm/tokenizer.json --plugin $E/libNvInfer_edgellm_plugin.so \
  --model-name Qwen2.5-VL-3B-Instruct --recordings recordings \
  --walk blue-bottle-20260907-142454 --walk blue-bottle-20260907-185007 \
  --walk blue-shoes-20260907-152528 --walk red-backpack-20260907-144856 \
  --out $O/TVE121-299.json > $O/bench.log 2>&1
echo "bench exit $?" | tee -a $O/bench.env
sudo systemctl start picar-stack picar-ngrok
echo "BENCH DONE; units now $(systemctl is-active picar-stack picar-ngrok | tr '\n' ' ')" | tee -a $O/bench.env
