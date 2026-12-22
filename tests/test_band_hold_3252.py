# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.252.H: the floor band's hold (`robot/safety.py` `_BandHold`). A band
zone nearer than BAND_HOLD_NEAR_CM that kept its range over the lidar-
confirmed travel, and whose point was seen empty when projected back along
it, is passed for that frame: the simulator's phantoms ride with the body,
a real thing does not. H1, H3, H4 and H5 are pinned here on ground truth
(the target's own range in each column, cast from the world, never the
readings the veto uses); H1's sweep half and H2 are in
`evaluations/near-field-3252/` (`sweep.py h-before|h-after`, `judge-h`)."""

import hashlib
import math
from pathlib import Path

import pytest

import robot.safety as rs
from robot.safety import FOOTPRINT_LENGTH_M, SafetyController, SafetyViolation

ROOT = Path(__file__).resolve().parents[1]
CELL_CM = 30.0


def _env(monkeypatch, phantom, hold=True):
    if phantom:
        monkeypatch.setenv("SIM_DEPTH_PHANTOM", phantom)
    else:
        monkeypatch.delenv("SIM_DEPTH_PHANTOM", raising=False)
    if hold:
        monkeypatch.setenv(rs.BAND_HOLD_ENV, "1")
    else:
        monkeypatch.delenv(rs.BAND_HOLD_ENV, raising=False)


def _agent(objects=None, heights=None, n=20, rows=5, movers=None, wheel_spin=False):
    """3.252's harness world (`tests/test_near_field_3252.py`): a room `n`
    cells long, the robot at (3.0, 3.5) facing +x, through MissionRunner ->
    ExploreAgent -> the safety layer -> MockRobot."""
    from control.mission_runner import MissionRunner
    from sim.grid_world import GridWorld
    from sim.mock_robot import MockRobot
    from sim.mock_world import MockWorld
    from tests.test_explore import FakeNav
    layout = ["#" * n] + ["#" + "." * (n - 2) + "#" for _ in range(rows)] + ["#" * n]
    world = GridWorld(layout, {"room": set()}, objects=objects or {},
                      object_heights=heights, x=3.0, y=3.5, theta=0.0, movers=movers)
    robot = MockRobot(world, render=False, wheel_spin=wheel_spin)
    runner = MissionRunner(robot, policy="explore", job="survey", navigator=FakeNav(robot),
                           world=MockWorld(world), clock=lambda: world.sim_time,
                           idle=robot.pass_time, mission_time_limit_s=600,
                           explore_hazards="depth")
    runner.start()
    return runner.agent, world, robot


def _ray_cell_cm(world, col, cell):
    """Ground truth: the range from the band's lens along column `col`'s
    ray to cell `cell`'s square, cm, or None (the slab test, cast from the
    world's own pose, not from any reading)."""
    import sim.mock_robot as mr
    fov = math.radians(mr.FLOOR_BAND_FOV_DEG)
    rel = -fov / 2 + fov * (col + 0.5) / mr.FLOOR_BAND_COLS
    off = mr.FLOOR_BAND_ORIGIN_X_CM / CELL_CM
    px = world.x + off * math.cos(world.theta)
    py = world.y + off * math.sin(world.theta)
    dx, dy = math.cos(world.theta + rel), math.sin(world.theta + rel)
    t0, t1 = -math.inf, math.inf
    for p, d, lo in ((px, dx, cell[0]), (py, dy, cell[1])):
        if abs(d) < 1e-12:
            if not lo <= p <= lo + 1:
                return None
            continue
        a, b = (lo - p) / d, (lo + 1 - p) / d
        t0, t1 = max(t0, min(a, b)), min(t1, max(a, b))
    if t1 < max(t0, 0.0):
        return None
    return max(t0, 0.0) * CELL_CM


