#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
#
# 3.392: serve the tunnel proxy (127.0.0.1:8080) on the board's tailnet name
# over HTTPS, to the tailnet only.
#
#   https://<board>.<tailnet>.ts.net/        -> the robot server (and the twin)
#   https://<board>.<tailnet>.ts.net/brain/* -> the brain
#
# Tailscale provisions the certificate, so the phone's browser treats the page
# as secure and the Record tab keeps the camera. Funnel (the public internet)
# is refused: this exists to take the board off it.
#
# Run ON the Jetson; install_services.sh calls it. Needs, once (README.md
# section 5, "The tailnet"): Tailscale installed, `sudo tailscale up` signed in
# by the user, and MagicDNS and HTTPS certificates on in the tailnet's admin
# console. Idempotent: a correct serve entry is left alone.
set -euo pipefail

TARGET="http://127.0.0.1:8080"

command -v tailscale >/dev/null || {
  echo "tailscale is not installed (tools/jetson/README.md section 5, \"The tailnet\")" >&2; exit 1; }

STATUS="$(tailscale status --json 2>/dev/null || true)"
read -r STATE NAME < <(printf '%s' "$STATUS" | python3 -I -c '
import json, sys
try:
    d = json.load(sys.stdin)
except ValueError:
    d = {}
name = ((d.get("Self") or {}).get("DNSName") or "").rstrip(".")
print(d.get("BackendState") or "unknown", name or "-")
') || { STATE=unknown; NAME=-; }
[ "$STATE" = "Running" ] || {
  echo "tailscale is not up ($STATE): run \`sudo tailscale up\` and sign in" >&2; exit 1; }
[ "$NAME" != "-" ] || {
  echo "the board has no tailnet DNS name: turn MagicDNS on in the tailnet's admin console" >&2; exit 1; }

# The serve config as JSON (`{}` or nothing when none is set), read with the
# same rights as the write below. A read that fails stops here: an unknown
# config must never pass for one without Funnel (review of B).
read_serve() {
  sudo tailscale serve status --json || {
    echo "cannot read \`tailscale serve status --json\`: not changing the serve config" >&2; return 1; }
}
# funnel | ok | other, from the serve config on stdin.
judge() {
  python3 -I -c '
import json, sys
name, target = sys.argv[1], sys.argv[2]
raw = sys.stdin.read().strip()
try:
    d = json.loads(raw) if raw else {}
except ValueError:
    print("unreadable"); sys.exit()
if d is None:
    d = {}
if not isinstance(d, dict):
    print("unreadable"); sys.exit()
def obj(x):
    return x if isinstance(x, dict) else {}
# Sessions started without --bg live under Foreground[<id>], each its own
# config with its own AllowFunnel (Thermos pass of B): every one is checked.
fg = d.get("Foreground")
if fg is not None and not isinstance(fg, dict):
    print("unreadable"); sys.exit()
for c in [d] + list((fg or {}).values()):
    if not isinstance(c, dict):
        print("unreadable"); sys.exit()
    af = c.get("AllowFunnel")
    if af is not None and not isinstance(af, dict):
        print("unreadable"); sys.exit()
    if any((af or {}).values()):
        print("funnel"); sys.exit()
h = obj(obj(obj(obj(d.get("Web")).get(name + ":443")).get("Handlers")).get("/"))
print("ok" if h.get("Proxy") == target else "other")
' "$NAME" "$TARGET"
}

verdict() { local raw; raw="$(read_serve)" || return 1; printf '%s' "$raw" | judge; }

VERDICT="$(verdict)" || exit 1
if [ "$VERDICT" = "unreadable" ]; then
  echo "\`tailscale serve status --json\` is not a config this script reads: not changing it" >&2
  exit 1
fi
if [ "$VERDICT" = "funnel" ]; then
  echo "refusing: Tailscale Funnel is on, which puts the board on the public internet." >&2
  echo "turn it off (\`sudo tailscale funnel reset\`) and run this again" >&2
  exit 1
fi
if [ "$VERDICT" != "ok" ]; then
  # Bounded, stdin closed: with HTTPS or Serve off in the tailnet the CLI
  # prints a URL to enable it and waits (Thermos pass of B).
  sudo timeout 60 tailscale serve --bg "$TARGET" </dev/null || {
    echo "tailscale serve did not finish: are Serve and HTTPS certificates on in the tailnet's admin console?" >&2
    exit 1; }
  VERDICT="$(verdict)" || exit 1
  [ "$VERDICT" = "funnel" ] && { echo "refusing: Tailscale Funnel is on after serve; turn it off (\`sudo tailscale funnel reset\`)" >&2; exit 1; }
  [ "$VERDICT" = "ok" ] || {
    echo "tailscale serve did not take: \`tailscale serve status\` shows something else ($VERDICT)" >&2; exit 1; }
fi

# Through Tailscale, the way the phone will ask. A first certificate can take
# a few seconds to issue.
for _ in $(seq 1 10); do
  if curl -sf -m 10 -o /dev/null "https://$NAME/health"; then
    echo "https://$NAME"
    exit 0
  fi
  sleep 3
done
echo "https://$NAME/health did not answer: are HTTPS certificates on in the tailnet's admin console?" >&2
exit 1
