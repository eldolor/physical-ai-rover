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

3.230.C: `--held` turns explore's `explore_held` on, and nav2's stand-in
becomes `HeldNav`: `tests/felt_sweep.py`'s `SlipNav` with the robot server's
wheel-loop bookkeeping (`robot/hold_run.py` `HoldRun`, fed the vetted setpoint
and the wheel reading every period, as `robot/server.py` feeds it) and its
`held` on the goal reply, as `GET /world/goal` reports it. C's counts are
added to every row: the time from each episode's start to its first mark,
episodes at a board whose felt mark was live when they began (the agent's
own hazard list, read at the hold), and held verdicts with no ground-truth
hold near them (false verdicts).

    python evaluations/mat-stall-3230/held_baseline.py --steps inf [--held] [out.json]

3.230.C6-C8: `--climb on|off` (implies `--held`): half of each house's boards
(alternate ones, in the order they were laid) are steps a push at or above
CLIMBABLE_M_S crosses -- above nav2's 0.20 m/s and under the climb's 0.30
m/s -- and the other half never yield; explore's `explore_climb` on or off.
Each climb is recorded on ground truth: sim time, the body's travel and
heading change, `step_hold_s` spent during it, the travel-to-contact ahead
at its start (`tests/footprint_sweep.py` `truth()`), the board and whether
the body crossed it (`MockRobot.step_crossings`).

    python evaluations/mat-stall-3230/held_baseline.py --climb on|off [out.json]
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
CLIMBABLE_M_S = 0.25     # C6-C8: half the boards yield to a push at this or more
MARKED_M = 0.45          # a felt mark this near a board's centre marks that board
LATENCY_AFTER_S = 1.5    # a mark this long after an episode's end still is its own
FALSE_GAP_S = 2.0        # a held verdict with no hold this near it is a false one


class HeldNav(fs.SlipNav):
    """`SlipNav` with the robot server's hold bookkeeping (module docstring).
    Each period the wheel reading is taken before the setpoint acts, and the
    vetted setpoint is what the period drives: `robot/server.py`'s order."""

    def __init__(self, robot):
        super().__init__(robot)
        from robot.hold_run import HoldRun
        self.hold = HoldRun()
        self.found = []                      # every record HoldRun found

    def set_goal(self, x_m, y_m):
        self.hold.reset()
        return super().set_goal(x_m, y_m)

    def cancel_goal(self):
        self.hold.reset()
        return super().cancel_goal()

    def _clearance(self, v):
        return (self.safety.forward_clearance() if v > 0 else self.safety.reverse_clearance())

    def get_goal(self):
        robot, world = self.robot, self.grid
        advance = robot.advance

        def fed(dt):
            v = (robot._cmd_left_rad_s + robot._cmd_right_rad_s) / 2.0 * WHEEL_RADIUS_M
            if abs(v) < MIN_V_M_S:
                self.hold.idle()
            else:
                rec = self.hold.sample(world.sim_time, v, robot.get_wheel_state(),
                                       delivered=None, driver="ros", clearance=self._clearance)
                if rec is not None:
                    self.found.append(rec)
            return advance(dt)
        robot.advance = fed
        try:
            reply = super().get_goal()
        finally:
            del robot.advance                   # back to the class's own
        held = self.hold.snapshot(world.sim_time)
        goal = reply.get("goal")
        if held is not None and isinstance(goal, dict) and goal.get("state") == "active":
            reply = {**reply, "held": held}
        return reply


def mission(args):
    """One survey against boards that hold. args: (house, x, y, heading, seed
    [, low_steps]). 3.230.B: `low_steps` makes every board a simulator step
    with that threshold (`MockRobot(low_steps=...)`); inf is a step that
    never yields, B4's arm. Absent or None: A's run, as recorded.
    `SIM_FLOOR_BAND=0` holds only for the survey (restored after, as 3.279
    did for felt_sweep: a leaked value fails the floor-band tests).
    """
    saved_band = os.environ.get("SIM_FLOOR_BAND")
    os.environ["SIM_FLOOR_BAND"] = "0"
    try:
        return _mission(args)
    finally:
        if saved_band is None:
            os.environ.pop("SIM_FLOOR_BAND", None)
        else:
            os.environ["SIM_FLOOR_BAND"] = saved_band