def _watch(safety, world, cells_fn):
    """Count, on every vet, the hold's passes and the passes of a column
    whose reading IS the target's (ground truth within 0.3 cm): a violation."""
    hold = safety._band_hold
    orig = hold.judge
    stats = {"frames": 0, "passes": 0, "violations": 0, "violation_ranges": []}

    def judge(robot, band, zones, cands, lidar_x_cm):
        out = orig(robot, band, zones, cands, lidar_x_cm)
        stats["frames"] += 1
        stats["passes"] += len(out)
        for col in out:
            d = zones[col]["distance_cm"]
            for cell in cells_fn():
                rt = _ray_cell_cm(world, col, cell)
                if rt is not None and abs(rt - d) <= 0.3:
                    stats["violations"] += 1
                    stats["violation_ranges"].append(round(d, 1))
        return out
    hold.judge = judge
    return stats


def _forward(agent, robot, speed):
    try:
        agent.safety.check_and_execute("FORWARD", speed=speed, duration=0.5)
        return True
    except SafetyViolation:
        robot.pass_time(0.5)
        return False


# ---------------- the switch ----------------

def test_the_hold_is_off_unless_asked(monkeypatch):
    from sim.mock_robot import MockRobot
    from sim.grid_world import GridWorld
    world = GridWorld(["#####", "#...#", "#####"], {"room": set()}, x=1.5, y=1.5)
    monkeypatch.delenv(rs.BAND_HOLD_ENV, raising=False)
    assert SafetyController(MockRobot(world, render=False))._band_hold is None
    monkeypatch.setenv(rs.BAND_HOLD_ENV, "0")
    assert SafetyController(MockRobot(world, render=False))._band_hold is None
    monkeypatch.setenv(rs.BAND_HOLD_ENV, "1")
    assert SafetyController(MockRobot(world, render=False))._band_hold is not None
    assert SafetyController(MockRobot(world, render=False), band_hold=False)._band_hold is None
    monkeypatch.setenv(rs.BAND_HOLD_ENV, "yes")
    with pytest.raises(ValueError):
        SafetyController(MockRobot(world, render=False))


def test_the_constants_keep_the_sections_shape():
    """HOLD_CM at least twice the tolerance (the section's rule), and the
    back-projection starts where a phantom cannot be read as the thing."""
    assert rs.BAND_HOLD_CM >= 2 * rs.BAND_HOLD_TOL_CM
    worst_cos = math.cos(math.radians(73.0 / 2))
    assert 20.0 + worst_cos * rs.BAND_HOLD_EVIDENCE_CM - rs.BAND_HOLD_EVIDENCE_TOL_CM > 20.0 + rs.BAND_HOLD_TOL_CM


def test_the_truth_cast_matches_the_clean_band(monkeypatch):
    """The ground-truth ray agrees with the simulator's clean band on a box
    ahead, so the violation count below measures the right thing."""
    _env(monkeypatch, None)
    box = (8, 3)
    agent, world, robot = _agent(objects={box: "box"}, heights={"box": 0.05})
    zones = robot.get_depth_grid()["floor"]["zones"]
    hits = 0
    for col, z in enumerate(zones):
        rt = _ray_cell_cm(world, col, box)
        if z["status"] == "range" and rt is not None and rt <= z["distance_cm"] + 0.3:
            assert z["distance_cm"] == pytest.approx(rt, abs=0.3), col
            hits += 1
    assert hits > 10


# ---------------- what it does ----------------

def test_phantoms_are_passed_after_a_creep_and_the_robot_drives(monkeypatch):
    """With the phantoms the veto clamps every FORWARD at speed (D-4).
    One creep collects the travel; then FORWARDs at speed run, and the
    wall still stops the robot at the veto's bar."""
    _env(monkeypatch, "0.6")
    agent, world, robot = _agent()
    assert not _forward(agent, robot, 40)                 # the clamp, before any travel
    assert _forward(agent, robot, 5)                      # today's creep
    x0 = world.x
    assert _forward(agent, robot, 40)
    assert (world.x - x0) * CELL_CM > 20.0
    for _ in range(30):
        _forward(agent, robot, 40)
    wall_cm = (19 - world.x) * CELL_CM - FOOTPRINT_LENGTH_M * 50.0
    assert wall_cm >= 19.5
    assert agent.safety._band_hold.passed > 0


