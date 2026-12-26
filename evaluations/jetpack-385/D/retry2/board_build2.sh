#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
# 3.385.D retry, on the board: VE's engines from the second export, as
# ../board_build.sh built the first, with the visual engine limited to 391
# image tokens (D's frames). Edge-LLM v0.12.1's builders from ~/bench-385D.
# The twin's units stop and an 8 GB swapfile is added for the builds only;
# both are put back after.
set -u
: "${PICAR_BOARD_TOKEN:?run under tools/jetson/board_lock.py}"
D=~/bench-385D2; W=$D/VE; O=$D/out; mkdir -p $O
B=~/bench-385D/ell121/build/bin
export EDGELLM_PLUGIN_PATH=~/bench-385D/ell121/build/libNvInfer_edgellm_plugin.so
was=$(systemctl is-active picar-stack picar-ngrok | tr '\n' ' ')
sudo systemctl stop picar-stack picar-ngrok; sleep 3
sudo fallocate -l 8G /swap-385d2 && sudo chmod 600 /swap-385d2 && sudo mkswap /swap-385d2 >/dev/null && sudo swapon /swap-385d2
s=$(date +%s); $B/llm_build --onnx-dir $W/onnx/llm --engine-dir $W/engines/llm --max-batch-size 1 --max-input-len 1024 --max-kv-cache-capacity 1024 > $O/llm_build.log 2>&1; echo "llm_build exit $? $(( $(date +%s)-s ))s" | tee -a $O/build.log
s=$(date +%s); $B/visual_build --onnx-dir $W/onnx/visual --engine-dir $W/engines --min-image-tokens 128 --max-image-tokens 391 --max-image-tokens-per-image 391 > $O/visual_build.log 2>&1; echo "visual_build exit $? $(( $(date +%s)-s ))s" | tee -a $O/build.log
du -sh $W/engines/* | tee -a $O/build.log
find $W/engines -type f | sort | xargs ls -l | tee -a $O/build.log
find $W/engines -type f | sort | xargs sha256sum | tee $O/engines.sha256
sudo swapoff /swap-385d2 && sudo rm -f /swap-385d2
sudo systemctl start picar-stack picar-ngrok
echo "BUILD DONE; units were [$was] now $(systemctl is-active picar-stack) $(systemctl is-active picar-ngrok); swap $(swapon --show=NAME --noheadings | grep -c swap-385d2)" | tee -a $O/build.log
