# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/reverse-refused-376/rear_again.py -- 3.376.F: do the rear corners
touch with the body nearest the car
(`docs/plans/ros-alignment/3.376-reverse-refused.md`, "Step F").

    python evaluations/reverse-refused-376/rear_again.py run <arm> <dir> [workers]
    python evaluations/reverse-refused-376/rear_again.py check <dir> <arm>...
    python evaluations/reverse-refused-376/rear_again.py judge <dir> <out.json>
    python evaluations/reverse-refused-376/rear_again.py part2 <dir> <out.json>
    python evaluations/reverse-refused-376/rear_again.py after <dir> <out.json>

`run` drives `sweep.py`'s explore finds, today's code, on 40 fresh starts, and
writes `<dir>/<arm>.json`. Each run's row is kept in `<dir>/<arm>.rows.jsonl` as
it finishes, and the same command goes on from there. `check` prints what would
stop the step in the arms named, and nothing else. `judge` reads the four arms and writes part 1 and its
verdict. `part2` adds the rules' counts to that file, and refuses unless the
verdict is "real". `after` adds a count made once part 2 was read, which judges
nothing. Every line it judges by is in the section file, written
before the first run; the constants below are those lines.

What is the car's here and not the simulator's (`Car`):

* The outline that touches is the CAD's plan view (`rear_corners.py`), in the
  simulator's own collision and in the true gap. The guard keeps its rectangle.
* The wheels turn at the speed the Rover's LEFT and RIGHT ask of them, and in
  the `slip` arms they count `SLIP` times the turn the body makes. The odometry
  is the wheels', as on the car. nav2's follow and Spin go through the same
  wheels, so they slip too.
"""

import hashlib
import json
import math
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT), str(HERE)]

import rear_corners as rc       # noqa: E402

SLIP = 2.24                 # 3.352's D2: the wheels' turn over the lidar's, hardwood
VERB_RAD_S = 1.2            # robot/hardware_robot.py's LEFT and RIGHT, at the wheels, no slip
ARMS = {"slip": {"mast": "recorded", "slip": SLIP},
        "grip": {"mast": "recorded", "slip": 1.0},
        "slip_nomast": {"mast": None, "slip": SLIP},
        "grip_nomast": {"mast": None, "slip": 1.0}}
JUDGED = ("slip", "grip")
RUNS = 40
START_SEED = "376F"
LIMIT_S = 1200.0            # config/robot.yaml's brain.mission_time_limit_s
TICK_CAP = 20000

# Part 1's lines.
G_BAR_CM = 1.0              # tests/footprint_sweep.py's
REAL_RUNS = 2
EXPOSED_RUNS = 10
# Part 2's lines and rules.
STOPPED_SHARE = 0.05        # 3.19's criterion 2: 95 % of turns with room complete
ONE_WAY_DEG = 30            # 3.19's criterion 3: tests/footprint_sweep.py's FREE_ANGLE_MIN_DEG
WINDOWS_S = (5.0, 10.0, 30.0, 60.0, math.inf)
SPREAD = (0.82, 0.90, 1.10, 1.18)       # D2's run-to-run spread, 10 to 18 %
OTHER_FLOOR = round(1.0 / SLIP, 3)      # hardwood's correction where nothing slips
SCALES = (1.0, SLIP) + SPREAD + (OTHER_FLOOR,)
NEVER_SEEN_WINDOWS_S = (60.0, math.inf)
SMALLER_BY_CM = (0.25, 0.5, 0.75, 1.0, 1.5, 2.0)
CELL_CM = rc.CELL_CM


def m_key(window, scale):
    return f"{rc.label('M', window)}_x{scale:g}"


M_KEYS = [m_key(w, e) for e in SCALES for w in WINDOWS_S]
N_KEYS = [rc.label("N", w) for w in NEVER_SEEN_WINDOWS_S]
RULES = M_KEYS + N_KEYS


# ---------------- the outline ----------------

def sides_of(poly):
    """A convex outline around the origin as (a, b, h): a point is inside when
    a * x + b * y < h on every side."""
    out = []
    for (x0, y0), (x1, y1) in zip(poly, poly[1:] + poly[:1]):
        d = math.hypot(x1 - x0, y1 - y0)
        a, b = (y1 - y0) / d, -(x1 - x0) / d
        if a * x0 + b * y0 < 0:
            a, b = -a, -b
        out.append((a, b, a * x0 + b * y0))
    return out


def smaller(poly, cm):
    """A convex outline moved in by `cm` on every side, corners in order."""
    sides, out = [(a, b, h - cm) for a, b, h in sides_of(poly)], []
    for (a, b, c), (d, e, f) in zip(sides[-1:] + sides[:-1], sides):
        det = a * e - b * d
        out.append(((c * e - b * f) / det, (a * f - c * d) / det))
    return tuple(out)


def cells(poly):
    return tuple((x / CELL_CM, y / CELL_CM) for x, y in poly)


CAD = cells(rc.CAD_OUTLINE_CM)
RADIUS = max(math.hypot(*p) for p in CAD)
# The part of it 134 degrees or more from the lidar's dead ahead.
_X, _Y = rc.LIDAR_X + 11.52 / math.tan(math.radians(rc.MAST_DEG)), 11.52
REAR = cells(((_X, _Y), *(p for p in rc.CAD_OUTLINE_CM if p[0] < _X), (_X, -_Y)))
RECTANGLE_REACH_CM = 0.7    # its corners are 0.69 cm outside the CAD's outline


def placed(poly, x, y, theta):
    c, s = math.cos(theta), math.sin(theta)
    return [(x + c * a - s * b, y + s * a + c * b) for a, b in poly]


def cad_gap_cm(world, x, y, theta, part=CAD):
    """The true gap of the CAD's plan view, or of a `part` of it, at a pose:
    `math.inf` past 45 cm. Nearest cells first, and none left out that could be
    nearer."""
    import tests.footprint_sweep as fs
    A, best = placed(part, x, y, theta), math.inf
    near = sorted((fs._point_square(x, y, B), B) for B in fs.occupied_near(world, x, y, 1.5))
    for d, B in near:
        if d - RADIUS >= best:
            break
        best = min(best, fs.gap(A, B))
    return best * CELL_CM


def nearest_point(world, pose):
    """The outline's point nearest something at `pose` (body frame, cm: ahead,
    left), and the solid's point (grid cells)."""
    import tests.footprint_sweep as fs
    x, y, th = pose
    c, s, best = math.cos(th), math.sin(th), (math.inf,)
    squares = fs.occupied_near(world, x, y, 1.5)
    for (a0, b0), (a1, b1) in zip(CAD, CAD[1:] + CAD[:1]):
        for k in range(61):
            a, b = a0 + (a1 - a0) * k / 60, b0 + (b1 - b0) * k / 60
            X, Y = x + a * c - b * s, y + a * s + b * c
            for q in squares:
                sx, sy = min(max(X, q[0][0]), q[2][0]), min(max(Y, q[0][1]), q[2][1])
                d = math.hypot(X - sx, Y - sy)
                if d < best[0] - 1e-9:
                    best = (d, a * CELL_CM, -b * CELL_CM, sx, sy)
    return best[1:3], best[3:5]


