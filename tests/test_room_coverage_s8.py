# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_room_coverage_s8.py -- 3.70.S8: why a room stays under 95%
labelled when every answer is right. The diagnosis (the section file) found
the map cut joining true rooms across doorways it cannot see; the fix is a
door finder before the cut (`room_labels.door_cells`, `segment_doors`),
behind `room_label_doors` (off). These pin the finder's rules, the switch,
and the judged sweeps as measured (`evaluations/survey-370/s8/`).
"""

import json
import os
import statistics

import numpy as np
import pytest

from brain import room_labels as rl
from world.interface import CELL_FREE, CELL_OCCUPIED, CELL_UNKNOWN

HERE = os.path.dirname(os.path.abspath(__file__))
S8 = os.path.join(HERE, "..", "evaluations", "survey-370", "s8")

F, O, U = CELL_FREE, CELL_OCCUPIED, CELL_UNKNOWN


def _map(rows: list, res: float = 0.3) -> dict:
    """'.' free, '#' wall, ' ' unknown; row 0 is y = 0."""
    code = {".": F, "#": O, " ": U}
    h, w = len(rows), len(rows[0])
    cells = [code[ch] for row in rows for ch in row]
    return {"usable": True, "map_id": "t", "map_version": 1, "resolution_m": res,
            "width": w, "height": h, "origin_x_m": 0.0, "origin_y_m": 0.0, "cells": cells}


# scaled_house's bottom row, as the sim maps it: two rooms 4 cells (1.2 m)
# deep, joined by a 3-cell (0.9 m) door whose jambs go on as wall (2 cells).
TWO_ROOMS = [
    "#######################",
    "#######################",
    "#..........#..........#",
    "#.....................#",
    "#.....................#",
    "#.....................#",
    "#######################",
    "#######################",
]


def _arr(m):
    c = np.asarray(m["cells"]).reshape(m["height"], m["width"])
    return c == F, c == O


def test_the_watershed_alone_joins_two_shallow_rooms_through_a_door():
    """The diagnosis' case: no neck, one piece (why S8 exists)."""
    seg, _ = rl.segment(_map(TWO_ROOMS))
    assert len(set(seg[seg >= 0].tolist())) == 1


def test_the_door_finder_splits_them_at_the_door():
    m = _map(TWO_ROOMS)
    free, occ = _arr(m)
    door = rl.door_cells(free, occ, m["resolution_m"])
    assert door.sum() == 3 and set(np.nonzero(door)[1].tolist()) == {11}
    seg, d = rl.segment_doors(m)
    left, right = seg[4, 3], seg[4, 18]
    assert left >= 0 and right >= 0 and left != right
    assert ((seg >= 0) == free).all()           # every floor cell in a piece, doorway too
    assert (d[door] == 0).all()                 # a doorway is never a room's middle


def test_a_corridor_is_not_a_door():
    """A long 3-cell corridor: short chords, but it never opens up within
    DOOR_DEPTH_M of its middle."""
    m = _map([
        "###############",
        "###############",
        "#.............#",
        "#.............#",
        "#.............#",
        "###############",
        "###############",
    ])
    free, occ = _arr(m)
    door = rl.door_cells(free, occ, m["resolution_m"])
    assert not door[3, 3:12].any()


def test_a_gap_between_two_short_pieces_is_not_a_door():
    """The same 0.9 m gap between two 1-cell blocks in the middle of a room
    (furniture): the jambs do not go on as wall for DOOR_JAMB_M."""
    m = _map([
        "###############",
        "#.............#",
        "#.............#",
        "#......#......#",
        "#.............#",
        "#.............#",
        "#.............#",
        "#......#......#",
        "#.............#",
        "#.............#",
        "###############",
    ])
    free, occ = _arr(m)
    assert not rl.door_cells(free, occ, m["resolution_m"]).any()


