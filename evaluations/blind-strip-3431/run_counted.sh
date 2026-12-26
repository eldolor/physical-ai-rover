#!/usr/bin/env bash
# 3.431's counted sweeps (M40's yes): seed 1, OFF and ON, plus bar 3's
# seed-0 OFF rows. Run from the repository root; each sweep uses every core.
set -euo pipefail
OUT=evaluations/blind-strip-3431/counted
mkdir -p "$OUT"
sweep() { python -m tests.blind_strip_sweep "$@" > /dev/null; }
for arm in OFF ON; do
  for m in 5 20; do
    for sp in 25 50; do
      for k in approach pivot pivot-unseen blind-ahead; do
        sweep $arm $m $k $sp 1 60 "$OUT/$arm-$m-$k-s$sp.json"
      done
    done
    for k in reverse removed removed-behind approach-wheels pivot-wheels; do
      sweep $arm $m $k 25 1 60 "$OUT/$arm-$m-$k-s25.json"
    done
  done
  for enc in 1.05 0.95; do
    for k in approach pivot; do
      sweep $arm 20 $k 25 1 60 "$OUT/$arm-20-$k-s25-enc$enc.json" $enc
    done
  done
done
# Bar 3: this branch's OFF on seed 0 against repro-dev/.
for m in 5 20; do
  for sp in 25 50; do
    for k in approach pivot pivot-unseen blind-ahead; do
      sweep OFF $m $k $sp 0 60 "$OUT/seed0-OFF-$m-$k-s$sp.json"
    done
  done
done
# Bars 5-8, 12, 13 and M40 (a): the missions, 3.239's 55 starts.
for arm in C Q P W; do
  for set in OFF ON; do
    python evaluations/blind-strip-3431/missions.py $set $arm survey "$OUT/missions-$set-$arm-survey.json" > /dev/null
  done
done
for set in OFF ON; do
  python evaluations/blind-strip-3431/missions.py $set C find "$OUT/missions-$set-C-find.json" > /dev/null
done
echo done