def first_touch_pose(world, before, turned_cw):
    """Where in the step from `before` to the pose now the outline first
    touched. The step's end is up to the skin deep in the solid, where a whole
    stretch of the outline touches and no one point is the corner's."""
    x0, y0, th0 = before
    dx, dy, lo, hi = world.x - x0, world.y - y0, 0.0, 1.0
    for _ in range(20):
        f = (lo + hi) / 2
        if cad_gap_cm(world, x0 + f * dx, y0 + f * dy, th0 + f * turned_cw) <= 0.0:
            hi = f
        else:
            lo = f
    return x0 + hi * dx, y0 + hi * dy, th0 + hi * turned_cw


def off_ahead_deg(point):
    """A body-frame point's bearing from the lidar: 0 ahead, right positive."""
    return -math.degrees(math.atan2(point[1], point[0] - rc.LIDAR_X))


def signed_gap_cm(world, x, y, theta):
    """The true gap, or how deep the outline is in something as a minus: a body
    in contact has a gap of 0 whichever way it turns."""
    import tests.footprint_sweep as fs
    gap = cad_gap_cm(world, x, y, theta)
    if gap > 0.0:
        return gap
    A = placed(CAD, x, y, theta)
    return -max(fs.penetration(A, B) for B in fs.occupied_near(world, x, y, 1.5)) * CELL_CM


def free_deg(world, pose, way, top=ONE_WAY_DEG):
    """Degrees the outline can turn (`way` 1 left, -1 right) before its gap goes
    under the smaller of what it is and the bar, as `fs.free_angle` counts it.
    From contact: before it goes deeper."""
    x, y, th = pose
    bar = min(signed_gap_cm(world, x, y, th), G_BAR_CM)
    for deg in range(1, top + 1):
        if signed_gap_cm(world, x, y, th - way * math.radians(deg)) < bar - 1e-9:
            return deg - 1
    return top


# ---------------- the car ----------------

