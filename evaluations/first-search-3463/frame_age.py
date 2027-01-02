# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.463.C, M5: how far does the robot turn between a tick's frame and the pose
that explore puts the frame's bearing on? SIMULATOR, in process, no bar.

    python evaluations/first-search-3463/frame_age.py [WORKERS]   # writes frame_age.json

The harness's navigator drives for up to 1 s inside `get_goal()`, which explore
calls after the frame is taken (`brain/explore.py`, `_goal_state`) and before
`_sighting_now` reads the pose and the scan. The pilot's missions again, on
today's navigator, on M3's, and on M3's with the drive between ticks. It takes
no frame and passes no time, so the first two must give the pilot's own rows.
"""
import json
import math
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1]), str(HERE)]
M3 = "nav2's own plan on 5 cm cells"
ARMS = {"today": ("today", False), "M3": (M3, False), "M3 and M5": (M3, True)}
STARTS, SECONDS, TURNED_DEG = 4, 600.0, 5.0


def one(job):
    arm, house, start = job
    import pilot
    from brain.explore import ExploreAgent
    from control.mission_runner import MissionRunner
    from sim.mock_robot import MockRobot
    name, between = ARMS[arm]
    box, turned, seen = {"last": None}, [], []
    kept = (pilot.navigator, MissionRunner.tick, MockRobot.get_camera_frame,
            ExploreAgent._goal_state, ExploreAgent._note_seen)
    made, tick, camera, state, note = kept

    def navigator(robot, *rest):
        nav = made(robot, *rest)
        box.update(nav=nav, drive=nav.get_goal)
        if between:
            def report():
                last = box["last"]
                return last if last and last["goal"] is nav.goal else {"goal": nav.goal, "plan": []}
            nav.get_goal = report
        return nav

    def ticked(self):
        more, nav = tick(self), box["nav"]
        if between and more and nav.goal and nav.goal["state"] == "active":
            box["last"] = box["drive"]()
        return more

    def at():
        g = box["nav"].grid
        return g.x * 0.3, g.y * 0.3, g.theta

    def off():
        a, b = at(), box["frame"]
        return abs(math.degrees(math.remainder(a[2] - b[2], 2 * math.pi))), math.dist(a[:2], b[:2])

    def frame(self, *a, **kw):
        out = camera(self, *a, **kw)
        box["frame"] = at()
        return out

    def asked(self):
        live, out = self._goal is not None, state(self)
        if live:
            turned.append(off())
        return out

    def noted(self):
        seen.append(off())
        return note(self)

    pilot.navigator, MissionRunner.tick, MockRobot.get_camera_frame = navigator, ticked, frame
    ExploreAgent._goal_state, ExploreAgent._note_seen = asked, noted
    try:
        row = pilot.one((name, house, start, SECONDS))
    finally:
        (pilot.navigator, MissionRunner.tick, MockRobot.get_camera_frame,
         ExploreAgent._goal_state, ExploreAgent._note_seen) = kept
    return {**row, "arm": arm, "live_ticks": len(turned), "turned_over_5_deg": sum(t > TURNED_DEG for t, _ in turned),
            "most_deg": round(max(t for t, _ in turned), 1), "most_m": round(max(m for _, m in turned), 2),
            "seen_writes": len(seen), "seen_writes_off": sum(t > 0 or m > 0 for t, m in seen)}


def main():
    workers = int((sys.argv[1:] + ["4"])[0])
    jobs = [(a, h, n) for a in ARMS for h in ("home_first_floor", "complex_house") for n in range(STARTS)]
    with ProcessPoolExecutor(workers) as ex:
        rows = list(ex.map(one, jobs, chunksize=1))
    (HERE / "frame_age.json").write_text(json.dumps(rows, indent=1) + "\n")
    for a in ARMS:
        for h in ("home_first_floor", "complex_house"):
            mine = [r for r in rows if (r["arm"], r["house"]) == (a, h)]
            n = {k: sum(r[k] for r in mine) for k in ("goals", "reached", "held", "hours", "live_ticks",
                                                       "turned_over_5_deg", "seen_writes", "seen_writes_off")}
            print(a, h, n, max(r["most_deg"] for r in mine), max(r["most_m"] for r in mine))


if __name__ == "__main__":
    main()
