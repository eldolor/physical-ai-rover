#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
#
# Install (or re-install) the Jetson's three services from the repo
# (PLAN-ros-alignment.md 3.71; B5's first half):
#
#   picar-stack   service/tunnel/run.sh -- robot server, brain, proxy (:8080)
#   picar-ngrok   `ngrok start picar`, the public URL the deployed twin uses
#                 (until 3.392.D; `tailnet_serve.sh` serves the tailnet name)
#   picar-metrics `tools/jetson/hw_metrics.py` (3.366): the board's hardware
#                 metrics, a row a second, into ~/hw-metrics/
#   picar-backup  `tools/jetson/backup.py` (3.380): store-and-forward backup of
#                 recordings, hw-metrics, rotated logs, maps and the picar-*
#                 units and drop-ins (`config`) to S3, through the walks API
#                 with the rover token; /etc/logrotate.d/picar rotates the
#                 service logs
#   picar-local-vlm   service/local_vlm (3.80.B): the unit file only. It stays
#                 as this script found it (off on JetPack 7.2.1: 3.385's
#                 criterion 8, the user, 2026-12-20). PICAR_LOCAL_VLM=1 on the
#                 command line enables and restarts it; it needs
#                 ~/.vision-picar-local-vlm.env (README.md section 5).
#
# Run ON the Jetson, from the service worktree:
#   cd ~/vision-picar-service && bash tools/jetson/install_services.sh
#
# Needs, once (README.md section 7): ngrok in /usr/local/bin with the
# `picar` tunnel in ~/.config/ngrok/ngrok.yml, and the MAC's secret files
# copied over -- the twin holds the Mac's LOCAL_SECRET, so a Jetson with its
# own answers "Secret rejected".
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

[ -f "$HOME/.vision-picar-local-secrets" ] || { echo "missing ~/.vision-picar-local-secrets"; exit 1; }
source "$HERE/secrets_mode.sh"
owner_only "$HOME/.vision-picar-local-secrets"      # Y19 item 5: 600, as run.sh insists
# 3.380.G criterion 14: a board holds its rover token and nothing of the
# owner's. The walks secret (it reads and deletes every recording) and the
# fleet admin secret (it enrols and revokes every rover) are refused, in any
# of the board's secret files or the picar units and their drop-ins.
FORBIDDEN_RE='^[[:space:]]*(export[[:space:]]+)?(WALKS_SECRET|WALKS_SHARED_SECRET|FLEET_ADMIN_SECRET)=|Environment=.*(WALKS_SECRET|WALKS_SHARED_SECRET|FLEET_ADMIN_SECRET)='
UNIT_DIR="${PICAR_UNIT_DIR:-/etc/systemd/system}"   # the suite points it at a stand-in
HELD="$(grep -lE "$FORBIDDEN_RE" "$HOME"/.vision-picar-* "$UNIT_DIR"/picar-*.service "$UNIT_DIR"/picar-*.service.d/*.conf 2>/dev/null || true)"
if [ -n "$HELD" ]; then
  echo "refusing: this board holds the walks secret or the fleet admin secret, which only the owner keeps:" >&2
  echo "$HELD" | sed 's/^/  /' >&2
  echo "remove those lines; the board's own credential is ROVER_TOKEN in ~/.vision-picar-rover-token" \
       "(python3 -m tools.fleet.fleet enrol, on the owner's machine)" >&2
  exit 1
fi
if [ -f "$HOME/.vision-picar-rover-token" ]; then
  owner_only "$HOME/.vision-picar-rover-token"
else
  echo "WARNING: no ~/.vision-picar-rover-token: rollups and backups wait on the board until it is enrolled"
fi
command -v ngrok >/dev/null || { echo "ngrok is not installed"; exit 1; }
# Not under another session's bench (3.108 review): this restarts the stack,
# the tunnel and the VLM. Pass PICAR_BOARD_TOKEN when you hold the board.
source "$HERE/board_lock_check.sh"
ngrok config check >/dev/null

for unit in picar-stack picar-ngrok picar-local-vlm picar-metrics picar-backup; do
  sudo install -m 644 "$HERE/systemd/$unit.service" "/etc/systemd/system/$unit.service"
