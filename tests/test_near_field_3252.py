# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.252: phantom near-field depth hazards (the Rover, D-4). The hazard path
never marks a band zone nearer than `BAND_NEAR_CM`, never marks a point
inside the chassis, and drops a camera or band hazard the chassis covers;
the simulator's `SIM_DEPTH_PHANTOM` injects the near-field garbage; N3a: a
real sock on the way is still marked as it is approached."""

import math

import pytest

from brain import explore as ex
from brain import hazards as hz
import tests.rover_geometry as rg

POSE = {"usable": True, "x_m": 2.0, "y_m": 3.0, "heading_deg": 90.0}   # facing +x


def _scan_clear():
    return {"usable": True, "angle_min_deg": -180.0, "angle_increment_deg": 1.0,
            "ranges_m": [math.inf] * 360}


def _band(d_cm):
    return {"cols": 1, "fov_deg": 73.0, "origin_x_cm": 9.5,
            "zones": [{"status": "range", "distance_cm": d_cm, "bearing_deg": 0.0}]}


# ---------------- the near field ----------------

@pytest.mark.parametrize("d_cm, marked", [(20.0, False), (23.0, False), (34.9, False),
                                          (35.0, True), (60.0, True)])
def test_the_near_field_marks_nothing(d_cm, marked):
    """B1's garbage sat at 20-28 cm from the lens; the veto still reads it,
    the hazard list does not."""
    pts = hz.band_points(_band(d_cm), _scan_clear(), POSE, rg.LIDAR_X_M)
    assert bool(pts) is marked
    if marked:
        assert pts[0][0] == pytest.approx(2.0 + (9.5 + d_cm) / 100.0)


def test_the_near_cut_is_a_parameter():
    assert hz.band_points(_band(25.0), _scan_clear(), POSE, rg.LIDAR_X_M, near_cm=20.0)
    assert hz.BAND_NEAR_CM == 35.0


# ---------------- drop_where ----------------

def test_drop_where_removes_live_and_pending_and_moves_rev():
    h = hz.HazardList()
    assert h.add(0.0, 0.0, 0.0, "floor_band") is True
    assert h.add(1.0, 0.0, 0.0, "camera", "sock") is True
    assert h.add(5.0, 5.0, 0.0, "floor_band", confirm=True) is False      # pending
    rev = h.rev
    gone = h.drop_where(lambda x, y, src: x < 0.5 or (src is None and x > 4))
    assert gone == ["hazard-0"] and len(h) == 1 and h.rev == rev + 1
    assert h._pending == []
    assert h.drop_where(lambda x, y, src: False) == [] and h.rev == rev + 1   # unchanged


# ---------------- the self box in explore ----------------

def _agent(objects=None, heights=None, n=20):
    from control.mission_runner import MissionRunner
    from sim.grid_world import GridWorld
    from sim.mock_robot import MockRobot
    from sim.mock_world import MockWorld
    from tests.test_explore import FakeNav
    layout = ["#" * n] + ["#" + "." * (n - 2) + "#" for _ in range(5)] + ["#" * n]
    world = GridWorld(layout, {"room": set()}, objects=objects or {},
                      object_heights=heights, x=3.0, y=3.5, theta=0.0)   # facing +x
    robot = MockRobot(world, render=False)
    runner = MissionRunner(robot, policy="explore", job="survey", navigator=FakeNav(robot),
                           world=MockWorld(world), clock=lambda: world.sim_time,
                           idle=robot.pass_time, mission_time_limit_s=120,
                           explore_hazards="depth")
    runner.start()                       # the safety layer refuses moves outside a mission
    return runner.agent, world, robot


def test_a_hazard_under_the_chassis_is_swept_and_a_point_there_never_marked(monkeypatch):
    """D-4: hazards 8.8-11.4 cm inside the outline refused every turn."""
    agent, world, _ = _agent()
    pose = agent._pose()
    cx, cy = pose["x_m"], pose["y_m"]
    now = agent.clock()
    # Zones 0.15 m each way: kept apart so each add is its own hazard.
    agent.hazards.add(cx - 0.08, cy - 0.07, now, "floor_band")       # 4.6 cm inside: swept
    agent.hazards.add(cx + 0.115, cy + 0.08, now, "camera", "sock")  # 1.2 cm inside: kept
    agent.hazards.add(cx + 0.60, cy, now, "floor_band")              # ahead, outside
    agent.hazards.add(cx + 0.08, cy - 0.08, now, "drop", ttl_s=hz.DROP_TTL_S)   # keeps its rules
    assert len(agent.hazards) == 4
    under = (cx - 0.05, cy + 0.02)
    monkeypatch.setattr(hz, "band_points", lambda *a, **k: [under])
    agent._update_hazards({"detections": []}, now)
    left = sorted((round(x - cx, 3), src) for x, _y, src in
                  ((h[1], h[2], h[4]) for h in agent.hazards._items))
    assert left == [(0.08, "drop"), (0.115, "camera"), (0.6, "floor_band")]
    assert agent.hazards_swept == 1 and agent.hazards_inside >= 1
    assert any(e.get("event") == "hazards_swept" for e in agent.events)


def test_a_zone_under_the_body_refuses_no_turn_but_a_drop_still_does():
    agent, world, _ = _agent()
    pose = agent._pose()
    cx, cy = pose["x_m"], pose["y_m"]
    box = lambda i, x, y, src: {"id": f"hazard-{i}", "x0": x - 0.15, "x1": x + 0.15,  # noqa: E731
                                "y0": y - 0.15, "y1": y + 0.15, "source": src, "label": ""}
    agent._hazard_zones = [box(1, cx + 0.06, cy + 0.04, "floor_band")]
    assert agent._onto_hazard("LEFT", {"angle": 30}) is None
    assert agent._onto_hazard("RIGHT", {"angle": 30}) is None
    agent._hazard_zones = [box(2, cx + 0.06, cy + 0.04, "drop")]
    assert (agent._onto_hazard("LEFT", {"angle": 30})
            or agent._onto_hazard("RIGHT", {"angle": 30}))


# ---------------- the simulator's phantoms ----------------

def test_phantom_setting_parses_and_refuses():
    from sim.mock_robot import phantom_setting
    assert phantom_setting(None) is None and phantom_setting("") is None
    assert phantom_setting("0") is None
    assert phantom_setting("0.6") == (0.6, 20.0, 23.5)
    assert phantom_setting("0.2,21,30") == (0.2, 21.0, 30.0)
    for bad in ("x", "1.5", "0.5,10,20", "0.5,30,25", "0.5,21"):
        with pytest.raises(ValueError):
            phantom_setting(bad)


def test_a_bad_phantom_setting_fails_at_start(monkeypatch):
    from sim.mock_robot import MockRobot
    from sim.maps import build_world
    monkeypatch.setenv("SIM_DEPTH_PHANTOM", "0.3,20")
    with pytest.raises(ValueError):
        MockRobot(build_world("scaled_house"), render=False)


def test_unset_phantoms_leave_the_band_as_it_was(monkeypatch):
    """N4: with SIM_DEPTH_PHANTOM unset (or 0) the injection never runs."""
    from sim.mock_robot import MockRobot
    from sim.maps import build_world

    def boom(*a, **k):
        raise AssertionError("phantoms injected while off")
    monkeypatch.setattr(MockRobot, "_add_phantoms", boom)
    for raw in (None, "0", ""):
        if raw is None:
            monkeypatch.delenv("SIM_DEPTH_PHANTOM", raising=False)
        else:
            monkeypatch.setenv("SIM_DEPTH_PHANTOM", raw)
        robot = MockRobot(build_world("scaled_house"), render=False)
        for k in range(12):
            robot.world.theta = k * math.pi / 6
            assert "floor" in robot.get_depth_grid()


def test_phantoms_ride_with_the_body_and_reach_the_veto(monkeypatch):
    from robot.safety import SafetyController
    from sim.mock_robot import MockRobot
    monkeypatch.setenv("SIM_DEPTH_PHANTOM", "1.0")
    agent, world, robot = _agent()
    zones = robot.get_depth_grid()["floor"]["zones"]
    ranged = [z["distance_cm"] for z in zones if z["status"] == "range"]
    assert len(ranged) == len(zones) and all(20.0 <= d <= 23.5 for d in ranged)
    room, source = SafetyController(robot).floor_clearance()
    assert source == "floor_band" and room <= 20.0          # D-4's clamp, reproduced
    assert isinstance(robot, MockRobot)


# ---------------- N3a: a real sock is still marked as it is approached ----------------

# 3.422: N3a and N3d re-measured at the 5 cm stop distance (3.370). A
# FORWARD at speed=40 (0.24 m/s) keeps max(5, stop_distance_cm(0.24)) =
# 14.8 cm, where it kept 20.0 at 20 cm. Measured: every clean N3a placement
# and every N3d start from 20-40 cm stopped 14.8 cm short, on ground truth.
VERB40_LINE_M = 0.148

def _approach(start_gap_m, phantom, monkeypatch):
    """The robot `start_gap_m` from a sock's near face, driven by FORWARD
    verbs through the safety layer, the hazard list updated after each; the
    sock's gap past the bumper at the end, and whether it was marked."""
    if phantom:
        monkeypatch.setenv("SIM_DEPTH_PHANTOM", phantom)
    else:
        monkeypatch.delenv("SIM_DEPTH_PHANTOM", raising=False)
    from robot.safety import FOOTPRINT_LENGTH_M, SafetyViolation
    # The wall right behind the sock: a lidar ray past `SCAN_HINT_M` with no
    # return explains a band point rather than marking it (3.237's rule).
    sock = (10, 3)
    agent, world, robot = _agent(objects={sock: "sock"}, heights={"sock": 0.03}, n=12)
    face_m = sock[0] * 0.3
    world.x = (face_m - start_gap_m - FOOTPRINT_LENGTH_M / 2) / 0.3
    refused = 0

    def update():
        agent._ticks += 1                # a new tick: the grid is read afresh (`_grid()`)
        agent._update_hazards({"detections": []}, agent.clock())
    for _ in range(60):
        update()
        try:
            agent.safety.check_and_execute("FORWARD", speed=40, duration=0.5)
            refused = 0
        except SafetyViolation:
            refused += 1
            robot.pass_time(0.5)
            if refused >= 4:
                break
    update()
    centre = ((sock[0] + 0.5) * 0.3, (sock[1] + 0.5) * 0.3)
    marked = any(math.hypot(h[1] - centre[0], h[2] - centre[1]) <= 0.25
                 for h in agent.hazards._items)
    gap = face_m - (world.x * 0.3 + FOOTPRINT_LENGTH_M / 2)
    return marked, gap, world.low_contacts if hasattr(world, "low_contacts") else None


