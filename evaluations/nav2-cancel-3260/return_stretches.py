# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.260.I: D6's `floor_band` stretches under NO goal, placed on the mission's timeline.

    python evaluations/nav2-cancel-3260/return_stretches.py <log dir> [> out.json]

`walls.py` joins a stretch to a goal only when it falls inside an explore
`goal_sent` .. `goal_ended` window. This script reads the same logs and says
what a stretch under no such window was: the brain log's `exhausted` /
`mission ended` lines bound the dock return (`brain/dock.py`, driven by
`MissionRunner._return_tick`, whose nav2 goals are sent by `ReturnTrip`, not
by explore, so they never write a `goal_sent`). Per stretch: its start
relative to `exhausted`, its length and refusals, the readings, the lines of
the robot log between it and the next, and the replay: `ReturnTrip` over a
nav that holds an active goal the veto run has long since called `vetoed`,
with the pose still, to see when it gives the goal up (`reproduce()`).
"""

import gzip
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import walls  # noqa: E402
import stretches as S  # noqa: E402

LINE = re.compile(r"^(\d+\.\d+) (\w+) (\w+) (.*)$")
READING = re.compile(r"(\d+\.\d)cm <= 20cm")


def _lines(path):
    p = path if os.path.exists(path) else path + ".gz"
    with (gzip.open(p, "rt", errors="replace") if p.endswith(".gz") else open(p, errors="replace")) as f:
        for ln in f:
            m = LINE.match(ln.rstrip("\n"))
            if m:
                yield float(m.group(1)), m.group(4)


def timeline(log_dir):
    """(exhausted_at, ended_at) from the brain log."""
    ex = end = None
    for t, rest in _lines(os.path.join(log_dir, "explore_brain.log")):
        if ex is None and '"event": "exhausted"' in rest:
            ex = t
        if "mission ended" in rest:
            end = t
    return ex, end


def reproduce():
    """In process: how long ReturnTrip holds an active goal that the server's veto
    run reports `vetoed` from its 3 s on, with the pose still. Before 3.260.J
    it read no `vetoed`, so the answer was STUCK_S (45.0, 3.260.I); since J,
    VETO_STALL_S after the goal's send."""
    import brain.dock as dock
    from tests.test_trap_3172 import _STILL, _Nav, _Safety, _trip

    class VetoedNav(_Nav):
        def __init__(self):
            super().__init__()
            self.t_clock = None

        def get_goal(self):
            g = dict(self.goal) if self.goal else None
            return {"goal": g, "vetoed": {"for_s": 99.0, "source": "floor_band", "n": 900}}

    nav, safety = VetoedNav(), _Safety()
    trip, clock = _trip(nav, safety, lambda: _STILL)
    for _ in range(5000):
        if nav.cancels:
            break
        assert trip.step() is None
    return {"goal_held_s_before_cancel": round(clock.t, 1), "STUCK_S": dock.STUCK_S,
            "VETO_STALL_S": __import__("brain.explore", fromlist=["VETO_STALL_S"]).VETO_STALL_S}


