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
    One creep collects the travel; then FORWARDs at 35 run (its bar, 12.7 cm,
    under the band's blind edge plus the creep margin, which a passed zone
    binds at), at 50 (19.5 cm) they stay clamped, and the wall still stops
    the robot at the veto's bar."""
    _env(monkeypatch, "0.6")
    agent, world, robot = _agent()
    assert not _forward(agent, robot, 35)                 # the clamp, before any travel
    assert _forward(agent, robot, 5)                      # today's creep
    x0 = world.x
    assert _forward(agent, robot, 35)
    assert (world.x - x0) * CELL_CM > 20.0
    assert not _forward(agent, robot, 50)                 # the blind edge bounds the speed
    for _ in range(30):
        _forward(agent, robot, 35)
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


def test_h5_with_the_flag_unset_the_veto_runs_its_old_path_with_phantoms_on(monkeypatch):
    """H5, the orchestrator's addition: with `ROBOT_BAND_HOLD` unset the
    controller builds no hold and defers nothing, and with the phantoms on
    its answers equal an explicit `band_hold=False` at every pose. (Checked
    once against dev's own `robot/safety.py` too; the section records it.)"""
    import importlib.util
    spec = importlib.util.spec_from_file_location("sweep3239", ROOT / "evaluations/hazard-kit-3239/sweep.py")
    s39 = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(s39)
    s37 = s39.s37
    _env(monkeypatch, "0.6")
    monkeypatch.delenv(rs.BAND_HOLD_ENV, raising=False)
    n = 0
    for house in s37.HOUSES[:4]:
        world = s37.house_world(house, s39.SCATTER)
        robot = s37.build_robot("R2", world)
        unset, off = SafetyController(robot), SafetyController(robot, band_hold=False)
        assert unset._band_hold is None and not unset._band_defer
        for x, y, heading in _poses(world, 40):
            world.x, world.y, world.theta = x, y, math.radians(heading)
            grid = robot.get_depth_grid()
            assert unset.forward_clearance(grid) == off.forward_clearance(grid), (house, x, y, heading)
            n += 1
    assert n >= 120


def _poses(world, k):
    free = [(c, r) for r, row in enumerate(world.layout) for c, ch in enumerate(row)
            if ch != "#" and (c, r) not in world.objects]
    step = max(1, len(free) // k)
    return [(c + 0.5, r + 0.5, (37 * i) % 360) for i, (c, r) in enumerate(free[::step][:k])]


def test_h5_the_frozen_references_are_unchanged():
    """H5: CLAUDE.md section 6's frozen references, byte for byte as on
    `dev` 5ca330725 before this section (sha256). `tilt_guard_reference.py`
    is 3.459's, added with it."""
    got = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()[:16]
           for p in sorted((ROOT / "tests").glob("*_reference.py"))}
    assert got == FROZEN, got


FROZEN = {'frontier_reference.py': '7f72ab25abd4ba4c', 'goal_features_reference.py': '7fa73386f2ee74e3',
          'oakd_geometry_reference.py': 'c743fcce6110ff11', 'pivot_reference.py': '5ab30e8b5a8bb5df',
          'room_cut_reference.py': 'bd561a340eab6974', 'room_features_reference.py': 'c25537447a299ef2',
          'tiered_reference.py': '99c4158a662e8bc7', 'tilt_guard_reference.py': '98b6253d38ba4149',
          'vet_reference.py': '905389295cc2c330', 'walk_reference.py': 'e039a6fc92a48582'}


# ---------------- H1: a low thing approached head-on (N3a's 12 placements) ----------------