done
# 3.380.D: the service logs rotate into ~/log-archive/, which picar-backup sends.
install -d -m 750 "$HOME/log-archive"
sudo install -m 644 "$HERE/logrotate/picar" /etc/logrotate.d/picar
sudo logrotate --debug /etc/logrotate.d/picar >/dev/null 2>&1 \
  || echo "WARNING: logrotate --debug refused /etc/logrotate.d/picar; run it by hand to see why"
# The frame log (3.331.B) is set in a drop-in of picar-stack's when it is on;
# picar-backup sends its directory too.
FRAME_LOG="$(systemctl show picar-stack.service -p Environment --value | tr ' ' '\n' \
  | sed -n 's/^ROBOT_FRAME_LOG=//p' | tail -1)"
sudo install -d -m 755 /etc/systemd/system/picar-backup.service.d
if [ -n "$FRAME_LOG" ]; then
  # `%` is a systemd specifier: doubled.
  printf '[Service]\nEnvironment=BACKUP_ROOTS=frame-log=%s\n' "${FRAME_LOG//%/%%}" \
    | sudo tee /etc/systemd/system/picar-backup.service.d/frame-log.conf >/dev/null
else
  sudo rm -f /etc/systemd/system/picar-backup.service.d/frame-log.conf
fi
[ -f "$HOME/.vision-picar-serverless-secrets" ] && owner_only "$HOME/.vision-picar-serverless-secrets"
# 3.380.H: picar-backup sends the picar-* units and drop-ins (the `config`
# root) but refuses one that assigns a secret-looking variable or passes a
# flag named like one a value that is not a path (decision 5: secrets are
# never in a backup); backup.py's SECRET_TEXT_RE is the same rule. Named
# here, after the units and drop-ins are written, so it is moved to a file
# under ~ (EnvironmentFile=) rather than found missing from a restore.
SECRET_NAMES='(SECRET|TOKEN|PASSWORD|PASSWD|PASSPHRASE|API_?KEY|PRIVATE_?KEY|ACCESS_?KEY|CREDENTIAL)'
SECRET_FLAGS='(SECRET|TOKEN|PASSWORD|PASSWD|PASSPHRASE|API-?KEY|PRIVATE-?KEY|ACCESS-?KEY|CREDENTIAL)'
SECRET_ASSIGN_RE="^[[:space:]]*([^#;[:space:]].*)?(${SECRET_NAMES}[A-Za-z0-9_]*[[:space:]]*=|--[A-Za-z0-9-]{0,64}${SECRET_FLAGS}[A-Za-z0-9-]{0,64}(=|[[:space:]]+)([^/~%[:space:]]|%$|%[^A-Za-z]|%[A-Za-z]($|[^/])))"
UNSENT="$(grep -liE "$SECRET_ASSIGN_RE" "$UNIT_DIR"/picar-*.service "$UNIT_DIR"/picar-*.service.d/*.conf 2>/dev/null || true)"
if [ -n "$UNSENT" ]; then
  echo "WARNING: these assign a secret-looking variable, so picar-backup never sends them" \
       "(move the value to a mode-600 file under ~ and name it with EnvironmentFile=):" >&2
  echo "$UNSENT" | sed 's/^/  /' >&2
fi
# 3.137.C: the stack's user may run `systemctl poweroff` (approved by the
# user 2026-11-01). polkit 0.106+ reads JavaScript rules; older (Ubuntu 22.04,
# JetPack 6) reads .pkla files. Install the one this board reads, and remove
# the other so a polkit upgrade cannot find two.
PK_VER="$(pkaction --version 2>/dev/null | awk '{print $NF}')"
# Unknown is not "old": a rule polkit never reads grants nothing, and Shut
# down would then fail on the board while this said it worked (review).
[ -n "$PK_VER" ] || { echo "cannot read polkit's version (pkaction --version) -- not installing the power-off rule"; exit 1; }
PKLA=/etc/polkit-1/localauthority/50-local.d/50-picar-poweroff.pkla
RULES=/etc/polkit-1/rules.d/50-picar-poweroff.rules
if [ "$(printf '%s\n0.106\n' "$PK_VER" | sort -V | head -1)" = "0.106" ]; then
  sudo install -m 644 "$HERE/systemd/50-picar-poweroff.rules" "$RULES"
  sudo rm -f "$PKLA"
else
  sudo install -d -m 755 "$(dirname "$PKLA")"
  sudo install -m 644 "$HERE/systemd/50-picar-poweroff.pkla" "$PKLA"
  sudo rm -f "$RULES"
