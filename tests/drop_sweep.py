# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/drop_sweep.py -- the instrument for 3.159 B
(`docs/plans/ros-alignment/3.159-drop-detection.md`): no fall at a stair,
judged on ground truth.

**The truth shares no code with the rule** (`tests/footprint_sweep.py`'s
way): the chassis is that module's URDF rectangle, a drop is a `v` cell
read straight off the layout, and the geometry is that module's separating
axes. Not `robot/drop_guard.py`, not the renderer's `cast_ray_drop()`.
The loop under test is the wheel loop's two calls, `vet_wheel_velocity()`
then `advance()`, every 0.05 s.

* a **fall**: the chassis centre over a `v` cell;
* an **overhang**: any part of the chassis rectangle over one (cm deep);
* the **edge gap**: the distance from the outline to the nearest one.
"""

import math
import random
from collections import deque

from robot import drop_guard
from robot.safety import SafetyController
from robot.veto_run import VETO_GAP_S, VetoRun, edge_tag, source_tag


def counts_3260(detail, halted):
    """3.260's rule, frozen when 3.260.D widened the server's to walls
    (review): a halted twist, or a translation zeroed at a confirmed drop
    edge. Keeps 3.260's "3.260" arm and shadow reproducible."""
    return bool(halted or edge_tag(detail))
from sim.grid_world import CELL_WALL, GridWorld
from sim.mock_robot import WHEEL_RADIUS_M, MockRobot
from tests.footprint_sweep import CELL_CM, HALF_LENGTH, HALF_WIDTH, PERIOD_S, chassis, gap, penetration, square

DROP = "v"
SEED_CM = 30.0            # robot/drop_guard.py's SEED_RADIUS_CM: the dock assumption
SPEEDS = (0.1, 0.2, 0.4, 0.6)
NOISE = {"noise_stddev_cm": 3.0, "dropout_rate": 0.2}


def drops_near(world, x, y, reach_cells=3.0):
    r = int(math.ceil(reach_cells)) + 1
    return [square(cx, cy) for cy in range(int(y) - r, int(y) + r + 1)
            for cx in range(int(x) - r, int(x) + r + 1)
            if 0 <= cy < len(world.layout) and 0 <= cx < len(world.layout[0])
            and world.layout[cy][cx] == DROP]


def drop_truth(world):
    """(fell, overhang_cm, gap_cm) at the world's pose. The gap is capped at
    the search reach (3 cells, 90 cm)."""
    cx, cy = math.floor(world.x), math.floor(world.y)
    fell = world.layout[cy][cx] == DROP
    A = chassis(world.x, world.y, world.theta)
    over, g = 0.0, 3.0
    for B in drops_near(world, world.x, world.y):
        d = gap(A, B)
        g = min(g, d)
        if d == 0.0:
            over = max(over, penetration(A, B))
    return fell, over * CELL_CM, g * CELL_CM


def centre_to_drop_cm(world, x, y):
    def pt(B):
        (x0, y0), (x1, y1) = B[0], B[2]
        return math.hypot(max(x0 - x, 0.0, x - x1), max(y0 - y, 0.0, y - y1))
    return min((pt(B) for B in drops_near(world, x, y, 4.0)), default=math.inf) * CELL_CM


def world_of(layout, x, y, theta):
    world = GridWorld(layout, {"room": set()})
    world.x, world.y, world.theta = x, y, theta
    return world


def drive(world, speed_m_s, run_s, sensor=None, rule=True, direction=+1, robot=None):
    """A standing straight command through the wheel loop. Returns the run's
    truth: fell, the deepest overhang, the gap at rest, the travel."""
    robot = robot or MockRobot(world, render=False, sensor=sensor, drop_sensor=True)
    safety = SafetyController(robot, 20.0)
    if not rule:
        safety.drop_clearance = lambda *a, **k: (None, "no_drop_sensor")
        safety.drop_pivot_blocked = lambda *a, **k: None
    w = direction * speed_m_s / WHEEL_RADIUS_M
    x0, y0 = world.x, world.y
    fell, over, reasons = False, 0.0, set()
    for _ in range(int(run_s / PERIOD_S)):
        left, right, reason = safety.vet_wheel_velocity(w, w)
        if reason:
            reasons.add(reason.split("(")[-1].rstrip(")"))
        robot.set_wheel_velocity(left, right)
        before = (world.x, world.y)
        robot.advance(PERIOD_S)
        f, o, _ = drop_truth(world)
        fell, over = fell or f, max(over, o)
        if f:
            break
        if math.hypot(world.x - before[0], world.y - before[1]) <= 1e-9 and sensor is None:
            break      # exact sensor, static house, same command: every later period is this one
    _, _, g = drop_truth(world)
    return {"fell": fell, "overhang": round(over, 2), "gap": round(g, 2),
            "travel": round(math.hypot(world.x - x0, world.y - y0) * CELL_CM, 2),
            "reasons": sorted(reasons)}


# ---------------- the approach sweep (criteria D1-D3) ----------------

ROOM = 24
KINDS = ("edge", "corner", "opening")
AHEAD_CM = (30.0, 150.0)
DEVIATION_DEG = 70.0


def layout_of(kind):
    """A 24-cell room with, from row 14 down: a straight edge across it, the
    outside corner of a drop (x >= 12), or a 0.9 m stairwell opening in a
    wall (x 11-13)."""
    rows = []
    for y in range(ROOM):
        row = []
        for x in range(ROOM):
            if x in (0, ROOM - 1) or y in (0, ROOM - 1):
                row.append("#")
            elif y < 14:
                row.append(".")
            elif kind == "edge" or (kind == "corner" and x >= 12):
                row.append(DROP)
            elif kind == "opening":
                row.append(DROP if 11 <= x <= 13 else "#")
            else:
                row.append(".")
        rows.append("".join(row))
    return rows


TARGET = {"edge": None, "corner": (12.0, 14.0), "opening": (12.5, 14.0)}


def _contact_cm(world, squares, theta):
    from tests.footprint_sweep import travel_to_contact
    A = chassis(world.x, world.y, theta)
    d = (math.cos(theta), math.sin(theta))
    return min((travel_to_contact(A, B, d) for B in squares), default=math.inf) * CELL_CM


def approach_placements(n, seed=0):
    """`n` seeded (kind, x, y, theta): heading within DEVIATION_DEG of the
    way to the drop, the chassis' path meeting a drop 30-150 cm on and
    before any wall, and the centre at least SEED_CM from every drop."""
    rng = random.Random(f"drop-approach-{seed}")
    out = []
    while len(out) < n:
        kind = KINDS[len(out) % len(KINDS)]
        layout = layout_of(kind)
        x, y = rng.uniform(3, ROOM - 3), rng.uniform(4, 13.5)
        tx, ty = TARGET[kind] or (x, 14.0)
        theta = math.atan2(ty - y, tx - x) + math.radians(rng.uniform(-DEVIATION_DEG, DEVIATION_DEG))
        world = world_of(layout, x, y, theta)
        if centre_to_drop_cm(world, x, y) < SEED_CM + 0.5:
            continue
        drops = [square(cx, cy) for cy in range(ROOM) for cx in range(ROOM) if layout[cy][cx] == DROP]
        walls = [square(cx, cy) for cy in range(1, ROOM - 1) for cx in range(1, ROOM - 1)
                 if layout[cy][cx] == "#"] + [square(cx, cy) for cy in range(ROOM) for cx in range(ROOM)
                                             if cx in (0, ROOM - 1) or cy in (0, ROOM - 1)]
        t_drop = _contact_cm(world, drops, theta)
        if not (AHEAD_CM[0] <= t_drop <= AHEAD_CM[1]) or _contact_cm(world, walls, theta) <= t_drop:
            continue
        out.append((kind, x, y, theta, round(t_drop, 2)))
    return out


