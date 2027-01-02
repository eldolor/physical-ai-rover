# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.463.B: why a first search never sights its target, and the 80% ceiling.
SIMULATOR, with 3.460's stand-in for the detector. It records and steers
nothing: it reads explore's own state and the simulator's truth for the frames
the mission took, takes no frame, draws no number and passes no time.

    git worktree add --detach TREE 9f93caafaddc48a082d53fc74f6363dfa22c9c42
    python evaluations/first-search-3463/why.py same    OUT.json     --tree TREE --rows A.jsonl,B.jsonl
    python evaluations/first-search-3463/why.py ceiling OUT.json     --tree TREE --rows ...
    python evaluations/first-search-3463/why.py run     OUT.jsonl.gz --tree TREE --rows ... [--only N] [--workers 4]
    python evaluations/first-search-3463/why.py score   OUT.jsonl.gz
    python evaluations/first-search-3463/why.py room    OUT.json     --tree TREE --rows OUT.jsonl.gz

`--rows` are the stored rows of 3.460 at 162dd726 (for `room`, this run's own), TREE the commit that made
them. `same` is W2, `ceiling` W5, `score` W1, W4 and the table. `run` skips the
finds OUT already holds; each job's rows are one gzip member, written when it
ends. The causes, their order and the bars are the section's, written before
any run.

A row keeps raw cells, never an answer (W3). Cells are [x, y] of 0.30 m;
`map` and `seen` are one string a line of the house, joined by "/": "?"
unknown, "." free, "#" occupied; "1" seen, "0" not. Of a row's lists:
  things    the cells of the target's name
  viewing   for each thing, the cells that the harness's planner joins to the
            start and from whose middle the thing is in the picture at one of 24 headings
  unjoined  for each thing, how many such cells the start is not joined to
  frames    [s, x m, y m, heading deg, pan deg, the things in the picture, the
            stand-in's answer, explore's choice]. Answers: d detected, m missed,
            a rightly absent, u no look, t timed out, - not asked. Choices: the
            first letter of the verb, h if a turn or step was held, g if a goal was live
  covered   [s, x m, y m, view deg, thing, m to it, why it was not in the
            picture]: each tick on which `seen` took in a thing's floor
  charges   [s, place, the book's entry, its count, who charged, the goal's kind, its
            end, what the navigator said, the goal]
"""
from __future__ import annotations

import gzip
import json
import logging
import math
import os
import random
import statistics
import subprocess
import sys
import tempfile
from collections import Counter, deque
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

COMMIT = "9f93caafaddc48a082d53fc74f6363dfa22c9c42"
CELL_M, LIMIT_S, HEADINGS, STAND_M, RADIUS_M = 0.30, 1200.0, 24, 0.55, 0.6
HELD_DEG, HELD_M = 1.0, 0.01
FIXED = "complex_house_hazards"                # its low things stand alike in every find
MIN_SAME, MIN_CEILING, RESAMPLES = 106, 96, 2000
MISSED, UNSEEABLE, COUNTED, GIVEN_UP, OFF_MAP, TIME, OTHER = CAUSES = (
    "1 in the picture, missed", "2 cannot be seen", "3 counted as seen", "4 on the map, given up",
    "5 off the map, given up", "6 out of time", "7 other")


# ---------- the causes, from a row's raw cells alone ----------

def cell_of(grid_text, cell):
    return grid_text.split("/")[cell[1]][cell[0]]


def answers(row):
    """{cause: does it fit}, each question asked of every thing of the name."""
    things = row["things"]
    known = [cell_of(row["map"], c) != "?" for c in things]
    seen = [cell_of(row["seen"], c) == "1" for c in things]
    done, limit = row["outcome"] == "exhausted", row["outcome"] == "out_of_budget"
    hit = any(f[5] for f in row["frames"])
    return {MISSED: hit,
            UNSEEABLE: not any(row["viewing"]),
            COUNTED: any(seen) and not hit,
            GIVEN_UP: done and any(k and not s for k, s in zip(known, seen)),
            OFF_MAP: done and not all(known),
            TIME: limit and not all(seen),
            OTHER: True}


def cause(row, order=CAUSES):
    fits = answers(row)
    return next(c for c in order if fits[c])


def key(r):
    return (r["seed"], r["house"], r["k"], r["find"])


def same(r):
    return r["same_path"] and r["same_outcome"]


# ---------- W4 ----------

def named(causes):
    """W4 over [(pair, cause)]: the cause it names, "given up" for 4 and 5
    together, or None; and the shares and resamples behind it."""
    n, counts = len(causes), Counter(c for _, c in causes)
    pairs = {}
    for pair, c in causes:
        pairs.setdefault(pair, []).append(c)
    names, rng, first, half = sorted(pairs), random.Random(3463), Counter(), 0
    for _ in range(RESAMPLES):
        drawn = Counter(c for _ in names for c in pairs[rng.choice(names)])
        (top, most), *rest = drawn.most_common()
        first[top] += not rest or most > rest[0][1]
        half += 2 * (drawn[GIVEN_UP] + drawn[OFF_MAP]) >= sum(drawn.values())
    top = counts.most_common(1)[0][0]
    alone = 3 * counts[top] >= n and first[top] >= 0.9 * RESAMPLES
    both = 2 * (counts[GIVEN_UP] + counts[OFF_MAP]) >= n and half >= 0.9 * RESAMPLES
    return {"named": top if alone else "4 and 5, given up" if both else None, "of": n, "pairs": len(pairs),
            "counts": {c: counts[c] for c in CAUSES}, "shares": {c: round(counts[c] / n, 4) for c in CAUSES},
            "largest_in_resamples": {c: round(first[c] / RESAMPLES, 4) for c in CAUSES},
            "given_up_share": round((counts[GIVEN_UP] + counts[OFF_MAP]) / n, 4),
            "given_up_half_in_resamples": round(half / RESAMPLES, 4)}


# ---------- what is printed beside the causes ----------

def seconds(row):
    """The mission's time by what the body did between two frames."""
    out = Counter()
    for a, b in zip(row["frames"], row["frames"][1:]):
        turned = abs((b[3] - a[3] + 180.0) % 360.0 - 180.0)
        out["driving" if math.dist(a[1:3], b[1:3]) > HELD_M else "turning" if turned > HELD_DEG
            else "blocked turn or step" if "h" in a[7] else "goal live, not moving" if "g" in a[7]
            else "waiting"] += b[0] - a[0]
    return out


def middle(values):
    return round(statistics.median(values), 1) if values else None


def on_the_way(rows, way):
    """Cause 5's column for one of the two ways: where it left the map, and
    what was charged to that frontier."""
    ways = [(r[way], [c for c in r["charges"] if r[way]["goal"] and math.dist(c[2], r[way]["goal"]) <= RADIUS_M])
            for r in rows]
    charged = [[math.dist(c[1], w["goal"]) <= 0.05 for c in cs] for w, cs in ways if cs]
    # The run's rows were written with this state's first wording, which claimed a reason.
    said = {"its frontier had no place to stop": "its frontier was not on the list"}
    return {"state": dict(Counter("no frontier left" if not r["frontiers"] and "frontier" in r[way]["state"]
                                  else said.get(r[way]["state"], r[way]["state"]) for r in rows).most_common()),
            "a_cell_of_room_all_the_way": dict(Counter(str(w["room_all_the_way"]) for w, _ in ways).most_common()),
            "charges_for_its_own_goal": dict(Counter(f"{c[4]}, {c[5]} {c[6]}: {c[7]}" for w, cs in ways for c in cs
                                                     if math.dist(c[1], w["goal"]) <= 0.05).most_common()),
            "charges_for_goals_beside_it": dict(Counter(f"{c[4]}, {c[5]} {c[6]}: {c[7]}" for w, cs in ways for c in cs
                                                        if math.dist(c[1], w["goal"]) > 0.05).most_common()),
            "charged_for_its_own_goal": sum(map(any, charged)),
            "charged_only_for_goals_beside_it": sum(not any(c) for c in charged)}


def beside(rows):
    """The table's right-hand column, for the finds of each cause."""
    of = {c: [r for r in rows if cause(r) == c] for c in CAUSES}
    out = {}
    hit = [[f for f in r["frames"] if f[5]] for r in of[MISSED]]
    out[MISSED] = {"frames_with_it": sorted(map(len, hit)),
                   "answers": dict(Counter(f[6] for fs in hit for f in fs).most_common()),
                   "finds_by_answers": dict(Counter("".join(sorted({f[6] for f in fs})) for fs in hit).most_common())}
    out[UNSEEABLE] = {"has_one_not_joined": sum(any(r["unjoined"]) for r in of[UNSEEABLE])}
    out[COUNTED] = {
        "ended": dict(Counter(r["outcome"] for r in of[COUNTED])),
        "first_covered_from_m": sorted(r["covered"][0][5] for r in of[COUNTED] if r["covered"]),
        "why_not_in_the_picture": dict(Counter(r["covered"][0][6] for r in of[COUNTED] if r["covered"]).most_common()),
        "all_ticks": dict(Counter(c[6] for r in of[COUNTED] for c in r["covered"]).most_common())}
    out[GIVEN_UP] = {"view_there": dict(Counter(g for r in of[GIVEN_UP] for g in r["view_state"] if g).most_common()),
                     "view_goals_there": dict(Counter(str(v[3]) for r in of[GIVEN_UP] for v in r["view_goals"]
                                                      if v[2]).most_common())}
    out[OFF_MAP] = {"to_the_nearest_viewing_place": on_the_way(of[OFF_MAP], "way"),
                    "to_the_target_itself": on_the_way(of[OFF_MAP], "way_on"),
                    "no_frontier_left_at_all": sum(not r["frontiers"] for r in of[OFF_MAP])}
    spent = [seconds(r) for r in of[TIME]]
    out[TIME] = {"on_the_map": sum(any(cell_of(r["map"], c) != "?" for c in r["things"]) for r in of[TIME]),
                 "middle_seconds": {w: middle([s[w] for s in spent]) for w in sorted({w for s in spent for w in s})},
                 "share_of_reachable_floor_known": middle([100.0 * r["reach"][1] / r["reach"][0] for r in of[TIME]])}
    out[OTHER] = {"ended": [r["end_reason"] for r in of[OTHER]]}
    return out


def time_left(rows):
    """M241 point 4: what was unused of the 1,200 s, causes 4 and 5. Not judged."""
    out = {}
    for c in (GIVEN_UP, OFF_MAP):
        mine = [r for r in rows if cause(r) == c]
        left = [LIMIT_S - r["s"] for r in mine]
        out[c] = {"finds": len(left), "middle_s": middle(left), "least_s": round(min(left), 1) if left else None,
                  "most_s": round(max(left), 1) if left else None,
                  "by_house": {h: [len(v), middle(v)] for h in sorted({r["house"] for r in mine})
                               for v in [[LIMIT_S - r["s"] for r in mine if r["house"] == h]]}}
    return out


def afterwards(rows, everyone):
    """Written after the causes were read, so it has no bar: where the robot stood
    when the goals failed at the frontier on the way to the target of each cause 5
    find. Whether another logged find stood on that frontier's goal cell is asked
    only in the house whose things stand alike in every find."""
    cell = lambda x, y: (math.floor(x / CELL_M + 1e-6), math.floor(y / CELL_M + 1e-6))       # noqa: E731
    stood = {}
    for r in everyone:
        for f in r["frames"]:
            stood.setdefault((r["house"], cell(*f[1:3])), set()).add(key(r)[:3])

    def far(r, until=math.inf):
        return max(math.dist(r["frames"][0][1:3], f[1:3]) for f in r["frames"] if f[0] <= until)
    mid = lambda v, n=1: round(statistics.median(v), n) if v else None                       # noqa: E731
    out = {}
    mine = [r for r in rows if cause(r) == OFF_MAP and r["way_on"]["goal"]]
    timed = [r for r in rows if cause(r) == TIME]
    for house in ("all", *sorted({r["house"] for r in mine})):
        some, nearest, others, spots = [r for r in mine if house in ("all", r["house"])], [], 0, []
        for r in some:
            goal = r["way_on"]["goal"]
            at = lambda t: min(r["frames"], key=lambda f: abs(f[0] - t))[1:3]                 # noqa: E731
            nearest += [min(math.dist(at(c[0]), goal) for c in r["charges"] if math.dist(c[2], goal) <= RADIUS_M)]
            others += bool(stood.get((r["house"], cell(*goal)), set()) - {key(r)[:3]})
            far_apart = []
            for c in r["charges"]:
                if all(math.dist(at(c[0]), p) > CELL_M for p in far_apart):
                    far_apart.append(at(c[0]))
            spots.append(len(far_apart))
        end = statistics.median(r["s"] for r in some)
        out[house] = {
            "finds": len(some), "middle_m_from_the_goal_at_the_nearest_failure": mid(nearest, 2),
            "least_m": round(min(nearest), 2), "middle_places_0.3_m_apart_where_goals_failed": mid(spots),
            "another_find_stood_on_its_goal_cell": others if house == FIXED else None, "middle_end_s": round(end, 1),
            "middle_m_farthest_from_the_start": mid([far(r) for r in some]),
            "out_of_time_finds_by_then_m": mid([far(r, end) for r in timed if house in ("all", r["house"])]),
            "middle_percent_of_reachable_floor_known": mid([100.0 * r["reach"][1] / r["reach"][0] for r in some]),
            "failures_charged": sum(len(r["charges"]) for r in some),
            "held_by_the_veto": sum("vetoed" in str(c[7]) for r in some for c in r["charges"]),
            "at": dict(Counter(str(c[7]).split(", ")[-1] for r in some for c in r["charges"]).most_common())}
    return out


def given(name, ranked):
    """W1: the two causes that the left-out finds are given to, in turn: the
    named one (the largest when none is) and the next. When 4 and 5 are named
    together: the smaller of the two, then the largest outside them."""
    if name in CAUSES or name is None:
        top = name or ranked[0]
        return top, next(c for c in ranked if c != top)
    both = [c for c in ranked if c in (GIVEN_UP, OFF_MAP)]
    return both[-1], next(c for c in ranked if c not in both)


def score(rows):
    rows = list({key(r): r for r in rows}.values())
    judged, apart = ([r for r in rows if r["set"] == s] for s in ("judged", "apart"))
    first = {key(r)[:3]: r for r in rows if r["find"] == "first"}
    kept = [r for r in judged if same(r)]
    left = [r for r in judged if not same(r)]
    pair = lambda r: (r["house"], r["target"])                                  # noqa: E731
    got = named([(pair(r), cause(r)) for r in kept])
    ranked = [c for c, n in sorted(got["counts"].items(), key=lambda i: -i[1])]
    either = [named([(pair(r), cause(r)) for r in kept] + [(pair(r), c) for r in left])["named"]
              for c in given(got["named"], ranked)]
    kept2 = [r for r in apart if same(r) and same(first[key(r)[:3]])]
    table = lambda rs: {c: sum(cause(r) == c for r in rs) for c in CAUSES}      # noqa: E731
    return {
        "note": "simulator, with 3.460's stand-in for the detector",
        "W1": {"judged": len(judged), "same": len(kept), "needed": MIN_SAME, "left_out": [list(key(r)) for r in left],
               "named_with_the_left_out_given": either,
               "met": len(judged) == 116 and len(kept) >= MIN_SAME and set(either) == {got["named"]}},
        "W4": got,
        "by_house": {h: table([r for r in kept if r["house"] == h]) for h in sorted({r["house"] for r in kept})},
        "by_pair": {f"{h}, {t}": {c: n for c, n in table([r for r in kept if pair(r) == (h, t)]).items() if n}
                    for h, t in sorted({pair(r) for r in kept})},
        "fits": {c: sum(answers(r)[c] for r in kept) for c in CAUSES},
        "if_the_order_were_reversed": dict(Counter(cause(r, CAUSES[-2::-1] + (OTHER,)) for r in kept).most_common()),
        "several_things_of_the_name": sum(len(r["things"]) > 1 for r in kept),
        "beside": beside(kept), "time_left": time_left(kept),
        "afterwards": afterwards(kept, rows),
        "apart": {"finds": len(apart), "same": len(kept2), "causes": table(kept2), "time_left": time_left(kept2)}}


# ---------- the log ----------

def _finds(tree):
    import importlib.util
    if tree not in sys.path:
        sys.path.insert(0, tree)
    spec = importlib.util.spec_from_file_location(
        "finds_3460", Path(tree) / "evaluations" / "real-sightings-3460" / "finds.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _hook(finds):
    """Wraps what the log listens to, once a process."""
    import brain.explore as explore
    import tests.dock_sweep as dock_sweep
    from brain.frontier import RetryBook
    from robot.veto_run import source_tag
    Agent, log = explore.ExploreAgent, {}
    made, perceive, covers = finds.StandIn.__init__, finds.StandIn.perceive, explore.camera_seen
    choose, verb, ended, send = Agent._choose_tick, Agent._verb, Agent._goal_ended, Agent._send
    frontiers, fail, nav_class = Agent._frontiers, RetryBook.fail, dock_sweep.inflated_nav_class

    def init(self, robot, grid, target, rng):
        made(self, robot, grid, target, rng)
        things = sorted(c for c, n in grid.objects.items() if n == target)
        log.clear()
        log.update(grid=grid, target=target, things=things, start=[math.floor(grid.x), math.floor(grid.y)],
                   frames=[], covered=[], charges=[], view_goals=[], rows={}, verbs=[], frontiers=[],
                   goal=None, agent=None, nav=None)
        taken = robot.get_camera_frame

        def frame():
            f = taken()
            true = self.full(f)
            pan, hit = float(true.get("pan_deg") or 0.0), []
            for d in true["detections"]:
                if d["label"] == target:
                    a, r = grid.theta + math.radians(pan + d["bearing_deg"]), d["distance_m"] / CELL_M
                    at = (grid.x + r * math.cos(a), grid.y + r * math.sin(a))
                    hit.append(min(range(len(things)),
                                   key=lambda i: math.dist(at, (things[i][0] + .5, things[i][1] + .5))))
            row = [round(grid.sim_time, 2), round(grid.x * CELL_M, 2), round(grid.y * CELL_M, 2),
                   round(math.degrees(grid.theta), 1), round(pan, 1), hit, "-", "-"]
            log["rows"] = {f["metadata"]["standin"]: row}
            log["frames"].append(row)
            return f
        robot.get_camera_frame = frame

    def answer(self, frame):
        before, said = Counter(self.counts), "-"
        try:
            return perceive(self, frame)
        finally:
            new = Counter(self.counts) - before
            for name, code in (("detected", "d"), ("absent_true", "a"), ("absent_false_look", "m"),
                               ("absent_false_borderline", "m"), ("unavailable", "u"), ("timed_out", "t")):
                said = code if new[name] else said
            row = log["rows"].get(frame["metadata"]["standin"])
            if row is not None:
                row[6] = said

    def chosen(self, frame, scene):
        log["agent"], log["verbs"] = self, []
        out = choose(self, frame, scene)
        if log["frames"]:
            log["frames"][-1][7] = (str(out[0])[:1] + "h" * any(log["verbs"])
                                    + "g" * (self._goal is not None))
        return out

    def moved(self, action, *a, **kw):
        g = log["grid"]
        x, y, h = g.x, g.y, g.theta
        out = verb(self, action, *a, **kw)
        if action in ("LEFT", "RIGHT", "FORWARD", "REVERSE") and out[0] != "WAIT":
            turned = abs(math.degrees(math.remainder(g.theta - h, 2 * math.pi)))
            gone = math.hypot(g.x - x, g.y - y) * CELL_M
            log["verbs"].append(not out[1] or (turned < HELD_DEG if action in ("LEFT", "RIGHT") else gone < HELD_M))
        return out

    def covering(m, x_m, y_m, view_deg, *a, **kw):
        out = covers(m, x_m, y_m, view_deg, *a, **kw)
        for i, c in enumerate(log["things"]):
            if c in out:
                g = log["grid"]
                log["covered"].append([round(g.sim_time, 2), round(x_m, 2), round(y_m, 2),
                                       round(math.degrees(g.view_angle()), 1), i,
                                       round(math.dist((g.x, g.y), (c[0] + .5, c[1] + .5)) * CELL_M, 2), why_not(g, c)])
        return out

    def goal_ended(self, state, now):
        g = self._goal
        log["goal"] = [g["kind"], state, log["nav"].why if log["nav"] else None,
                       [round(g["x_m"], 2), round(g["y_m"], 2)]]
        if g.get("look_at") and log["view_goals"] and log["view_goals"][-1][3] is None:
            log["view_goals"][-1][3] = f"{state}: {log['goal'][2]}"
        try:
            return ended(self, state, now)
        finally:
            log["goal"] = None

    def sent(self, x_m, y_m, kind, now, **info):
        out = send(self, x_m, y_m, kind, now, **info)
        if kind == "view" and out[0] == "GOAL":
            holds = [i for i, p in enumerate(_patches(self, log["things"])) if p is not None
                     and math.dist(p, info["look_at"]) < 0.02]
            log["view_goals"].append([round(now, 2), [round(x_m, 2), round(y_m, 2)], holds, None])
        return out

    def listed(self, *a, **kw):
        out = frontiers(self, *a, **kw)
        log["frontiers"] = out
        return out

    def failed(self, x_m, y_m, now, *a, **kw):
        n = fail(self, x_m, y_m, now, *a, **kw)
        e, g = self._near(x_m, y_m), log.get("goal") or [None] * 4
        if "charges" in log:
            log["charges"].append([round(now, 2), [round(x_m, 2), round(y_m, 2)], [round(e.x_m, 2), round(e.y_m, 2)],
                                   n, sys._getframe(1).f_code.co_name, *g])
        return n

    def navigator():
        class Logged(nav_class()):
            why = None

            def __init__(self, *a, **kw):
                super().__init__(*a, **kw)
                log["nav"] = self

            def set_goal(self, x_m, y_m):
                self.why = None
                return super().set_goal(x_m, y_m)

            def _note_refusal(self, reason, left, right):
                self.why = f"vetoed: {str(reason).split(' clamped')[0][:30]}, {source_tag(str(reason))}"
                return super()._note_refusal(reason, left, right)

            def get_goal(self):
                live = bool(self.goal and self.goal["state"] == "active")
                out = super().get_goal()
                if live and self.goal["state"] == "aborted":
                    self.why = (f"held 3 s, {self.why}" if self.stuck >= 3
                                else "120 s" if self.polls >= 120 else "no path")
                return out
        return Logged

    finds.StandIn.__init__, finds.StandIn.perceive, explore.camera_seen = init, answer, covering
    Agent._choose_tick, Agent._verb, Agent._goal_ended, Agent._send = chosen, moved, goal_ended, sent
    Agent._frontiers, RetryBook.fail, dock_sweep.inflated_nav_class = listed, failed, navigator
    return log


def _patches(agent, things):
    """For each thing, the middle (as `find_view_gaps` gives it) of the patch
    of unseen known floor that holds it, or None."""
    from brain.frontier import CELL_FREE
    m = agent._last_map
    res, w, h = m["resolution_m"], m["width"], m["height"]
    seen = {agent._to_cell(m, c) for c in agent.seen}
    open_ = {(i % w, i // w) for i, c in enumerate(m["cells"]) if c == CELL_FREE} - seen
    out = []
    for c in things:
        if c not in open_:
            out.append(None)
            continue
        patch, q = {c}, deque([c])
        while q:
            x, y = q.popleft()
            for n in ((x + i, y + j) for i in (-1, 0, 1) for j in (-1, 0, 1)):
                if n in open_ and n not in patch:
                    patch.add(n)
                    q.append(n)
        mx, my = (int(sum(p[i] for p in patch) / len(patch)) for i in (0, 1))
        out.append((m["origin_x_m"] + (mx + 0.5) * res, m["origin_y_m"] + (my + 0.5) * res))
    return out


# ---------- the simulator's truth, on a copy of the house ----------

def in_picture(g, cell):
    """`GridWorld._detections`' own test, for one low thing (`check` compares them)."""
    return why_not(g, cell) == "in the picture"


def why_not(g, cell):
    from sim import renderer
    from sim.grid_world import ROBOT_HALF_CELL
    at = (cell[0] + .5, cell[1] + .5)
    dist = math.dist((g.x, g.y), at)
    if not ROBOT_HALF_CELL < dist <= renderer.FPV_MAX_DIST:
        return "too near or far"
    if not g.floor_in_view(*at):
        return "under the picture's lower edge"
    low = g.low_cells
    others = {c for c in g.objects if c != cell and c not in low}
    if renderer.visible_bearing(g.layout, g.x, g.y, g.view_angle(), cell, solid=others) is None:
        return "behind something or beside the picture"
    return "in the picture"


def joined(g, start):
    """Every cell the harness's planner joins to `start`: its plain path's own
    rule (`WalkingNav._path`), as {cell: the one before it}."""
    from sim.grid_world import CELL_WALL
    prev, q = {tuple(start): None}, deque([tuple(start)])
    while q:
        c = q.popleft()
        for n in ((c[0] + 1, c[1]), (c[0] - 1, c[1]), (c[0], c[1] + 1), (c[0], c[1] - 1)):
            if n not in prev and g._cell(*n) != CELL_WALL and n not in g.objects:
                prev[n] = c
                q.append(n)
    return prev


def stand(g, cell):
    """Can the chassis stand in the middle of this cell, at one of the headings?"""
    if not g._is_passable(*cell) or cell in g.objects:
        return False
    for h in range(HEADINGS):
        g.theta = h * 2 * math.pi / HEADINGS
        if not g.footprint_overlaps(cell[0] + .5, cell[1] + .5):
            return True
    return False


def viewing(g, thing):
    """Every cell where the body can stand and `thing` is in the picture at one of the headings."""
    out, pan, g.pan = [], g.pan, 0
    for y in range(max(0, thing[1] - 15), min(g.height, thing[1] + 16)):
        for x in range(max(0, thing[0] - 15), min(g.width, thing[0] + 16)):
            if not stand(g, (x, y)):
                continue
            g.x, g.y = x + .5, y + .5
            toward = math.degrees(math.atan2(thing[1] + .5 - g.y, thing[0] + .5 - g.x))
            for h in range(HEADINGS):
                g.theta = h * 2 * math.pi / HEADINGS
                # Half the picture's width, and half a cell seen from the next one.
                if abs((math.degrees(g.theta) - toward + 180) % 360 - 180) <= 80 and in_picture(g, thing):
                    out.append((x, y))
                    break
    g.pan = pan
    return out


def reachable_close(g, thing, cells):
    """W5's second half: a joined cell to stand in, its middle within STAND_M
    of the thing's, with a clear line to it."""
    from sim import renderer
    low = g.low_cells
    others = {c for c in g.objects if c != thing and c not in low}
    for c in cells:
        if math.dist(c, thing) * CELL_M <= STAND_M and stand(g, c):
            a = math.atan2(thing[1] - c[1], thing[0] - c[0])
            if renderer.visible_bearing(g.layout, c[0] + .5, c[1] + .5, a, thing, solid=others) is not None:
                return True
    return False


def _way(g, log, cells, ends, nav, onto=()):
    """Cause 5's column: the true way from the start to the nearest of `ends`
    (and from there `onto` the one of these cells beside it), and the frontier
    where it leaves the map."""
    from brain.frontier import CELL_UNKNOWN
    out = {"state": "no way", "goal": None, "room_all_the_way": None}
    prev = joined(g, log["start"])
    steps = {}
    for c, p in prev.items():
        steps[c] = 0 if p is None else steps[p] + 1
    if not ends:
        return out
    to = min(ends, key=lambda c: (steps[c], c))
    path = [to]
    while prev[path[-1]] is not None:
        path.append(prev[path[-1]])
    path.reverse()
    free = {path[0], path[-1]}
    seen, q = {path[0]}, deque([path[0]])
    while q:                                    # InflatedNav's rule: a cell of room on every side
        c = q.popleft()
        for n in ((c[0] + 1, c[1]), (c[0] - 1, c[1]), (c[0], c[1] + 1), (c[0], c[1] - 1)):
            if n not in seen and nav._clear(n, free):
                seen.add(n)
                q.append(n)
    out.update(path_m=round(steps[to] * CELL_M, 1), room_all_the_way=to in seen)
    path += [t for t in onto if math.dist(t, to) == 1][:1]
    unknown = [i for i, c in enumerate(path) if cells[c[1] * g.width + c[0]] == CELL_UNKNOWN]
    if not unknown:
        return {**out, "state": "the whole way is on the map"}
    edge = path[max(0, unknown[0] - 1)]
    out.update(leaves_the_map=[round((edge[0] + .5) * CELL_M, 2), round((edge[1] + .5) * CELL_M, 2)])
    mine = [f for f in log["frontiers"] if edge in {tuple(c) for c in f.cells}]
    if not mine:
        return {**out, "state": "its frontier was not on the list"}
    return {**out, "state": "its frontier was on the list", "goal": [round(v, 2) for v in mine[0].goal]}


def _view_state(agent, things):
    """Cause 4's column, for each thing on the map and not seen when the find ended."""
    from brain.explore import leave_clearance_m
    from brain.frontier import find_view_gaps, known_near
    m, pose = agent._last_map, agent._pose()
    leave = leave_clearance_m(agent.safety.min_distance_cm, agent.body.footprint.length_m)
    seen = {agent._to_cell(m, c) for c in agent.seen}
    gaps = find_view_gaps(m, pose["x_m"], pose["y_m"], seen, clearance_m=leave, pass_m=agent.pass_m)
    out = []
    for p in _patches(agent, things):
        g = None if p is None else next((g for g in gaps if math.dist(g.centre, p) < 0.02), None)
        out.append(None if p is None else "never offered" if g is None
                   else "not allowed" if not agent._view_allowed(g)
                   else "offered" if agent.retry.available(*g.goal, agent.clock(),
                                                           lambda x, y: known_near(m, x, y, agent.retry.radius_m))
                   else "its place had failed")
    return out


def _raw(finds, log, row, cells):
    """One find's raw row. What needs the simulator is asked of a second copy of the house."""
    from brain.frontier import CELL_FREE, CELL_UNKNOWN
    from sim.mock_robot import MockRobot
    agent, things = log["agent"], log["things"]
    g = finds._house(row["house"], row["k"], row["seed"])
    w, h = g.width, g.height
    lines = lambda f: "/".join("".join(f(x, y) for x in range(w)) for y in range(h))       # noqa: E731
    shown = {CELL_FREE: ".", CELL_UNKNOWN: "?"}
    m = agent._last_map
    seen = {agent._to_cell(m, c) for c in agent.seen}
    nav = log["nav"].__class__(MockRobot(g, render=False, exact_verbs=True))
    reach = joined(g, log["start"])
    views = [viewing(g, t) for t in things]
    mine = [[c for c in v if c in reach] for v in views]
    return {
        **{f: row[f] for f in ("seed", "house", "k", "find", "target", "outcome", "end_reason", "s", "path")},
        "start": log["start"], "things": things, "map": lines(lambda x, y: shown.get(cells[y * w + x], "#")),
        "seen": lines(lambda x, y: "1" if (x, y) in seen else "0"),
        "viewing": mine, "unjoined": [len(v) - len(j) for v, j in zip(views, mine)],
        "reach": [len(reach), sum(cells[y * w + x] != CELL_UNKNOWN for x, y in reach)],
        "view_state": _view_state(agent, things), "way": _way(g, log, cells, {c for v in mine for c in v}, nav),
        "way_on": _way(g, log, cells, {c for c in reach if any(math.dist(c, t) == 1 for t in things)}, nav, things),
        "frontiers": [[round(v, 2) for v in f.goal] for f in log["frontiers"]], "view_goals": log["view_goals"],
        "book": [[round(e.x_m, 2), round(e.y_m, 2), e.failures] for e in agent.retry.entries],
        "charges": log["charges"], "covered": log["covered"], "frames": log["frames"]}


_STATE = {}


def _load(tree, hooked):
    logging.disable(logging.WARNING)
    if not _STATE:
        finds = _finds(tree)
        _STATE.update(finds=finds, log=_hook(finds) if hooked else None)
    return _STATE["finds"], _STATE["log"]


def job(args):
    """One `k`: its first find, and its second when that is asked for."""
    tree, seed, house, k, second, hooked = args
    finds, log = _load(tree, hooked)
    from control.inventory_store import InventoryStore
    out = []
    with tempfile.TemporaryDirectory() as tmp:
        store, cells = InventoryStore(os.path.join(tmp, "sight")), None
        for which in ("first", "second") if second else ("first",):
            start = finds.first_start(k) if which == "first" else 60 + k
            row, cells = finds.find(house, k, seed, "sight", start, store, cells, "on")
            out.append((row, _raw(finds, log, row, cells) if hooked else None))
    return out


def one_ceiling(args):
    """W5 for one find's target: [a viewing place, a place to stand close], of one thing."""
    tree, (seed, house, k, which) = args
    finds, _ = _load(tree, False)
    g = finds._house(house, k, seed)
    names = finds.targets(g)
    target = names[k % len(names)]
    (cx, cy), _ = finds._sweep().starts(g, 120, seed)[finds.first_start(k) if which == "first" else 60 + k]
    reach = joined(g, (cx, cy))
    got = [(any(c in reach for c in viewing(g, t)), reachable_close(g, t, reach))
           for t, n in sorted(g.objects.items()) if n == target]
    best = max(got, key=lambda v: (all(v), v))
    return {"seed": seed, "house": house, "k": k, "find": which, "target": target,
            "viewing": best[0], "close": best[1],
            "any_viewing": any(v for v, _ in got), "any_close": any(c for _, c in got)}


def one_check(args):
    """`in_picture` against `_detections`, and `joined` against the planner, at random poses."""
    tree, house = args
    finds, _ = _load(tree, False)
    from sim.mock_robot import MockRobot
    import tests.dock_sweep as dock_sweep
    g, rng, wrong, hits = finds._house(house, 3, 4620), random.Random(house), 0, 0
    nav = dock_sweep.inflated_nav_class()(MockRobot(g, render=False, exact_verbs=True))
    free = [(x, y) for y in range(g.height) for x in range(g.width) if g._is_passable(x, y) and (x, y) not in g.objects]
    low = sorted(g.low_cells)
    for _ in range(400):
        c, t = rng.choice(free), rng.choice(low)
        if rng.random() < 0.8:
            c = min((rng.choice(free) for _ in range(60)), key=lambda c: math.dist(c, t))
        g.x, g.y = c[0] + rng.random(), c[1] + rng.random()
        g.theta = math.atan2(t[1] + .5 - g.y, t[0] + .5 - g.x) + rng.uniform(-0.8, 0.8)
        d = round(math.dist((g.x, g.y), (t[0] + .5, t[1] + .5)) * CELL_M, 3)
        true = any(s["label"] == g.objects[t] and s["distance_m"] == d for s in g._detections())
        hits += true
        wrong += true != in_picture(g, t)
    start = rng.choice(free)
    reach = joined(g, start)
    wrong_ways = sum((nav._path(start, c) is not None) != (c in reach) for c in rng.sample(free, 60))
    return {"house": house, "poses": 400, "in_the_picture": hits, "differ": wrong, "ways": 60, "ways_differ": wrong_ways}


def one_room(args):
    """Afterwards, no bar: to the goal of the frontier on the way to the target, is
    there a path for the harness's planner, and one with a free cell on every side
    (InflatedNav's first choice)? Asked from the start, and from where the robot
    stood at each failure charged there."""
    tree, row = args
    finds, _ = _load(tree, False)
    from sim.mock_robot import MockRobot
    import tests.dock_sweep as dock_sweep
    g = finds._house(row["house"], row["k"], row["seed"])
    nav = dock_sweep.inflated_nav_class()(MockRobot(g, render=False, exact_verbs=True))
    place = row["way_on"]["goal"]
    goal = tuple(math.floor(v / CELL_M) for v in place)

    def ways(start):
        seen, q = {start}, deque([start])
        while q:
            c = q.popleft()
            for n in ((c[0] + 1, c[1]), (c[0] - 1, c[1]), (c[0], c[1] + 1), (c[0], c[1] - 1)):
                if n not in seen and nav._clear(n, {start, goal}):
                    seen.add(n)
                    q.append(n)
        return [goal not in g.objects and goal in joined(g, start), goal not in g.objects and goal in seen]
    at = [min(row["frames"], key=lambda f: abs(f[0] - c[0]))[1:3] for c in row["charges"]
          if math.dist(c[2], place) <= RADIUS_M]
    return {"find": list(key(row)), "object_on_the_goal": g.objects.get(goal), "from_the_start": ways(tuple(row["start"])),
            "from_each_failure": [ways((math.floor(x / CELL_M + 1e-6), math.floor(y / CELL_M + 1e-6))) for x, y in at]}


# ---------- runs ----------

def read(path):
    data = Path(path).read_bytes()
    text = gzip.decompress(data).decode() if str(path).endswith(".gz") else data.decode()
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def stored_rows(paths):
    return {key(r): r for p in paths for r in read(p) if r["arm"] == "sight"}


def never(r):
    """Ended by itself or by the limit, and the stand-in never detected the target."""
    return r["outcome"] in ("exhausted", "out_of_budget") and not r["drawn"].get("detected", 0)


def _tree(tree):
    at = subprocess.run(["git", "-C", tree, "rev-parse", "HEAD"], capture_output=True, text=True, check=True)
    dirty = subprocess.run(["git", "-C", tree, "status", "--porcelain", "-uno"], capture_output=True, text=True, check=True)
    if at.stdout.strip() != COMMIT or dirty.stdout.strip():
        raise SystemExit(f"{tree} is not a clean {COMMIT}")


def check_same(out, tree, stored, workers):
    """W2: 12 finds, 4 a house across the stored times, with the log and without."""
    picks = []
    for house in sorted({i[1] for i in stored}):
        mine = sorted((r["s"], i) for i, r in stored.items() if i[1] == house and i[3] == "first" and never(r))
        picks += [mine[round(q * (len(mine) - 1) / 3)][1] for q in range(4)]
    got = {}
    for hooked in (True, False):
        with ProcessPoolExecutor(workers) as ex:
            got[hooked] = list(ex.map(job, [(tree, *i[:3], False, hooked) for i in picks]))
    rows = [{"find": list(i), "on": on[0][0]["path"], "off": off[0][0]["path"], "stored": stored[i]["path"],
             "whole_row_same": on[0][0] == off[0][0], "outcome": on[0][0]["outcome"]}
            for i, on, off in zip(picks, got[True], got[False])]
    met = len(rows) == 12 and all(r["on"] == r["off"] for r in rows)
    Path(out).write_text(json.dumps({"W2_met": met, "rows": rows}, indent=1) + "\n")
    print("W2", met, sum(r["on"] == r["off"] for r in rows), "of", len(rows), "whole row",
          sum(r["whole_row_same"] for r in rows), "as stored", sum(r["on"] == r["stored"] for r in rows))


def ceiling(out, tree, stored, workers):
    """W5: its own check on the finds that found, then the second finds' targets."""
    found = sorted(i for i, r in stored.items() if r["outcome"] == "found")
    second = sorted(i for i in stored if i[3] == "second")
    wanted = sorted(set(found) | set(second))
    with ProcessPoolExecutor(workers) as ex:
        checks = list(ex.map(one_check, [(tree, h) for h in sorted({i[1] for i in stored})]))
        rows = dict(zip(wanted, ex.map(one_ceiling, [(tree, i) for i in wanted], chunksize=8)))
    ok = lambda ids: sum(rows[i]["viewing"] and rows[i]["close"] for i in ids)            # noqa: E731
    report = {"note": "simulator; places only, not whether a search gets there in time",
              "own_check": {"found": len(found), "pass": ok(found), "met": ok(found) == len(found)},
              "second_finds": len(second), "can_be_seen_and_reached": ok(second), "needed": MIN_CEILING,
              "viewing_place": sum(rows[i]["any_viewing"] for i in second), "place_close": sum(rows[i]["any_close"] for i in second),
              "by_house": {h: [ok([i for i in second if i[1] == h]), sum(i[1] == h for i in second)]
                           for h in sorted({i[1] for i in second})},
              "W5_met": (ok(found) == len(found) and ok(second) >= MIN_CEILING
                         and not any(c["differ"] or c["ways_differ"] for c in checks)), "geometry_check": checks,
              "rows": [rows[i] for i in wanted]}
    Path(out).write_text(json.dumps(report) + "\n")
    print(json.dumps({k: v for k, v in report.items() if k != "rows"}, indent=1))


def run(out, tree, stored, only, workers):
    judged = {i for i, r in stored.items() if i[3] == "first" and never(r)}
    apart = {i for i, r in stored.items() if i[3] == "second" and never(r)}
    which = {**{(*i[:3], "first"): "needed for its second" for i in apart}, **{i: "apart" for i in apart},
             **{i: "judged" for i in judged}}
    done = {key(r) for r in read(out)} if Path(out).exists() else set()
    cost = lambda i: sum(stored[(*i, f)]["s"] for f in ("first", "second") if (*i, f) in which)   # noqa: E731
    jobs = [(tree, *i, (*i, "second") in which, True) for i in sorted({i[:3] for i in which}, key=lambda i: (-cost(i), i))
            if not {(*i, f) for f in ("first", "second") if (*i, f) in which} <= done]
    jobs = jobs[-only:] if only else jobs
    print(len(judged), "judged;", len(apart), "apart;", len(which), "finds;", len(done), "there;", len(jobs), "jobs", flush=True)
    failed = 0
    with ProcessPoolExecutor(workers) as ex:
        waiting = {ex.submit(job, j): j[1:4] for j in jobs}
        for n, got in enumerate(as_completed(waiting), 1):
            if got.exception() is not None:
                failed += 1
                print("FAILED", waiting[got], repr(got.exception()), flush=True)
                continue
            text = ""
            for row, raw in got.result():
                i = key(row)
                if i in which and i not in done:
                    old = stored[i]
                    text += json.dumps({"set": which[i], "same_path": row["path"] == old["path"],
                                        "same_outcome": row["outcome"] == old["outcome"], **raw}) + "\n"
            with open(out, "ab") as f:
                f.write(gzip.compress(text.encode()))
            print(n, "of", len(jobs), waiting[got], flush=True)
    if failed:
        raise SystemExit(f"{failed} jobs failed; their rows are missing")


def main(argv):
    opt = lambda name, default=None: argv[argv.index(name) + 1] if name in argv else default     # noqa: E731
    if argv[:1] == ["score"] and len(argv) == 2:
        print(json.dumps(score(read(argv[1])), indent=1))
        return
    if argv[:1] not in (["same"], ["ceiling"], ["run"], ["room"]) or not opt("--tree") or not opt("--rows"):
        raise SystemExit(__doc__)
    tree, workers = str(Path(opt("--tree")).resolve()), int(opt("--workers", 4))
    _tree(tree)
    if argv[0] == "room":
        mine = [r for r in read(opt("--rows")) if r["set"] == "judged" and cause(r) == OFF_MAP and r["way_on"]["goal"]]
        with ProcessPoolExecutor(workers) as ex:
            rows = list(ex.map(one_room, [(tree, r) for r in mine]))
        each = [w for r in rows for w in r["from_each_failure"]]
        report = {"finds": len(rows), "from_the_start": {"a_path": sum(r["from_the_start"][0] for r in rows),
                                                         "a_path_with_room": sum(r["from_the_start"][1] for r in rows)},
                  "from_each_failure": {"failures": len(each), "a_path": sum(w[0] for w in each),
                                        "a_path_with_room": sum(w[1] for w in each)},
                  "an_object_on_the_goal": sum(bool(r["object_on_the_goal"]) for r in rows)}
        Path(argv[1]).write_text(json.dumps({**report, "rows": rows}) + "\n")
        print(report)
        return
    stored = stored_rows(opt("--rows").split(","))
    if argv[0] == "run":
        run(argv[1], tree, stored, int(opt("--only") or 0), workers)
    else:
        (check_same if argv[0] == "same" else ceiling)(argv[1], tree, stored, workers)


if __name__ == "__main__":
    main(sys.argv[1:])