class Car:
    """The body `sweep.py` drives (its `car` option)."""

    def __init__(self, slip):
        from sim.grid_world import OUTLINE_SKIN_CM
        self.slip = slip
        # The skin the simulator's own outline has: without one a turn stops
        # exactly at the wall and no contact ever reads as one.
        self.poly = cells(smaller(rc.CAD_OUTLINE_CM, OUTLINE_SKIN_CM))
        self.sides = sides_of(self.poly)

    def overlaps(self, grid, x, y, solid=None, walls=True):
        """`GridWorld.footprint_overlaps()` for the CAD's plan view."""
        from sim import renderer
        solid = grid.solid_cells if solid is None else solid
        if getattr(solid, "discs", None):
            raise ValueError("no moving people in this sweep")
        c, s = math.cos(grid.theta), math.sin(grid.theta)
        body = placed(self.poly, x, y, grid.theta)
        xs, ys = [p[0] for p in body], [p[1] for p in body]
        x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
        for cy in range(math.floor(y0), math.floor(y1) + 1):
            for cx in range(math.floor(x0), math.floor(x1) + 1):
                if (cx, cy) not in solid and not (
                        walls and renderer._cell_at(grid.layout, cx, cy) == "#"):
                    continue
                if x1 <= cx or x0 >= cx + 1 or y1 <= cy or y0 >= cy + 1:
                    continue
                corners = [(px - x, py - y) for px in (cx, cx + 1) for py in (cy, cy + 1)]
                own = [(c * px + s * py, -s * px + c * py) for px, py in corners]
                if not any(min(a * px + b * py for px, py in own) >= h for a, b, h in self.sides):
                    return True
        return False

    def world(self, grid):
        turn, slip = grid.rotate, self.slip
        grid.footprint_overlaps = lambda x, y, solid=None, walls=True: self.overlaps(
            grid, x, y, solid, walls)
        # The body turns 1/slip of what its wheels do, and the wheels count what
        # they did: a turn a wall cuts short stops them too, as the simulator has it.
        grid.rotate = lambda d, solid=None: turn(d / slip, solid=solid) * slip

    def body(self, base):
        from sim.mock_robot import TRACK_WIDTH_M, WHEEL_RADIUS_M

        class Turning(base):
            def verb_plan(self, action, **kw):
                plan = super().verb_plan(action, **kw)
                if plan is not None and plan["kind"] == "turn":
                    w = VERB_RAD_S * TRACK_WIDTH_M / 2.0 / WHEEL_RADIUS_M
                    plan = {**plan, "left_rad_s": math.copysign(w, plan["left_rad_s"]),
                            "right_rad_s": math.copysign(w, plan["right_rad_s"])}
                return plan

            def get_odometry(self):
                # As robot/hardware_robot.py's: the heading is the wheels'.
                w = self.get_wheel_state()
                ccw = ((w["right"]["position_rad"] - w["left"]["position_rad"])
                       * w["wheel_radius_m"] / w["track_width_m"])
                return {**super().get_odometry(),
                        "heading_deg": round(-math.degrees(ccw) % 360.0, 3) % 360.0}

        return Turning

    @staticmethod
    def gap_cm(grid):
        return cad_gap_cm(grid, grid.x, grid.y, grid.theta)


# ---------------- the starts ----------------

def used_cells():
    """Every start cell A, B, C and E ran from: the recorded rows, and the seed
    E drew from."""
    import sweep
    used = {tuple(s[:2]) for s in sweep.starts(sweep.RUNS)}
    for name in ("today", "B2-376b", "C-376b", "today-376b"):
        rows = json.loads((HERE / f"{name}.json").read_text())["rows"]
        used |= {tuple(r["start"][:2]) for r in rows}
    return used


def fresh_starts(n=RUNS):
    """`sweep.py`'s draw under another seed, less every cell used before. The
    targets go in turn, as there."""
    import sweep
    from sim.maps import build_world
    used = used_cells()
    drawn = [s for s in sweep.starts(n + len(used), seed=START_SEED) if s[:2] not in used][:n]
    targets = sorted(set(build_world(sweep.HOUSE).objects.values()))
    return [(x, y, h, targets[i % len(targets)]) for i, (x, y, h, _) in enumerate(drawn)]


# ---------------- beside the run ----------------

class Memory(rc.Memory):
    """`rear_corners.py`'s, with a heading frame per scale in `SCALES`."""

    def __init__(self):
        super().__init__()
        self.scales = SCALES
        self.stores = [rc.Returns() for _ in SCALES]

    def says(self, omega, now):
        """The rules that would stop a turn at `omega`."""
        out, d = set(), rc.look_ahead(omega)
        for e, store, (x, y, h) in zip(self.scales, self.stores, self.poses):
            i = store.near(x, y, rc.NEAR_LIDAR_CM)
            dx, dy = store.x[i] - x, store.y[i] - y
            c, s = math.cos(h), math.sin(h)
            bx, by = c * dx + s * dy, -s * dx + c * dy
            bad = (np.abs(np.degrees(np.arctan2(by, bx - rc.LIDAR_X))) >= rc.MAST_DEG) \
                & rc.closes(bx, by, d)
            if bad.any():
                age = now - store.t[i][bad].max()
                out |= {m_key(w, e) for w in WINDOWS_S if age <= w}
        unseen = self.unseen(omega, now)
        return out | {k for k in N_KEYS if unseen[k]}