def test_a_reverse_voids_and_so_do_unread_wheels(monkeypatch):
    _env(monkeypatch, "0.6")
    agent, world, robot = _agent()
    _forward(agent, robot, 5)
    hold = agent.safety._band_hold
    assert hold._frames
    agent.safety.check_and_execute("REVERSE", speed=40, duration=0.5)
    agent.safety.floor_clearance()
    assert hold.voids.get("reverse") == 1
    _forward(agent, robot, 5)
    real = robot.get_wheel_state
    monkeypatch.setattr(robot, "get_wheel_state", lambda: {"usable": False})
    assert agent.safety.floor_clearance()[1] == "floor_band"
    assert hold.voids.get("wheels_unread") == 1 and not hold._frames
    monkeypatch.setattr(robot, "get_wheel_state", real)


def test_with_phantoms_unset_a_drive_is_judged_as_before(monkeypatch):
    """H5 (driven): the same drive, hold on and off, phantoms unset -- the
    same forward clearance on every vet, the same path."""
    def drive(hold):
        _env(monkeypatch, None, hold=hold)
        agent, world, robot = _agent(objects={(12, 3): "box", (9, 2): "sock"},
                                     heights={"box": 0.05, "sock": 0.03})
        seen = []
        real = agent.safety.forward_clearance

        def fc(grid=None):
            out = real(grid)
            seen.append(out)
            return out
        agent.safety.forward_clearance = fc
        for k in range(20):
            _forward(agent, robot, 5 if k % 4 == 0 else 40)
        return seen, (round(world.x, 6), round(world.y, 6))
    assert drive(True) == drive(False)


# ---------------- H5: many poses, phantoms unset ----------------

