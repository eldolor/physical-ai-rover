# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/dock_pause_sweep_3288e.py -- 3.288.E: a person's D-pad take-over on
the trip home and on the charger, in process
(`docs/plans/ros-alignment/3.288-dpad-ends-mission.md`, E1-E3).

    .venv/bin/python -m tests.dock_pause_sweep_3288e baseline <out.jsonl>
    .venv/bin/python -m tests.dock_pause_sweep_3288e paired <out.jsonl>
    .venv/bin/python -m tests.dock_pause_sweep_3288e charge <out.jsonl>
    .venv/bin/python -m tests.dock_pause_sweep_3288e verdict <dir>   # <dir>/{baseline,paired,charge}.jsonl

The trip home (E1, E2): 3.156.B's harness (`tests/dock_sweep.py`:
`MissionRunner` -> explore -> SafetyController -> `MockRobot` with
`exact_verbs`, the inflated `VettedNav` for nav2, the dock the start pose,
limit 1200 s) and 3.288.B's person (`tests/pause_sweep_3288.py`: from the
press until `LAPSE_S` after the release every brain verb and goal is refused
with the robot server's own words, the live goal is ended `canceled` at the
press, and the person drives the robot by its own vetted verbs). N = 21
starts, each run unpressed (`baseline`) and with a press on the trip home
(`paired`): odd runs at the trip's first accepted goal (`goal`), even runs
at its first goal send, which is refused (`start`; amended from "its first
verb of the final approach", which the dev run never reached: the inflated
nav lands most trips within the creep's tolerance); holds cycled over
0.2-300 s.

The charger (E3, `charge`): 3.156.D's harness (`tests/test_resume_recharge.py`:
`home_first_floor`, a search for a unicorn that runs the battery down, the
charge stand-in at 0.05 V/s), a press 2 s into the charge, holds of 1, 8 and
60 s, the person turning the robot on the dock (`stationary`) or driving it
off (`moved`).
"""

import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tests.pause_sweep_3288 import HeldRobot, Person  # noqa: E402

HOLDS_S = (0.2, 1.0, 3.0, 8.0, 20.0, 60.0, 300.0)
PER = 7
CASES = (("scaled_house", "find"), ("home_first_floor", "find"), ("scaled_house", "survey"))
LIMIT_S = 1200.0
FLOOR_V = 10.5
TICK_CAP = 20000
CHARGE_HOLDS_S = (1.0, 8.0, 60.0)
CHARGE_PRESS_S = 2.0
CHARGE_MOVES = {"stationary": (("LEFT", {"angle": 10}),),
                "moved": (("REVERSE", {"speed": 60, "duration": 2.0}),
                          ("REVERSE", {"speed": 60, "duration": 2.0}))}


def starts() -> list:
    from tests.dock_sweep import spread_starts
    return [(house, st, job) for house, job in CASES for st in spread_starts(house, PER)]


class DockPerson(Person):
    """3.288.B's person, with its own moves (the charger's arms)."""

    def __init__(self, grid, hold_s, moves=None):
        super().__init__(grid, hold_s)
        self.moves = moves

    def press(self, robot):
        if self.moves is None:
            return super().press(robot)
        import tests.pause_sweep_3288 as ps
        was = ps.PERSON_MOVES
        ps.PERSON_MOVES = self.moves
        try:
            super().press(robot)
        finally:
            ps.PERSON_MOVES = was


def held_nav_class():
    from tests.dock_sweep import inflated_nav_class
    base = inflated_nav_class()

    class HeldDockNav(base):
        """The inflated VettedNav and the person: goals refused while the
        person holds the robot; with `press_on_goal`, the first poll of a
        live goal on the trip home is the press (the goal ended `canceled`)."""

        def __init__(self, robot, person, returning, press):
            super().__init__(robot)
            self.person, self.returning, self.press = person, returning, press
            self.after_lapse = []

        def set_goal(self, x_m, y_m):
            p = self.person
            if p is not None and self.press == "start" and p.press_at is None and self.returning():
                p.press(self.robot)                 # the trip's first goal: refused
            if p is not None and p.holds():
                if p.first_refusal_at is None:
                    p.first_refusal_at = self.grid.sim_time
                else:
                    p.wheel_after_refusal += 1
                return {"accepted": False, "reason": "preempted",
                        "detail": "twin-dpad is driving -- ros is lower priority and was refused"}
            reply = super().set_goal(x_m, y_m)
            if (reply.get("accepted") and p is not None and p.lapse_at is not None
                    and self.grid.sim_time >= p.lapse_at):
                self.after_lapse.append(self.grid.sim_time)
            return reply

        def get_goal(self):
            p = self.person
            if (p is not None and self.press == "goal" and p.press_at is None and self.returning()
                    and self.goal and self.goal.get("state") == "active"):
                self.goal["state"] = "canceled"      # 3.97: the person's move ends it
                p.press(self.robot)
            return super().get_goal()

    return HeldDockNav


def _status_row(runner, grid, dock, cell=0.30):
    s = runner.status()
    ret = s.get("return") or {}
    return s, {"outcome": s["outcome"], "cancelled_by": s["cancelled_by"],
               "return": ret.get("state"), "return_reason": ret.get("reason"),
               "return_holds": ret.get("holds"),
               "err_m": round(math.hypot((grid.x - dock[0]) * cell, (grid.y - dock[1]) * cell), 3),
               "end_s": round(grid.sim_time, 1)}


def run_trip(args) -> dict:
    """One mission of E1/E2: `press` None (baseline), "goal" or "start"."""
    import logging
    logging.disable(logging.WARNING)
    from control.mission_runner import MissionRunner
    from sim.battery import SimBattery
    from sim.maps import build_world
    from sim.mock_world import MockWorld
    house, start, job, press, hold_s = args
    grid = build_world(house)
    grid.x, grid.y = start[0], start[1]
    grid.theta = math.radians(start[2] - 90)
    bat = SimBattery(v0=12.0, clock=lambda: grid.sim_time)
    robot = HeldRobot(grid, render=False, battery=bat, exact_verbs=True)
    person = DockPerson(grid, hold_s) if press else None
    robot.person = person
    holder = {}

    def returning():
        r = holder.get("runner")
        return r is not None and r._pending_end is not None and r._charging is None

    nav = held_nav_class()(robot, person, returning, press)
    kw = {"job": "survey"} if job == "survey" else {"target_object": "red backpack"}
    runner = MissionRunner(robot, policy="explore", navigator=nav, world=MockWorld(grid),
                           mission_time_limit_s=LIMIT_S, battery_floor_v=FLOOR_V,
                           clock=lambda: grid.sim_time, idle=robot.pass_time,
                           return_to_dock=True, **kw)
    holder["runner"] = runner
    row = {"house": house, "start": list(start), "job": job, "press": press, "hold_s": hold_s}
    runner.start()
    dock = (grid.x, grid.y, grid.heading_deg)
    ticks = held_ticks = paused_seen = 0
    decided = None
    try:
        while runner.tick() and ticks < TICK_CAP:
            ticks += 1
            if decided is None and runner._pending_end is not None:
                decided = runner._pending_end[0]
            if person is not None and person.holds() and person.first_refusal_at is not None:
                held_ticks += 1
                paused_seen += bool((runner.status().get("paused") or {}).get("by"))
        s, got = _status_row(runner, grid, dock)
        row.update(got, decided=decided, ticks=ticks, capped=ticks >= TICK_CAP)
        if person is not None:
            resume = nav.after_lapse[0] - person.lapse_at if nav.after_lapse else None
            row.update(pressed=person.press_at is not None,
                       wheel_after_refusal=person.wheel_after_refusal,
                       probes=person.probes, moved_m=round(person.moved_m, 2),
                       held_ticks=held_ticks, paused_seen=paused_seen,
                       resume_s=None if resume is None else round(resume, 2))
    except Exception as e:  # noqa: BLE001 -- the sweep counts these
        row.update(outcome="exception", error=f"{type(e).__name__}: {e}")
    return row


def run_charge(args) -> dict:
    """One mission of E3: a press 2 s into the first charge."""
    import logging
    logging.disable(logging.WARNING)
    from control.mission_runner import MissionRunner
    from sim.battery import SimBattery
    from sim.maps import build_world
    from sim.mock_world import MockWorld
    from tests.test_explore import FakeNav
    arm, hold_s = args
    grid = build_world("home_first_floor")
    bat = SimBattery(v0=11.0, drain_v_per_s=0.004, charge_v_per_s=0.05,
                     clock=lambda: grid.sim_time)
    robot = HeldRobot(grid, render=False, battery=bat)
    person = DockPerson(grid, hold_s, moves=CHARGE_MOVES[arm]) if hold_s is not None else None
    nav = FakeNav(robot)
    goals = []
    set_goal = nav.set_goal

    def counted(x_m, y_m):
        if person is not None and person.holds() and person.first_refusal_at is not None:
            person.wheel_after_refusal += 1
            return {"accepted": False, "reason": "preempted",
                    "detail": "twin-dpad is driving -- ros is lower priority and was refused"}
        reply = set_goal(x_m, y_m)
        goals.append(grid.sim_time)
        return reply
    nav.set_goal = counted
    runner = MissionRunner(robot, policy="explore", navigator=nav, world=MockWorld(grid),
                           clock=lambda: grid.sim_time, idle=robot.pass_time,
                           return_to_dock=True, recharge_resume=True, battery_floor_v=10.5,
                           max_steps=2000, target_object="unicorn")
    row = {"arm": arm, "hold_s": hold_s}
    runner.start()
    dock = (grid.x, grid.y, grid.heading_deg)
    ticks = held_ticks = paused_seen = 0
    charge_at = None
    states = []
    try:
        while runner.tick() and ticks < TICK_CAP:
            ticks += 1
            ch = (runner.status().get("charge") or {})
            if not states or states[-1] != ch.get("state"):
                states.append(ch.get("state"))
            if ch.get("state") == "charging" and charge_at is None:
                charge_at = grid.sim_time
            if (person is not None and person.press_at is None and charge_at is not None
                    and grid.sim_time >= charge_at + CHARGE_PRESS_S):
                robot.person = person
                person.press(robot)
            if person is not None and person.holds() and person.first_refusal_at is not None:
                held_ticks += 1
                paused_seen += bool((runner.status().get("paused") or {}).get("by"))
            if (runner.status().get("charge") or {}).get("history") and person is not None \
                    and person.lapse_at is not None and grid.sim_time > person.lapse_at + 30:
                break           # resumed after the hold: the search goes on (E3's bar)
        s, got = _status_row(runner, grid, dock)
        ch = s.get("charge") or {}
        row.update(got, running=runner.is_running(), charge=ch.get("state"),
                   charge_reason=ch.get("reason"), cycles=ch.get("cycles"),
                   history=len(ch.get("history") or []), states=states, ticks=ticks)
        if person is not None:
            row.update(pressed=person.press_at is not None,
                       wheel_after_refusal=person.wheel_after_refusal, probes=person.probes,
                       moved_m=round(person.moved_m, 2), held_ticks=held_ticks,
                       paused_seen=paused_seen)
    except Exception as e:  # noqa: BLE001 -- the sweep counts these
        row.update(outcome="exception", error=f"{type(e).__name__}: {e}")
    finally:
        if runner.is_running():
            runner.stop("sweep over")
    return row


def cases(arm: str) -> list:
    if arm == "charge":
        return [(a, h) for a in ("stationary", "moved") for h in CHARGE_HOLDS_S]
    out = []
    for i, (house, st, job) in enumerate(starts()):
        if arm == "baseline":
            out.append((house, st, job, None, None))
        else:
            out.append((house, st, job, "goal" if i % 2 == 0 else "start",
                        HOLDS_S[i % len(HOLDS_S)]))
    return out


def verdict(base: list, paired: list, charge: list) -> dict:
    """E1-E3's numbers from the three arms' rows (the same starts, in order)."""
    pressed = [(b, p) for b, p in zip(base, paired) if p.get("pressed")]
    resume = [p["resume_s"] for _, p in pressed if p.get("resume_s") is not None]
    out = {"E1": {"runs": len(paired), "pressed": len(pressed),
                  "cancelled": sum(p.get("return") == "cancelled" or p["outcome"] == "cancelled"
                                   for _, p in pressed),
                  "moves_in_hold": sum(p.get("wheel_after_refusal") or 0 for _, p in pressed),
                  "held_ticks": sum(p.get("held_ticks") or 0 for _, p in pressed),
                  "paused_seen": sum(p.get("paused_seen") or 0 for _, p in pressed),
                  "decided_differs": sum(b.get("decided") != p.get("decided") for b, p in pressed),
                  "exceptions": sum(p["outcome"] == "exception" for p in paired)},
           "E2": {"resume_s": [min(resume), max(resume)] if resume else None,
                  "resumed": len(resume), "under_2s": sum(r < 2.0 for r in resume),
                  "docked_paired": sum(p.get("return") == "docked" for _, p in pressed),
                  "docked_baseline": sum(b.get("return") == "docked" for b, _ in pressed),
                  "new_timeouts": sum("timeout" in str(p.get("return_reason"))
                                      and "timeout" not in str(b.get("return_reason"))
                                      for b, p in pressed)}}
    if charge:
        out["E3"] = {arm: {"runs": len(rs := [r for r in charge if r["arm"] == arm]),
                           "cancelled": sum(r.get("charge") == "cancelled" for r in rs),
                           "resumed": sum(r.get("charge") == "resumed" for r in rs),
                           "cycles": sorted({r.get("cycles") for r in rs}, key=str),
                           "drove_back": sum("returning" in (r.get("states") or []) for r in rs),
                           "moves_in_hold": sum(r.get("wheel_after_refusal") or 0 for r in rs),
                           "held_ticks": sum(r.get("held_ticks") or 0 for r in rs),
                           "paused_seen": sum(r.get("paused_seen") or 0 for r in rs),
                           "moved_m": sorted({r.get("moved_m") for r in rs}, key=str)}
                     for arm in ("stationary", "moved")}
    return out


def main(argv):
    import multiprocessing as mp
    if len(argv) == 2 and argv[0] == "verdict":
        def rows(name):
            f = Path(argv[1]) / f"{name}.jsonl"
            return [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []
        print(json.dumps(verdict(rows("baseline"), rows("paired"), rows("charge")), indent=1))
        return
    if len(argv) < 2 or argv[0] not in ("baseline", "paired", "charge"):
        sys.exit(__doc__)
    arm, out = argv[0], Path(argv[1])
    fn = run_charge if arm == "charge" else run_trip
    with mp.Pool(int(argv[2]) if len(argv) > 2 else 4) as pool:
        rows = pool.map(fn, cases(arm), chunksize=1)
    out.write_text("".join(json.dumps(r) + "\n" for r in rows))
    for r in rows:
        print(json.dumps(r))


if __name__ == "__main__":
    main(sys.argv[1:])
