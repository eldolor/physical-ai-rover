#!/usr/bin/env bash
# 3.431's mission sets (bars 5-8, 12, 13; M40 (a)), each "SETTING:ARM:KIND"
# given; a set whose output exists is skipped. Run from the repository root.
set -euo pipefail
OUT=evaluations/blind-strip-3431/counted
for spec in "$@"; do
  IFS=: read -r set arm kind <<< "$spec"
  f="$OUT/missions-$set-$arm-$kind.json"
  [ -s "$f" ] && continue
  python evaluations/blind-strip-3431/missions.py "$set" "$arm" "$kind" "$f" > /dev/null
done
echo done
