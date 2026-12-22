# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/reverse-refused-376/rear_corners.py -- 3.376.E: why a rear corner
touches a wall in a turn, and what the pivot guard could use instead
(`docs/plans/ros-alignment/3.376-reverse-refused.md`, "Step E").

    python evaluations/reverse-refused-376/rear_corners.py run <arm> <rows.json> [runs] [workers]
    python evaluations/reverse-refused-376/rear_corners.py report <dir> <out.json>

`run` drives `sweep.py`'s explore finds, today's code, with an observer beside
each one. Arms (part 1): `today` (the whole mast arc hidden, simulated time),
`recorded` (only the bins all 40 recorded scans hit), `nomast`, `wall` (the
wall clock). `report` reads the four files `<dir>/<arm>.json`.

The observer only looks. It logs every turn the body makes and every start of
contact, on ground truth (`tests/footprint_sweep.py`), and works out beside the
run what each candidate rule would have said at each vet:

* M: lidar returns seen earlier, kept in the body's odometry frame, join the
  live scan behind the mast, under the pivot guard's own rule. At several
  windows, and at 60 s with the odometry's turns scaled (a wrong heading).
* N: the spot a rear corner would reach was never seen clear, nor covered by
  the body, inside the window.

The geometry of both is written out here and imports nothing from
`robot/safety.py` but the guard's three numbers. The section file defines every
term used below.
"""

import contextlib
import json
import math
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT), str(HERE)]

ARMS = {"today": {"mast": "full", "clock": "sim"},
        "recorded": {"mast": "recorded", "clock": "sim"},
        "nomast": {"mast": None, "clock": "sim"},
        "wall": {"mast": "full", "clock": "wall"}}
WINDOWS_S = (10.0, 30.0, 60.0, 120.0, math.inf)
HEADING_SCALES = (0.82, 0.90, 1.10, 1.18, 2.24)
SCALE_WINDOW_S = 60.0
NEVER_SEEN_WINDOWS_S = (60.0, 120.0, math.inf)
SEEN_NEAR_CM = 2.0          # a return this near the touched point saw that wall
TURN_GAP_S = 0.1            # a turn with a longer pause is two turns
COST_TURN_DEG = 5.0         # the costs count contact-free turns this long
SCAN_EVERY_S = 0.1          # the D500's revolution: the memory's rate
CLEAR_PAST_CM = 1.0         # a beam saw a spot clear when it went this much past it
RIGHT_GAP_CM = 1.0          # tests/footprint_sweep.py's G_BAR_CM
NEAR_LIDAR_CM = 40.0        # remembered returns farther than this cannot matter
CELL_CM = 30.0
HL, HW, LIDAR_X = 12.65, 11.55, 4.0     # cm: checked against bodies/rover/body.yaml by the tests
MAST_DEG = 134.0
CAPS_DEG = (15, 30, 45, 90)
SLOW_RAD_S = 0.3
IN_PLACE_DEG = 30.0         # `sweep.py`'s follow turns in place above this error
# Added after part 1's outline test fired. The Rover's plan view in its CAD
# (`evaluations/rover-cad-sim/`: the convex hull of every mesh, wheels
# included), cm about the middle of the axles. Its corners are the outer
# wheels', 16.59 cm out; the 253 x 231 mm rectangle's are 17.13.
CAD_OUTLINE_CM = ((12.55, 10.85), (10.78, 11.52), (-10.70, 11.52), (-12.55, 10.85),
                  (-12.55, -10.85), (-10.70, -11.52), (10.78, -11.52), (12.55, -10.85))
SMALLER_BY_CM = (0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 2.0, 3.0)


def label(prefix, w):
    return f"{prefix}_ever" if math.isinf(w) else f"{prefix}_{w:g}s"


M_KEYS = [label("M", w) for w in WINDOWS_S]
SCALE_KEYS = [f"M_60s_heading_x{e:g}" for e in HEADING_SCALES]
N_KEYS = [label("N", w) for w in NEVER_SEEN_WINDOWS_S]
MN_KEYS = [label("M+N", w) for w in NEVER_SEEN_WINDOWS_S]
RULES = M_KEYS + SCALE_KEYS + N_KEYS + MN_KEYS


class Returns:
    """Lidar returns in one odometry frame, the newest per 1 cm cell."""

    def __init__(self):
        self.index, self.n = {}, 0
        self.x, self.y, self.t = (np.empty(4096) for _ in range(3))

    def add(self, xs, ys, t):
        for x, y in zip(xs.tolist(), ys.tolist()):
            key = (math.floor(x), math.floor(y))
            i = self.index.get(key)
            if i is None:
                if self.n == len(self.x):
                    self.x, self.y, self.t = (np.concatenate([a, np.empty(len(a))])
                                              for a in (self.x, self.y, self.t))
                i = self.index[key] = self.n
                self.n += 1
            self.x[i], self.y[i], self.t[i] = x, y, t

    def near(self, x, y, reach):
        """Indices of the returns within `reach` cm of (x, y)."""
        dx, dy = self.x[:self.n] - x, self.y[:self.n] - y
        return np.flatnonzero(dx * dx + dy * dy <= reach * reach)


def is_verb(mover):
    """A turn the server's own verbs make, a line-up's included."""
    return mover.startswith("verb") or mover == "line-up"


def outline_dist(x, y):
    return np.hypot(np.maximum(np.abs(x) - HL, 0.0), np.maximum(np.abs(y) - HW, 0.0))


def closes(x, y, turn_ccw):
    """The pivot guard's rule on body-frame points (x ahead, y left, cm): after
    the turn, under the margin and nearer than now."""
    from robot.safety import PIVOT_MARGIN_CM
    c, s = math.cos(-turn_ccw), math.sin(-turn_ccw)
    after = outline_dist(c * x - s * y, s * x + c * y)
    return (after < PIVOT_MARGIN_CM) & (after < outline_dist(x, y) - 1e-6)


def look_ahead(omega):
    """The turn the guard looks ahead for at `omega` rad/s (CCW positive)."""
    from robot.safety import PIVOT_LOOKAHEAD_S, PIVOT_MIN_LOOKAHEAD_DEG
    d = omega * PIVOT_LOOKAHEAD_S
    return math.copysign(max(abs(d), math.radians(PIVOT_MIN_LOOKAHEAD_DEG)), d)


class Memory:
    """What the lidar and the body itself have seen, in cm. The true frame is
    x right, y UP (the grid's y is down), heading CCW positive, so the body
    frame is REP-103's; `poses` also holds frames whose turns are scaled."""

    def __init__(self):
        from sweep import mast_bins
        self.mast = np.zeros(360, dtype=bool)
        for b in mast_bins("full"):
            self.mast[(b + 180) % 360] = True
        self.scales = (1.0,) + HEADING_SCALES
        self.stores = [Returns() for _ in self.scales]
        self.poses = None               # one (x, y, heading) per scale
        self.true = None
        self.last_scan_t = -math.inf
        self.hist_n = 0
        self.hist_pose = np.empty((1024, 3))
        self.hist_t = np.empty(1024)
        self.hist_range = np.empty((1024, 360))

    def move(self, true):
        if self.true is None:
            self.poses = [list(true) for _ in self.scales]
        else:
            x0, y0, h0 = self.true
            dx, dy = true[0] - x0, true[1] - y0
            dh = (true[2] - h0 + math.pi) % (2 * math.pi) - math.pi
            for p, e in zip(self.poses, self.scales):
                r = p[2] - h0           # the frame's own rotation so far
                c, s = math.cos(r), math.sin(r)
                p[0] += c * dx - s * dy
                p[1] += s * dx + c * dy
                p[2] += e * dh
        self.true = true

    def scan(self, scan, reach_cm, t):
        """One scan at the pose now: returns outside the mast into every frame,
        and how far each beam saw clear."""
        self.last_scan_t = t
        r = np.array([math.nan if v is None else v * 100.0 for v in scan["ranges_m"]])
        deg = scan["angle_min_deg"] + np.arange(360) * scan["angle_increment_deg"]
        a = np.radians(-deg)                    # scan right positive, body left positive
        hit = ~np.isnan(r) & ~self.mast
        bx, by = LIDAR_X + r[hit] * np.cos(a[hit]), r[hit] * np.sin(a[hit])
        for store, (x, y, h) in zip(self.stores, self.poses):
            c, s = math.cos(h), math.sin(h)
            store.add(x + c * bx - s * by, y + s * bx + c * by, t)
        clear = np.where(np.isnan(r), reach_cm, r)
        clear[self.mast] = 0.0
        if self.hist_n and np.allclose(self.hist_pose[self.hist_n - 1], self.true, atol=1e-9):
            self.hist_t[self.hist_n - 1] = t    # it stood still: the same look, renewed
            return
        if self.hist_n == len(self.hist_t):
            self.hist_pose = np.concatenate([self.hist_pose, np.empty_like(self.hist_pose)])
            self.hist_t = np.concatenate([self.hist_t, np.empty_like(self.hist_t)])
            self.hist_range = np.concatenate([self.hist_range, np.empty_like(self.hist_range)])
        n = self.hist_n
        self.hist_pose[n], self.hist_t[n], self.hist_range[n] = self.true, t, clear
        self.hist_n += 1

    def blocks(self, omega, now):
        """Rule M's answer for a turn at `omega`, per key."""
        out = {}
        d = look_ahead(omega)
        for k, (store, (x, y, h)) in enumerate(zip(self.stores, self.poses)):
            i = store.near(x, y, NEAR_LIDAR_CM)
            dx, dy = store.x[i] - x, store.y[i] - y
            c, s = math.cos(h), math.sin(h)
            bx, by = c * dx + s * dy, -s * dx + c * dy
            behind = np.abs(np.degrees(np.arctan2(by, bx - LIDAR_X))) >= MAST_DEG
            bad = behind & closes(bx, by, d)
            newest = store.t[i][bad].max() if bad.any() else -math.inf
            if k == 0:
                for w, key in zip(WINDOWS_S, M_KEYS):
                    out[key] = bool(newest >= now - w) and math.isfinite(newest)
            else:
                out[SCALE_KEYS[k - 1]] = bool(newest >= now - SCALE_WINDOW_S)
        return out

    def unseen(self, omega, now):
        """Rule N's answer: does either rear corner reach, in the look-ahead, a
        spot (1.3 cm further out) nothing has seen clear in the window?"""
        from robot.safety import PIVOT_MARGIN_CM
        d, (x, y, h) = look_ahead(omega), self.true
        n = self.hist_n
        P, T, R = self.hist_pose[:n], self.hist_t[:n], self.hist_range[:n]
        oldest = math.inf
        for side in (1.0, -1.0):
            radius = math.hypot(HL, HW) + PIVOT_MARGIN_CM
            a = h + d + math.atan2(side * HW, -HL)
            qx, qy = x + radius * math.cos(a), y + radius * math.sin(a)
            dx, dy = qx - P[:, 0], qy - P[:, 1]
            c, s = np.cos(P[:, 2]), np.sin(P[:, 2])
            bx, by = c * dx + s * dy, -s * dx + c * dy
            covered = (np.abs(bx) <= HL) & (np.abs(by) <= HW)
            dist = np.hypot(bx - LIDAR_X, by)
            beam = -np.degrees(np.arctan2(by, bx - LIDAR_X)) + 180.0
            lo = np.floor(beam).astype(int) % 360
            hi = np.ceil(beam).astype(int) % 360
            rows = np.arange(n)
            clear = np.minimum(R[rows, lo], R[rows, hi]) >= dist + CLEAR_PAST_CM
            ok = covered | clear
            oldest = min(oldest, T[ok].max() if ok.any() else -math.inf)
        return {key: not oldest >= now - w or math.isinf(oldest)
                for w, key in zip(NEVER_SEEN_WINDOWS_S, N_KEYS)}


# ---------------- ground truth beside the run ----------------

def smaller_by(cm):
    """`tests/footprint_sweep.py`'s rectangle, `cm` smaller on every side."""
    import tests.footprint_sweep as fs
    hl, hw = fs.HALF_LENGTH - cm / CELL_CM, fs.HALF_WIDTH - cm / CELL_CM
    return ((hl, hw), (-hl, hw), (-hl, -hw), (hl, -hw))


def gap_cm(world, x, y, theta, outline=None):
    """The true gap at a pose (grid cells and grid heading). `outline`: other
    corners than the rectangle's, body frame, in cells, in order."""
    import tests.footprint_sweep as fs
    ux, uy = math.cos(theta), math.sin(theta)
    A = [(x + ux * a - uy * b, y + uy * a + ux * b) for a, b in outline or smaller_by(0.0)]
    return min((fs.gap(A, B) for B in fs.occupied_near(world, x, y, 1.5)),
               default=math.inf) * CELL_CM


def sweep_touches(world, pose, turn_cw_rad, outline=None, pivot_ahead_cm=0.0, bar_cm=0.0):
    """Does the outline come to `bar_cm` or less of anything while the body
    turns `turn_cw_rad` (grid sense) from `pose` about a point
    `pivot_ahead_cm` ahead of its center? In steps of half a degree or less."""
    x, y, th = pose
    p = pivot_ahead_cm / CELL_CM
    px, py = x + p * math.cos(th), y + p * math.sin(th)
    n = max(1, math.ceil(abs(math.degrees(turn_cw_rad)) / 0.5))
    for k in range(1, n + 1):
        a = th + turn_cw_rad * k / n
        if gap_cm(world, px - p * math.cos(a), py - p * math.sin(a), a, outline) <= bar_cm:
            return True
    return False


def touch_point(world, pose):
    """Where the outline is nearest something at `pose`: (the body-frame point
    in cm, x ahead and y left, and the solid's point in grid cells)."""
    import tests.footprint_sweep as fs
    x, y, th = pose
    squares = fs.occupied_near(world, x, y, 1.0)
    c, s = math.cos(th), math.sin(th)
    best = (math.inf,)
    n = 120
    for k in range(n + 1):
        f = -1.0 + 2.0 * k / n
        for a, b in ((fs.HALF_LENGTH * f, fs.HALF_WIDTH), (fs.HALF_LENGTH * f, -fs.HALF_WIDTH),
                     (fs.HALF_LENGTH, fs.HALF_WIDTH * f), (-fs.HALF_LENGTH, fs.HALF_WIDTH * f)):
            X, Y = x + a * c - b * s, y + a * s + b * c
            for q in squares:
                sx = min(max(X, q[0][0]), q[2][0])
                sy = min(max(Y, q[0][1]), q[2][1])
                d = math.hypot(X - sx, Y - sy)
                if d < best[0] - 1e-9:
                    best = (d, a * CELL_CM, -b * CELL_CM, sx, sy)
    return best[1:3], best[3:5]


class Observer:
    """Told of every step by `sweep.py`; changes nothing."""

    new_memory = Memory         # 3.376.F's observer keeps more heading frames

    def __init__(self):
        self.turns, self.starts = [], []
        self.turn = self.vet = self.action = None
        self.verb_angle = self.verb_done = 0.0

    def attach(self, grid, robot, nav):
        self.grid, self.robot, self.nav, self.server = grid, robot, nav, nav.safety
        self.memory = self.new_memory()
        self.hint_m = self.server.scan_hint_m()
        from robot.safety import SAFETY_SCAN_RANGE_M
        self.hint_m = max(SAFETY_SCAN_RANGE_M, self.hint_m)
        self._look()
        ask = self.server.pivot_scale

        def pivot_scale(omega, scan=None):
            scan = self.server._scan() if scan is None else scan
            out = ask(omega, scan)
            self.vet = (omega, out[0], scan) if omega else None
            return out
        self.server.pivot_scale = pivot_scale
        carry_out = self.server.run_verb

        def run_verb(plan):
            # A new verb, a line-up's turn included, is a new turn.
            self.turn, self.verb_done = None, 0.0
            self.verb_angle = plan["target"] if plan["kind"] == "turn" else 0.0
            return carry_out(plan)
        self.server.run_verb = run_verb

    @contextlib.contextmanager
    def verb(self, action):
        self.action, self.turn = action, None
        try:
            yield
        finally:
            self.action = self.turn = self.vet = None

    def _pose(self):
        g = self.grid
        return g.x * CELL_CM, -g.y * CELL_CM, -g.theta

    def _look(self):
        self.memory.move(self._pose())
        if self.grid.sim_time - self.memory.last_scan_t >= SCAN_EVERY_S - 1e-6:
            self.memory.scan(self.robot.get_scan(max_range_m=self.hint_m),
                             self.hint_m * 100.0, self.grid.sim_time)

    def _mover(self):
        if self.action in ("LEFT", "RIGHT"):
            return f"verb {self.action}"
        if self.action is not None:
            return "line-up"
        if self.nav.phase == "spin":
            return "spin"
        # By what nav2 asked: a guard that refuses an arc's forward part leaves
        # an arc, and its turn still has the whole error to go.
        return "follow in place" if abs(self.nav.err) > math.radians(IN_PLACE_DEG) else "follow arc"

    def _asked_left(self, mover):
        """Degrees this turn still had to go before the step just made, over
        every pause in it."""
        if is_verb(mover):
            return max(0.0, self.verb_angle - self.verb_done)
        if mover == "spin":
            return max(0.0, 90.0 - math.degrees(self.nav.ph["turned"]))
        err = abs(math.degrees(self.nav.err))
        return max(0.0, err - IN_PLACE_DEG) if mover == "follow in place" else err

    def stepped(self, before, t0, gap, first_touch):
        """After every step: the pose (grid) and the simulated time it began
        at, the true gap it ended with."""
        g = self.grid
        turned_cw = (g.theta - before[2] + math.pi) % (2 * math.pi) - math.pi
        w = self.robot.get_wheel_state()
        left, right = (w[k]["velocity_rad_s"] * w["wheel_radius_m"] for k in ("left", "right"))
        v, yaw = (left + right) / 2.0, (right - left) / w["track_width_m"]
        # A vet belongs to this step only when the step was told to turn: a
        # line-up also asks the guard about turns it then does not make.
        told_to_turn = abs(yaw) > 1e-9
        vet, self.vet = (self.vet if told_to_turn else None), None
        turn = None
        if told_to_turn:
            omega = vet[0] if vet is not None else yaw
            turn = self._turning(before, t0, turned_cw, omega, gap, self._rules(omega, t0))
        if first_touch:
            self._touched(before, t0, turned_cw, v, yaw, vet, turn)
        self.verb_done += abs(math.degrees(turned_cw))
        self._look()

    def _rules(self, omega, now):
        flags = {**self.memory.blocks(omega, now), **self.memory.unseen(omega, now)}
        for w, key in zip(NEVER_SEEN_WINDOWS_S, MN_KEYS):
            flags[key] = flags[label("M", w)] or flags[label("N", w)]
        return frozenset(k for k in RULES if flags[k])

    def _turning(self, before, t0, turned_cw, omega, gap, said):
        mover, sign = self._mover(), math.copysign(1.0, omega)
        t = self.turn
        if (t is None or t["mover"] != mover or t["sign"] != sign
                or t0 - t["t"] > TURN_GAP_S):
            t = self.turn = {"mover": mover, "sign": sign, "t0": t0, "from": before,
                             "gap0": gap_cm(self.grid, *before), "deg": 0.0, "steps": [],
                             "contact": False}
            self.turns.append(t)
        # A rule is asked before the step it would have stopped.
        before_gap = t["steps"][-1][1] if t["steps"] else t["gap0"]
        t["steps"].append((t["deg"], gap, before_gap, said))
        t["deg"] += abs(math.degrees(turned_cw))
        t["t"] = self.grid.sim_time
        return t

    def _touched(self, before, t0, turned_cw, v, yaw, vet, t):
        import tests.footprint_sweep as fs
        g = self.grid
        body, wall = touch_point(g, (g.x, g.y, g.theta))
        bearing = math.degrees(math.atan2(body[1], body[0] - LIDAR_X))
        store = self.memory.stores[0]
        i = store.near(wall[0] * CELL_CM, -wall[1] * CELL_CM, SEEN_NEAR_CM)
        seen_t = float(store.t[i].max()) if len(i) else None
        row = {"mover": self._mover(), "turning": t is not None, "turn_rad_s": round(yaw, 2),
               "bearing_deg": round(-bearing, 1),
               "ahead_cm": round(body[0], 1), "left_cm": round(body[1], 1),
               "vetted": vet is not None,
               "seen_age_s": None if seen_t is None else round(t0 - seen_t, 2)}
        if vet is not None:
            omega, scale, scan = vet
            # A verb's vet asks about a whole step's look-ahead, not its speed.
            row.update(granted=round(scale, 3),
                       asked_rad_s=round(yaw if is_verb(row["mover"]) else omega, 3))
            bare, _ = type(self.server).pivot_scale(
                self.server, omega, {**scan, "ranges_m": scan.get("ranges_bare_m", scan["ranges_m"])})
            row["granted_with_no_mast"] = round(bare, 3)
        th, dist = before[2], None
        if t is not None:
            a, b = body[0] / CELL_CM, -body[1] / CELL_CM
            x0, y0, h0 = t["from"]
            X = x0 + a * math.cos(h0) - b * math.sin(h0)
            Y = y0 + a * math.sin(h0) + b * math.cos(h0)
            dist = min(fs._point_square(X, Y, q) for q in fs.occupied_near(g, X, Y, 1.5)) * CELL_CM
            t["contact"] = True
            row.update(turned_deg=round(t["deg"], 1), turn_s=round(g.sim_time - t["t0"], 2),
                       corner_gap_at_turn_start_cm=round(dist, 1),
                       gap_at_turn_start_cm=round(t["gap0"], 1),
                       seen_before_this_turn=seen_t is not None and seen_t < t["t0"] - 1e-6,
                       rules={k: any(k in s[3] for s in t["steps"]) for k in RULES})
            row.update(self._counterfactuals(before, turned_cw, yaw, t))
        # The same step with its rotation taken out.
        step = v * (g.sim_time - t0) / (CELL_CM / 100.0)
        row["touches_without_the_turn"] = gap_cm(
            g, before[0] + step * math.cos(th), before[1] + step * math.sin(th), th) <= 0.0
        row["cause"] = cause(row)
        self.starts.append(row)

    def _counterfactuals(self, before, turned_cw, yaw, t):
        g = self.grid
        done = abs(math.degrees(turned_cw))
        way = -t["sign"]                                      # grid sense: CW positive
        before_deg = t["deg"] - done
        # The step that touched counts whole, not cut where it touched: nav2's
        # in-place turn may ask for less than the step it makes.
        left = max(self._asked_left(t["mover"]), math.degrees(abs(yaw)) * 0.05
                   if self.action is None else 0.0, done)
        whole = before_deg + left
        cad = [(a / CELL_CM, b / CELL_CM) for a, b in CAD_OUTLINE_CM]
        r = math.radians
        other = 90.0 if t["mover"] == "spin" else max(0.0, 360.0 - whole)
        return {"asked_left_deg": round(left, 1), "whole_turn_deg": round(whole, 1),
                "touches_itself": sweep_touches(g, before, way * r(left)),
                "touches_1cm_smaller": sweep_touches(g, before, way * r(left), smaller_by(1.0)),
                "touches_cad_outline": sweep_touches(g, before, way * r(left), cad),
                "touches_smaller_by_cm": max([cm for cm in SMALLER_BY_CM if sweep_touches(
                    g, before, way * r(left), smaller_by(cm))], default=0.0),
                "touches_pivot_2cm_ahead": sweep_touches(g, before, way * r(left), None, 2.0),
                "touches_pivot_2cm_behind": sweep_touches(g, before, way * r(left), None, -2.0),
                "whole_turn_touches_pivot_2cm_ahead":
                    sweep_touches(g, t["from"], way * r(whole), None, 2.0),
                "whole_turn_touches_pivot_2cm_behind":
                    sweep_touches(g, t["from"], way * r(whole), None, -2.0),
                "other_way_deg": round(other, 1),
                "other_way_clear": not sweep_touches(g, t["from"], -way * r(other),
                                                     bar_cm=RIGHT_GAP_CM)}

    def result(self):
        """This run's starts, and its turns boiled down to counts."""
        turns = [close_turn(t) for t in self.turns]
        return {"starts": self.starts, "turns": turns}


def cause(row):
    """The section's causes, in its order."""
    if not row["turning"]:
        return "3 not the turn"
    if not row["vetted"]:
        return "1 not vetted"
    if row["granted"] < 1.0:
        return "2 guard spoke"
    if row["touches_without_the_turn"]:
        return "3 not the turn"
    if row["granted_with_no_mast"] >= 1.0:
        return "4 not the mast"
    age = row["seen_age_s"]
    if age is None:
        return "6 hidden, never seen"
    for top, name in ((10.0, "to 10 s"), (60.0, "10 to 60 s"), (120.0, "60 to 120 s")):
        if age <= top:
            return f"5 hidden, seen {name} before"
    return "5 hidden, seen over 120 s before"


def close_turn(t):
    """One turn as counts: per rule, where it would have stopped it."""
    steps = t["steps"]
    kind = ("contact" if t["contact"] else "began in contact" if t["gap0"] <= 0.0
            else "contact-free")
    out = {"mover": t["mover"], "kind": kind, "deg": round(t["deg"], 2),
           "s": round(t["t"] - t["t0"], 4), "gap0_cm": round(t["gap0"], 2),
           "min_gap_cm": round(min(s[1] for s in steps), 2),
           "rules": {}}
    for k in RULES:
        i = next((j for j, s in enumerate(steps) if k in s[3]), None)
        if i is not None:
            out["rules"][k] = {"first": i == 0, "lost_deg": round(t["deg"] - steps[i][0], 2),
                               "right": min(s[1] for s in steps[i:]) < RIGHT_GAP_CM,
                               "opening": steps[i][1] > steps[i][2] + 1e-6}
    return out


# ---------------- the runs ----------------

def run_case(case):
    import sweep
    seed, start, arm = case
    obs = Observer()
    row = sweep.run_one((seed, start, ARMS[arm]), observer=obs)
    keep = ("seed", "outcome", "sim_s", "ticks", "capped", "metres", "min_gap_cm",
            "track_drops", "contact_steps", "contact_starts")
    goals = [g for g in row["goals"] if g["end"] is not None]
    return {**{k: row[k] for k in keep},
            "goals": len(goals), "goals_reached": sum(g["end"] == "succeeded" for g in goals),
            "spins": sum(k == "spin" for k, _ in row["recoveries"]),
            "spins_done": sum(k == "spin" and ok for k, ok in row["recoveries"]),
            **obs.result()}


def main(argv):
    import sweep
    if argv[1] == "report":
        from rear_report import report
        out = report(Path(argv[2]))
        Path(argv[3]).write_text(json.dumps(out, indent=1) + "\n")
        print(json.dumps(out, indent=1))
        return
    arm, out = argv[2], argv[3]
    runs = int(argv[4]) if len(argv) > 4 else sweep.RUNS
    workers = int(argv[5]) if len(argv) > 5 else 1
    cases = [(i, st, arm) for i, st in enumerate(sweep.starts(runs))]
    sweep._quiet()
    if workers > 1:
        from multiprocessing import Pool
        with Pool(workers, initializer=sweep._quiet) as pool:
            rows = pool.map(run_case, cases, chunksize=1)
    else:
        rows = [run_case(c) for c in cases]
    Path(out).write_text(json.dumps({"arm": arm, "rows": rows}))
    print(arm, "runs", len(rows), "starts of contact", sum(r["contact_starts"] for r in rows))


if __name__ == "__main__":
    main(sys.argv)