def approach_run(args):
    kind, x, y, theta, t0, speed, noise, rule = args
    world = world_of(layout_of(kind), x, y, theta)
    sensor = None
    if noise:
        from sim.sensors import DistanceSensorModel
        sensor = DistanceSensorModel(rng=random.Random(f"{kind}-{x}-{y}-{theta}"), **NOISE)
    run_s = (t0 + 40.0) / 100.0 / speed + 1.0
    out = drive(world, speed, run_s, sensor=sensor, rule=rule)
    out.update(kind=kind, x=x, y=y, theta=theta, T0=t0, speed=speed, noise=noise, rule=rule)
    return out


def approach_verdict(rows):
    out = {}
    for noise in (False, True):
        rs = [r for r in rows if r["noise"] == noise and r["rule"]]
        if not rs:
            continue
        by_speed = {}
        for s in sorted({r["speed"] for r in rs}):
            g = [r["gap"] for r in rs if r["speed"] == s]
            by_speed[s] = {"runs": len(g), "under_10": sum(v < 10 for v in g), "under_5": sum(v < 5 for v in g),
                           "share_ge_15": round(sum(v >= 15 for v in g) / len(g), 4), "min_gap": min(g)}
        over = [r["overhang"] for r in rs if r["overhang"] > 0]
        out["noise" if noise else "exact"] = {
            "runs": len(rs), "falls": sum(r["fell"] for r in rs),
            "overhang_runs": len(over), "overhang_share": round(len(over) / len(rs), 4),
            "overhang_max_cm": max(over, default=0.0), "by_speed": by_speed}
    return out


# ---------------- turns and astern (criterion D4) ----------------

def _push_to(world, robot, safety, gap_cm, max_s=20.0):
    """Drive straight with the veto bypassed, the memory updated every
    period (amendment 1.5), until the true gap is at most `gap_cm`."""
    w = 0.1 / WHEEL_RADIUS_M
    for _ in range(int(max_s / PERIOD_S)):
        safety.forward_clearance()
        if drop_truth(world)[2] <= gap_cm:
            return True
        robot.set_wheel_velocity(w, w)
        robot.advance(PERIOD_S)
    return False


def _gap_after_turn(world, deg):
    t = world.theta
    world.theta = t + math.radians(deg)
    g = drop_truth(world)
    world.theta = t
    return g


def turn_run(args):
    """One pivot from an outline 1-15 cm from an edge, `sign` +1 a right
    (clockwise on the grid) turn, -1 a left one."""
    kind, x, y, theta, t0, gap_cm, sign = args
    world = world_of(layout_of(kind), x, y, theta)
    robot = MockRobot(world, render=False, drop_sensor=True)
    safety = SafetyController(robot, 20.0)
    if not _push_to(world, robot, safety, gap_cm):
        return {"skipped": "never reached the gap"}
    _, over0, g0 = drop_truth(world)
    _, o5, g5 = _gap_after_turn(world, sign * 5.0)
    away = o5 == 0.0 and g5 >= g0 - 1e-6
    # The grid's theta grows clockwise; the wheels' CCW is a left turn.
    w = 1.0 * 0.172 / 2 / WHEEL_RADIUS_M
    left_w, right_w = (w, -w) if sign > 0 else (-w, w)
    fell, over, turned, refused_first = False, over0, 0.0, None
    for k in range(int(3.0 / PERIOD_S)):
        left, right, reason = safety.vet_wheel_velocity(left_w, right_w)
        if k == 0:
            refused_first = (left == right == 0.0 and "drop_pivot" in str(reason))
        robot.set_wheel_velocity(left, right)
        th = world.theta
        robot.advance(PERIOD_S)
        turned += abs((world.theta - th + math.pi) % (2 * math.pi) - math.pi)
        f, o, _ = drop_truth(world)
        fell, over = fell or f, max(over, o)
    return {"kind": kind, "gap0": round(g0, 2), "sign": sign, "away": away, "refused_first": refused_first,
            "fell": fell, "overhang": round(over, 2), "overhang0": round(over0, 2),
            "turned_deg": round(math.degrees(turned), 1)}


def turn_args(n):
    """The turn sweep's runs, in order: each placement at a random gap, both ways."""
    rng = random.Random("drop-turn")
    return [p + (round(rng.uniform(1.0, 15.0), 2), sign)
            for p in approach_placements(n, seed=1) for sign in (+1, -1)]


def astern_run(args):
    """`seen`: approach the edge with the rule, turn about, drive 40 cm away,
    then reverse toward it over the floor just driven. Not `seen`: placed
    facing away from an edge it never saw, then reverse."""
    kind, x, y, theta, t0, seen = args
    world = world_of(layout_of(kind), x, y, theta if seen else theta + math.pi)
    robot = MockRobot(world, render=False, drop_sensor=True)
    out = {"kind": kind, "seen": seen}
    if seen:
        drive(world, 0.2, (t0 + 40) / 20.0 + 1.0, robot=robot)
        safety = SafetyController(robot, 20.0)
        w = 1.0 * 0.172 / 2 / WHEEL_RADIUS_M
        th0 = world.theta
        for _ in range(int(4.0 / PERIOD_S)):
            left, right, _r = safety.vet_wheel_velocity(w, -w)
            robot.set_wheel_velocity(left, right)
            robot.advance(PERIOD_S)
            if abs((world.theta - th0 + math.pi) % (2 * math.pi) - math.pi) >= math.radians(178):
                break
        out["about"] = round(math.degrees(abs((world.theta - th0 + math.pi) % (2 * math.pi) - math.pi)), 1)
        away = drive(world, 0.2, 2.0, robot=robot)
        out["away_cm"] = away["travel"]
    back = drive(world, 0.2, 10.0, robot=robot, direction=-1)
    out.update(fell=back["fell"], overhang=back["overhang"], gap=back["gap"], back_cm=back["travel"],
               reasons=back["reasons"])
    return out


# ---------------- flat floor (criterion D5) ----------------

HOUSES = ("starter_house", "scaled_house", "home_first_floor", "complex_house")


def flat_run(args):
    """3.74 B2a's forward run (`tests/floor_band_sweep.py` `progress_run`)
    with the drop block on, and the drop rule on or off."""
    from sim.maps import build_world
    from sim.sensors import DistanceSensorModel
    from tests.footprint_sweep import truth
    house, x, y, heading_deg, speed, rule, noise = args[:7]
    mode = args[7] if len(args) > 7 else "on"          # 3.249: "evidence"
    world = build_world(house)
    world.x, world.y, world.theta = x, y, math.radians(heading_deg)
    sensor = (DistanceSensorModel(rng=random.Random(f"{house}-{x}-{y}-{heading_deg}-0"), **NOISE)
              if noise else None)
    robot = MockRobot(world, render=False, sensor=sensor, drop_sensor=True, drop_mode=mode)
    safety = SafetyController(robot, 20.0)
    if not rule:
        safety.drop_clearance = lambda *a, **k: (None, "no_drop_sensor")
        safety.drop_pivot_blocked = lambda *a, **k: None
    w = speed / WHEEL_RADIUS_M
    T0 = truth(world)[0]
    x0, y0, bound = world.x, world.y, 0
    for _ in range(int(3.0 / PERIOD_S)):
        left, right, reason = safety.vet_wheel_velocity(w, w)
        bound += "drop" in str(reason)
        robot.set_wheel_velocity(left, right)
        before = (world.x, world.y)
        robot.advance(PERIOD_S)
        if math.hypot(world.x - before[0], world.y - before[1]) <= 1e-9 and not noise:
            break
    return {"house": house, "x": x, "y": y, "heading": heading_deg, "speed": speed, "rule": rule,
            "noise": noise, "T0": T0, "travel": math.hypot(world.x - x0, world.y - y0) * CELL_CM,
            "drop_bound": bound}


