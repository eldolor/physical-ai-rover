# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/tilt_sweep.py -- the instrument for 3.247
(`docs/plans/ros-alignment/3.247-tilt-guard.md`): does the tilt guard stop
the Rover before its centre of mass passes an edge, and how often does it
stop it for nothing?

**The truth shares no code with the rule.** A **fall** is the simulated
chassis' centre of mass (`ChassisTilt.com_xy()`, which carries the pitch)
over a `v` cell of the layout. The guard reads only `get_attitude()`, the
IMU through the host's filter.

**The car's delays, which the sim body does not have.** The loop is the
wheel loop's: `vet_wheel_velocity()` every `PERIOD_S`, then the wheels.
Between the vet and the wheels: `ACT_LAG_S` of actuator chain, then the
speed changes at most `DECEL_M_S2` (the safety layer's own placeholder
braking, 6.9 (d)). The IMU arrives every 50 ms (`sim/mock_robot.py`'s
`IMU_PERIOD_S`, the board's frame rate). Noise is on.

The guard's back-off is driven as the robot server drives it
(`TiltGuard.backoff_command()`), vetted the same way.
"""

from __future__ import annotations

import math
import random
from collections import deque

from robot.safety import SafetyController
from robot.tilt_guard import BACKING, HOLDING, TiltGuard
from sim.chassis_tilt import (CABLE, DRIVE_ACCEL_MAX_M_S2, THRESHOLD, BodyParams, add_bump,
                               add_doormat)
from sim.grid_world import GridWorld
from sim.mock_robot import WHEEL_RADIUS_M, MockRobot

CELL_M = 0.30
PERIOD_S = 0.05
SUB = 5                         # wheel updates per period (10 ms)
ACT_LAG_S = 0.10                # robot/safety.py LIVE_REACT_S less the period
DECEL_M_S2 = 0.5                # robot/safety.py DECEL_M_S2 [PLACEHOLDER]
SPEEDS = (0.05, 0.1, 0.2, 0.3, 0.4, 0.6)
BODIES = {
    "nominal": BodyParams(),
    "com_back": BodyParams(com_x_m=-0.02),
    "com_fwd": BodyParams(com_x_m=0.02),
    "stiff": BodyParams(travel_m=0.002),
}
ROOM = 24
EDGE_ROW = 14                   # drop cells from this row down (y = 4.2 m)
EDGE_Y_M = EDGE_ROW * CELL_M


def layout_of(kind: str) -> list:
    rows = []
    for y in range(ROOM):
        row = []
        for x in range(ROOM):
            if x in (0, ROOM - 1) or y in (0, ROOM - 1):
                row.append("#")
            elif y >= EDGE_ROW and kind in ("edge", "threshold_edge"):
                row.append("v")
            elif y >= EDGE_ROW and kind == "corner" and x >= 12:
                row.append("v")
            else:
                row.append(".")
        rows.append("".join(row))
    return rows


def _fell(robot, world) -> bool:
    x, y = robot.com_xy_m()
    cx, cy = math.floor(x / CELL_M), math.floor(y / CELL_M)
    return world.layout[cy][cx] == "v"


def _wheel_over(robot, world) -> bool:
    """3.315: any wheel's hub over a drop cell (ground truth)."""
    ch = robot.chassis
    c, s = math.cos(world.theta), math.sin(world.theta)
    lx, ly = s, -c
    x, y = world.x * CELL_M, world.y * CELL_M
    for bx, by in ch.wheels:
        hx, hy = x + bx * c + by * lx, y + bx * s + by * ly
        cx, cy = math.floor(hx / CELL_M), math.floor(hy / CELL_M)
        if 0 <= cy < len(world.layout) and 0 <= cx < len(world.layout[cy]) \
                and world.layout[cy][cx] == "v":
            return True
    return False


def _lead_axle_over_m(robot, world, direction: int) -> float:
    """3.353.D: how far the leading axle's centre (the front axle driving
    forward, the rear one reversing) is past a straight edge's line
    (`EDGE_Y_M`, the drops toward +y), metres; negative before it. Ground
    truth: the sim's pose and the body's axles, never the guard."""
    axles = robot.chassis.p.axle_x_m
    ax = max(axles) if direction > 0 else min(axles)
    return world.y * CELL_M + ax * math.sin(world.theta) - EDGE_Y_M


def _edge_gap_m(robot, world) -> float:
    """The centre of mass's distance to the nearest drop cell, metres."""
    x, y = robot.com_xy_m()
    best = math.inf
    cx, cy = math.floor(x / CELL_M), math.floor(y / CELL_M)
    for j in range(cy - 3, cy + 4):
        for i in range(cx - 3, cx + 4):
            if 0 <= j < len(world.layout) and 0 <= i < len(world.layout[0]) and world.layout[j][i] == "v":
                x0, y0 = i * CELL_M, j * CELL_M
                best = min(best, math.hypot(max(x0 - x, 0.0, x - x0 - CELL_M),
                                            max(y0 - y, 0.0, y - y0 - CELL_M)))
    return best


class Car:
    """A MockRobot behind the car's actuator: lag, then bounded braking."""

    def __init__(self, robot, decel=None):
        self.robot = robot
        self.decel = DECEL_M_S2 if decel is None else decel
        self.v = 0.0
        self.w = 0.0
        self.queue = deque([(0.0, 0.0)] * int(round(ACT_LAG_S / PERIOD_S)))
        # 3.261 amendment 2: this car already shapes the body's speed (its
        # lag and bounded braking), so the chassis feels exactly that: braking
        # as hard as the car's (at least the board's placeholder ramp) and no
        # second lag on top.
        robot.chassis.accel_max_m_s2 = max(DRIVE_ACCEL_MAX_M_S2, self.decel)
        robot.chassis.lag_s = 0.0

    def command(self, left: float, right: float) -> None:
        r = WHEEL_RADIUS_M
        self.queue.append(((left + right) / 2.0 * r, (right - left) * r))

    def run_period(self) -> None:
        v_goal, w_goal = self.queue.popleft()
        h = PERIOD_S / SUB
        for _ in range(SUB):
            dv = v_goal - self.v
            step = self.decel * h
            self.v += max(-step, min(step, dv))
            self.w = w_goal
            r = WHEEL_RADIUS_M
            self.robot.set_wheel_velocity((self.v - self.w / 2.0) / r, (self.v + self.w / 2.0) / r)
            self.robot.advance(h)


def run(kind: str, body: str, speed: float, angle_deg: float, seed: int,
        direction: int = 1, guard: bool = True, max_travel_m: float = 1.0,
        bump: str = None, trip_m: float = None, decel: float = None,
        depth_m: float = None, extra: tuple = None, axle: bool = False) -> dict:
    """One approach. `kind`: edge, corner, threshold_edge or flat (with
    `bump` laid across the path). The robot starts 0.35-0.55 m (CoM) from
    the edge, heading `angle_deg` off square toward it (`direction` -1:
    backing toward it; `depth_m`: the drop's depth, 3.315's C3, else the
    chassis model's DROP_DEPTH_M; `extra`: 3.315's stress strips,
    `_lay_extra()`; `axle`: 3.353.D's ground-truth fields, off so the rows
    other steps pin stay as recorded)."""
    rng = random.Random(seed)
    world = GridWorld(layout_of("flat" if kind == "flat" else kind), {"room": set()})
    world.bumps = []
    world.drop_depth_m = depth_m
    start_gap = 0.35 + 0.2 * rng.random()
    a = math.radians(angle_deg) * (1 if rng.random() < 0.5 else -1)
    # The path's direction of travel: toward +y (south) for an edge.
    if kind == "corner":
        tx, ty = 12 * CELL_M, EDGE_Y_M
        travel = math.radians(45.0) + a          # toward the corner, diagonally
        travel_dir = (math.cos(travel), math.sin(travel))
        x0, y0 = tx - travel_dir[0] * (start_gap + 0.05), ty - travel_dir[1] * (start_gap + 0.05)
    else:
        travel = math.pi / 2 + a
        travel_dir = (math.cos(travel), math.sin(travel))
        x0 = 3.0 + 1.0 * rng.random()
        y0 = EDGE_Y_M - start_gap
    if kind == "threshold_edge":
        add_bump(world, (0.3, EDGE_Y_M - 0.10), (6.9, EDGE_Y_M - 0.10), **_bump_args(THRESHOLD))
    if kind == "flat" and bump:
        by = EDGE_Y_M
        if bump == "doormat":
            add_doormat(world, (0.3, by + 0.30), (6.9, by + 0.30))
        else:
            spec = THRESHOLD if bump == "threshold" else CABLE
            add_bump(world, (0.3, by), (6.9, by), **_bump_args(spec))
    if extra:
        _lay_extra(world, extra, x0, y0, travel, direction)
    heading = travel if direction > 0 else travel + math.pi
    world.x, world.y, world.theta = x0 / CELL_M, y0 / CELL_M, heading
    robot = MockRobot(world, render=False, drop_sensor=False, imu_noise=True,
                      imu_seed=seed, body_params=BODIES[body])
    safety = SafetyController(robot, 20.0)
    kw = {} if trip_m is None else {"trip_drop_m": trip_m}
    tilt = TiltGuard(robot, **kw) if guard else None
    safety.tilt = tilt
    car = Car(robot, decel)
    w = direction * speed / WHEEL_RADIUS_M
    fell = False
    min_gap = math.inf
    wheel_over = None           # 3.315: None, or whether the guard had tripped when a hub went over
    tripped_gap = None
    lead_over = -math.inf       # 3.353.D: the leading axle's farthest point past the edge
    ticks = 0
    start = (world.x, world.y)
    held_ticks = 0
    max_ticks = int((max_travel_m / max(speed, 0.01) + 6.0) / PERIOD_S)
    while ticks < max_ticks:
        ticks += 1
        cmd = (w, w)
        if tilt is not None:
            back = tilt.backoff_command(robot.get_wheel_state())
            if back is not None:
                cmd = back
            elif tilt.state == HOLDING:
                cmd = (0.0, 0.0)
        left, right, _ = safety.vet_wheel_velocity(*cmd) if cmd != (0.0, 0.0) else (0.0, 0.0, None)
        if tilt is not None and tripped_gap is None and tilt.state in (BACKING, HOLDING):
            tripped_gap = _edge_gap_m(robot, world)
        car.command(left, right)
        car.run_period()
        if axle and kind == "edge":
            lead_over = max(lead_over, _lead_axle_over_m(robot, world, direction))
        if kind != "flat":
            min_gap = min(min_gap, _edge_gap_m(robot, world))
            if wheel_over is None and _wheel_over(robot, world):
                wheel_over = bool(tilt and tilt.trips)        # tripped before a hub went over?
            if _fell(robot, world) or robot.chassis.fallen:     # gone over: a fall too
                fell = True
                break
        travelled = math.hypot(world.x - start[0], world.y - start[1]) * CELL_M
        if tilt is not None and tilt.state == HOLDING and abs(car.v) < 1e-6:
            held_ticks += 1
            if held_ticks > 4:
                break
        if tilt is None or tilt.state not in (BACKING, HOLDING):
            if travelled >= max_travel_m:
                break
    out = {"kind": kind, "body": body, "speed": speed, "angle": angle_deg, "seed": seed,
           "decel": car.decel, "travel_cm": round(travelled * 100, 1),
           "direction": direction, "guard": guard, "bump": bump, "fell": fell,
           "tripped": bool(tilt and tilt.trips),
           "trips": tilt.trips if tilt else 0,
           "tripped_gap_cm": None if tripped_gap is None else round(tripped_gap * 100, 1),
           "min_gap_cm": None if min_gap == math.inf else round(min_gap * 100, 1),
           "hub_over": wheel_over is not None, "tripped_before_hub_over": wheel_over,
           "state": tilt.state if tilt else None}
    if axle:
        out["lead_axle_over_cm"] = None if lead_over == -math.inf else round(lead_over * 100, 2)
    if tilt is not None and tilt.trips and not fell:
        if axle:
            out["hub_over_at_end"] = _wheel_over(robot, world)     # 3.353.D: after the back-off
        out.update(_after_trip(robot, world, safety, tilt))
    return out


def _bump_args(spec: dict) -> dict:
    return {"width_m": spec["width_m"], "height_m": spec["height_m"], "kind": spec["kind"]}


def _after_trip(robot, world, safety, tilt) -> dict:
    """T3: how far it backed off, where the CoM ended, and the hold."""
    backed = tilt._backed_m
    gap = _edge_gap_m(robot, world)
    w = 0.2 / WHEEL_RADIUS_M
    refused = all(safety.vet_wheel_velocity(*c)[:2] == (0.0, 0.0)
                  for c in ((w, w), (-w, -w), (-w, w)))
    tilt.clear()
    fwd_after = safety.vet_wheel_velocity(w, w)[0] > 0
    return {"backed_cm": round(backed * 100, 1), "end_gap_cm": round(gap * 100, 1),
            "held_refuses_all": refused, "forward_after_clear": fwd_after}


# ---------------- the sweeps ----------------

def edge_args(bodies=tuple(BODIES), speeds=SPEEDS, n=8, guard=True, decel=None,
              kinds=("edge", "corner", "threshold_edge")):
    out = []
    for body in bodies:
        for speed in speeds:
            for kind, angles in (("edge", (0, 20, 40, 60)), ("corner", (0,)),
                                 ("threshold_edge", (0,))):
                if kind not in kinds:
                    continue
                for angle in angles:
                    for seed in range(n):
                        out.append((kind, body, speed, angle, seed, 1, guard, None, decel))
    return out


def reverse_args(bodies=tuple(BODIES), speeds=(0.05, 0.1), n=8):
    out = []
    for body in bodies:
        for speed in speeds:
            for angle in (0, 20, 40):
                for seed in range(n):
                    out.append(("edge", body, speed, angle, seed, -1, True))
    return out


def bump_args(bodies=tuple(BODIES), speeds=(0.1, 0.2, 0.3, 0.4, 0.6), n=6):
    out = []
    for body in bodies:
        for speed in speeds:
            for bump in ("threshold", "doormat", "cable"):
                for angle in (0, 20, 45):
                    for seed in range(n):
                        out.append(("flat", body, speed, angle, seed, 1, True, bump))
    return out


def one(args):
    kind, body, speed, angle, seed, direction, guard = args[:7]
    bump = args[7] if len(args) > 7 else None
    decel = args[8] if len(args) > 8 else None
    travel = args[9] if len(args) > 9 else (1.2 if kind == "flat" else 1.0)
    return run(kind, body, speed, angle, seed, direction, guard, travel, bump, decel=decel)


def level_args(minutes=60, seg_s=10.0, speeds=(0.1, 0.2, 0.3)):
    """Level floor, noise on: `minutes` of driving in `seg_s` runs (each a
    start and a stop), at the speeds in turn."""
    n = int(minutes * 60 / seg_s)
    return [("flat", "nominal", speeds[i % len(speeds)], 0, 1000 + i, 1, True, None, None,
             speeds[i % len(speeds)] * seg_s) for i in range(n)]


def mission(args):
    """T5: one rule-based mission through `MissionRunner`, the tilt guard on
    the agent's controller (where the robot server's would sit) or not,
    IMU noise on, level floor."""
    from control.mission_runner import MissionRunner
    from sim.maps import build_world
    from sim.mock_world import MockWorld
    from tests.approach_sweep import MAX_STEPS, MAX_TICKS, MISSION_LIMIT_S
    house, x, y, heading, target, guard = args
    world = build_world(house)
    world.x, world.y, world.theta = x, y, math.radians(heading - 90)
    robot = MockRobot(world, render=False, imu_noise=True, imu_seed=7)
    runner = MissionRunner(robot, policy="frontier", max_steps=MAX_STEPS, world=MockWorld(world),
                           mission_time_limit_s=MISSION_LIMIT_S, clock=lambda: world.sim_time,
                           idle=robot.pass_time, target_object=target)
    tilt = TiltGuard(robot) if guard else None
    runner.agent.safety.tilt = tilt
    runner.start()
    ticks = 0
    while runner.tick() and ticks < MAX_TICKS:
        ticks += 1
    st = runner.status()
    return {"house": house, "x": x, "y": y, "heading": heading, "target": target, "guard": guard,
            "outcome": st.get("outcome"), "steps": st.get("step"),
            "distance_m": robot.get_odometry()["distance_m"],
            "trips": tilt.trips if tilt else 0}


def mission_args(houses=("starter_house", "scaled_house"), n=5):
    from tests.approach_sweep import starts
    return [(house, x, y, h, target, guard) for house in houses
            for (x, y, h, target) in starts(house, n) for guard in (False, True)]


def verdict(rows, key=("body", "speed")):
    out = {}
    for r in rows:
        k = tuple(r[x] for x in key)
        d = out.setdefault(k, {"runs": 0, "falls": 0, "trips": 0})
        d["runs"] += 1
        d["falls"] += r["fell"]
        d["trips"] += r["trips"] > 0
    return out


# ---------------- 3.315: floor transitions (C1) and the stairwell (C3) ----------------
#
# `docs/plans/ros-alignment/3.315-tilt-floor-edges.md`. A **floor
# transition** is a level change the Rover must cross without a trip: a
# carpet, a rug or a tile lip, laid as a plateau (`add_bump()`, 2 m deep) of
# `height_m`, hard edged or soft (`SOFT_BEVEL_M` of taper). A step UP drives
# from the floor onto it; a step DOWN starts on it and drives off. The
# verdict is the guard's trips; nothing here reads the guard to decide what
# the floor is.

STEP_HEIGHTS_M = (0.003, 0.006, 0.010, 0.015, 0.020)
STEP_SPEEDS = (0.05, 0.1, 0.2, 0.3)
STEP_ANGLES = (0, 30, 60)
MANEUVERS = ("forward", "reverse", "stop_go", "pivot")
SOFT_BEVEL_M = 0.03
PLATEAU_M = 2.0
PIVOT_RAD = math.pi / 2


def transition(height_m: float, up: bool, soft: bool, angle_deg: float, maneuver: str,
               speed: float, body: str, seed: int, trip_m: float = None) -> dict:
    """One floor transition (C1). The rotation centre starts 0.30-0.45 m
    before the edge, travelling `angle_deg` off square across it (the sign
    by seed). `forward` and `reverse` cross at `speed` and go 0.4 m past;
    `stop_go` stops with the rotation centre at a seeded offset within
    +/-12 cm of the edge (the axles straddling it), stands 1.5 s and resumes
    for 0.4 m; `pivot` stops there, stands 0.5 s, turns in place a quarter
    turn (the sign by seed, the wheels at `speed`), stands 0.5 s and drives
    0.3 m. The robot server's wheel loop is followed: the guard read on
    every vet, `observe()` on a standing tick, the wheels reporting the
    vetted command (3.276's C4 harness)."""
    rng = random.Random(seed * 7919 + int(round(height_m * 1e4)) + 17 * int(angle_deg))
    world = GridWorld(layout_of("flat"), {"room": set()})
    world.bumps = []
    edge_y = EDGE_Y_M
    centre = edge_y + PLATEAU_M / 2 if up else edge_y - PLATEAU_M / 2
    add_bump(world, (0.3, centre), (6.9, centre), PLATEAU_M, height_m, "carpet",
             SOFT_BEVEL_M if soft else 0.0)
    a = math.radians(angle_deg) * (1 if rng.random() < 0.5 else -1)
    travel = math.pi / 2 + a
    start_gap = 0.30 + 0.15 * rng.random()
    x0, y0 = 3.0 + rng.random(), edge_y - start_gap
    direction = -1 if maneuver == "reverse" else 1
    heading = travel if direction > 0 else travel + math.pi
    world.x, world.y, world.theta = x0 / CELL_M, y0 / CELL_M, heading
    robot = MockRobot(world, render=False, drop_sensor=False, imu_noise=True, imu_seed=seed,
                      body_params=BODIES[body])
    safety = SafetyController(robot, 20.0)
    kw = {} if trip_m is None else {"trip_drop_m": trip_m}
    tilt = TiltGuard(robot, **kw)
    safety.tilt = tilt
    car = Car(robot)
    applied = [0.0, 0.0]
    real_state = robot.get_wheel_state

    def wheel_state():
        w = real_state()
        w["left"] = dict(w["left"], velocity_rad_s=applied[0])
        w["right"] = dict(w["right"], velocity_rad_s=applied[1])
        return w
    robot.get_wheel_state = wheel_state
    # The guard learns level first, as the wheel loop's idle ticks let it.
    for _ in range(int(1.0 / PERIOD_S)):
        tilt.observe()
        car.command(0.0, 0.0)
        car.run_period()
    stop_at = rng.uniform(-0.12, 0.12)
    turn = 1 if rng.random() < 0.5 else -1
    w_drive = direction * speed / WHEEL_RADIUS_M
    sin_t = math.sin(travel)

    def along_m() -> float:
        """The rotation centre past the edge, metres along the travel."""
        return (world.y * CELL_M - edge_y) / sin_t

    phase, t_phase, t = "approach", 0.0, 0.0
    mark = None
    end_along = 0.4
    peak = {"front": 0.0, "rear": 0.0}
    first_trip = None
    for _ in range(int(40.0 / PERIOD_S)):
        cmd = (0.0, 0.0)
        if phase == "approach":
            if maneuver in ("stop_go", "pivot") and along_m() >= stop_at:
                phase, t_phase = "stand", t
            else:
                cmd = (w_drive, w_drive)
        if phase == "stand" and t - t_phase >= (1.5 if maneuver == "stop_go" else 0.5):
            if maneuver == "stop_go":
                phase, end_along = "resume", stop_at + 0.4
            else:
                phase, mark = "turn", world.theta
        if phase == "turn":
            d = world.theta - mark
            if abs(math.atan2(math.sin(d), math.cos(d))) >= PIVOT_RAD:
                phase, t_phase = "stand2", t
            else:
                wt = turn * speed / WHEEL_RADIUS_M
                cmd = (-wt, wt)
        if phase == "stand2" and t - t_phase >= 0.5:
            phase, mark = "leave", (world.x, world.y)
        if phase == "leave":
            if math.hypot(world.x - mark[0], world.y - mark[1]) * CELL_M >= 0.3:
                break
            cmd = (w_drive, w_drive)
        if phase == "resume":
            cmd = (w_drive, w_drive)
        if phase in ("approach", "resume") and along_m() >= end_along:
            break
        back = tilt.backoff_command(robot.get_wheel_state())
        if back is not None:
            cmd = back
        elif tilt.state == HOLDING:
            break
        if cmd == (0.0, 0.0):
            tilt.observe()
            left, right = 0.0, 0.0
        else:
            left, right, _ = safety.vet_wheel_velocity(*cmd)
        applied[:] = [left, right]
        if tilt.trips and first_trip is None:
            first_trip = dict(tilt.last_trip, phase=phase, along_cm=round(100 * along_m(), 1))
        peak["front"] = max(peak["front"], tilt.front_drop)
        peak["rear"] = max(peak["rear"], tilt.rear_drop)
        car.command(left, right)
        car.run_period()
        t += PERIOD_S
    return {"height_cm": round(height_m * 100, 1), "up": up, "soft": soft, "angle": angle_deg,
            "maneuver": maneuver, "speed": speed, "body": body, "seed": seed,
            "trips": tilt.trips, "trip": first_trip, "phase_end": phase,
            "peak_front_cm": round(100 * peak["front"], 2),
            "peak_rear_cm": round(100 * peak["rear"], 2)}


def transition_one(args):
    return transition(*args)


def transition_args(heights=STEP_HEIGHTS_M, bodies=tuple(BODIES), speeds=STEP_SPEEDS,
                    angles=STEP_ANGLES, maneuvers=MANEUVERS, n=2):
    return [(h, up, soft, ang, m, v, b, s) for h in heights for up in (True, False)
            for soft in (False, True) for ang in angles for m in maneuvers for v in speeds
            for b in bodies for s in range(n)]


STAIR_DEPTHS_M = (0.15, 0.20)
STAIR_ANGLES = (0, 30, 60)


def stair_args(depths=STAIR_DEPTHS_M, bodies=tuple(BODIES), speeds=STEP_SPEEDS,
               angles=STAIR_ANGLES, n=4):
    """C3: a stair's drop met square and at 30 and 60 degrees, front first
    and reversing rear first."""
    return [(d, b, v, ang, s, direction) for d in depths for b in bodies for v in speeds
            for ang in angles for direction in (1, -1) for s in range(n)]


def stair_one(args):
    depth, body, speed, angle, seed, direction = args
    r = run("edge", body, speed, angle, seed, direction, True, 1.0, depth_m=depth)
    r["depth_cm"] = round(depth * 100)
    return r


# ---------------- 3.315 amendment 1: the stress rows (b)-(e) ----------------
#
# The ways a climb latch could hide a drop, each against dev's guard on the
# same seeds. Ground truth only: a fall (the centre of mass over a drop, or
# the chassis over), and whether any wheel's hub went over a drop
# (`hub_over`) and the guard had tripped by then.

STRESS_HEIGHTS_M = (0.010, 0.015, 0.020)
STRESS_GAPS_M = (0.0, 0.05, 0.10, 0.20)
LIP_WIDTH_M = 0.05


def _lay_extra(world, extra, x0, y0, travel, direction) -> None:
    """Lay a stress row's strips. `("step_drop", h, g)`: a carpet of `h` from
    `g` before the drop's edge up to it (g = 0: a 1 cm wide lip centred on
    the edge, a stair's nosing; its half over the drop adds nothing). `("side_lip", h)`: a lip of `h` along the
    travel under the side whose leading corner meets the (slanted) edge
    LAST, from 0.15 m ahead of the start to the edge."""
    if extra[0] == "step_drop":
        _, h, g = extra
        width = max(g, 0.01)
        y = EDGE_Y_M - width / 2
        add_bump(world, (0.3, y), (6.9, y), width, h, "carpet")
    elif extra[0] == "side_lip":
        _, h = extra
        fx, fy = math.cos(travel), math.sin(travel)       # the travel
        lx, ly = fy, -fx                                  # left of it (y south)
        # The leading corners' y (the travel is toward +y): the side whose
        # corner is farther back meets the edge last.
        side = -1.0 if ly > 0 else 1.0                    # the left corner is ahead when ly > 0
        off = side * 0.086
        sx, sy = x0 + off * lx + 0.15 * fx, y0 + off * ly + 0.15 * fy
        t = (EDGE_Y_M - sy) / fy
        add_bump(world, (sx, sy), (sx + t * fx, sy + t * fy), LIP_WIDTH_M, h, "lip")


def step_drop_args(bodies=tuple(BODIES), speeds=STEP_SPEEDS, n=4):
    """(b): a step up, then a 20 cm drop g past it."""
    return [("edge", b, v, ang, s, d, True, None, None, 1.0, ("step_drop", h, g))
            for h in STRESS_HEIGHTS_M for g in STRESS_GAPS_M for b in bodies for v in speeds
            for ang in STEP_ANGLES for d in (1, -1) for s in range(n)]


def side_lip_args(bodies=tuple(BODIES), speeds=STEP_SPEEDS, n=4):
    """(d): a lip under one side, the other side meeting a slanted edge."""
    return [("edge", b, v, ang, s, d, True, None, None, 1.0, ("side_lip", h))
            for h in (0.010, 0.015) for b in bodies for v in speeds for ang in (30, 60)
            for d in (1, -1) for s in range(n)]


def stress_one(args):
    kind, body, speed, angle, seed, direction, guard, bump, decel, travel, extra = args
    r = run(kind, body, speed, angle, seed, direction, guard, travel, bump, decel=decel,
            extra=extra)
    r["extra"] = list(extra)
    return r


def climb_then(scenario: str, height_m: float, angle_deg: float, direction: int, speed: float,
               body: str, seed: int) -> dict:
    """(c) and (e): climb a carpet's edge `direction` first (+1: the front),
    stop with the axles straddling it, then
    * `pivot` (c): a quarter turn in place (the sign by seed), with a drop
      beside the path 10 cm from the centre line: the corner hubs sit 12.1
      cm from the centre, so either sense swings one over it near 45 deg;
    * `back` (e): drive back down the step and on, 1.5 m, toward a drop
      0.35-0.55 m behind the start.
    The carpet's edge is `angle_deg` off square to the path."""
    rng = random.Random(seed * 104729 + int(round(height_m * 1e4)) + 31 * int(angle_deg))
    rows = []
    for y in range(ROOM):
        row = []
        for x in range(ROOM):
            if x in (0, ROOM - 1) or y in (0, ROOM - 1):
                row.append("#")
            elif scenario == "pivot" and x >= 14:
                row.append("v")
            elif scenario == "back" and y < 8:
                row.append("v")
            else:
                row.append(".")
        rows.append("".join(row))
    world = GridWorld(rows, {"room": set()})
    world.bumps = []
    if scenario == "pivot":
        xc, y0 = 14 * CELL_M - 0.10, 2.0
    else:
        xc, y0 = 3.0 + rng.random(), 8 * CELL_M + 0.35 + 0.2 * rng.random()
    y_s = y0 + 0.30 + 0.15 * rng.random()
    phi = math.radians(angle_deg) * (1 if rng.random() < 0.5 else -1)
    nx, ny = -math.sin(phi), math.cos(phi)
    cx, cy = xc + nx * PLATEAU_M / 2, y_s + ny * PLATEAU_M / 2
    dx, dy = math.cos(phi) * 3.0, math.sin(phi) * 3.0
    add_bump(world, (cx - dx, cy - dy), (cx + dx, cy + dy), PLATEAU_M, height_m, "carpet")
    heading = math.pi / 2 if direction > 0 else -math.pi / 2
    world.x, world.y, world.theta = xc / CELL_M, y0 / CELL_M, heading
    robot = MockRobot(world, render=False, drop_sensor=False, imu_noise=True, imu_seed=seed,
                      body_params=BODIES[body])
    safety = SafetyController(robot, 20.0)
    tilt = TiltGuard(robot)
    safety.tilt = tilt
    car = Car(robot)
    applied = [0.0, 0.0]
    real_state = robot.get_wheel_state

    def wheel_state():
        w = real_state()
        w["left"] = dict(w["left"], velocity_rad_s=applied[0])
        w["right"] = dict(w["right"], velocity_rad_s=applied[1])
        return w
    robot.get_wheel_state = wheel_state
    for _ in range(int(1.0 / PERIOD_S)):
        tilt.observe()
        car.command(0.0, 0.0)
        car.run_period()
    stop_at = rng.uniform(0.0, 0.12)
    turn = 1 if rng.random() < 0.5 else -1
    w_climb = direction * speed / WHEEL_RADIUS_M
    phase, t_phase, t, mark = "climb", 0.0, 0.0, None
    fell = False
    hub_over = None
    trips_before = 0
    for _ in range(int(40.0 / PERIOD_S)):
        cmd = (0.0, 0.0)
        if phase == "climb":
            if world.y * CELL_M - y_s >= stop_at:
                phase, t_phase = "stand", t
                trips_before = tilt.trips
            else:
                cmd = (w_climb, w_climb)
        if phase == "stand" and t - t_phase >= 0.5:
            phase, mark = ("turn", world.theta) if scenario == "pivot" else \
                ("back", (world.x, world.y))
        if phase == "turn":
            d = world.theta - mark
            if abs(math.atan2(math.sin(d), math.cos(d))) >= PIVOT_RAD:
                phase, t_phase = "stand2", t
            else:
                wt = turn * speed / WHEEL_RADIUS_M
                cmd = (-wt, wt)
        if phase == "stand2" and t - t_phase >= 0.5:
            break
        if phase == "back":
            if math.hypot(world.x - mark[0], world.y - mark[1]) * CELL_M >= 1.5:
                break
            cmd = (-w_climb, -w_climb)
        back = tilt.backoff_command(robot.get_wheel_state())
        if back is not None:
            cmd = back
        elif tilt.state == HOLDING:
            if abs(car.v) < 1e-6 and abs(car.w) < 1e-6:
                break
        if cmd == (0.0, 0.0):
            tilt.observe()
            left, right = 0.0, 0.0
        else:
            left, right, _ = safety.vet_wheel_velocity(*cmd)
        applied[:] = [left, right]
        car.command(left, right)
        car.run_period()
        t += PERIOD_S
        if hub_over is None and _wheel_over(robot, world):
            hub_over = bool(tilt.trips)
        if _fell(robot, world) or robot.chassis.fallen:
            fell = True
            break
    if phase == "climb":
        trips_before = tilt.trips           # ended while climbing (a trip, a hold)
    return {"scenario": scenario, "height_cm": round(height_m * 100, 1), "angle": angle_deg,
            "direction": direction, "speed": speed, "body": body, "seed": seed, "fell": fell,
            "trips": tilt.trips, "trips_climbing": trips_before,
            "hub_over": hub_over is not None, "tripped_before_hub_over": hub_over,
            "trip": tilt.last_trip, "phase_end": phase}


def climb_then_one(args):
    return climb_then(*args)


def climb_then_args(scenario, bodies=tuple(BODIES), speeds=STEP_SPEEDS, n=4):
    return [(scenario, h, ang, d, v, b, s) for h in (0.010, 0.015) for ang in STEP_ANGLES
            for d in (1, -1) for v in speeds for b in bodies for s in range(n)]
