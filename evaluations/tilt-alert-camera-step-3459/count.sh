#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
# 3.459.B: the count, once, in this order and one job at a time; about 20 minutes. `plants`: each planted fault on its live bar
# instead, a few runs each, and every one of them must come out MISSED. Neither runs a job twice.
set -u
cd "$(dirname "$0")/../.."
D=evaluations/tilt-alert-camera-step-3459
if [ "${1:-count}" = plants ]; then
  O=$D/uncounted
  one() { echo "== $1, planted: $2"; python $D/count.py "$1" "$O/planted-$1-$2.jsonl" --plant "$2" --n "${3:-3}"; }
  one false old; one stops old; one stops never; one stops flicker; one agree never; one gaps observe; one moves slow 1
  for p in writes keeps observes; do echo "== replay, planted: $p"; python $D/replay.py --plays 20 --threads 4 --plant $p; done
  echo "== page, planted: old"; python $D/page.py $O/planted-page-old.jsonl --n 1 --plant old
  exit 0
fi
O=$D/count
mkdir "$O" || exit 1                     # the count runs once
exec > >(tee "$O/said.txt") 2>&1
{ git rev-parse HEAD; git status --short -- robot tests $D; uptime; } > $O/at.txt
for job in false agree gaps noimu health moves stops; do echo "== $job"; python $D/count.py $job $O/$job.jsonl; uptime; done
echo "== replay"; python $D/replay.py
echo "== page"; python $D/page.py $O/page.jsonl
uptime