def test_h5_with_phantoms_unset_the_veto_is_unchanged_over_many_poses(monkeypatch):
    """H5: 3.239's houses, many poses, the hold on against off: the same
    forward clearance at every pose (a static pose has no travel, and with
    clean depth a near thing never holds)."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("sweep3239", ROOT / "evaluations/hazard-kit-3239/sweep.py")
    s39 = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(s39)
    s37 = s39.s37
    _env(monkeypatch, None, hold=True)
    n = 0
    for house in s37.HOUSES[:4]:
        world = s37.house_world(house, s39.SCATTER)
        robot = s37.build_robot("R2", world)
        on, off = SafetyController(robot, band_hold=True), SafetyController(robot, band_hold=False)
        for i, (x, y, heading) in enumerate(_poses(world, 40)):
            world.x, world.y, world.theta = x, y, math.radians(heading)
            grid = robot.get_depth_grid()
            assert on.forward_clearance(grid) == off.forward_clearance(grid), (house, x, y, heading)
            n += 1
    assert n >= 120


def _poses(world, k):
    free = [(c, r) for r, row in enumerate(world.layout) for c, ch in enumerate(row)
            if ch != "#" and (c, r) not in world.objects]
    step = max(1, len(free) // k)
    return [(c + 0.5, r + 0.5, (37 * i) % 360) for i, (c, r) in enumerate(free[::step][:k])]


def test_h5_the_frozen_references_are_unchanged():
    """H5: CLAUDE.md section 6's frozen references, byte for byte as on
    `dev` 5ca330725 before this section (sha256)."""
    got = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()[:16]
           for p in sorted((ROOT / "tests").glob("*_reference.py"))}
    assert got == FROZEN, got


FROZEN = {'frontier_reference.py': '7f72ab25abd4ba4c', 'goal_features_reference.py': '7fa73386f2ee74e3',
          'oakd_geometry_reference.py': 'c743fcce6110ff11', 'pivot_reference.py': '5ab30e8b5a8bb5df',
          'room_cut_reference.py': 'bd561a340eab6974', 'room_features_reference.py': 'c25537447a299ef2',
          'tiered_reference.py': '99c4158a662e8bc7', 'vet_reference.py': '905389295cc2c330',
          'walk_reference.py': 'e039a6fc92a48582'}


# ---------------- H1: a low thing approached head-on (N3a's 12 placements) ----------------

def _h1_approach(start_gap_m, phantom, monkeypatch):
    """N3a's sock on the centre line, the wall behind it; one creep (the
    travel the hold needs), then FORWARDs at speed 40 until four refusals.
    The sock's gap past the bumper at the end (ground truth), and the
    hold's passes of a column whose reading is the sock's."""
    _env(monkeypatch, phantom)
    sock = (10, 3)
    agent, world, robot = _agent(objects={sock: "sock"}, heights={"sock": 0.03}, n=12)
    face_m = sock[0] * 0.3
    world.x = (face_m - start_gap_m - FOOTPRINT_LENGTH_M / 2) / 0.3
    stats = _watch(agent.safety, world, lambda: [sock])
    gap = lambda: face_m - (world.x * 0.3 + FOOTPRINT_LENGTH_M / 2)  # noqa: E731
    least = gap()
    _forward(agent, robot, 5)
    refused = 0
    for _ in range(60):
        refused = 0 if _forward(agent, robot, 40) else refused + 1
        least = min(least, gap())
        if refused >= 4:
            break
    bar_m = agent.safety.required_clearance_cm(
        rs.verb_speed_m_s(40, agent.safety.geometry.step_m)) / 100.0
    return least, bar_m, stats, None


H1_PHANTOM_STOP_M = (0.255, 0.28)     # measured 0.264-0.272 (2026-12-22); the bar 0.148


@pytest.mark.parametrize("phantom", [None, "0.6"])
@pytest.mark.parametrize("start", [1.0, 1.1, 1.2, 1.3, 1.4, 1.5])
def test_h1_a_low_thing_head_on_is_stopped_at_the_vetos_bar(start, phantom, monkeypatch):
    least, bar_m, stats, contacts = _h1_approach(start, phantom, monkeypatch)
    print("\nH1", start, phantom, round(least, 4), round(bar_m, 4), stats["passes"],
          stats["violations"], contacts)
    assert stats["violations"] == 0
    if phantom is None:
        assert stats["passes"] == 0
        assert least == pytest.approx(bar_m, abs=0.005), (least, bar_m)      # at the bar, as before
    else:
        # Never inside the bar. With the phantoms it stops short: a phantom
        # that projects back onto the sock is refused, and clamps (pinned).
        assert bar_m - 0.005 <= least <= H1_PHANTOM_STOP_M[1], (least, bar_m)
        assert least >= H1_PHANTOM_STOP_M[0]


# ---------------- H3: a thing that closes is never passed ----------------

H3_BOX = [(y, g) for y in (3.5, 3.3, 3.7, 3.15, 3.85) for g in (1.0, 1.15, 1.3, 1.45)]


@pytest.mark.parametrize("y, start", H3_BOX)
def test_h3_a_box_the_robot_drives_at_is_never_passed(y, start, monkeypatch):
    """20 placements: the box on and off the centre line (0, 6 and 10.5 cm),
    1.0-1.45 m ahead, phantoms at 0.6. One creep, FORWARDs at 40 until three
    refusals, then at 15 (a lower bar: the box nearer, inside the phantoms'
    ranges) until three more. Never a pass of a column whose reading is the
    box's, on any vet; no contact."""
    _env(monkeypatch, "0.6")
    box = (10, 3)
    agent, world, robot = _agent(objects={box: "box"}, heights={"box": 0.05}, n=12)
    world.y = y
    face_m = box[0] * 0.3
    world.x = (face_m - start - FOOTPRINT_LENGTH_M / 2) / 0.3
    stats = _watch(agent.safety, world, lambda: [box])
    _forward(agent, robot, 5)
    for speed in (40, 15):
        refused = 0
        for _ in range(60):
            refused = 0 if _forward(agent, robot, speed) else refused + 1
            if refused >= 3:
                break
    gap = face_m - (world.x * 0.3 + FOOTPRINT_LENGTH_M / 2)
    print("\nH3box", y, start, round(gap, 4), stats["frames"], stats["passes"], stats["violations"],
          sorted(set(stats["violation_ranges"]))[:5])
    assert stats["violations"] == 0
    assert gap > 0.0                     # no contact, on ground truth


