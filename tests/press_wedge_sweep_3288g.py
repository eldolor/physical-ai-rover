# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/press_wedge_sweep_3288g.py -- 3.288.G: is the live goal a person's
press cancelled read by explore as a wedge?
(`docs/plans/ros-alignment/3.288-dpad-ends-mission.md`, G1-G3)

    .venv/bin/python -m tests.press_wedge_sweep_3288g <out.jsonl>

3.288.B's paired sweep (`tests/pause_sweep_3288.py`: 21 surveys, the same
starts, presses and holds; `MissionRunner` -> explore -> SafetyController
-> MockRobot, FakeNav for nav2, the press ending the live goal `canceled`)
with what explore did about the press counted: the escapes it queued from
the press to the first goal accepted after the lapse, the wheel verbs the
brain had executed from the lapse to that goal, and `goals_failed` across
the same span.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import tests.pause_sweep_3288 as ps  # noqa: E402

WHEEL = ps.WHEEL_VERBS


def run(house, start, hold_s, press_after) -> dict:
    import logging
    logging.disable(logging.WARNING)
    from control.mission_runner import MissionRunner
    from sim.maps import build_world
    from sim.mock_world import MockWorld
    from tests.survey_sweep import TICK_CAP, TIME_LIMIT_S, coverage
    grid = build_world(house)
    (cx, cy), theta, room = start
    grid.x, grid.y, grid.theta = cx + 0.5, cy + 0.5, theta
    robot = ps.HeldRobot(grid, render=False)
    person = ps.Person(grid, hold_s)
    robot.person = person
    nav = ps.HeldNav(robot, person, press_after)
    world = MockWorld(grid)
    marks = {}
    verbs_after_lapse = []
    for name in WHEEL:
        base = getattr(robot, name)

        def counted(*a, _base=base, _name=name, **kw):
            out = _base(*a, **kw)          # raises when refused: not counted
            if (not person.driving and person.lapse_at is not None
                    and grid.sim_time >= person.lapse_at and "first_goal" not in marks):
                verbs_after_lapse.append(_name)
            return out
        setattr(robot, name, counted)
    # After the verbs are wrapped: the runner's veto layer binds them.
    runner = MissionRunner(robot, job="survey", policy="explore", navigator=nav,
                           world=world, mission_time_limit_s=TIME_LIMIT_S,
                           clock=lambda: grid.sim_time, idle=robot.pass_time)
    press = person.press

    def pressed(r):
        marks["failed_at_press"] = runner.agent.goals_failed
        marks["escapes_at_press"] = runner.agent.escapes
        press(r)
    person.press = pressed
    set_goal = nav.set_goal

    def goal(x_m, y_m):
        reply = set_goal(x_m, y_m)
        if (reply.get("accepted") and person.lapse_at is not None
                and grid.sim_time >= person.lapse_at and "first_goal" not in marks):
            marks["first_goal"] = grid.sim_time
            marks["failed_at_goal"] = runner.agent.goals_failed
            marks["escapes_at_goal"] = runner.agent.escapes
        return reply
    nav.set_goal = goal
    row = {"house": house, "start": room, "hold_s": hold_s, "press_after": press_after}
    try:
        runner.start()
        ticks = 0
        while runner.tick() and ticks < TICK_CAP:
            ticks += 1
        s = runner.status()
        ev = runner.agent.events
        row.update(outcome=s["outcome"], cancelled_by=s["cancelled_by"],
                   coverage=coverage(build_world(house), world.get_map()),
                   pressed=person.press_at is not None,
                   resume_s=(round(marks["first_goal"] - person.lapse_at, 2)
                             if "first_goal" in marks else None),
                   press_escapes=(marks["escapes_at_goal"] - marks["escapes_at_press"]
                                  if "first_goal" in marks and "escapes_at_press" in marks else None),
                   press_failed=(marks["failed_at_goal"] - marks["failed_at_press"]
                                 if "first_goal" in marks and "failed_at_press" in marks else None),
                   verbs_before_goal=len(verbs_after_lapse),
                   person_ended=sum(e.get("event") == "goal_ended" and e.get("by") == "person"
                                    for e in ev),
                   goals_failed=runner.agent.goals_failed, escapes=runner.agent.escapes)
    except Exception as e:  # noqa: BLE001 -- the sweep counts these
        row.update(outcome="exception", error=f"{type(e).__name__}: {e}")
    return row


def _one(args):
    return run(*args)


def cases() -> list:
    return [(house, st, ps.HOLDS_S[i % len(ps.HOLDS_S)], ps.PRESS_AFTER[i % len(ps.PRESS_AFTER)])
            for i, (house, st) in enumerate(ps.sweep_starts())]


def verdict(rows: list) -> dict:
    pressed = [r for r in rows if r.get("pressed")]
    res = [r["resume_s"] for r in pressed if r.get("resume_s") is not None]
    return {"runs": len(rows), "pressed": len(pressed),
            "with_press_escape": sum((r.get("press_escapes") or 0) > 0 for r in pressed),
            "with_press_failure": sum((r.get("press_failed") or 0) > 0 for r in pressed),
            "with_verbs_before_goal": sum(r.get("verbs_before_goal", 0) > 0 for r in pressed),
            "resume_s": [min(res), max(res)] if res else None,
            "under_2s": sum(x < 2.0 for x in res),
            "exhausted": sum(r["outcome"] == "exhausted" for r in rows),
            "coverage_min": min((r.get("coverage") or 0) for r in rows),
            "exceptions": sum(r["outcome"] == "exception" for r in rows)}


def main(argv):
    import multiprocessing as mp
    if len(argv) == 2 and argv[0] == "verdict":
        rows = [json.loads(x) for x in Path(argv[1]).read_text().splitlines()]
        print(json.dumps(verdict(rows), indent=1))
        return
    if not argv:
        sys.exit(__doc__)
    with mp.Pool(int(argv[1]) if len(argv) > 1 else 4) as pool:
        rows = pool.map(_one, cases(), chunksize=1)
    Path(argv[0]).write_text("".join(json.dumps(r) + "\n" for r in rows))
    print(json.dumps(verdict(rows), indent=1))


if __name__ == "__main__":
    main(sys.argv[1:])