def _mission(args):
    house, x, y, heading, seed = args[:5]
    low_steps = args[5] if len(args) > 5 else None
    held_on = bool(args[6]) if len(args) > 6 else False
    climb = args[7] if len(args) > 7 else None     # None: no climb arm; True/False: on/off
    tilt = bool(args[8]) if len(args) > 8 else False   # C9: boards as bumps, the guard armed
    # 3.230.C amendment 2's added count (B's capped push) is C's: B's own
    # records and pins (`args` of 5 or 6) keep the counter they were made with.
    count_capped = len(args) > 6
    from control.mission_runner import MissionRunner
    from sim.maps import build_world
    world = build_world(house)
    world.x, world.y = x, y
    world.theta = math.radians(heading - 90)
    laid = fs.lay_boards(world, fs.BOARDS, f"{house}-{seed}")
    climbable = set(laid[::2]) if climb is not None else set()
    if climb is not None:
        low_steps = {c: (CLIMBABLE_M_S if c in climbable else math.inf) for c in laid}
    if tilt:
        # C9: each board is also a strip the chassis rides over (3.247's
        # terrain), so a climb tilts it, and the board's height.
        from sim.chassis_tilt import add_bump
        for cx, cy in laid:
            y_m = (cy + 0.5) * fs.CELL
            add_bump(world, (cx * fs.CELL, y_m), ((cx + 1) * fs.CELL, y_m), fs.CELL,
                     fs.BOARD_HEIGHT_M, "board")
    # None is A's arm whatever SIM_LOW_STEP says (False: off, not the env).
    robot = MockRobot(world, render=False, slip_low=False,
                      low_steps=False if low_steps is None else low_steps)
    holds, rooms, blocked_other = [], set(), [0.0]
    live = {"agent": None}                     # the agent, once the runner has made it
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
        sh0 = robot.step_hold_s
        try:
            out = step(dt)
        finally:
            calls, now["calls"] = now["calls"], None
        rooms.add(world.room_at(math.floor(world.x), math.floor(world.y)))
        counted = 0.0
        if calls and abs(v) >= MIN_V_M_S:
            dt_i = dt / len(calls)             # step() calls translate once a sub-step
            for k, held in enumerate(calls):
                if isinstance(held, tuple):
                    t_i = t0 + (k + 1) * dt_i
                    holds.append((t_i, dt_i, held[0], held[1], marked_at(t_i, held)))
                    counted += dt_i
                elif held:
                    blocked_other[0] += dt_i
        # 3.230.C amendment 2: B's capped push (a step under the chassis) is
        # held with no short translate; the simulator's own `step_hold_s`
        # counts it. What it adds beyond the short-translate count is a hold
        # at the body's place, at the step's end.
        extra = robot.step_hold_s - sh0 - counted
        if count_capped and extra > 1e-9 and abs(v) >= MIN_V_M_S:
            at = (world.x, world.y)
            holds.append((world.sim_time, extra, at[0], at[1], marked_at(world.sim_time, at)))
        return out
    def board(hx, hy):
        return min(laid, key=lambda c: math.hypot(c[0] + 0.5 - hx, c[1] + 0.5 - hy))

    def marked_at(t, at):
        """Whether a felt mark on the agent's list at `t` is within MARKED_M
        of the centre of the board this hold is at (C2's "a board whose mark
        is live"): the agent's state, read beside the ground-truth hold."""
        agent = live["agent"]
        hz = getattr(agent, "hazards", None) if agent is not None else None
        if hz is None:
            return False
        bx, by = board(*at)
        cx, cy = (bx + 0.5) * fs.CELL, (by + 0.5) * fs.CELL
        # The list's own entries ([id, x, y, last_seen, source, label, ttl]),
        # read without expiring them: a reader must not change the agent.
        return any(h[4] == "felt" and t - h[3] <= h[6] and math.hypot(h[1] - cx, h[2] - cy) <= MARKED_M
                   for h in list(hz._items))
    world.translate = translating
    robot.step = watched
    nav = HeldNav(robot) if held_on else fs.SlipNav(robot)
    pose = fs.SlamPose(world, robot, noise_m=0.0, seed=seed)
    runner = MissionRunner(robot, policy="explore", navigator=nav, world=pose, job="survey",
                           mission_time_limit_s=fs.MISSION_S, clock=lambda: world.sim_time,
                           idle=robot.pass_time, explore_felt="on",
                           explore_held="on" if held_on else "off")
    live["agent"] = runner.agent
    guard = None
    if tilt:
        from robot.tilt_guard import TiltGuard
        guard = TiltGuard(robot, clock=lambda: world.sim_time)
        runner.agent.safety.tilt = guard
        nav.safety.tilt = guard
    climbs = []
    if climb is not None:
        from tests.footprint_sweep import truth
        agent_ = runner.agent
        agent_.climb_on = bool(climb)
        do_climb = agent_._do_climb

        def recorded(item):
            x0, y0, th0, t0 = world.x, world.y, world.theta, world.sim_time
            h0, c0 = robot.step_hold_s, robot.step_crossings
            trips0 = guard.trips if guard is not None else 0
            # C7 on ground truth: travel to contact with what the lidar sees
            # (walls, tall things), the low boards left out.
            objects, low = world.objects, set(world.low_cells)
            world.objects = {c: v for c, v in objects.items() if c not in low}
            try:
                ahead_cm = truth(world, +1)[0]
            finally:
                world.objects = objects
            b = board(x0, y0)
            b = tuple(b)
            # C9: the body's travel after the guard tripped during this push.
            after_trip = {"at": None, "m": 0.0}
            stepping = robot.step

            def tracked(dt):
                p0 = (world.x, world.y)
                res = stepping(dt)
                if guard is not None and guard.trips > trips0:
                    if after_trip["at"] is None:
                        after_trip["at"] = world.sim_time
                    else:
                        after_trip["m"] += math.hypot(world.x - p0[0], world.y - p0[1]) * fs.CELL
                return res
            robot.step = tracked
            try:
                out = do_climb(item)
            finally:
                robot.step = stepping
            climbs.append({"t": round(t0, 2), "s": round(world.sim_time - t0, 3),
                           "x_m": round(x0 * fs.CELL, 3), "y_m": round(y0 * fs.CELL, 3),
                           "travel_m": round(math.hypot(world.x - x0, world.y - y0) * fs.CELL, 3),
                           "turn_deg": round(abs(math.degrees((world.theta - th0 + math.pi)
                                                              % (2 * math.pi) - math.pi)), 2),
                           "held_s": round(robot.step_hold_s - h0, 3),
                           "crossings": robot.step_crossings - c0,
                           # Truth for a climb from the lip: the board is under the chassis
                           # after it (B's `step_crossings` does not count a step already
                           # touched before the push).
                           "mounted": any(tuple(b) in m for m in robot._mounted),
                           "ahead_cm": None if ahead_cm == math.inf else round(ahead_cm, 1),
                           "board": list(b), "climbable": b in climbable,
                           "board_m": round(math.hypot((b[0] + 0.5 - x0), (b[1] + 0.5 - y0)) * fs.CELL, 3),
                           "crossed": agent_._climbs[-1][3] if agent_._climbs else None,
                           "executed": bool(out[1]) if isinstance(out, tuple) else None,
                           "tripped": (guard.trips - trips0) if guard is not None else 0,
                           # C9: travel after the step in which the guard tripped (the
                           # push going on past the trip).
                           "after_trip_m": round(after_trip["m"], 4)})
            return out
        agent_._do_climb = recorded
    runner.start()
    ticks = 0
    while runner.tick() and ticks < MAX_TICKS:
        ticks += 1
    agent = runner.agent
    eps = []                                   # [start, end, the board's cell, marked at start]
    for t, dt_i, hx, hy, marked in holds:
        if eps and t - dt_i - eps[-1][1] <= fs.EPISODE_GAP_S:
            eps[-1][1] = t
        else:
            eps.append([t - dt_i, t, board(hx, hy), marked])
    returns = sum(1 for i, e in enumerate(eps) if any(e[2] == p[2] for p in eps[:i]))
    m = pose.get_map()
    free = sum(1 for c in m["cells"] if c == 0) * m["resolution_m"] ** 2 if m.get("usable") else 0.0
    events = list(agent.events)
    held_t = [e["t"] for e in events if e["event"] == "felt" and e.get("cause") == "held"]
    latencies = []
    for a, b, _c, _m in eps:
        hits = [t for t in held_t if a - 0.01 <= t <= b + LATENCY_AFTER_S]
        if hits:
            latencies.append(round(hits[0] - a, 2))
    false_held = sum(1 for t in held_t
                     if not any(a - FALSE_GAP_S <= t <= b + FALSE_GAP_S for a, b, _c, _m in eps))
    return {"house": house, "x": x, "y": y, "heading": heading, "seed": seed, "boards": len(laid),
            "low_steps": None if low_steps is None else str(low_steps),   # strict JSON: no Infinity
            "outcome": runner.status().get("outcome"),
            "free_m2": round(free, 2), "rooms": len(rooms - {"unknown"}),
            "goals_sent": agent.goals_sent, "goals_reached": len(agent.goals_reached),
            "escapes": agent.escapes,
            "felt_events": sum(1 for e in events if e["event"] == "felt"),
            "hold_s": round(sum(h[1] for h in holds), 2),
            "episode_s": round(sum(e[1] - e[0] for e in eps), 2),
            # C's rows add whether the board's mark was live (B's keep their form).
            "episodes": [[round(e[0], 2), round(e[1] - e[0], 2), list(e[2])]
                         + ([bool(e[3])] if count_capped else []) for e in eps],
            "returns": returns,
            "held_on": held_on,
            "held_events": len(held_t),
            "held_false": false_held,
            "marked_returns": sum(1 for e in eps if e[3]),
            "latencies": latencies,
            "goal_holds_found": len(getattr(nav, "found", ())),
            "climb": climb, "climbs": climbs, "tilt": tilt,
            "trips": guard.trips if guard is not None else 0, "climbable": [list(c) for c in sorted(climbable)],
            "blocked_other_s": round(blocked_other[0], 2),
            "truncated": ticks >= MAX_TICKS,
            "sim_s": round(world.sim_time, 1), "ticks": ticks}