class Observer(rc.Observer):
    """`rear_corners.py`'s observer for a body that slips and is not a
    rectangle. It only looks."""

    new_memory = Memory

    def __init__(self, slip):
        super().__init__()
        self.slip, self.needed = slip, 0
        self.rect_touching, self.rect_starts = False, 0
        self.touching, self.rear_touching, self.rear_in_contact = False, False, 0

    def _guard(self, omega, scan):
        return type(self.server).pivot_scale(self.server, omega, scan)[0]

    def _asked_left(self, mover):
        """Degrees the BODY still had to go. A verb and Spin are asked of the
        wheels; nav2's follow is asked of the true heading."""
        if rc.is_verb(mover):
            return max(0.0, self.verb_angle / self.slip - self.verb_done)
        left = super()._asked_left(mover)
        return left / self.slip if mover == "spin" else left

    def stepped(self, before, t0, gap, first_touch):
        g = self.grid
        turned_cw = (g.theta - before[2] + math.pi) % (2 * math.pi) - math.pi
        w = self.robot.get_wheel_state()
        left, right = (w[k]["velocity_rad_s"] * w["wheel_radius_m"] for k in ("left", "right"))
        v, yaw = (left + right) / 2.0, (right - left) / w["track_width_m"]
        told_to_turn = abs(yaw) > 1e-9
        vet, self.vet = (self.vet if told_to_turn else None), None
        turn = bare = None
        if told_to_turn:
            omega = vet[0] if vet is not None else yaw
            if vet is not None and "ranges_bare_m" in vet[2]:
                bare = self._guard(omega, {**vet[2], "ranges_m": vet[2]["ranges_bare_m"]})
                self.needed += bare < vet[1] - 1e-9
            turn = self._turning(before, t0, turned_cw, omega, gap, vet)
        # Reported: what the simulator's own rectangle would have touched here.
        rect = gap <= RECTANGLE_REACH_CM and rc.gap_cm(g, g.x, g.y, g.theta) <= 0.0
        self.rect_starts += rect and not self.rect_touching and told_to_turn
        self.rect_touching = rect
        # Reported: a rear corner that lands while the body already touches
        # elsewhere starts no contact of its own.
        rear = gap <= 0.0 and cad_gap_cm(g, g.x, g.y, g.theta, REAR) <= 0.0
        self.rear_in_contact += rear and not self.rear_touching and self.touching and told_to_turn
        self.touching, self.rear_touching = gap <= 0.0, rear
        if first_touch:
            self._touched(before, t0, turned_cw, v, yaw, vet, bare, turn)
        self.verb_done += abs(math.degrees(turned_cw))
        self._look()

    def _turning(self, before, t0, turned_cw, omega, gap, vet):
        mover, sign, g = self._mover(), math.copysign(1.0, omega), self.grid
        said, t = self.memory.says(omega, t0), self.turn
        stuck = frozenset()
        if (t is None or t["mover"] != mover or t["sign"] != sign
                or t0 - t["t"] > rc.TURN_GAP_S):
            t = self.turn = {"mover": mover, "sign": sign, "t0": t0, "from": before,
                             "gap0": cad_gap_cm(g, *before), "deg": 0.0, "n": 0, "rules": {},
                             "contact": False, "rear": False, "rear_under": False,
                             "least": math.inf}
            t["last"] = t["gap0"]
            self.turns.append(t)
            stuck = self._stuck(said, omega, t0, before, vet)
        bar = min(t["gap0"], G_BAR_CM) - 1e-6
        for k in said - t["rules"].keys():
            # Asked before the step it would have stopped, so on the gaps so far.
            t["rules"][k] = {"first": t["n"] == 0, "at_deg": t["deg"],
                             "clear": min(t["least"], t["gap0"]) >= bar and not t["rear"],
                             "opening": gap > t["last"] + 1e-6, "stuck": k in stuck}
        t["least"] = min(t["least"], gap)
        if gap < bar and not t["rear_under"]:
            t["rear_under"] = cad_gap_cm(g, g.x, g.y, g.theta, REAR) < bar
        t["n"], t["last"] = t["n"] + 1, gap
        t["deg"] += abs(math.degrees(turned_cw))
        t["t"] = g.sim_time
        return t

    def _stuck(self, said, omega, now, pose, vet):
        """The rules that leave this body no way to turn where the truth has
        one: the other way refused too, by the rule or by the guard."""
        if not said:
            return frozenset()
        scan = vet[2] if vet is not None else self.server._scan()
        both = said if self._guard(-omega, scan) <= 0.0 else said & self.memory.says(-omega, now)
        if both and max(free_deg(self.grid, pose, w) for w in (1, -1)) < ONE_WAY_DEG:
            return frozenset()
        return frozenset(both)

    def _touched(self, before, t0, turned_cw, v, yaw, vet, bare, t):
        g = self.grid
        body, wall = nearest_point(g, first_touch_pose(g, before, turned_cw))
        bearing, th = off_ahead_deg(body), before[2]
        store = self.memory.stores[0]
        i = store.near(wall[0] * CELL_CM, -wall[1] * CELL_CM, rc.SEEN_NEAR_CM)
        seen_t = float(store.t[i].max()) if len(i) else None
        dt = max(g.sim_time - t0, 1e-9)
        step = v * dt / (CELL_CM / 100.0)
        row = {"t": round(g.sim_time, 1), "mover": self._mover(), "turning": t is not None,
               "wheels_deg_s": round(math.degrees(yaw), 1),
               "body_deg_s": round(-math.degrees(turned_cw) / dt, 1),
               "bearing_deg": round(bearing, 1),
               "ahead_cm": round(body[0], 1), "left_cm": round(body[1], 1),
               "vetted": vet is not None,
               "seen_age_s": None if seen_t is None else round(t0 - seen_t, 2),
               "touches_without_the_turn": cad_gap_cm(
                   g, before[0] + step * math.cos(th), before[1] + step * math.sin(th), th) <= 0.0}
        if vet is not None:
            row["granted"] = round(vet[1], 3)
            row["granted_with_no_mast"] = round(vet[1] if bare is None else bare, 3)
        row["rear"] = (row["turning"] and not row["touches_without_the_turn"]
                       and abs(bearing) >= rc.MAST_DEG)
        if t is not None:
            t["contact"], t["rear"] = True, t["rear"] or row["rear"]
            row.update(turned_deg=round(t["deg"], 1), gap_at_turn_start_cm=round(min(t["gap0"], 99.0), 1),
                       **self._other_outlines(before, turned_cw, t))
        row["cause"] = rc.cause(row)
        self.starts.append(row)

    def _other_outlines(self, before, turned_cw, t):
        """The rest of this turn on ground truth, from where the step's travel
        left the body: as it is (a stop rule), and, reported only, with another
        outline or another center."""
        g, way, done = self.grid, -t["sign"], abs(turned_cw)
        pose = (g.x, g.y, before[2])
        turn = max(math.radians(self._asked_left(t["mover"])), done)

        def touches(poly, ahead_cm=0.0):
            # The step itself first, to its own end: the longer sweep's samples
            # may pass over a touch that shallow.
            return any(rc.sweep_touches(g, pose, way * a, poly, ahead_cm) for a in (done, turn))
        return {"asked_left_deg": round(math.degrees(turn), 1),
                "touches_itself": touches(CAD),
                "touches_smaller_by_cm": max([cm for cm in SMALLER_BY_CM if touches(
                    cells(smaller(rc.CAD_OUTLINE_CM, cm)))], default=0.0),
                "touches_pivot_2cm_ahead": touches(CAD, 2.0),
                "touches_pivot_2cm_behind": touches(CAD, -2.0)}

    def result(self):
        return {"starts": self.starts, "needed_vets": self.needed,
                "rectangle_starts": self.rect_starts,
                "rear_touches_in_contact": self.rear_in_contact,
                "turns": [self._closed(t) for t in self.turns]}

    def _closed(self, t):
        near = t["least"] < min(t["gap0"], G_BAR_CM) - 1e-6
        return {"mover": t["mover"], "contact": t["contact"], "rear_contact": t["rear"],
                "under_bar": near, "began_in_contact": t["gap0"] <= 0.0,
                "rear_under_bar": t["rear_under"], "deg": round(t["deg"], 2),
                "s": round(t["t"] - t["t0"], 3), "gap0_cm": round(min(t["gap0"], 99.0), 2),
                "least_cm": round(min(t["least"], 99.0), 2),
                "rules": {k: {**r, "lost_deg": round(t["deg"] - r["at_deg"], 2)}
                          for k, r in t["rules"].items()}}


