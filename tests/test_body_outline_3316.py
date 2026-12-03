# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.316 (Y8 leftovers round 2): the outline-derived margins read the body
description -- `docs/plans/ros-alignment/3.316-y8-outline-margins.md`.

* b: each derivation is exactly the old constant on the Rover;
* c: `tests/fixtures/bodies/large` (0.32 x 0.27 m) changes each consumer:
  explore's and the trip home's pass clearance, the drop guard's pivot gap,
  the wedge spot's radius;
* no production call leaves a frontier clearance to the nominal default.
"""
import ast
from pathlib import Path

import numpy as np
import pytest

import brain.explore as E
from brain import dock as docking
from brain import frontier as fr
from robot import drop_guard as dg
from robot import tilt_guard as tg
from robot import wedge_watch as ww
from robot.body import describe_file
from sim.mock_robot import MockRobot
from tests.rover_geometry import BODY as ROVER

ROOT = Path(__file__).resolve().parent.parent
LARGE = describe_file(ROOT / "tests/fixtures/bodies/large/body.yaml")
OTHER_AXLES = describe_file(ROOT / "tests/fixtures/bodies/not_simulable/other_axles/body.yaml")


# ---------- b: the Rover's numbers, exactly ----------

def test_each_derivation_is_the_old_constant_on_the_rover():
    fp = ROVER.footprint
    assert fr.goal_clearance_m(fp) == 0.22          # 3.31's GOAL_CLEARANCE_M
    assert fr.pass_clearance_m(fp) == 0.15          # PASS_CLEARANCE_M
    assert dg.pivot_gap_cm(fp.length_m * 50.0, fp.width_m * 50.0) == 8.0   # PIVOT_GAP_CM
    assert ww.spot_r_m(fp, 0.30) == 0.15            # SPOT_R_M (at 3.68's ahead; 3.325's test pins the body's)
    assert tg.backoff_m(ROVER) == 0.15              # robot/tilt_guard.py BACKOFF_M


def test_the_frozen_references_keep_the_rovers_numbers():
    """The frozen copies are the record; the Rover's derived clearances
    (what tests pass, `tests/rover_geometry.py`) equal them, so every
    frozen-reference comparison is unchanged. brain/ holds no default
    (it may not import robot.body: tests/test_layering.py)."""
    from tests import frontier_dev, frontier_reference
    from tests import rover_geometry as rg
    for ref in (frontier_dev, frontier_reference):
        assert (rg.GOAL_CLEARANCE_M, rg.PASS_CLEARANCE_M) == \
            (ref.GOAL_CLEARANCE_M, ref.PASS_CLEARANCE_M)


def test_no_clearance_is_left_to_a_default():
    import inspect
    for f in (fr.reach, fr.reachable):
        ps = inspect.signature(f).parameters
        assert ps["clearance_m"].default is inspect.Parameter.empty
        assert ps["pass_m"].default is inspect.Parameter.empty
    for f in (fr.find_frontiers, fr.find_view_gaps):
        assert inspect.signature(f).parameters["clearance_m"].default is inspect.Parameter.empty
    assert inspect.signature(docking.home_path_m).parameters["pass_m"].default \
        is inspect.Parameter.empty
    with pytest.raises(ValueError):          # a frontier search that must build its own reach
        fr.find_frontiers(_door_map(6), 0.5, 0.75, clearance_m=0.3)


# ---------- c: a larger body changes each consumer ----------

def test_the_large_body_gets_other_margins():
    fp = LARGE.footprint
    assert (fr.goal_clearance_m(fp), fr.pass_clearance_m(fp)) == (0.25, 0.17)
    assert dg.pivot_gap_cm(fp.length_m * 50.0, fp.width_m * 50.0) == 10.0
    assert ww.spot_r_m(fp, 0.30) == 0.12            # at 3.316's fixed ahead (3.325: the body's, 0.33 -> 0.15)


def _door_map(open_cells: int) -> dict:
    """A 3 x 1.5 m room split by a wall at x = 1.5 m with one doorway."""
    w, h = 60, 30
    cells = np.full((h, w), fr.CELL_FREE)
    cells[0, :] = cells[-1, :] = cells[:, 0] = cells[:, -1] = fr.CELL_OCCUPIED
    cells[:, 30] = fr.CELL_OCCUPIED
    lo = 15 - open_cells // 2
    cells[lo:lo + open_cells, 30] = fr.CELL_FREE
    return {"usable": True, "resolution_m": 0.05, "width": w, "height": h,
            "origin_x_m": 0.0, "origin_y_m": 0.0, "cells": cells.ravel().tolist()}


def _large_robot(monkeypatch):
    monkeypatch.setattr(MockRobot, "describe", lambda self: LARGE)


def test_explore_passes_its_bodys_pass_clearance(monkeypatch):
    """Every reach / frontier / view-gap call explore makes carries the
    body's pass clearance (0.17 m for the large body), never the Rover's."""
    from tests.test_explore import _mission
    _large_robot(monkeypatch)
    seen = []
    for name in ("reach", "reachable", "find_frontiers", "find_view_gaps"):
        real = getattr(E, name)

        def spy(*a, _real=real, **kw):
            seen.append(kw.get("pass_m", a[4] if len(a) > 4 else None))
            return _real(*a, **kw)
        monkeypatch.setattr(E, name, spy)
    _mission(house="scaled_house", max_steps=15)
    assert seen and set(seen) == {0.17}, sorted(set(map(repr, seen)))


def test_a_door_the_rover_passes_is_shut_to_the_large_body():
    m = _door_map(6)                                 # 0.30 m
    beyond = [(1.6 + 0.1 * k, 0.75) for k in range(10)]
    rover = fr.pass_clearance_m(ROVER.footprint)
    large = fr.pass_clearance_m(LARGE.footprint)
    dock = {"x_m": 0.5, "y_m": 0.75, "theta": 0.0}
    assert all(docking.home_path_m(m, dock, x, y, pass_m=rover) is not None for x, y in beyond)
    assert all(docking.home_path_m(m, dock, x, y, pass_m=large) is None for x, y in beyond)


def test_the_trip_homes_budget_plans_with_the_runners_body(monkeypatch):
    """MissionRunner gives HomeBudget its body's pass clearance: through a
    door the large body cannot pass, the budget's path is the straight-line
    fallback (K x the distance), not the Rover's path through it."""
    from control.mission_runner import MissionRunner
    from sim.maps import build_world
    _large_robot(monkeypatch)
    runner = MissionRunner(MockRobot(build_world("starter_house"), render=False),
                           target_object="red backpack")
    assert runner._pass_m() == 0.17
    m = _door_map(6)
    dock = {"x_m": 0.5, "y_m": 0.75, "theta": 0.0}
    pose = {"x_m": 2.5, "y_m": 0.75}
    large = docking.HomeBudget(dock, pass_m=runner._pass_m)
    rover = docking.HomeBudget(dock, pass_m=lambda: fr.pass_clearance_m(ROVER.footprint))
    straight = docking.K * 2.0
    assert large.path_m(lambda: m, pose, 0.0) == pytest.approx(straight)
    assert rover.path_m(lambda: m, pose, 0.0) != pytest.approx(straight)


