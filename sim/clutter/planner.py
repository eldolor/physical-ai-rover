# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
sim/clutter/planner.py -- 3.369.A: the exact-footprint solvability check.

Is there a way from a layout's start to its target for the Rover's chassis,
the 0.253 x 0.231 m rectangle (`robot/body.py`), driving forward and astern
and pivoting only where its 34.2 cm circle clears? A hybrid A* over x, y and
heading answers it, and gives the cheapest such path: its translation plus
PIVOT_COST a bin pivoted. Its translation is the path ratio's denominator
("the exact planner's shortest"; a pivot costing something keeps the search
from turning on the spot to save a centimetre).

Exact in the footprint, discrete in the pose (3.369 amendment 1, written
before the numbers):
* The floor is rasterised at RES (0.5 cm). Every obstacle is grown by half
  a cell's diagonal and the chassis by a whole one (a pose is looked up in
  the cell holding it), so the planner never passes a layout the
  rectangle cannot drive, and may refuse one with a little to spare: on a
  straight gap it refused chassis + 2.0 cm and passed chassis + 2.2 cm and
  up (measured 2026-12-12; `tests/test_clutter_3369.py` pins + 2.5 cm).
* Headings are N_HEAD bins. A move is a STEP straight, or a STEP arc to the
  next bin, forward or astern, checked every SAMPLE_M along the way at the
  bin headings it joins. A pivot to the next bin needs the whole circle clear.
* The goal is arrival's geometry (`brain/arrival.py`): the lidar, LIDAR_X_M
  ahead of the centre, within GOAL_RANGE_M of the target's extent and the
  target's centre within GOAL_BEARING_DEG of the heading.