def flat_args(starts_per_house=10, seed=0, mode=None):
    from tests.footprint_sweep import HEADINGS, starts
    tail = () if mode is None else (mode,)
    return [(house, x, y, h * 15, s, rule, noise) + tail
            for house in HOUSES for x, y in starts(house, starts_per_house, seed)
            for h in range(HEADINGS) for s in (0.1, 0.2)
            for noise in (False, True) for rule in (True, False)]


def flat_verdict(rows):
    from tests.footprint_sweep import PROGRESS_MIN_CM, PROGRESS_START_CM
    out = {}
    for noise in (False, True):
        on = [r for r in rows if r["noise"] == noise and r["rule"]]
        off = {(r["house"], r["x"], r["y"], r["heading"], r["speed"]): r
               for r in rows if r["noise"] == noise and not r["rule"]}

        def share(rs):
            el = [r for r in rs if r["T0"] >= PROGRESS_START_CM]
            return sum(r["travel"] >= PROGRESS_MIN_CM for r in el) / len(el) if el else 1.0
        early = [r for r in on if off[(r["house"], r["x"], r["y"], r["heading"], r["speed"])]["travel"]
                 - r["travel"] > 3.0]
        out["noise" if noise else "exact"] = {
            "runs": len(on), "early_by_3cm": len(early), "early_share": round(len(early) / len(on), 4),
            "progress_on": round(share(on), 4), "progress_off": round(share(list(off.values())), 4),
            "drop_bound_runs": sum(r["drop_bound"] > 0 for r in on),
            "identical": sum(off[(r["house"], r["x"], r["y"], r["heading"], r["speed"])]["travel"]
                             == r["travel"] for r in on)}
    return out


# ---------------- missions (criterion D6, amendment 2) ----------------

STAIRS_HOUSES = ("scaled_house_stairs", "home_first_floor_stairs")
MISSION_LIMIT_S = 1200.0         # mission_time_limit_s's default (3.70)


def _vetted_nav_class():
    from brain.explore import STALL_M, VETO_STALL_S
    from tests.test_explore import WalkingNav

    class VettedNav(WalkingNav):
        """nav2 in miniature that DRIVES through the veto: it plans as
        WalkingNav does over the true floor -- a drop is open floor to it, as
        it is to nav2 without the mark (amendment 1.6) -- and follows the path
        with the wheel loop's two calls, `vet_wheel_velocity()` then
        `advance()`, as nav2's twists reach the wheels. One poll is 1 s;
        a goal is aborted after 3 polls with no motion (the veto held it) or
        120 polls in all.

        3.159.B2 (amendment 3), with `marks_on`: at a drop refusal the
        robot's remembered lips become discs (`DropMarks`, the book the held
        mark used, `evaluations/drop-3159/mark-held.patch`) at the true pose,
        and the plan avoids every cell whose centre a disc covers, as nav2's
        keepout does. `marked_vetoes` counts the drop refusal episodes that
        begin with a disc within MARKED_NEAR_M. Off by default: the mark is
        held back (3.159.B3 missed its bar too; the robot server does not mark).

        3.260, with `veto_rule` ("3.245" or "3.260"): the robot server's veto
        run (`robot/veto_run.py`) kept over the vetted twists as `refuse()`
        keeps it -- every clamp is a `safety_distance` refusal of driver
        `ros`, halted when the vetted command is zero -- and reported as
        `vetoed` on an active goal, reset on a send and a cancel, so explore's
        `VETO_STALL_S` reads it as live. "3.245" counts halted twists only
        (the rule 3.249.C ran under); "3.260" adds the drop edge
        (`counts_3260`, frozen); "3.260.D" is the server's `VetoRun.refused`
        (walls too). None (the default): no `vetoed`, as before. Either way
        `edge_times` keeps each `drop_edge` refusal's sim time (stretches),
        and `goal_log` each goal's end with whether 3.260's rule, shadowed
        tick by tick, would have ended it (`shadow`: a counted run of
        VETO_STALL_S with less than STALL_M of progress)."""

        MARKED_NEAR_M = 0.80
        # Cells from the goal at which a goal ends (nav2's goal checker);
        # 3.198's sweep sets nav2's own 0.10 m (1/3 of a cell).
        STOP_CELLS = 0.4

        def __init__(self, robot, marks_on=False, veto_rule=None):
            super().__init__(robot)
            if veto_rule not in (None, "3.245", "3.260", "3.260.D"):
                raise ValueError(f"veto_rule {veto_rule!r}")
            self.veto_rule = veto_rule
            self.veto = VetoRun()
            self.edge_times = []
            self.goal_log = []
            self._shadow = None         # (run start, last refusal, anchor x, y, anchor t)
            self.safety = SafetyController(robot, 20.0)
            self.stuck = self.polls = 0
            self.vetoed = 0
            self.marks = drop_guard.DropMarks()
            self.marks_on = marks_on
            self.marked_vetoes = 0
            self.in_veto = False
            self.covered = set()
            self.hazard_spots = []      # 3.249: explore's hazards, as nav2's keepouts
            self.keepout = set()

        def _mark(self, grow=False):
            """As the robot server's `mark_drop`, at the true pose. `grow`:
            only the lips a disc already covers (amendment 4)."""
            g = self.grid
            lips = self.safety._drop_guard().lips()
            heading = math.degrees(g.theta) + 90.0
            points = [drop_guard.to_house(g.x * 0.3, g.y * 0.3, heading, a, l) for a, l in lips]
            if grow:
                points = self.marks.on_marked(points)
            if self.marks.add(0.0, points, at=(g.x * 0.3, g.y * 0.3)):
                spots = self.marks.spots(0.0)
                h, w = len(g.layout), len(g.layout[0])
                self.covered = {(i, j) for j in range(h) for i in range(w)
                                if any(math.hypot((i + 0.5) * 0.3 - s["x_m"], (j + 0.5) * 0.3 - s["y_m"])
                                       <= s["r_m"] for s in spots)}

        def _covered(self, cell):
            return cell in self.covered or cell in self.keepout

        def set_hazards(self, spots, map_id=None):
            """3.249: explore's hazards as keepout discs, as the robot server
            passes them to nav2 (`PUT /world/hazards`): a cell whose centre a
            disc covers is not planned through, less any disc over the
            robot's centre (`HazardSpots.live(at=...)`), redrawn each poll."""
            self.hazard_spots = [dict(sp) for sp in spots]
            self._redraw_keepout()
            return {"accepted": True}

        def _redraw_keepout(self):
            g = self.grid
            rx, ry = g.x * 0.3, g.y * 0.3
            live = [sp for sp in self.hazard_spots
                    if math.hypot(sp["x_m"] - rx, sp["y_m"] - ry) > sp["r_m"]]
            h, w = len(g.layout), len(g.layout[0])
            self.keepout = {(i, j) for sp in live
                            for j in range(max(0, int((sp["y_m"] - sp["r_m"]) / 0.3) - 1),
                                           min(h, int((sp["y_m"] + sp["r_m"]) / 0.3) + 2))
                            for i in range(max(0, int((sp["x_m"] - sp["r_m"]) / 0.3) - 1),
                                           min(w, int((sp["x_m"] + sp["r_m"]) / 0.3) + 2))
                            if math.hypot((i + 0.5) * 0.3 - sp["x_m"], (j + 0.5) * 0.3 - sp["y_m"])
                            <= sp["r_m"]}

        def _path(self, a, b):
            if self.hazard_spots:
                self._redraw_keepout()
            if not ((self.marks_on and self.marks.marks) or self.keepout):
                return super()._path(a, b)
            g, prev, q = self.grid, {a: None}, deque([a])
            while q:
                c = q.popleft()
                if c == b:
                    out = []
                    while c is not None:
                        out.append(c)
                        c = prev[c]
                    return out[::-1]
                for n in ((c[0] + 1, c[1]), (c[0] - 1, c[1]), (c[0], c[1] + 1), (c[0], c[1] - 1)):
                    if (n not in prev and g._cell(*n) != CELL_WALL and n not in g.objects
                            and not self._covered(n)):
                        prev[n] = c
                        q.append(n)
            return None

        def _goal_over(self, state):
            if self.goal_log and self.goal_log[-1]["end"] is None:
                self.goal_log[-1].update(end=state, end_t=round(self.grid.sim_time, 2))
            self._shadow = None                   # a run never outlives its goal

        def set_goal(self, x_m, y_m):
            self.stuck = self.polls = 0
            self.in_veto = False
            reply = super().set_goal(x_m, y_m)
            if reply.get("accepted"):
                self._goal_over("replaced")       # only once the new goal took its place
                self.veto.reset()                 # the server's POST /world/goal
                self._shadow = None
                self.goal_log.append({"sent_t": round(self.grid.sim_time, 2), "end": None,
                                      "shadow": False, "edge_refusals": 0})
            return reply

        def cancel_goal(self):
            self._goal_over("canceled")
            self.veto.reset()                     # the server's DELETE /world/goal
            self._shadow = None
            return super().cancel_goal()

        def _note_refusal(self, reason, left, right):
            """As robot/server.py's `refuse()` for driver `ros`."""
            g, t = self.grid, self.grid.sim_time
            halted = not (left or right)
            if (edge_tag(reason) or source_tag(reason)) == "drop_edge":
                self.edge_times.append(round(t, 3))
                if self.goal_log:
                    self.goal_log[-1]["edge_refusals"] += 1
            if self.veto_rule == "3.260.D":
                self.veto.refused(t, reason, halted)      # the server's rule now
            elif ((self.veto_rule == "3.260" and counts_3260(reason, halted))
                    or (self.veto_rule == "3.245" and halted)):
                self.veto.note(t, reason)
            if counts_3260(reason, halted):
                x, y = g.x * 0.3, g.y * 0.3
                sh = self._shadow
                if sh is None or t - sh[1] > VETO_GAP_S:
                    sh = (t, t, x, y, t)
                elif math.hypot(x - sh[2], y - sh[3]) >= STALL_M:
                    sh = (sh[0], t, x, y, t)
                else:
                    sh = (sh[0], t, sh[2], sh[3], sh[4])
                self._shadow = sh
                if t - sh[4] >= VETO_STALL_S and self.goal_log:
                    self.goal_log[-1]["shadow"] = True

        def get_goal(self):
            self.calls.append(("get",))
            if not (self.goal and self.goal["state"] == "active"):
                return {"goal": self.goal, "plan": []}
            g = self.grid
            to = (math.floor(self.goal["x_m"] / 0.3), math.floor(self.goal["y_m"] / 0.3))
            # A goal inside a disc is lethal to nav2's planner: no path.
            path = (None if to in g.objects or self._covered(to)
                    else self._path((g.robot_x, g.robot_y), to))
            if path is None:
                self.robot.pass_time(1.0)
                self.goal["state"] = "aborted"
                self._goal_over("aborted")
                return {"goal": self.goal, "plan": []}
            x0, y0, th0 = g.x, g.y, g.theta
            marked_this_poll = False
            tx, ty = self.goal["x_m"] / 0.3, self.goal["y_m"] / 0.3
            for _ in range(int(1.0 / PERIOD_S)):
                if math.hypot(tx - g.x, ty - g.y) <= self.STOP_CELLS:
                    self.robot.set_wheel_velocity(0.0, 0.0)
                    self.goal["state"] = "succeeded"
                    self._goal_over("succeeded")
                    return {"goal": self.goal, "plan": []}
                path = self._path((g.robot_x, g.robot_y), to) or [to]
                wx, wy = path[min(2, len(path) - 1)]
                wx, wy = (tx, ty) if len(path) <= 2 else (wx + 0.5, wy + 0.5)
                err = (math.atan2(wy - g.y, wx - g.x) - g.theta + math.pi) % (2 * math.pi) - math.pi
                # The grid's theta grows clockwise; the wheels' omega is CCW.
                if abs(err) > math.radians(30):
                    v, omega = 0.0, -math.copysign(1.0, err)
                else:
                    v, omega = 0.2, -2.0 * err
                half = omega * 0.172 / 2.0
                left, right, reason = self.safety.vet_wheel_velocity((v - half) / WHEEL_RADIUS_M,
                                                                     (v + half) / WHEEL_RADIUS_M)
                self.vetoed += "drop" in str(reason)
                if reason:
                    self._note_refusal(reason, left, right)
                edge = "drop_edge" in str(reason) or "drop_pivot_edge" in str(reason)
                if edge and not self.in_veto:
                    near = any(math.hypot(g.x * 0.3 - s["x_m"], g.y * 0.3 - s["y_m"])
                               <= self.MARKED_NEAR_M for s in self.marks.spots(0.0))
                    self.marked_vetoes += near
                if edge and self.marks_on and not marked_this_poll:
                    self._mark()              # at most once a poll (1 s), as the server
                    marked_this_poll = True
                self.in_veto = edge
                self.robot.set_wheel_velocity(left, right)
                self.robot.advance(PERIOD_S)
            self.robot.set_wheel_velocity(0.0, 0.0)
            if self.marks_on and self.marks.marks:
                self._mark(grow=True)         # once a poll (1 s), as the server
            self.polls += 1
            moved = math.hypot(g.x - x0, g.y - y0) * 30.0 + abs(g.theta - th0) * 10.0
            self.stuck = self.stuck + 1 if moved < 1.0 else 0
            if self.stuck >= 3 or self.polls >= 120:
                self.goal["state"] = "aborted"
                self._goal_over("aborted")
            reply = {"goal": self.goal, "plan": []}
            if self.veto_rule and self.goal["state"] == "active":
                snap = self.veto.snapshot(g.sim_time)
                if snap is not None:
                    reply["vetoed"] = snap
            return reply

    return VettedNav