def j5(log_dir, phases=(0.0, 0.1, 0.2, 0.3, 0.4)):
    """3.260.J's bar J5: each no-goal `floor_band` stretch of the return replayed
    through `ReturnTrip` itself. Its goal is sent `phase` s before the stretch's
    first refusal (0: the latest it can have been sent, the conservative end;
    the others put the trip's half-second polls at each offset), the stretch's own
    refusals are fed to the server's `VetoRun` as the trip's test clock passes
    them, `get_goal()` answers the run's `snapshot()` as the server does, the
    pose is still. Per stretch: when the trip cancels (seconds after the first
    refusal), the worst over the send offsets, against the replay's fire point
    plus one poll (POLL_S)."""
    import brain.dock as dock
    from robot.veto_run import VetoRun
    from tests.test_trap_3172 import _STILL, _Clock, _Nav, _Safety
    sc = walls.score(log_dir)
    ex, end = timeline(log_dir)
    refs = S.refusals(log_dir)
    rows = []
    for r in sc["stretches"]:
        if r["goal"] is not None or r["tag"] != "floor_band" or ex is None or not ex <= r["start"] <= end:
            continue
        t0, t1 = r["start"], r["start"] + r["length_s"]
        items = [(t, d) for t, d in refs if t0 <= t <= t1 and walls.wall_tag(d) == "floor_band"]
        held = []
        for phase in phases:
            clock = _Clock()
            run = VetoRun()
            fed = [0]

            class ReplayNav(_Nav):
                def get_goal(self):
                    now = t0 - phase + clock.t
                    while fed[0] < len(items) and items[fed[0]][0] <= now:
                        run.refused(items[fed[0]][0], items[fed[0]][1], False)
                        fed[0] += 1
                    reply = {"goal": dict(self.goal) if self.goal else None}
                    snap = run.snapshot(now)
                    if self.goal and snap is not None:
                        reply["vetoed"] = snap
                    return reply

            nav = ReplayNav()
            trip = dock.ReturnTrip({"x_m": 1.0, "y_m": 1.0, "theta": 0.0}, nav, _Safety(),
                                   lambda: dict(_STILL), clock, idle=clock.idle)
            for _ in range(2000):
                if nav.cancels or clock.t > r["length_s"] + dock.STUCK_S + 1.0:
                    break
                trip.step()
            held.append(round(clock.t - phase, 2) if nav.cancels else None)
        fires = r["replay_fires_at"][1] if r["replay_fires_at"] else None
        worst = None if None in held else max(held)
        rows.append({"start_after_exhausted_s": round(t0 - ex, 2), "length_s": r["length_s"],
                     "n": r["n"], "replay_fires_at_s": fires, "trip_cancel_after_s": held,
                     "worst_s": worst,
                     "met": fires is not None and fires <= 3.1 and worst is not None
                     and worst <= fires + dock.POLL_S + 1e-9,
                     "saved_s": None if worst is None else round(r["length_s"] - worst, 2)})
    return {"stretches": rows, "met": sum(x["met"] for x in rows), "of": len(rows)}


def analyse(log_dir):
    ex, end = timeline(log_dir)
    if ex is not None and end is None:       # a truncated run: the log's last line ends the window
        end = max(t for t, _ in _lines(os.path.join(log_dir, "explore_brain.log")))
    rows = []
    notable = ("preempted", "keepout", "Blocked")
    robot = list(_lines(os.path.join(log_dir, "explore_robot.log")))
    brain = list(_lines(os.path.join(log_dir, "explore_brain.log")))
    sc = walls.score(log_dir)
    noGoal = [r for r in sc["stretches"] if r["goal"] is None]
    for r in noGoal:
        t0, t1 = r["start"], r["start"] + r["length_s"]
        reads = [float(READING.search(d).group(1)) for t, d in S.refusals(log_dir)
                 if t0 <= t <= t1 and READING.search(d)]
        rows.append({"tag": r["tag"], "start_after_exhausted_s": None if ex is None else round(t0 - ex, 2),
                     "inside_return": ex is not None and end is not None and ex <= t0 <= end,
                     "length_s": r["length_s"], "n": r["n"],
                     "reading_cm": [min(reads), max(reads)] if reads else None,
                     "veto_replay_fires_at": r["replay_fires_at"]})
    events = [(round(t - ex, 2), d[:150]) for t, d in robot + brain
              if ex is not None and ex <= t <= end and any(k in d for k in notable)]
    return {"exhausted_at": ex, "mission_ended_at": end,
            "return_window_s": None if ex is None else round(end - ex, 1),
            "no_goal_floor_band": [r for r in rows if r["tag"] == "floor_band"],
            "no_goal_other": [r for r in rows if r["tag"] != "floor_band"],
            "return_events_after_exhausted": sorted(events)}


if __name__ == "__main__":
    out = analyse(sys.argv[1])
    out["reproduction"] = reproduce()
    out["j5"] = j5(sys.argv[1])
    print(json.dumps(out, indent=1))