Crossable objects (a cable, a towel) are not obstacles. The room's walls are.
"""

import heapq
import math

import numpy as np
from scipy.signal import fftconvolve

from robot.body import nominal as _nominal_body
from sim.clutter import geometry as geo

RES = 0.005
FIELD_CELLS = 4                                 # the heuristic's grid: 4 x RES = 2 cm
N_HEAD = 32
STEP = 0.04
SAMPLE_M = 0.01
KEY_M = 0.02
GROW = RES * math.sqrt(2) / 2.0               # an obstacle's
GROW_BODY = RES * math.sqrt(2)                  # the chassis' and the pivot circle's
_FOOT = _nominal_body().footprint
HALF_L = _FOOT.length_m / 2.0
HALF_W = _FOOT.width_m / 2.0
PIVOT_R = math.hypot(HALF_L, HALF_W)           # 0.1713 m: the 34.2 cm circle
LIDAR_X_M = 0.04
GOAL_RANGE_M = 0.40
GOAL_BEARING_DEG = 20.0
PIVOT_COST = 0.03                               # a bin's pivot, as metres (a whole turn: 0.96 m)
OCTILE = 1.0824                                 # 8-connected length / straight length, at most
# The search's budget. 54 draws over T1-T5 at seeds outside the counted 0-49
# took 5,109 to 71,794 expansions, all solved (2026-12-26, this desktop).
MAX_EXPANSIONS = 200_000


def head_angle(k: int) -> float:
    return (k % N_HEAD) * 2.0 * math.pi / N_HEAD


def head_bin(theta: float) -> int:
    return int(round(theta / (2.0 * math.pi / N_HEAD))) % N_HEAD


def _box_kernel(theta: float, half_l: float, half_w: float) -> np.ndarray:
    m = int(math.ceil((math.hypot(half_l, half_w) + GROW_BODY) / RES)) + 1
    ax = np.arange(-m, m + 1) * RES
    X, Y = np.meshgrid(ax, ax)                 # rows are y, columns x
    c, s = math.cos(theta), math.sin(theta)
    u = X * c + Y * s
    v = -X * s + Y * c
    return ((np.abs(u) <= half_l + GROW_BODY) & (np.abs(v) <= half_w + GROW_BODY)).astype(np.float32)


def _disc_kernel(r: float) -> np.ndarray:
    m = int(math.ceil((r + GROW_BODY) / RES)) + 1
    ax = np.arange(-m, m + 1) * RES
    X, Y = np.meshgrid(ax, ax)
    return (np.hypot(X, Y) <= r + GROW_BODY).astype(np.float32)


class Planner:
    """One layout's configuration space and its search."""

    def __init__(self, layout):
        self.layout = layout
        self.target = layout.target.shape()
        obstacles = [p.shape() for p in layout.objects if not p.spec.crossable]
        obstacles.append(self.target)
        self.pad = int(math.ceil((PIVOT_R + GROW_BODY) / RES)) + 2
        self.nx = int(round(layout.width_m / RES))
        self.ny = int(round(layout.depth_m / RES))
        W, H = self.nx + 2 * self.pad, self.ny + 2 * self.pad
        occ = np.ones((H, W), dtype=np.float32)            # walls everywhere ...
        occ[self.pad:self.pad + self.ny, self.pad:self.pad + self.nx] = 0.0   # ... but the floor
        xs = (np.arange(W) - self.pad + 0.5) * RES
        ys = (np.arange(H) - self.pad + 0.5) * RES
        for s in obstacles:
            x0, y0, x1, y1 = geo.bbox(s)
            i0 = max(0, int((x0 - GROW) / RES) + self.pad - 1)
            i1 = min(W, int((x1 + GROW) / RES) + self.pad + 2)
            j0 = max(0, int((y0 - GROW) / RES) + self.pad - 1)
            j1 = min(H, int((y1 + GROW) / RES) + self.pad + 2)
            X, Y = np.meshgrid(xs[i0:i1], ys[j0:j1])
            if isinstance(s, geo.Disc):
                hit = np.hypot(X - s.cx, Y - s.cy) <= s.r + GROW
            else:
                # A convex polygon grown by GROW: inside every edge's line
                # moved out by GROW (a little more than the rounded grow).
                hit = np.ones(X.shape, dtype=bool)
                pts = s.pts
                cx = sum(p[0] for p in pts) / len(pts)
                cy = sum(p[1] for p in pts) / len(pts)
                for a, b in zip(pts, pts[1:] + pts[:1]):
                    ex, ey = b[0] - a[0], b[1] - a[1]
                    n = math.hypot(ex, ey)
                    nx_, ny_ = ey / n, -ex / n
                    if (cx - a[0]) * nx_ + (cy - a[1]) * ny_ > 0:   # point outward
                        nx_, ny_ = -nx_, -ny_
                    hit &= (X - a[0]) * nx_ + (Y - a[1]) * ny_ <= GROW
            occ[j0:j1, i0:i1] = np.maximum(occ[j0:j1, i0:i1], hit.astype(np.float32))
        self.W, self.H = W, H
        self.free = []
        anyfree = np.zeros((H, W), dtype=bool)
        for k in range(N_HEAD):
            hit = fftconvolve(occ, _box_kernel(head_angle(k), HALF_L, HALF_W), mode="same")
            ok = hit < 0.5
            anyfree |= ok
            self.free.append(ok.tobytes())
        hit = fftconvolve(occ, _disc_kernel(PIVOT_R), mode="same")
        self.pivot_free = (hit < 0.5).tobytes()
        self._prims = [self._primitives(k) for k in range(N_HEAD)]
        self._field = self._to_goal(anyfree)

    def _to_goal(self, anyfree: np.ndarray) -> np.ndarray:
        """The search's heuristic: on a 2 cm grid, the 8-connected distance
        to where arrival could hold, through cells free at SOME heading (a
        relaxation of the real problem, so never longer than a real path
        once scaled by the octile bound below)."""
        F = FIELD_CELLS
        H2, W2 = self.H // F, self.W // F
        f = anyfree[:H2 * F, :W2 * F].reshape(H2, F, W2, F).any(axis=(1, 3))
        xs = (np.arange(W2) * F + F / 2.0 - self.pad) * RES
        ys = (np.arange(H2) * F + F / 2.0 - self.pad) * RES
        X, Y = np.meshgrid(xs, ys)
        t = self.target
        if isinstance(t, geo.Disc):
            d = np.hypot(X - t.cx, Y - t.cy) - t.r
        else:
            cx, cy = _centre(t)
            (ax, ay), (bx, by), (qx, qy) = t.pts[0], t.pts[1], t.pts[2]
            half_l = math.hypot(bx - ax, by - ay) / 2.0
            half_w = math.hypot(qx - bx, qy - by) / 2.0
            ux, uy = (ax - bx) / (2 * half_l), (ay - by) / (2 * half_l)
            u = (X - cx) * ux + (Y - cy) * uy
            v = -(X - cx) * uy + (Y - cy) * ux
            d = np.hypot(np.maximum(np.abs(u) - half_l, 0), np.maximum(np.abs(v) - half_w, 0))
        goal = f & (d <= GOAL_RANGE_M + LIDAR_X_M + RES * F)
        idx = np.arange(H2 * W2).reshape(H2, W2)
        rows, cols, wts = [], [], []
        for dj, di in ((0, 1), (1, 0), (1, 1), (1, -1)):
            j1 = H2 - dj
            c0, c1 = max(0, -di), W2 - max(0, di)
            a, b = f[0:j1, c0:c1], f[dj:j1 + dj, c0 + di:c1 + di]
            m = a & b
            rows.append(idx[0:j1, c0:c1][m])
            cols.append(idx[dj:j1 + dj, c0 + di:c1 + di][m])
            wts.append(np.full(int(m.sum()), F * RES * (math.sqrt(2) if di and dj else 1.0)))
        from scipy.sparse import coo_matrix
        from scipy.sparse.csgraph import dijkstra
        g = coo_matrix((np.concatenate(wts), (np.concatenate(rows), np.concatenate(cols))),
                       shape=(H2 * W2, H2 * W2)).tocsr()
        # The straight-line part, from each field cell to the target's
        # extent, less what arrival allows: exact in the open, where the
        # 8-connected one is up to 8 % long and had to be scaled down.
        self._straight = (d - (GOAL_RANGE_M + LIDAR_X_M) - F * RES).ravel()
        sources = idx[goal]
        if not len(sources):
            return np.full(H2 * W2, np.inf)
        return dijkstra(g, directed=False, indices=sources, min_only=True)

    # ---------- lookups ----------

    def _index(self, x: float, y: float) -> int:
        i = int(math.floor(x / RES)) + self.pad
        j = int(math.floor(y / RES)) + self.pad
        if not (0 <= i < self.W and 0 <= j < self.H):
            return -1
        return j * self.W + i

    def pose_free(self, x: float, y: float, k: int) -> bool:
        idx = self._index(x, y)
        return idx >= 0 and self.free[k % N_HEAD][idx] == 1

    def can_pivot(self, x: float, y: float) -> bool:
        idx = self._index(x, y)
        return idx >= 0 and self.pivot_free[idx] == 1

    def at_goal(self, x: float, y: float, k: int) -> bool:
        th = head_angle(k)
        lx, ly = x + LIDAR_X_M * math.cos(th), y + LIDAR_X_M * math.sin(th)
        if geo.point_dist(lx, ly, self.target) > GOAL_RANGE_M:
            return False
        tx, ty = _centre(self.target)
        off = math.atan2(ty - y, tx - x) - th
        off = (off + math.pi) % (2 * math.pi) - math.pi
        return abs(math.degrees(off)) <= GOAL_BEARING_DEG

    # ---------- the search ----------

    @staticmethod
    def _primitives(k: int) -> list:
        """(dx, dy, k', length, [(sx, sy, k_sample), ...]) from heading k."""
        out = []
        n = int(round(STEP / SAMPLE_M))
        for sign in (1, -1):
            th = head_angle(k)
            samples = [(sign * STEP * i / n * math.cos(th), sign * STEP * i / n * math.sin(th), k)
                       for i in range(1, n + 1)]
            out.append((samples[-1][0], samples[-1][1], k, STEP, samples))
            for dk in (1, -1):
                k2 = (k + dk) % N_HEAD
                mid = th + dk * math.pi / N_HEAD          # the chord's heading
                samples = []
                for i in range(1, n + 1):
                    d = sign * STEP * i / n
                    samples.append((d * math.cos(mid), d * math.sin(mid), k if i * 2 <= n else k2))
                samples.append((samples[-1][0], samples[-1][1], k))      # both ends at both bins
                samples.append((samples[-2][0], samples[-2][1], k2))
                out.append((samples[-1][0], samples[-1][1], k2, STEP, samples))
        return out

    exhausted = False                 # the last solve ran out of MAX_EXPANSIONS
    expanded = 0                      # the last solve's expansions

    def solve(self, start=None):
        """The cheapest path, as a list of (x, y, theta) poses, or None. Its
        cost is its translation plus PIVOT_COST a bin pivoted, so a pivot is
        never free; its length (`path_length_m`, the path ratio's
        denominator) counts translation only."""
        sx, sy, syaw = start if start is not None else self.layout.start
        k0 = head_bin(math.radians(syaw))
        self.exhausted, self.expanded = False, 0
        if not self.pose_free(sx, sy, k0):
            return None

        field, straight = self._field, self._straight
        W2, pad, F = self.W // FIELD_CELLS, self.pad, FIELD_CELLS
        H2 = self.H // FIELD_CELLS

        def h(x, y):
            i = (int(math.floor(x / RES)) + pad) // F
            j = (int(math.floor(y / RES)) + pad) // F
            if not (0 <= i < W2 and 0 <= j < H2):
                return math.inf
            n = j * W2 + i
            # The octile bound and two field cells of slack keep both
            # admissible; the larger is the better guess.
            return max(0.0, straight[n] - F * RES, field[n] / OCTILE - 2 * F * RES)

        if not math.isfinite(h(sx, sy)):
            return None

        def key(x, y, k):
            return (int(round(x / KEY_M)), int(round(y / KEY_M)), k)

        # Every node keeps the exact pose it was reached at and its parent
        # node, so each edge of a returned path is the move that was checked
        # from that pose (review: overwriting a key's pose stitched a path
        # from moves checked elsewhere). A key is expanded once, by its
        # cheapest node.
        nodes = [(sx, sy, k0, -1)]
        best = {key(sx, sy, k0): 0.0}
        closed = set()
        # Ties go to the deeper state (-g), which keeps a plateau of equal f
        # from being expanded wide; the cheapest path is unchanged.
        heap = [(h(sx, sy), 0.0, 0, 0.0)]
        free, W, pad = self.free, self.W, self.pad
        inv = 1.0 / RES
        while heap:
            f, _, nid, g = heapq.heappop(heap)
            x, y, k, _ = nodes[nid]
            kk = key(x, y, k)
            if kk in closed:
                continue
            closed.add(kk)
            if self.at_goal(x, y, k):
                return self._path(nid, nodes)
            self.expanded += 1
            if self.expanded > MAX_EXPANSIONS:
                self.exhausted = True       # out of budget: not "no path"
                return None
            moves = []
            for dx, dy, k2, cost, samples in self._prims[k]:
                ok = True
                for ox, oy, ks in samples:
                    i = int(math.floor((x + ox) * inv)) + pad
                    j = int(math.floor((y + oy) * inv)) + pad
                    if not (0 <= i < W and 0 <= j < self.H) or free[ks][j * W + i] != 1:
                        ok = False
                        break
                if ok:
                    moves.append((x + dx, y + dy, k2, cost))
            if self.can_pivot(x, y):
                for dk in (1, -1):
                    k2 = (k + dk) % N_HEAD
                    # The grown box's corners reach a little past the grown
                    # circle (review): the new heading must be free too.
                    if self.pose_free(x, y, k2):
                        moves.append((x, y, k2, PIVOT_COST))
            for nx_, ny_, k2, cost in moves:
                nk = key(nx_, ny_, k2)
                if nk in closed:
                    continue
                ng = g + cost
                if ng < best.get(nk, math.inf) - 1e-12:
                    best[nk] = ng
                    nodes.append((nx_, ny_, k2, nid))
                    heapq.heappush(heap, (round(ng + h(nx_, ny_), 9), -ng, len(nodes) - 1, ng))
        return None

    @staticmethod
    def _path(nid, nodes) -> list:
        out = []
        while nid >= 0:
            x, y, k, nid = nodes[nid]
            out.append((x, y, head_angle(k)))
        return out[::-1]


def _centre(s) -> tuple:
    if isinstance(s, geo.Disc):
        return (s.cx, s.cy)
    return (sum(p[0] for p in s.pts) / len(s.pts), sum(p[1] for p in s.pts) / len(s.pts))


def path_length_m(path) -> float:
    """Translation only: a pivot adds nothing."""
    if not path:
        return math.nan
    return sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(path, path[1:]))


def solve(layout):
    """The layout's cheapest path, or None when it has none."""
    return Planner(layout).solve()
