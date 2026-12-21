#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
# 3.396.B, criteria 5 and 6: the nightly's own service, started by hand.
#   nightly_trial.sh <name> <commit> [ENV=VALUE ...]
# The service file is the one `--units` writes, under the name
# picar-nightly-trial and in the user manager's runtime folder (gone at the
# next restart): no timer, nothing enabled, no email. The main checkout is a
# scratch clone whose origin/dev is <commit>, with the real venv, the real
# desktop lock and a copy of the real retry log.
set -eu
name=$1; commit=$2; shift 2
real=$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)")
sha=$(git rev-parse "$commit")
T=/var/tmp/b/nt-$name; mkdir "$T"
git clone -q --bare --shared "$real/.git" "$T/origin.git"      # nothing is pushed anywhere
git -C "$T/origin.git" update-ref refs/heads/dev "$sha"
git clone -q -b dev "$T/origin.git" "$T/main"
ln -s "$real/.venv" "$T/main/.venv"
mkdir "$T/main/.git/plan-gate" "$T/logs"
cp "$real/.git/plan-gate/timing-retries.log" "$T/main/.git/plan-gate/"
for kv in "$@"; do export "${kv?}"; done       # the unit's own time limit reads them too
sh "$T/main/tools/nightly_suite.sh" --units "$T/units"
run="$XDG_RUNTIME_DIR/systemd/user"; mkdir -p "$run/picar-nightly-trial.service.d"
cp "$T/units/picar-nightly.service" "$run/picar-nightly-trial.service"
{ echo "[Service]"
  for kv in NIGHTLY_EMAIL= NIGHTLY_WINDOW= "NIGHTLY_LOG_DIR=$T/logs" "PICAR_DESKTOP_LOCK_DIR=$real/.git" "$@"; do
    echo "Environment=\"$kv\""
  done; } > "$run/picar-nightly-trial.service.d/trial.conf"
systemctl --user daemon-reload
start=$(date +%s)
systemctl --user start picar-nightly-trial.service && rc=0 || rc=$?
echo "service: rc $rc, $(( $(date +%s) - start )) s in all"
cat "$T/logs/nightly-latest.txt"
journalctl --user --since "@$start" -o cat --no-pager | grep -E "picar-nightly-suite-.*(peak|OOM|killed)" || true
echo "left running:"; systemctl --user list-units --no-legend 'picar-nightly*' || true