def args_list(n=fs.STARTS, seed=0, low_steps=None, held=False, climb=None, tilt=False):
    return [(house, x, y, h, k, low_steps, held, climb, tilt) for house in fs.HOUSES
            for k, (x, y, h) in enumerate(fs.starts(house, n, seed))]


def climb_verdict(rows):
    """C6-C8 from the rows' climbs and episodes (ground truth)."""
    cl = [dict(c, mission=i) for i, r in enumerate(rows) for c in r.get("climbs", ())]
    first = {}
    for c in cl:
        first.setdefault((c["mission"], tuple(c["board"])), c)
    near = [c for c in first.values() if c["board_m"] <= 0.6]
    climbable = [c for c in near if c["climbable"]]
    hard = [c for c in near if not c["climbable"]]
    # A return to a non-climbable board after its failed climb.
    returns_hard = 0
    for i, r in enumerate(rows):
        failed = {tuple(c["board"]): c["t"] for c in r.get("climbs", ())
                  if not c["climbable"] and not c["crossed"]}
        returns_hard += sum(1 for e in r["episodes"] if tuple(e[2]) in failed
                            and e[0] > failed[tuple(e[2])] + 1.0)
    return {"climbs": len(cl),
            # C6: a climb within 0.45 m of an earlier failed one, same mission.
            "second_climbs": sum(1 for i, c in enumerate(cl) for d in cl[:i]
                                 if d["mission"] == c["mission"] and not d["crossed"]
                                 and math.hypot(c["x_m"] - d["x_m"], c["y_m"] - d["y_m"]) < 0.45),
            "travel_m_max": max((c["travel_m"] for c in cl), default=None),
            "s_max": max((c["s"] for c in cl), default=None),
            "held_s_max": max((c["held_s"] for c in cl), default=None),
            "turn_deg_max": max((c["turn_deg"] for c in cl), default=None),
            "ahead_cm_min": min((c["ahead_cm"] for c in cl if c["ahead_cm"] is not None), default=None),
            "first_climbs_at_a_board": len(near),
            "climbable_first": len(climbable),
            # Crossed on ground truth: the body crossed a step during the push.
            "climbable_crossed": sum(1 for c in climbable if c["mounted"]),
            "hard_first": len(hard), "hard_crossed": sum(1 for c in hard if c["mounted"]),
            "agent_crossed_not_truth": sum(1 for c in cl if c["crossed"] and not c["mounted"]),
            "climbs_under_48cm_ahead": sum(1 for c in cl if c["ahead_cm"] is not None
                                           and c["ahead_cm"] < 30.0 + 18.0),
            "hard_returns_after_failed_climb": returns_hard,
            "climbs_tripped": sum(1 for c in cl if c.get("tripped")),
            "went_on_after_trip": sum(1 for c in cl if c.get("after_trip_m", 0) > 0.005),
            "trips": sum(r.get("trips", 0) for r in rows)}