@pytest.mark.parametrize("phantom", [None, "0.6"])
@pytest.mark.parametrize("start", [1.0, 1.1, 1.2, 1.3, 1.4, 1.5])
def test_n3a_a_sock_on_the_way_is_marked(start, phantom, monkeypatch):
    """N3a's numbers, pinned. Clean: marked every time, the veto stopping it
    14.8 cm short at 5 cm (3.422; 20.0 cm at 20). With the phantoms the veto (unchanged by 3.252) refuses
    every FORWARD from the start, so the sock is marked only when the band
    reaches it from there: at 1.5 m (156 cm from the lens, past the band's
    150) it is not -- N3a FAILED as written, 11 of 12 (the veto's, see the
    section file)."""
    marked, gap, _ = _approach(start, phantom, monkeypatch)
    if phantom is None:
        assert marked and gap == pytest.approx(VERB40_LINE_M, abs=0.005), (start, gap)
    else:
        assert gap == pytest.approx(start, abs=1e-6)        # never moved: the veto
        assert marked is (start < 1.5), (start, gap)


# ---------------- N3d: a low thing FIRST seen near (the orchestrator's check) ----------------

@pytest.mark.parametrize("name, height", [("sock", 0.03), ("box", 0.05)])
@pytest.mark.parametrize("gap0", [0.15, 0.20, 0.25, 0.30, 0.35, 0.40])
def test_n3d_a_thing_first_seen_near_is_stopped_by_the_veto_and_marked_once_backed_off(
        gap0, name, height, monkeypatch):
    """Pinned numbers (3.252 N3d, FAILED as the bar reads): the robot starts
    with the thing 15-40 cm past the bumper. The veto (unchanged) stops it on
    ground truth -- never nearer than min(start, its line), no contact -- but
    the hazard list does not mark it while it is near (the 35 cm cut; from
    30-40 cm one look before the robot is stopped inside the cut). Backed
    off, it is marked at once (two REVERSEs). 3.422, at 5 cm: the line is
    14.8 cm (20.0 at 20); from 20-40 cm one FORWARD reaches it; marked while
    near 0 of 10; the two REVERSEs leave it 44.8 then 74.8 cm past the
    bumper, marked 10 of 10."""
    monkeypatch.delenv("SIM_DEPTH_PHANTOM", raising=False)
    from robot.safety import FOOTPRINT_LENGTH_M, SafetyViolation
    cell = (10, 3)
    agent, world, robot = _agent(objects={cell: name}, heights={name: height}, n=12)
    face = cell[0] * 0.3
    world.x = (face - gap0 - FOOTPRINT_LENGTH_M / 2) / 0.3
    gap = lambda: face - (world.x * 0.3 + FOOTPRINT_LENGTH_M / 2)  # noqa: E731
    centre = ((cell[0] + 0.5) * 0.3, (cell[1] + 0.5) * 0.3)
    marked = lambda: any(math.hypot(h[1] - centre[0], h[2] - centre[1]) <= 0.25  # noqa: E731
                         for h in agent.hazards._items)

    def update():
        agent._ticks += 1
        agent._update_hazards({"detections": []}, agent.clock())
    update()
    least, refused = gap(), 0
    for _ in range(30):
        update()
        try:
            agent.safety.check_and_execute("FORWARD", speed=40, duration=0.5)
        except SafetyViolation:
            refused += 1
            robot.pass_time(0.5)
        least = min(least, gap())
        if refused >= 3:
            break
    assert least == pytest.approx(min(gap0, VERB40_LINE_M), abs=0.005)   # stopped, no contact
    assert not marked()                                             # the cut's cost
    for _ in range(2):
        try:
            agent.safety.check_and_execute("REVERSE", speed=40, duration=0.5)
        except SafetyViolation:
            robot.pass_time(0.5)
        update()
        update()
    assert marked()
