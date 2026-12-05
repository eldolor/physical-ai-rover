#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
#
# 3.332.R1I: install one physics engine (or all four) in a Claude Code cloud
# container, so round 1's workers reproduce the same set-up.
#
#   bash evaluations/engine-reeval-3332/setup.sh <engine>...   # mujoco drake genesis chrono, or: all
#
# Plain bash, idempotent (a second run reuses what is there), run as root or
# with sudo. Everything lands under .engines/ next to this file (git-ignored):
#   .engines/venv-<engine>/    a Python venv per engine (mujoco, drake, genesis)
#   .engines/mamba/            micromamba and its env `chrono` (conda-forge)
# Each engine gets its own venv because torch (Genesis, ~7 GB) must not sit
# in the small ones, and the three do not share a numpy pin.
# Per-engine wall time and disk are appended to .engines/install-times.tsv.
#
# After installing, check it with:  .engines/venv-<engine>/bin/python smoke.py <engine>
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ENG="$HERE/.engines"
PY="${PYTHON:-python3}"
SUDO=""; [ "$(id -u)" -ne 0 ] && SUDO="sudo"
mkdir -p "$ENG"

# Pinned to the versions R1I recorded on 2026-12-04, so R1 and R2 compare like with like;
# override in the environment to try another.
MUJOCO_SPEC="${MUJOCO_SPEC:-mujoco==4.1.0}"
DRAKE_SPEC="${DRAKE_SPEC:-drake==1.58.0}"
GENESIS_SPEC="${GENESIS_SPEC:-genesis-world==1.5.0}"
TORCH_SPEC="${TORCH_SPEC:-torch==2.15.0}"      # PyPI's wheel: download.pytorch.org is blocked by the proxy
# Chrono: micromamba's official release binary, then conda-forge/projectchrono's pychrono.
# micro.mamba.pm is denied by the egress proxy; the GitHub releases repo serves the same binary.
MICROMAMBA_URL="${MICROMAMBA_URL:-https://github.com/mamba-org/micromamba-releases/releases/latest/download/micromamba-linux-64}"

log() { printf '[setup %s] %s\n' "$(date +%H:%M:%S)" "$*"; }

apt_egl() {
  # MuJoCo, Drake (VTK) and Genesis render through EGL; the container ships no libEGL.so.1.
  # ffmpeg and the DejaVu fonts are for the CAD-Rover clips (animate_*.py).
  if dpkg -s libegl1 libgles2 libegl-mesa0 libgl1-mesa-dri libgbm1 ffmpeg fonts-dejavu-core >/dev/null 2>&1; then
    log "apt packages already installed"; return
  fi
  log "apt: Mesa EGL, ffmpeg, DejaVu"
  $SUDO apt-get update -qq
  $SUDO apt-get install -y -qq libegl1 libgles2 libegl-mesa0 libgl1-mesa-dri libgbm1 ffmpeg fonts-dejavu-core
}

mkvenv() {  # mkvenv <engine>: create the venv if it is missing
  local v="$ENG/venv-$1"
  [ -x "$v/bin/python" ] || "$PY" -m venv "$v"
  "$v/bin/pip" install -q --upgrade pip
}

timed() {   # timed <engine> <function>: run it, append seconds and disk to the record
  local e="$1" t0 t1 dir="$ENG/venv-$1" kind=fresh; t0=$(date +%s)
  [ "$e" = chrono ] && dir="$ENG/mamba"
  [ -e "$dir" ] && kind=rerun       # a rerun only checks what is there: not an install time
  "$2"
  t1=$(date +%s)
  printf '%s\t%s\t%ss\t%s\t%s\n' "$(date -u +%FT%TZ)" "$e" "$((t1 - t0))" "$(du -sh "$dir" | cut -f1)" "$kind" >> "$ENG/install-times.tsv"
  log "$e: $((t1 - t0)) s"
}

inst_mujoco()  { mkvenv mujoco;  "$ENG/venv-mujoco/bin/pip"  install -q "$MUJOCO_SPEC" numpy pillow; }
inst_drake()   { mkvenv drake;   "$ENG/venv-drake/bin/pip"   install -q "$DRAKE_SPEC" numpy pillow; }
inst_genesis() { mkvenv genesis; "$ENG/venv-genesis/bin/pip" install -q "$TORCH_SPEC" "$GENESIS_SPEC" numpy pillow; }

inst_chrono() {
  # NOT RUN in the session that wrote this (3.332.R1I): the session's permission
  # check refused the micromamba download. Untested here; see chrono/SETUP.md.
  # Set MICROMAMBA_SHA256 to verify the binary before it is made executable.
  local mm="$ENG/mamba/micromamba" root="$ENG/mamba/root"
  mkdir -p "$ENG/mamba"
  if [ ! -x "$mm" ]; then
    curl -fsSL -o "$mm.part" "$MICROMAMBA_URL" || { echo "micromamba download failed" >&2; return 1; }
    if [ -n "${MICROMAMBA_SHA256:-}" ]; then
      echo "$MICROMAMBA_SHA256  $mm.part" | sha256sum -c - || { rm -f "$mm.part"; return 1; }
    fi
    chmod +x "$mm.part" && mv "$mm.part" "$mm"
  fi
  if ! "$mm" run -r "$root" -n chrono python -c 'import pychrono' >/dev/null 2>&1; then
    rm -rf "$root/envs/chrono"      # a half-made env from an interrupted run
    "$mm" create -y -r "$root" -n chrono -c projectchrono -c conda-forge python=3.11 pychrono numpy pillow matplotlib
  fi
}

check() {   # a one-line import check per engine
  case "$1" in
    mujoco)  MUJOCO_GL=egl "$ENG/venv-mujoco/bin/python" -c 'import mujoco; print("mujoco", mujoco.__version__)' ;;
    drake)   "$ENG/venv-drake/bin/python" -c 'import pydrake.all, pydrake.common as c; print("drake", c.__file__ and "ok")' ;;
    genesis) "$ENG/venv-genesis/bin/python" -c 'import genesis, torch; print("genesis", genesis.__version__, "torch", torch.__version__)' ;;
    chrono)  "$ENG/mamba/micromamba" run -r "$ENG/mamba/root" -n chrono python -c 'import pychrono; print("pychrono ok")' ;;
  esac
}

[ $# -ge 1 ] || { echo "usage: $0 <mujoco|drake|genesis|chrono|all>..." >&2; exit 2; }
engines=("$@"); [ "$1" = all ] && engines=(mujoco drake genesis chrono)

for e in "${engines[@]}"; do
  case "$e" in
    mujoco|drake|genesis) apt_egl ;;   # Drake's VTK renderer loads libEGL.so.1 too
    chrono) ;;
    *) echo "unknown engine: $e" >&2; exit 2 ;;
  esac
  timed "$e" "inst_$e"
  check "$e"
done
log "done: ${engines[*]}"
