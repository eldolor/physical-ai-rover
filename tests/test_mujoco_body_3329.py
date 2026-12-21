# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.329.B-1: the MuJoCo body library (`sim/mujoco_body/`) and its bars.

Skipped cleanly without MuJoCo (`pip install -r requirements-mujoco.txt`):
the rest of the suite never needs it. The bars' numbers were measured by
`evaluations/mujoco-3329/B/bars.py` and `drive.py` and are recorded in
docs/plans/ros-alignment/3.329-mujoco-contact-body.md; each is pinned here
so a regression fails the suite.
"""

from __future__ import annotations

import hashlib
import importlib.util
import math
import re
import sys
from pathlib import Path

import pytest

mujoco = pytest.importorskip("mujoco", reason="MuJoCo is optional: requirements-mujoco.txt (3.329)")

ROOT = Path(__file__).resolve().parents[1]
B1 = ROOT / "evaluations" / "mujoco-3329" / "B"

from sim.mujoco_body import model as M  # noqa: E402
from sim.mujoco_body.body import MujocoBody  # noqa: E402
from sim.mujoco_body.params import PARAMS, load_params  # noqa: E402
from tests.mujoco_records import recorded_gains  # noqa: E402,F401  (3.402)


def _b1(name):
    spec = importlib.util.spec_from_file_location(f"b1_{name}", B1 / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# -- the parameter file and the geometry ----------------------------------------

def test_requirements_pin_the_version_a1_measured():
    text = (ROOT / "requirements-mujoco.txt").read_text()
    assert re.search(r"^mujoco==4\.1\.0$", text, re.M)
    assert mujoco.__version__ == "4.1.0"


def test_every_physical_value_without_a_source_is_a_placeholder():
    """A.1: one parameter file; a value with no CAD, BOM or code source is
    tagged [PLACEHOLDER] (none invented in code)."""
    sourced = ("[V]", "fake_esp32.py", "THRESHOLD_PWM", "A1 round 2", "ugv_config.h")
    for line in PARAMS.read_text().splitlines():
        body = line.split("#", 1)[0].strip()
        if not body or body.endswith(":") or ":" not in body:
            continue
        comment = line.split("#", 1)[1] if "#" in line else ""
        key = body.split(":")[0].strip()
        if key in ("integrator", "cone", "impratio", "timestep_s", "settle_s"):
            continue           # the solver: A1 round 2's setup, named in its section's comment
        assert "[PLACEHOLDER]" in comment or any(s in comment for s in sourced), line


def test_params_refuse_unknown_keys():
    with pytest.raises(ValueError):
        load_params(tyre__grip=1.0)


def test_geometry_is_body_yaml_and_the_xacro():
    g = M.Geometry()
    assert (g.wheel_r, g.track, g.axle_x) == (0.040, 0.172, (0.0855, 0.0, -0.0855))
    assert (g.length, g.width) == (0.253, 0.231)
    assert g.wheel_w == 0.0425 and g.deck_h == 0.040
    assert g.lidar_x == 0.040


def test_springs_follow_the_design():
    """A.1: k on the sprung mass (3.52 kg at the start) is 576 N/m; each
    wheel rests mid-travel."""
    mm = M.mass_model(load_params(), M.Geometry())
    assert mm["sprung"] == pytest.approx(3.52)
    assert mm["k"] == pytest.approx(575.5, abs=0.5)
    # the whole Rover's centre of mass is where params put it
    whole = mm["sprung"] * mm["com"][2] + 6 * 0.08 * 0.040
    assert whole / 4.0 == pytest.approx(0.10)


def test_every_house_geom_has_a_class():
    from sim.maps import build_world
    w = build_world("scaled_house")
    boxes = M.house_boxes(w, load_params(), 0.30)
    assert boxes and all(cls == "obstacle" for _, cls, _, _ in boxes)
    with pytest.raises(ValueError):
        M.mjcf(load_params(), M.Geometry(), boxes=[("x", "", (0, 0, 0), (1, 1, 1))], visuals=False)


def test_the_house_matches_the_grid():
    """Every wall and object cell of scaled_house is inside a box; every floor
    and door cell centre is outside all of them."""
    from sim.grid_world import CELL_DOOR, CELL_FLOOR, CELL_WALL
    from sim.maps import build_world
    w = build_world("scaled_house")
    boxes = M.house_boxes(w, load_params(), 0.30)

    def inside(x, y):
        return any(abs(x - c[0]) < hs[0] and abs(y - c[1]) < hs[1] for _, _, c, hs in boxes)
    for gy, row in enumerate(w.layout):
        for gx, ch in enumerate(row):
            x, y = (gx + 0.5) * 0.3, -(gy + 0.5) * 0.3
            if ch == CELL_WALL or (gx, gy) in w.objects:
                assert inside(x, y), (gx, gy)
            elif ch in (CELL_FLOOR, CELL_DOOR):
                assert not inside(x, y), (gx, gy)


def test_the_start_pose_is_the_houses():
    b = MujocoBody("scaled_house", settle=False)
    gx, gy, th = b.pose_grid()
    assert (gx, gy) == pytest.approx((6.5, 4.5), abs=1e-6) and th == pytest.approx(0.0, abs=1e-9)


# -- the bars (recorded numbers, pinned) ----------------------------------------

def test_s1_at_rest():
    r = _b1("bars").s1()
    assert r["met"]
    assert r["max_displacement_m"] < 1e-6      # recorded: 4.4e-8 m
    assert r["max_penetration_m"] < 0.0006     # recorded: 0.48 mm


def test_b5_same_seed_same_trajectory():
    r = _b1("bars").b5()
    assert r["same"] == r["runs"] == 10


def test_b2_scrub_fit_recorded(recorded_gains):
    """B2's calibration pivot: the recorded fit (4.279, above 3: the
    amendment's finding), frozen before the 50 (amendment 7)."""
    bars = _b1("bars")
    cal = bars.fit_scrub(load_params(tyre__friction=bars.B2_FRICTION))
    assert cal["track_scrub"] == pytest.approx(4.279, abs=0.05)


