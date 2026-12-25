# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""The autopilot, asking for FORWARDs the veto refuses: a test's helper only.

`tests/test_ui_twin_stuck_3399.py`'s `blocked` fixture serves this app. It
puts back the one comparison 3.425 fixed in the rule-based scene, so the page
meets a run of the robot server's own refusals."""
from brain.agent import ConstrainedAgent

ConstrainedAgent.forward_line_cm = lambda self: self.safety.min_distance_cm

from control.brain_server import app  # noqa: E402,F401
