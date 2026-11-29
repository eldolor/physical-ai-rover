# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.240: the test-day rehearsal for real (`tools/rover/test_day.py
rehearse --with-kit`): the sim body, two sensor programs, the fake D500 on a
pty, the robot server in hardware mode on the fake board and the brain, each
its own process, with the test day's keys; one mission through the brain's
HTTP API to its end. Slow (about 40 s): in plan_section.py's SLOW_FILES."""

import os
import subprocess
import sys

from tests.conftest import REPO_ROOT, free_port


def test_the_rehearsal_runs_a_mission_with_the_kit():
    env = dict(os.environ)
    for k in ("ROBOT", "BRAIN", "BODY", "SENSOR", "SENSOR2", "BRIDGE"):
        env[f"PICAR_{k}_PORT"] = str(free_port())
    out = subprocess.run([sys.executable, "-m", "tools.rover.test_day", "rehearse", "--with-kit",
                          "--seconds", "240"], cwd=REPO_ROOT, env=env,
                         capture_output=True, text=True, timeout=420)
    assert out.returncode == 0, out.stdout[-3000:] + out.stderr[-2000:]
    assert "OK: the stack started" in out.stdout
    assert "mode=hardware" in out.stdout
