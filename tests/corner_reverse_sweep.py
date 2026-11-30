# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/corner_reverse_sweep.py

The instrument for `docs/plans/ros-alignment/3.253-corner-reverse.md`: 3.248's
corner escape (`tests/covered_floor_sweep.py`) under what the Rover has and
3.248's harness did not --

* the D500's real timing (`tests/footprint_sweep.py`'s `_LidarTimed`: every
  point cast at its own instant, decoded by `robot/lidar_ld19.py`, 0-100 ms
  old when read);
* a person's D-pad run-in (nudges of 10-20 cm, 5-25 deg turns between) on a
  fresh track, as after the stack restart of 2026-11-30;
* the motor board's odometry (`HardwareRobot` over `sim/fake_esp32.py`).

3.256 (`docs/plans/ros-alignment/3.256-corner-legs.md`): `driver="brain"`
asks the REVERSE as the robot server does for the brain (up to
`LINE_UP_LEGS` legs, the user's D2); `driver="person"` as for the twin's
D-pad tap (speed 50, duration 0.5, one leg, the user's D1).

**Judged on ground truth** (CLAUDE.md section 6): the gap is
`tests/footprint_sweep.py`'s, off the house's cells; "outside" is against the
outlines the body truly occupied (`covered_floor_sweep.outside_cm`).
"""
import math
import random
import time

from robot.retrace import LINE_UP_LEGS
from robot.safety import SafetyController, SafetyViolation
from sim.grid_world import GridWorld
from sim.mock_robot import MockRobot, WHEEL_RADIUS_M
from tests import covered_floor_sweep as cfs
from tests import footprint_sweep as fs

CELL_CM = fs.CELL_CM
# Criteria (written before the run, the section file).
N_STARTS = 24
G_BAR_CM = fs.G_BAR_CM          # 2, 3: no contact
BACK_MIN_CM = 15.0              # 2, 3, 4: the back-out moves at least this
OUTSIDE_BAR_CM = 2.5            # 2: never farther outside floor it truly covered
CREEP_SPEED = 5                 # brain/explore.py's CREEP_SPEED: its escape's second try
PERSON_BACK_MIN_CM = 10.0       # 3.256 criterion 3: a person's REVERSE after one turn
PERSON_ASK = {"speed": 50, "duration": 0.5}    # the twin's tap (robot/server.py's ActionRequest)
# A room 2.4 m x 1.5 m for the D-pad run-in, aimed at a corner.
ROOM = ["##########",
        "#........#",
        "#........#",
        "#........#",
        "#........#",
        "#........#",
        "##########"]


class _Clocked:
    """Time passing on whichever body the run is on: the in-process sim
    advances its world a period at a time (and, timed, its lidar); a fake
    board runs on the wall clock."""

    def __init__(self, mock, wall: bool):
        self.mock, self.wall = mock, wall

    def tick(self):
        if self.wall:
            time.sleep(fs.PERIOD_S)
        else:
            self.mock.advance(fs.PERIOD_S)


def _drive(safety, robot, world, clock, cm, speed=fs.SPEED_M_S):
    """FORWARD through the wheel loop's vet until `cm` moved or refused."""
    w = speed / WHEEL_RADIUS_M
    x0, y0 = world.x, world.y
    for _ in range(int(20.0 / fs.PERIOD_S)):
        if math.hypot(world.x - x0, world.y - y0) * CELL_CM >= cm:
            break
        left, right, _ = safety.vet_wheel_velocity(w, w)
        if left == 0 and right == 0:
            break
        robot.set_wheel_velocity(left, right)
        clock.tick()
    robot.set_wheel_velocity(0.0, 0.0)
    return math.hypot(world.x - x0, world.y - y0) * CELL_CM


def _turn(safety, robot, world, clock, deg):
    """A pivot through the wheel loop's vet; `deg` > 0 counter-clockwise."""
    wheels = robot.get_wheel_state()
    wp = 0.6 * wheels["track_width_m"] / 2 / WHEEL_RADIUS_M
    t0, sgn = world.theta, (1 if deg > 0 else -1)
    for _ in range(400):
        if abs((world.theta - t0 + math.pi) % (2 * math.pi) - math.pi) >= math.radians(abs(deg)):
            break
        left, right, _ = safety.vet_wheel_velocity(-sgn * wp, sgn * wp)
        if left == 0 and right == 0:
            break
        robot.set_wheel_velocity(left, right)
        clock.tick()
    robot.set_wheel_velocity(0.0, 0.0)
    return math.degrees((world.theta - t0 + math.pi) % (2 * math.pi) - math.pi)


def run(seed: int, approach: str = "straight", lidar: bool = False,
        firmware: str = None, creep: bool = False, driver: str = "brain") -> dict:
    """One corner. `approach` "straight" is 3.248's start (`corner_start`);
    "dpad" a person's nudged run-in toward a corner of `ROOM`. `lidar`: the
    D500's timing. `firmware` "stock" or "fork": the body is `HardwareRobot`
    over the fake board (wall clock). `creep`: explore's order -- a REVERSE at
    speed 50, then one at `CREEP_SPEED` if it did not back out `BACK_MIN_CM`."""
    rng = random.Random(3253_000 + seed)
    if approach == "straight":
        st = cfs.corner_start(seed)
        world = GridWorld(list(cfs.LAYOUT), {}, x=st["x"], y=st["y"],
                          theta=math.radians(st["yaw0_deg"]))
    else:
        world = GridWorld(list(ROOM), {}, x=rng.uniform(3.0, 4.0), y=rng.uniform(3.0, 4.0),
                          theta=math.radians(rng.uniform(-40, -20)))
    mock = MockRobot(world, render=False)
    board = None
    clock = _Clocked(mock, wall=firmware is not None)
    if firmware is not None:
        from robot.hardware_robot import HardwareRobot
        from sim.fake_esp32 import FakeEsp32
        board = FakeEsp32(mock, firmware=firmware)
        robot = HardwareRobot(board.path, sensors=mock)
        time.sleep(0.3)                       # the board reads the host's set-up
    elif lidar:
        robot = fs._LidarTimed(mock)
        real = mock.advance

        def advance(dt):
            robot.record()
            real(dt)
        mock.advance = advance
    else:
        robot = mock
    try:
        safety = SafetyController(robot, 20.0, self_box_cm=cfs.ROVER_BOX)
        if lidar and firmware is None:
            # The post-line-up wait (3.253) on the simulator's clock: time
            # passes at rest, the lidar turning, the body still.
            safety.settle_clock = lambda: robot.t
            safety.settle_sleep = lambda _dt: mock.advance(fs.PERIOD_S)
        truth = cfs._Truth(mock, world)
        x0, y0 = world.x, world.y
        if approach == "straight":
            _drive(safety, robot, world, clock, 999)
            final = st["turn_deg"]
        else:
            for _ in range(12):
                if _drive(safety, robot, world, clock, rng.uniform(10, 20)) < 2.0:
                    break
                _turn(safety, robot, world, clock, rng.uniform(5, 25) * rng.choice((+1, -1)))
            final = rng.uniform(10, 45) * rng.choice((+1, -1))
        in_cm = math.hypot(world.x - x0, world.y - y0) * CELL_CM
        turned = _turn(safety, robot, world, clock, final)
        mark = len(truth.poses)
        gap_before, truth.min_gap = truth.min_gap, math.inf
        xr, yr = world.x, world.y
        refusals, legs = [], []
        asks = ([dict(PERSON_ASK, legs=1)] if driver == "person" else
                [{"speed": sp, "duration": 1.0, "legs": LINE_UP_LEGS}
                 for sp in ((50, CREEP_SPEED) if creep else (50,))])
        for ask in asks:
            try:
                out = safety.check_and_execute("REVERSE", line_up=True, **ask)
                legs.append(out.get("legs", 1) if isinstance(out, dict) else 1)
            except SafetyViolation as e:
                refusals.append(str(e))
                legs.append(0)
            if math.hypot(world.x - xr, world.y - yr) * CELL_CM >= BACK_MIN_CM:
                break
        back = math.hypot(world.x - xr, world.y - yr) * CELL_CM
        esc = truth.poses[mark:]
        turned_esc = sum(abs((b[2] - a[2] + math.pi) % (2 * math.pi) - math.pi)
                         for a, b in zip(esc, esc[1:]))
        return {"seed": seed, "in_cm": in_cm, "turned_deg": turned, "back_cm": back,
                "min_gap_cm": min(gap_before, truth.min_gap),
                "escape_gap_cm": truth.min_gap if truth.min_gap != math.inf else None,
                "outside_cm": cfs.outside_cm(truth.poses[:mark], truth.poses[mark:]),
                "legs": legs, "escape_turned_deg": math.degrees(turned_esc),
                "refusals": refusals}
    finally:
        if board is not None:
            robot.close()
            board.close()


def sweep(n: int = N_STARTS, max_seeds: int = 200, **kw) -> list:
    """The first `n` starts; a straight start must drive in at least
    `covered_floor_sweep.IN_MIN_CM` (3.248's rule: a shorter one tests
    nothing), so both arms get 3.248's 24 starts."""
    runs = []
    for s in range(max_seeds):
        if len(runs) == n:
            break
        r = run(s, **kw)
        if kw.get("approach", "straight") == "straight" and r["in_cm"] < cfs.IN_MIN_CM:
            continue
        runs.append(r)
    return runs


def summary(runs: list, back_min_cm: float = BACK_MIN_CM) -> dict:
    gaps = [r["escape_gap_cm"] for r in runs if r["escape_gap_cm"] is not None]
    return {"n": len(runs), "backed": sum(r["back_cm"] >= back_min_cm for r in runs),
            "back_min_cm": round(min(r["back_cm"] for r in runs), 1),
            "gap_min_cm": round(min(gaps), 2) if gaps else None,
            "outside_max_cm": round(max(r["outside_cm"] for r in runs), 2),
            "legs_max": max((sum(r.get("legs", [])) for r in runs), default=0),
            "turned_max_deg": round(max(r.get("escape_turned_deg", 0.0) for r in runs), 1)}


if __name__ == "__main__":       # pragma: no cover - printed by hand
    import sys
    kw = dict(a.split("=") for a in sys.argv[1:])
    kw = {k: (v == "1" if k in ("lidar", "creep") else v) for k, v in kw.items()}
    runs = sweep(**kw)
    for r in runs:
        print({k: (round(v, 2) if isinstance(v, float) else v) for k, v in r.items()
               if k != "refusals"}, [x[:160] for x in r["refusals"]])
    print(kw, summary(runs))