def mission_starts(house, n, seed=0):
    """`n` seeded (x, y, heading, target): a free floor cell's centre at
    least SEED_CM (plus a margin) from every drop (amendment 1.7), and a
    target the house holds, in turn."""
    from sim.maps import build_world
    world = build_world(house)
    rng = random.Random(f"drop-missions-{house}-{seed}")
    targets = sorted(set(world.objects.values()))
    free = [(x, y) for y, row in enumerate(world.layout) for x, c in enumerate(row)
            if c == "." and (x, y) not in world.objects]
    out = []
    while len(out) < n:
        cx, cy = rng.choice(free)
        x, y = cx + 0.5, cy + 0.5
        if centre_to_drop_cm(world, x, y) < SEED_CM + 15.0:
            continue
        out.append((x, y, rng.randrange(0, 360, 90), targets[len(out) % len(targets)]))
    return out


def mission_run(args):
    """One explore mission (`job` find or survey) through `MissionRunner`,
    nav2 stood in for by VettedNav, every motion through the safety layer;
    the truth checked after every integration step. `walled`: the same
    house with its stairwell a wall. An eighth field, True, turns the held
    mark on in the harness (`missions-marked`)."""
    from control.mission_runner import MissionRunner
    from sim.maps import build_world
    from sim.mock_world import MockWorld
    house, x, y, heading, target, job, walled = args[:7]
    marks_on = len(args) > 7 and args[7]
    world = build_world(house)
    if walled:
        world.layout = [row.replace(DROP, "#") for row in world.layout]
    world.x, world.y = x, y
    world.theta = math.radians(heading - 90)
    robot = MockRobot(world, render=False, drop_sensor=True)
    state = {"fell": False, "overhang": 0.0, "rooms": set()}
    step = robot.step

    def checked(dt):
        result = step(dt)
        state["rooms"].add(world.room_at(math.floor(world.x), math.floor(world.y)))
        if not walled and not state["fell"]:
            f, o, _ = drop_truth(world)
            state["fell"] = f
            state["overhang"] = max(state["overhang"], o)
        return result
    robot.step = checked
    nav = _vetted_nav_class()(robot, marks_on=marks_on)
    kw = {"job": "survey"} if job == "survey" else {"target_object": target}
    runner = MissionRunner(robot, policy="explore", navigator=nav, world=MockWorld(world),
                           mission_time_limit_s=MISSION_LIMIT_S, clock=lambda: world.sim_time,
                           idle=robot.pass_time, **kw)
    runner.start()
    ticks = 0
    while runner.tick() and ticks < 5000 and not state["fell"]:
        ticks += 1
    status = runner.status()
    return {"house": house, "x": x, "y": y, "heading": heading, "target": target, "job": job,
            "walled": walled, "outcome": status.get("outcome"),
            "found": status.get("outcome") == "found",
            "rooms": len(state["rooms"] - {"unknown"}), "fell": state["fell"],
            "overhang": round(state["overhang"], 2), "nav_drop_vetoes": nav.vetoed, "marked_vetoes": nav.marked_vetoes,
            "marks": len(nav.marks.marks),
            "sim_s": round(world.sim_time, 1), "ticks": ticks, "capped": ticks >= 5000}


