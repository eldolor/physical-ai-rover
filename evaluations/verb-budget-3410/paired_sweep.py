# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/verb-budget-3410/paired_sweep.py -- 3.410 amendment 4, in process:
the two code arms from the exact let-go poses of the live trips, and seeded
offsets round them, on `ros_verb_sweep`'s ROS chain and one virtual clock.

    cd <the arm's checkout>; python <this file> <out.jsonl> [offsets=20]
    python <this file> --compare <a.jsonl> <b.jsonl>

It is run from each arm's checkout, so it imports that arm's code and nothing
of this branch's own tests. A trip is up to 3 shifts: nav2's left turn as the
live logs show it (3 s of twists, vetoed at the corner), then the trip home's
own `_back_off()`, and its nudge, through a server-side controller with the
line-up and the legs. Every twist that lands is recorded with its time, so two
arms that behave alike give the same rows. nav2 itself is not here.
"""
import hashlib
import json
import logging
import math
import os
import random
import sys

CELL = 0.3
STARTS = {      # let-go truth (x m, y m, compass deg), nook cell, 2026-12-23's live trips
    "branch-8": ((6.152632947155769, 1.579474591961089, 179.8147), (20, 5)),
    "branch-0": ((6.453964072190555, 1.8786987872045433, 179.9051), (21, 6)),
    "base-8": ((6.1473180424738585, 1.5780974437542061, 180.2335), (20, 5)),
    "base-0": ((6.450655245007595, 1.8760164915372997, 180.0612), (21, 6)),
}
ARRIVES = "arrived_at"


def trip(pose, cell, seed):
    import httpx
    import brain.dock as docking
    import robot.interface as interface
    import robot.ros_drive as ros_drive
    import robot.safety as safety_mod
    from robot.retrace import LINE_UP_LEGS
    from robot.safety import SafetyController, SafetyViolation
    from sim.maps import build_world
    from sim.mock_robot import MockRobot
    from tests import covered_floor_sweep as cfs
    from tests import ros_verb_sweep as rvs
    takes_arrival = hasattr(interface, "REQUEST_DEADLINE")
    world = build_world("scaled_house")
    cx, cy = cell
    for src, dst in zip(((2, 2), (2, 10), (24, 2)), ((cx, cy + 1), (cx - 1, cy), (cx + 1, cy))):
        world.objects[dst] = world.objects.pop(src)
    x, y, deg = pose
    world.x, world.y, world.theta = x / CELL, y / CELL - 3.0, math.radians(deg - 90.0)
    inner = MockRobot(world, render=False)
    inner.sensor_age_s = lambda: 0.05
    robot = ros_drive.RosDriveRobot(inner, "http://bridge")
    server = SafetyController(robot, 5.0, self_box_cm=cfs.ROVER_BOX)    # config/robot.yaml's bar
    landed = []

    class Chain(rvs.SafeChain):
        def _land(self, twist):
            landed.append((round(self.clock.now, 3), round(twist["linear_m_s"], 5),
                           round(twist["angular_rad_s"], 5)))
            super()._land(twist)

        def _tick(self):
            server._retrace_sample()
            super()._tick()
    chain = Chain(inner, server, seed, lambda before: None)
    robot._http = httpx.Client(base_url="http://bridge", transport=httpx.MockTransport(chain.handler))
    requests = []

    class Entry:
        min_distance_cm = server.min_distance_cm

        def __getattr__(self, name):
            return getattr(server, name)

        def check_and_execute(self, action, **kw):
            if action == "REVERSE":
                kw.update(line_up=True, legs=LINE_UP_LEGS)
            t0 = chain.clock.now
            h0, x0, y0 = world.theta, world.x, world.y
            room = server.reverse_clearance() if action == "REVERSE" else server.forward_clearance()
            if takes_arrival:
                kw[ARRIVES] = t0
            out = None
            try:
                out = server.check_and_execute(action, **kw)
                return out
            except SafetyViolation as e:
                out = {"refused": str(e)[:160]}
                raise
            finally:
                requests.append({"action": action, "s": round(chain.clock.now - t0, 3),
                                 "room": [None if room[0] is None else round(room[0], 2), room[1]],
                                 "turned_deg": round(math.degrees(world.theta - h0), 2),
                                 "moved_cm": round(math.hypot(world.x - x0, world.y - y0) * CELL * 100, 2),
                                 "short": out.get("stopped_short"), "refused": out.get("refused")})
    mods = (ros_drive, safety_mod, interface)
    real = [m.time for m in mods]
    for m in mods:
        m.time = chain.clock
    try:
        # The drive in: straight along the nook's axis, so the retrace track holds it.
        x1, y1 = x / CELL, y / CELL
        world.x -= 3.0 * math.cos(world.theta) / math.sin(world.theta)
        inner.set_wheel_velocity(0.2 / inner.get_wheel_state()["wheel_radius_m"],
                                 0.2 / inner.get_wheel_state()["wheel_radius_m"])
        while world.y < y1 - 0.01:               # on its own wheels, not vetted: the live drive's end pose
            server._retrace_sample()
            inner.advance(0.02)
            chain.clock.now += 0.02
        inner.set_wheel_velocity(0.0, 0.0)
        chain.next_tick = chain.clock.now + rvs.LOOP_S
        world.x, world.y = x1, y1
        chain.run_until(chain.clock.now + 1.0)
        back = docking.ReturnTrip({"x_m": 0.0, "y_m": 0.0, "theta": 0.0}, None, Entry(),
                                  lambda: {"usable": False}, chain.clock.monotonic)
        out_of_nook = lambda: math.hypot(world.x - x1, world.y - y1) * CELL >= 0.25   # noqa: E731
        shifts = 0
        for shifts in range(1, 4):
            end = chain.clock.now + 3.0
            while chain.clock.now < end:         # nav2's rotation towards the plan
                chain._land({"linear_m_s": 0.0, "angular_rad_s": 0.4})
                chain.run_until(chain.clock.now + 0.05)
            chain._land({"linear_m_s": 0.0, "angular_rad_s": 0.0})
            chain.run_until(chain.clock.now + 0.8)
            back._back_off()
            while back._moves:
                if back._moves.pop(0) == "back":
                    back._back_off()
                else:
                    try:
                        back.safety.check_and_execute("FORWARD", speed=docking.NUDGE_SPEED,
                                                      duration=docking.NUDGE_S)
                    except SafetyViolation:
                        pass
            chain.run_until(chain.clock.now + 0.3)
            if out_of_nook():
                break
    finally:
        for m, t in zip(mods, real):
            m.time = t
    return {"requests": requests, "shifts": shifts, "out": out_of_nook(),
            "final": [round(world.x * CELL, 6), round(world.y * CELL, 6),
                      round(math.degrees(world.theta) + 90.0, 4)],
            "twists": len(landed), "sha": hashlib.sha256(json.dumps(landed).encode()).hexdigest()[:16]}


def main(dest, offsets):
    sys.path.insert(0, os.getcwd())
    logging.disable(logging.CRITICAL)
    with open(dest, "w") as f:
        for name, (pose, cell) in STARTS.items():
            for i in range(offsets + 1):
                rng = random.Random(f"3410-{name}-{i}")
                p = pose if i == 0 else (pose[0] + rng.uniform(-0.01, 0.01), pose[1] + rng.uniform(-0.015, 0.015),
                                         pose[2] + rng.uniform(-1.0, 1.0))
                f.write(json.dumps({"start": name, "offset": i, "pose": [round(v, 4) for v in p],
                                    **trip(p, cell, i)}) + "\n")


def compare(a, b):
    A, B = ([json.loads(x) for x in open(p)] for p in (a, b))
    differ = [(x["start"], x["offset"]) for x, y in zip(A, B) if x != y]
    short = [r for x in A + B for r in x["requests"]]
    out = {"trips": len(A), "same": len(A) - len(differ), "differ": differ, "same_length": len(A) == len(B),
           "out_a": sum(x["out"] for x in A), "out_b": sum(x["out"] for x in B),
           "longest_s": [max(r["s"] for x in S for r in x["requests"]) for S in (A, B)],
           "over_7s": [sum(r["s"] > 7.0 for x in S for r in x["requests"]) for S in (A, B)],
           "requests": len(short) // 2}
    print(json.dumps(out))


if __name__ == "__main__":
    if sys.argv[1] == "--compare":
        compare(*sys.argv[2:4])
    else:
        main(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 20)
