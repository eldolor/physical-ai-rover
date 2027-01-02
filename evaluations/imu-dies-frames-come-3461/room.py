# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.461.A: one open room, 16 x 16 cells of 30 cm, with an optional drop across it. The robot starts facing it.
`EDGE_M`: metres from the robot's centre to the drop's line, rounded to a cell (unset: no drop)."""
import math
import os

from sim import maps
from sim.grid_world import GridWorld, Heading

CELL_M, N, START_X = 0.30, 16, 2.5


def edge_x_m():
    """The drop's line, metres in the world's frame, or None."""
    d = os.environ.get("EDGE_M")
    return None if not d else math.ceil(START_X + float(d) / CELL_M) * CELL_M


def build(with_drop):
    line = edge_x_m() if with_drop else None
    rows = ["".join("#" if x in (0, N - 1) or y in (0, N - 1) else "v" if line is not None and x * CELL_M >= line - 1e-6 else "."
                    for x in range(N)) for y in range(N)]
    world = GridWorld(rows, {"room": {(x, y) for y in range(1, N - 1) for x in range(1, N - 1)}}, heading=Heading.E, x=START_X, y=N / 2)
    world.map_name = "scaled_house"              # a name the server knows; the room is this file's
    return world


def patch(with_drop):
    maps.build_world = lambda *_a, **_k: build(with_drop)
