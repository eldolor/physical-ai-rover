# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/survey-370/s9/bench.py -- 3.70.S9's D5: `door_cells()` with both
tiers on a 400 x 400 map at 0.05 m against `segment()` on the same map, as
S8 measured it (`home_first_floor`'s final map from a kept trace at 6x,
padded with unknown), laptop, median of 5.

    PYTHONPATH=. python evaluations/survey-370/s9/bench.py houses370.pkl 1.5 1.2
"""
import json
import pickle
import statistics
import sys
import time

import numpy as np

from brain import room_labels as rl
from world.interface import CELL_FREE, CELL_OCCUPIED, CELL_UNKNOWN
from brain.room_labels import CELL_NOGO


def big_map(pkl: str) -> dict:
    r = next(t for t in pickle.load(open(pkl, "rb")) if t["house"] == "home_first_floor")
    m = r["m"]
    c = np.asarray(m["cells"]).reshape(m["height"], m["width"])
    b = np.kron(c, np.ones((6, 6), dtype=c.dtype))[:400, :400]
    out = np.full((400, 400), CELL_UNKNOWN, dtype=c.dtype)
    out[:b.shape[0], :b.shape[1]] = b
    return {**m, "resolution_m": 0.05, "width": 400, "height": 400, "cells": out.ravel().tolist()}


def med(fn, n=5):
    ts = []
    for _ in range(n):
        t = time.perf_counter()
        fn()
        ts.append(time.perf_counter() - t)
    return statistics.median(ts) * 1000


def main(pkl, chord, jamb):
    m = big_map(pkl)
    c = np.asarray(m["cells"]).reshape(400, 400)
    free, occ = c == CELL_FREE, (c == CELL_OCCUPIED) | (c == CELL_NOGO)
    seg_ms = med(lambda: rl.segment(m))
    s8_ms = med(lambda: rl.door_cells(free, occ, 0.05))
    s9_ms = med(lambda: rl.door_cells(free, occ, 0.05, wide_chord_m=chord, wide_jamb_m=jamb))
    out = {"segment_ms": round(seg_ms, 1), "s8_door_cells_ms": round(s8_ms, 1),
           "s9_door_cells_ms": round(s9_ms, 1), "s9_share": round(s9_ms / seg_ms, 3),
           "wide": [chord, jamb], "bar": 0.25, "met": s9_ms / seg_ms <= 0.25}
    print(json.dumps(out))
    return out


if __name__ == "__main__":
    main(sys.argv[1], float(sys.argv[2]), float(sys.argv[3]))
