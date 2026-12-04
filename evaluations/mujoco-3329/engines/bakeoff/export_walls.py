# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.329.A1 K6: write scaled_house's walls as boxes (walls_scaled_house.json).

Run from the repo root in the repo's own venv:
    python evaluations/mujoco-3329/engines/bakeoff/export_walls.py
scaled_house is the simulator's own synthetic house (sim/maps/), not a home's
floor plan. Each row's run of wall cells becomes one box, CELL_M on a side.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))

from sim.grid_world import CELL_WALL, OUTLINE_CELL_M as CELL_M  # noqa: E402
from sim.maps import build_world  # noqa: E402


def main() -> None:
    w = build_world("scaled_house")
    rows = w.layout if isinstance(w.layout, list) else w.layout.splitlines()
    boxes = []
    for j, row in enumerate(rows):
        i = 0
        while i < len(row):
            if row[i] == CELL_WALL:
                k = i
                while k < len(row) and row[k] == CELL_WALL:
                    k += 1
                boxes.append([round(i * CELL_M, 4), round(j * CELL_M, 4),
                              round(k * CELL_M, 4), round((j + 1) * CELL_M, 4)])
                i = k
            else:
                i += 1
    out = {"_doc": "scaled_house's wall cells as x0,y0,x1,y1 boxes in metres "
                   "(export_walls.py); walls are 1.0 m tall",
           "cell_m": CELL_M, "height": 1.0,
           "size": [round(w.width * CELL_M, 4), round(w.height * CELL_M, 4)],
           "boxes": boxes}
    (Path(__file__).parent / "walls_scaled_house.json").write_text(json.dumps(out, indent=1) + "\n")
    print(len(boxes), "boxes", out["size"])


if __name__ == "__main__":
    main()
