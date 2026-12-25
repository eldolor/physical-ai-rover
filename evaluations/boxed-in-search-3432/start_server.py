# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.432 bar 7: `robot.server:app` with the simulated robot stood at SIM_START
("x,y,heading", in cells and degrees), so a live mission can begin where a
recorded one did. Nothing else differs from the shipped server."""
import math
import os

import robot.factory as factory

_world = factory._sim_world


def _placed(config):
    world = _world(config)
    x, y, heading = (float(v) for v in os.environ["SIM_START"].split(","))
    world.x, world.y, world.theta = x, y, math.radians(heading - 90)
    return world


factory._sim_world = _placed
from robot.server import app  # noqa: E402,F401
