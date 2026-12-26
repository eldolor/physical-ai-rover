#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
# evaluations/ve-p90-3377/arms.sh -- 3.377.A's arms ON the board, from
# ~/bench-3377, under the board lock (run.py starts it through 3.136's
# board_run, which stops and restores the twin's units).
#   bash evaluations/ve-p90-3377/arms.sh <out-dir>
set -uo pipefail
source tools/jetson/board_lock_check.sh
source tools/jetson/vlm_hold.sh || { echo "STOP: no vlm_hold.sh"; exit 2; }
OUT="${1:?out dir}"; mkdir -p "$OUT"; OUT="$(cd "$OUT" && pwd)"
ENGINES="${ENGINES:?}"; EDGELLM="${EDGELLM:?}"
unset EDGELLM_ENCODER_CACHE_MB
source .venv/bin/activate
set -a; source ~/.vision-picar-local-secrets; set +a
export APP_SHARED_SECRET="$LOCAL_SECRET"
WAS=$(systemctl is-active graphical.target)
oom() { sudo dmesg | grep -ciE "killed process" || true; }
teardown() {
  echo "$(oom)" > "$OUT/oom_end"
  [ "$WAS" = active ] && sudo systemctl isolate graphical.target
  vlm_restore | tee -a "$OUT/run.log"
}
trap teardown EXIT
trap 'exit 143' TERM INT
vlm_hold "$OUT/vlm_hold.log" || { vlm_restore; trap - EXIT; exit 2; }
sudo systemctl isolate multi-user.target; sleep 5
sudo systemctl stop picar-stack picar-ngrok 2>/dev/null; sleep 10
echo "$(oom)" > "$OUT/oom_start"
sudo nvpmodel -q 2>&1 | grep -m1 'NV Power Mode' > "$OUT/nvpmodel.txt"
echo "== $(date +%T) rev $(git rev-parse --short HEAD); $(cat "$OUT/nvpmodel.txt"); desktop $(systemctl is-active gdm); vlm $(systemctl is-active picar-local-vlm); engines $ENGINES" | tee "$OUT/run.log"
PYTHONPATH=. python evaluations/ve-p90-3377/arms.py "$OUT" "$ENGINES" "$EDGELLM" &
P=$!
trap 'kill $P 2>/dev/null; wait $P; exit 143' TERM INT
wait $P
