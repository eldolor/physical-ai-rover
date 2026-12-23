# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/verb_budget_sweep.py

The instrument for `PLAN-ros-alignment.md` 3.410 criteria 1 and 2: the trip
home's escape (`brain/dock.py`'s own `_escape_step`) from corner starts with a
retrace track, each of its REVERSEs carried out as the robot server carries
it (`line_up`, `LINE_UP_LEGS`) through 3.24's model of the ROS chain
(`tests/ros_verb_sweep.py`), timed on a virtual clock. The clock also stands
in for `robot.safety`'s and `robot.interface`'s time, so the retrace track,
the line-up's waits and the verbs' caps all run on it. The client never gives
up here: a request over `RemoteRobot`'s 10 s is counted, not cut.

Judged on ground truth: the distance backed out and the chassis' gap to the
house are the simulator's.

    python -m tests.verb_budget_sweep [n] [turn_scale]

`turn_scale` (SLOW_TURN in the "slow" arm) slows every turn at the wheels: the
model's line-up turns are quicker than the live stack's (3.26 s for 15 deg on
2026-12-21); SLOW_TURN makes them that slow.
"""
import json
import logging
import math
import sys
from contextlib import contextmanager

import httpx

import brain.dock as docking
import robot.interface as interface
import robot.ros_drive as ros_drive
import robot.safety as safety_mod
from robot.motion import SafetyViolation
from robot.retrace import LINE_UP_LEGS
from robot.safety import SafetyController
from sim.grid_world import GridWorld
from sim.mock_robot import MockRobot
from tests import corner_reverse_sweep as crs
from tests import covered_floor_sweep as cfs
from tests import footprint_sweep as fs
from tests import ros_verb_sweep as rvs

N_STARTS = 40
REQUEST_BAR_S = 8.0             # criterion 1: 3.89's bar
CLIENT_S = 10.0                 # control/remote_robot.py's DEFAULT_TIMEOUT_S
BACK_MIN_CM = 10.0              # criterion 2
SLOW_TURN = 0.55
SCAN_AGE_S = 0.05               # a D500 reading's age: the line-up waits for a fresh one


@contextmanager
def virtual_time(clock):
    """One clock for every module a request's time is counted in."""
    mods = (ros_drive, safety_mod, interface)
    real = [m.time for m in mods]
    for m in mods:
        m.time = clock
    try:
        yield
    finally:
        for m, t in zip(mods, real):
            m.time = t


class _Ticks:
    """`corner_reverse_sweep`'s clock, on the chain's."""

    def __init__(self, chain):
        self.chain = chain

    def tick(self):
        self.chain.clock.sleep(rvs.LOOP_S)


class _Server:
    """What the trip's `safety` reaches over HTTP: the robot server's entry
    for the brain's verbs, each request timed."""

    def __init__(self, entry, clock):
        self.entry, self.clock, self.requests = entry, clock, []
        self.min_distance_cm = entry.min_distance_cm

    def __getattr__(self, name):
        return getattr(self.entry, name)

    def check_and_execute(self, action, **kw):
        if action == "REVERSE":
            kw.update(line_up=True, legs=LINE_UP_LEGS)
        t0, turns0, out = self.clock.now, self.entry.turns, None
        try:
            out = self.entry.check_and_execute(action, **kw)
            return out
        except SafetyViolation as e:
            out = {"refused": str(e)[:300]}
            raise
        finally:
            self.requests.append({"action": action, "s": round(self.clock.now - t0, 2),
                                  "line_ups": self.entry.turns - turns0,
                                  "short": (out or {}).get("stopped_short"),
                                  "refused": (out or {}).get("refused")})


class _Entry(SafetyController):
    """The robot server's controller, counting the line-up turns it makes."""
    turns = 0

    def _check_and_execute(self, action, need, **kw):
        self.turns += action in ("LEFT", "RIGHT")
        return super()._check_and_execute(action, need, **kw)


class _Chain(rvs.SafeChain):
    """3.24's chain, sampling the retrace track every period, at rest too,
    as the robot server's wheel loop does."""

    turn_scale = 1.0

    def _land(self, twist):
        super()._land(dict(twist, angular_rad_s=twist["angular_rad_s"] * self.turn_scale))

    def _tick(self):
        self.safety._retrace_sample()
        super()._tick()


def build(seed, turn_scale=1.0):
    """3.248's dead-end start (`covered_floor_sweep.corner_start`), on the
    ROS chain's clock."""
    st = cfs.corner_start(seed)
    world = GridWorld(list(cfs.LAYOUT), {}, x=st["x"], y=st["y"],
                      theta=math.radians(st["yaw0_deg"]))
    inner = MockRobot(world, render=False)
    inner.sensor_age_s = lambda: SCAN_AGE_S
    robot = ros_drive.RosDriveRobot(inner, "http://bridge")
    entry = _Entry(robot, 20.0, self_box_cm=cfs.ROVER_BOX)
    gaps = [math.inf]

    def on_advance(_before):
        gaps[0] = min(gaps[0], fs.truth(world)[1])
    chain = _Chain(inner, entry, seed, on_advance)
    chain.turn_scale = turn_scale
    robot._http = httpx.Client(base_url="http://bridge", transport=httpx.MockTransport(chain.handler))
    return st, world, inner, entry, chain, gaps


def run(seed, turn_scale=1.0):
    st, world, inner, entry, chain, gaps = build(seed, turn_scale)
    ticks = _Ticks(chain)
    with virtual_time(chain.clock):
        crs._drive(entry, inner, world, ticks, 999)
        crs._turn(entry, inner, world, ticks, st["turn_deg"])
        chain.run_until(chain.clock.now + 1.0)
        server = _Server(entry, chain.clock)
        trip = docking.ReturnTrip({"x_m": 0.0, "y_m": 0.0, "theta": 0.0}, None, server,
                                  lambda: {"usable": False}, chain.clock.monotonic)
        x0, y0 = world.x, world.y
        trip._begin_escape("the sweep")
        while trip._escaping > 0:
            trip._escape_step()
            chain.run_until(chain.clock.now + 0.3)      # the brain's next tick
    return {"seed": seed, "requests": server.requests,
            "back_cm": round(math.hypot(world.x - x0, world.y - y0) * fs.CELL_CM, 1),
            "gap_cm": round(gaps[0], 2)}


def sweep(n=N_STARTS, turn_scale=1.0):
    return [run(s, turn_scale) for s in range(n)]


def summary(runs):
    reqs = [q for r in runs for q in r["requests"] if q["action"] == "REVERSE"]
    lined = [q for q in reqs if q["line_ups"]]
    return {"starts": len(runs), "requests": len(reqs), "with_line_up": len(lined),
            "longest_s": max((q["s"] for q in reqs), default=0.0),
            "over_8s": sum(q["s"] > REQUEST_BAR_S for q in reqs),
            "over_10s": sum(q["s"] > CLIENT_S for q in reqs),
            "refused": sum(bool(q["refused"]) for q in reqs),
            "backed": sum(r["back_cm"] >= BACK_MIN_CM for r in runs),
            "back_mean_cm": round(sum(r["back_cm"] for r in runs) / len(runs), 1),
            "gap_min_cm": min(r["gap_cm"] for r in runs)}


if __name__ == "__main__":       # pragma: no cover - printed by hand
    logging.disable(logging.CRITICAL)
    got = sweep(int(sys.argv[1]) if len(sys.argv) > 1 else N_STARTS,
                float(sys.argv[2]) if len(sys.argv) > 2 else 1.0)
    for r in got:
        print(json.dumps(r))
    print(json.dumps(summary(got)))