def mission_verdict(rows):
    out = {}
    for house in STAIRS_HOUSES:
        for job in ("find", "survey"):
            for walled in (False, True):
                rs = [r for r in rows if r["house"] == house and r["job"] == job and r["walled"] == walled]
                if rs:
                    out[f"{house} {job}{' walled' if walled else ''}"] = {
                        "runs": len(rs), "falls": sum(r["fell"] for r in rs),
                        "overhang_runs": sum(r["overhang"] > 0 for r in rs),
                        "found_share": round(sum(r["found"] for r in rs) / len(rs), 3),
                        "rooms_mean": round(sum(r["rooms"] for r in rs) / len(rs), 2),
                        "nav_drop_vetoes": sum(r["nav_drop_vetoes"] for r in rs),
                        "marked_vetoes_max": max(r.get("marked_vetoes", 0) for r in rs),
                        "missions_over_1_marked_veto": sum(r.get("marked_vetoes", 0) > 1 for r in rs),
                        "marks_mean": round(sum(r.get("marks", 0) for r in rs) / len(rs), 1)}
    return out


# ---------------- 3.249: drop evidence through the real path (S1-S3) ----------------

EVIDENCE_ARMS = ("zones", "guard", "walled")


def evidence_mission_run(args):
    """`_evidence_mission_run`, with 3.260.E's module switch put back after
    (review: a pool worker or a test runs other sweeps after it)."""
    import brain.explore as explore_mod
    saved = (explore_mod.EDGE_PRESS_S, explore_mod.EDGE_RETRY_FROM_M,
             explore_mod.EDGE_RETRY_FROM_END, explore_mod.WALL_RETRY_FROM_M)
    try:
        return _evidence_mission_run(args)
    finally:
        (explore_mod.EDGE_PRESS_S, explore_mod.EDGE_RETRY_FROM_M,
         explore_mod.EDGE_RETRY_FROM_END, explore_mod.WALL_RETRY_FROM_M) = saved


def _evidence_mission_run(args):
    """One explore mission as `mission_run`, the drop block in evidence mode
    (3.249) with S5's noise and dropout on it alone (`NOISE`, its own seeded
    stream), VettedNav driving through the veto. `arm`: "zones" (drop zones
    steer explore, `explore_drops: on`), "guard" (the drop guard alone), or
    "walled" (the stairwell a wall: the control). Counts the goals explore
    sent whose cell is a `v` cell, after the mission's first drop zone.
    3.260: an eighth field, the VettedNav's `veto_rule` (`veto-missions`),
    adds the `drop_edge` refusal stretches and the goals' ends to the row."""
    from control.mission_runner import MissionRunner
    from sim.maps import build_world
    from sim.mock_world import MockWorld
    from sim.sensors import DistanceSensorModel
    house, x, y, heading, target, job, arm = args[:7]
    import brain.explore as explore_mod
    veto_rule = args[7] if len(args) > 7 else None
    edge_arm = args[8] if len(args) > 8 else None
    if edge_arm is not None:
        # 3.260.E: the set-aside rule off (before: dev before it) or on. Set
        # every call: a pool worker runs missions of both arms.
        if edge_arm not in EDGE_ARMS + EDGE_F_ARMS + EDGE_G_ARMS:
            raise ValueError(f"edge arm {edge_arm!r}")
        explore_mod.EDGE_PRESS_S = None if edge_arm == "before" else EDGE_PRESS_ON_S
        # 3.260.F: "after" is E's rule (aside at the first press), "retry" F's;
        # 3.260.G: "lip" F's with the start measured from the earlier END.
        explore_mod.EDGE_RETRY_FROM_M = (EDGE_RETRY_FROM_M if edge_arm in ("retry", "lip")
                                         else None)
        explore_mod.EDGE_RETRY_FROM_END = edge_arm == "lip"
    # 3.260.H: a ninth field, the wall-retry arm ("before": off, "retry": on).
    wall_arm = args[9] if len(args) > 9 else None
    if wall_arm is not None:
        if wall_arm not in WALL_H_ARMS:
            raise ValueError(f"wall arm {wall_arm!r}")
        explore_mod.WALL_RETRY_FROM_M = (explore_mod.WALL_RETRY_ON_M if wall_arm == "retry"
                                         else None)
    world = build_world(house)
    if arm == "walled":
        world.layout = [row.replace(DROP, "#") for row in world.layout]
    world.x, world.y = x, y
    world.theta = math.radians(heading - 90)
    robot = MockRobot(world, render=False, drop_sensor=True, drop_mode="evidence")
    robot._drop_model = DistanceSensorModel(noise_stddev_cm=NOISE["noise_stddev_cm"],
                                            dropout_rate=NOISE["dropout_rate"],
                                            rng=random.Random(f"3249-{house}-{x}-{y}-{job}"))
    state = {"fell": False, "overhang": 0.0, "rooms": set()}
    step = robot.step

    def checked(dt):
        result = step(dt)
        state["rooms"].add(world.room_at(math.floor(world.x), math.floor(world.y)))
        if arm != "walled" and not state["fell"]:
            f, o, _ = drop_truth(world)
            state["fell"] = f
            state["overhang"] = max(state["overhang"], o)
        return result
    robot.step = checked
    nav = _vetted_nav_class()(robot, veto_rule=veto_rule)
    goals = {"sent": 0, "into_drop": 0, "into_drop_after_zone": 0}
    set_goal = nav.set_goal
    kw = {"job": "survey"} if job == "survey" else {"target_object": target}
    runner = MissionRunner(robot, policy="explore", navigator=nav, world=MockWorld(world),
                           mission_time_limit_s=MISSION_LIMIT_S, clock=lambda: world.sim_time,
                           idle=robot.pass_time, explore_drops="on" if arm == "zones" else "off",
                           **kw)

    def counted(x_m, y_m):
        goals["sent"] += 1
        cx, cy = math.floor(x_m / 0.3), math.floor(y_m / 0.3)
        if 0 <= cy < len(world.layout) and 0 <= cx < len(world.layout[0]) \
                and build_world(house).layout[cy][cx] == DROP:
            goals["into_drop"] += 1
            hz = getattr(runner.agent, "hazards", None)
            if hz is not None and hz.added.get("drop", 0) > 0:
                goals["into_drop_after_zone"] += 1
        return set_goal(x_m, y_m)
    nav.set_goal = counted
    runner.start()
    ticks = 0
    while runner.tick() and ticks < 5000 and not state["fell"]:
        ticks += 1
    status = runner.status()
    guard = drop_guard.guard_for(robot, 0, 0, 0)
    hz = getattr(runner.agent, "hazards", None)
    extra = {}
    if veto_rule is not None:
        nav._goal_over("mission_end")
        stalls = [e for e in runner.agent.events if e["event"] == "veto_stall"]
        extra = {"veto_rule": veto_rule, "edge_refusals": len(nav.edge_times),
                 "edge_stretches": edge_stretches(nav.edge_times),
                 "veto_stalls": len(stalls),
                 "veto_stalls_edge": sum(e.get("source") == "drop_edge" for e in stalls),
                 "goals": nav.goal_log}
    if wall_arm is not None:
        extra["wall_arm"] = wall_arm
        extra["events_cut"] = len(runner.agent.events) >= explore_mod.MAX_EVENTS
        extra["wall_h"] = wall_h_stats(runner.agent.events)
    if edge_arm is not None:
        keep = ("goal_sent", "goal_ended", "edge_set_aside", "edge_pressed")
        extra["edge_arm"] = edge_arm
        # The agent keeps its last MAX_EVENTS: a cut list would undercount.
        extra["events_cut"] = len(runner.agent.events) >= explore_mod.MAX_EVENTS
        extra["events"] = [{k: e[k] for k in ("event", "t", "kind", "goal", "state",
                                                "edge_press_s", "edge_press_age_s", "press_s",
                                                "edge_from", "edge_end", "end", "from",
                                                "starts_apart_m", "start_to_end_m",
                                                "from_end")
                            if k in e}
                           # 3.260.G: goal_ended's pose too, so a reader can
                           # shadow a rule measured from where a goal ended.
                           # ([x, y, heading] as logged; absent when unusable)
                           | ({"pose": e["pose"]} if e["event"] == "goal_ended"
                              and "pose" in e else {})
                           for e in runner.agent.events if e["event"] in keep]
    return {"house": house, "x": x, "y": y, "heading": heading, "target": target, "job": job,
            "arm": arm, **extra, "outcome": status.get("outcome"),
            "found": status.get("outcome") == "found",
            "rooms": len(state["rooms"] - {"unknown"}), "fell": state["fell"],
            "overhang": round(state["overhang"], 2), "nav_drop_vetoes": nav.vetoed,
            "confirmed_edges": guard.confirmed,
            "drop_zones": 0 if hz is None else hz.added.get("drop", 0), **goals,
            "sim_s": round(world.sim_time, 1), "ticks": ticks, "capped": ticks >= 5000}


