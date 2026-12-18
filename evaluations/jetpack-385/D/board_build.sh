#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
# 3.385.D, on the board (JetPack 7.2.1, Edge-LLM v0.12.1): VE's engines from
# the export host's ONNX with VE's flags (batch 1, input 1024, KV 1024, 128-512
# image tokens). As 3.80.K: the twin's units stop and a temporary 8 GB
# swapfile is added for the builds only; both are put back after.
set -u
: "${PICAR_BOARD_TOKEN:?run under tools/jetson/board_lock.py}"
D=~/bench-385D; W=$D/VE; O=$D/out; mkdir -p $O
B=$D/ell121/build/bin
export EDGELLM_PLUGIN_PATH=$D/ell121/build/libNvInfer_edgellm_plugin.so
was=$(systemctl is-active picar-stack picar-ngrok | tr '\n' ' ')
sudo systemctl stop picar-stack picar-ngrok; sleep 3
sudo fallocate -l 8G /swap-385d && sudo chmod 600 /swap-385d && sudo mkswap /swap-385d >/dev/null && sudo swapon /swap-385d
s=$(date +%s); $B/llm_build --onnx-dir $W/onnx/llm --engine-dir $W/engines/llm --max-batch-size 1 --max-input-len 1024 --max-kv-cache-capacity 1024 > $O/llm_build.log 2>&1; echo "llm_build exit $? $(( $(date +%s)-s ))s" | tee -a $O/build.log
s=$(date +%s); $B/visual_build --onnx-dir $W/onnx/visual --engine-dir $W/engines --min-image-tokens 128 --max-image-tokens 512 --max-image-tokens-per-image 512 > $O/visual_build.log 2>&1; echo "visual_build exit $? $(( $(date +%s)-s ))s" | tee -a $O/build.log
du -sh $W/engines/* | tee -a $O/build.log
find $W/engines -type f | sort | xargs sha256sum | tee $O/engines.sha256
sudo swapoff /swap-385d && sudo rm -f /swap-385d
sudo systemctl start picar-stack picar-ngrok
echo "BUILD DONE; units were [$was] now $(systemctl is-active picar-stack) $(systemctl is-active picar-ngrok); swap $(swapon --show=NAME --noheadings | grep -c swap-385d)" | tee -a $O/build.log
