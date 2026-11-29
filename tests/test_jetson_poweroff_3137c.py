# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.137.C: the board's Shut down really powers it off. The board is out of
reach here, so the unit and the polkit rule are pinned by what they say.

The real power-off is armed in `picar-stack.service`, which runs `mode:
sim`. It must stay a person's alone: a sim battery (`SIM_BATTERY_V`)
there would let the battery ladder power the shared board off mid-bench
(the review's case), so the unit may never set one.
"""

import re
from pathlib import Path

from tests.conftest import REPO_ROOT

SYSTEMD = Path(REPO_ROOT) / "tools" / "jetson" / "systemd"


def _env(unit: str) -> dict:
    out = {}
    for line in (SYSTEMD / unit).read_text().splitlines():
        m = re.match(r'\s*Environment="?([A-Z_][A-Z0-9_]*)=([^"]*)"?\s*$', line)
        if m:
            out[m.group(1)] = m.group(2)
    return out


def test_the_stack_arms_a_real_power_off():
    assert _env("picar-stack.service").get("BATTERY_POWEROFF_CMD") == "systemctl poweroff"


def test_the_stack_never_sets_a_sim_battery():
    env = _env("picar-stack.service")
    assert not [k for k in env if k.startswith("SIM_BATTERY")], env
    assert "SIM_BATTERY" not in (SYSTEMD / "picar-stack.service").read_text().replace(
        "SIM_BATTERY_V, which this unit does not", "")


def test_the_polkit_rule_grants_power_off_to_picar_only():
    pkla = (SYSTEMD / "50-picar-poweroff.pkla").read_text()
    assert re.search(r"^Identity=unix-user:picar$", pkla, re.M), pkla
    actions = re.search(r"^Action=(.*)$", pkla, re.M).group(1).split(";")
    assert sorted(actions) == ["org.freedesktop.login1.power-off",
                               "org.freedesktop.login1.power-off-multiple-sessions"], actions
    rules = (SYSTEMD / "50-picar-poweroff.rules").read_text()
    assert set(re.findall(r'action\.id === "([^"]+)"', rules)) == set(actions), rules
    assert re.findall(r'subject\.user === "([^"]+)"', rules) == ["picar"], rules