def run_case(case):
    import sweep
    seed, start, arm, limit_s = case
    a, began = ARMS[arm], time.monotonic()
    obs = Observer(a["slip"])
    row = sweep.run_one((seed, start, {"mast": a["mast"], "clock": "sim", "car": Car(a["slip"]),
                                       "limit_s": limit_s, "tick_cap": TICK_CAP}), observer=obs)
    keep = ("seed", "start", "outcome", "sim_s", "ticks", "capped", "metres", "min_gap_cm",
            "track_drops", "contact_steps", "contact_starts")
    goals = [g for g in row["goals"] if g["end"] is not None]
    return {**{k: row[k] for k in keep}, "wall_s": round(time.monotonic() - began, 1),
            "goals": len(goals),
            "goals_reached": sum(g["end"] == "succeeded" for g in goals), **obs.result()}


# ---------------- part 1: the lines ----------------

def rear_run(r):
    return any(s["rear"] for s in r["starts"])


def verdict_of(rows):
    """One mast arm by its lines."""
    contact = sum(rear_run(r) for r in rows)
    under = sum(any(t["rear_under_bar"] for t in r["turns"]) for r in rows)
    exposed = sum(r["needed_vets"] > 0 for r in rows)
    said = ("real" if contact >= REAL_RUNS
            else "not shown" if contact == 0 and under == 0 and exposed >= EXPOSED_RUNS
            else "undecided")
    return {"runs": len(rows), "runs_with_a_rear_contact": contact,
            "runs_with_a_rear_corner_under_the_bar": under, "runs_that_needed_the_guard": exposed,
            "verdict": said}


