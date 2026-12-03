# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_room_coverage_s9.py -- 3.70.S9: the door finder's wide tier
(`room_labels.DOOR_WIDE_CHORD_M`, `DOOR_WIDE_JAMB_M`): a 1.2-1.8 m opening in
a long wall is a doorway, the same gap between two short pieces is not, and
with the tier off the finder is S8's. Plus the tuning and the held-out
sweeps as measured (`evaluations/survey-370/s9/`).
"""

import json
import os
import statistics

import numpy as np
import pytest

from brain import room_labels as rl
from world.interface import CELL_FREE, CELL_OCCUPIED, CELL_UNKNOWN

HERE = os.path.dirname(os.path.abspath(__file__))
S9 = os.path.join(HERE, "..", "evaluations", "survey-370", "s9")

F, O, U = CELL_FREE, CELL_OCCUPIED, CELL_UNKNOWN
WIDE = (1.5, 1.2)


def _map(rows: list, res: float = 0.3) -> dict:
    """'.' free, '#' wall, ' ' unknown; row 0 is y = 0."""
    code = {".": F, "#": O, " ": U}
    h, w = len(rows), len(rows[0])
    cells = [code[ch] for row in rows for ch in row]
    return {"usable": True, "map_id": "t", "map_version": 1, "resolution_m": res,
            "width": w, "height": h, "origin_x_m": 0.0, "origin_y_m": 0.0, "cells": cells}


def _arr(m):
    c = np.asarray(m["cells"]).reshape(m["height"], m["width"])
    return c == F, c == O


# Two rooms side by side, a wall at column 11 with a 5-cell (1.5 m) opening
# (rows 5-9) whose jambs go on as wall for 5 cells (1.5 m) each way.
WIDE_OPENING = [
    "#######################",
    "#######################",
    "#..........#..........#",
    "#..........#..........#",
    "#..........#..........#",
    "#.....................#",
    "#.....................#",
    "#.....................#",
    "#.....................#",
    "#.....................#",
    "#..........#..........#",
    "#..........#..........#",
    "#..........#..........#",
    "#######################",
    "#######################",
]

# The same 1.5 m gap between two 3-cell (0.9 m) pieces in the middle of a
# room: walls for S8's 0.6 m jamb, not for the wide tier's.
FURNITURE = [
    "#######################",
    "#.....................#",
    "#.....................#",
    "#.....................#",
    "#..........#..........#",
    "#..........#..........#",
    "#..........#..........#",
    "#.....................#",
    "#.....................#",
    "#.....................#",
    "#.....................#",
    "#.....................#",
    "#..........#..........#",
    "#..........#..........#",
    "#..........#..........#",
    "#.....................#",
    "#.....................#",
    "#.....................#",
    "#######################",
]


def test_s8s_finder_alone_misses_a_wide_opening():
    m = _map(WIDE_OPENING)
    free, occ = _arr(m)
    assert not rl.door_cells(free, occ, 0.3).any()


def test_the_wide_tier_finds_it():
    m = _map(WIDE_OPENING)
    free, occ = _arr(m)
    door = rl.door_cells(free, occ, 0.3, wide_chord_m=WIDE[0], wide_jamb_m=WIDE[1])
    ys, xs = np.nonzero(door)
    assert set(xs.tolist()) == {11} and set(ys.tolist()) == set(range(5, 10))


def test_the_wide_tier_splits_the_rooms(monkeypatch):
    monkeypatch.setattr(rl, "DOOR_WIDE_CHORD_M", WIDE[0])
    monkeypatch.setattr(rl, "DOOR_WIDE_JAMB_M", WIDE[1])
    m = _map(WIDE_OPENING)
    free, _ = _arr(m)
    seg, _ = rl.segment_doors(m)
    assert seg[3, 3] >= 0 and seg[3, 18] >= 0 and seg[3, 3] != seg[3, 18]
    assert ((seg >= 0) == free).all()


def test_a_wide_gap_between_short_pieces_is_not_a_door():
    m = _map(FURNITURE)
    free, occ = _arr(m)
    assert not rl.door_cells(free, occ, 0.3, wide_chord_m=WIDE[0], wide_jamb_m=WIDE[1]).any()


def test_wider_than_the_limit_is_not_a_door():
    m = _map(WIDE_OPENING)
    free, occ = _arr(m)
    assert not rl.door_cells(free, occ, 0.3, wide_chord_m=1.2, wide_jamb_m=WIDE[1]).any()


def test_a_wide_corridor_is_not_a_door():
    """A long 5-cell corridor never opens up within DOOR_DEPTH_M."""
    m = _map(["#" * 21] * 2 + ["#" + "." * 19 + "#"] * 5 + ["#" * 21] * 2)
    free, occ = _arr(m)
    door = rl.door_cells(free, occ, 0.3, wide_chord_m=WIDE[0], wide_jamb_m=WIDE[1])
    assert not door[2:7, 4:17].any()


def test_metres_not_cells():
    m = _map(WIDE_OPENING)
    c = np.asarray(m["cells"]).reshape(m["height"], m["width"])
    big = np.kron(c, np.ones((6, 6), dtype=c.dtype))
    door = rl.door_cells(big == F, big == O, 0.05, wide_chord_m=WIDE[0], wide_jamb_m=WIDE[1])
    cols = set(np.nonzero(door)[1].tolist())
    assert cols and cols <= set(range(11 * 6, 12 * 6))


def test_the_tier_off_is_s8s_finder_exactly():
    """With no wide chord the finder is S8's, on a map with both kinds."""
    rows = [a + b[1:] for a, b in zip(WIDE_OPENING, WIDE_OPENING)]
    m = _map(rows)
    free, occ = _arr(m)
    a = rl.door_cells(free, occ, 0.3)
    b = rl.door_cells(free, occ, 0.3, wide_chord_m=None, wide_jamb_m=1.8)
    assert (a == b).all()