def test_a_failed_body_read_plans_the_straight_line(caplog):
    m = _door_map(8)
    dock = {"x_m": 0.5, "y_m": 0.75, "theta": 0.0}

    def unreadable():
        raise RuntimeError("GET /body unreachable")
    b = docking.HomeBudget(dock, pass_m=unreadable)
    with caplog.at_level("WARNING"):
        assert b.path_m(lambda: m, {"x_m": 2.5, "y_m": 0.75}, 0.0) == \
            pytest.approx(docking.K * 2.0)
        assert b.path_m(lambda: m, {"x_m": 3.5, "y_m": 0.75}, 0.0) == \
            pytest.approx(docking.K * 3.0)
    said = [r for r in caplog.records if "pass clearance cannot be read" in r.getMessage()]
    assert len(said) == 1                       # once a streak, not every replan


def _lip_guard(half_len_cm, half_wid_cm, gap_cm):
    """A guard with one straight lip `gap_cm` beside the body's left side."""
    g = dg.DropGuard(half_len_cm, half_wid_cm, 0.0)
    g.active, g._pose = True, (0.0, 0.0, 0.0, 0.0)
    x = -30.0
    while x <= 30.0:
        g._mark(x, half_wid_cm + gap_cm, dg.EDGE, 0.0, lip=True)
        x += 2.0
    return g


def test_the_drop_guards_pivot_gap_is_its_bodys():
    """The large body's corner swings 7.4 cm past its outline, so a turn
    that closes an 11 cm gap to about 9.5 cm is refused for it -- the
    Rover's 8 cm gap would have let it through."""
    g = _lip_guard(16.0, 13.5, 11.0)
    assert g.pivot_gap_cm == 10.0
    assert g.pivot_blocked(1.0) == "drop_pivot_edge"
    assert g.pivot_blocked(-1.0) == "drop_pivot_edge"
    assert _lip_guard(12.65, 11.55, 11.0).pivot_gap_cm == 8.0
    assert _lip_guard(12.65, 11.55, 11.0).pivot_blocked(1.0) is None


