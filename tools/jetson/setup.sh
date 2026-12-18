#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
#
# Set the project up on the Jetson -- PLAN-ros-alignment.md 3.33, steps 3 and 5;
# the JetPack 7 half is 3.385.C.
# Run ON the Jetson, from the repo root, after JetPack 6.2.x or 7.2.1 is installed:
#
#   bash tools/jetson/setup.sh
#
# Idempotent: safe to run again. It CHECKS before it installs and stops at
# the first thing that is wrong, rather than working around it -- every
# step here is one of 3.33's stop points.
#
# It reads the L4T release and takes one of two paths; any other release stops.
#
# Why each choice on JetPack 6 (researched 2026-10-02):
# * Python 3.10: JetPack 6 is Ubuntu 22.04, and NVIDIA's CUDA builds of
#   torch exist only for cp310. The project's laptop .venv is 3.13; the
#   code compiles and its suite runs under 3.10 (checked in Docker).
# * torch 2.8.0 / torchvision 0.23.0 from the Jetson AI Lab index
#   (pypi.jetson-ai-lab.io/jp6/cu126 -- the old .dev domain is gone). A
#   plain `pip install torch` gets a CPU-only build on aarch64; PyPI's
#   cu126 wheels fail here with "no kernel image is available".
# * libcusolver: the forum fix for torch 2.8 on JetPack 6.2.1.
# * numpy<2 (found on the board, 2026-10-04): the Jetson AI Lab torch 2.8
#   wheel is built against NumPy 1.x. With NumPy 2 torch imports and runs
#   on cuda, but its numpy bridge is gone, and every detector call fails
#   with "Numpy is not available". pip then settles on opencv-python 4.11.
#
# And on JetPack 7.2.1 (3.385.C, researched 2026-12-17):
# * 7.2.1 exactly, not 7.2.2: 7.2.2 ships TensorRT 11, and Edge-LLM supports
#   Orin with TensorRT 10 only. Both come from one apt suite, so the pin file
#   (apt/picar-jetpack-7.2.1.pref) goes in BEFORE the first apt-get.
# * Python 3.12: Ubuntu 24.04's own.
# * torch from upstream's cu132 index: NVIDIA has no Jetson wheel for JetPack 7
#   and points Orin at upstream (forum, 2026-06-10). 2.12.0 is the version
#   NVIDIA ran on JetPack 7.2 there. It warns that compute capability 8.7 is
#   not in its list and runs on its sm_80 kernels. The wheels bring their own
#   CUDA libraries, so no libcusolver package.
# * numpy<2 stays, so opencv resolves to 4.11 as it does on JetPack 6, and
#   ultralytics, open_clip and transformers are held at the versions the 6.2.1
#   board ran (read 2026-12-17): criterion 6 compares JetPacks, not libraries.
# Override with JP7_TORCH / JP7_VISION to try another pair.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

NUMPY="numpy<2"
CONSTRAINTS="${SETUP_CONSTRAINTS:-/tmp/jetson-constraints.txt}"   # the suite points it at a stand-in

say() { printf '\n== %s\n' "$*"; }
die() { printf '\nSTOP: %s\n' "$*" >&2; exit 1; }

[ "$(uname -m)" = "aarch64" ] || die "not a Jetson (uname -m is $(uname -m))"
[ -f requirements.txt ] && [ -d brain ] || die "run from the repo root"

say "JetPack / L4T"
RELEASE_FILE="${NV_TEGRA_RELEASE:-/etc/nv_tegra_release}"   # the suite points it at a stand-in
cat "$RELEASE_FILE" 2>/dev/null || die "no $RELEASE_FILE -- is this JetPack?"
# "# R36 (release), REVISION: 4.4, GCID: ..." -> 36.4.4
L4T="$(sed -nE 's/^# R([0-9]+) .*REVISION: *([0-9.]+).*/\1.\2/p' "$RELEASE_FILE" | head -1)"
case "$L4T" in
  36.*)
    JETPACK=6; PYTHON=python3.10
    INDEX="https://pypi.jetson-ai-lab.io/jp6/cu126"
    TORCH="torch==2.8.0"; VISION="torchvision==0.23.0"
    APT="python3.10-venv python3-pip git curl libopenblas-dev libcusolver-12-6 libcusolver-dev-12-6"
    HELD=""; EXTRA="" ;;
  39.2.1)
    JETPACK=7; PYTHON=python3.12
    INDEX="https://download.pytorch.org/whl/cu132"
    TORCH="${JP7_TORCH:-torch==2.12.0+cu132}"; VISION="${JP7_VISION:-torchvision==0.27.0+cu132}"
    APT="python3.12-venv python3-pip git curl libopenblas-dev"
    HELD="ultralytics==8.4.173 open_clip_torch==3.3.0 transformers==5.18.0"
    # YOLOE's text prompt needs ultralytics' own CLIP tokenizer. JetPack 6's
    # board had it from ultralytics' runtime install; 7.2.1's first run had
    # not (3.385.C, 2026-12-17), so it is named here, at the 6.2.1 commit.
    EXTRA="clip @ git+https://github.com/ultralytics/CLIP.git@a13192f8cb767260d7dfd98c843b0716593169e7" ;;
  39.2.*)
    die "L4T $L4T: 3.385 runs on 39.2.1 (JetPack 7.2.1) only; 39.2.2 ships TensorRT 11, which Edge-LLM does not support on Orin" ;;
  *)
    die "expected L4T R36 (JetPack 6.x) or 39.2.1 (JetPack 7.2.1), not '${L4T:-unreadable}'" ;;