# Tolerances allow for another CPU's floating point (the Jetson runs the
# suite too); B5's bit-for-bit bar is a same-machine bar.
B2_RECORDED = {   # seed: (cm, deg) as bars.json recorded them at c942db422
    3329000: (11.03, 4.61), 3329001: (1.71, 1.58), 3329007: (0.75, 1.19), 3329013: (0.64, 0.59),
    3329019: (16.70, 7.90),
}


@pytest.mark.parametrize("seed", sorted(B2_RECORDED))
def test_b2_sequences_recorded(seed, recorded_gains):
    """Five of B2's 50 re-run and pinned (the whole 50 is bars.py's: 12 of 50
    within 2 cm and 2 degrees, NOT MET; pivots are where it fails)."""
    bars = _b1("bars")
    params = load_params(tyre__friction=bars.B2_FRICTION)
    g = M.Geometry()
    segs = bars.sequence(seed, g.wheel_r, g.track)
    body, ref = bars.run_sequence(segs, params, 4.278717865699332)
    x, y, yaw = body.pose_world()
    cm, deg = B2_RECORDED[seed]
    assert math.hypot(x - ref.x, y - ref.y) * 100 == pytest.approx(cm, abs=0.3)
    assert abs(math.degrees(bars.wrap(yaw - ref.yaw))) == pytest.approx(deg, abs=0.2)


def test_v1_open_loop_drive_recorded():
    """V1's drive (no video): no Rover-obstacle contact, and it ends in the
    kitchen 39.5 cm from the planned cell (information, not a bar), as recorded."""
    summary, _ = _b1("drive").drive(None)
    assert summary["frames_with_contact"] == 0
    assert summary["ended_in_kitchen"]
    assert summary["end_error_m"] == pytest.approx(0.3947, abs=0.03)


def test_the_suite_needs_no_mujoco():
    """Nothing outside sim/mujoco_body/ and its evaluation imports MuJoCo."""
    hits = []
    for d in ("brain", "control", "robot", "sim", "world"):
        for f in (ROOT / d).rglob("*.py"):
            if "mujoco_body" in f.parts:
                continue
            if re.search(r"^\s*(import mujoco|from mujoco)", f.read_text(errors="ignore"), re.M):
                hits.append(str(f))
    assert not hits


# == 3.329.B-2: `mode: mujoco` (sim/mujoco_body/robot.py) =======================

def _robot(house="starter_house", **kw):
    from sim.maps import build_world
    from sim.mujoco_body.robot import MujocoRobot
    return MujocoRobot(build_world(house), render=False, **kw)


