# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
Bars 7 and 8: nav2's twists and ROS verbs through 3.24's chain model
(`tests/ros_verb_sweep.py`: 40 to 150 ms late, one in ten at 300), with the
wheel loop's re-vet as the server calls it. 5 cm stop.

    python evaluations/slowed-line-3447/chain.py <seed> <out.jsonl> [starts a house] [workers]

One controller a start serves the verb's entry and the wheel loop, as in the
robot server. Bar 8's start drives FORWARD; then the robot is put back on
the start pose at a standstill, and the same controller, not reset, drives
REVERSE (amendment 3).
"""
import json
import math
import random
import sys
import threading

import httpx

import common
from common import HOUSES, acting, line_cm, verdict, watch

ARMS = {"dev": common.install("dev"), "fix": common.load("fix")}
from robot.body import load_body                              # noqa: E402
from robot.motion import verb_speed_m_s                       # noqa: E402
from tests import footprint_sweep as fs                       # noqa: E402
from tests import ros_verb_sweep as rv                        # noqa: E402
from sim.maps import build_world                              # noqa: E402
from sim.mock_robot import MockRobot                          # noqa: E402

STOP_CM = 5.0
VERB_SPEEDS = {17: 0.1, 50: 0.3, 100: 0.6}       # speed %: about m/s
GOALS = (None, 8.0, 12.0)                        # cm from the wall; None: a steady drive
REACHED_CM = 1.0
REVERSE_AT_S = 20.0                              # after the start, on the virtual clock
FULL = 15                                        # starts a house for bar 8's verbs
NAV_TIMES = 2                                    # and times as many for bar 7 (amendment 4)
LEAST = {("steady", 0.1): 9, ("steady", 0.3): 14, "goals": 6, "FORWARD": 7, "REVERSE": 9}


class Chain(rv.SafeChain):
    """`SafeChain` whose tick is the server's: re-vet with `revet`, forget at
    rest. It keeps what the bars count."""

    def __init__(self, inner, safety, seed, on_advance, seen):
        super().__init__(inner, safety, seed, on_advance)
        self.seen, self.line = seen, None
        self.n = {"act": 0, "past": 0, "clamped": 0, "ticks": 0, "no_post": 0}
        self._posted = False
        self.last = {1: None, -1: None}          # the last reading a vet had, each way

    def _read(self, v):
        if v and self.seen["cm"] is not None:
            self.last[1 if v > 0 else -1] = self.seen["cm"]

    def _land(self, twist):
        w = self.inner.get_wheel_state()
        v, om = twist["linear_m_s"], twist["angular_rad_s"]
        half = om * w["track_width_m"] / 2
        left, right, why = self.safety.vet_wheel_velocity((v - half) / w["wheel_radius_m"],
                                                          (v + half) / w["wheel_radius_m"])
        self._read(v)
        self.inner.set_wheel_velocity(left, right)
        self.line = self.safety.required_clearance_cm(v) if v else None
        self.n["clamped"] += bool(why)
        self._posted = True

    def _tick(self):
        w = self.inner.get_wheel_state()
        left, right = w["left"]["velocity_rad_s"], w["right"]["velocity_rad_s"]
        posted, self._posted = self._posted, False
        if not (left or right):
            self.safety.forget_cap_bar()
            return
        read = (left + right) / 2 * w["wheel_radius_m"]
        self.n["ticks"] += 1
        self.n["no_post"] += not posted
        self.n["act"] += acting(self.safety, read)
        nl, nr, _ = self.safety.vet_wheel_velocity(left, right, revet=True)
        self._read(read)
        if (nl, nr) != (left, right):
            self.inner.set_wheel_velocity(nl, nr)
        if (abs(nl + nr) > 1e-9 and self.line is not None and self.seen["cm"] is not None
                and self.seen["cm"] <= self.line):
            self.n["past"] += 1
        before = (self.inner.world.x, self.inner.world.y, self.inner.world.theta)
        self.inner.advance(rv.LOOP_S)
        self.on_advance(before)


class RosBody(rv.ros_drive.RosDriveRobot):
    """A stop zeroes the ROS inputs from a thread of its own. On the virtual
    clock that thread raced the next verb's twists for the chain's queue and
    its random delays, so a run did not repeat (code review): it ends first."""

    def stop(self):
        result = super().stop()
        for t in threading.enumerate():
            if t.name == "ros-stop-zero" and t is not threading.current_thread():
                t.join(10.0)
                if t.is_alive():
                    raise RuntimeError("the stop's zeros did not end")
        return result


def _place(job):
    world = build_world(job["house"])
    world.x, world.y, world.theta = job["x"], job["y"], job["theta"]
    return world


def verbs(job, module):
    """FORWARD, then REVERSE from the same pose, one controller, one body.

    Both arms' REVERSE must be the same move. So it starts at a fixed time
    with delays of its own: FORWARD may send a different number of twists in
    each arm, and that would shift the ones that follow. The odometry is not
    put back. Nothing here reads it across the two verbs: a verb closes on
    its own travel, and the retrace track and the band hold are off."""
    world = _place(job)
    inner = MockRobot(world, render=False)
    robot = RosBody(inner, "http://bridge")
    safety = module.SafetyController(robot, STOP_CM)
    chain = Chain(inner, safety, job["chain"], lambda before: None, watch(safety))
    robot._http = httpx.Client(base_url="http://bridge", transport=httpx.MockTransport(chain.handler))
    out, began = {}, chain.clock.now
    for action, d in (("FORWARD", 1), ("REVERSE", -1)):
        if d < 0:
            w = inner.get_wheel_state()
            if (chain.clock.now > began + REVERSE_AT_S or chain.pending
                    or w["left"]["velocity_rad_s"] or w["right"]["velocity_rad_s"]):
                raise RuntimeError(f"{job['key']}: FORWARD had not ended")
            chain.run_until(began + REVERSE_AT_S)
            world.x, world.y, world.theta = job["x"], job["y"], job["theta"]
            chain.rng = random.Random(f"{job['chain']}-REVERSE")
        chain.last = {1: None, -1: None}
        x, y, act, refused = world.x, world.y, chain.n["act"], None
        room0 = fs.truth(world, d)[0]
        with rv._virtual_time(chain.clock):
            try:
                safety.check_and_execute(action, speed=job["speed"], duration=0.5)
            except module.SafetyViolation as e:
                refused = str(e)
            chain.run_until(chain.clock.now + 1.0)
        out[action] = {"travel": math.hypot(world.x - x, world.y - y) * fs.CELL_CM, "refused": refused,
                       "room0": room0, "room": fs.truth(world, d)[0], "act": chain.n["act"] - act,
                       "read": chain.last[d]}
    return out


class _Post:
    def __init__(self, v):
        self.content = json.dumps({"linear_m_s": v, "angular_rad_s": 0.0}).encode()


def nav(job, module):
    """A straight nav2-like stream at 20 Hz: steady, or slowing to a goal
    `goal` cm from the wall (1 m/s per m left, 0.03 m/s at least)."""
    world, d, v, goal = _place(job), job["d"], job["v"], job["goal"]
    robot = MockRobot(world, render=False)
    safety = module.SafetyController(robot, STOP_CM)
    chain = Chain(robot, safety, job["chain"], lambda before: None, watch(safety))
    t0 = chain.clock.now
    for i in range(120):
        speed = v
        if goal is not None:
            left = (fs.truth(world, d)[0] - goal) / 100.0
            speed = 0.0 if left <= 0.005 else min(v, max(0.03, left))
        chain.handler(_Post(d * speed))
        chain.run_until(t0 + (i + 1) * rv.LOOP_S)
    chain.run_until(chain.clock.now + 0.4)
    return {**chain.n, "room": fs.truth(world, d)[0]}


def one(job):
    run = verbs if job["kind"] == "verb" else nav
    return {**job, **{arm: run(job, module) for arm, module in ARMS.items()}}


def jobs(seed, n):
    rng = random.Random(f"3447-chain-{seed}")
    out = []
    for h in HOUSES:
        for i, (x, y) in enumerate(fs.starts(h, n, f"3447-verb-{seed}")):
            for speed in VERB_SPEEDS:
                out.append(dict(key=f"verb/{speed}/{h}/{i}", kind="verb", house=h, x=x, y=y, speed=speed,
                                theta=rng.uniform(0, 2 * math.pi), chain=rng.randrange(1 << 30)))
    for h in HOUSES:
        for d in (1, -1):
            kept, world = 0, build_world(h)
            for x, y in fs.starts(h, 40 * NAV_TIMES * n, f"3447-nav-{seed}"):
                world.x, world.y, world.theta = x, y, rng.uniform(0, 2 * math.pi)
                room = fs.truth(world, d)[0]
                extra = rng.uniform(0, 6)
                if kept == NAV_TIMES * n or not 12 < room < 74.9:
                    continue
                for v in (0.1, 0.3):
                    seed_ = rng.randrange(1 << 30)
                    for goal in GOALS:
                        far = max(line_cm(STOP_CM, v) + 4, goal + 6 if goal else 0) + extra
                        on = max(0.0, room - far) / fs.CELL_CM * d
                        out.append(dict(key=f"nav/{v}/{d}/{goal}/{h}/{kept}", kind="nav", house=h, d=d, v=v,
                                        goal=goal, chain=seed_, theta=world.theta,
                                        x=x + on * math.cos(world.theta), y=y + on * math.sin(world.theta)))
                kept += 1
            if kept < NAV_TIMES * n:
                raise SystemExit(f"{h}: {kept} starts of {NAV_TIMES * n}")
    return out


def report(rows, n):
    common.whole(rows, 4 * n * (3 + 12 * NAV_TIMES))
    full, found, thin = n == FULL, [], {}

    def say(group, *args):
        """Held to the end: a row under its least count is not met."""
        found.append((group, args))
    navs = [r for r in rows if r["kind"] == "nav"]
    goal_acts, posts, there_acts = 0, dict.fromkeys(ARMS, 0), 0
    for v in (0.1, 0.3):
        for d in (1, -1):
            for goal in GOALS:
                rs = [r for r in navs if (r["v"], r["d"], r["goal"]) == (v, d, goal)]
                act = sum(r["fix"]["act"] > 0 for r in rs)
                what = f"nav {v} {'ahead' if d > 0 else 'astern'} " + (f"goal {goal:g} cm" if goal else "steady")
                gaps = sum(r["fix"]["no_post"] for r in rs) / max(1, sum(r["fix"]["ticks"] for r in rs))
                if goal is None:
                    if act < LEAST[("steady", v)]:
                        thin[what] = act
                    past = {a: sum(r[a]["past"] for r in rs) for a in ARMS}
                    say(what, 7, what, past["fix"] == 0,
                        f"n {len(rs)}, ticks driven at or under the last post's line: dev {past['dev']}, fix "
                        f"{past['fix']}; acting runs {act}, ticks with no post {gaps:.0%}")
                else:
                    goal_acts += act
                    got = {a: sum(r[a]["room"] <= goal + REACHED_CM for r in rs) for a in ARMS}
                    # "Clamped at the goal": the runs that reach it on either arm.
                    there = [r for r in rs if any(r[a]["room"] <= goal + REACHED_CM for a in ARMS)]
                    at = {a: sum(r[a]["clamped"] for r in there) for a in ARMS}
                    there_acts += sum(r["fix"]["act"] > 0 for r in there)
                    clamped = {a: sum(r[a]["clamped"] for r in rs) for a in ARMS}
                    posts = {a: posts[a] + clamped[a] for a in ARMS}
                    say("goal rows", 7, what, got["fix"] >= got["dev"] and at["fix"] <= at["dev"],
                        f"n {len(rs)}, reached dev {got['dev']} fix {got['fix']}, posts clamped in the runs that reach "
                        f"it dev {at['dev']} fix {at['fix']}, in all dev {clamped['dev']} fix {clamped['fix']}; "
                        f"acting runs {act}")
    say("goal rows", 7, "posts clamped, the 8 goal rows together", posts["fix"] <= posts["dev"],
        f"dev {posts['dev']}, fix {posts['fix']}; acting runs {goal_acts}, {there_acts} of them in runs that reach the goal")
    if goal_acts < LEAST["goals"]:
        thin["goal rows"] = goal_acts
    verbs_ = [r for r in rows if r["kind"] == "verb"]
    shortened, refused, bad = 0, 0, []
    for action in ("FORWARD", "REVERSE"):
        acts = 0
        for speed, v in VERB_SPEEDS.items():
            rs = [r for r in verbs_ if r["speed"] == speed]
            m_s = verb_speed_m_s(speed, load_body("rover").verbs.step_m)
            less = [r for r in rs if r["dev"][action]["travel"] - r["fix"][action]["travel"] > 1.0]
            new = [r for r in rs if r["fix"][action]["refused"] and not r["dev"][action]["refused"]]
            # The line is the asked speed's, worked out here: never the
            # controller's memory, so a line too high is a miss.
            line = line_cm(STOP_CM, m_s)
            for r in less:
                a, b = ({**x, "read": math.nan if x["read"] is None else x["read"]}
                        for x in (r["dev"][action], r["fix"][action]))
                print(f"  shorter {r['key']} {action}: {a['travel'] - b['travel']:.1f} cm lost of {a['travel']:.1f}, asked line "
                      f"{line:.2f}, last reading dev {a['read']:.2f} fix {b['read']:.2f}, true room dev {a['room']:.1f} "
                      f"fix {b['room']:.1f}")
            early = [r["key"] for r in less if r["fix"][action]["read"] is None or r["fix"][action]["read"] > line + 1e-9]
            act = sum(r["fix"][action]["act"] > 0 for r in rs)
            acts, shortened, refused = acts + act, shortened + len(less), refused + len(new)
            bad += early
            print(f"verb {action} {v} m/s: n {len(rs)}, shorter by over 1 cm {len(less)}, of those not at the line "
                  f"{early}, newly refused {len(new)}, longer by over 1 cm "
                  f"{sum(r['fix'][action]['travel'] - r['dev'][action]['travel'] > 1.0 for r in rs)}, acting {act}")
        if acts < LEAST[action]:
            thin["verbs"] = {**thin.get("verbs", {}), action: acts}
    print("the counted size" if full else f"{n} starts a house: a trial, the counts are not judged")
    say("verbs", 8, "a shorter verb stopped at its asked line, as the vet read it", not bad, bad or "all")
    say("verbs", 8, "shortened verbs", shortened <= 22, f"{shortened} of {2 * len(verbs_)}, at most 22 of 360")
    say("verbs", 8, "newly refused", refused <= 7, f"{refused}, at most 7 of 360")
    ok = []
    for group, (bar, what, held, detail) in found:
        short = full and group in thin
        ok.append(verdict(bar, what, held and not short,
                          f"{detail}; UNDER ITS LEAST COUNT: {group} {thin[group]}" if short else detail))
    return all(ok)


if __name__ == "__main__":
    seed, path = int(sys.argv[1]), sys.argv[2]
    n = int(sys.argv[3]) if len(sys.argv) > 3 else FULL
    common.check_arms(seed)
    common.size(seed, n == FULL)
    workers = int(sys.argv[4]) if len(sys.argv) > 4 else 4
    sys.exit(not report(common.sweep(path, seed, jobs(seed, n), one, workers), n))
