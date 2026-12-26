# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
frontier.py -- where to look next on a map the robot is still drawing
(PLAN-ros-alignment.md 3.31). Pure functions over `WorldInterface.get_map()`'s
grid, plus the retry rule the explore policy and the stuck detector share.

**A frontier is seen floor next to unknown** -- the edge of what the robot
knows: a doorway into an unseen room, the end of a hallway, the far side of
a sofa. Frontiers always lie on the SEEN side, so nav2 can always be asked
to go to one; the lidar then sweeps past it and the map grows.

**Goals are chosen on KNOWN floor with room for the chassis.** A goal is a
free cell at least `clearance_m` from anything occupied, reached from the
robot through such cells -- a cheap stand-in for nav2's own inflated
costmap, so a frontier nav2 would certainly refuse is not offered to it. It
is deliberately not nav2's planner: when the two disagree, nav2 aborts, and
the retry rule below is what handles it.

**The retry rule** (`RetryBook`) is the same for a frontier nav2 could not
reach and for a mission the safety layer keeps refusing: set it aside for a
cooldown, let the world change, try again, and give up only after `limit`
failures at different times. A person standing in a doorway makes a room
unreachable for a minute; a wall does it for ever. Only time tells them
apart, so the rule spends time, not a verdict.
"""

import math
from collections import deque
from dataclasses import dataclass, field
from typing import Callable, Optional

import numpy as np

from world.interface import CELL_FREE, CELL_OCCUPIED, CELL_UNKNOWN

# 3.31's numbers, confirmed by the user before building.
RETRY_COOLDOWN_S = 30.0
RETRY_LIMIT = 3
# 3.172 F3: failures at a place before later missions on the saved map set it
# aside, and for how many missions (a person in the way, a chair since moved).
SET_ASIDE_MIN_FAILURES = 2
SET_ASIDE_MISSIONS = 3
# A failure at one place covers its neighbourhood: nav2 aborting on a
# doorway says nothing about a frontier 3 m away, and everything about one
# 20 cm along the same edge.
RETRY_RADIUS_M = 0.6
# A frontier shorter than this is a sliver of unknown, not worth a goal: its
# length is its cells' count times the map's resolution, an edge of what the
# map has not seen, not a gap the body passes. Not the body's (3.325):
# whether the body fits through to a frontier is `reach(..., pass_m)`'s
# question (3.316), asked of every goal.
MIN_FRONTIER_M = 0.25
# Room for the chassis around a goal: its half-diagonal (the turning circle;
# the Rover's 0.171 m) plus GOAL_MARGIN_M, rounded up to the centimetre, so
# nav2's inflated costmap does not reject the goal outright (3.31: the Rover's
# 0.22 m). Room to PASS through on the way: the half-width (the Rover's
# 0.1155 m) plus PASS_MARGIN_M, rounded up (the Rover's 0.15 m). Lower than a
# goal's, because a doorway is somewhere to go through, not to stop in -- and
# nav2, not this, decides whether it really can. With one clearance for both,
# the furnished home's 0.6 m den door (narrower still on SLAM's thick walls)
# read as a wall and the den was never mapped. 3.316: both are the body's
# (`goal_clearance_m`, `pass_clearance_m` of its footprint), no longer the
# Rover's numbers; the margins are not body facts.
GOAL_MARGIN_M = 0.04
PASS_MARGIN_M = 0.03
# Larger frontiers are worth a longer drive: a whole unseen room against a
# sliver behind a chair.
SIZE_WEIGHT = 1.0
# A frontier longer than this is cut into pieces. On a real SLAM map the
# whole edge of what the lidar reached is ONE connected frontier, tens of
# metres long (27.7 m on the scaled house's first scan), and its middle
# lands on the robot -- the first live run sent 50 goals and travelled 0 m.
MAX_FRONTIER_M = 1.5
# A goal this close is no goal: the lidar already covers it.
MIN_GOAL_M = 0.4


def _ceil_cm(m: float) -> float:
    """Up to the next whole centimetre, after rounding to a micrometre so a
    sum's binary noise never pushes a whole centimetre up one (as
    `brain.explore.zone_grow_m`)."""
    return math.ceil(round(m * 100.0, 6)) / 100.0


def goal_clearance_m(footprint) -> float:
    """3.316: the room a goal keeps -- the footprint's half-diagonal plus
    GOAL_MARGIN_M, up to the centimetre (the Rover's 0.22 m, 3.31's)."""
    return _ceil_cm(math.hypot(footprint.length_m, footprint.width_m) / 2 + GOAL_MARGIN_M)


def pass_clearance_m(footprint) -> float:
    """3.316: the room a path passes through -- the footprint's half-width
    plus PASS_MARGIN_M, up to the centimetre (the Rover's 0.15 m)."""
    return _ceil_cm(footprint.width_m / 2 + PASS_MARGIN_M)



@dataclass
class Frontier:
    cells: list                 # (col, row) frontier cells
    goal: tuple                 # (x_m, y_m) a reachable free point near it
    distance_m: float           # path length from the robot to `goal`
    size_m: float               # the frontier's length

    @property
    def score(self) -> float:
        return self.distance_m - SIZE_WEIGHT * self.size_m


def _cell_of(m: dict, x_m: float, y_m: float) -> tuple:
    res = m["resolution_m"]
    return (int(math.floor((x_m - m["origin_x_m"]) / res)),
            int(math.floor((y_m - m["origin_y_m"]) / res)))


def _centre(m: dict, c: tuple) -> tuple:
    res = m["resolution_m"]
    return (m["origin_x_m"] + (c[0] + 0.5) * res, m["origin_y_m"] + (c[1] + 0.5) * res)


# 3.77: the grid passes run in numpy and give exactly what the pure-Python
# versions they replaced gave (`tests/frontier_reference.py` keeps those, and
# `tests/test_frontier_fast.py` compares the two on live SLAM maps). Where an
# order or a tie decides an answer, the old order is kept on purpose.

# Neighbours in the order every loop here has always visited them: dx outer,
# dy inner. A cell's BFS parent, and so its path length, depends on it.
_OFFSETS = tuple((dx, dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1) if dx or dy)
_DIAG = math.sqrt(2)


def _grid(m: dict) -> np.ndarray:
    # fromiter: twice as fast as asarray from a list on the Jetson (2.5 vs 5.2 ms).
    n = m["height"] * m["width"]
    return np.fromiter(m["cells"], dtype=np.int8, count=n).reshape(m["height"], m["width"])


def _clearance_grid(cells: np.ndarray, radius_cells: int) -> np.ndarray:
    """Chebyshev distance (in cells) from every cell to the nearest occupied
    one, capped at `radius_cells`: grow the occupied set one ring at a time.
    Chebyshev never exceeds Euclidean, so "at least r" here is at least r."""
    occ = cells == CELL_OCCUPIED
    dist = np.full(cells.shape, radius_cells, dtype=np.int32)
    dist[occ] = 0
    cur = occ
    for d in range(1, radius_cells):
        grown = cur.copy()                      # one ring: rows, then columns
        grown[1:] |= cur[:-1]
        grown[:-1] |= cur[1:]
        tall = grown.copy()
        grown[:, 1:] |= tall[:, :-1]
        grown[:, :-1] |= tall[:, 1:]
        dist[grown & ~cur] = d
        cur = grown
    return dist


class _Occupied:
    """Box counts of occupied cells: `clear(k)` is `_clearance_grid(...) >= k`
    (nothing occupied within Chebyshev distance k - 1), and `at(x, y, cap)`
    one cell's value, without growing the occupied set ring by ring."""

    def __init__(self, cells: np.ndarray):
        self.occ = (cells == CELL_OCCUPIED)[None]
        self.h, self.w = cells.shape

    def clear(self, k: int) -> np.ndarray:
        if k <= 0:
            return np.ones((self.h, self.w), dtype=bool)
        return ~_box_any_stack(self.occ, k - 1)[0]

    def at(self, x: int, y: int, cap: int) -> int:
        """The least Chebyshev distance from (x, y) to an occupied cell, or
        `cap` if none is nearer: the smallest box round it holding one."""
        if cap <= 0:
            return cap
        r = cap - 1
        y0, x0 = max(0, y - r), max(0, x - r)
        oy, ox = np.nonzero(self.occ[0, y0:y + r + 1, x0:x + r + 1])
        if not oy.size:
            return cap
        return int(np.maximum(np.abs(oy + y0 - y), np.abs(ox + x0 - x)).min())


def _clearance(m: dict, radius_cells: int) -> list:
    """`_clearance_grid` over a map, as a flat row-major list."""
    return _clearance_grid(_grid(m), radius_cells).ravel().tolist()


def frontier_cells(m: dict, grid: Optional[np.ndarray] = None) -> set:
    """Free cells with an unknown 4-neighbour."""
    cells = _grid(m) if grid is None else grid
    unknown = np.pad(cells == CELL_UNKNOWN, 1)
    edge = (cells == CELL_FREE) & (unknown[1:-1, 2:] | unknown[1:-1, :-2]
                                   | unknown[2:, 1:-1] | unknown[:-2, 1:-1])
    ys, xs = np.nonzero(edge)
    # Inserted in row-major order, as the loop this replaced did: the set's
    # iteration order, and so `_clusters`' order, depends on it.
    return set(zip(xs.tolist(), ys.tolist()))


def _clusters(cells: set, seed: Optional[tuple] = None) -> list:
    """8-connected groups, in exactly the order the set-popping version
    found them: a cluster is seeded by its first cell in the set's own
    iteration order (what `set.pop()` returns, since its finger only moves
    forward), and grown depth-first in `_OFFSETS` order. Flat indices on a
    grid padded by one cell stand in for tuples, so no bounds checks."""
    left = set(cells)
    if not left:
        return []
    order = list(left)
    if seed is not None:        # one group, grown from `seed`
        order.remove(seed)
        order.insert(0, seed)
    w = max(x for x, _ in order) + 3
    h = max(y for _, y in order) + 3
    lo_x = min(x for x, _ in order)
    lo_y = min(y for _, y in order)
    w, h = w - lo_x, h - lo_y
    member = bytearray(w * h)
    flat = [(y - lo_y + 1) * w + (x - lo_x + 1) for x, y in order]
    for p in flat:
        member[p] = 1
    offs = [dy * w + dx for dx in (-1, 0, 1) for dy in (-1, 0, 1)]
    groups = []
    for p in flat:
        if not member[p]:
            continue
        member[p] = 0
        group, stack = [p], [p]
        while stack:
            c = stack.pop()
            for o in offs:
                n = c + o
                if member[n]:
                    member[n] = 0
                    group.append(n)
                    stack.append(n)
        groups.append([(n % w - 1 + lo_x, n // w - 1 + lo_y) for n in group])
    return groups


class Reach:
    """Where the robot can stop, and how far each place is along the BFS
    tree from it: `order` (flat cell indices, in BFS order) and `dist` (path
    length in cells). `steps` is the same as the dict `reachable` returns,
    built on first use. Compute it once per decision and pass it to
    `find_frontiers` and `find_view_gaps` (3.77). `pass_need` (3.316): the
    clearance in cells it was walked with, so a reach built for one body's
    pass clearance is never used for another's (None: not recorded)."""

    def __init__(self, w: int, h: int, start: Optional[tuple], need: int,
                 order=None, dist=None, grid=None, pass_need: Optional[int] = None):
        self.w, self.h, self.start, self.need = w, h, start, need
        self.pass_need = pass_need
        self.grid = grid                # the map's cells as an (h, w) array
        self.order = order if order is not None else np.zeros(0, dtype=np.int64)
        self.dist = dist if dist is not None else np.zeros(0)
        self._steps = None
        self._dense = None

    def __len__(self) -> int:
        return int(self.order.size)

    @property
    def steps(self) -> dict:
        if self._steps is None:
            w = self.w
            self._steps = {(i % w, i // w): d
                           for i, d in zip(self.order.tolist(), self.dist.tolist())}
        return self._steps

    @property
    def dense(self) -> np.ndarray:
        """Path length per cell (h x w), NaN where the robot cannot stop."""
        if self._dense is None:
            d = np.full(self.w * self.h, np.nan)
            d[self.order] = self.dist
            self._dense = d.reshape(self.h, self.w)
        return self._dense


def reach(m: dict, x_m: float, y_m: float, clearance_m: float, pass_m: float) -> Reach:
    """`reachable`'s answer as a `Reach`. The BFS runs one level at a time:
    a level's neighbours are generated in queue order (parent, then
    `_OFFSETS`), and the first occurrence of each new cell wins -- which is
    exactly the parent the one-cell-at-a-time queue gave it, and the next
    level's queue order. Path lengths are therefore the same BFS-tree
    lengths (not shortest paths), to the bit. (Measured on the Jetson, this
    beat a pure-Python queue, 30 vs 49 ms, and a sort-free variant keeping
    each cell's least-ranked parent, 38 ms; 3.130's running minimum beats
    3.77's `np.unique` per level, 16.5 vs 19.3 ms p50.) `clearance_m` and
    `pass_m` are the body's (`goal_clearance_m`, `pass_clearance_m`, or
    explore's leave clearance; 3.316: no default, so no caller gets the
    Rover's by leaving one out)."""
    if not m.get("usable") or not m.get("resolution_m"):
        return Reach(0, 0, None, 1)
    res, w, h = m["resolution_m"], m["width"], m["height"]
    need = max(1, int(math.ceil(clearance_m / res)))
    cells = _grid(m)
    occupied = _Occupied(cells)
    goal_need = need
    need = max(1, min(need, int(math.ceil(pass_m / res))))
    start = _cell_of(m, x_m, y_m)
    if not (0 <= start[0] < w and 0 <= start[1] < h):
        return Reach(w, h, None, need, pass_need=need)
    # A robot parked closer to a wall than `clearance_m` (normal: its
    # half-width is 11.5 cm) must still be able to leave, so cells as clear
    # as the one it stands in count too -- never anything nearer an
    # obstacle than where it already is.
    floor = max(1, min(need, occupied.at(start[0], start[1], goal_need + 1)))
    pw = w + 2                      # padded: the border is never safe
    safe = np.zeros((h + 2, pw), dtype=bool)
    safe[1:-1, 1:-1] = (cells == CELL_FREE) & occupied.clear(floor)
    open_ = safe.ravel()                # safe and not yet reached
    offs = np.array([dy * pw + dx for dx, dy in _OFFSETS], dtype=np.int64)
    cost = np.array([_DIAG if dx and dy else 1.0 for dx, dy in _OFFSETS])
    s = (start[1] + 1) * pw + start[0] + 1
    open_[s] = False
    level, ld = np.array([s], dtype=np.int64), np.zeros(1)
    orders, dists = [level], [ld]
    # 3.130: each new cell's first occurrence in the level's neighbour list
    # (its position `i`: parent i // k, offset i % k) found by a running
    # minimum per cell, not a sort; `stamp` is reset after each level.
    none = np.iinfo(np.int64).max
    stamp = np.full(open_.size, none, dtype=np.int64)
    while True:
        cand = (level[:, None] + offs).ravel()
        at = np.flatnonzero(open_[cand])
        if not at.size:
            break
        cand = cand[at]
        np.minimum.at(stamp, cand, at)
        first = stamp[cand] == at
        stamp[cand] = none
        level, at = cand[first], at[first]
        ld = ld[at // offs.size] + cost[at % offs.size]
        open_[level] = False
        orders.append(level)
        dists.append(ld)
    p = np.concatenate(orders)
    d = np.concatenate(dists)
    flat = (p // pw - 1) * w + (p % pw - 1)
    stop = occupied.clear(goal_need).ravel()[flat]
    return Reach(w, h, start, goal_need, flat[stop], d[stop], grid=cells, pass_need=need)


def _reach_for(m: dict, x_m: float, y_m: float, clearance_m: float,
               given: Optional[Reach], pass_m: Optional[float] = None) -> Reach:
    """`given` if it was built for this pose and clearance (and, when both
    say, this pass clearance: 3.316), else a fresh one. A Reach from another
    pose or clearance would silently change the answer, so it is refused
    rather than used. With no `given`, `pass_m` is required."""
    if given is None:
        if pass_m is None:
            raise ValueError("a reach is built with the body's pass clearance (pass_m)")
        return reach(m, x_m, y_m, clearance_m, pass_m)
    if m.get("usable") and m.get("resolution_m"):
        need = max(1, int(math.ceil(clearance_m / m["resolution_m"])))
        start = _cell_of(m, x_m, y_m)
        if given.start is not None and (given.start != start or given.need != need
                                        or (given.w, given.h) != (m["width"], m["height"])):
            raise ValueError("reach_map was built for another pose, clearance or map")
        if pass_m is not None and given.pass_need is not None and given.start is not None \
                and given.pass_need != max(1, min(need, int(math.ceil(pass_m / m["resolution_m"])))):
            raise ValueError("reach_map was built for another pass clearance")
    return given


def reachable(m: dict, x_m: float, y_m: float, clearance_m: float, pass_m: float) -> tuple:
    """(steps, start, need): path length in cells from the robot to every
    free cell it can get to, walking through cells with `pass_m` of room;
    only cells with `clearance_m` of room -- somewhere to STOP -- are kept.
    Empty on an unusable map or a robot off it."""
    r = reach(m, x_m, y_m, clearance_m, pass_m)
    return r.steps, r.start, r.need


def _split(group: list, max_cells: int) -> list:
    """Cut a long frontier into pieces of at most `max_cells`, in the order
    a walk along it visits them (a BFS from one end), so each piece is a
    stretch of the edge rather than a scatter across it."""
    if len(group) <= max_cells:
        return [group]
    start = min(group, key=lambda c: (c[0] + c[1], c))
    # Flat integers stand in for (x, y), offset so a neighbour never wraps.
    lo_x = min(c[0] for c in group) - 1
    lo_y = min(c[1] for c in group) - 1
    w = max(c[0] for c in group) - lo_x + 2
    h = max(c[1] for c in group) - lo_y + 2
    # 1 marks a cell of the group not yet queued (3.130: one flat byte per
    # cell, in place of two sets; the same visits in the same order).
    left = bytearray(w * h)
    for x, y in group:
        left[(x - lo_x) + (y - lo_y) * w] = 1
    offs = [dx + dy * w for dx in (-1, 0, 1) for dy in (-1, 0, 1)]
    s = (start[0] - lo_x) + (start[1] - lo_y) * w
    left[s] = 0
    order, q = [], deque([s])
    while q:
        c = q.popleft()
        order.append(c)
        for o in offs:
            n = c + o
            if left[n]:
                left[n] = 0
                q.append(n)
    order = [(c % w + lo_x, c // w + lo_y) for c in order]
    return [order[i:i + max_cells] for i in range(0, len(order), max_cells)]


def _window_any(a: np.ndarray, n: int) -> np.ndarray:
    """Along the last axis: True where any of `n` consecutive cells is,
    one output per full window (3.130: two overlapping power-of-two blocks,
    each built by doubling, in place of running sums -- the same mask)."""
    k = 1
    while 2 * k <= n:
        a = a[..., :-k] | a[..., k:]            # each cell: the k from it
        k *= 2
    out = a.shape[-1] - (n - k)
    return a[..., :out] | a[..., n - k:n - k + out]


def _box_any_stack(mark: np.ndarray, r: int) -> np.ndarray:
    """For a stack of masks (P, H, W): True where some set cell lies within
    Chebyshev distance `r` in the same mask. (3.77's running sums kept int16
    counts, which wrap for r >= 91; callers use about the clearance in cells,
    ~7, where the two agree exactly.)"""
    if r <= 0:
        return mark != 0
    rows = _window_any(np.pad(mark, ((0, 0), (0, 0), (r, r))), 2 * r + 1)
    cols = np.swapaxes(np.pad(rows, ((0, 0), (r, r), (0, 0))), 1, 2)
    return np.swapaxes(_window_any(cols, 2 * r + 1), 1, 2)


# Pieces are boxed in batches of similar size, so a long piece does not
# make every box in the stack long.
_BOX_STEP = 32


def _goals_for(pieces: list, middles: list, dense: np.ndarray, eligible: np.ndarray,
               reach_cells: int) -> list:
    """For each frontier piece, the reachable cell nearest its middle (then
    nearest the robot) within `reach_cells` of one of its cells, or None --
    the first such cell in the old search's order (frontier cell, dx, dy)
    when two tie. Pieces of similar size share one stack of boxes; numpy
    shortlists, Python decides."""
    if not pieces:
        return []
    r = reach_cells
    lens = np.array([len(g) for g in pieces])
    total = int(lens.sum())
    gx = np.fromiter((c[0] for g in pieces for c in g), dtype=np.int64, count=total)
    gy = np.fromiter((c[1] for g in pieces for c in g), dtype=np.int64, count=total)
    starts = np.concatenate([[0], np.cumsum(lens)[:-1]])
    lo_x, lo_y = np.minimum.reduceat(gx, starts), np.minimum.reduceat(gy, starts)
    span_x = np.maximum.reduceat(gx, starts) - lo_x
    span_y = np.maximum.reduceat(gy, starts) - lo_y
    bucket = (span_x // _BOX_STEP) * 1000 + span_y // _BOX_STEP
    mx = np.array([p[0] for p in middles])
    my = np.array([p[1] for p in middles])
    # Eligible cells with a margin wider than any box, so a box is a slice.
    pad = int(max(span_x.max(), span_y.max())) + 2 * r + 2
    h, w = eligible.shape
    padded = np.zeros((h + 2 * pad, w + 2 * pad), dtype=bool)
    padded[pad:pad + h, pad:pad + w] = eligible
    found = {}
    for b in np.unique(bucket).tolist():
        ks = np.flatnonzero(bucket == b)
        cell = np.concatenate([np.arange(starts[k], starts[k] + lens[k]) for k in ks.tolist()])
        _shortlist(ks, np.repeat(np.arange(ks.size), lens[ks]), gx[cell], gy[cell],
                   lo_x[ks] - r, lo_y[ks] - r, int(span_x[ks].max()), int(span_y[ks].max()),
                   mx[ks], my[ks], padded, pad, r, found)
    out = []
    for k, group in enumerate(pieces):
        if k not in found:
            out.append(None)
            continue
        px, py = middles[k]
        keys = [((math.hypot(n[0] - px, n[1] - py), float(dense[n[1], n[0]])), n)
                for n in found[k]]
        best = min(key for key, _ in keys)
        tied = [n for key, n in keys if key == best]
        if len(tied) > 1:
            def first_visit(n, group=group):
                for i, (fx, fy) in enumerate(group):
                    dx, dy = n[0] - fx, n[1] - fy
                    if abs(dx) <= r and abs(dy) <= r:
                        return (i, dx, dy)
            tied.sort(key=first_visit)
        out.append(tied[0])
    return out


def _shortlist(ids, pid, gx, gy, x0, y0, span_x: int, span_y: int, mx, my,
               padded: np.ndarray, pad: int, r: int, found: dict) -> None:
    """`_goals_for`'s numpy half for one batch of pieces (`ids`, their cells
    `gx`/`gy` tagged by batch position `pid`, boxes from `x0`/`y0`; `padded`
    the eligible cells with a `pad` margin): into `found[id]`, every
    eligible cell near the piece whose distance to its middle may round to
    the least."""
    bx, by = span_x + 2 * r + 1, span_y + 2 * r + 1
    mark = np.zeros((ids.size, by, bx), dtype=bool)
    mark[pid, gy - y0[pid], gx - x0[pid]] = True
    el = np.stack([padded[y + pad:y + pad + by, x + pad:x + pad + bx]
                   for x, y in zip(x0.tolist(), y0.tolist())])
    ok = _box_any_stack(mark, r) & el
    dx2 = (x0[:, None] + np.arange(bx) - mx[:, None]) ** 2
    dy2 = (y0[:, None] + np.arange(by) - my[:, None]) ** 2
    # Only the cells that qualify are scored (3.130), piece by piece in
    # C order, as `np.nonzero` over the whole stack listed them.
    k, yy, xx = np.nonzero(ok)
    if not k.size:
        return
    sq = dx2[k, xx] + dy2[k, yy]
    at = np.flatnonzero(np.diff(k, prepend=-1))       # each piece's first
    least = np.repeat(np.minimum.reduceat(sq, at), np.diff(np.append(at, k.size)))
    short = sq <= least * (1 + 1e-9) + 1e-12
    for k, yy, xx in zip(*(a[short].tolist() for a in (k, yy, xx))):
        found.setdefault(int(ids[k]), []).append((int(x0[k]) + xx, int(y0[k]) + yy))


def find_frontiers(m: dict, x_m: float, y_m: float,
                   clearance_m: float,
                   min_size_m: float = MIN_FRONTIER_M,
                   reach_map: Optional[Reach] = None,
                   pass_m: Optional[float] = None) -> list:
    """Every reachable frontier on `m`, best first.

    Reachable means: some free cell with `clearance_m` of room lies within
    two clearances of the frontier and is connected to the robot through
    such cells. The goal is the reachable cell nearest the frontier's
    middle. An unusable map has no frontiers. `reach_map`, if given, is
    `reach(m, x_m, y_m, clearance_m, pass_m)` already computed; without
    one, `pass_m` (the body's) is required."""
    r = _reach_for(m, x_m, y_m, clearance_m, reach_map, pass_m)
    if r.start is None:
        return []
    res, need = m["resolution_m"], r.need
    out = []
    pieces = []
    for group in _clusters(frontier_cells(m, r.grid)):
        if len(group) * res < min_size_m:
            continue
        pieces.extend(_split(group, max(1, int(MAX_FRONTIER_M / res))))
    dense = r.dense
    with np.errstate(invalid="ignore"):
        eligible = dense * res >= MIN_GOAL_M          # NaN (not a stop) -> False
    middles = [(sum(c[0] for c in g) / len(g), sum(c[1] for c in g) / len(g)) for g in pieces]
    for group, goal_cell in zip(pieces, _goals_for(pieces, middles, dense, eligible, 2 * need)):
        if goal_cell is None:
            continue
        size_m = len(group) * res
        out.append(Frontier(cells=group, goal=_centre(m, goal_cell),
                            distance_m=float(dense[goal_cell[1], goal_cell[0]]) * res,
                            size_m=size_m))
    out.sort(key=lambda f: f.score)
    return out


def known_near(m: dict, x_m: float, y_m: float, radius_m: float) -> int:
    """How many cells within `radius_m` of a point are no longer unknown."""
    if not m.get("usable") or not m.get("resolution_m"):
        return 0
    res, w, h = m["resolution_m"], m["width"], m["height"]
    cx, cy = _cell_of(m, x_m, y_m)
    r = int(math.ceil(radius_m / res))
    n = 0
    for y in range(max(0, cy - r), min(h, cy + r + 1)):
        for x in range(max(0, cx - r), min(w, cx + r + 1)):
            if m["cells"][y * w + x] != CELL_UNKNOWN:
                n += 1
    return n


@dataclass
class _Entry:
    x_m: float
    y_m: float
    failures: int
    last_t: float
    known_at_failure: int = 0
    held: bool = False          # 3.260.H: at the limit by a wall press, one retry owed
    retried: bool = False       # 3.260.H: its one retry granted (never held again)


@dataclass
class RetryBook:
    """Places (or, with one entry at the origin, a whole mission) that failed,
    and when they may be tried again.

    A place is **cooling** for `cooldown_s` after a failure, **dropped**
    after `limit` failures, and comes back early when the map near it has
    grown by `early_growth` since it failed -- the world changed there, so
    the old verdict is stale."""

    cooldown_s: float = RETRY_COOLDOWN_S
    limit: int = RETRY_LIMIT
    radius_m: float = RETRY_RADIUS_M
    early_growth: float = 0.25
    entries: list = field(default_factory=list)
    # 3.172 F3: places carried from earlier missions on this saved map, [(x, y, age)]:
    # no frontier, view or room goal there. `available(approach=True)` ignores them.
    set_aside: list = field(default_factory=list)
    # 3.260.E: places whose goal ended pressing a confirmed drop edge, [(x, y)]:
    # no frontier, view or room goal there for the rest of the mission (not
    # carried: one press is not worth three missions; review). Kept apart from `entries` so a sighted target
    # near one is still approached (`available(approach=True)` ignores them).
    edge_aside: list = field(default_factory=list)
    # 3.260.L: places whose goal lay inside a lip mark, [(x, y, goal x, goal y)]:
    # no frontier, view or room goal there while a live mark covers the goal
    # (explore prunes the list, and checks an approach itself: the close-in at
    # a target sends no goal). Never charged.
    lip_aside: list = field(default_factory=list)
    lip_aside_m: float = 0.0
    # 3.260.H: with `wall_retry_m` set, a place charged to `limit` at a wall
    # press is HELD, not dropped: offered once more, past its cooldown, only
    # while the robot (`here`, set by explore each tick; None when unusable)
    # stands at least `wall_retry_m` from every wall-press end kept there
    # (`wall_ends`, [(x, y, end or None)]; an unknown end never qualifies).
    # None: the limit drops the place, as before.
    wall_retry_m: Optional[float] = None
    wall_ends: list = field(default_factory=list)
    here: Optional[tuple] = None

    def _near(self, x_m: float, y_m: float) -> Optional[_Entry]:
        for e in self.entries:
            if math.hypot(e.x_m - x_m, e.y_m - y_m) <= self.radius_m:
                return e
        return None

    def fail(self, x_m: float, y_m: float, now: float, known=0, wall: bool = False) -> int:
        """Record a failure; returns how many this place has now. `known` is
        the known-cell count around the place, or a callable giving it at a
        point -- measured at the ENTRY's own position, the one `available()`
        later compares against (3.76). 3.260.H: `wall`, the failure is a wall
        press; reaching `limit` with one holds the place for its one retry
        (with `wall_retry_m` set); any other failure there drops it."""
        e = self._near(x_m, y_m)
        if e is None:
            e = _Entry(x_m, y_m, 0, now)
            self.entries.append(e)
        e.failures += 1
        e.last_t = now
        e.known_at_failure = known(e.x_m, e.y_m) if callable(known) else known
        # Held only by the wall press that REACHES the limit (or one at a place
        # already held): a place dropped by anything else stays dropped (review).
        e.held = (self.wall_retry_m is not None and wall and not e.retried
                  and (e.failures == self.limit or e.held))
        return e.failures

    def note_wall_end(self, x_m: float, y_m: float, end: Optional[tuple]) -> None:
        """3.260.H: a wall press at this place ended with the robot at `end`
        (None: unknown), charged or not."""
        self.wall_ends.append((x_m, y_m, end))

    def held_at(self, x_m: float, y_m: float) -> bool:
        """3.260.H: is this place held for its one retry (whatever the robot's pose)?"""
        e = self._near(x_m, y_m)
        return e is not None and e.held

    def _far_enough(self, e: _Entry) -> bool:
        """3.260.H: the robot stands `wall_retry_m` from every wall-press end
        kept at the place; an unknown end or pose never qualifies."""
        if self.here is None:
            return False
        ends = [end for x, y, end in self.wall_ends
                if math.hypot(x - e.x_m, y - e.y_m) <= self.radius_m]
        return bool(ends) and all(end is not None and math.dist(self.here, end) >= self.wall_retry_m
                                  for end in ends)

    def spend_hold(self, x_m: float, y_m: float) -> bool:
        """3.260.H: a goal was sent to a held place: its one retry is spent
        (the place reads dropped from here on, whatever that goal does)."""
        e = self._near(x_m, y_m)
        if e is None or not e.held:
            return False
        e.held, e.retried = False, True
        return True

    def dropped(self, x_m: float, y_m: float) -> bool:
        e = self._near(x_m, y_m)
        return e is not None and e.failures >= self.limit

    def available(self, x_m: float, y_m: float, now: float,
                  known_now: Optional[Callable[[float, float], int]] = None,
                  approach: bool = False, held_ok: bool = True) -> bool:
        """May this place be tried now? `approach`: a target the robot has
        sighted, which a place set aside by an earlier mission never refuses.
        `held_ok` False: a held place (3.260.H) is not offered either -- for a
        goal whose send does not spend the hold (a `leave_zone`, review)."""
        if not approach and self.is_lip_aside(x_m, y_m):
            return False
        if not approach and (self.is_set_aside(x_m, y_m) or self.is_edge_aside(x_m, y_m)):
            return False
        e = self._near(x_m, y_m)
        if e is None:
            return True
        if e.failures >= self.limit:
            # 3.260.H: a held place, once, from far enough, past its cooldown.
            return (not approach and held_ok and e.held and now - e.last_t >= self.cooldown_s
                    and self._far_enough(e))
        if now - e.last_t >= self.cooldown_s:
            return True
        if known_now is not None and e.known_at_failure:
            grown = known_now(e.x_m, e.y_m) - e.known_at_failure
            return grown >= self.early_growth * e.known_at_failure
        return False

    def is_set_aside(self, x_m: float, y_m: float) -> bool:
        return any(math.hypot(x - x_m, y - y_m) <= self.radius_m for x, y, _ in self.set_aside)

    def edge_set_aside(self, x_m: float, y_m: float) -> bool:
        """3.260.E: set a place aside for its drop edge; False when one
        within `radius_m` already is."""
        if self.is_edge_aside(x_m, y_m):
            return False
        self.edge_aside.append((x_m, y_m))
        return True

    def is_lip_aside(self, x_m: float, y_m: float) -> bool:
        return any(math.hypot(x - x_m, y - y_m) <= self.lip_aside_m for x, y, _, _ in self.lip_aside)

    def forgive(self, x_m: float, y_m: float) -> None:
        """3.260.L: take one failure back (a goal with no plan round marks
        that are gone now); with none left the place is as if never tried."""
        e = self._near(x_m, y_m)
        if e is None:
            return
        e.failures -= 1
        if e.failures <= 0:
            self.entries.remove(e)

    def is_edge_aside(self, x_m: float, y_m: float) -> bool:
        return any(math.hypot(x - x_m, y - y_m) <= self.radius_m for x, y in self.edge_aside)

    def carry_out(self, min_failures: int, missions: int) -> list:
        """3.172 F3: what the next mission on this map sets aside, each with
        its age in missions. Failing here restarts a place's age; one carried
        in and not tried ages, and is let go at `missions`."""
        out = [{"x_m": e.x_m, "y_m": e.y_m, "age": 0}
               for e in self.entries if e.failures >= min_failures]
        for x, y, age in self.set_aside:
            if age + 1 < missions and not any(
                    math.hypot(x - o["x_m"], y - o["y_m"]) <= self.radius_m for o in out):
                out.append({"x_m": x, "y_m": y, "age": age + 1})
        return out

    def failures_near(self, x_m: float, y_m: float) -> int:
        """How often a goal near this place has failed (0 if never)."""
        e = self._near(x_m, y_m)
        return e.failures if e is not None else 0

    def cooling(self, now: float) -> bool:
        """Is anything still inside its cooldown? A place whose cooldown has
        passed is no longer waited on: if it is still a frontier it is
        offered again, and if the map has moved on it is simply gone. (The
        first version counted every not-yet-dropped place, so a frontier that
        vanished kept a mission "retrying in 0 s" for ever.)"""
        return any(e.failures < self.limit and now - e.last_t < self.cooldown_s
                   and not self.is_edge_aside(e.x_m, e.y_m)       # 3.260.E: never back
                   for e in self.entries)

    def next_ready_in(self, now: float) -> float:
        waits = [self.cooldown_s - (now - e.last_t) for e in self.entries
                 if e.failures < self.limit and now - e.last_t < self.cooldown_s
                 and not self.is_edge_aside(e.x_m, e.y_m)]
        return max(0.0, min(waits)) if waits else 0.0


# ---------- what the CAMERA has seen (3.31) ----------
#
# The lidar sees 360 degrees to 12 m; the camera sees 60 degrees and finds
# a backpack only within a few metres. So the map runs out of frontiers
# long before the camera has looked at every floor it covers -- the first
# in-process run reached the kitchen, ran out of frontiers and ended
# `searched` without ever pointing the camera at the backpack. A search
# needs its own coverage: floor the camera has had a clear look at.

CAMERA_FOV_DEG = 60.0
# How far the camera can be trusted to find a target. The sim's detections
# reach 4.2 m; a real detector's useful range on a floor-height view is
# about the same. Kept below both.
CAMERA_RANGE_M = 3.0
# An unseen patch smaller than this is a corner, not somewhere to go.
MIN_GAP_M2 = 0.09
# Places to look from tried per patch, best-ranked first, for a line of
# sight to it (3.69 D).
LOOK_FROM_CANDIDATES = 40


def _ray_steps(res: float, range_m: float) -> np.ndarray:
    """The distances along a ray, half a cell apart, summed as the
    one-ray-at-a-time loop summed them."""
    key = (res, range_m)
    if key not in _STEPS:
        ds, d = [], 0.0
        while d <= range_m:
            ds.append(d)
            d += res * 0.5
        ds = np.array(ds)
        ds.flags.writeable = False              # shared by every caller
        _STEPS[key] = ds
    return _STEPS[key]


_STEPS: dict = {}


def _ray_dirs(pairs: list, fov_deg: float) -> tuple:
    """(x, y, sin, -cos), each shaped (pairs, rays, 1): where each ray of
    each (x_m, y_m, view_deg) starts and which way it points."""
    n_rays = max(2, int(fov_deg / 1.5))
    # view - fov/2 + fov*i/n, evaluated left to right as before.
    spread = [fov_deg * i / n_rays for i in range(n_rays + 1)]
    rad = math.radians
    angles = [rad(view_deg - fov_deg / 2 + f) for _x, _y, view_deg in pairs for f in spread]
    shape = (len(pairs), n_rays + 1, 1)
    xs = np.array([p[0] for p in pairs])[:, None, None]
    ys = np.array([p[1] for p in pairs])[:, None, None]
    sin = np.array(list(map(math.sin, angles))).reshape(shape)
    ncos = -np.array(list(map(math.cos, angles))).reshape(shape)
    return xs, ys, sin, ncos


def _cells_at(m: dict, x, y, sin, ncos, ds: np.ndarray) -> tuple:
    """(col, row) of each ray at each distance in `ds` (broadcast shapes)."""
    res = m["resolution_m"]
    return (np.floor((x + sin * ds - m["origin_x_m"]) / res).astype(np.int64),
            np.floor((y + ncos * ds - m["origin_y_m"]) / res).astype(np.int64))


def _ray_cells(m: dict, pairs: list, fov_deg: float = CAMERA_FOV_DEG,
               range_m: float = CAMERA_RANGE_M) -> tuple:
    """(col, row) arrays shaped (pairs, rays, steps): the cells the camera's
    rays walk from each (x_m, y_m, view_deg) in `pairs`, all at once -- the
    same rays, the same half-cell steps and the same float arithmetic as the
    one-ray-at-a-time loop this replaced, so the same cells."""
    return _cells_at(m, *_ray_dirs(pairs, fov_deg), _ray_steps(m["resolution_m"], range_m))


# Steps per stretch of `_Sight.sees`' rays: a ray blocked in one stretch,
# or whose pair has already seen the patch, walks no further (3.130).
_SIGHT_CHUNK = 16


class _Sight:
    """The map's free cells and patch labels with a border wider than the
    camera's range, so a ray's cells need no bounds checks: a border cell is
    not free, which stops a ray exactly where leaving the map did."""

    def __init__(self, m: dict, grid: np.ndarray, lab: np.ndarray):
        self.m = m
        self.pad = int(math.ceil(CAMERA_RANGE_M / m["resolution_m"])) + 2
        p, (h, w) = self.pad, grid.shape
        self.stride = w + 2 * p
        free = np.zeros((h + 2 * p, self.stride), dtype=bool)
        free[p:p + h, p:p + w] = grid == CELL_FREE
        labels = np.full((h + 2 * p, self.stride), -1, dtype=np.int64)
        labels[p:p + h, p:p + w] = lab.reshape(h, w)
        self.free, self.lab = free.ravel(), labels.ravel()
        self.ds = _ray_steps(m["resolution_m"], CAMERA_RANGE_M)

    def sees(self, c: int, pairs: list) -> list:
        """For each (x_m, y_m, view_deg): does the camera see a cell of
        patch `c` -- `camera_seen(...)` meeting the patch, as before? The
        rays walk a stretch at a time, each cell as `_ray_cells` gives it."""
        if not pairs:
            return []
        xs, ys, sin, ncos = _ray_dirs(pairs, CAMERA_FOV_DEG)
        n_pairs, n_rays = sin.shape[:2]
        # One row per ray, in (pair, ray) order.
        pair = np.repeat(np.arange(n_pairs), n_rays)
        x = np.broadcast_to(xs, sin.shape).reshape(-1, 1)
        y = np.broadcast_to(ys, sin.shape).reshape(-1, 1)
        sin, ncos = sin.reshape(-1, 1), ncos.reshape(-1, 1)
        hit = np.zeros(n_pairs, dtype=bool)
        live = np.arange(pair.size)                 # rays not yet blocked
        for lo in range(0, self.ds.size, _SIGHT_CHUNK):
            if not live.size:
                break
            cx, cy = _cells_at(self.m, x[live], y[live], sin[live], ncos[live],
                               self.ds[lo:lo + _SIGHT_CHUNK])
            flat = (cy + self.pad) * self.stride + (cx + self.pad)
            kept = np.logical_and.accumulate(self.free[flat], axis=1)
            hit[pair[live[((self.lab[flat] == c) & kept).any(axis=1)]]] = True
            live = live[kept[:, -1] & ~hit[pair[live]]]
        return hit.tolist()


def camera_seen(m: dict, x_m: float, y_m: float, view_deg: float,
                fov_deg: float = CAMERA_FOV_DEG,
                range_m: float = CAMERA_RANGE_M) -> set:
    """Free cells the camera has a clear line to from this pose: rays across
    the field of view, each stopped by anything occupied OR unknown (a
    camera cannot vouch for floor the map has not confirmed). `view_deg` is
    the compass bearing the camera points along (heading + pan)."""
    if not m.get("usable") or not m.get("resolution_m"):
        return set()
    w, h = m["width"], m["height"]
    cx, cy = _ray_cells(m, [(x_m, y_m, view_deg)], fov_deg, range_m)
    inside = (cx >= 0) & (cx < w) & (cy >= 0) & (cy < h)
    flat = np.where(inside, cy * w + cx, 0)
    free = inside & (_grid(m).ravel()[flat] == CELL_FREE)
    kept = np.logical_and.accumulate(free, axis=2)
    return {(i % w, i // w) for i in np.unique(flat[kept]).tolist()}


def _components(mask: np.ndarray) -> tuple:
    """8-connected components of `mask` as (label grid, count): runs along
    each row, joined to overlapping or diagonal-touching runs on the next
    row by union-find. Labels are arbitrary; `find_view_gaps` restores the
    order it needs. (3.130: the touching pairs found by `searchsorted`, so
    Python only joins them; each root is its component's lowest run, as
    before, so the labels are the same.)"""
    h, w = mask.shape
    edges = np.diff(np.pad(mask, ((0, 0), (1, 1))).astype(np.int8), axis=1)
    sy, sx = np.nonzero(edges == 1)
    _ey, ex = np.nonzero(edges == -1)            # exclusive ends, same order
    n = sx.size
    labels = np.full(h * w, -1, dtype=np.int64)
    if not n:
        return labels.reshape(h, w), 0
    # Run i touches the next row's runs that end at or after its start and
    # start at or before its exclusive end (8-connected); keys in row-major
    # order keep each search inside that row.
    key = w + 2
    lo = np.searchsorted(sy * key + ex, (sy + 1) * key + sx, side="left")
    hi = np.searchsorted(sy * key + sx, (sy + 1) * key + ex, side="right")
    many = np.maximum(hi - lo, 0)
    first = np.repeat(np.arange(n), many)
    second = np.repeat(lo, many) + np.arange(int(many.sum())) - np.repeat(
        np.cumsum(many) - many, many)
    parent = list(range(n))
    for i, j in zip(first.tolist(), second.tolist()):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        while parent[j] != j:
            parent[j] = parent[parent[j]]
            j = parent[j]
        if i < j:
            parent[j] = i
        elif j < i:
            parent[i] = j
    roots = np.array(parent, dtype=np.int64)
    while True:                                  # every run straight to its root
        up = roots[roots]
        if np.array_equal(up, roots):
            break
        roots = up
    _, run_label = np.unique(roots, return_inverse=True)
    lengths = ex - sx
    starts = sy * w + sx
    offs = np.arange(lengths.sum()) - np.repeat(np.cumsum(lengths) - lengths, lengths)
    labels[np.repeat(starts, lengths) + offs] = np.repeat(run_label, lengths)
    return labels.reshape(h, w), int(run_label.max()) + 1


@dataclass
class ViewGap:
    centre: tuple              # (x_m, y_m) the unseen patch's middle
    goal: tuple                # where to stand to look at it
    distance_m: float
    area_m2: float
    face: Optional[tuple] = None   # (x_m, y_m) the part of it seen from `goal`


def find_view_gaps(m: dict, x_m: float, y_m: float, seen: set,
                   clearance_m: float,
                   min_area_m2: float = MIN_GAP_M2,
                   look_from_m: float = 1.0,
                   reach_map: Optional[Reach] = None,
                   pass_m: Optional[float] = None) -> list:
    """Patches of known floor the camera has not seen, nearest first, each
    with a reachable place to look at it from: the reachable cell nearest
    `look_from_m` short of the patch's middle. `reach_map`, if given, is
    `reach(m, x_m, y_m, clearance_m, pass_m)` already computed; without
    one, `pass_m` (the body's) is required."""
    r = _reach_for(m, x_m, y_m, clearance_m, reach_map, pass_m)
    if r.start is None:
        return []
    res, w, h = m["resolution_m"], m["width"], m["height"]
    unseen_mask = r.grid == CELL_FREE
    if seen:
        xy = np.asarray(list(seen), dtype=np.int64)
        if xy.ndim != 2 or xy.shape[1] != 2:
            raise ValueError("seen must hold (x, y) cell pairs")
        on = (xy[:, 0] >= 0) & (xy[:, 0] < w) & (xy[:, 1] >= 0) & (xy[:, 1] < h)
        unseen_mask[xy[on, 1], xy[on, 0]] = False
    labels, count = _components(unseen_mask)
    lab = labels.ravel()
    cells_at = np.flatnonzero(lab >= 0)
    owner = lab[cells_at]
    size = np.bincount(owner, minlength=count)
    sum_x = np.bincount(owner, weights=cells_at % w, minlength=count)
    sum_y = np.bincount(owner, weights=cells_at // w, minlength=count)
    by_owner = np.argsort(owner, kind="stable")
    ends = np.cumsum(size)
    stop_x = (r.order % w).astype(float)             # stops, in BFS order
    stop_y = (r.order // w).astype(float)
    # The pure-Python version found patches by popping a set; its order
    # only matters for ties, so it is rebuilt only when one happens.
    old = _OldOrder(unseen_mask, labels)
    sight = _Sight(m, r.grid, labels)
    out = []
    for c in range(count):
        n_cells = int(size[c])
        area = n_cells * res * res
        if area < min_area_m2 or not len(r):
            continue
        mx = int(sum_x[c]) / n_cells                  # exact: integer sums
        my = int(sum_y[c]) / n_cells
        want = look_from_m / res
        ranked = _ranked(r, stop_x, stop_y, mx, my, want, LOOK_FROM_CANDIDATES)
        # 3.69 D: the place to look from must SEE the patch. Nearest the
        # middle by straight line alone stood the robot behind a wall from
        # the patch (houses 27, 108), the patch was marked looked at, and
        # the target in it was never in a frame. So: the best-ranked place
        # with a clear line to some of it -- facing its middle, as before,
        # or else its nearest part; the old choice only if none has.
        cx, cy = _centre(m, (int(mx), int(my)))
        mine = cells_at[by_owner[ends[c] - n_cells:ends[c]]]
        best, face = _look_from(m, sight, c, ranked, (cx, cy), mine % w, mine // w, old)
        out.append((c, ViewGap(centre=(cx, cy), goal=_centre(m, best),
                               distance_m=float(r.dense[best[1], best[0]]) * res,
                               area_m2=area, face=face)))
    keys = [g.distance_m - g.area_m2 for _, g in out]
    if len(set(keys)) < len(keys):      # a tie: the stable sort needs the old order
        rank = old.patch_rank()
        out.sort(key=lambda cg: rank[cg[0]])
    out.sort(key=lambda cg: cg[1].distance_m - cg[1].area_m2)
    return [g for _, g in out]


# Candidates tried per batch of camera rays: the first alone (it usually
# sees the patch), then the next few, then the rest.
_LOOK_BATCHES = (1, 8, LOOK_FROM_CANDIDATES)


def _look_from(m: dict, sight: _Sight, c: int, ranked: list,
               middle: tuple, gx: np.ndarray, gy: np.ndarray, old) -> tuple:
    """(goal cell, face) for patch `c`: the first of `ranked` with a camera
    line to the patch's middle (face None), or else to the patch cell
    nearest it (face that cell) -- `ranked[0]` and None if none has. As the
    one-candidate-at-a-time loop decided it, with the rays batched."""
    cx, cy = middle
    lo = 0
    for hi in _LOOK_BATCHES:
        chunk = ranked[lo:hi]
        if not chunk:
            break
        lo = hi
        spots = [_centre(m, n) for n in chunk]
        mid_hit = sight.sees(c, [
            (nx, ny, math.degrees(math.atan2(cx - nx, -(cy - ny)))) for nx, ny in spots])
        # The patch cells nearest each candidate (integer squared distances:
        # `min(group, key=hypot)` took the first of the least, in the old
        # group order -- needed only if a tie could change the answer).
        tied, pairs = [], []
        for n, (nx, ny), hit in zip(chunk, spots, mid_hit):
            if hit:
                tied.append(())
                continue
            sq = (gx - n[0]) ** 2 + (gy - n[1]) ** 2
            least = np.flatnonzero(sq == sq.min()).tolist()
            ts = [(int(gx[i]), int(gy[i])) for i in least]
            tied.append(ts)
            for t in ts:
                qx, qy = _centre(m, t)
                pairs.append((nx, ny, math.degrees(math.atan2(qx - nx, -(qy - ny)))))
        q_hit = iter(sight.sees(c, pairs))
        for n, hit, ts in zip(chunk, mid_hit, tied):
            if hit:
                return n, None
            hits = {t: next(q_hit) for t in ts}
            if not any(hits.values()):
                continue
            q = ts[0] if len(ts) == 1 else next(t for t in old.group(c) if t in hits)
            if hits[q]:
                return n, _centre(m, q)
    return ranked[0], None


class _OldOrder:
    """The order the set-popping `_clusters` gave patches and their cells,
    rebuilt on demand from the label grid (only ties need it)."""

    def __init__(self, mask: np.ndarray, labels: np.ndarray):
        self.mask, self.labels = mask, labels
        self._order = None
        self._groups = {}

    def _pop_order(self) -> list:
        if self._order is None:
            ys, xs = np.nonzero(self.mask)
            unseen = set(zip(xs.tolist(), ys.tolist()))   # as the old code built it
            self._order = list(set(unseen))                 # `_clusters`' own copy
        return self._order

    def patch_rank(self) -> dict:
        rank = {}
        for x, y in self._pop_order():
            rank.setdefault(int(self.labels[y, x]), len(rank))
        return rank

    def group(self, c: int) -> list:
        if c not in self._groups:
            seed = next(t for t in self._pop_order() if self.labels[t[1], t[0]] == c)
            mine = np.argwhere(self.labels == c)
            self._groups[c] = _clusters({(int(x), int(y)) for y, x in mine.tolist()}
                                        | {seed}, seed=seed)[0]
        return self._groups[c]


def _ranked(r: Reach, xs: np.ndarray, ys: np.ndarray, mx: float, my: float,
            want: float, k: int) -> list:
    """The first `k` stops of `sorted(steps, key=|hypot(n - middle) - want|)`
    -- a stable sort over BFS order -- without sorting all of them: numpy
    shortlists every stop that could be among them, Python ranks those.
    (The shortlist's square root may differ from `hypot` by an ulp or two;
    the cut's slack is far wider, and Python's `hypot` decides.)"""
    dx, dy = xs - mx, ys - my
    key = np.abs(np.sqrt(dx * dx + dy * dy) - want)
    if key.size > k:
        cut = np.partition(key, k - 1)[k - 1]
        idx = np.flatnonzero(key <= cut + 1e-9 * max(1.0, cut))
    else:
        idx = np.arange(key.size)
    w = r.w
    cand = [(int(i % w), int(i // w)) for i in r.order[idx].tolist()]
    cand.sort(key=lambda n: abs(math.hypot(n[0] - mx, n[1] - my) - want))
    return cand[:k]
