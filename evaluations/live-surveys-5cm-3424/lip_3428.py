# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
3.424, for 3.260.K: the 13 `drop_edge` stalls of 3.428's bar 4, survey 1
(run 20261225-122214), and the trip home after them, from that run's logs.

`python evaluations/live-surveys-5cm-3424/lip_3428.py` prints one JSON line a
stall, one for the trip home and one for the drop evidence. It reads `~/picar-traces-3424` (kept on the
desktop, not in the repository) and runs nothing. Poses are in the simulated
house. Every number is read from a log but `truth_*`, which is the pose the
simulator logged each step against the house as built.

The clearances:
* `server_*`: the robot server's, out of its refusals. Its reading astern is
  logged only when it refuses or clamps a reverse that reached it.
* `reverse_refused_by`: the brain vets a verb with its own copy of the safety
  layer first. A refusal in the brain's log alone never reached the server.
* `brain_*`: the brain's own calls, out of `trace.jsonl` (`inputs`, before the
  tick's move; `inputs_after`, after it). `brain_astern` is the CREEP step's
  reading, one tick after the REVERSE; the turn that follows is in the same
  tick, so its stamp is about 3.6 s later than the reading.
"""
import json
import math
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1])]

import truth  # noqa: E402
from sim.grid_world import CELL_DROP, CELL_WALL  # noqa: E402
from tests.footprint_sweep import chassis, gap, square  # noqa: E402

RAW = Path(os.path.expanduser("~/picar-traces-3424"))
RUN, STAMP = "20261225-122218", "20261225-122214"
MISSION = "20261225T182229.265877Z-survey"
T0, T1 = 1798222949.265, 1798224720.512
CORNERS = ("front right", "front left", "rear left", "rear right")   # `chassis`'s order
CM = 30.0                                                            # a cell
CLAMP = re.compile(r"refused \(safety_distance\) for ros: (forward|reverse) clamped: "
                   r"([\d.]+)cm <= ([\d.]+)cm \((\w+)\)")
BLOCKED = re.compile(r"Blocked (\w+): \w+ clearance=([\d.]+)cm < min=([\d.]+)cm \((\w+)\)")


def s(t):
    return round(t - T0, 1)


def readings(rec, key):
    """{way: [cm, source]}: the first reading each way of a trace record."""
    out = {}
    for c in (rec.get(key) or {}).get("clearance") or []:
        out.setdefault(c["way"], [c["cm"], c["source"]])
    return out


def clamps(lines, a, b, way="forward"):
    """The server's refusals of nav2's straight moves in [a, b]: how many, and
    each different reading in order, [cm, source, the bar when first read]."""
    n, got = 0, []
    for t, text in lines:
        m = CLAMP.search(text) if a <= t <= b else None
        if m and m[1] == way:
            n += 1
            r = [float(m[2]), m[4], float(m[3])]
            if not got or got[-1][:2] != r[:2]:
                got.append(r)
    return {"n": n, "readings": got}


def corners(world, x, y, theta):
    """cm from each corner of the chassis to the drop's edge (0: over it),
    and the nearest thing or wall to the chassis, [name, cell, cm]."""
    drop = [(i, j) for j, row in enumerate(world.layout) for i, c in enumerate(row) if c == CELL_DROP]
    body = chassis(x, y, theta)
    to = [min(math.hypot(max(i - px, 0, px - i - 1), max(j - py, 0, py - j - 1)) for i, j in drop) * CM
          for px, py in body]
    solid = {(i, j): "wall" for j, row in enumerate(world.layout) for i, c in enumerate(row) if c == CELL_WALL}
    solid.update(world.objects)
    c = min((c for c in solid if math.hypot(c[0] + .5 - x, c[1] + .5 - y) < 6), key=lambda c: gap(body, square(*c)))
    return ({n: round(v, 1) for n, v in zip(CORNERS, to)},
            [solid[c], list(c), round(gap(body, square(*c)) * CM, 1)])


def moved(detail):
    """What a verb that ran says it did."""
    m = re.search(r"'(moved_m|turned_deg)': (-?[\d.]+)", detail)
    return {m[1]: float(m[2])} if m else {}


def rows(world):
    steps = truth.read_steps(RAW / f"{STAMP}-steps.bin")
    evs = [e for e in truth.events(RAW / f"run-{RUN}/explore_brain.log") if T0 <= e["at"] <= T1]
    server = [x for x in truth.log_lines(RAW / f"run-{RUN}/explore_robot.log")]
    trace = [json.loads(x) for x in
             open(RAW / f"brain-state-3428/missions/{MISSION}/trace.jsonl")]
    robot = [json.loads(x) for x in open(RAW / f"brain-state-3428/missions/{MISSION}/robot.jsonl")]
    lines = [(r["wall"], f"refused ({r['reason']}) for {r['driver']}: {r['detail']}") for r in robot]
    ticks = [r for r in trace if r["kind"] == "step"]

    def at(t):
        """The simulator's own pose at t: x m, y m, heading (0 north, clockwise)."""
        r = min(steps, key=lambda r: abs(r[0] - t))
        return r, [round(r[1] * .3, 3), round(r[2] * .3, 3), round((math.degrees(r[3]) + 90) % 360, 1)]

    stalls = [i for i, e in enumerate(evs) if e["event"] == "veto_stall"]
    for n, i in enumerate(stalls):
        e = evs[i]
        end = evs[stalls[n + 1]]["at"] if n + 1 < len(stalls) else ticks[-1]["t"]
        after = [v for v in evs[i + 1:] if v["at"] < end]
        ended = next(v for v in after if v["event"] == "goal_ended")
        sent = next((v for v in after if v["event"] == "goal_sent"), None)
        pose, true = at(e["at"])
        corner, thing = corners(world, *pose[1:4])
        moves, refusal, by, until = [], None, None, e["at"]
        for v in after:
            if v["event"] == "verb" and (sent is None or v["at"] < sent["at"]):
                b = BLOCKED.search(v["detail"])
                moves.append({"s": s(v["at"]), "move": v["action"], "ran": v["executed"],
                              **({"creep": True, "nudge": any(c["event"] == "creep" and c["nudge"] and
                                                              0 <= c["at"] - v["at"] < .1 for c in after)}
                                 if v.get("speed") == 5 else {}),
                              **(moved(v["detail"]) if v["executed"] else {"why": v["detail"]})})
                if b and v["action"] == "REVERSE":
                    refusal = [float(b[2]), b[4], float(b[3])]
                    by = "server" if any(e["at"] < t <= v["at"] and "for brain: Blocked REVERSE" in x
                                         for t, x in server) else "brain"
                if v["action"] == "REVERSE":
                    until = v["at"]
        mine = [r for r in ticks if e["at"] < r["t"] < (sent["at"] if sent else end + .1)
                and r["action"] in ("REVERSE", "FORWARD", "LEFT", "RIGHT")]
        # The CREEP step's own look (`_creep_ends`): the first tick after the
        # reverse that read both ways before its move.
        look = next((r for r in mine if set(readings(r, "inputs")) == {"forward", "reverse"}), None)
        got = readings(look, "inputs") if look else {}
        last = readings(mine[-1], "inputs_after")
        back = None
        if sent and n + 1 < len(stalls):
            a, b = at(sent["at"])[1], at(evs[stalls[n + 1]]["at"])[1]
            back = {"goal_sent_s": s(sent["at"]), "goal": sent["goal"], "from": a, "to": b,
                    "moved_cm": round(math.hypot(b[0] - a[0], b[1] - a[1]) * 100, 1)}
        yield {
            "kind": "stall", "n": n + 1, "s": s(e["at"]), "refused_for_s": e["for_s"], "pose": e["pose"],
            "goal": ended["goal"], "goal_kind": ended["kind"],
            "truth_pose": true, "truth_corner_to_edge_cm": corner, "truth_nearest_thing_cm": thing,
            "server_ahead": clamps(lines, e["at"] - e["for_s"] - .1, e["at"]),
            "reverse_refused_by": by, "reverse_refused_at": refusal,
            "server_astern": refusal if by == "server" else None,
            "server_clamped_the_reverse": clamps(lines, e["at"], until, "reverse"),
            "brain_look_s": s(look["t"]) if look else None,
            "brain_look_is": None if not look else ("after the reverse ran" if refusal is None
                                                    else "the same place, the reverse refused"),
            "brain_ahead": got.get("forward"), "brain_astern": got.get("reverse"),
            "escape_moves": moves,
            "brain_after_last_turn": {"ahead": last.get("forward"), "astern": last.get("reverse")},
            "nav2_back": back}
    start = next(t for t, x in server if t > ticks[-1]["t"])
    trip = [x for t, x in truth.log_lines(RAW / f"run-{RUN}/explore_brain.log")
            if t > ticks[-1]["t"] and " return" in x]
    ran, prev = [], None
    for r in steps:                         # each stretch the robot moved astern
        if start <= r[0] <= T1 and prev:
            d = (r[1] - prev[1]) * math.cos(r[3]) + (r[2] - prev[2]) * math.sin(r[3])
            if abs(d) > 1e-6:
                w = "back" if d < 0 else "ahead"
                if not ran or ran[-1][0] != w or r[0] - ran[-1][2] > .5:
                    ran.append([w, r[0], r[0], 0.0])
                ran[-1][2], ran[-1][3] = r[0], ran[-1][3] + abs(d) * CM
        prev = r
    yield {"kind": "trip home", "s": [s(ticks[-1]["t"]), s(T1)],
           "log": [x.split("mission_runner ", 1)[1].split("Z-survey ", 1)[1].strip() for x in trip],
           "truth_from": at(ticks[-1]["t"])[1], "truth_to": at(T1)[1],
           "drove": [{"way": w, "s": [s(a), s(b)], "cm": round(c, 1),
                      "stopped_by": clamps(lines, b - .3, b + 3.6, "forward" if w == "ahead" else "reverse")}
                     for w, a, b, c in ran if c > .5]}

    meta = json.loads((RAW / f"brain-state-3428/missions/{MISSION}/meta.json").read_text())
    blocks = [g["drop"] for r in ticks for g in (r.get("inputs") or {}).get("grid") or [] if g and g.get("drop")]
    marks = [(t, re.search(r"marked \(([\d.]+), ([\d.]+)\) r ([\d.]+) m", x)) for t, x in server if "keepout: marked" in x]
    goal, lip = (1.21, 11.66), (2.74, 12.02)
    yield {"kind": "drop evidence", "explore_drops": meta["brain_config"]["explore_drops"],
           "drop_blocks_read": len(blocks),
           "of_them_in_evidence_mode": sum(b.get("mode") == "evidence" for b in blocks),
           "drop_hazards_marked": sum(e["event"] == "hazard" and e.get("source") == "drop" for e in evs),
           "other_hazards": [{"source": "felt", "at": [e["x_m"], e["y_m"]],
                              "m_from_lip": round(math.dist(lip, (e["x_m"], e["y_m"])), 2),
                              "m_from_goal": round(math.dist(goal, (e["x_m"], e["y_m"])), 2)}
                             for e in evs if e["event"] == "felt"],
           "server_keepouts": [{"s": s(t), "at": [float(m[1]), float(m[2])], "r_m": float(m[3]),
                                "m_from_lip": round(math.dist(lip, (float(m[1]), float(m[2]))), 2),
                                "m_from_goal": round(math.dist(goal, (float(m[1]), float(m[2]))), 2)}
                               for t, m in marks if T0 <= t <= T1],
           "not_logged": "the two floor memories of the drop guard (the server's and the brain's)"}


if __name__ == "__main__":
    from sim.maps import build_world
    os.environ["SIM_MAP"] = "home_first_floor_stairs"
    for row in rows(build_world("home_first_floor_stairs")):
        print(json.dumps(row))