def test_the_robot_server_marks_spots_its_bodys_size(monkeypatch):
    """The wedge spot posted to nav2 is the body's: 0.12 m for the large
    body at 3.316's fixed 0.30 m ahead; since 3.325 its centre is the body's
    too (0.33 m), so its radius is 0.15 m (`tests/test_body_outline_3325.py`
    checks the centre)."""
    from fastapi.testclient import TestClient

    import tests.test_wedge_watch as tw
    from robot import server
    from robot.safety import SafetyController
    from tests.test_ros_goals import world_with
    from tests.test_ros_world import FakeTruth
    monkeypatch.delenv("APP_SHARED_SECRET", raising=False)
    monkeypatch.setattr(server, "description_of", lambda robot: LARGE)
    bridge = tw.KeepoutBridge(start_truth={"x_m": 1.0, "y_m": 1.0, "heading_deg": 90.0})
    world, _ = world_with(truth=FakeTruth(1.0, 1.0, 90.0), bridge=bridge)
    monkeypatch.setattr(server, "get_world", lambda *a, **kw: world)
    monkeypatch.setattr(server, "WedgeWatch", lambda: ww.WedgeWatch(hold_s=0.2))
    monkeypatch.setattr(SafetyController, "vet_wheel_velocity",
                        lambda self, l, r, **kw: (0.0, 0.0, tw.CLAMP) if l + r > 0 else (l, r, None))
    client = TestClient(server.create_app())
    assert client.post("/world/goal", json={"x_m": 3.0, "y_m": 1.0}).json()["accepted"]
    tw.drive_refused(client, 0.5)
    assert tw.wait_for(lambda: bridge.keepout)
    assert bridge.keepout[0]["r_m"] == ww.spot_r_m(LARGE.footprint, ww.spot_ahead_m(LARGE.footprint))


def test_a_body_too_long_for_any_spot_marks_none():
    from robot.body import Footprint
    with pytest.raises(ValueError):
        ww.spot_r_m(Footprint(0.56, 0.3), 0.30)     # 3.325: at a fixed 0.30 m ahead only;
    assert ww.spot_r_m(Footprint(0.50, 0.3), 0.30) == 0.03   # at the body's own, every body fits


def test_the_tilt_guard_backs_off_past_its_bodys_axle():
    """3.312's fixture with axles at +/-0.110 m backs off 0.17 m (0.110 +
    0.06, up): it stops 0.17 m back, where the Rover's guard stopped at 0.15."""
    from tests.test_body_leftovers_3312 import _Tilting
    for body, want in ((ROVER, 0.15), (OTHER_AXLES, 0.17)):
        b = _Tilting(body)
        g = tg.TiltGuard(b, clock=b.clock)
        assert g.backoff_m == want
        g.update(1)                                  # level, driving ahead: the baseline
        b.att["pitch_deg"], b.t = -10.0, 0.05        # the nose drops past the trip
        g.update(1)
        assert g.state == tg.BACKING
        assert g._backoff_left_m() == pytest.approx(want)


# ---------- every production call passes its body's ----------

# name: (clearance_m's position, pass_m's position)
FRONTIER_CALLS = {"reach": (3, 4), "reachable": (3, 4), "find_frontiers": (3, 6),
                  "find_view_gaps": (4, 8), "home_path_m": (None, 4)}


def _left_to_default(call: ast.Call, name: str) -> list:
    kws = {k.arg for k in call.keywords}
    if None in kws:                                 # **kw: cannot tell
        return []
    clear_at, pass_at = FRONTIER_CALLS[name]
    out = []
    if clear_at is not None and len(call.args) <= clear_at and "clearance_m" not in kws:
        out.append("clearance_m")
    if len(call.args) <= pass_at and "pass_m" not in kws:
        out.append("pass_m")
    return out


def test_no_production_call_leaves_a_clearance_to_the_rovers_default():
    bad = []
    for top in ("brain", "control", "robot", "world"):
        for p in sorted((ROOT / top).rglob("*.py")):
            for n in ast.walk(ast.parse(p.read_text())):
                if not isinstance(n, ast.Call):
                    continue
                f = n.func
                name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", None)
                if name in FRONTIER_CALLS:
                    miss = _left_to_default(n, name)
                    if miss:
                        bad.append(f"{p.relative_to(ROOT)}:{n.lineno} {name} {miss}")
                if name == "HomeBudget" and not any(k.arg == "pass_m" for k in n.keywords) \
                        and len(n.args) < 2:
                    bad.append(f"{p.relative_to(ROOT)}:{n.lineno} HomeBudget without pass_m")
    assert bad == []