def test_a_gap_ending_in_unknown_is_not_a_door():
    """A chord must be wall to wall: a run that ends in unexplored floor is
    not bounded."""
    rows = [r[:11] + (" " if k >= 6 else r[11]) + r[12:] for k, r in enumerate(TWO_ROOMS)]
    m = _map(rows)
    free, occ = _arr(m)
    door = rl.door_cells(free, occ, m["resolution_m"])
    assert not door[:, 11].any()


def test_metres_not_cells():
    """The same house at 0.05 m: the door is found at the same place."""
    m = _map(TWO_ROOMS)
    c = np.asarray(m["cells"]).reshape(m["height"], m["width"])
    big = np.kron(c, np.ones((6, 6), dtype=c.dtype))
    mb = {**m, "resolution_m": 0.05, "width": big.shape[1], "height": big.shape[0],
          "cells": big.ravel().tolist()}
    door = rl.door_cells(big == F, big == O, 0.05)
    cols = set(np.nonzero(door)[1].tolist())
    assert cols and cols <= set(range(11 * 6, 12 * 6))
    seg, _ = rl.segment_doors(mb)
    assert seg[4 * 6 + 2, 3 * 6] != seg[4 * 6 + 2, 18 * 6]


def test_no_doorway_cuts_exactly_as_segment():
    m = _map([
        "#########",
        "#.......#",
        "#.......#",
        "#.......#",
        "#########",
    ])
    a, da = rl.segment(m)
    b, db = rl.segment_doors(m)
    assert (a == b).all() and (da == db).all()


def _seeds_labeller(doors):
    lab = rl.RoomLabeller(lambda f: f["room"], mode="spacing", doors=doors, clock=lambda: 0.0)
    m = _map(TWO_ROOMS)
    for x, room in ((1.0, "bedroom"), (5.5, "hallway")):
        lab.observe(m, {"usable": True, "x_m": x, "y_m": 1.25}, lambda r=room: {"room": r})
    return lab, m


def test_the_labeller_cuts_with_doors_only_when_asked():
    """With doors the second room is its own space: asked again through the
    door, and each answer stays in its room. Without, the default, the cut
    is `segment()`'s, as before S8."""
    lab, m = _seeds_labeller(True)
    assert [s[2] for s in lab.seeds] == ["bedroom", "hallway"]
    layer = lab.layer(m)
    w = m["width"]
    name = lambda x, y: layer["names"][layer["cells"][y * w + x]]
    assert name(2, 4) == "bedroom" and name(10, 4) == "bedroom"
    assert name(13, 4) == "hallway" and name(21, 4) == "hallway"
    assert lab.status()["doors"] is True
    off = rl.RoomLabeller(lambda f: f["room"], mode="spacing", clock=lambda: 0.0)
    assert off.doors is False and off.status()["doors"] is False


def test_the_key_is_off_and_moves_with_the_yaml():
    from control.brain_config import DEFAULTS, load_brain_config
    import yaml
    assert DEFAULTS["room_label_doors"] is False
    with open(os.path.join(HERE, "..", "config", "robot.yaml")) as fh:
        assert yaml.safe_load(fh)["brain"]["room_label_doors"] is False
    assert load_brain_config()["room_label_doors"] is False


def test_the_key_refuses_a_non_boolean(tmp_path):
    from control.brain_config import load_brain_config
    p = tmp_path / "robot.yaml"
    p.write_text("brain:\n  room_label_doors: 'yes'\n")
    with pytest.raises(ValueError, match="room_label_doors"):
        load_brain_config(str(p))


def test_the_runner_hands_the_key_to_its_labeller():
    from control.mission_runner import MissionRunner
    from sim.maps import build_world
    from sim.mock_robot import MockRobot
    from sim.mock_world import MockWorld
    from tests.test_explore import FakeNav
    grid = build_world("scaled_house")
    robot = MockRobot(grid, render=False)
    on = MissionRunner(robot, job="survey", policy="explore", world=MockWorld(grid),
                       navigator=FakeNav(robot), room_label_doors=True)
    off = MissionRunner(robot, job="survey", policy="explore", world=MockWorld(grid),
                        navigator=FakeNav(robot))
    assert on.room_labeller.doors is True and off.room_labeller.doors is False


