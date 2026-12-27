# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
sim/clutter/layout.py -- 3.369.A: seeded clutter layouts, every one solvable.

`generate(tier, seed)` draws a layout from the catalogue by the tier's
dials, checks it with the exact-footprint planner (`sim/clutter/planner.py`)
and redraws until one is solved. The same tier and seed give the same layout,
byte for byte (`Layout.to_json()`). Synthetic: no layout here is copied from
a house.

The room is ROOM_W x ROOM_D metres in the grid world's frame (y down). The
start is at the bottom, facing north (up); the clutter fills the 3 x 3 m
zone above it; the target stands in the strip beyond the clutter.

How a tier's gaps are drawn (3.369's tier table; "edge to edge", the
chassis width CHASSIS_W = 0.231 m):
* T1 sparse: 3-5 objects anywhere in the zone, every two at least
  chassis + 40 cm apart.
* T2 gym-like: 4-8 gym objects grown as clusters: each new one 50-70 cm
  from one already placed, never under 50 cm from any.
* T3 dense: 10-20 objects grown the same way at chassis + 10 to + 30 cm.
* T4 corridors: the zone walled off by lines of objects, with one corridor
  chassis + 10 cm wide through it. The corridor may jog sideways (a
  slalom): each bend is a pocket where the 34.2 cm pivot circle clears. A
  dead-end corridor of the same width may open off the bottom (a pocket
  that needs a reverse).