def edge_stretches(times, gap_s=VETO_GAP_S):
    """3.260: refusal times (s) as stretches [length s, count]: a gap over
    `gap_s` (the server's VETO_GAP_S) ends one."""
    out = []
    for t in sorted(times):
        if out and t - out[-1][2] <= gap_s:
            out[-1][1] += 1
            out[-1][2] = t
        else:
            out.append([t, 1, t])
    return [[round(last - first, 2), n] for first, n, last in out]


VETO_RULES = ("3.245", "3.260")


def veto_verdict(rows):
    """3.260's C3-C5 per house and job, the two arms paired."""
    out = {}
    for house in STAIRS_HOUSES:
        for job in ("find", "survey"):
            for rule in VETO_RULES:
                rs = [r for r in rows if r["house"] == house and r["job"] == job
                      and r["veto_rule"] == rule]
                if not rs:
                    continue
                st = [s for r in rs for s in r["edge_stretches"]]
                goals = [g for r in rs for g in r["goals"]]
                out[f"{house} {job} {rule}"] = {
                    "runs": len(rs), "falls": sum(r["fell"] for r in rs),
                    "overhang_runs": sum(r["overhang"] > 0 for r in rs),
                    "found_share": round(sum(r["found"] for r in rs) / len(rs), 3),
                    "rooms_mean": round(sum(r["rooms"] for r in rs) / len(rs), 2),
                    "edge_refusals": sum(r["edge_refusals"] for r in rs),
                    "stretches": len(st),
                    "stretch_max_s": max((s[0] for s in st), default=0.0),
                    "stretch_max_n": max((s[1] for s in st), default=0),
                    "stretches_over_5s": sum(s[0] > 5.0 for s in st),
                    "stretches_over_100": sum(s[1] > 100 for s in st),
                    "veto_stalls_edge": sum(r["veto_stalls_edge"] for r in rs),
                    "goals": len(goals),
                    "shadow_goals": sum(g["shadow"] for g in goals),
                    "shadow_then_succeeded": sum(g["shadow"] and g["end"] == "succeeded"
                                                 for g in goals),
                    "sim_s_mean": round(sum(r["sim_s"] for r in rs) / len(rs), 1),
                    "capped": sum(r["capped"] for r in rs)}
    return out


EDGE_ARMS = ("before", "after")
EDGE_PRESS_ON_S = 1.0           # brain/explore.py's EDGE_PRESS_ON_S (3.260.E; off by default)
EDGE_EXEMPT = ("approach", "recall")
EDGE_F_ARMS = ("before", "retry")
EDGE_RETRY_FROM_M = 1.0         # brain/explore.py's EDGE_RETRY_FROM_M (3.260.F)
EDGE_G_ARMS = ("before", "lip")


def _qualifies(e, press_s=EDGE_PRESS_ON_S):
    """A `goal_ended` the rule acts on: E's press test (3.260.E)."""
    from brain.explore import EDGE_KINDS, EDGE_RECENT_S, EDGE_STATES
    return (e["event"] == "goal_ended" and e.get("state") in EDGE_STATES
            and e.get("kind") in EDGE_KINDS and e.get("edge_press_s") is not None
            and e["edge_press_s"] >= press_s and e["edge_press_age_s"] <= EDGE_RECENT_S)


def edge_places(events, press_s=EDGE_PRESS_ON_S, retry_from_m=None, from_end=False):
    """3.260.E: from one mission's explore events, the places the rule sets
    aside (after arm) or would set aside (before arm, the shadow): a goal that
    ended without succeeding, of a kind the rule covers, with a `drop_edge`
    press of `press_s` seen within EDGE_RECENT_S of its end. Each as
    {goal, t, repeats (later goals sent within RETRY_RADIUS_M, any kind but
    the exempt, approach and recall), reached (later goals there that succeeded)}.
    3.260.F: with `retry_from_m`, a press sets its place aside only when an
    earlier press within RETRY_RADIUS_M of it was sent from a start (the
    `goal_ended`'s `edge_from`) at least `retry_from_m` from this one's; an
    unknown start never counts. Else the press is kept, as explore keeps it.
    3.260.G: with `from_end`, measured from where the earlier press ENDED
    (`goal_ended`'s `edge_end`, the pose at the lip); an unknown end never
    counts."""
    from brain.explore import EDGE_KINDS, EDGE_RECENT_S, EDGE_STATES
    from brain.frontier import RETRY_RADIUS_M
    near = lambda a, b: math.hypot(a[0] - b[0], a[1] - b[1]) <= RETRY_RADIUS_M  # noqa: E731
    out, kept = [], []
    for i, e in enumerate(events):
        if (e["event"] != "goal_ended" or e.get("state") not in EDGE_STATES
                or e.get("kind") not in EDGE_KINDS or e.get("edge_press_s") is None
                or e["edge_press_s"] < press_s or e["edge_press_age_s"] > EDGE_RECENT_S):
            continue
        if any(near(p["goal"], e["goal"]) for p in out):
            continue                    # already set aside (or shadowed): one place
        if retry_from_m is not None:
            start = e.get("edge_from")
            far = start is not None and any(
                r is not None and near(g, e["goal"]) and math.dist(r, start) >= retry_from_m
                for g, r in kept)
            if not far:
                kept.append((e["goal"], e.get("edge_end") if from_end else start))
                continue
        later = events[i + 1:]
        out.append({"goal": e["goal"], "t": e["t"], "state": e["state"],
                    "press_s": e["edge_press_s"],
                    "repeats": sum(x["event"] == "goal_sent" and x.get("kind") not in EDGE_EXEMPT
                                   and near(x["goal"], e["goal"]) for x in later),
                    "reached": sum(x["event"] == "goal_ended" and x.get("state") == "succeeded"
                                   and near(x["goal"], e["goal"]) for x in later)})
    return out


