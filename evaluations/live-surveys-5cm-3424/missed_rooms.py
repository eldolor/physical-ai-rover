# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.424: what the logs show of each room a counted survey missed. Reads the
raw logs, the brain's saved reports and its recorded maps (all outside git),
and prints numbers, never a map.

    python evaluations/live-surveys-5cm-3424/missed_rooms.py [ROWS.jsonl]

One line of JSON per counted survey:

* `aside`: every place the brain carried into it set aside, with its room, the
  survey of the same arm (1 is the first) where it last failed, and how the
  goals within `RETRY_RADIUS_M` of it ended there: `lip` (as lost_time.py has
  it), `no_plan`, or another end, and where the robot stood;
* `first_choice`: another count of the same: the candidates its first frontier
  choice skipped as set aside, and the rooms of those logged (at most 20);
* `let_go_s`: when the brain let the whole list go within the survey, or null;
* `missed`: per room not entered, the goals sent into it and the same of them;
* `half_bath_frontier_goal`: on how many recorded maps the shipped rule has a
  frontier goal in the half bath, at each arm's goal clearance, and at 5 cm's
  with only the look for a place (twice the clearance) as wide as at 20 cm.
"""
import json
import math
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1]), str(HERE)]
import brain.frontier as F  # noqa: E402
import lost_time as L  # noqa: E402
import predict_20cm as Q  # noqa: E402
from brain.frontier import RETRY_RADIUS_M, find_frontiers, pass_clearance_m, reach  # noqa: E402
from sim.maps import build_world  # noqa: E402
from tests.rover_geometry import leave_clearance_m  # noqa: E402  (3.45's rule, moved by 3.428)

HOUSE, CELL_M, ROOM = "home_first_floor_stairs", 0.3, "half bath"
STATES = {"stop5": "brain-state", "stop20": "brain-state-control"}
LOST = ("stalled", "timeout", "aborted")


def room_map(world):
    """{cell: room}, the smaller room winning, as `truth.analyse` has it."""
    return {c: n for n, cs in sorted(world.rooms.items(), key=lambda kv: -len(kv[1])) for c in cs}


def room_of(rooms, p):
    return rooms.get((int(p[0] / CELL_M), int(p[1] / CELL_M)))


def ended(events, failures=()):
    """Every goal that ended: its point, its end as this file names it, and where."""
    goals = [e["goal"] for _, e in events if e["event"] == "goal_ended"]
    return [{**k, "goal": g, "how": k["kind"] if k["kind"] in ("lip", "no_plan") else k["state"]}
            for g, k in zip(goals, L.goals(events, failures, 0.0))]


def by_end(rows):
    """{how it ended: [[where the robot stood, goals]]}"""
    return {h: [[p["at"], p["goals"]] for p in L.places([r for r in rows if r["how"] == h])]
            for h in sorted({r["how"] for r in rows})}


def carried(aside, past, rooms):
    """Each place carried in (`aside`: the last report's rows), traced to the
    survey it last failed in. `past`: `ended()` of the arm's surveys before."""
    out = []
    for p in aside:
        n, at = len(past) - p["age"], (p["x_m"], p["y_m"])
        near = [g for g in past[n - 1] if g["how"] in ("lip", "no_plan", *LOST)
                and math.dist(g["goal"], at) <= RETRY_RADIUS_M]
        out.append({"at": [round(v, 2) for v in at], "room": room_of(rooms, at), "failed_in": n, "ended": by_end(near)})
    return out


def first_choice(events, rooms):
    e = next((e for _, e in events if e["event"] == "goal_sent" and e.get("skipped")), {})
    return {"skipped": (e.get("skipped") or {}).get("set aside", 0),
            "rooms": sorted({str(room_of(rooms, p)) for p in e.get("set_aside_at") or []})}


def missed(events, ends, entered, rooms):
    sent = [room_of(rooms, e["goal"]) for _, e in events if e["event"] == "goal_sent"]
    return {n: {"goals": sent.count(n), "ended": by_end([g for g in ends if room_of(rooms, g["goal"]) == n])}
            for n in sorted(set(rooms.values()) - set(entered))}


def frontier_goals_in(recs, rooms, name):
    """(maps read, maps with a frontier goal in `name` at 5 cm, at 20 cm, and
    at 5 cm looking as far from the frontier for a place as at 20 cm does)."""
    n, wide, got, look = 0, 0, {5.0: 0, 20.0: 0}, F._goals_for
    for r in recs:
        m, p = Q.unpack_map(r["map"]), r["pose"]
        if not (m.get("usable") and p.get("usable")):
            continue
        n += 1
        for stop in got:
            c, w = leave_clearance_m(stop, Q.FOOT.length_m), pass_clearance_m(Q.FOOT)
            rch = reach(m, p["x_m"], p["y_m"], clearance_m=c, pass_m=w)
            fr = find_frontiers(m, p["x_m"], p["y_m"], clearance_m=c, reach_map=rch, pass_m=w)
            got[stop] += any(room_of(rooms, f.goal) == name for f in fr)
            need = rch.need
            if stop == 5.0:
                near = (rch, c, w)
        rch, c, w = near
        F._goals_for = lambda pieces, middles, dense, ok, _: look(pieces, middles, dense, ok, 2 * need)
        try:
            fr = find_frontiers(m, p["x_m"], p["y_m"], clearance_m=c, reach_map=rch, pass_m=w)
        finally:
            F._goals_for = look
        wide += any(room_of(rooms, f.goal) == name for f in fr)
    return n, got[5.0], got[20.0], wide


def records(row, state):
    """The brain's map records of this survey: the mission that began in it."""
    for d in (state / "missions").iterdir():
        recs = [json.loads(p.read_text()) for p in sorted((d / "sensors").glob("map-*.json"))]
        if recs and row["t0"] - 60 <= recs[0]["t"] <= row["t1"]:
            return recs
    raise SystemExit(f"{row['run']}: no recorded maps")


def main(argv):
    path = Path(argv[0]) if argv else HERE / "surveys.jsonl"
    rooms, past, aside = room_map(build_world(HOUSE)), [], []
    rows = [r for r in map(json.loads, path.read_text().splitlines()) if r["status"] == "counted"]
    state = L.RAW / STATES[rows[0].get("arm", "stop5")]
    reports = sorted((state / "inventory").glob("*-survey.json"))
    if len(reports) != len(rows):
        raise SystemExit(f"{len(reports)} reports for {len(rows)} surveys")
    for row, report in zip(rows, reports):
        raw = L.RAW / row["raw"]
        events = L.brain_events((raw / "explore_brain.log").read_text(errors="replace").splitlines())
        ros = [s for p in sorted(raw.glob("explore_ros_*.log")) for s in p.read_text(errors="replace").splitlines()]
        ends = ended(events, L.plan_failures(ros))
        n, at5, at20, wide = frontier_goals_in(records(row, state), rooms, ROOM)
        print(json.dumps({"run": row["run"], "arm": row.get("arm", "stop5"), "aside": carried(aside, past, rooms),
                          "first_choice": first_choice(events, rooms),
                          "let_go_s": next((round(t - row["t0"], 1) for t, e in events
                                            if e["event"] == "set_aside_released"), None),
                          "missed": missed(events, ends, row["truth"]["rooms_entered_s"], rooms),
                          "half_bath_frontier_goal": {"maps": n, "at_5cm": at5, "at_20cm": at20,
                                                      "at_5cm_wide_look": wide}}))
        past.append(ends)
        aside = json.loads(report.read_text())["set_aside"]


if __name__ == "__main__":
    main(sys.argv[1:])
