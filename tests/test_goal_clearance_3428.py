# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.428: where an explore goal may stand is a rule of its own, apart from the
stop distance (docs/plans/ros-alignment/3.428-goal-clearance-own.md, bar 7)."""

import importlib.util
import inspect
import json
import math
import subprocess
import sys
from collections import Counter
from pathlib import Path

import numpy as np
import pytest

from brain import explore as E
from brain.agent import DEFAULT_VERB_SPEED
from brain.frontier import reach
from robot.interface import RobotInterface
from robot.motion import verb_speed_m_s
from robot.safety import PIVOT_MARGIN_CM, SafetyController, stop_distance_cm
from sim.mock_robot import MockRobot
from tests.rover_geometry import BODY as ROVER
from tests.test_body_outline_3325 import BODIES

CELLS = {                                   # at 5, 10 and 30 cm cells
    "rover": (7, 4, 2), "large": (8, 5, 2), "not_simulable/other_axles": (7, 4, 2),
    "understated_3cm": (7, 4, 2), "understated_3cm_per_face": (7, 4, 2)}
RES = (0.05, 0.10, 0.30)
by_body = pytest.mark.parametrize("name,body", BODIES, ids=[n for n, _ in BODIES])


@by_body
def test_the_cells_of_every_body(name, body):
    assert tuple(E.goal_cells(body, r) for r in RES) == CELLS[name]


@by_body
def test_the_cells_leave_the_room_the_goal_must_allow(name, body):
    """To the wall's FACE, half a cell nearer than its cell's centre: a
    default-speed move straight ahead, and a turn to any heading -- and one
    cell fewer would not."""
    fp = body.footprint
    line = stop_distance_cm(verb_speed_m_s(50, body.verbs.step_m)) / 100
    for r in RES:
        face = (E.goal_cells(body, r) - 0.5) * r
        assert face >= fp.length_m / 2 + line - 1e-9
        assert face >= math.hypot(fp.length_m, fp.width_m) / 2 + PIVOT_MARGIN_CM / 100 - 1e-9
        assert face - r < E.goal_room_m(body)


def test_the_default_speed_is_the_verbs_own():
    """The line is the one the veto holds an unasked speed to."""
    for f in (MockRobot.drive_forward, MockRobot.reverse):
        assert inspect.signature(f).parameters["speed"].default in (inspect.Parameter.empty,
                                                                    DEFAULT_VERB_SPEED)
    assert issubclass(MockRobot, RobotInterface)
    from sim.maps import build_world
    safety = SafetyController(MockRobot(build_world("starter_house"), render=False), 5.0)
    v = verb_speed_m_s(DEFAULT_VERB_SPEED, ROVER.verbs.step_m)
    assert E.goal_room_m(ROVER) * 100 == pytest.approx(
        ROVER.footprint.length_m * 50 + safety.required_clearance_cm(v))


def _open_floor(res, n=60):
    cells = np.zeros((n, n), dtype=int)
    cells[0], cells[-1], cells[:, 0], cells[:, -1] = 1, 1, 1, 1
    assert (E.CELL_FREE, E.CELL_OCCUPIED) == (0, 1)
    return {"usable": True, "resolution_m": res, "width": n, "height": n, "origin_x_m": 0.0,
            "origin_y_m": 0.0, "cells": cells.ravel().tolist()}


@by_body
@pytest.mark.parametrize("res", RES)
def test_reach_keeps_exactly_those_cells(name, body, res):
    """`goal_reach_m` survives `reach`'s own division: no noise adds a cell."""
    m, need = _open_floor(res), E.goal_cells(body, res)
    r = reach(m, 30.5 * res, 30.5 * res, clearance_m=E.goal_reach_m(body, res), pass_m=0.15)
    assert r.need == need
    w = m["width"]
    assert min(min(c % w, c // w) for c in r.order.tolist()) == need


@pytest.mark.parametrize("res", [k / 1000 for k in range(10, 501, 7)])
def test_no_map_resolution_adds_a_cell(res):
    for need in range(1, 40):
        assert max(1, math.ceil((need - 0.5) * res / res)) == need


def _agent(monkeypatch, body, stop_cm=5.0):
    from control.mission_runner import MissionRunner
    from sim.maps import build_world
    from sim.mock_world import MockWorld
    from tests.test_explore import FakeNav
    monkeypatch.setattr(MockRobot, "describe", lambda self: body)
    grid = build_world("scaled_house")
    robot = MockRobot(grid, render=False)
    runner = MissionRunner(robot, policy="explore", navigator=FakeNav(robot), world=MockWorld(grid),
                           min_distance_cm=stop_cm, job="survey")
    runner.start()
    return runner.agent


@by_body
@pytest.mark.parametrize("res", RES)
def test_every_caller_takes_its_cells_from_the_one_function(monkeypatch, name, body, res):
    """The goal choice, the small-room goal and both regions helpers: with
    `goal_cells` answering one more cell than the body's, each moves by it."""
    from brain.room_labels import segment
    agent = _agent(monkeypatch, body)
    m = _open_floor(res)
    pose = {"usable": True, "x_m": 30.5 * res, "y_m": 30.5 * res, "heading_deg": 0.0, "map_id": None}
    real, asked = E.goal_cells, []
    more = real(body, res) + 1

    def spy(b, r):
        asked.append((b, r))
        return more
    monkeypatch.setattr(E, "goal_cells", spy)

    needs, real_reach = [], E.reach

    def reached(*a, **kw):
        out = real_reach(*a, **kw)
        needs.append(out.need)
        return out
    monkeypatch.setattr(E, "reach", reached)
    monkeypatch.setattr(agent, "world", type("W", (), {
        "get_map": lambda self: m, "get_pose": lambda self: pose})())
    monkeypatch.setattr(agent, "_pose", lambda: pose)
    small = agent._small_room_goal
    monkeypatch.setattr(agent, "_small_room_goal", lambda *a: None)
    agent._choose_next(0.0)
    assert needs[0] == more and asked, "the goal choice"

    asked.clear()
    rch = real_reach(m, pose["x_m"], pose["y_m"], clearance_m=E.goal_reach_m(body, res), pass_m=0.15)
    asked.clear()
    small(m, pose, rch, 0.0)
    assert asked and all(a == (body, res) for a in asked), "the small-room goal"

    seg, _ = segment(m)
    one = type(rch)(rch.w, rch.h, rch.start, rch.need, np.array([30 * 60 + 30]), np.array([0.0]))
    cut = agent._small_regions(m, seg, one)[30] >= 0           # the row of the one stop
    assert not cut[30 - more:30 + more + 1].any() and cut[30 + more + 1], "_small_regions"

    reg = np.full((60, 60), -1)
    reg[30, 30 + more] = 5
    free = np.asarray(m["cells"]).reshape(60, 60) == E.CELL_FREE
    assert agent._regions_near(m, reg, free, 30, 30) == {5}, "_regions_near"
    monkeypatch.setattr(E, "goal_cells", real)
    assert agent._regions_near(m, reg, free, 30, 30) == set()


def test_the_stop_distance_does_not_move_a_goal(monkeypatch):
    """What 3.370 did by accident: the same map and pose, the same first goal at
    a 5 and a 20 cm stop."""
    goals = []
    for stop_cm in (5.0, 20.0):
        agent = _agent(monkeypatch, ROVER, stop_cm)
        assert agent.safety.min_distance_cm == stop_cm
        agent._choose_next(0.0)
        goals.append((agent._goal["kind"], agent._goal["x_m"], agent._goal["y_m"]))
    assert goals[0] == goals[1]


def test_a_place_12_cells_from_the_frontier_is_found_at_7_cells_and_not_at_4():
    """M35, `home_first_floor_stairs`'s half bath: the place is free at 4 cells
    too, but `find_frontiers` looks `2 * need` cells from the frontier, 14 at 7
    and 8 at 4. A room, and a corridor 5 cells wide with no goal place in it,
    whose unknown end is 12 cells from the nearest place at 7."""
    from brain.frontier import find_frontiers
    from world.interface import CELL_UNKNOWN
    res, h, w = 0.05, 40, 60
    cells = np.full((h, w), CELL_UNKNOWN)
    cells[4:37, 19:55] = E.CELL_OCCUPIED
    cells[5:36, 20:54] = E.CELL_FREE                     # the room, from x 20
    cells[17:24, 14:20] = E.CELL_OCCUPIED
    cells[18:23, 14:20] = E.CELL_FREE                    # the corridor, x 14-19, open to the unknown
    m = {"usable": True, "resolution_m": res, "width": w, "height": h, "origin_x_m": 0.0,
         "origin_y_m": 0.0, "cells": cells.ravel().tolist()}
    x, y = 45.5 * res, 20.5 * res

    def goals(need):
        out = find_frontiers(m, x, y, clearance_m=(need - 0.5) * res, pass_m=0.15, min_size_m=0.1)
        return [(int(f.goal[0] / res), int(f.goal[1] / res)) for f in out]
    assert E.goal_cells(ROVER, res) == 7
    (gx, _), = goals(7)
    assert gx - 14 == 12
    assert goals(4) == []
    r = reach(m, x, y, clearance_m=3.5 * res, pass_m=0.15)
    assert any(c % w == gx for c in r.order.tolist()), "the place is free at 4 cells too"


# ---------- the recorded bars (evaluations/goal-clearance-3428, the simulator, in process) ----------

EVAL = Path(__file__).resolve().parents[1] / "evaluations/goal-clearance-3428"


def _goals(stop_cm, survey):
    rows = [json.loads(x) for x in (EVAL / "goals.jsonl").read_text().splitlines()]
    return [r for r in rows if r["stop_cm"] == stop_cm and (r["case"] == "survey") == survey]


def _contacts(rows):
    return Counter((c["goal"], "occupied" if "occupied" in c["touched"] else "unknown")
                   for r in rows for c in r["contacts"])


def test_bars_2_3_and_8_as_recorded():
    now, before = _goals(5.0, False), _goals(20.0, False)
    assert len(now) == len(before) == 504
    # Bar 3's first half, met: no ordinary goal stood against a cell the map showed occupied.
    assert _contacts(now)["frontier", "occupied"] == _contacts(now)["view", "occupied"] == 0
    # Its total, FAILED by one approach goal: 255 against at most 254 (procthor house 119).
    assert (sum(_contacts(now).values()), sum(_contacts(before).values())) == (255, 254)
    assert _contacts(now) - _contacts(before) == {("approach", "occupied"): 1}
    # Bar 8, FAILED by the same goal: one more goal stood at, none more that can be left.
    left = [(len(x), sum(a for _, a, _ in x), sum(b for *_, b in x))
            for x in ([g for r in rs for g in r["leave"]] for rs in (now, before))]
    assert left == [(6214, 5954, 5958), (6213, 5954, 5958)]
    # Bar 2, met.
    now, before = _goals(5.0, True), _goals(20.0, True)
    assert [r["entered"] for r in now] == [r["entered"] for r in before] == [13, 13, 13]
    assert _contacts(now) == _contacts(before) == {("frontier", "unknown"): 6, ("small_room", "occupied"): 3}
    assert all(c["kind"] == "hop" for r in now for c in r["contacts"])


def test_bar_1_as_recorded():
    rows = [json.loads(x) for x in (EVAL / "bars-5cm.jsonl").read_text().splitlines()]

    def of(case):
        return [r for r in rows if r["case"] == case]

    def found(rs):
        return sorted(r["row"]["goals"] for r in rs if r["row"]["outcome"] == "found")
    assert (len(of("procthor")), len(found(of("procthor")))) == (100, 99)
    net = found(of("net"))
    assert (len(of("net")), len(net), (net[97] + net[98]) / 2) == (200, 196, 8)
    for mode in "RU":
        assert len(found([r for r in of("rooms") if r["key"][2] == mode])) == 100
    assert len(of("local")) == 20 and all(r["row"]["outcome"] == "found" for r in of("local"))
    assert {r["row"]["free_m2"] for r in of("low")} == {23.85}
    assert {(r["row"]["seen"], r["row"]["recall"]) for r in of("edge") if r["key"] == "off"} == {(44, 1.0)}
    assert {(r["row"]["seen"], round(r["row"]["recall"], 4)) for r in of("edge") if r["key"] == "on"} == {(44, 0.9773)}


def test_bar_5_contacts_and_house_119_as_recorded():
    rows = [json.loads(x) for x in (EVAL / "contacts-5cm.jsonl").read_text().splitlines()]
    assert sorted((r["case"], str(r["key"])) for r in rows) == [
        ("band", "off"), ("band", "on"), ("disc", "2.5"), ("held", "0"), ("held", "10"), ("low", "11"), ("low", "4")]
    assert not any(r["contacts"] for r in rows)
    house = json.loads((EVAL / "house-119.json").read_text())["stop_5_line_20"]
    at = {r["stop_cm"]: r for s in (5.0, 20.0) for r in _goals(s, False) if (r["case"], r["key"]) == ("procthor", 119)}
    assert _contacts([house]) == _contacts([at[20.0]]) != _contacts([at[5.0]])


def _script():
    spec = importlib.util.spec_from_file_location("goals_3428", EVAL / "goals.py")
    m = importlib.util.module_from_spec(spec)
    path = list(sys.path)
    try:
        spec.loader.exec_module(m)
    finally:
        sys.path[:] = path
    return m


def test_only_house_119_is_worse_than_its_own_20cm_row():
    """The waiver's condition 2 (session management, M45): mission by mission, not by totals."""
    rows = [json.loads(x) for x in (EVAL / "goals.jsonl").read_text().splitlines()]
    assert _script().pairs(rows) == {("procthor", "119"): (
        {("hop", "approach", "occupied"): 1}, {"approach": 1}, {"approach": 1})}


def test_only_the_waived_contact_has_no_twin_at_20cm():
    """By place, which `pairs` does not compare (review): a contact that moved would count the same."""
    rows = [json.loads(x) for x in (EVAL / "places.jsonl").read_text().splitlines()]
    at = {s: Counter((r["case"], json.dumps(r["key"]), *p) for r in rows if r["stop_cm"] == s
                     for p in r["places"]) for s in (5.0, 20.0)}
    assert (at[5.0].total(), at[20.0].total()) == (264, 263)        # the surveys' 9 in each
    assert at[5.0] - at[20.0] == {("procthor", "119", "hop", "approach", 3.45, 5.55): 1}
    assert not at[20.0] - at[5.0]
    assert {k[2] for k in at[5.0] + at[20.0]} == {"hop"}            # none from a turn or a drive


def test_a_contact_of_a_turn_is_named_not_a_crash():
    """`contacts.py` gives only a goal stood at its "touched" (review)."""
    row = {"case": "net", "key": 1, "contacts": [], "leave": []}
    turn = {"kind": "turn", "goal": "frontier", "deep_cm": 0.4}
    assert _script().pairs([{**row, "stop_cm": 5.0, "contacts": [turn]}, {**row, "stop_cm": 20.0}]) == {
        ("net", "1"): ({("turn", "frontier", None): 1}, {}, {})}


@pytest.mark.parametrize("stop_cm", [5.0, 20.0])
def test_house_119_still_gives_its_recorded_row(tmp_path, stop_cm):
    """The code against the record, live. In a process of its own: the script patches what it watches."""
    out = tmp_path / "rows.jsonl"
    subprocess.run([sys.executable, str(EVAL / "goals.py"), str(out), "procthor", f"{stop_cm:g}",
                    "--only=119", "--jobs=1"], check=True, timeout=300, cwd=EVAL.parents[1])
    [row] = [json.loads(x) for x in out.read_text().splitlines()]
    [rec] = [r for r in _goals(stop_cm, False) if (r["case"], r["key"]) == ("procthor", 119)]
    # The committed rows keep these four fields of a contact.
    row["contacts"] = [{k: c.get(k) for k in ("kind", "goal", "touched", "deep_cm")} for c in row["contacts"]]
    assert {**row, "wall_s": 0} == {**rec, "wall_s": 0}


def test_bar_4_as_recorded():
    """Live ROS stack in the simulator, 5 cm stop, 382356e0c: FAILED, docked 4 of 5 (M49)."""
    book = EVAL.parent / "live-surveys-5cm-3424" / "arm-3428.jsonl"
    rows = [r for r in map(json.loads, book.read_text().splitlines()) if r["status"] == "counted"]
    assert [len(r["truth"]["rooms_entered_s"]) for r in rows] == [13] * 5
    assert all({"laundry", "pantry"} <= set(r["truth"]["rooms_entered_s"]) for r in rows)
    assert all(r["truth"]["contacts"] == 0 and not r["truth"]["fell"] for r in rows)
    assert [r["mission"]["docked"] for r in rows] == [False, True, True, True, True]
    gaps = [r["truth"]["min_gap_cm"] for r in rows]
    assert gaps == [2.54, 1.24, 1.21, 2.26, 1.23] and sorted(gaps)[2] == 1.24
