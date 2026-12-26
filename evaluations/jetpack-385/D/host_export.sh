#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
# 3.385.D, on the rented export host (g6.2xlarge, DL base AMI, Ubuntu 22.04):
# Qwen2.5-VL-3B-Instruct -> Edge-LLM v0.12.1 ONNX by VE's recipe (3.78
# amendment 4): INT4 AWQ LLM, FP16 visual, reduced vocabulary (input_aware
# 16,384 + 3.78's forced ids, padded to a multiple of 128 from 32,768) and
# --fp8-embedding. The weights come from the desktop through S3 ($S3/model/);
# cnn_dailymail (calibration and vocabulary) is fetched here only (the user's
# yes, 2026-12-18) and goes with the host. Results -> $S3/result/.
set -euo pipefail
W=/opt/d; mkdir -p $W; cd $W
S3="$1"
exec > >(tee -a $W/export.log) 2>&1
step() { echo "== $(date +%T) $*"; aws s3 cp $W/export.log "$S3/result/export.log" --only-show-errors || true; }
step "setup"
test -x $HOME/.local/bin/uv || curl -LsSf https://astral.sh/uv/install.sh | sh
U=$HOME/.local/bin/uv
test -x venv/bin/python || $U venv -q -p 3.12 venv
. venv/bin/activate
# The release's published wheel with the export tools' extras (its docs:
# "Export and quantize checkpoints, or use LoRA, vocabulary, and audio tools").
$U pip install -q "tensorrt-edgellm[quantize,onnx,vocab]==0.12.1"
P=$(python -c "import importlib.util as u; print(u.find_spec('tensorrt_edgellm').submodule_search_locations[0])")
# 3.78's patch: this huggingface_hub rejects the bare dataset id.
grep -rl "\"cnn_dailymail\"" "$P" | xargs -r sed -i 's/"cnn_dailymail"/"abisee\/cnn_dailymail"/g'
python -c "import torch; print('torch', torch.__version__, torch.cuda.get_device_name(0))"
$U pip list 2>/dev/null | grep -i -E "tensorrt|modelopt|transformers|^torch |^onnx |^datasets" || true
step "weights"
aws s3 sync "$S3/model/" Qwen2.5-VL-3B-Instruct/ --only-show-errors
aws s3 cp "$S3/in/" . --recursive --only-show-errors
(cd Qwen2.5-VL-3B-Instruct && sha256sum -c ../SHA256SUMS)
step "quantize int4_awq"
tensorrt-edgellm-quantize llm --model-dir Qwen2.5-VL-3B-Instruct --quantization int4_awq --output-dir q25-q
step "reduce vocab"
tensorrt-edgellm-reduce-vocab --model-dir Qwen2.5-VL-3B-Instruct --output-dir rv16k --reduced-vocab-size 16384 --method input_aware --max-samples 50000
tensorrt-edgellm-reduce-vocab --model-dir Qwen2.5-VL-3B-Instruct --output-dir rv32k --reduced-vocab-size 32768 --method input_aware --max-samples 50000
python edgellm_vocab_map.py --base rv16k --pad rv32k --forced forced_ids.json --vocab-size 151665 --out reduced_vocab
cat reduced_vocab/reduced_vocab.json
step "export VE"
tensorrt-edgellm-export q25-q onnx-VE --reduced-vocab-dir reduced_vocab/ --fp8-embedding
find onnx-VE -maxdepth 2 | head -40
step "upload"
tar -cf onnx-VE.tar onnx-VE reduced_vocab
sha256sum onnx-VE.tar | tee onnx-VE.tar.sha256
aws s3 cp onnx-VE.tar "$S3/result/onnx-VE.tar" --only-show-errors
aws s3 cp onnx-VE.tar.sha256 "$S3/result/" --only-show-errors
step "DONE"