def test_a_nook_a_doorway_cuts_off_joins_a_room():
    """/code-review: a closet of 4 cells (0.36 m^2, under MIN_ROOM_M2's 6)
    behind a 2-cell doorway touches only walls once the doorway cells are
    walls, so `segment()` cannot merge it; the doorway cells then go to the
    room (column i+1 first). It must still join the room, not stay a room."""
    m = _map([
        "##########",
        "##########",
        "#.#......#",
        "#........#",
        "#........#",
        "#.#......#",
        "###......#",
        "##########",
        "##########",
    ])
    free, occ = _arr(m)
    door = rl.door_cells(free, occ, m["resolution_m"])
    assert door[3, 2] and door[4, 2] and door.sum() == 2
    seg, _ = rl.segment_doors(m)
    assert seg[2, 1] == seg[4, 5] and len(set(seg[seg >= 0].tolist())) == 1
    assert (rl._merge_small(np.array([[0, 0, 1], [0, 0, -1], [2, 2, 2]]), 2)
            == np.array([[0, 0, 0], [0, 0, -1], [1, 1, 1]])).all()


# ---------- the judged sweeps, as measured (the section file, "S8 results") ----------

def _sweep(name):
    with open(os.path.join(S8, name)) as fh:
        rs = [json.loads(line) for line in fh if line.strip()]
    return (len(rs), sum(len(r["per_room"]) - len(r["rooms_below_95"]) for r in rs),
            sum(len(r["per_room"]) for r in rs), sum(r["wrong_deep"] for r in rs),
            statistics.median(r["label_calls"] for r in rs),
            sum(r["label_calls"] >= 60 for r in rs),
            sum(r["outcome"] == "exhausted" for r in rs))


def test_s8_sweeps_as_measured():
    assert _sweep("sweep-houses-3708-control.jsonl") == (9, 44, 90, 518, 30, 0, 9)
    assert _sweep("sweep-houses-3708-doors.jsonl") == (9, 54, 90, 496, 31, 0, 9)
    assert _sweep("sweep-procthor-200-control.jsonl") == (100, 358, 505, 2322, 18.0, 1, 100)
    assert _sweep("sweep-procthor-200-doors.jsonl") == (100, 380, 505, 2096, 17.0, 0, 100)
    assert _sweep("sweep-procthor-300-control.jsonl") == (100, 359, 510, 2302, 19.0, 0, 100)
    assert _sweep("sweep-procthor-300-doors.jsonl") == (100, 377, 510, 1982, 19.0, 0, 100)
    with open(os.path.join(S8, "ceiling.json")) as fh:
        assert json.load(fh) == {"houses-3708": 61, "procthor-200": 404, "procthor-300": 404}


def test_s8_bars_houses_met_procthor_failed_on_d1():
    with open(os.path.join(S8, "judged.json")) as fh:
        got = json.load(fh)
    met = {name: {bar: v["met"] for bar, v in j["bars"].items()} for name, j in got.items()}
    assert met["houses-3708"] == {"D1": True, "D2": True, "D3": True, "D4": True}
    for name in ("procthor-200", "procthor-300"):
        assert met[name] == {"D1": False, "D2": True, "D3": True, "D4": True}
    assert (got["procthor-200"]["bars"]["D1"]["bar"], got["procthor-300"]["bars"]["D1"]["bar"]) == (381, 382)


def test_s8_the_doors_sweeps_ran_capped_and_the_controls_never_passed_the_cap():
    for name in ("houses-3708", "procthor-200", "procthor-300"):
        with open(os.path.join(S8, f"sweep-{name}-control.jsonl")) as fh:
            assert max(json.loads(line)["label_calls"] for line in fh) <= 60
        with open(os.path.join(S8, f"sweep-{name}-doors.jsonl")) as fh:
            assert all(json.loads(line).get("doors") for line in fh)