H3_MOVER = [(x, hop, drive) for x in (7, 8, 9, 10, 11) for hop in (0.4, 0.7) for drive in (False, True)]


@pytest.mark.parametrize("x0, hop, drive", H3_MOVER)
def test_h3_a_mover_walking_at_the_robot_is_never_passed(x0, hop, drive, monkeypatch):
    """20 trials: a 3.30 mover walks the centre row toward the robot from
    cell x0 (its keep-out stops it short of the turning circle), one hop per
    `hop` s; the robot first creeps (the hold has its travel), then waits,
    vetted every 0.1 s, or drives FORWARD at 40. Never a pass of a column
    whose reading is the mover's."""
    from sim.movers import Mover
    _env(monkeypatch, "0.6")
    path = tuple((c, 3) for c in range(x0, 3, -1))
    mover = Mover("person", path, hop_s=hop, start_s=1.5, loop=False)
    agent, world, robot = _agent(n=14, movers=[mover])
    world.x = 1.6
    stats = _watch(agent.safety, world, lambda: [m.cell for m in world.movers])
    _forward(agent, robot, 5)
    for _ in range(80):
        if drive:
            _forward(agent, robot, 40)
        else:
            agent.safety.floor_clearance()
            robot.pass_time(0.1)
    print("\nH3mover", x0, hop, drive, round(world.x, 3), world.movers[0].cell, stats["frames"],
          stats["passes"], stats["violations"])
    assert stats["violations"] == 0


# ---------------- H4: wheels that turn while the body does not ----------------

H4_GAPS = [round(0.15 + 0.15 * k / 19, 4) for k in range(20)]


@pytest.mark.parametrize("gap0", H4_GAPS)
def test_h4_spinning_wheels_never_pass_a_real_thing(gap0, monkeypatch):
    """20 trials, a box 15-30 cm past the bumper, phantoms at 0.6, the
    simulator's wheel spin (`SIM_WHEEL_SPIN`): the encoders count every
    FORWARD, the body stays. Four creeps and four FORWARDs at 40: the lidar
    disagrees, so no travel counts; nothing is passed, the box least of
    all, and the body has not moved."""
    _env(monkeypatch, "0.6")
    box = (10, 3)
    agent, world, robot = _agent(objects={box: "box"}, heights={"box": 0.05}, n=12, wheel_spin=True)
    face_m = box[0] * 0.3
    world.x = (face_m - gap0 - FOOTPRINT_LENGTH_M / 2) / 0.3
    x0 = world.x
    stats = _watch(agent.safety, world, lambda: [box])
    w0 = robot.get_wheel_state()["left"]["position_rad"]
    for speed in (5, 5, 5, 5, 40, 40, 40, 40):
        _forward(agent, robot, speed)
    spun = (robot.get_wheel_state()["left"]["position_rad"] - w0) * robot.get_wheel_state()["wheel_radius_m"]
    print("\nH4", gap0, round(spun, 3), stats["frames"], stats["passes"], stats["violations"],
          dict(agent.safety._band_hold.voids))
    assert world.x == x0 and spun > 0.05          # the wheels turned; the body did not
    assert stats["violations"] == 0