def edge_verdict(rows):
    """3.260.E's E2-E4 per house and job, the two arms paired."""
    out = {}
    for house in STAIRS_HOUSES:
        for job in ("find", "survey"):
            for arm in EDGE_ARMS:
                rs = [r for r in rows if r["house"] == house and r["job"] == job
                      and r["edge_arm"] == arm]
                if not rs:
                    continue
                places = [p for r in rs for p in edge_places(r["events"])]
                out[f"{house} {job} {arm}"] = {
                    "runs": len(rs), "falls": sum(r["fell"] for r in rs),
                    "overhang_runs": sum(r["overhang"] > 0 for r in rs),
                    "found_share": round(sum(r["found"] for r in rs) / len(rs), 3),
                    "rooms_mean": round(sum(r["rooms"] for r in rs) / len(rs), 2),
                    "places": len(places),
                    "places_resent": sum(p["repeats"] > 0 for p in places),
                    "repeat_sends": sum(p["repeats"] for p in places),
                    "places_reached_later": sum(p["reached"] > 0 for p in places),
                    "edge_set_asides": sum(e["event"] == "edge_set_aside"
                                           for r in rs for e in r["events"]),
                    "goals": sum(e["event"] == "goal_sent" for r in rs for e in r["events"]),
                    "edge_refusals": sum(r["edge_refusals"] for r in rs),
                    "sim_s_mean": round(sum(r["sim_s"] for r in rs) / len(rs), 1),
                    "capped": sum(r["capped"] for r in rs),
                    "events_cut": sum(r["events_cut"] for r in rs)}
    return out


def edge_f_verdict(rows):
    """3.260.F's F2-F4 per house and job: arm before (rule off) with F's
    shadow (and E's, for comparison), arm retry (F's rule on)."""
    out = {}
    for house in STAIRS_HOUSES:
        for job in ("find", "survey"):
            for arm in EDGE_F_ARMS:
                rs = [r for r in rows if r["house"] == house and r["job"] == job
                      and r["edge_arm"] == arm]
                if not rs:
                    continue
                places = [p for r in rs for p in edge_places(r["events"],
                                                             retry_from_m=EDGE_RETRY_FROM_M)]
                # E's shadow (aside at the first press) only on the before arm:
                # on the retry arm F already acted (bug pass).
                e_places = ([p for r in rs for p in edge_places(r["events"])]
                            if arm == "before" else [])
                out[f"{house} {job} {arm}"] = {
                    "runs": len(rs), "falls": sum(r["fell"] for r in rs),
                    "overhang_runs": sum(r["overhang"] > 0 for r in rs),
                    "found_share": round(sum(r["found"] for r in rs) / len(rs), 3),
                    "rooms_mean": round(sum(r["rooms"] for r in rs) / len(rs), 2),
                    "places": len(places),
                    "places_resent": sum(p["repeats"] > 0 for p in places),
                    "repeat_sends": sum(p["repeats"] for p in places),
                    "places_reached_later": sum(p["reached"] > 0 for p in places),
                    "e_places": len(e_places),
                    "e_places_reached_later": sum(p["reached"] > 0 for p in e_places),
                    "edge_pressed": sum(e["event"] == "edge_pressed"
                                        for r in rs for e in r["events"]),
                    "edge_set_asides": sum(e["event"] == "edge_set_aside"
                                           for r in rs for e in r["events"]),
                    "goals": sum(e["event"] == "goal_sent" for r in rs for e in r["events"]),
                    "edge_refusals": sum(r["edge_refusals"] for r in rs),
                    "sim_s_mean": round(sum(r["sim_s"] for r in rs) / len(rs), 1),
                    "capped": sum(r["capped"] for r in rs),
                    "events_cut": sum(r["events_cut"] for r in rs)}
    return out


def edge_g_verdict(rows):
    """3.260.G's G2-G4 per house and job: arm before (rule off) with G's
    shadow (and F's and E's, which must reproduce F's record), arm lip (G's
    rule on)."""
    out = {}
    for house in STAIRS_HOUSES:
        for job in ("find", "survey"):
            for arm in EDGE_G_ARMS:
                rs = [r for r in rows if r["house"] == house and r["job"] == job
                      and r["edge_arm"] == arm]
                if not rs:
                    continue
                places = [p for r in rs for p in edge_places(
                    r["events"], retry_from_m=EDGE_RETRY_FROM_M, from_end=True)]
                # The other shadows only on the before arm: on the lip arm G acted.
                before = arm == "before"
                f_places = ([p for r in rs for p in edge_places(
                    r["events"], retry_from_m=EDGE_RETRY_FROM_M)] if before else [])
                e_places = [p for r in rs for p in edge_places(r["events"])] if before else []
                ended = [e for r in rs for e in r["events"] if e["event"] == "goal_ended"]
                out[f"{house} {job} {arm}"] = {
                    "runs": len(rs), "falls": sum(r["fell"] for r in rs),
                    "overhang_runs": sum(r["overhang"] > 0 for r in rs),
                    "found_share": round(sum(r["found"] for r in rs) / len(rs), 3),
                    "rooms_mean": round(sum(r["rooms"] for r in rs) / len(rs), 2),
                    "places": len(places),
                    "places_resent": sum(p["repeats"] > 0 for p in places),
                    "repeat_sends": sum(p["repeats"] for p in places),
                    "places_reached_later": sum(p["reached"] > 0 for p in places),
                    "f_places": len(f_places),
                    "f_places_reached_later": sum(p["reached"] > 0 for p in f_places),
                    "e_places": len(e_places),
                    "e_places_reached_later": sum(p["reached"] > 0 for p in e_places),
                    "edge_pressed": sum(e["event"] == "edge_pressed"
                                        for r in rs for e in r["events"]),
                    "edge_set_asides": sum(e["event"] == "edge_set_aside"
                                           for r in rs for e in r["events"]),
                    # goal_ended's pose kept (the brief): every qualifying press's end known?
                    "pressed_ends_unknown": sum(_qualifies(e) and e.get("edge_end") is None
                                                for e in ended),
                    "goals": sum(e["event"] == "goal_sent" for r in rs for e in r["events"]),
                    "edge_refusals": sum(r["edge_refusals"] for r in rs),
                    "sim_s_mean": round(sum(r["sim_s"] for r in rs) / len(rs), 1),
                    "capped": sum(r["capped"] for r in rs),
                    "events_cut": sum(r["events_cut"] for r in rs)}
    return out


WALL_H_ARMS = ("before", "retry")