def test_only_the_factory_picks_the_body():
    """Rules 1 and 5 for this body: brain/ and control/ never import it, and
    outside sim/mujoco_body/ only robot/factory.py names it."""
    named = []
    for d in ("brain", "control", "robot", "sim", "world", "service"):
        for f in (ROOT / d).rglob("*.py"):
            if "mujoco_body" in f.parts:
                continue
            if re.search(r"mujoco_body|MujocoRobot", f.read_text(errors="ignore")):
                named.append(str(f.relative_to(ROOT)))
    assert named == ["robot/factory.py"]


def test_the_factory_builds_it_and_refuses_what_it_cannot_model(monkeypatch):
    from robot.factory import get_robot
    from sim.mujoco_body.robot import MujocoRobot
    for k in ("SIM_MOVERS", "SIM_SLIP_LOW", "SIM_LOW_STEP", "SIM_ODOM_DRIFT", "ROBOT_DRIVE", "SIM_IMU_NOISE",
              "SIM_BATTERY_V"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("ROBOT_MODE", "mujoco")
    monkeypatch.setenv("SIM_MAP", "scaled_house")
    bot = get_robot()
    assert type(bot) is MujocoRobot and bot.world.map_name == "scaled_house"
    for k, v in (("SIM_MOVERS", "hallway_crossing"), ("SIM_SLIP_LOW", "1"), ("SIM_IMU_NOISE", "1"),
                 ("SIM_ODOM_DRIFT", "1.0,0.97")):
        monkeypatch.setenv(k, v)
        with pytest.raises(ValueError, match="mujoco"):
            get_robot()
        monkeypatch.delenv(k)


def test_the_world_takes_the_bodys_pose():
    """A.5: `world.mode: sim` maps from the GridWorld, which follows MuJoCo."""
    bot = _robot("scaled_house")
    bot.set_wheel_velocity(8.0, 8.0)
    bot.advance(1.0)
    gx, gy, th = bot.body.pose_grid()
    assert (bot.world.x, bot.world.y) == (gx, gy) and bot.world.x > 6.5 + 0.3


def test_the_scan_is_the_drivers_assembly_of_the_d500s_points():
    """450 points a revolution at 0.8 degrees, binned by the car's own
    `bin_scan` into 360 beams; on an axis-aligned wall from the start, the
    same ranges as the grid's exact cast (B3 measures the rest)."""
    from sim.mock_robot import MockRobot
    bot = _robot()
    assert len(bot.last_points) == 450
    sc = bot.get_scan()
    assert sc["usable"] and sc["angle_increment_deg"] == 1.0 and len(sc["ranges_m"]) == 360
    grid = MockRobot.get_scan(bot)["ranges_m"]
    for i in (90, 180, 270):         # left, ahead, right
        assert sc["ranges_m"][i] == pytest.approx(grid[i], abs=0.016), i
    # Its age is the oldest point's, on the sim clock: under two revolutions.
    assert 0.0 < bot.sensor_age_s() <= 0.2 + 1e-9


def test_the_level_row_reads_from_the_bumper_like_the_grids():
    """On the starter house's walls, the level row's zones agree with the
    grid's to within their two reference lines' difference: the grid's range
    is from its cell's edge less one march step (15 + 1.5 cm ahead of the
    centre, its march over-reading up to 1.5 cm), this one's from the bumper
    line (12.65 cm), a constant along each ray from a lens 3.9 cm ahead --
    about 4-7 cm on an oblique zone, so 8. The scalar is the row's centre."""
    from sim.mock_robot import MockRobot
    bot = _robot()
    g = bot.get_depth_grid()
    m = MockRobot.get_depth_grid(bot)
    assert g["cols"] == 8 and g["fov_deg"] == pytest.approx(60.0) and g["pan_deg"] == 0.0
    for a, b in zip(g["zones"], m["zones"]):
        assert a["status"] == b["status"]
        if a["status"] == "range":
            assert a["distance_cm"] == pytest.approx(b["distance_cm"], abs=8.0)
    assert len(g["floor"]["zones"]) == 96
    centre = min(z["distance_cm"] for z in g["zones"][3:5] if z["distance_cm"] is not None)
    assert bot.get_distance() == pytest.approx(centre, abs=8.0)


def test_the_imu_reads_level_at_rest():
    att = _robot().get_attitude()
    assert att["usable"] and abs(att["pitch_deg"]) < 0.2 and abs(att["roll_deg"]) < 0.2


def test_stop_zeroes_the_command_and_the_body_brakes():
    bot = _robot("scaled_house")
    bot.set_wheel_velocity(8.0, 8.0)
    bot.advance(0.5)
    bot.stop()
    w = bot.get_wheel_state()
    assert w["left"]["velocity_rad_s"] == w["right"]["velocity_rad_s"] == 0.0
    assert bot.body.setpoint == (0.0, 0.0)
    bot.pass_time(2.0)
    assert bot.body.speed() < 0.001


def test_a_zeroed_command_never_leaves_the_body_driving():
    """Thermos review: MockRobot's drive_wheels zeroed the command fields
    only, and the idle path then stepped physics under the old setpoint."""
    bot = _robot("scaled_house")
    bot.drive_wheels(5.0, 5.0, 0.2)
    assert bot.body.setpoint == (0.0, 0.0)
    bot.set_wheel_velocity(5.0, 5.0)
    bot._cmd_left_rad_s = bot._cmd_right_rad_s = 0.0     # a path that zeroes the fields alone
    bot.pass_time(0.05)
    assert bot.body.setpoint == (0.0, 0.0)


def test_stop_zeroes_the_setpoint_without_waiting_for_the_lock():
    import threading
    bot = _robot("scaled_house")
    bot.set_wheel_velocity(5.0, 5.0)
    bot._lock.acquire()               # the wheel loop mid-step, on another thread
    try:
        t = threading.Thread(target=bot.stop)
        t.start()
        t.join(0.2)
        assert bot.body.setpoint == (0.0, 0.0)
        assert not t.is_alive()        # the whole stop ran: it never waits on the lock
        assert bot.stop_count == 1 and bot._cmd_left_rad_s == 0.0
    finally:
        bot._lock.release()
    t.join(2)
    assert bot._cmd_left_rad_s == bot._cmd_right_rad_s == 0.0


def test_a_verb_reports_with_the_body_at_rest():
    bot = _robot("scaled_house")
    out = bot.drive_forward(50, 0.5)
    assert 0.0 < out["rest_s"] <= 1.0
    assert bot.body.speed() < 0.001


def test_same_commands_same_trajectory():
    """B5 through the backend: the sensors cast inside the steps change
    nothing between two runs."""
    def run():
        bot = _robot("scaled_house")
        bot.set_wheel_velocity(8.0, 6.0)
        for _ in range(20):
            bot.advance(0.05)
            bot.get_depth_grid()
        bot.turn_left(45)
        return bot.body.state_bytes(), bot.get_scan()["ranges_m"]
    assert run() == run()


def test_reads_on_another_thread_while_the_wheel_loop_steps():
    """The server reads sensors on its threadpool while the wheel loop
    steps: one lock, no corrupted MjData (a crash or a NaN here)."""
    import threading
    bot = _robot("scaled_house")
    bot.set_wheel_velocity(5.0, 5.0)
    errors, done = [], threading.Event()

    def reader():
        try:
            while not done.is_set():
                g = bot.get_depth_grid()
                s = bot.get_scan()
                assert len(g["zones"]) == 8 and s["usable"]
        except Exception as e:  # noqa: BLE001
            errors.append(e)
    t = threading.Thread(target=reader)
    t.start()
    for _ in range(40):
        bot.advance(0.05)
    done.set()
    t.join()
    assert not errors and all(math.isfinite(v) for v in bot.body.pose_world())


def test_a_house_with_a_drop_or_movers_is_refused():
    from sim.maps import build_world
    from sim.mujoco_body.robot import MujocoRobot
    w = build_world("starter_house")
    w.layout = [row.replace(".", "v", 1) if i == 2 else row for i, row in enumerate(w.layout)]
    with pytest.raises(ValueError, match="drop"):
        MujocoRobot(w, render=False)


# -- B-2's bars (recorded at 89029504f, results in evaluations/mujoco-3329/B2/) --

B2DIR = ROOT / "evaluations" / "mujoco-3329" / "B2"


def _b2(name):
    spec = importlib.util.spec_from_file_location(f"b2_{name}", B2DIR / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(B2DIR))
    spec.loader.exec_module(mod)
    return mod


def test_b1_not_met_numbers_recorded(recorded_gains):
    """B1's two contract failures, as recorded at kp 200 (`recorded_gains`):
    a turn_right(90) reads 120.4 once the placeholder PID's wind-up has run
    out; a turn_left(90) adds 1.9 mm of path. At the firmware's kp 20 see
    test_the_default_body_turns_in_place_at_the_firmware_gains."""
    from sim.maps.starter_house import build_starter_world
    from sim.mujoco_body.robot import MujocoRobot
    bot = MujocoRobot(build_starter_world())
    bot.turn_right(90)
    assert bot.get_odometry()["heading_deg"] == pytest.approx(120.39, abs=3.0)
    bot = MujocoRobot(build_starter_world())
    bot.turn_left(90)
    assert bot.get_odometry()["distance_m"] == pytest.approx(0.0019, abs=0.001)


def test_the_default_body_turns_in_place_at_the_firmware_gains():
    """3.402: at kp 20 the board PID's first step sits under THRESHOLD_PWM,
    so the verb's plan asks for the stall windows on simulated time
    (3.402.B); before that the verb ended 'stalled' after one step. The turn
    completes, the wheels winding up past it as at kp 200 (B1 still NOT MET:
    the strict xfails in tests/test_robot_contract.py)."""
    from sim.maps.starter_house import build_starter_world
    from sim.mujoco_body.robot import MujocoRobot
    bot = MujocoRobot(build_starter_world())
    assert bot.P.motor["pid_kp"] == 20.0
    assert bot.verb_plan("RIGHT", angle=90)["sim_stall_windows"] is True
    out = bot.turn_right(90)
    assert out.get("stopped_short") is None, out
    assert bot.get_odometry()["heading_deg"] == pytest.approx(129.22, abs=3.0)
    assert math.degrees(bot.body.pose_world()[2]) == pytest.approx(-35.1, abs=1.0)
    bot = MujocoRobot(build_starter_world())
    assert bot.turn_left(90).get("stopped_short") is None
    assert bot.get_odometry()["distance_m"] == pytest.approx(0.0013, abs=0.001)


B3_RECORDED = {"starter_house": 0.9632, "scaled_house": 0.9220}   # home 0.8265, complex 0.8519


@pytest.mark.parametrize("house", sorted(B3_RECORDED))
def test_b3_scan_agreement_recorded(house, recorded_gains):
    """B3 NOT MET (scaled, home, complex under 95 %): two of the four houses
    re-run and pinned; the raw points against the exact ray are 100 % here."""
    r = _b2("bars").scan_agreement(house)
    assert r["share"] == pytest.approx(B3_RECORDED[house], abs=0.005)
    assert r["information_raw_points_vs_exact_ray_share"] == pytest.approx(1.0, abs=0.001)


@pytest.mark.timing
def test_b6_real_time_factor():
    """B6 MET at RTF 11.7 (600 s, at 89029504f); a 30 s slice of the same wander keeps
    above the bar of 2 on any machine the suite runs on."""
    r = _b2("bars").survey_rtf(sim_s=30.0)
    assert r["rtf"] >= 2.0, r


# -- 3.329.B-3: A.4's ground truth and B4's sweep on the body -------------------

B3DIR = ROOT / "evaluations" / "mujoco-3329" / "B3"


def _b3(name):
    spec = importlib.util.spec_from_file_location(f"b3_{name}", B3DIR / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)          # no sys.path entry: B3's module names are generic
    return mod


def _robot_at(house, x, y, heading_deg):
    from sim.maps import build_world
    from sim.mujoco_body.robot import MujocoRobot
    w = build_world(house)
    w.x, w.y, w.theta = x, y, math.radians(heading_deg)
    return w, MujocoRobot(w, render=False)


def test_truth_t_is_where_the_first_contact_appears():
    """A.4's T: placed at T the Rover touches an obstacle (dist <= 0), placed
    0.1 mm short of it, it does not."""
    from sim.mujoco_body.truth import Truth
    from tests import footprint_sweep as fs
    x, y = fs.starts("starter_house", 1, 0)[0]
    _, bot = _robot_at("starter_house", x, y, 90)
    t = Truth(bot.body)
    for direction in (+1, -1):
        T = t.travel_to_contact(direction)
        assert 0.0 < T < t.cap
        t._fresh()
        sd = t.scratch
        R = sd.xmat[bot.body.chassis_id].reshape(3, 3)
        n = math.hypot(R[0, 0], R[1, 0])
        ux, uy = direction * R[0, 0] / n, direction * R[1, 0] / n
        x0, y0 = float(sd.qpos[t.qx]), float(sd.qpos[t.qx + 1])
        t._place(x0, y0, ux, uy, T)
        assert t._touching()
        t._place(x0, y0, ux, uy, T - 0.0001)
        assert not t._touching()


def test_truth_on_walls_agrees_with_the_grid_truth():
    """On the walls the MuJoCo house's boxes are the grid's cells and the
    Rover's outline is the URDF's: A.4's T and G match footprint_sweep's
    exact polygon truth to a millimetre (measured: to 0.1 mm)."""
    from sim.mujoco_body.truth import Truth
    from tests import footprint_sweep as fs
    checked = 0
    for house in ("starter_house", "scaled_house"):
        for x, y in fs.starts(house, 2, 0):
            for h in (0, 135, 270):
                w, bot = _robot_at(house, x, y, h)
                t = Truth(bot.body)
                for d in (+1, -1):
                    T, G, P = t.measure(d)
                    Tg, Gg, _ = fs.truth(w, d)
                    assert P == 0.0
                    assert T == pytest.approx(Tg, abs=0.1)
                    assert G == pytest.approx(min(Gg, t.cap * 100), abs=0.1)
                    checked += 1
    assert checked == 24


B4_RECORDED = [   # (house, x, y, heading, dir, T_after_move cm), b4-runs-main@40.json at 3f2b105c9
    ("starter_house", 6.735, 3.5649, 225, -1, 18.7812),      # the sweep's worst of 5,760
    ("scaled_house", 4.2323, 4.3963, 60, -1, 18.8438),
]


@pytest.mark.parametrize("case", B4_RECORDED, ids=lambda c: f"{c[0]}-{c[3]}")
def test_b4_worst_runs_recorded(case, recorded_gains):
    """B4 MET: the footprint sweep on this body (40 starts a house, 5,760
    runs) had no run under 18 cm of travel-to-contact after a move, no
    contact, no penetration, progress 98.4 %. Its two worst runs re-run and
    pinned (starts as recorded, to 4 places)."""
    import tests.footprint_sweep as fs
    b4 = _b3("b4_sweep")
    house, x, y, h, d, T = case
    sx, sy = min(fs.starts(house, 40, 0), key=lambda p: math.hypot(p[0] - x, p[1] - y))
    assert math.hypot(sx - x, sy - y) < 1e-3, "footprint_sweep's seeded starts moved: re-measure B4"
    r = b4.run(house, sx, sy, h, d)
    assert r["T_after_move"] >= fs.T_BAR_CM
    assert r["T_after_move"] == pytest.approx(T, abs=0.3)
    assert r["contact_steps"] == 0 and r["max_P"] == 0.0


def test_b4_the_instrument_sees_an_unvetted_run_fail():
    """The control: with no vet the same command drives into the wall, and
    the truth sees it (T 0, contact steps, a gap of 0)."""
    import tests.footprint_sweep as fs
    b4 = _b3("b4_sweep")
    x, y = fs.starts("starter_house", 1, 0)[0]
    r = b4.run("starter_house", x, y, 90, +1, clamp=False)
    assert r["T_after_move"] < fs.T_BAR_CM and r["min_G"] == 0.0 and r["contact_steps"] > 0
    vetted = b4.run("starter_house", x, y, 90, +1)
    assert vetted["T_after_move"] >= fs.T_BAR_CM and vetted["contact_steps"] == 0


def test_b4_lag_variant_not_met_recorded(recorded_gains):
    """The lagged variant (readings 3 periods old plus the scan's own age,
    ~250-350 ms from code, not 3.36 criterion 8's 150 ms): NOT MET,
    4 of 5,760 runs under 18 cm, all reverse, none touching. Its worst run
    re-run and pinned: 17.86 cm (19.0 cm on fresh readings, the same start)."""
    import tests.footprint_sweep as fs
    b4 = _b3("b4_sweep")
    x, y = 15.7085, 4.7452
    sx, sy = min(fs.starts("scaled_house", 40, 0), key=lambda p: math.hypot(p[0] - x, p[1] - y))
    assert math.hypot(sx - x, sy - y) < 1e-3, "footprint_sweep's seeded starts moved: re-measure B4"
    r = b4.run("scaled_house", sx, sy, 240, -1, lag=b4.LAG)
    assert r["T_after_move"] == pytest.approx(17.86, abs=0.3)
    assert r["T_after_move"] < fs.T_BAR_CM and r["contact_steps"] == 0


def test_b7_survey_recorded():
    """B7 MET (b7/b7.json at 746ea0825): one explore survey through the
    brain's HTTP API on `ROBOT_MODE=mujoco` with nav2, ended on its own
    `exhausted` in 1,850 s, 46.95 m of ground-truth path, the wheels moving,
    at a valid load (max 3.37). The record is pinned; the live run needs the
    ROS container (`b7_survey.py`)."""
    import json
    r = json.loads((B3DIR / "b7" / "b7.json").read_text())
    assert r["B7_met"] and r["load_valid"] and r["stuck"] is None
    assert all(r["verdict"].values())
    assert r["outcome"] == "exhausted" and r["elapsed_s"] == pytest.approx(1850.0, abs=1.0)
    assert r["path_m"] == pytest.approx(46.95, abs=0.01)
    assert r["moving_ticks"] == 24049 and r["load1_max"] == pytest.approx(3.37)


# --- 3.329.B-4: the lag finding taken apart (results/b4-lag/, the section's Log) ---

B4LAG = B3DIR / "results" / "b4-lag"


def _b4lag_record():
    import json
    return json.loads((B4LAG / "b4-lag.json").read_text())


def test_b4lag_instant_scan_is_the_body_scan_at_rest():
    """The instrument for L: the scan cast whole now equals the body's own
    revolution when nothing moves (so the instant variant changes only the
    scan's age, not its geometry or binning)."""
    import tests.footprint_sweep as fs
    from sim.maps import build_world
    from sim.mujoco_body.robot import MujocoRobot
    lag = _b3("b4_lag")
    x, y = fs.starts("scaled_house", 1, 0)[0]
    w = build_world("scaled_house")
    w.x, w.y, w.theta, w.pan = x, y, 0.3, 0.0
    r = MujocoRobot(w, render=False)
    r.advance(0.3)
    a, b = r.get_scan()["ranges_m"], lag.instant_scan(r)["ranges_m"]
    assert len(a) == len(b) and [p is None for p in a] == [q is None for q in b]
    assert max(abs(p - q) for p, q in zip(a, b) if p is not None) == 0.0


def test_b4lag_A_age_at_the_vet_recorded():
    """A, A1 CONFIRMED as amended (history-full vets: 250-300 ms); NOT
    CONFIRMED under the original wording (start-up vets included: 100-300 ms,
    n=93). The amendment, before its run, followed a probe not kept:
    B-3's 4 failing runs reproduce (within 0.025 cm) and their vets read
    readings 250-300 ms old -- 150 ms of periods plus the scan's own 100-150 ms;
    the start-up vets 100-200 ms. The 200 sampled runs: 100-300 ms, none
    under 18 cm (worst 18.19). S1: SENSOR_STALE_S (0.15 s) does NOT admit
    the 0.30 s total."""
    from sim.body_client import SENSOR_STALE_S
    lag = _b3("b4_lag")
    j = lag.judge()
    assert j["A_reproduced"]["ok"] and j["A_reproduced"]["max_dT_cm"] <= 0.03
    a1 = j["A1"]
    assert a1["confirmed"]
    assert a1["failing_min_s"] == pytest.approx(0.25) and a1["failing_max_s"] == pytest.approx(0.30)
    assert a1["failing_scan_part_s"] == [0.1, 0.15] and a1["failing_startup_min_s"] == pytest.approx(0.1)
    assert not a1["original_wording_confirmed"] and a1["failing_all_n"] == 93
    assert a1["failing_all_max_s"] == pytest.approx(0.30)
    assert SENSOR_STALE_S == 0.15
    assert not j["S1"]["admits"] and j["S1"]["max_total_age_s"] == pytest.approx(0.30)
    s = _b4lag_record()["age"]["sample"]
    assert s["runs"] == 200 and s["under_18"] == 0 and s["worst_T_after_move_cm"] == pytest.approx(18.19)


def test_b4lag_A_worst_run_age_live(recorded_gains):
    """B-3's worst lagged run re-run with the age recorded: 17.86 cm, and the
    vet that set it read a reading 300 ms old (150 ms of it the scan's own)."""
    lag = _b3("b4_lag")
    r = lag.run_one("scaled_house", 15.7085, 4.7452, 240, -1, "aged", 3)
    assert r["T_after_move"] == pytest.approx(17.86, abs=0.05)
    assert r["age_at_worst_s"] == pytest.approx(0.30) and r["scan_part_at_worst_s"] == pytest.approx(0.15)


def test_b4lag_L1_met_recorded():
    """L1 MET: readings exactly 3 periods (150 ms) old with no age of their
    own, the full sweep: 0 of 5,760 under 18 cm, worst 18.01 cm (thin), bars
    2-4 met. So B-3's failure needs the scan's own age (and its per-point
    skew) on top; this does not clear the body's real, aged scan."""
    r = _b4lag_record()["instant3@40"]
    assert r["runs"] == 5760 and r["under_18"] == 0
    assert r["verdicts"]["1 stopping distance"]["met"]
    assert all(v["met"] for k, v in r["verdicts"].items() if not k.startswith("1 "))   # bars 2-4
    assert r["worst_T_after_move_cm"] == pytest.approx(18.01)
    assert r["age_at_worst_s"]["max"] == pytest.approx(0.15)
    assert _b3("b4_lag").judge()["L1"]["met"]


def test_b4lag_L_worst_run_live(recorded_gains):
    """L's worst run re-run: the same start B-3's lagged setup took to
    17.86 cm holds 18.11 cm at 150 ms; L's worst (starter_house) 18.01 cm."""
    lag = _b3("b4_lag")
    r = lag.run_one("scaled_house", 15.7085, 4.7452, 240, -1, "instant", 3)
    assert r["T_after_move"] == pytest.approx(18.11, abs=0.05) and r["age_at_worst_s"] == pytest.approx(0.15)
    r = lag.run_one("starter_house", 3.3733, 2.6415, 15, -1, "instant", 3)
    assert r["T_after_move"] == pytest.approx(18.01, abs=0.05) and r["T_after_move"] >= 18.0


def test_b4lag_page_is_what_its_records_build():
    """The committed page matches its records (review): rebuild it after a run."""
    page = _b3("b4_lag_page")
    assert page.PAGE.read_text() == page.render()


@pytest.mark.parametrize("name,worst,under", [
    ("curve-instant-0@10", 18.77, 0), ("curve-instant-1@10", 18.77, 0),
    ("curve-instant-2@10", 18.25, 0), ("curve-instant-3@10", 18.13, 0),
    ("curve-instant-4@10", 17.70, 17), ("curve-instant-6@10", 17.28, 70),
    ("curve-instant-8@10", 16.71, 110),
    ("curve-aged-0@10", 18.84, 0), ("curve-aged-1@10", 18.51, 0), ("curve-aged-2@10", 18.27, 0),
    ("curve-aged-3@10", 17.90, 1), ("curve-aged-4@10", 17.71, 5)])
def test_b4lag_C_curve_recorded(name, worst, under):
    """C: margin against age, 1,440 runs a point: the bar lies between 150
    and 200 ms of age at the vet; nothing touched at any age."""
    r = _b4lag_record()[name]
    assert r["runs"] == 1440 and r["worst_T_after_move_cm"] == pytest.approx(worst)
    assert r["under_18"] == under and r["runs_with_contact_steps"] == 0


def test_b4lag_C_instant3_is_L_prefix():
    """The curve's 3-period instant point is L's first 10 starts, run for run."""
    import gzip
    import json

    def load(n):
        with gzip.open(B4LAG / f"runs-{n}.json.gz", "rt") as f:
            return json.load(f)
    key = lambda r: (r["house"], r["x"], r["y"], r["heading"], r["dir"])  # noqa: E731
    full = {key(r): r["T_after_move"] for r in load("instant3@40")}
    part = load("curve-instant-3@10")
    assert len(part) == 1440 and all(full[key(r)] == r["T_after_move"] for r in part)
