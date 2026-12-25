# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.424: what a survey did, on the simulator's truth at every step.

`analyse()` takes `step_server.py`'s records and the brain's goal events. The
definitions (contact, "at a goal", pivot) are the section's, written there
before any run. The chassis and the gap are `tests/footprint_sweep.py`'s, the
obstacles 3.173.C's: the house's walls and the things in it.
"""
import json
import math
import re
import struct
from pathlib import Path

from sim.grid_world import CELL_WALL
from tests.drop_sweep import drop_truth
from tests.footprint_sweep import CELL_CM, HALF_LENGTH, HALF_WIDTH, chassis, gap, square

REC = struct.Struct("<ddddB")
IDLE, TURN, TRAVEL, END = 0, 1, 2, 3
CELL_M = CELL_CM / 100.0
CONTACT_CM = 1.0
AT_GOAL_M = 0.25
NEAR_WALL_M = 0.25
PIVOT_TRAVEL_M = 0.001      # a step that travels less than this is turning on the spot
PIVOT_PAUSE_S = 0.5
PIVOT_MIN_DEG = 10.0
JUMP_M = 0.05               # no sub-step travels this far: a hole in the records
REACH = 1.6                 # cells, 3.173.C's; past it the gap is not worth knowing
HALF_DIAG = math.hypot(HALF_LENGTH, HALF_WIDTH)
OFF = re.compile(r"small rooms: off .*?goal clearance ([\d.]+) m")


def read_steps(path):
    data = Path(path).read_bytes()
    return list(REC.iter_unpack(data[:len(data) - len(data) % REC.size]))


def log_lines(path):
    """(epoch s, text) of each stamped line of a server's log."""
    for line in open(path, errors="replace"):
        head, _, rest = line.partition(" ")
        try:
            yield float(head), rest
        except ValueError:
            pass


def events(path):
    """The brain's `explore {json}` records, `at` the line's own clock."""
    out = []
    for at, text in log_lines(path):
        k = text.find("explore {")
        if k >= 0:
            try:
                out.append({**json.loads(text[k + len("explore "):]), "at": at})
            except ValueError:
                pass
    return out


def small_rooms(path):
    """("off", goal clearance m), ("sent", None) or (None, None): which the
    brain's log says first."""
    for _, text in log_lines(path):
        m = OFF.search(text)
        if m:
            return "off", float(m.group(1))
        if '"event": "goal_sent"' in text and '"kind": "small_room"' in text:
            return "sent", None
    return None, None


def to_square(px, py, c):
    """Distance in cells from a point to a cell's square (0 inside it)."""
    return math.hypot(max(c[0] - px, 0.0, px - c[0] - 1), max(c[1] - py, 0.0, py - c[1] - 1))


class Gaps:
    """The chassis' least gap, cm, at a pose; None with nothing in reach."""

    def __init__(self, cells):
        self.cells = {}
        for c in cells:
            for dx in range(-2, 3):
                for dy in range(-2, 3):
                    self.cells.setdefault((c[0] + dx, c[1] + dy), []).append(c)

    def at(self, x, y, theta):
        near = []
        for c in self.cells.get((math.floor(x), math.floor(y)), ()):
            low = to_square(x, y, c) - HALF_DIAG       # the gap is never less than this
            if low < REACH:
                near.append((low, c))
        best, body = math.inf, chassis(x, y, theta)
        for low, c in sorted(near):
            if low >= best:
                break
            best = min(best, gap(body, square(*c)))
        return None if best is math.inf else best * CELL_CM


def _least(rows):
    """The first row within 0.005 cm of the least gap: where it got that near,
    not a later step at the same place that differs in the fifth digit."""
    known = [r for r in rows if r["gap"] is not None]
    if not known:
        return None
    low = min(r["gap"] for r in known)
    return next(r for r in known if r["gap"] <= low + 0.005)


def _cm(row):
    return None if row is None else round(row["gap"], 2)


def _pivots(rows, t0):
    """Runs of turning on the spot, judged step by step (a step's sub-steps
    travel less than it does). Travel, or a pause over PIVOT_PAUSE_S, ends one.
    The gap is the least over every sub-step inside."""
    ends = [k for k, r in enumerate(rows) if r["kind"] in (IDLE, END)]
    out, run, turned, last = [], None, 0.0, None      # run: first and last row

    def close():
        nonlocal run, turned, last
        if run and abs(math.degrees(turned)) >= PIVOT_MIN_DEG:
            r = rows[run[0]]
            out.append({"at_s": round(r["t"] - t0, 1), "to_s": round(rows[run[1]]["t"] - t0, 1),
                        "deg": round(math.degrees(turned), 1),
                        "x_m": round(r["x"] * CELL_M, 2), "y_m": round(r["y"] * CELL_M, 2),
                        "gap_cm": _cm(_least(rows[run[0]:run[1] + 1]))})
        run, turned, last = None, 0.0, None

    for i, j in zip(ends, ends[1:]):
        p, r = rows[i], rows[j]
        travel = math.hypot(r["x"] - p["x"], r["y"] - p["y"]) * CELL_M
        turn = (r["theta"] - p["theta"] + math.pi) % (2 * math.pi) - math.pi
        if travel >= PIVOT_TRAVEL_M:
            close()
        elif abs(turn) > 1e-9:
            if last is not None and r["t"] - last > PIVOT_PAUSE_S:
                close()
            run = (run[0] if run else i, j)
            turned += turn
            last = r["t"]
    close()
    return out