def _h1_approach(start_gap_m, phantom, monkeypatch):
    """N3a's sock on the centre line, the wall behind it; one creep (the
    travel the hold needs), then FORWARDs at speed 35 until four refusals
    (the fastest the band's blind edge lets past the phantoms).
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
        refused = 0 if _forward(agent, robot, H1_SPEED) else refused + 1
        least = min(least, gap())
        if refused >= 4:
            break
    bar_m = agent.safety.required_clearance_cm(
        rs.verb_speed_m_s(H1_SPEED, agent.safety.geometry.step_m)) / 100.0
    return least, bar_m, stats, None


H1_SPEED = 35                         # bar 12.7 cm; the blind edge plus the creep margin is about 12.9
H1_PHANTOM_STOP_M = (0.235, 0.265)    # measured 0.240-0.255 (2026-12-22); the bar 0.127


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


def test_h1_above_the_blind_edge_a_passed_phantom_still_holds_the_robot(monkeypatch):
    """The trade-off the Thermos pass bought (finding 1): a passed column
    binds at the blind edge plus the creep margin, so at speed 40 (bar
    14.8 cm) the phantoms hold the robot where its creep left it."""
    _env(monkeypatch, "0.6")
    sock = (10, 3)
    agent, world, robot = _agent(objects={sock: "sock"}, heights={"sock": 0.03}, n=12)
    face_m = sock[0] * 0.3
    world.x = (face_m - 1.2 - FOOTPRINT_LENGTH_M / 2) / 0.3
    _forward(agent, robot, 5)
    after_creep = world.x
    moved = sum(bool(_forward(agent, robot, 40)) for _ in range(8))
    assert moved == 0 and world.x == after_creep
    assert agent.safety._band_hold.passed > 0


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


# ---------------- the code review's fixes ----------------

def test_a_band_that_stopped_updating_is_never_recorded_again_and_voids(monkeypatch):
    """Code review: a frozen grid names the pose it was taken at. A sock
    ahead, the band frozen on its first image while the robot creeps: the
    sock is never passed, and past BAND_HOLD_STALE_CM the hold voids."""
    _env(monkeypatch, "0.6")
    sock = (9, 3)
    agent, world, robot = _agent(objects={sock: "sock"}, heights={"sock": 0.03}, n=12)
    world.x = 5.2
    frozen = robot.get_depth_grid()
    monkeypatch.setattr(robot, "get_depth_grid", lambda: frozen)
    stats = _watch(agent.safety, world, lambda: [sock])
    for _ in range(3):
        _forward(agent, robot, 5)
    assert stats["violations"] == 0
    assert agent.safety._band_hold.voids.get("stale_grid", 0) >= 1


def test_a_brain_side_controller_defers_the_near_band_to_the_server(monkeypatch):
    """Code review: a controller whose body re-vets on the robot server
    keeps no hold and reads nothing more; a near band zone binds there only
    at the band's blind edge plus the creep margin (the most the server's
    hold could grant), a far one as before."""
    _env(monkeypatch, None)

    class Remote:
        def __init__(self, d):
            self.d = d

        @staticmethod
        def vets_moves_on_server():
            return True

        def get_depth_grid(self):
            return {"floor": {"cols": 1, "fov_deg": 73.0, "pan_deg": 0.0, "origin_x_cm": 6.5,
                              "min_range_cm": 20.0, "max_range_cm": 150.0, "zones": [{"status": "range", "distance_cm": self.d,
                                         "bearing_deg": 0.0}]}}

        def get_wheel_state(self):
            raise AssertionError("a deferring controller reads no wheels")

    near, far = SafetyController(Remote(22.0), band_hold=True), SafetyController(Remote(60.0), band_hold=True)
    assert near._band_hold is None and near._band_defer
    half = near.geometry.half_len_cm
    room, source = near.floor_clearance()
    assert source == "floor_band" and room == pytest.approx(6.5 + 20.0 - half + rs.CREEP_MARGIN_CM, abs=0.06)
    assert far.floor_clearance() == (round(6.5 + 60.0 - half, 1), "floor_band")
    assert SafetyController(Remote(22.0), band_hold=False).floor_clearance() == (
        round(6.5 + 22.0 - half, 1), "floor_band")


# ---------------- the Thermos pass's fix ----------------

@pytest.mark.parametrize("gap_cm", [14.0, 15.0, 16.0, 17.0, 18.0])
@pytest.mark.parametrize("y", [3.5, 3.2, 3.8])
def test_a_thing_put_down_at_the_phantoms_range_is_never_driven_into(gap_cm, y, monkeypatch):
    """Thermos: the robot creeps (the hold has its travel) and parks; a sock
    is put down at the phantoms' ranges, where no earlier frame could have
    seen it. The hold may pass it, but a passed zone binds at the band's
    blind edge plus the creep margin. FORWARDs at 35 (a bar under that
    bound) and at 50: never a contact, on ground truth. In these 15 the
    robot never moves after the sock appears: the phantoms beside it that
    project back onto the sock are refused and bind at their readings
    (the second bug pass). So the sock never goes blind here; that half is
    the synthetic test below."""
    _env(monkeypatch, "0.6")
    agent, world, robot = _agent(n=14)
    sock = (8, 3)
    world.y = y
    world.x = (sock[0] * 0.3 - gap_cm / 100.0 - FOOTPRINT_LENGTH_M / 2 - 0.30) / 0.3
    gap = lambda: sock[0] * 0.3 - (world.x * 0.3 + FOOTPRINT_LENGTH_M / 2)  # noqa: E731
    assert _forward(agent, robot, 5)              # one creep: 30 cm, the hold's travel
    for _ in range(4):
        agent.safety.floor_clearance()
        robot.pass_time(0.5)
    assert gap() == pytest.approx(gap_cm / 100.0, abs=0.002)
    passed0 = agent.safety._band_hold.passed
    world.objects[sock] = "sock"                  # put down now, unseen by any earlier frame
    world.object_heights["sock"] = 0.03
    stats = _watch(agent.safety, world, lambda: [sock])
    least = gap()
    for speed in (35,) * 12 + (50,) * 6:
        _forward(agent, robot, speed)
        least = min(least, gap())
    print("\nput-down", gap_cm, y, round(least, 4), agent.safety._band_hold.passed - passed0,
          stats["violations"])
    assert passed0 > 0                            # the hold was passing the phantoms
    assert least > 0.0


def test_a_passed_thing_binds_at_the_blind_edge_and_once_blind_at_the_edge():
    """Thermos's repro, pinned: 30 cm of confirmed travel among phantoms,
    then a sock put down dead ahead at 21.5 cm, driven at. While the hold
    passes it, the band answers no more than the blind edge plus the creep
    margin; once it is inside the minimum range (unusable), no more than
    the edge itself. Before the fix the band answered 'no target'."""
    import random

    class Body:
        travel_cm = 0.0

        def get_wheel_state(self):
            r = 0.04
            pos = self.travel_cm / 100.0 / r
            return {"usable": True, "left": {"position_rad": pos}, "right": {"position_rad": pos},
                    "wheel_radius_m": r, "track_width_m": 0.17}

        def get_odometry(self):
            return {"usable": True, "heading_deg": 0.0}

        def get_scan(self, max_range_m=None):
            return {"usable": True, "angle_min_deg": -10.0, "angle_increment_deg": 1.0,
                    "ranges_m": [2.0 - self.travel_cm / 100.0] * 21}

    def grid(rng, sock=None):
        zones = []
        for i in range(96):
            if sock is not None and 40 <= i < 56:
                zones.append({"status": "range", "distance_cm": sock} if sock >= 20.0
                             else {"status": "unusable", "distance_cm": None})
            elif rng.random() < 0.6:
                zones.append({"status": "range", "distance_cm": round(rng.uniform(20.0, 23.5), 1)})
            else:
                zones.append({"status": "no_target", "distance_cm": None})
        return {"floor": {"cols": 96, "fov_deg": 73.0, "pan_deg": 0.0, "origin_x_cm": 6.5,
                          "min_range_cm": 20.0, "max_range_cm": 150.0, "zones": zones}}

    rng, body = random.Random(1), Body()
    s = SafetyController(body, band_hold=True)
    for k in range(60):
        body.travel_cm = k * 0.5
        s.floor_clearance(grid(rng))
    edge_ahead = 6.5 + 20.0 - s.geometry.half_len_cm            # the blind edge, dead ahead
    room, source = s.floor_clearance(grid(rng, 21.5))
    assert source == "floor_band" and room <= edge_ahead + rs.CREEP_MARGIN_CM + 0.05
    w0 = body.travel_cm
    for k in range(1, 25):
        body.travel_cm = w0 + k * 0.5
        d = 21.5 - k * 0.5
        room, source = s.floor_clearance(grid(rng, d))
        assert source == "floor_band", (d, room, source)
        bound = edge_ahead if d < 20.0 else edge_ahead + rs.CREEP_MARGIN_CM
        assert room <= bound + 0.05, (d, room, bound)


# ---------------- H1's sweep and H2's in-process half (recorded) ----------------

def test_h1_sweep_met_and_h2_in_process_failed_as_recorded():
    """`sweep.py h-before C P` on dev 5ca330725, `h-after C P` on 512ff485d,
    then `judge-h` (2026-12-22, the simulator). H1's contacts met; H2's
    in-process half FAILED: the hold changed no move, and the rule without
    the blind-edge bound (d9334b266) gives the same P arm, mission by
    mission."""
    import json
    j = json.loads((ROOT / "evaluations/near-field-3252/results/judge-h.json").read_text())
    assert j["H1_contacts"]["low"] == {"C-after": 36, "P-after": 3, "C-before": 36}
    assert j["H1_contacts"]["walls_and_solids"] == {"C-after": 0, "P-after": 0}
    assert j["H1_contacts"]["met"] is True
    assert j["H2_in_process"] == {"P-after": 0.2644, "C-before": 0.5642, "bar": 0.5142, "met": False}
    res = ROOT / "evaluations/near-field-3252/results"
    rows = {t: [json.loads(x) for x in (res / t / "P.jsonl").read_text().splitlines()]
            for t in ("h-before", "h-after", "h-after-unbounded")}
    key = lambda r: (r["house"], r["x"], r["y"], r["coverage"], r["refusals_floor_band"])  # noqa: E731
    assert [key(r) for r in rows["h-after"]] == [key(r) for r in rows["h-before"]]
    assert [key(r) for r in rows["h-after-unbounded"]] == [key(r) for r in rows["h-before"]]
    assert sum(r["band_hold"]["passed"] for r in rows["h-after"]) == 280527


def test_a_band_without_its_minimum_range_passes_nothing():
    """The second bug pass: a band with no `min_range_cm` has no blind
    edge, so the hold passes nothing and a brain-side zone binds at its own
    reading (once read as 0.0, which let a passed zone out to 3 cm)."""
    zones = [{"status": rs.ZONE_RANGE, "distance_cm": 20.5}] * 96
    grid = {"floor": {"cols": 96, "fov_deg": 73.0, "origin_x_cm": 6.5, "max_range_cm": 150.0,
                      "zones": zones}}

    class Remote:
        def vets_moves_on_server(self):
            return True

    sc = SafetyController(Remote(), band_hold=True)
    room, why = sc.floor_clearance(grid)
    sc_off = SafetyController(Remote(), band_hold=False)
    assert (room, why) == sc_off.floor_clearance(grid)
