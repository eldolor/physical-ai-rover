# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/mat-stall-3230/c_checks.py -- 3.230.C's C3 (second half) and
C4 (i): 3.263's own instrument (`tests/felt_sweep.py`) with 3.230.C on.

* `slip`: 3.263's felt arm (24 surveys, the slip model, boards that slip and
  never hold) with `explore_held` on and nav2's stand-in `HeldNav` (the
  robot server's hold bookkeeping, `held_baseline.py`). Its verdict must
  still meet 3.263's criteria 1-3: the two rules must not fight.
* `vet`: C4 (ii) against walls and things the lidar sees:
  `tests/ros_verb_sweep.py`'s straight sweep (its own houses and starts,
  `test_ros_verb_safety.py`'s 10 a house, 12 headings, both ways, speeds 50
  and 100: 1,440 verbs through `RosDriveRobot`, the fake chain and the robot
  server's vet), with the wheel loop's hold run fed each period as
  `robot/server.py` feeds it: 0 traction verdicts. (Seeds from a stable
  digest, not `hash()`, so a re-run repeats.) And explore's own-verb
  rule (`_verb_held()`'s: a ROS refusal "the wheels did not carry it out"
  with the way now open past `min_distance_cm`) applied to every result: 0.
* `level`: 3.263's criterion-4 run (the four houses, nothing low laid, the
  slip model on, encoder drift 1.03 / 0.97, the pose's 2 cm jitter and slip
  lag, 4 starts each: 16 surveys) with the same: C4 (i), 0 traction verdicts.

Nothing here changes `tests/felt_sweep.py`: its `mission()` is run with two
names swapped in its worker process (MissionRunner gets `explore_held="on"`,
SlipNav is HeldNav), and the agent's counts are read back.

    python evaluations/mat-stall-3230/c_checks.py slip|level|vet [out.json]
"""
import json
import math
import zlib
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
sys.path.insert(0, HERE)

from tests import felt_sweep as fs                 # noqa: E402

_last = []


def held_mission(args):
    """fs.mission with explore_held on and HeldNav; adds the agent's held
    verdicts (`held_events`), faults and what the stand-in's hold run found."""
    import control.mission_runner as mr
    import held_baseline as hb
    base = mr.MissionRunner

    class Held(base):
        def __init__(self, *a, **kw):
            kw.setdefault("explore_held", "on")
            super().__init__(*a, **kw)
            _last.append(self)

    navs = []

    class Nav(hb.HeldNav):
        def __init__(self, robot):
            super().__init__(robot)
            navs.append(self)

    slip_nav = fs.SlipNav
    mr.MissionRunner, fs.SlipNav = Held, Nav
    try:
        row = fs.mission(args)
    finally:
        mr.MissionRunner, fs.SlipNav = base, slip_nav
    agent = _last[-1].agent
    row["held_events"] = agent.held_events
    row["held_faults"] = agent.held_faults
    row["holds_found"] = len(navs[-1].found) if navs else 0
    return row


def run(args_list, workers=None):
    from concurrent.futures import ProcessPoolExecutor
    workers = workers or max(1, (os.cpu_count() or 2) // 2)
    with ProcessPoolExecutor(workers) as ex:
        return list(ex.map(held_mission, args_list))


def vet_rows():
    """C4 (ii): the straight sweep with the server's hold run in the chain."""
    from robot.hold_run import HoldRun
    from sim.mock_robot import WHEEL_RADIUS_M
    from tests import ros_verb_sweep as rv
    from tests.test_ros_verb_safety import HOUSES
    from brain.explore import FORWARD_GAIN_CM
    from robot.motion import verb_speed_m_s
    from robot.safety import CREEP_M_S
    chains = []

    class Chain(rv.SafeChain):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            self.hold, self.found = HoldRun(), []
            chains.append(self)

        def _tick(self):
            # robot/server.py's order: the reading, the vet, the hold run, advance.
            w = self.inner.get_wheel_state()
            left, right = w["left"]["velocity_rad_s"], w["right"]["velocity_rad_s"]
            if left or right:
                nl, nr, _ = self.safety.vet_wheel_velocity(left, right)
                if (nl, nr) != (left, right):
                    self.inner.set_wheel_velocity(nl, nr)
                rec = self.hold.sample(self.clock.now, (nl + nr) / 2.0 * WHEEL_RADIUS_M, w,
                                       delivered=None, driver="ros")
                if rec is not None:
                    self.found.append(rec)
                before = (self.inner.world.x, self.inner.world.y, self.inner.world.theta)
                self.inner.advance(rv.LOOP_S)
                self.on_advance(before)
            else:
                self.hold.idle()

    base = rv.SafeChain
    rv.SafeChain = Chain
    rows = []
    try:
        for house in HOUSES:
            for x, y in rv.fs.starts(house, 10):
                for h in range(0, 360, 30):
                    for action in ("FORWARD", "REVERSE"):
                        for speed in rv.SPEEDS:
                            r = rv.run(house, x, y, math.radians(h), action, speed,
                                       seed=zlib.crc32(repr((house, x, y, h, action, speed)).encode()) & 0xffff)
                            ch = chains[-1]
                            cm, _src = (ch.safety.forward_clearance() if action == "FORWARD"
                                        else ch.safety.reverse_clearance())
                            ros = bool(r["refused"]) and "did not carry it out" in r["refused"]
                            rows.append({"house": house, "x": x, "y": y, "h": h, "action": action,
                                         "speed": speed, "refused": r["refused"],
                                         "travel_cm": round(r["travel_cm"], 2),
                                         "holds": [f["verdict"] for f in ch.found],
                                         "own_verb_mark": bool(ros and (cm is None or cm >= max(
                                             ch.safety.required_clearance_cm(
                                                 verb_speed_m_s(speed), verb_speed_m_s(speed) <= CREEP_M_S),
                                             ch.safety.min_distance_cm) + FORWARD_GAIN_CM)),
                                         "vet_refused": bool(r["refused"])})
    finally:
        rv.SafeChain = base
    return rows


def verdict(rows):
    v = fs.verdict(rows)
    v["held_events"] = sum(r["held_events"] for r in rows)
    v["held_faults"] = sum(r["held_faults"] for r in rows)
    v["holds_found"] = sum(r["holds_found"] for r in rows)
    return v


if __name__ == "__main__":
    which = sys.argv[1] if len(sys.argv) > 1 else "slip"
    out_path = sys.argv[2] if len(sys.argv) > 2 else None
    if which == "slip":
        rows = run([a for a in fs.paired_args() if a[4]])         # the felt arm only
    elif which == "level":
        rows = run(fs.level_args())
    elif which == "vet":
        rows = vet_rows()
        v = {"verbs": len(rows), "refused": sum(r["vet_refused"] for r in rows),
             "traction": sum(r["holds"].count("traction") for r in rows),
             "any_hold": sum(1 for r in rows if r["holds"]),
             "own_verb_marks": sum(r["own_verb_mark"] for r in rows)}
        print(json.dumps(v, indent=1))
        if out_path:
            with open(out_path, "w") as fh:
                json.dump({"verdict": v, "rows": rows}, fh, indent=1)
        sys.exit(0)
    else:
        sys.exit("slip, level or vet")
    v = verdict(rows)
    print(json.dumps(v, indent=1))
    if out_path:
        with open(out_path, "w") as fh:
            json.dump({"verdict": v, "rows": rows}, fh, indent=1)