def overall(slip, grip):
    """The slipping body is the recorded one, so it alone can say "real"."""
    if slip == "real":
        return "real"
    return "not shown" if slip == grip == "not shown" else "undecided"


def stops(arms):
    """What stops the step before any verdict: a list of reasons, empty when
    the arms may be judged."""
    out, fresh = [], [list(s[:3]) for s in fresh_starts()]
    used = used_cells()
    for a, rows in arms.items():
        if [r["seed"] for r in rows] != list(range(RUNS)) or [r["start"] for r in rows] != fresh:
            out.append(f"{a}: not the {RUNS} fresh starts in order")
        if any(tuple(r["start"][:2]) in used for r in rows):
            out.append(f"{a}: a start used before")
        n = sum(r["capped"] for r in rows)
        if n:
            out.append(f"{a}: {n} runs hit the tick cap")
        n = sum(v for r in rows for k, v in r["track_drops"].items() if "unwatched" in k)
        if n:
            out.append(f"{a}: {n} track drops for a gap in the samples")
        n = sum(s["turning"] and not s["vetted"] for r in rows for s in r["starts"])
        if n:
            out.append(f"{a}: {n} contacts the server did not vet")
        n = sum(not s.get("touches_itself", True) for r in rows for s in r["starts"] if s["rear"])
        if n:
            out.append(f"{a}: {n} contacts the ground-truth sweep does not repeat")
        n = sum(r["contact_starts"] for r in rows)
        if ARMS[a]["mast"] is None and n:
            out.append(f"{a}: {n} starts of contact with no mast")
    return out


def summary(rows):
    from rear_report import counts, spread
    starts = [s for r in rows for s in r["starts"]]
    turns = [t for r in rows for t in r["turns"]]
    rear = [s for s in starts if s["rear"]]

    def left(ok):
        return [sum(bool(ok(s)) for s in rear),
                sum(any(s["rear"] and ok(s) for s in r["starts"]) for r in rows)]
    return {"starts_of_contact": len(starts), "rear_starts": len(rear),
            "runs_with_any_contact": sum(bool(r["starts"]) for r in rows),
            "rear_starts_per_run": [sum(s["rear"] for s in r["starts"]) for r in rows],
            "rear_runs_in_the_first_300_s": sum(any(s["rear"] and s["t"] <= 300.0
                                                    for s in r["starts"]) for r in rows),
            "contact_steps": sum(r["contact_steps"] for r in rows),
            "rear_by_mover": counts(s["mover"] for s in rear),
            "rear_bearing_deg": spread([abs(s["bearing_deg"]) for s in rear]),
            "rear_seen_age_s": spread([s["seen_age_s"] for s in rear]),
            "rear_body_deg_s": spread([abs(s["body_deg_s"]) for s in rear]),
            "other_contacts_by_mover": counts(s["mover"] for s in starts if not s["rear"]),
            "rear_touches_while_already_in_contact_and_runs": [
                sum(r["rear_touches_in_contact"] for r in rows),
                sum(r["rear_touches_in_contact"] > 0 for r in rows)],
            "rectangle_starts_and_runs": [sum(r["rectangle_starts"] for r in rows),
                                          sum(r["rectangle_starts"] > 0 for r in rows)],
            "least_gap_cm": min((r["min_gap_cm"] for r in rows if r["min_gap_cm"] is not None),
                                default=None),
            "still_touch_starts_and_runs": {
                **{f"{m} cm smaller": left(lambda s, m=m: s["touches_smaller_by_cm"] >= m)
                   for m in SMALLER_BY_CM},
                "center 2 cm ahead": left(lambda s: s["touches_pivot_2cm_ahead"]),
                "center 2 cm behind": left(lambda s: s["touches_pivot_2cm_behind"])},
            "exposure": {"turns": len(turns), "turns_of_5_deg": sum(t["deg"] >= 5 for t in turns),
                         "turns_begun_in_contact": sum(t["began_in_contact"] for t in turns),
                         "degrees": round(sum(t["deg"] for t in turns)),
                         "seconds_turning": round(sum(t["s"] for t in turns)),
                         "simulated_s": round(sum(r["sim_s"] for r in rows)),
                         "needed_vets": sum(r["needed_vets"] for r in rows)},
            "metres": round(sum(r["metres"] for r in rows), 1),
            "goals": sum(r["goals"] for r in rows),
            "goals_reached": sum(r["goals_reached"] for r in rows),
            "track_drops": counts(k for r in rows for k, n in r["track_drops"].items()
                                  for _ in range(n)),
            "outcomes": counts(r["outcome"] for r in rows)}


