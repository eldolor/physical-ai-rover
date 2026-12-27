#!/usr/bin/env bash
# 3.446.B's counted runs, both arms, seed 3446. Bars 5, 9, 11 and 12 are run by hand.
#   bash evaluations/sim-depth-bumper-3446/run.sh <base tree> <branch tree> <rows>
# SEED and N (a divisor of every sample) are for a dry run only; the bars name 3446 and 1.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd); base=$(cd "$1" && pwd); branch=$(cd "$2" && pwd)
[ ! -e "$3" ] || { echo "$3 exists: rows are never mixed"; exit 1; }
mkdir -p "$3"; out=$(cd "$3" && pwd); s=${SEED:-3446}; n=${N:-1}
unset PICAR_3446 PICAR_3446_STEP
py() { (cd "$tree" && PICAR_3446_ROWS="$out/$arm" python "$here/$1.py" "${@:2}"); }
for arm in base branch; do
  tree=${!arm}; mkdir -p "$out/$arm"; 
  { git -C "$tree" rev-parse HEAD; git -C "$tree" status --porcelain -- sim robot brain control world config bodies tests; } > "$out/$arm/commit"
  py errors "$s" $((20 / n)); py veto - "$s" $((60 / n)); py disc
  for stop in 5 20; do
    for a in "0.1 0" "0.3 0" "0.1 2"; do py truth $stop "$s" $((15 / n)) $a; done
    py astern $stop "$s" $((15 / n)); py missions rule $stop "$s" $((40 / n))
  done
  py missions explore 300 $((300 + 60 / n)); py same digest "$s" $((500 / n)); py same noise "$s" $((200 / n))
done
arm=step tree=$branch; PICAR_3446_STEP=0.06 py same digest "$s" $((500 / n))
for _ in 1 2 3 4 5; do for arm in base branch; do tree=${!arm}; py same cost "$s" $((2000 / n)) >> "$out/$arm/cost.txt"; done; done
eval "$(cd "$branch" && python tools/plan_section.py env 3.446)"
[ -n "${NOLIVE:-}" ] || for arm in base branch; do tree=${!arm}; py live; done
