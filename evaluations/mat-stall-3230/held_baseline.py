# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/mat-stall-3230/held_baseline.py

3.230.A: what today's code does against a low thing that HOLDS the wheels
(the doormat's lip, 2026-11-27: the verb's encoder progress stopped at
0-6 mm), measured before any fix so B-E's bars have a "before".

The instrument is 3.263's (`tests/felt_sweep.py`: the same houses, boards,
starts, nav2 stand-in and SLAM-like pose, through `MissionRunner` -> explore
-> the safety layer -> `MockRobot`), with one change: `slip_low` is OFF, so
a translation held by a low cell stops the encoders (the simulator's
long-standing answer for a blocked move) where 3.263's arm counted the
commanded travel. Explore's felt rule is on, as on `dev`.

A *hold* is a sub-step of `MockRobot.step()` in which a translation of
at least MIN_V_M_S was commanded, `GridWorld.translate()` gave less than
was asked, and a low cell alone is what holds the body
(`MockRobot._held_by_low`, the test 3.263's slip count uses): ground truth,
apart from any reading explore uses. A turn a corner clipped is not one.
`hold_s` is the sum of those sub-steps. Holds less than 0.5 s apart are one
*episode*, whose length is its span (the pauses between a navigator's
polls included: it is how long the robot stayed at the lip). An episode
belongs to the board nearest the body when it starts; a *return* is an
episode at a board already held earlier in the same mission.

24 surveys of 900 s take half the cores for about seven minutes: on the
desktop run it under the shared lock (CLAUDE.md 3c):

    python tools/desktop_lock.py shared --why "3.230 held baseline" -- \
    python evaluations/mat-stall-3230/held_baseline.py [--steps inf] [out.json]

3.230.B4: `--steps inf` lays every board as a simulator step that never
yields (`MockRobot(low_steps=inf)`): the same "before", on B's model.
"""

import json
import math
import os
import statistics
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from sim.mock_robot import WHEEL_RADIUS_M, MockRobot      # noqa: E402
from tests import felt_sweep as fs                        # noqa: E402

MIN_V_M_S = 0.02         # robot.ros_drive.MIN_LINEAR_M_S: slower is no translation
MAX_TICKS = 20000


def mission(args):
    """One survey against boards that hold. args: (house, x, y, heading, seed
    [, low_steps]). 3.230.B: `low_steps` makes every board a simulator step
    with that threshold (`MockRobot(low_steps=...)`); inf is a step that
    never yields, B4's arm. Absent or None: A's run, as recorded."""
    house, x, y, heading, seed = args[:5]
    low_steps = args[5] if len(args) > 5 else None
    os.environ["SIM_FLOOR_BAND"] = "0"
    from control.mission_runner import MissionRunner
    from sim.maps import build_world
    world = build_world(house)
    world.x, world.y = x, y
    world.theta = math.radians(heading - 90)
    laid = fs.lay_boards(world, fs.BOARDS, f"{house}-{seed}")
    # None is A's arm whatever SIM_LOW_STEP says (False: off, not the env).
    robot = MockRobot(world, render=False, slip_low=False,
                      low_steps=False if low_steps is None else low_steps)
    holds, rooms, blocked_other = [], set(), [0.0]
    step, translate = robot.step, world.translate
    now = {"calls": None}                      # the step under way: its sub-steps

    def translating(cells, solid=None):
        got = translate(cells, solid=solid)
        calls = now["calls"]
        if calls is not None:
            short = abs(got) < abs(cells) - 1e-12
            calls.append((world.x, world.y) if short and robot._held_by_low(cells) else short)
        return got

    def watched(dt):
        # The command before the step: the step itself never changes it.
        v = (robot._cmd_left_rad_s + robot._cmd_right_rad_s) / 2.0 * WHEEL_RADIUS_M
        t0, now["calls"] = world.sim_time, []
        try:
            out = step(dt)
        finally:
            calls, now["calls"] = now["calls"], None
        rooms.add(world.room_at(math.floor(world.x), math.floor(world.y)))
        if calls and abs(v) >= MIN_V_M_S:
            dt_i = dt / len(calls)             # step() calls translate once a sub-step
            for k, held in enumerate(calls):
                if isinstance(held, tuple):
                    holds.append((t0 + (k + 1) * dt_i, dt_i, held[0], held[1]))
                elif held:
                    blocked_other[0] += dt_i
        return out
    world.translate = translating
    robot.step = watched
    nav = fs.SlipNav(robot)
    pose = fs.SlamPose(world, robot, noise_m=0.0, seed=seed)
    runner = MissionRunner(robot, policy="explore", navigator=nav, world=pose, job="survey",
                           mission_time_limit_s=fs.MISSION_S, clock=lambda: world.sim_time,
                           idle=robot.pass_time, explore_felt="on")
    runner.start()
    ticks = 0
    while runner.tick() and ticks < MAX_TICKS:
        ticks += 1
    agent = runner.agent

    def board(hx, hy):
        return min(laid, key=lambda c: math.hypot(c[0] + 0.5 - hx, c[1] + 0.5 - hy))
    eps = []                                   # [start, end, the board's cell]
    for t, dt_i, hx, hy in holds:
        if eps and t - dt_i - eps[-1][1] <= fs.EPISODE_GAP_S:
            eps[-1][1] = t
        else:
            eps.append([t - dt_i, t, board(hx, hy)])
    returns = sum(1 for i, e in enumerate(eps) if any(e[2] == p[2] for p in eps[:i]))
    m = pose.get_map()
    free = sum(1 for c in m["cells"] if c == 0) * m["resolution_m"] ** 2 if m.get("usable") else 0.0
    events = list(agent.events)
    return {"house": house, "x": x, "y": y, "heading": heading, "seed": seed, "boards": len(laid),
            "low_steps": None if low_steps is None else str(low_steps),   # strict JSON: no Infinity
            "outcome": runner.status().get("outcome"),
            "free_m2": round(free, 2), "rooms": len(rooms - {"unknown"}),
            "goals_sent": agent.goals_sent, "goals_reached": len(agent.goals_reached),
            "escapes": agent.escapes,
            "felt_events": sum(1 for e in events if e["event"] == "felt"),
            "hold_s": round(sum(h[1] for h in holds), 2),
            "episode_s": round(sum(e[1] - e[0] for e in eps), 2),
            "episodes": [[round(e[0], 2), round(e[1] - e[0], 2), list(e[2])] for e in eps],
            "returns": returns,
            "blocked_other_s": round(blocked_other[0], 2),
            "truncated": ticks >= MAX_TICKS,
            "sim_s": round(world.sim_time, 1), "ticks": ticks}


def args_list(n=fs.STARTS, seed=0, low_steps=None):
    return [(house, x, y, h, k, low_steps) for house in fs.HOUSES
            for k, (x, y, h) in enumerate(fs.starts(house, n, seed))]


def verdict(rows):
    eps = [e[1] for r in rows for e in r["episodes"]]
    n = len(rows)
    return {"missions": n,
            "truncated": sum(1 for r in rows if r["truncated"]),
            "robot_s": round(sum(r["sim_s"] for r in rows), 1),
            "missions_with_a_hold": sum(1 for r in rows if r["episodes"]),
            "episodes": len(eps),
            "episode_s_median": round(statistics.median(eps), 2) if eps else None,
            "episode_s_max": max(eps, default=None),
            "episodes_14s_or_more": sum(1 for e in eps if e >= 14.0),
            "episode_s_total": round(sum(eps), 1),
            "hold_s_total": round(sum(r["hold_s"] for r in rows), 1),
            "returns": sum(r["returns"] for r in rows),
            "felt_events": sum(r["felt_events"] for r in rows),
            "blocked_other_s": round(sum(r["blocked_other_s"] for r in rows), 1),
            "free_m2_mean": round(sum(r["free_m2"] for r in rows) / n, 2),
            "rooms_mean": round(sum(r["rooms"] for r in rows) / n, 2),
            "goals_reached_mean": round(sum(r["goals_reached"] for r in rows) / n, 2),
            "escapes_mean": round(sum(r["escapes"] for r in rows) / n, 2)}


if __name__ == "__main__":
    from concurrent.futures import ProcessPoolExecutor
    argv = sys.argv[1:]
    steps = None
    if argv[:1] == ["--steps"]:            # 3.230.B4: `--steps inf`
        from sim.mock_robot import low_step_setting
        if len(argv) < 2 or low_step_setting(argv[1]) is None:
            sys.exit("--steps takes 'on', 'inf' or a threshold in m/s")
        steps, argv = low_step_setting(argv[1]), argv[2:]
    out_path = argv[0] if argv else None
    with ProcessPoolExecutor(max(1, (os.cpu_count() or 2) // 2)) as ex:
        rows = list(ex.map(mission, args_list(low_steps=steps)))
    v = verdict(rows)
    print(json.dumps(v, indent=1))
    if out_path:
        with open(out_path, "w") as fh:
            json.dump({"verdict": v, "rows": rows}, fh, indent=1)