def judge(arms):
    why = stops(arms)
    out = {"section": "3.376.F",
           "what": "simulator, 40 explore finds on complex_house per arm, today's code, the "
                   "CAD's outline, the recorded mast bins and the Rover's turn rate",
           "stops": why, "arms": {a: summary(rows) for a, rows in arms.items()}}
    if why:
        return {**out, "verdict": "stopped"}
    lines = {a: verdict_of(arms[a]) for a in JUDGED}
    return {**out, "lines": lines,
            "verdict": overall(lines["slip"]["verdict"], lines["grip"]["verdict"])}


# ---------------- part 2: the rules ----------------

def rule_row(key, rows):
    """One rule in one arm, by part 2's three lines."""
    turns = [t for r in rows for t in r["turns"]]
    # A turn that began in contact is counted apart, as E has it: it had no bar to keep.
    room = [t for t in turns if not t["contact"] and not t["under_bar"] and t["deg"] >= 5.0
            and not t["began_in_contact"]]
    left = [sum(t["rear_contact"] and not t["rules"].get(key, {}).get("clear", False)
                for t in r["turns"]) for r in rows]
    hit = [t["rules"][key] for t in room if key in t["rules"]]
    share = len(hit) / len(room) if room else 0.0
    stuck = sum(t["rules"].get(key, {}).get("stuck", False) for t in turns)
    return {"contact_turns": sum(t["rear_contact"] for t in turns), "contact_turns_left": sum(left),
            "runs_left_with_a_contact": sum(n > 0 for n in left),
            "turns_with_room": len(room), "stopped": len(hit), "stopped_share": round(share, 4),
            "refused_at_once": sum(h["first"] for h in hit),
            "was_opening": sum(h["opening"] for h in hit),
            "degrees_lost_share": round(sum(h["lost_deg"] for h in hit)
                                        / max(1e-9, sum(t["deg"] for t in room)), 4),
            "left_no_way_to_turn": stuck,
            "passes": not sum(left) and share <= STOPPED_SHARE and not stuck}


SOURCES = ("wheels", "wheels corrected", "true heading")     # the least to build first


def scales_of(source, arm):
    """The heading scales a source must pass at in an arm."""
    return {"wheels": (ARMS[arm]["slip"],), "wheels corrected": SPREAD,
            "true heading": (1.0,)}[source]


def pick(table, real):
    """The first source, then its shortest window, that passes in every arm that
    is real. None when nothing does."""
    for source in SOURCES:
        for w in WINDOWS_S:
            if all(table[a][m_key(w, e)]["passes"] for a in real for e in scales_of(source, a)):
                return {"heading": source, "window_s": None if math.isinf(w) else w}
    return None


def part_2(arms, part_1):
    if part_1["verdict"] != "real":
        raise SystemExit(f"part 2 is judged only when part 1 is real, not {part_1['verdict']!r}")
    real = [a for a in JUDGED if part_1["lines"][a]["verdict"] == "real"]
    table = {a: {k: rule_row(k, arms[a]) for k in RULES} for a in JUDGED}
    from rear_report import counts
    starts = {a: [s for r in arms[a] for s in r["starts"]] for a in JUDGED}
    return {"judged_in": real,
            "causes": {a: counts(s["cause"] for s in ss if s["rear"]) for a, ss in starts.items()},
            "causes_of_the_other_contacts": {a: counts(s["cause"] for s in ss if not s["rear"])
                                             for a, ss in starts.items()},
            "rules": table, "pick": pick(table, real)}


