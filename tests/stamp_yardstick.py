# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.248.D: the work one `RetraceTrack.update()` did when 3.248 was built
(`robot/retrace.py` `_stamp()` at 5db21762), kept as the workload criterion 6
is judged beside. FROZEN: it is a yardstick, not a copy to keep in step. Do
not simplify it, speed it up or follow `robot/retrace.py` with it; a change
here means measuring `STAMP_QUIET_MS` again."""
import math

HALF_LENGTH_CM, HALF_WIDTH_CM = 12.65, 11.55
CELL_CM = 1.0


def stamp(cells: dict, t: float, x_m: float, y_m: float, heading_deg: float) -> None:
    c = CELL_CM
    hl, hw = HALF_LENGTH_CM, HALF_WIDTH_CM
    cx, cy = x_m * 100.0, y_m * 100.0
    h = math.radians(heading_deg)
    ux, uy = math.cos(h), math.sin(h)
    reach = math.hypot(hl, hw)
    i0, i1 = math.floor((cx - reach) / c), math.floor((cx + reach) / c)
    j0, j1 = math.floor((cy - reach) / c), math.floor((cy + reach) / c)
    eps = 1e-9

    def inside(px, py):
        dx, dy = px - cx, py - cy
        return (abs(dx * ux + dy * uy) <= hl + eps
                and abs(-dx * uy + dy * ux) <= hw + eps)

    verts = {}
    for i in range(i0, i1 + 2):
        for j in range(j0, j1 + 2):
            verts[i, j] = inside(i * c, j * c)
    for i in range(i0, i1 + 1):
        for j in range(j0, j1 + 1):
            if (verts[i, j] and verts[i + 1, j] and verts[i, j + 1]
                    and verts[i + 1, j + 1]):
                cells[i, j] = t
