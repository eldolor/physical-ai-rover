# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.448.B: stamped_brain.py, whose scheduler looks every second and not every ten
(dead_brain.py starts it). Nothing else of the scheduler is changed."""
from stamped_brain import app  # noqa: F401  (first: it patches what the brain imports)

import control.brain_server as bs

bs.TICK_S = 1.0         # read by the loop at each turn