def stuck_from(rows, key):
    """Added after part 2 was read: the gap the turns a rule left with no way
    out began at. No rule steered these runs, so a rule that would have stopped
    the body sooner is also asked where it would never have let the body go."""
    gaps = [t["gap0_cm"] for r in rows for t in r["turns"] if t["rules"].get(key, {}).get("stuck")]
    return {"turns": len(gaps), "began_in_contact": sum(g <= 0.0 for g in gaps),
            "began_under_the_bar": sum(0.0 < g < G_BAR_CM for g in gaps),
            "began_at_the_bar_or_more": sum(g >= G_BAR_CM for g in gaps)}


def code_mark():
    """Everything a run is made of, so that an arm goes on only from rows of its
    own and the arms are compared only on one body of code."""
    import sweep
    files = [p for d in ("robot", "brain", "control", "sim", "world", "config")
             for p in (ROOT / d).rglob("*") if p.suffix in (".py", ".yaml", ".json")]
    files += [*(ROOT / "tests").glob("*_sweep.py"), *(ROOT / "bodies").rglob("*.yaml"), sweep.SELFHITS]
    files += [HERE / f for f in ("sweep.py", "rear_corners.py", "rear_again.py")]
    mark = hashlib.sha256()
    for p in sorted(files):
        mark.update(str(p.relative_to(ROOT)).encode() + p.read_bytes())
    return mark.hexdigest()[:12]


def run_arm(arm, folder, workers=1, cases=None, run=run_case):
    """One arm, each row on disk as it finishes. Rows another copy of the
    harness left there are refused, never mixed in."""
    import sweep
    from multiprocessing import get_context
    if arm not in ARMS:
        raise SystemExit(f"no arm {arm!r}: {', '.join(ARMS)}")
    cases = [(i, s, arm, LIMIT_S) for i, s in enumerate(fresh_starts())] if cases is None else cases
    folder.mkdir(parents=True, exist_ok=True)
    log, mark, rows = folder / f"{arm}.rows.jsonl", code_mark(), {}
    for line in log.read_text().splitlines() if log.exists() else ():
        try:
            rec = json.loads(line)
        except ValueError:          # a run stopped while its row was written
            continue
        if rec["code"] != mark:
            raise SystemExit(f"{log} holds rows of another harness: move it away first")
        rows[rec["row"]["seed"]] = rec["row"]
    todo = [c for c in cases if c[0] not in rows]
    with log.open("a") as f, get_context("fork").Pool(
            workers, initializer=sweep._quiet) as pool:
        f.write("\n")               # off a line cut short
        for row in pool.imap_unordered(run, todo, chunksize=1):
            f.write(json.dumps({"code": mark, "row": row}) + "\n")
            f.flush()
            rows[row["seed"]] = row
            print(arm, "seed", row["seed"], "wall_s", row.get("wall_s"), flush=True)
    done = [rows[c[0]] for c in cases]
    (folder / f"{arm}.json").write_text(json.dumps({"arm": arm, "code": mark, "rows": done}))
    print(arm, "runs", len(done), flush=True)


def read_arms(folder, names):
    recs = {a: json.loads((folder / f"{a}.json").read_text()) for a in names}
    if len({r["code"] for r in recs.values()}) > 1:
        raise SystemExit("the arms ran on different copies of the harness")
    return {a: r["rows"] for a, r in recs.items()}


def main(argv):
    if len(argv) < 4 or argv[1] not in ("run", "check", "judge", "part2", "after"):
        raise SystemExit(__doc__)
    if argv[1] == "run":
        run_arm(argv[2], Path(argv[3]), int(argv[4]) if len(argv) > 4 else 1)
        return
    if argv[1] == "check":
        print(json.dumps(stops(read_arms(Path(argv[2]), argv[3:])), indent=1))
        return
    arms = read_arms(Path(argv[2]), ARMS)
    out = Path(argv[3])
    if argv[1] == "judge":
        part_1 = judge(arms)
        out.write_text(json.dumps({"part_1": part_1}, indent=1) + "\n")
        print(json.dumps({k: part_1.get(k) for k in ("stops", "lines", "verdict")}, indent=1))
    else:
        rec = json.loads(out.read_text())
        if argv[1] == "after" and "part_2" not in rec:
            raise SystemExit("part 2 first")
        if json.loads(json.dumps(judge(arms))) != rec["part_1"]:
            raise SystemExit(f"{out} was judged on other rows than {argv[2]}'s")
        if argv[1] == "after":
            rec["added_after_part_2_was_read"] = {"stuck_turns_began_at": {
                k: {a: stuck_from(rows, k) for a, rows in arms.items()}
                for k in (m_key(w, 1.0) for w in WINDOWS_S)}}
        else:
            rec["part_2"] = part_2(arms, rec["part_1"])
        out.write_text(json.dumps(rec, indent=1) + "\n")
        print(json.dumps(rec["part_2"]["pick"]))


if __name__ == "__main__":
    main(sys.argv)