esac
echo "JetPack $JETPACK path (L4T $L4T)"
if [ "$JETPACK" = 7 ]; then
  say "pin apt to JetPack 7.2.1"
  sudo install -m 644 "$HERE/apt/picar-jetpack-7.2.1.pref" /etc/apt/preferences.d/picar-jetpack-7.2.1.pref
fi

say "power mode"
sudo nvpmodel -q || true
echo "(3.33 runs at 15 W; set it with: sudo nvpmodel -m <id> -- read the ids in /etc/nvpmodel.conf)"

say "system packages"
sudo apt-get update -qq
# shellcheck disable=SC2086  # a list of package names, split on purpose
sudo apt-get install -y -qq $APT >/dev/null

say "venv (.venv, $PYTHON)"
[ -d .venv ] || "$PYTHON" -m venv .venv
. .venv/bin/activate
[ "$(python -c 'import sys; print("python%d.%d" % sys.version_info[:2])')" = "$PYTHON" ] \
  || die ".venv is not $PYTHON -- it came from another JetPack; move it away and run again"
python -m pip install -q --upgrade pip

say "torch for JetPack $JETPACK ($TORCH from $INDEX)"
pip install -q "$TORCH" "$VISION" "$NUMPY" --index-url "$INDEX"
python - <<'EOF'
import torch
assert torch.cuda.is_available(), "torch.cuda.is_available() is False -- see 3.33 step 3"
x = torch.randn(1024, 1024, device="cuda")
torch.cuda.synchronize(); (x @ x).sum().item()
print("torch", torch.__version__, "on", torch.cuda.get_device_name(0), "-- OK")
EOF

say "project requirements (torch pinned so pip cannot replace it with a CPU build)"
# shellcheck disable=SC2086
printf '%s\n' "$TORCH" "$VISION" "$NUMPY" $HELD > "$CONSTRAINTS"
pip install -q -r requirements.txt numpy pytest -c "$CONSTRAINTS" \
    --extra-index-url "$INDEX"
pip install -q -r requirements-perception.txt -c "$CONSTRAINTS" \
    --extra-index-url "$INDEX"
[ -z "$EXTRA" ] || pip install -q "$EXTRA" -c "$CONSTRAINTS"
python -c "import torch; assert torch.cuda.is_available(), 'a requirement replaced torch with a CPU build'"
python -c "import numpy; assert numpy.__version__.startswith('1.'), f'numpy {numpy.__version__}: torch here needs numpy<2'"

say "the shipped pipeline on the GPU"
python - <<'EOF'
import base64, io
from PIL import Image
from brain.perceive import pipeline_for
from tools.jetson.bench_perception import detector_device
p = pipeline_for("red backpack")
# The detector picks its device when it first RUNS, so run it once on a
# blank frame -- no recordings needed yet.
buf = io.BytesIO()
Image.new("RGB", (640, 480), (128, 128, 128)).save(buf, "JPEG")
r = p.perceive({"image_base64": base64.b64encode(buf.getvalue()).decode(),
                "media_type": "image/jpeg", "image_width": 640})
# A detector that RAISED still has a device; only the status says it ran.
# (2026-10-04: with numpy 2 this read "cuda" on both while every call failed.)
assert r.status != "unavailable", f"the pipeline did not run: {r.reason}"
det = detector_device(p)
print("detector", p.detector.weights, "on", det, "| CLIP on", p.scorer.device)
assert p.scorer.device == "cuda", "CLIP is not on cuda"
assert det == "cuda", f"the detector ran on {det}, not cuda"
EOF

say "docker"
if ! command -v docker >/dev/null; then
    echo "docker is not installed -- 3.33 step 5 needs it (and the NVIDIA runtime)"
else
    docker --version
    docker info 2>/dev/null | grep -i -E "runtimes|default runtime" || true
fi

say "done -- next: pytest tests/ -q, then tools/jetson/bench_perception.py"
