# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
# Y19 item 5 (3.285): sourced before a script sources a secrets file.
#   source "$(dirname "${BASH_SOURCE[0]}")/secrets_mode.sh"
#   owner_only ~/.vision-picar-local-secrets
# The same check as service/tunnel/run.sh's (Y19 S5): a file anyone else on
# the machine can read is a secret shared with them, so it is refused, not
# fixed silently. GNU stat first, BSD second; -L reads a symlink's target,
# which is what `chmod` changes (a link itself always reads 777).
owner_only() {
  local m
  m="$(stat -L -c %a "$1" 2>/dev/null || stat -L -f %Lp "$1")"
  if (( 8#$m & 8#077 )); then
    echo "$1 is mode $m: readable by others -- run: chmod 600 $1" >&2
    exit 1
  fi
}