def verdict(rows):
    eps = [e[1] for r in rows for e in r["episodes"]]
    lats = sorted(x for r in rows for x in r.get("latencies", ()))
    n = len(rows)
    return {"missions": n,
            "held_on": any(r.get("held_on") for r in rows),
            "held_events": sum(r.get("held_events", 0) for r in rows),
            "held_false": sum(r.get("held_false", 0) for r in rows),
            "marked_returns": sum(r.get("marked_returns", 0) for r in rows),
            "latency_median": round(statistics.median(lats), 2) if lats else None,
            "latency_max": max(lats, default=None),
            "latencies": len(lats),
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
    held = argv[:1] == ["--held"]          # 3.230.C
    if held:
        argv = argv[1:]
    climb = None
    if argv[:1] == ["--climb"]:            # 3.230.C6-C8
        if len(argv) < 2 or argv[1] not in ("on", "off"):
            sys.exit("--climb takes on or off")
        climb, held, argv = argv[1] == "on", True, argv[2:]
    tilt = argv[:1] == ["--tilt"]          # C9
    if tilt:
        argv = argv[1:]
    out_path = argv[0] if argv else None
    with ProcessPoolExecutor(max(1, (os.cpu_count() or 2) // 2)) as ex:
        work = args_list(low_steps=steps, held=held, climb=climb, tilt=tilt)
        if not held and climb is None:
            work = [a[:6] for a in work]   # B's form: B's counter and rows (review)
        rows = list(ex.map(mission, work))
    v = verdict(rows)
    if climb is not None:
        v["climb"] = climb_verdict(rows)
    print(json.dumps(v, indent=1))
    if out_path:
        with open(out_path, "w") as fh:
            json.dump({"verdict": v, "rows": rows}, fh, indent=1)