* T5 stretch: T4 at chassis + 6 cm.
In T1-T3 every object keeps its tier's least gap from the side walls too
(so no tier pins clutter to a wall), and a crossable object (a cable, a
towel) keeps no gap; it only never overlaps another.
"""

import json
import math
import random
from dataclasses import dataclass, field

from sim.clutter import geometry as geo
from sim.clutter.catalogue import CATALOGUE, TARGETS, by_category
from sim.clutter.planner import PIVOT_R, Planner, path_length_m

ROOM_W = 3.0
ROOM_D = 4.5
ZONE_Y0, ZONE_Y1 = 0.7, 3.7           # the clutter zone, 3 x 3 m
START_Y = 4.1
START_X = (1.2, 1.8)
TARGET_Y = (0.3, 0.45)
TARGET_X = (0.5, 2.5)
CHASSIS_W = 0.231
MAX_DRAWS = 60                         # a seed's draws in all, whatever ended them
MAX_BUDGET_HITS = 5                    # a seed's draws the planner ran out of budget on
PLACE_TRIES = 300
CORRIDOR_POCKET_HALF = PIVOT_R + 0.05      # a bend's pocket: the circle + 5 cm a side
WALL_COVER_M = 0.09                        # a hole in an object wall: under 18 cm


@dataclass(frozen=True)
class TierSpec:
    name: str
    count: tuple = (0, 0)                  # objects in the zone (T1-T3)
    gap: tuple = (0.0, None)               # edge to edge, (least, most to the nearest)
    pool: str = "all"                      # "all" or a category
    clustered: bool = False
    corridor_m: float = None               # T4/T5: the corridor's width
    jogs: tuple = (0, 2)                   # T4/T5: sideways jogs (the slalom dial)
    dead_ends: tuple = (0, 1)              # T4/T5: dead-end corridors off the bottom


TIERS = {
    "T1": TierSpec("T1", count=(3, 5), gap=(CHASSIS_W + 0.40, None)),
    "T2": TierSpec("T2", count=(4, 8), gap=(0.50, 0.70), pool="gym", clustered=True),
    "T3": TierSpec("T3", count=(10, 20), gap=(CHASSIS_W + 0.10, CHASSIS_W + 0.30), clustered=True),
    "T4": TierSpec("T4", corridor_m=CHASSIS_W + 0.10),
    "T5": TierSpec("T5", corridor_m=CHASSIS_W + 0.06),
}


def _r(v: float, nd: int = 3) -> float:
    out = round(float(v), nd) + 0.0
    return 0.0 if out == 0 else out        # never -0.0 in the JSON


@dataclass(frozen=True)
class Placement:
    kind: str                              # a catalogue name
    x: float
    y: float
    yaw_deg: float = 0.0
    label: str = ""                        # what the world calls it; the kind when empty

    @property
    def spec(self):
        return CATALOGUE[self.kind]

    @property
    def name(self) -> str:
        return self.label or self.kind

    def shape(self, shrink_m: float = 0.0):
        s = self.spec
        if s.shape == "disc":
            return geo.Disc(self.x, self.y, s.length_m / 2.0 - shrink_m)
        return geo.rect(self.x, self.y, math.radians(self.yaw_deg),
                        s.length_m - 2 * shrink_m, s.width_m - 2 * shrink_m)

    def to_dict(self) -> dict:
        d = {"kind": self.kind, "x": self.x, "y": self.y, "yaw_deg": self.yaw_deg}
        if self.label:
            d["label"] = self.label
        return d


def place(kind, x, y, yaw_deg=0.0, label="") -> Placement:
    """A placement rounded as it is written (mm, 0.1 deg), so what is
    checked is what is emitted."""
    return Placement(kind, _r(x), _r(y), _r(yaw_deg % 360.0, 1), label)


@dataclass
class Layout:
    tier: str
    seed: int
    width_m: float
    depth_m: float
    start: tuple                           # (x, y, yaw_deg)
    target: Placement
    objects: tuple
    room_name: str = "room"
    draws: int = 1                         # draws this seed took (1: no redraw)
    unsolved: int = 0                      # draws the planner could not solve
    shortest_m: float = None               # the planner's path length
    dials: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {"tier": self.tier, "seed": self.seed, "room": self.room_name,
                "width_m": self.width_m, "depth_m": self.depth_m,
                "start": list(self.start), "target": self.target.to_dict(),
                "objects": [p.to_dict() for p in self.objects],
                "draws": self.draws, "unsolved": self.unsolved,
                "shortest_m": self.shortest_m, "dials": self.dials}

    def to_json(self) -> str:
        """Canonical: the same layout is the same bytes."""
        return json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"))

    @classmethod
    def from_dict(cls, d: dict) -> "Layout":
        def p(o):
            return Placement(o["kind"], o["x"], o["y"], o.get("yaw_deg", 0.0), o.get("label", ""))
        return cls(tier=d["tier"], seed=d["seed"], width_m=d["width_m"], depth_m=d["depth_m"],
                   start=tuple(d["start"]), target=p(d["target"]),
                   objects=tuple(p(o) for o in d["objects"]), room_name=d.get("room", "room"),
                   draws=d.get("draws", 1), unsolved=d.get("unsolved", 0),
                   shortest_m=d.get("shortest_m"), dials=d.get("dials", {}))


class Rebuild(Exception):
    """A draw that could not be built to its tier's rules (not a planner
    redraw: it never reached the planner)."""


# ---------------- the tiers' builders ----------------

def _pool(spec: TierSpec) -> list:
    names = sorted(CATALOGUE) if spec.pool == "all" else sorted(e.name for e in by_category(spec.pool))
    return [n for n in names if n not in TARGETS]


def _fits_room(shape, margin: float) -> bool:
    x0, y0, x1, y1 = geo.bbox(shape)
    return x0 >= margin and x1 <= ROOM_W - margin and y0 >= ZONE_Y0 and y1 <= ZONE_Y1


def _ok(p: Placement, placed: list, lo: float) -> bool:
    s = p.shape()
    if p.spec.crossable:
        return _fits_room(s, 0.0) and all(geo.dist(p.shape(0.001), q.shape(0.001)) > 0 for q in placed)
    if not _fits_room(s, lo):
        return False
    for q in placed:
        gap = geo.dist(s, q.shape())
        if q.spec.crossable:
            if gap <= 0.0:
                return False
        elif gap < lo:
            return False
    return True


def _gap_to(a: Placement, kind: str, ang: float, gap: float, yaw: float) -> Placement:
    """`kind` placed `gap` edge to edge from `a` along `ang` (bisection on
    the centre distance)."""
    lo, hi = 0.0, 3.0
    for _ in range(40):
        mid = (lo + hi) / 2
        cand = Placement(kind, a.x + mid * math.cos(ang), a.y + mid * math.sin(ang), yaw)
        if geo.dist(a.shape(), cand.shape()) < gap:
            lo = mid
        else:
            hi = mid
    return place(kind, a.x + hi * math.cos(ang), a.y + hi * math.sin(ang), yaw)


def _scatter(spec: TierSpec, rng: random.Random) -> tuple:
    pool = _pool(spec)
    n = rng.randint(*spec.count)
    lo, hi = spec.gap
    placed = []
    seeds = rng.randint(1, 3) if spec.clustered else 0
    for i in range(n):
        kind = rng.choice(pool)
        for _ in range(PLACE_TRIES):
            yaw = rng.uniform(0, 180)
            solid = [q for q in placed if not q.spec.crossable]
            if not spec.clustered or len(solid) < seeds or CATALOGUE[kind].crossable:
                cand = place(kind, rng.uniform(0, ROOM_W), rng.uniform(ZONE_Y0, ZONE_Y1), yaw)
            else:
                a = rng.choice(solid)
                cand = _gap_to(a, kind, rng.uniform(0, 2 * math.pi), rng.uniform(lo, hi), yaw)
            if _ok(cand, placed, lo):
                placed.append(cand)
                break
        else:
            raise Rebuild(f"{spec.name}: object {i} ({kind}) found no place")
    if hi is not None:
        solid = [q for q in placed if not q.spec.crossable]
        for q in solid:
            near = min((geo.dist(q.shape(), o.shape()) for o in solid if o is not q), default=None)
            if near is None or near > hi + 1e-9:
                raise Rebuild(f"{spec.name}: {q.kind} has no neighbour within {hi} m")
    return tuple(placed), {"count": n, "seeds": seeds}


def _axis_rect(x0, y0, x1, y1) -> geo.Poly:
    return geo.Poly(((x0, y0), (x1, y0), (x1, y1), (x0, y1)))


def _inside_rects(px, py, rects) -> bool:
    return any(r[0] < px < r[2] and r[1] < py < r[3] for r in rects)


def _corridor(spec: TierSpec, rng: random.Random) -> tuple:
    """T4/T5: the free rectangles (corridor, bend pockets, dead ends), then
    the object lines along every edge where the free space meets the zone."""
    h = spec.corridor_m / 2.0
    p = CORRIDOR_POCKET_HALF
    jogs = rng.randint(*spec.jogs)
    dead_ends = rng.randint(*spec.dead_ends)
    xs = [rng.uniform(0.6, ROOM_W - 0.6)]
    for _ in range(jogs):
        for _ in range(PLACE_TRIES):
            x = rng.uniform(0.6, ROOM_W - 0.6)
            if abs(x - xs[-1]) >= 2 * p + 0.15:
                xs.append(x)
                break
        else:
            raise Rebuild("no room for a jog")
    # The bends' heights, bottom to top, at least a pocket and a wall apart.
    span = ZONE_Y1 - ZONE_Y0
    ys = sorted((ZONE_Y0 + span * (i + 1) / (jogs + 1) + rng.uniform(-0.15, 0.15)
                 for i in range(jogs)), reverse=True)
    rects = []                                # (x0, y0, x1, y1)
    y_from = ZONE_Y1
    for i in range(jogs):
        ym = ys[i]
        rects.append((xs[i] - h, ym, xs[i] + h, y_from))                  # up to the bend
        rects.append((xs[i] - p, ym - p, xs[i] + p, ym + p))              # the pocket
        a, b = sorted((xs[i], xs[i + 1]))
        rects.append((a, ym - h, b, ym + h))                              # across
        rects.append((xs[i + 1] - p, ym - p, xs[i + 1] + p, ym + p))      # the next pocket
        y_from = ym
    rects.append((xs[-1] - h, ZONE_Y0, xs[-1] + h, y_from))               # out at the top
    route = list(rects)
    for _ in range(dead_ends):
        for _ in range(PLACE_TRIES):
            xd = rng.uniform(0.4, ROOM_W - 0.4)
            depth = rng.uniform(0.4, 0.8)
            r = (xd - h, ZONE_Y1 - depth, xd + h, ZONE_Y1)
            if all(geo.dist(_axis_rect(*r), _axis_rect(*q)) >= 0.25 for q in route) \
                    and r[0] > 0.12 and r[2] < ROOM_W - 0.12:
                rects.append(r)
                break
        else:
            raise Rebuild("no room for a dead end")
    # Where objects must stand: (point, the way into the walled-off side,
    # the edge's direction), every 2 cm along each edge.
    samples = []

    def edge(x0, y0, x1, y1, nx, ny):
        n = max(1, int(math.hypot(x1 - x0, y1 - y0) / 0.02))
        for i in range(n + 1):
            px, py = x0 + (x1 - x0) * i / n, y0 + (y1 - y0) * i / n
            qx, qy = px + nx * 0.002, py + ny * 0.002
            if not (0.0 < qx < ROOM_W and ZONE_Y0 < qy < ZONE_Y1):
                continue
            if _inside_rects(qx, qy, rects):
                continue
            samples.append((px, py, nx, ny))
    for x0, y0, x1, y1 in rects:
        edge(x0, y0, x1, y0, 0, -1)
        edge(x0, y1, x1, y1, 0, 1)
        edge(x0, y0, x0, y1, -1, 0)
        edge(x1, y0, x1, y1, 1, 0)
    edge(0.0, ZONE_Y1, ROOM_W, ZONE_Y1, 0, -1)      # the zone's bottom edge
    edge(0.0, ZONE_Y0, ROOM_W, ZONE_Y0, 0, 1)       # and its top
    free_polys = [_axis_rect(*r) for r in rects]
    pool = [n for n in _pool(spec) if not CATALOGUE[n].crossable
            and max(CATALOGUE[n].length_m, CATALOGUE[n].width_m) <= 0.6]
    placed = []

    def covered(px, py):
        return any(geo.point_dist(px, py, q.shape()) <= WALL_COVER_M for q in placed)

    def fits(cand):
        s = cand.shape(0.001)
        x0, y0, x1, y1 = geo.bbox(s)
        if x0 < 0 or x1 > ROOM_W or y0 < ZONE_Y0 or y1 > ZONE_Y1:
            return False
        if any(geo.dist(s, f) <= 0 for f in free_polys):
            return False
        return all(geo.dist(s, q.shape()) > 0.0 for q in placed)

    for px, py, nx, ny in samples:
        if covered(px, py):
            continue
        kinds = list(pool)
        rng.shuffle(kinds)
        ex, ey = abs(ny), abs(nx)                     # along the edge
        for kind in kinds:
            s = CATALOGUE[kind]
            yaw = 0.0 if ex else 90.0
            along = s.length_m / 2.0
            done = False
            for shift in (along - 0.02, 0.0, -(along - 0.02)):
                cand = place(kind, px + ex * shift + nx * (s.width_m / 2.0 + 0.0005),
                             py + ey * shift + ny * (s.width_m / 2.0 + 0.0005), yaw)
                if fits(cand):
                    placed.append(cand)
                    done = True
                    break
            if done:
                break
    holes = sum(1 for px, py, _, _ in samples if not covered(px, py))
    if holes:
        raise Rebuild(f"{holes} edge points left open")
    return tuple(placed), {"jogs": jogs, "dead_ends": dead_ends, "corridor_m": spec.corridor_m,
                           "free": [[_r(v) for v in r] for r in rects]}


def _draw(spec: TierSpec, rng: random.Random, seed: int) -> Layout:
    start = (_r(rng.uniform(*START_X)), START_Y, 270.0)
    target = place(rng.choice(TARGETS), rng.uniform(*TARGET_X), rng.uniform(*TARGET_Y),
                   rng.uniform(0, 180))
    if spec.corridor_m is None:
        objects, dials = _scatter(spec, rng)
    else:
        objects, dials = _corridor(spec, rng)
    return Layout(tier=spec.name, seed=seed, width_m=ROOM_W, depth_m=ROOM_D, start=start,
                  target=target, objects=objects, dials=dials)


class Capped(RuntimeError):
    """A seed that hit a cap with nothing solved: no layout, and the counts
    of what its draws came to, for the record."""

    def __init__(self, tier, seed, cap, counts):
        super().__init__(f"{tier} seed {seed}: nothing solvable before {cap} ({counts})")
        self.tier, self.seed, self.cap, self.counts = tier, seed, cap, dict(counts)


def generate(tier: str, seed: int, on_draw=None) -> Layout:
    """The tier's layout for this seed: drawn, checked by the planner, and
    drawn again until solved. `draws` counts every draw the planner judged
    (so `draws - 1` were unsolvable); draws that broke the tier's own rules
    first are redrawn too and counted in `dials["rebuilds"]`, and draws the
    planner ran out of budget on in `dials["budget"]`.

    Raises `Capped` after MAX_BUDGET_HITS budget hits or MAX_DRAWS draws.
    The caps count draws and expansions, never seconds, so what a seed gives
    does not depend on the machine. `on_draw(result, expanded)` is called
    after each draw ("rebuild", "budget", "unsolved" or "solved")."""
    spec = TIERS[tier]
    rng = random.Random(f"3369:{tier}:{seed}")
    judged = rebuilds = budget = 0
    tell = on_draw or (lambda result, expanded: None)

    def capped(cap):
        return Capped(tier, seed, cap, {"draws": judged, "unsolved": judged,
                                        "rebuilds": rebuilds, "budget": budget})
    for _ in range(MAX_DRAWS):
        try:
            layout = _draw(spec, rng, seed)
        except Rebuild:
            rebuilds += 1
            tell("rebuild", 0)
            continue
        planner = Planner(layout)
        path = planner.solve()
        if path is None and planner.exhausted:
            # Out of search budget is not "unsolvable" (review): redrawn,
            # but counted apart, never in the redraw rate.
            budget += 1
            tell("budget", planner.expanded)
            if budget >= MAX_BUDGET_HITS:
                raise capped("MAX_BUDGET_HITS")
            continue
        judged += 1
        tell("unsolved" if path is None else "solved", planner.expanded)
        if path is not None:
            layout.draws = judged
            layout.unsolved = judged - 1
            layout.shortest_m = _r(path_length_m(path))
            layout.dials["rebuilds"] = rebuilds
            layout.dials["budget"] = budget
            return layout
    raise capped("MAX_DRAWS")


# ---------------- 3.358.A's gym course, as a generator layout (G4) ----------------

CELL_M = 0.30
GYM_W, GYM_D = 4.2, 4.8                   # sim/maps/hazard_course.py's floor, 14 x 16 cells


def _cell_centre(cx: int, cy: int) -> tuple:
    """A hazard-course cell (walls included) as metres on the floor."""
    return ((cx - 1 + 0.5) * CELL_M, (cy - 1 + 0.5) * CELL_M)


def gym_1209() -> Layout:
    """The 2026-12-09 gym course as 3.358.A drew it (`sim/maps/hazard_course.py`),
    from the catalogue: three dumbbells on end and one lying in a row, the
    shoes beyond them before an armchair, the ball to the right, two rack
    feet by the right wall, the start beside the right-hand dumbbell."""
    objs = [place("dumbbell lying", *_cell_centre(3, 9)),
            place("dumbbell", *_cell_centre(6, 9)),
            place("dumbbell", *_cell_centre(9, 9)),
            place("dumbbell", *_cell_centre(12, 9)),
            place("armchair", 2.1, 0.35),
            place("exercise ball", 3.3, 1.5),
            place("weight rack foot", *_cell_centre(14, 2), 90.0),
            place("weight rack foot", *_cell_centre(14, 7), 90.0)]
    target = place("running shoes", *_cell_centre(8, 3), 0.0, label="blue running shoes")
    start = (_r((13.5 - 1) * CELL_M), _r((10.8 - 1) * CELL_M), 270.0)
    return Layout(tier="gym-1209", seed=0, width_m=GYM_W, depth_m=GYM_D, start=start,
                  target=target, objects=tuple(objs), room_name="gym")


# ---------------- into the grid world ----------------

def cells_of(p: Placement) -> list:
    """The 30 cm floor cells (walls not counted) a placement stands in:
    each cell whose centre its footprint holds, or, for a thing smaller
    than that, the cell holding its centre."""
    s = p.shape()
    x0, y0, x1, y1 = geo.bbox(s)
    out = []
    for cy in range(int(math.floor(y0 / CELL_M)), int(math.floor(y1 / CELL_M)) + 1):
        for cx in range(int(math.floor(x0 / CELL_M)), int(math.floor(x1 / CELL_M)) + 1):
            if geo.point_dist((cx + 0.5) * CELL_M, (cy + 0.5) * CELL_M, s) == 0.0:
                out.append((cx, cy))
    return out or [(int(math.floor(p.x / CELL_M)), int(math.floor(p.y / CELL_M)))]


def to_grid_world(layout: Layout):
    """The layout in the simulator's grid world, a wall around it. Lossy:
    an object is the whole 30 cm cells it stands in (`cells_of`), so this
    is exact only for a layout drawn in cells (the gym course); a layout of
    gaps narrower than a cell cannot be drawn this way. A cell two objects
    claim holds the taller."""
    from sim.grid_world import GridWorld
    w = int(round(layout.width_m / CELL_M))
    d = int(round(layout.depth_m / CELL_M))
    rows = ["#" * (w + 2)] + ["#" + "." * w + "#" for _ in range(d)] + ["#" * (w + 2)]
    objects, heights = {}, {}
    for p in tuple(layout.objects) + (layout.target,):
        h = p.spec.height_m
        for cx, cy in cells_of(p):
            if not (0 <= cx < w and 0 <= cy < d):
                continue
            cell = (cx + 1, cy + 1)
            held = objects.get(cell)
            if held is None or heights[held] < h:
                objects[cell] = p.name
        heights[p.name] = max(heights.get(p.name, 0.0), h)
    rooms = {layout.room_name: {(x, y) for y in range(1, d + 1) for x in range(1, w + 1)}}
    sx, sy, syaw = layout.start
    world = GridWorld(layout=rows, rooms=rooms, objects=objects,
                      x=sx / CELL_M + 1, y=sy / CELL_M + 1, theta=math.radians(syaw - 360.0),
                      object_heights=heights)
    return world
