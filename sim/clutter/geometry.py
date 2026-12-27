# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
sim/clutter/geometry.py -- 3.369.A: the plane geometry the clutter layouts,
their planner and their judge share.

Metres, in the grid world's frame: x to the right, y DOWN (`sim/grid_world.py`),
and an angle is `theta`'s: 0 along +x, growing toward +y. A shape is a disc
(`Disc`) or a convex polygon (`Poly`, counter-clockwise or clockwise, either
works). Written out from scratch, sharing nothing with what it judges.
"""

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class Disc:
    cx: float
    cy: float
    r: float


@dataclass(frozen=True)
class Poly:
    pts: tuple        # ((x, y), ...), convex


def rect(cx: float, cy: float, yaw_rad: float, length_m: float, width_m: float) -> Poly:
    """A rectangle `length_m` along `yaw_rad` and `width_m` across it."""
    ux, uy = math.cos(yaw_rad), math.sin(yaw_rad)
    nx, ny = -uy, ux
    a, b = length_m / 2.0, width_m / 2.0
    return Poly(tuple((cx + ux * p + nx * q, cy + uy * p + ny * q)
                      for p, q in ((a, b), (a, -b), (-a, -b), (-a, b))))


def bbox(s) -> tuple:
    """(x0, y0, x1, y1)."""
    if isinstance(s, Disc):
        return (s.cx - s.r, s.cy - s.r, s.cx + s.r, s.cy + s.r)
    xs = [p[0] for p in s.pts]
    ys = [p[1] for p in s.pts]
    return (min(xs), min(ys), max(xs), max(ys))


def _point_seg(px, py, ax, ay, bx, by) -> float:
    dx, dy = bx - ax, by - ay
    d2 = dx * dx + dy * dy
    t = 0.0 if d2 == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / d2))
    return math.hypot(px - ax - t * dx, py - ay - t * dy)


def _cross(ax, ay, bx, by, cx, cy) -> float:
    return (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)


def _segs_cross(a, b, c, d) -> bool:
    d1 = _cross(*c, *d, *a)
    d2 = _cross(*c, *d, *b)
    d3 = _cross(*a, *b, *c)
    d4 = _cross(*a, *b, *d)
    return d1 * d2 < 0 and d3 * d4 < 0


def _edges(pts):
    n = len(pts)
    return [(pts[i], pts[(i + 1) % n]) for i in range(n)]


def inside_poly(px: float, py: float, poly: Poly) -> bool:
    """Inside or on the edge of a convex polygon."""
    sign = 0
    for a, b in _edges(poly.pts):
        c = _cross(*a, *b, px, py)
        if abs(c) < 1e-12:
            continue
        s = 1 if c > 0 else -1
        if sign == 0:
            sign = s
        elif s != sign:
            return False
    return True


def point_dist(px: float, py: float, s) -> float:
    """From a point to a shape's extent; 0 inside it."""
    if isinstance(s, Disc):
        return max(0.0, math.hypot(px - s.cx, py - s.cy) - s.r)
    if inside_poly(px, py, s):
        return 0.0
    return min(_point_seg(px, py, *a, *b) for a, b in _edges(s.pts))


def dist(s, t) -> float:
    """Edge to edge between two shapes; 0 when they touch or overlap."""
    if isinstance(s, Disc) and isinstance(t, Disc):
        return max(0.0, math.hypot(s.cx - t.cx, s.cy - t.cy) - s.r - t.r)
    if isinstance(s, Disc):
        s, t = t, s
    if isinstance(t, Disc):
        return max(0.0, point_dist(t.cx, t.cy, s) - t.r)
    # Two convex polygons: 0 if a vertex is inside the other or edges cross.
    if any(inside_poly(*p, t) for p in s.pts) or any(inside_poly(*p, s) for p in t.pts):
        return 0.0
    es, et = _edges(s.pts), _edges(t.pts)
    if any(_segs_cross(a, b, c, d) for a, b in es for c, d in et):
        return 0.0
    best = math.inf
    for a, b in es:
        for p in t.pts:
            best = min(best, _point_seg(*p, *a, *b))
    for a, b in et:
        for p in s.pts:
            best = min(best, _point_seg(*p, *a, *b))
    return best


def wall_dist(s, width_m: float, depth_m: float) -> float:
    """From a shape to the nearest wall of a `width_m` x `depth_m` room
    whose corner is the origin; negative when it pokes through one."""
    x0, y0, x1, y1 = bbox(s)
    return min(x0, y0, width_m - x1, depth_m - y1)