def _during(low, sent, pivots, t0):
    """Where the least gap was, by the section's definitions: at a goal, in a
    pivot, both, or on the way between; and the goal then in force."""
    at = low["t"]
    goal = next((e for e in reversed(sent) if e["at"] <= at), None)
    out = []
    if goal is not None and math.hypot(low["x"] * CELL_M - goal["goal"][0],
                                       low["y"] * CELL_M - goal["goal"][1]) <= AT_GOAL_M:
        out.append("at a goal")
    if any(p["at_s"] - 0.06 <= at - t0 <= p["to_s"] + 0.06 for p in pivots):
        out.append("in a pivot")
    return {"during": " and ".join(out) or "on the way between",
            "goal": None if goal is None else [goal.get("kind"), goal["goal"]]}


def _nearest(low, walls, things):
    """What stood nearest: its name, or `wall`, and its cell."""
    body = chassis(low["x"], low["y"], low["theta"])
    c = min((c for c in walls | set(things) if to_square(low["x"], low["y"], c) < REACH + HALF_DIAG),
            key=lambda c: gap(body, square(*c)))
    return [things.get(c, "wall"), list(c)]


def analyse(steps, evs, world, t0, t1, end=None):
    """The survey from `t0` to `t1` (epoch s): the bars' numbers and the
    recorded ones. `world` is the house as built; its pose is changed here.
    `end` is where the server's own truth had the robot at the end, (x, y) m."""
    walls = {(x, y) for y, row in enumerate(world.layout) for x, c in enumerate(row) if c == CELL_WALL}
    things = set(world.objects)
    room = {c: n for n, cs in sorted(world.rooms.items(), key=lambda kv: -len(kv[1])) for c in cs}
    gaps = Gaps(walls | things)
    rows, seen, prev = [], {}, None
    fell, overhang, jumps, quiet = False, 0.0, 0, 0.0
    for t, x, y, theta, kind in steps:
        if not t0 <= t <= t1:
            continue
        if prev is None or (x, y, theta) != prev[1:]:
            g = gaps.at(x, y, theta)
            world.x, world.y, world.theta = x, y, theta
            f, over, _ = drop_truth(world)
            fell, overhang = fell or f, max(overhang, over)
        if prev is not None:
            jumps += math.hypot(x - prev[1], y - prev[2]) * CELL_M > JUMP_M
            quiet = max(quiet, t - prev[0])
        prev = (t, x, y, theta)
        rows.append({"t": t, "x": x, "y": y, "theta": theta, "kind": kind, "gap": g})
        name = room.get((int(x), int(y)))
        if name:
            seen.setdefault(name, round(t - t0, 1))
    if not rows:
        return {"steps": 0}
    contacts, touching, where, low_step, contact_steps = 0, False, [], False, 0
    for r in rows:
        now = r["gap"] is not None and r["gap"] < CONTACT_CM
        if now and not touching:
            contacts += 1
            where.append({"at_s": round(r["t"] - t0, 1), "x_m": round(r["x"] * CELL_M, 2),
                          "y_m": round(r["y"] * CELL_M, 2), "gap_cm": round(r["gap"], 2)})
        elif now:
            where[-1]["gap_cm"] = min(where[-1]["gap_cm"], round(r["gap"], 2))
        touching = now
        low_step = low_step or now           # a step touches if any of its sub-steps does
        if r["kind"] in (IDLE, END):
            contact_steps += low_step
            low_step = False

    sent = [e for e in evs if e.get("event") == "goal_sent"]
    goals = []
    for k, e in enumerate(sent):
        until = sent[k + 1]["at"] if k + 1 < len(sent) else t1
        gx, gy = e["goal"][0] / CELL_M, e["goal"][1] / CELL_M
        leg = [r for r in rows if e["at"] <= r["t"] < until]
        here = [r for r in leg if math.hypot(r["x"] - gx, r["y"] - gy) * CELL_M <= AT_GOAL_M]
        ended = next((x for x in evs if x.get("event") == "goal_ended" and e["at"] <= x["at"] <= until
                      and x.get("goal") == e["goal"]), {})
        goals.append({"at_s": round(e["at"] - t0, 1), "kind": e.get("kind"), "goal": e["goal"],
                      "room": room.get((int(gx), int(gy))), "ended": ended.get("state"),
                      "wall_m": round(min(to_square(gx, gy, c) for c in walls) * CELL_M, 3),
                      "thing_m": (round(min(to_square(gx, gy, c) for c in things) * CELL_M, 3)
                                  if things else None),
                      "gap_at_goal_cm": _cm(_least(here)), "gap_leg_cm": _cm(_least(leg))})
    low, pivots = _least(rows), _pivots(rows, t0)
    return {"steps": sum(r["kind"] in (IDLE, END) for r in rows), "poses": len(rows),
            "moving_steps": sum(r["kind"] == END for r in rows),
            "jumps": jumps, "longest_quiet_s": round(quiet, 2),
            "tail_s": round(t1 - rows[-1]["t"], 2),
            "end_error_m": None if end is None else round(math.hypot(
                rows[-1]["x"] * CELL_M - end[0], rows[-1]["y"] * CELL_M - end[1]), 4),
            "contacts": contacts, "contact_steps": contact_steps,
            "contact_at": where, "fell": fell, "overhang_cm": round(overhang, 2),
            "min_gap_cm": _cm(low),
            "min_gap_at": None if low is None else {
                "at_s": round(low["t"] - t0, 1), "x_m": round(low["x"] * CELL_M, 2),
                "y_m": round(low["y"] * CELL_M, 2), "room": room.get((int(low["x"]), int(low["y"]))),
                "nearest": _nearest(low, walls, world.objects), **_during(low, sent, pivots, t0)},
            "rooms_entered_s": seen, "goals": goals, "pivots": pivots}
