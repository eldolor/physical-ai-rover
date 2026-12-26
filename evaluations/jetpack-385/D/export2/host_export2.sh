#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
# 3.385.D retry export, on the rented host (g6.2xlarge, DL base AMI, Ubuntu
# 22.04). The first export's recipe (../host_export.sh) with one change: the
# INT4 AWQ calibration. Stages, each run by hand through `ec2.sh run`:
#   setup     the wheel, the weights, cnn_dailymail into the HF cache
#   inspect   the quantizer's help and its calibration source (read, not run)
#   quantize  QARGS (the calibration change) under HF_HUB_OFFLINE=1, so no
#             dataset beyond cnn_dailymail can be fetched
#   finish    reduce-vocab, export, tar, upload (as the first export)
# Usage: host_export2.sh <stage> <s3-uri> [quantize args...]
set -euo pipefail
STAGE="$1"; S3="$2"; shift 2
W=/opt/d; mkdir -p $W; cd $W
exec > >(tee -a $W/export.log) 2>&1
step() { echo "== $(date +%T) $*"; aws s3 cp $W/export.log "$S3/result/export.log" --only-show-errors || true; }
U=$HOME/.local/bin/uv
case "$STAGE" in
setup)
  step "setup"
  test -x $U || curl -LsSf https://astral.sh/uv/install.sh | sh
  test -x venv/bin/python || $U venv -q -p 3.12 venv
  . venv/bin/activate
  $U pip install -q "tensorrt-edgellm[quantize,onnx,vocab]==0.12.1"
  P=$(python -c "import importlib.util as u; print(u.find_spec('tensorrt_edgellm').submodule_search_locations[0])")
  grep -rl "\"cnn_dailymail\"" "$P" | xargs -r sed -i 's/"cnn_dailymail"/"abisee\/cnn_dailymail"/g' || true
  python -c "import torch; print('torch', torch.__version__, torch.cuda.get_device_name(0))"
  $U pip list 2>/dev/null | grep -i -E "tensorrt|modelopt|transformers|^torch |^onnx |^datasets" || true
  step "weights"
  aws s3 sync "$S3/model/" Qwen2.5-VL-3B-Instruct/ --only-show-errors
  aws s3 cp "$S3/in/" . --recursive --only-show-errors
  (cd Qwen2.5-VL-3B-Instruct && sha256sum -c ../SHA256SUMS)
  step "cnn_dailymail"
  python -c "import datasets; d=datasets.load_dataset('abisee/cnn_dailymail','3.0.0'); print(d)"
  du -sh ~/.cache/huggingface || true
  step "setup done" ;;
inspect)
  . venv/bin/activate
  P=$(python -c "import importlib.util as u; print(u.find_spec('tensorrt_edgellm').submodule_search_locations[0])")
  echo "P=$P"
  tensorrt-edgellm-quantize llm --help || true
  grep -rn -i "calib\|mmmu\|forward_loop\|num_samples\|seq_len\|cnn_dailymail" "$P" --include=*.py | grep -v "^.*#" | head -120 ;;
textcal)
  # The calibration change. v0.12.1 calibrates INT4 AWQ of a VLM on MMMU
  # images (calibrate_on_images, from _is_image_blind_calibration). In the
  # first export every one of the LLM's 252 linears then had NaN in its
  # awq_lite act_scale (layer 0 included, so the NaN entered at the visual
  # tower's output), AWQ was switched off for each, and each got
  # pre_quant_scale=1. Back to October's VE recipe: text calibration on
  # cnn_dailymail (512 samples, 512 tokens, batches of 16), no image dataset.
  . venv/bin/activate
  Q=venv/lib/python3.12/site-packages/tensorrt_edgellm/quantization/quantize.py
  test -f $Q.orig || cp $Q $Q.orig
  python - "$Q" <<'PY'
import sys
p = sys.argv[1]; s = open(p).read()
old = """        calibrate_on_images = (visual_quantization is not None
                               or _is_image_blind_calibration("""
new = """        calibrate_on_images = (visual_quantization is not None
                               or False and _is_image_blind_calibration("""
assert s.count(old) == 1, "anchor not found"
open(p, "w").write(s.replace(old, new))
PY
  diff $Q.orig $Q || true ;;
quantize)
  . venv/bin/activate
  step "quantize int4_awq: $*"
  rm -rf q25-q; L0=$(wc -l < export.log)
  HF_HUB_OFFLINE=1 HF_DATASETS_OFFLINE=1 tensorrt-edgellm-quantize llm --model-dir Qwen2.5-VL-3B-Instruct --quantization int4_awq --output-dir q25-q "$@"
  echo "forced pre_quant_scale=1: $(tail -n +$L0 export.log | tr '\r' '\n' | grep -c 'Forcing pre_quant_scale=1' || true)"
  step "quantize done" ;;
finish)
  . venv/bin/activate
  step "reduce vocab"
  rm -rf rv16k rv32k reduced_vocab onnx-VE
  tensorrt-edgellm-reduce-vocab --model-dir Qwen2.5-VL-3B-Instruct --output-dir rv16k --reduced-vocab-size 16384 --method input_aware --max-samples 50000
  tensorrt-edgellm-reduce-vocab --model-dir Qwen2.5-VL-3B-Instruct --output-dir rv32k --reduced-vocab-size 32768 --method input_aware --max-samples 50000
  python edgellm_vocab_map.py --base rv16k --pad rv32k --forced forced_ids.json --vocab-size 151665 --out reduced_vocab
  cat reduced_vocab/reduced_vocab.json
  step "export VE"
  tensorrt-edgellm-export q25-q onnx-VE --reduced-vocab-dir reduced_vocab/ --fp8-embedding
  find onnx-VE -maxdepth 2 | head -40
  grep -rn -i "image_tokens" onnx-VE --include=*.json | head || true
  step "upload"
  tar -cf onnx-VE.tar onnx-VE reduced_vocab
  sha256sum onnx-VE.tar | tee onnx-VE.tar.sha256
  aws s3 cp onnx-VE.tar "$S3/result/onnx-VE.tar" --only-show-errors
  aws s3 cp onnx-VE.tar.sha256 "$S3/result/" --only-show-errors
  step "DONE" ;;
esac
