# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/pause_sweep_3288.py -- 3.288.B criterion 2: surveys in process, each
from the same start twice -- uninterrupted (`baseline`), and with a person
taking the robot by D-pad mid-survey (`paired`).

    python -m tests.pause_sweep_3288 baseline     # the bar: today's survey outcome rate
    python -m tests.pause_sweep_3288 paired       # the same starts, a D-pad hold in each

The harness is 3.70's (`tests/survey_sweep.py`: the sim house, `FakeNav` for
nav2, `MissionRunner` -> explore -> SafetyController -> MockRobot). The
person is `Person` below: from the press until `LAPSE_S` after the release
(the robot server's `watchdog_timeout_s`, authority lapsing on silence, M4)
every brain verb and goal is answered with the robot server's own refusal
words, the mission's live goal is ended `canceled` at the press (3.97: a
person's move ends a nav2 goal), and the person drives the robot by its
own vetted verbs (a separate `SafetyController`: rule 4 holds in the harness
too). Holds are of every length, from a tap to five minutes.
"""

import json
import math
import sys

from control.mission_runner import EXHAUSTED, MissionRunner
from robot.interface import Preempted
from robot.safety import SafetyController, SafetyViolation
from sim.maps import build_world
from sim.mock_robot import MockRobot
from sim.mock_world import MockWorld
from tests.survey_sweep import HOUSES, TICK_CAP, TIME_LIMIT_S, coverage, starts
from tests.test_explore import FakeNav

SEED = 3288
PER_HOUSE = 7
LAPSE_S = 1.0                   # config/robot.yaml safety.watchdog_timeout_s
# The press, after this many goals the survey had accepted; and how long the
# person holds (s). Cycled over the runs, so every length meets every house.
PRESS_AFTER = (2, 3, 4, 5)
HOLDS_S = (0.2, 1.0, 3.0, 8.0, 20.0, 60.0, 300.0)
# What the person does with the robot while holding it: vetted verbs.
PERSON_MOVES = (("REVERSE", {}), ("LEFT", {"angle": 45}), ("FORWARD", {}))
WHEEL_VERBS = ("drive_forward", "reverse", "turn_left", "turn_right")


def sweep_starts() -> list:
    """N = 21: 7 spread starts in each named house (survey_sweep's rule, seed
    3288); a house with fewer rooms is filled from a second seed."""
    out = []
    for house in HOUSES:
        got, seed = [], SEED
        while len(got) < PER_HOUSE:
            for st in starts(house, PER_HOUSE, seed):
                if len(got) < PER_HOUSE and st[0] not in [g[0] for g in got]:
                    got.append(st)
            seed += 1
        out += [(house, st) for st in got]
    return out


class Person:
    """A person at the D-pad: holds the robot from `press()` until `hold_s`
    later, and the robot server's arbitration keeps refusing the brain for
    `LAPSE_S` after the person's last command."""

    def __init__(self, grid, hold_s: float):
        self.grid, self.hold_s = grid, hold_s
        self.press_at = None
        self.release_at = None
        self.driving = False            # the person's own verbs, not refused
        # What the brain sent while the person held authority.
        self.first_refusal_at = None
        self.wheel_after_refusal = 0    # wheel verbs or goals after the first refusal
        self.probes = 0                 # LOOK_CENTER attempts while held
        self.moved_m = 0.0

    @property
    def lapse_at(self):
        return None if self.release_at is None else self.release_at + LAPSE_S

    def holds(self) -> bool:
        now = self.grid.sim_time
        return self.press_at is not None and self.press_at <= now < self.lapse_at

    def press(self, robot) -> None:
        self.press_at = self.grid.sim_time
        x0, y0 = self.grid.x, self.grid.y
        safety = SafetyController(robot)
        self.driving = True
        try:
            for action, kw in PERSON_MOVES:
                try:
                    safety.check_and_execute(action, **kw)
                except SafetyViolation:
                    pass
        finally:
            self.driving = False
        self.moved_m = math.hypot(self.grid.x - x0, self.grid.y - y0) * 0.3
        # Held from the press: the moves took sim time of their own.
        self.release_at = max(self.grid.sim_time, self.press_at + self.hold_s)

    def refuse(self, who: str, wheel: bool) -> None:
        if self.first_refusal_at is None:
            self.first_refusal_at = self.grid.sim_time
        elif wheel:
            self.wheel_after_refusal += 1
        raise Preempted(f"twin-dpad is driving -- {who} is lower priority and was refused")


class HeldRobot(MockRobot):
    person: Person = None

    def _gate(self, name):
        p = self.person
        if p is not None and not p.driving and p.holds():
            if name == "look_center":
                p.probes += 1
            p.refuse("brain", name in WHEEL_VERBS)


for _name in WHEEL_VERBS + ("look_left", "look_right", "look_center"):
    def _wrap(name):
        base = getattr(MockRobot, name)

        def method(self, *a, **kw):
            self._gate(name)
            return base(self, *a, **kw)
        method.__name__ = name
        return method
    setattr(HeldRobot, _name, _wrap(_name))


class HeldNav(FakeNav):
    """FakeNav, and the press: once the survey has had `press_after` goals
    accepted, the next poll of a live goal is the person's press."""

    def __init__(self, robot, person, press_after):
        super().__init__(robot)
        self.person, self.press_after = person, press_after
        self.accepted = 0
        self.after_lapse = []           # (sim time, from pose) of goals accepted after it

    def set_goal(self, x_m, y_m):
        p = self.person
        if p is not None and p.holds():
            if p.first_refusal_at is None:
                p.first_refusal_at = self.grid.sim_time
            else:
                p.wheel_after_refusal += 1
            self.calls.append(("refused", round(x_m, 2), round(y_m, 2)))
            return {"accepted": False, "reason": "preempted",
                    "detail": "twin-dpad is driving -- ros is lower priority and was refused"}
        reply = super().set_goal(x_m, y_m)
        if reply.get("accepted"):
            self.accepted += 1
            if p is not None and p.lapse_at is not None and self.grid.sim_time >= p.lapse_at:
                self.after_lapse.append((self.grid.sim_time, (self.grid.x, self.grid.y)))
        return reply

    def get_goal(self):
        p = self.person
        if (p is not None and p.press_at is None and self.accepted >= self.press_after
                and self.goal and self.goal["state"] == "active"):
            self.goal["state"] = "canceled"      # 3.97: the person's move ends it
            p.press(self.robot)
        return super().get_goal()


def run(house, start, hold_s=None, press_after=None) -> dict:
    grid = build_world(house)
    (cx, cy), theta, room = start
    grid.x, grid.y, grid.theta = cx + 0.5, cy + 0.5, theta
    robot = HeldRobot(grid, render=False)
    person = Person(grid, hold_s) if hold_s is not None else None
    robot.person = person
    nav = HeldNav(robot, person, press_after or 0)
    world = MockWorld(grid)
    runner = MissionRunner(robot, job="survey", policy="explore", navigator=nav,
                           world=world, mission_time_limit_s=TIME_LIMIT_S,
                           clock=lambda: grid.sim_time, idle=robot.pass_time)
    row = {"house": house, "start": room, "hold_s": hold_s, "press_after": press_after}
    paused_seen = held_ticks = 0
    t0 = grid.sim_time
    try:
        runner.start()
        ticks = 0
        while runner.tick() and ticks < TICK_CAP:
            ticks += 1
            if person is not None and person.holds() and person.first_refusal_at is not None:
                held_ticks += 1
                paused_seen += bool((runner.status().get("paused") or {}).get("by"))
        s = runner.status()
        row.update(outcome=s["outcome"], cancelled_by=s["cancelled_by"],
                   sim_s=round(grid.sim_time - t0, 1), capped=ticks >= TICK_CAP,
                   goals=(s.get("explore") or {}).get("goals_sent"),
                   coverage=coverage(build_world(house), world.get_map()),
                   paused_s=s["budget"]["paused_s"])
        if person is not None:
            resume = nav.after_lapse[0][0] - person.lapse_at if nav.after_lapse else None
            row.update(pressed=person.press_at is not None,
                       wheel_after_refusal=person.wheel_after_refusal,
                       probes=person.probes, moved_m=round(person.moved_m, 2),
                       held_ticks=held_ticks, paused_seen=paused_seen,
                       resume_s=None if resume is None else round(resume, 2))
    except Exception as e:  # noqa: BLE001 -- the sweep counts these
        row.update(outcome="exception", error=f"{type(e).__name__}: {e}")
    return row


def sweep(arm: str) -> list:
    rows = []
    for i, (house, st) in enumerate(sweep_starts()):
        if arm == "baseline":
            rows.append(run(house, st))
        else:
            rows.append(run(house, st, hold_s=HOLDS_S[i % len(HOLDS_S)],
                            press_after=PRESS_AFTER[i % len(PRESS_AFTER)]))
    return rows


def main(argv):
    if not argv or argv[0] not in ("baseline", "paired"):
        sys.exit(__doc__)
    rows = sweep(argv[0])
    for r in rows:
        print(json.dumps(r))
    ok = sum(r["outcome"] == EXHAUSTED for r in rows)
    print(f"{argv[0]}: {ok} of {len(rows)} exhausted")


if __name__ == "__main__":
    main(sys.argv[1:])