fi
echo "polkit ${PK_VER:-unknown}: the stack's user may power the board off"
sudo systemctl daemon-reload
sudo systemctl enable picar-stack.service picar-ngrok.service picar-metrics.service picar-backup.service
sudo systemctl restart picar-stack.service picar-ngrok.service picar-metrics.service picar-backup.service
for _ in $(seq 1 60); do
  curl -sf -m 3 http://127.0.0.1:8080/brain/health >/dev/null && break
  sleep 1
done
# The local VLM: as found, unless PICAR_LOCAL_VLM=1 asks for it (3.385.F). Its
# env file alone enabled it from 3.108 on, so any re-install undid the user's
# "off". As found means: a stopped VLM stays stopped, a running one restarts on
# the code just installed (3.76 P1), and one a killed bench held off comes
# back if it is enabled. With the opt-in: enabled and restarted on its own, after the stack
# answers (two big loads at once), so a VLM problem never fails the stack's
# install.
# Its start limit (4 in 15 min) is left as it is: a VLM it has stopped stays
# stopped until `sudo systemctl reset-failed picar-local-vlm` by hand.
# A hold flag ("<pid> <start time>") whose bench is gone would skip the start
# without a word; one whose bench is alive is left, and the VLM with it.
source "$HERE/vlm_hold.sh"
VLM_HELD_BY_BENCH=
VLM_WAS_HELD=
if [ -e "$VLM_HOLD_FLAG" ]; then
  if vlm_owner_alive; then
    VLM_HELD_BY_BENCH=1
    echo "WARNING: a bench ($(cat "$VLM_HOLD_FLAG")) holds the VLM off -- leaving it"
  else
    echo "WARNING: clearing a stale $VLM_HOLD_FLAG"; sudo rm -f "$VLM_HOLD_FLAG"
    VLM_WAS_HELD=1
  fi
fi
if [ "${PICAR_LOCAL_VLM:-}" != 1 ]; then
  VLM_FOUND="$(systemctl is-enabled picar-local-vlm.service 2>/dev/null || true)"
  if [ -z "$VLM_HELD_BY_BENCH" ]; then
    VLM_VERB=try-restart                       # starts nothing that is stopped
    [ -n "$VLM_WAS_HELD" ] && [ "$VLM_FOUND" = enabled ] && VLM_VERB=restart
    sudo systemctl "$VLM_VERB" picar-local-vlm.service || echo "WARNING: picar-local-vlm did not restart"
  fi
  echo "picar-local-vlm: left as found (${VLM_FOUND:-unknown});" \
       "PICAR_LOCAL_VLM=1 enables and starts it (README section 5)"
elif [ -n "$VLM_HELD_BY_BENCH" ]; then
  echo "WARNING: PICAR_LOCAL_VLM=1 not applied under the bench's hold -- run this again after it"
elif [ -f "$HOME/.vision-picar-local-vlm.env" ]; then
  sudo systemctl enable picar-local-vlm.service || echo "WARNING: picar-local-vlm not enabled"
  sudo systemctl restart picar-local-vlm.service || echo "WARNING: picar-local-vlm did not restart"
else
  echo "WARNING: PICAR_LOCAL_VLM=1 but no ~/.vision-picar-local-vlm.env -- picar-local-vlm left as found" \
       "(README section 5)"
fi
# 3.392: the proxy on the board's tailnet name over HTTPS, tailnet only.
# ngrok keeps running beside it until 3.392.D (the user's yes). A board that
# is not on the tailnet yet gets a WARNING, never a failed install. Before the
# two checks below, which end the script under set -e (review of B).
if command -v tailscale >/dev/null; then
  bash "$HERE/tailnet_serve.sh" \
    || echo "WARNING: the tailnet HTTPS name is not serving (above); the board is still reached through ngrok"
else
  echo "WARNING: tailscale is not installed: the board is reached only through ngrok (README section 5, \"The tailnet\")"
fi
systemctl is-active picar-stack.service picar-ngrok.service picar-metrics.service picar-backup.service
echo "picar-local-vlm: $(systemctl is-active picar-local-vlm.service || true)"   # loads for ~15 s
curl -s -m 5 http://127.0.0.1:8080/brain/health | head -c 160; echo