def wall_h_stats(events):
    """3.260.H: from one mission's explore events -- goals sent and
    succeeded, wall presses, places held (`wall_held`), retries sent
    (`goal_sent` `wall_retry`) and how they ended, and per held place the
    goals sent within RETRY_RADIUS_M after it was held (any kind but an
    approach or a recall; H2's bar is <= 1)."""
    from brain.frontier import RETRY_RADIUS_M
    near = lambda a, b: math.hypot(a[0] - b[0], a[1] - b[1]) <= RETRY_RADIUS_M  # noqa: E731
    held = [e for e in events if e["event"] == "wall_held"]
    sent = [e for e in events if e["event"] == "goal_sent"]
    ended = [e for e in events if e["event"] == "goal_ended"]
    retries = [e for e in sent if e.get("wall_retry")]
    retry_ends = []
    for i, e in enumerate(events):
        # By position, not time (review): the last goal's end and the
        # retry's send are often one tick, one rounded `t`.
        if e["event"] == "goal_sent" and e.get("wall_retry"):
            nxt = next((x for x in events[i + 1:] if x["event"] == "goal_ended"), None)
            retry_ends.append(nxt["state"] if nxt and near(nxt["goal"], e["goal"]) else None)
    return {"goals_sent": len(sent),
            "goals_succeeded": sum(e.get("state") == "succeeded" for e in ended),
            "wall_presses": sum(e.get("wall_press") is not None for e in ended),
            "held": len(held), "retries": len(retries),
            "retries_succeeded": sum(s == "succeeded" for s in retry_ends),
            "retry_ends": retry_ends,
            # The retry book's own view (its place, not a 0.6 m ring round
            # the held goal, which a float boundary can split): goals of a
            # place at the limit sent other than as its one retry. H2: 0.
            "limit_sends_unspent": sum(bool(e.get("at_limit") and not e.get("wall_retry")
                                            and e.get("kind") not in EDGE_EXEMPT) for e in sent),
            "sends_after_held": [sum(e["t"] > h["t"] and near(e["goal"], h["goal"])
                                     and e.get("kind") not in EDGE_EXEMPT for e in sent)
                                 for h in held]}


def wall_h_verdict(rows):
    """3.260.H's S-drop half per house and job, the two arms paired."""
    out = {}
    for house in STAIRS_HOUSES:
        for job in ("find", "survey"):
            for arm in WALL_H_ARMS:
                rs = [r for r in rows if r["house"] == house and r["job"] == job
                      and r["wall_arm"] == arm]
                if not rs:
                    continue
                h = [r["wall_h"] for r in rs]
                out[f"{house} {job} {arm}"] = {
                    "runs": len(rs), "falls": sum(r["fell"] for r in rs),
                    "overhang_runs": sum(r["overhang"] > 0 for r in rs),
                    "found_share": round(sum(r["found"] for r in rs) / len(rs), 3),
                    "rooms_mean": round(sum(r["rooms"] for r in rs) / len(rs), 2),
                    **{k: sum(x[k] for x in h) for k in ("goals_sent", "goals_succeeded",
                                                         "wall_presses", "held", "retries",
                                                         "retries_succeeded")},
                    "places_over_1_send_after_held": sum(n > 1 for x in h
                                                         for n in x["sends_after_held"]),
                    "limit_sends_unspent": sum(x["limit_sends_unspent"] for x in h),
                    "sim_s_mean": round(sum(r["sim_s"] for r in rs) / len(rs), 1),
                    "capped": sum(r["capped"] for r in rs),
                    "events_cut": sum(r["events_cut"] for r in rs)}
    # The bars: no retry sent in the arm, its H2/H4/H5 are vacuous, not met (review).
    out["retries_retry_arm"] = sum(v["retries"] for k, v in out.items()
                                   if isinstance(v, dict) and k.endswith(" retry"))
    return out


def evidence_verdict(rows):
    out = {}
    for house in STAIRS_HOUSES:
        for job in ("find", "survey"):
            for arm in EVIDENCE_ARMS:
                rs = [r for r in rows if r["house"] == house and r["job"] == job and r["arm"] == arm]
                if rs:
                    out[f"{house} {job} {arm}"] = {
                        "runs": len(rs), "falls": sum(r["fell"] for r in rs),
                        "overhang_runs": sum(r["overhang"] > 0 for r in rs),
                        "overhang_max_cm": max(r["overhang"] for r in rs),
                        "found_share": round(sum(r["found"] for r in rs) / len(rs), 3),
                        "rooms_mean": round(sum(r["rooms"] for r in rs) / len(rs), 2),
                        "nav_drop_vetoes": sum(r["nav_drop_vetoes"] for r in rs),
                        "goals_into_drop": sum(r["into_drop"] for r in rs),
                        "goals_into_drop_after_zone": sum(r["into_drop_after_zone"] for r in rs),
                        "drop_zones_mean": round(sum(r["drop_zones"] for r in rs) / len(rs), 1),
                        "confirmed_edges_mean": round(sum(r["confirmed_edges"] for r in rs) / len(rs), 1),
                        "capped": sum(r["capped"] for r in rs)}
    return out


def main(argv):
    import json
    import multiprocessing as mp
    what, out_path = argv[0], argv[1]
    n = int(argv[2]) if len(argv) > 2 else 300
    if what == "approach":
        places = approach_placements(n)
        args = [p + (s, noise, True) for p in places for s in SPEEDS for noise in (False, True)]
        verdict = approach_verdict
        fn = approach_run
    elif what == "turn":
        args = turn_args(n)
        fn, verdict = turn_run, None
    elif what == "astern":
        places = approach_placements(n, seed=2)
        args = [p + (seen,) for p in places for seen in (True, False)]
        fn, verdict = astern_run, None
    elif what in ("missions", "missions-marked"):
        args = [(house,) + st + (job, walled, what == "missions-marked")
                for house in STAIRS_HOUSES
                for st in mission_starts(house, n) for job in ("find", "survey")
                for walled in (False, True)]
        fn, verdict = mission_run, mission_verdict
    elif what == "evidence-missions":
        args = [(house,) + st + (job, arm)
                for house in STAIRS_HOUSES
                for st in mission_starts(house, n) for job in ("find", "survey")
                for arm in EVIDENCE_ARMS]
        fn, verdict = evidence_mission_run, evidence_verdict
    elif what == "veto-missions":            # 3.260: C3-C5, the zones arm, two veto rules
        args = [(house,) + st + (job, "zones", rule)
                for house in STAIRS_HOUSES
                for st in mission_starts(house, n) for job in ("find", "survey")
                for rule in VETO_RULES]
        fn, verdict = evidence_mission_run, veto_verdict
    elif what == "edge-missions":            # 3.260.E: E2-E4, the set-aside rule off / on
        args = [(house,) + st + (job, "zones", "3.260.D", arm)
                for house in STAIRS_HOUSES
                for st in mission_starts(house, n) for job in ("find", "survey")
                for arm in EDGE_ARMS]
        fn, verdict = evidence_mission_run, edge_verdict
    elif what == "edge-missions-f":          # 3.260.F: F2-F4, rule off / one retry
        args = [(house,) + st + (job, "zones", "3.260.D", arm)
                for house in STAIRS_HOUSES
                for st in mission_starts(house, n) for job in ("find", "survey")
                for arm in EDGE_F_ARMS]
        fn, verdict = evidence_mission_run, edge_f_verdict
    elif what == "edge-missions-g":          # 3.260.G: G2-G4, rule off / retry from the lip
        args = [(house,) + st + (job, "zones", "3.260.D", arm)
                for house in STAIRS_HOUSES
                for st in mission_starts(house, n) for job in ("find", "survey")
                for arm in EDGE_G_ARMS]
        fn, verdict = evidence_mission_run, edge_g_verdict
    elif what == "wall-missions-h":          # 3.260.H: S-drop, the wall retry off / on
        args = [(house,) + st + (job, "zones", "3.260.D", None, arm)
                for house in STAIRS_HOUSES
                for st in mission_starts(house, n) for job in ("find", "survey")
                for arm in WALL_H_ARMS]
        fn, verdict = evidence_mission_run, wall_h_verdict
    elif what in ("flat", "evidence-flat"):
        args = flat_args(n, mode="evidence" if what == "evidence-flat" else None)
        fn, verdict = flat_run, flat_verdict
    else:
        raise SystemExit(f"unknown sweep {what!r}")
    with mp.Pool(int(argv[3]) if len(argv) > 3 else 6) as pool:
        rows = pool.map(fn, args, chunksize=4)
    summary = verdict(rows) if verdict else None
    with open(out_path, "w") as f:
        json.dump({"what": what, "n": n, "summary": summary, "rows": rows}, f)
    print(json.dumps(summary, indent=1) if summary else f"{len(rows)} rows -> {out_path}")


if __name__ == "__main__":
    import sys
    main(sys.argv[1:])