def test_a_chord_at_the_limit_counts_at_fine_resolution():
    """1.2 m at 0.05 m is 24 cells, not 23.999...: an opening exactly at the
    limit is a door (review, S9)."""
    m = _map(WIDE_OPENING)
    c = np.asarray(m["cells"]).reshape(m["height"], m["width"])
    c[9, 11] = O                                # the opening is now 4 cells, 1.2 m
    big = np.kron(c, np.ones((6, 6), dtype=c.dtype))
    door = rl.door_cells(big == F, big == O, 0.05, wide_chord_m=1.2, wide_jamb_m=WIDE[1])
    assert door.any()


@pytest.mark.parametrize("chord,jamb", [(0.0, 1.2), (-1.0, 1.2), (1.5, 0.0), (float("nan"), 1.2)])
def test_a_bad_wide_tier_is_refused(chord, jamb):
    m = _map(WIDE_OPENING)
    free, occ = _arr(m)
    with pytest.raises(ValueError):
        rl.door_cells(free, occ, 0.3, wide_chord_m=chord, wide_jamb_m=jamb)


def test_s9_tuning_as_measured():
    """The tuning grid on S8's sets (seeds fixed), and the rule's pick."""
    with open(os.path.join(S9, "tuning.json")) as fh:
        got = json.load(fh)
    g = got["grid"]
    assert (g["None"]["houses"]["rooms_ok"], g["None"]["procthor"]["rooms_ok"]) == (55, 380)
    assert (g["(1.8, 0.9)"]["houses"]["rooms_ok"], g["(1.8, 0.9)"]["procthor"]["rooms_ok"]) == (57, 400)
    assert (g["(1.8, 0.9)"]["houses"]["wrong_deep"], g["(1.8, 0.9)"]["procthor"]["wrong_deep"]) == (470, 1721)
    assert got["pick"] == [1.8, 0.9]
