# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
brain/room_labels.py -- 3.70 S2: rooms labelled during a survey.

A survey asks for a room's name from time to time, not once per frame: on
the car each ask is a paid cloud call. Where an answer reaches, and when to
ask again, come from the map.

**Rooms from the map's shape** (`segment()`): a watershed of clearance.
Free cells are added widest first; two pieces stay apart where the cell
joining them is a neck -- narrower than `NECK_RATIO` of the lower piece's
widest point, as a doorway is -- and merge otherwise. Unknown cells pass
distance but are not floor, so a room half seen still has its middle. Open
plans (a kitchen open to a family room) have no neck, so the cut alone
cannot separate them.

**Two ways of asking** (`mode`):

* `spacing` (the default, 3.70 S2 amendment 1) -- ask whenever the robot
  is more than `SPACING_M` from every earlier ask, by walking distance over
  the cut where every step from one of its rooms into another costs
  `DOOR_M` more. So a robot that has come through a doorway is asked again,
  an open plan is asked about every 2 m, and each cell takes the answer of
  the ask nearest it by that same distance: labels stop at doorways that
  have an ask on the other side, reach at most one doorway on (`REACH_M`)
  where none does, and between asks in an open plan meet halfway. An
  `unclear` answer holds its space and names nothing.
* `rooms` -- once per room of the cut, from inside it (wider than
  `NECK_RATIO` of the room's widest point: a robot in a doorway may be
  looking at the room it is leaving); the answer names the whole room.
  Fewer calls, worse labels: an open plan is one room.

**Labels.** A label is a *seed*: a name and the house-frame point the robot
stood on when it was asked. Seeds are kept by position, never by room id,
because the map grows and every cut numbers its rooms afresh. `layer()`
writes them as the map's `room_labels` block, `{"names": [...], "cells":
[index into names, or -1, per map cell]}` -- the shape `brain/explore.py`
reads (3.70 E3). An answer of "unclear" is kept as a seed (it labels
nothing, and the place is not asked about again). At `max_calls` asks the
rest of the house stays unlabelled -- the survey goes on (the cap ends
labelling, never the survey).

numpy only: the Jetson's install has no scipy.
"""

from __future__ import annotations

import heapq
import logging
import math
import time
from collections import Counter
from typing import Callable, Optional

import numpy as np

from brain import room_names
from world.interface import CELL_FREE, CELL_OCCUPIED
from world.nogo import CELL_NOGO

logger = logging.getLogger(__name__)

# Two basins of clearance are one room unless the narrowest point between
# them (the saddle) is clearly narrower than both: saddle < NECK_RATIO x the
# lower of the two peaks. A doorway's saddle is ~0.45 m against rooms' 1 m+
# peaks; a sofa splitting a room leaves a wide saddle.
NECK_RATIO = 0.75
# Pieces smaller than this are noise -- a gap behind a sofa -- not rooms.
MIN_ROOM_M2 = 0.5

UNCLEAR = "unclear"
# What a label source returns when it cannot answer for this frame:
# NO_SOURCE -- there is no source at all (a real camera frame carries no
# `room` and no cloud source is wired): nothing is counted, and the labeller
# stops asking for the rest of the mission, so it fetches no more frames.
# NOT_HERE -- this frame has nothing to name (a sim, teleop or replay frame
# whose `room` is "unknown"): nothing counted, asked again after RETRY_S.
NO_SOURCE = object()
NOT_HERE = object()
# BUSY -- the source is still answering an earlier ask (a paid call it gave
# up waiting for): nothing sent, nothing counted, the back-off untouched.
BUSY = object()
# 3.70.S6: a tiered source's answer when no tier could name the room and the
# cloud is not yet due: the ask is free (no paid call), its place is kept as
# `unclear`, and the next ask point tries again from another viewpoint.
UNABLE = object()


class SourceRefused(RuntimeError):
    """The label source refused us for good -- a wrong secret, a route not
    deployed, a reply that is not the API's: our fault, not an outage. The
    labeller stops asking (no back-off loop spending calls all survey) and
    names the reason on its status."""


# Replies that name no room. One list for every source, so a reply the
# service passes through cannot become a room called "none" (3.76 L2).
_NO_ROOM = ("", "unclear", "unknown", "none", "n/a")
_ARTICLES = ("the ", "a ", "an ")


def clean_room_name(name) -> str:
    """One spelling per room: lowercase, single spaces, no leading article
    ("The kitchen" and "kitchen" are one room, 3.76 L2); a reply naming no
    room is UNCLEAR."""
    name = " ".join(name.split()).lower() if isinstance(name, str) else ""
    marks = " *_`\"'.,:;!?"
    name = name.strip(marks)
    for article in _ARTICLES:
        if name.startswith(article):
            name = name[len(article):].strip(marks)
            break
    return UNCLEAR if name in _NO_ROOM or name + " " in _ARTICLES else name
# The map's rooms are re-cut at most this often (on the labeller's clock):
# a cut of a mapped house at 0.05 m takes 0.18-0.37 s on the Jetson at 15 W
# since 3.118 (1.45-2.77 s before it), and a SLAM
# map changes -- size and origin too -- about once a second while the robot
# explores. Between cuts a place is looked up by POSITION in the last cut's
# own grid, so a grown map never forces a cut; floor the last cut has not
# seen is never asked about until the next.
RESEGMENT_S = 5.0
# After an ask that got no answer (NOT_HERE, or the source raised), wait
# this long before asking again; doubled after each failure in a row, up
# to RETRY_MAX_S. A cloud outage then spends a few calls, not the cap.
RETRY_S = 10.0
RETRY_MAX_S = 300.0


def frame_room(frame: dict):
    """The label source a simulated frame carries for free: its `room`. A
    frame with no `room` at all (a real camera) is NO_SOURCE -- on the car
    the cloud is the source, not wired yet (3.70 S2's car half); "unknown"
    (off the sim's rooms, or a teleop or replay frame) is NOT_HERE."""
    if "room" not in (frame or {}):
        return NO_SOURCE
    room = frame["room"]
    return NOT_HERE if room in (None, "", "unknown") else room


_N8 = ((1, 0, 1.0), (-1, 0, 1.0), (0, 1, 1.0), (0, -1, 1.0),
       (1, 1, 1.4142), (1, -1, 1.4142), (-1, 1, 1.4142), (-1, -1, 1.4142))


def clearance(free: np.ndarray, occ: np.ndarray) -> np.ndarray:
    """Each free cell's distance, in cells, to the nearest occupied cell or
    the map's edge (an octile approximation of the Euclidean distance);
    0 off the floor. Unknown cells are neither: distance passes through
    them, so a room half seen still has its middle.

    A relaxation from the sources (occupied cells at 0, edge cells at 0.5)
    that revisits only the cells that changed in the last pass. Each cell
    ends at the least left-to-right float sum over every path to it -- the
    value the Dijkstra this replaced (3.118) gave, bit for bit, since adding
    a positive step is monotone in floats; `tests/test_room_cut.py` checks
    it against the frozen copy."""
    h, w = free.shape
    if h == w == 0:
        return np.zeros((0, 0))        # as the old one (0 x n raised, and still does)
    W = w + 2
    d = np.full((h + 2, W), np.inf)
    inside = np.zeros((h + 2, W), dtype=bool)
    inside[1:-1, 1:-1] = True
    core = d[1:-1, 1:-1]
    core[occ] = 0.0
    edge = np.zeros((h, w), dtype=bool)
    edge[[0, -1], :] = edge[:, [0, -1]] = True
    core[edge & (core > 0.5)] = 0.5
    d, inside = d.ravel(), inside.ravel()
    steps = [(dj * W + di, c) for dj, di, c in _N8]
    front = np.flatnonzero(np.isfinite(d))
    while front.size:
        changed = []
        for off, c in steps:
            t = front + off
            cand = d[front] + c
            better = inside[t] & (cand < d[t])
            if better.any():
                t = t[better]
                d[t] = cand[better]
                changed.append(t)
        if not changed:
            break
        hit = np.zeros(d.size, dtype=bool)
        for t in changed:
            hit[t] = True
        front = np.flatnonzero(hit)
    return np.where(free, d.reshape(h + 2, W)[1:-1, 1:-1], 0.0)


def segment(m: dict, neck_ratio: float = NECK_RATIO, min_room_m2: float = MIN_ROOM_M2):
    """Cut a map's free floor into rooms: a watershed of clearance. Free
    cells are added widest first; a cell that joins two pieces merges them
    unless it is a neck -- its clearance under `neck_ratio` x the lower of
    the two pieces' peaks -- in which case it goes to the piece with the
    higher peak and the two stay apart. Returns `(seg, peak_d)`: `seg` an
    int array (height x width) of room ids, -1 off the floor; `peak_d` each
    cell's own clearance, so a caller can tell a room's middle from its
    doorway.

    3.118 made it fast with exactly the old answers (the frozen copy is
    `tests/room_cut_reference.py`): the watershed runs over flat lists on a
    map padded by one cell, in the same order with the same rules."""
    w, h, res = m["width"], m["height"], m["resolution_m"]
    cells = np.asarray(m["cells"]).reshape(h, w)
    free = cells == CELL_FREE
    occ = (cells == CELL_OCCUPIED) | (cells == CELL_NOGO)   # 3.161: explore's CELL_NOGO cuts rooms as a wall
    d = clearance(free, occ)
    parent: dict = {}
    peak: dict = {}
    size: dict = {}

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    # The padded map's flat index; its border stays -1, so a neighbour off
    # the map reads as unlabelled, as the bounds check did.
    W = w + 2
    label = [-1] * ((h + 2) * W)
    js, is_ = np.nonzero(free)
    order = np.argsort(-d[js, is_], kind="stable")
    flat = ((js + 1) * W + (is_ + 1))[order].tolist()
    heights = d[js, is_][order].tolist()
    nxt = 0
    for p, here in zip(flat, heights):
        roots = set()
        for q in (p + W, p - W, p + 1, p - 1):
            lq = label[q]
            if lq >= 0:
                roots.add(find(lq))
        if not roots:
            parent[nxt], peak[nxt], size[nxt] = nxt, here, 0
            roots = {nxt}
            nxt += 1
        roots = sorted(roots, key=lambda r: -peak[r])
        keep = roots[0]
        for r in roots[1:]:
            if here >= neck_ratio * min(peak[keep], peak[r]):
                parent[r] = keep
                size[keep] += size[r]
        label[p] = keep
        size[keep] += 1
    label = np.array(label, dtype=int).reshape(h + 2, W)[1:-1, 1:-1]
    seg = np.full((h, w), -1, dtype=int)
    if nxt:
        roots = np.array([find(a) for a in range(nxt)])
        seg[free] = roots[label[free]]
    # Tiny pieces join the neighbour they touch most; a tie goes to the one
    # touched first, cells row by row and each cell's neighbours in the order
    # below (as `Counter.most_common` broke it in the loop this replaced).
    min_cells = max(1, int(round(min_room_m2 / (res * res))))
    ids, counts = np.unique(seg[seg >= 0], return_counts=True)
    pad = np.full((h + 2, W), -1, dtype=int)
    for r, n in zip(ids, counts):
        if n >= min_cells:
            continue
        pad[1:-1, 1:-1] = seg
        rj, ri = np.nonzero(seg == r)
        rj, ri = rj + 1, ri + 1
        near = np.stack([pad[rj + 1, ri], pad[rj - 1, ri],
                         pad[rj, ri + 1], pad[rj, ri - 1]], axis=1).ravel()
        near = near[(near >= 0) & (near != r)]
        if near.size:
            names, first, hits = np.unique(near, return_index=True, return_counts=True)
            best = np.flatnonzero(hits == hits.max())
            seg[seg == r] = names[best[np.argmin(first[best])]]
    # Renumber 0..n-1.
    ids = np.unique(seg[seg >= 0])
    lut = np.full(int(seg.max()) + 2, -1, dtype=int)
    lut[ids] = np.arange(len(ids))
    seg = np.where(seg >= 0, lut[seg], -1)
    return seg, d


# 3.70.S8: doorways the watershed cannot see. A 0.9 m door into a 1.2 m-deep
# room has about the room's own clearance, so `segment()` finds no neck there
# (S8's diagnosis: the cut joining two true rooms is 88-93% of the missed
# cells). A free cell is a doorway when it lies on a wall-to-wall chord of at
# most DOOR_CHORD_M (a door leaf and a cell), the floor opens wider than that
# within DOOR_DEPTH_M on both sides along the passage (a gap in a wall, not a
# corridor), and both jambs go on as wall for DOOR_JAMB_M beyond the gap (a
# wall, not two pieces of furniture). Values fixed before S8's judged sweeps.
DOOR_CHORD_M = 1.05
DOOR_DEPTH_M = 0.45
DOOR_JAMB_M = 0.6
# 3.70.S9: a second, wide tier for the 1.2-1.8 m openings the first leaves
# alone: a chord of at most DOOR_WIDE_CHORD_M, the floor opening wider than
# that limit within DOOR_DEPTH_M on both sides, and both jambs walls for at
# least DOOR_WIDE_JAMB_M (a gap in a long wall, not two cupboards). None
# turns the tier off. Tuned on S8's sets, judged on held-out houses (the
# section file, "3.70.S9": W1, D2 and D5 met on both held-out sets, so the
# tier is on whenever `room_label_doors` is). Module constants: the config
# is fenced (3.263).
DOOR_WIDE_CHORD_M = 1.8
DOOR_WIDE_JAMB_M = 0.9


def _row_chords(free: np.ndarray, occ: np.ndarray, jamb: int):
    """Along each row: every free cell's run length (cells) between occupied
    cells at both ends (inf if a run ends at unknown floor or the edge), and
    how far both of its jambs go on as occupied beyond the run (the shorter
    side, counted to at most `jamb` cells)."""
    h, w = free.shape
    pa = np.zeros((h, w + 2), dtype=bool)
    pa[:, 1:-1] = free
    po = np.zeros((h, w + 2), dtype=bool)
    po[:, 1:-1] = occ
    start = pa[:, 1:-1] & ~pa[:, :-2]
    end = pa[:, 1:-1] & ~pa[:, 2:]
    js, i0 = np.nonzero(start)
    je, i1 = np.nonzero(end)              # row-major, so paired with the starts
    length = np.where(po[js, i0] & po[je, i1 + 2], (i1 - i0 + 1).astype(float), np.inf)
    reach = np.zeros(len(js), dtype=int)
    walls = np.ones(len(js), dtype=bool)
    for k in range(1, jamb + 1):
        left, right = i0 - k, i1 + k
        walls &= (left >= 0) & (right < w)
        walls &= occ[js, np.clip(left, 0, w - 1)] & occ[je, np.clip(right, 0, w - 1)]
        reach += walls
    run = np.cumsum(start.ravel()).reshape(h, w) - 1
    chord = np.full((h, w), np.inf)
    jambs = np.zeros((h, w), dtype=int)
    chord[free] = length[run[free]]
    jambs[free] = reach[run[free]]
    return chord, jambs


def _shift(a: np.ndarray, dj: int, di: int, fill) -> np.ndarray:
    """`out[j, i] = a[j + dj, i + di]`, `fill` off the array."""
    h, w = a.shape
    out = np.full((h, w), fill, dtype=a.dtype)
    if abs(dj) >= h or abs(di) >= w:
        return out
    out[max(0, -dj):h - max(0, dj), max(0, -di):w - max(0, di)] = \
        a[max(0, dj):h - max(0, -dj), max(0, di):w - max(0, -di)]
    return out


def door_cells(free: np.ndarray, occ: np.ndarray, res: float, chord_m: float = DOOR_CHORD_M,
               depth_m: float = DOOR_DEPTH_M, jamb_m: float = DOOR_JAMB_M,
               wide_chord_m: Optional[float] = None,
               wide_jamb_m: float = DOOR_WIDE_JAMB_M) -> np.ndarray:
    """3.70.S8: a bool array, True on the free cells that are doorways (the
    block comment above DOOR_CHORD_M). 3.70.S9: with `wide_chord_m`, also
    the wide tier's doorways (a chord up to `wide_chord_m` whose jambs are
    walls for `wide_jamb_m`). numpy over the map, no per-cell loop."""
    # Never fewer cells than the metres stand for (0.45 / 0.1 is 4.4999...).
    dep = max(1, math.ceil(depth_m / res - 1e-9))
    jamb = max(1, math.ceil(jamb_m / res - 1e-9))
    # A chord is whole cells: never fewer than the metres stand for (1.2 /
    # 0.05 is 23.999...), the same tolerance as the depth and the jambs.
    tiers = [(math.floor(chord_m / res + 1e-9), jamb)]
    if wide_chord_m is not None:
        if not (wide_chord_m > 0 and wide_jamb_m > 0):        # NaN too
            raise ValueError(f"wide tier: chord and jamb must be > 0 m, got {wide_chord_m}, {wide_jamb_m}")
        tiers.append((math.floor(wide_chord_m / res + 1e-9),
                      max(1, math.ceil(wide_jamb_m / res - 1e-9))))
    most = max(j for _c, j in tiers)
    hz, hz_j = _row_chords(free, occ, most)
    vt, vt_j = _row_chords(free.T, occ.T, most)
    vt, vt_j = vt.T, vt_j.T

    h, w = free.shape
    door = np.zeros(free.shape, dtype=bool)
    widest = max(c for c, _j in tiers)
    least = min(j for _c, j in tiers)
    # A chord across the rows (jambs left and right) is crossed along the
    # columns, and the other way round. Only the few cells on a short chord
    # with walled jambs are looked along (indices, not whole-map shifts).
    for chord, jambs, (dj, di) in ((hz, hz_j, (1, 0)), (vt, vt_j, (0, 1))):
        ys, xs = np.nonzero(free & (chord <= widest) & (jambs >= least))
        if not ys.size:
            continue
        opens = [np.ones(ys.size, dtype=bool) for _ in tiers]
        for s in (1, -1):
            found = [np.zeros(ys.size, dtype=bool) for _ in tiers]
            alive = np.ones(ys.size, dtype=bool)
            for k in range(1, dep + 1):
                yy, xx = ys + s * dj * k, xs + s * di * k
                inside = (yy >= 0) & (yy < h) & (xx >= 0) & (xx < w)
                yy, xx = np.clip(yy, 0, h - 1), np.clip(xx, 0, w - 1)
                alive &= inside & free[yy, xx]
                there = chord[yy, xx]
                for t, (max_c, _jb) in enumerate(tiers):
                    found[t] |= alive & (there > max_c)
            for t in range(len(tiers)):
                opens[t] &= found[t]
        c, jb_here = chord[ys, xs], jambs[ys, xs]
        hit = np.zeros(ys.size, dtype=bool)
        for (max_c, jb), op in zip(tiers, opens):
            hit |= (c <= max_c) & (jb_here >= jb) & op
        door[ys[hit], xs[hit]] = True
    return free & door


def segment_doors(m: dict, neck_ratio: float = NECK_RATIO, min_room_m2: float = MIN_ROOM_M2):
    """3.70.S8 (`room_label_doors`): `segment()` with the doorways
    `door_cells()` finds standing in as walls, then each doorway cell joins a
    neighbouring piece -- the first of rows j+1, j-1, columns i+1, i-1 that
    had one at the start of the pass, a pass at a time inward -- and a piece
    then smaller than `min_room_m2` (cut off by doorways from everything)
    joins the piece it touches most. Returns `(seg, d)` as `segment()` does;
    a doorway cell's `d` is 0, so it is never a room's middle. `segment()`
    itself is untouched (its frozen reference, `tests/room_cut_reference.py`)."""
    w, h, res = m["width"], m["height"], m["resolution_m"]
    cells = np.asarray(m["cells"]).reshape(h, w)
    door = door_cells(cells == CELL_FREE, (cells == CELL_OCCUPIED) | (cells == CELL_NOGO), res,
                      wide_chord_m=DOOR_WIDE_CHORD_M, wide_jamb_m=DOOR_WIDE_JAMB_M)
    if not door.any():
        return segment(m, neck_ratio, min_room_m2)
    walled = cells.copy()
    walled[door] = CELL_OCCUPIED
    seg, d = segment({**m, "cells": walled.ravel()}, neck_ratio, min_room_m2)
    todo = door.copy()
    while todo.any():
        took = np.zeros_like(todo)
        snap = seg.copy()          # a pass reads the pieces as they were at its start
        for dj, di in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            near = _shift(snap, dj, di, -1)
            take = todo & ~took & (near >= 0)
            seg[take] = near[take]
            took |= take
        if not took.any():
            break                  # a doorway touching no piece stays off the floor
        todo &= ~took
    return _merge_small(seg, max(1, int(round(min_room_m2 / (res * res))))), d


def _merge_small(seg: np.ndarray, min_cells: int) -> np.ndarray:
    """Pieces under `min_cells` join the 4-neighbour piece they touch most
    (a tie: the lowest id), smallest first; then renumbered 0..n-1."""
    while True:
        ids, counts = np.unique(seg[seg >= 0], return_counts=True)
        small = [(n, r) for r, n in zip(ids.tolist(), counts.tolist()) if n < min_cells]
        merged = False
        for _n, r in sorted(small):
            near = np.concatenate([_shift(seg, dj, di, -1)[seg == r]
                                   for dj, di in ((1, 0), (-1, 0), (0, 1), (0, -1))])
            near = near[(near >= 0) & (near != r)]
            if near.size:
                got, hits = np.unique(near, return_counts=True)
                seg[seg == r] = got[np.flatnonzero(hits == hits.max())[0]]
                merged = True
                break              # sizes changed: count again
        if not merged:
            break
    ids = np.unique(seg[seg >= 0])
    if ids.size:
        lut = np.full(int(ids.max()) + 1, -1, dtype=int)
        lut[ids] = np.arange(ids.size)
        seg = np.where(seg >= 0, lut[np.maximum(seg, 0)], -1)
    return seg


def _floor_near(seg: np.ndarray, c: tuple, r: int) -> Optional[tuple]:
    """`c` if it is floor in the cut, else the nearest floor cell within `r`
    cells -- a seed is kept in metres, and a SLAM correction or a later cut
    can turn the cell it stood on into a wall or unknown; None if none."""
    h, w = seg.shape
    j0, i0 = c
    if not (0 <= j0 < h and 0 <= i0 < w):
        # Off this map (a seed from a larger one: `cut.cell() or (-1, -1)`):
        # clamped, the search planted it on floor at the corner (3.76 L2).
        return None
    best = None
    for j in range(max(0, j0 - r), min(h, j0 + r + 1)):
        for i in range(max(0, i0 - r), min(w, i0 + r + 1)):
            if seg[j, i] >= 0:
                dd = (j - j0) ** 2 + (i - i0) ** 2
                if best is None or dd < best[0]:
                    best = (dd, j, i)
    return (best[1], best[2]) if best else None


def _walk(seg: np.ndarray, sources: list, res: float, door_m: float):
    """Multi-source walking distance over a cut's floor (4-connected), in
    metres, where every step from one of the cut's rooms into another costs
    `door_m` more; and which source reached each cell first. Unreached:
    inf and -1."""
    h, w = seg.shape
    d = np.full((h, w), np.inf)
    owner = np.full((h, w), -1, dtype=int)
    heap = []
    snap = max(1, int(round(SNAP_M / res)))
    for k, src in enumerate(sources):
        c = _floor_near(seg, src, snap)
        if c is not None and d[c] > 0:
            d[c], owner[c] = 0.0, k
            heap.append((0.0, c[0], c[1], k))
    heapq.heapify(heap)
    while heap:
        dist, j, i, k = heapq.heappop(heap)
        if dist > d[j, i]:
            continue
        here = seg[j, i]
        for nj, ni in ((j + 1, i), (j - 1, i), (j, i + 1), (j, i - 1)):
            if 0 <= nj < h and 0 <= ni < w and seg[nj, ni] >= 0:
                nd = dist + res + (door_m if seg[nj, ni] != here else 0.0)
                if nd < d[nj, ni]:
                    d[nj, ni], owner[nj, ni] = nd, k
                    heapq.heappush(heap, (nd, nj, ni, k))
    return d, owner


def _walk_dist(seg: np.ndarray, sources: list, res: float, door_m: float) -> np.ndarray:
    """`_walk()`'s distances alone (what `_wants()` reads), the same array
    bit for bit: a relaxation from the same snapped sources over a flat cut
    padded by one cell of non-floor, revisiting only the cells that changed
    in the last pass, each step costing `(d + res) + door` as the Dijkstra's
    does. Each cell ends at the least left-to-right float sum over every
    path, which is the Dijkstra's answer, since adding a positive step is
    monotone in floats (3.118's argument for `clearance()`; 3.120).
    `tests/test_walk_dist.py` checks it against the frozen copy."""
    h, w = seg.shape
    W = w + 2
    room = np.full((h + 2, W), -1, dtype=int)       # signed, whatever the cut's dtype
    room[1:-1, 1:-1] = seg
    room = room.ravel()
    floor = room >= 0
    d = np.full(room.size, np.inf)
    snap = max(1, int(round(SNAP_M / res)))
    for src in sources:
        c = _floor_near(seg, src, snap)
        if c is not None:
            d[(c[0] + 1) * W + c[1] + 1] = 0.0
    front = np.flatnonzero(d == 0.0)
    while front.size:
        changed = []
        for off in (W, -W, 1, -1):
            t = front + off
            cand = d[front] + res
            cand += np.where(room[t] != room[front], door_m, 0.0)
            better = floor[t] & (cand < d[t])
            if better.any():
                t = t[better]
                d[t] = cand[better]
                changed.append(t)
        if not changed:
            break
        hit = np.zeros(d.size, dtype=bool)
        for t in changed:
            hit[t] = True
        front = np.flatnonzero(hit)
    return d.reshape(h + 2, W)[1:-1, 1:-1].copy()


MODES = ("rooms", "spacing")
SPACING_M = 2.0
# `spacing`: walking from one of the cut's rooms into another counts this
# much extra -- more than SPACING_M, so a robot that has come through a
# doorway is asked again, and an answer reaches past a doorway only when
# nothing was asked on the other side.
DOOR_M = 3.0
# A seed whose own cell is no longer floor (a SLAM correction, a later cut)
# starts from the nearest floor cell within this distance.
SNAP_M = 0.3
# `spacing`: an answer labels floor up to this far by that same distance --
# its own room and at most one doorway on (the cut has more doorways than
# the house: stopping at the first one left 46 -> 38 of the 9 surveys' 90
# rooms under 95%; one on, as many as no limit). A room two doorways from
# any answer stays unlabelled.
REACH_M = 2 * DOOR_M



# ---------------------------------------------------------------------------
# 3.70.S6 (S2 amendment 2): who answers an ask. Few-shot CLIP, then the
# local VLM, then -- only after `ROOM_LOCAL_MAX_UNABLE` asks in a row in the
# same space came back unable -- the cloud. Pure: the embedding, the local
# model and the cloud are injected, so the chain is tested and swept without
# any of them. Not wired to a mission yet (S6J measures it on the board).
# ---------------------------------------------------------------------------

# Proposed 2026-12-02 (section file, "S6: values set before measuring").
ROOM_CLIP_ACCEPT = 0.50        # the fit grid's floor: the margin does the work (section file)
ROOM_CLIP_MARGIN = 0.01
ROOM_CLIP_MIN_ROOMS = 2        # one known room cannot beat a runner-up
ROOM_LOCAL_ACCEPT = 0.8
ROOM_LOCAL_MAX_UNABLE = 2
ROOM_CLIP_EXAMPLES = 20
# 3.70.S7 (S2 amendment 3): after an unable ask, the next ask in that space
# comes from at least this far on (another viewpoint), not SPACING_M on.
ROOM_RETRY_M = 0.5
TIER_RULES = ("s7", "s6")      # s6: an unable ask holds its space (S6's measured rule)


class FewShotRooms:
    """Tier 1: example embeddings per room; a frame goes to the room whose
    examples' centroid it is nearest (cosine), if the score clears `accept`
    and beats the runner-up by `margin`. No answer with fewer than
    `min_rooms` rooms known, or on an empty store. At most `max_examples`
    per room, the oldest dropped first. Vectors are L2-normalised here."""

    def __init__(self, accept: float = ROOM_CLIP_ACCEPT, margin: float = ROOM_CLIP_MARGIN,
                 max_examples: int = ROOM_CLIP_EXAMPLES, min_rooms: int = ROOM_CLIP_MIN_ROOMS):
        self.accept, self.margin = accept, margin
        self.max_examples, self.min_rooms = max(1, int(max_examples)), max(1, int(min_rooms))
        self.examples: dict = {}

    @staticmethod
    def _unit(v) -> np.ndarray:
        v = np.asarray(v, dtype=float).ravel()
        n = float(np.linalg.norm(v))
        return v / n if n > 0 else v

    def add(self, room: str, vec) -> None:
        room = clean_room_name(room)
        if not room or room == UNCLEAR:
            return
        book = self.examples.setdefault(room, [])
        book.append(self._unit(vec))
        del book[:-self.max_examples]

    def scores(self, vec) -> dict:
        v = self._unit(vec)
        out = {}
        for room, book in self.examples.items():
            c = np.mean(book, axis=0)
            n = float(np.linalg.norm(c))
            out[room] = float(c @ v / n) if n > 0 else 0.0
        return out

    def answer(self, vec) -> Optional[str]:
        if len(self.examples) < self.min_rooms:
            return None
        ranked = sorted(self.scores(vec).items(), key=lambda kv: -kv[1])
        best = ranked[0]
        runner = ranked[1][1] if len(ranked) > 1 else 0.0   # `min_rooms` 1: a lone room
        if best[1] >= self.accept and best[1] - runner >= self.margin:
            return best[0]
        return None


class TieredRoomSource:
    """The label source of a tiered survey. `ask(frame, escalate)` returns
    `(name, tier)` with tier one of "clip", "local", "cloud", or `(UNABLE,
    None)`; `escalate` is the labeller's: enough unable asks in a row here.

    * `embed(frame)` -> a vector, or None (no pixels: tier 1 unable).
    * `local(frame)` -> `(name, probability)`, or None (down, unparsed, late).
    * `cloud(frame)` -> a name (any value `RoomLabeller` takes), only called
      on `escalate`.

    Every answer from the cloud, and a local answer at `local_accept` or
    above, becomes an example of that room (amendment 2, point 5). A CLIP
    answer does not: a tier does not teach itself. `cloud_sent` is True
    while a cloud call is in flight or failed, so the caller counts it.

    `held` (3.70.S7, amendment 3 point 3) is the name a confident answer
    already gives this space: a local answer naming another room is not
    taken, the cloud adjudicates at once (`conflicted` is then True)."""

    tiered = True

    def __init__(self, embed: Callable, cloud: Callable, local: Optional[Callable] = None,
                 store: Optional[FewShotRooms] = None,
                 local_accept: float = ROOM_LOCAL_ACCEPT):
        self.embed, self.local_fn, self.cloud_fn = embed, local, cloud
        self.store = store if store is not None else FewShotRooms()
        self.local_accept = local_accept
        self.cloud_sent = False
        self.conflicted = False
        self.tally = Counter()

    def ask(self, frame: dict, escalate: bool = False, held: Optional[str] = None):
        self.cloud_sent = self.conflicted = False
        vec = self.embed(frame)
        if vec is not None:
            name = self.store.answer(vec)
            if name is not None:
                if held is None or name == held:
                    self.tally["clip"] += 1
                    return name, "clip"
                self.conflicted = True     # tier 2 may still agree, for free
        if self.local_fn is not None:
            got = self.local_fn(frame)
            if got is not None:
                name, prob = got
                name = clean_room_name(name)
                if name and name != UNCLEAR and prob >= self.local_accept:
                    if held is None or name == held:
                        if vec is not None:
                            self.store.add(name, vec)
                        self.conflicted = False
                        self.tally["local"] += 1
                        return name, "local"
                    self.conflicted = True
        if self.conflicted:
            self.tally["conflict"] += 1
        elif not escalate:
            self.tally["unable"] += 1
            return UNABLE, None
        self.cloud_sent = True
        name = self.cloud_fn(frame)
        if name is NO_SOURCE or name is BUSY or name is NOT_HERE:
            self.cloud_sent = False
            return name, "cloud"
        self.tally["cloud"] += 1
        clean = clean_room_name(name)
        if vec is not None and clean and clean != UNCLEAR:
            self.store.add(clean, vec)
        return name, "cloud"


class _Cut:
    """One cut of the map, with the grid it was made on, so a later (grown,
    shifted) map's positions are looked up in it by metres, not by index."""

    def __init__(self, m: dict, seg, d, peaks, at: float):
        self.key = RoomLabeller._key(m)
        self.res, self.ox, self.oy = m["resolution_m"], m["origin_x_m"], m["origin_y_m"]
        self.seg, self.d, self.peaks, self.at = seg, d, peaks, at

    def cell(self, x: float, y: float) -> Optional[tuple]:
        j, i = int((y - self.oy) // self.res), int((x - self.ox) // self.res)
        h, w = self.seg.shape
        return (j, i) if 0 <= j < h and 0 <= i < w else None

    def room(self, x: float, y: float) -> int:
        c = self.cell(x, y)
        return int(self.seg[c]) if c else -1


class RoomLabeller:
    """Asks `label_fn(frame)` for a room's name, at most `max_calls` times,
    and `layer(m)` is the map's `room_labels` block. Two ways to decide when
    to ask, and how far an answer reaches (the module's docstring):

    * `spacing` -- whenever the robot is more than `spacing_m` from every
      earlier ask, walking over the cut with `door_m` added per doorway;
      each cell takes the answer of the ask nearest it by that distance.
    * `rooms` -- once per room of the cut (`segment()`), from inside it; the
      answer names that whole room.

    3.160: rooms a person named on the saved map (`names`, a
    `brain.room_names.RoomNames`; the process's store by default) come first.
    The pose's `frame_id` says which map; inside a named room nothing is
    asked (no paid call), and in `layer()` every floor cell of a named room
    carries the person's name, whatever a model said. No `frame_id`, or no
    names: exactly as before.

    Not thread-safe: the mission loop's own."""

    def __init__(self, label_fn: Callable[[dict], object],
                 max_calls: Optional[int] = None, mode: str = "spacing",
                 neck_ratio: float = NECK_RATIO, spacing_m: float = SPACING_M,
                 door_m: float = DOOR_M,
                 clock: Callable[[], float] = time.monotonic,
                 names=None, doors: bool = False):
        if mode not in MODES:
            raise ValueError(f"Unknown room-label mode {mode!r}. Known: {', '.join(MODES)}")
        if getattr(label_fn, "tiered", False) and mode != "spacing":
            # An `unclear` seed holds its room in `rooms` mode, so an unable
            # ask would never be tried again and the cloud never be due.
            raise ValueError("A tiered label source needs mode 'spacing'")
        self.label_fn = label_fn
        self.max_calls = max_calls or None
        self.mode = mode
        self.neck_ratio = neck_ratio
        self.spacing_m = spacing_m
        self.door_m = door_m
        self.reach_m = REACH_M
        self.clock = clock
        self.seeds: list = []          # [x_m, y_m, name]
        self.calls = 0
        self.capped = False            # the cap was reached: no more asks
        self.no_source = False         # NO_SOURCE seen: no more asks, no frames
        self.source_error: Optional[str] = None   # why a SourceRefused stopped it
        self.skipped_for_time = 0      # asks due but skipped: `fits()` said no
        self.asks = 0                  # tiered: asks made, answered locally or not
        self.unable_asks = 0           # tiered: asks no tier answered (free)
        self.local_max_unable = ROOM_LOCAL_MAX_UNABLE
        self.unable_scope = "space"    # tiered: "space" (amendment 2) or "any" (a reported variant)
        self._unable_run = 0           # consecutive unable asks (in one space)
        self._unable_at: Optional[tuple] = None   # (x, y) of the last unable ask
        # 3.70.S7 (amendment 3): "s7" -- an unable ask does not hold its space
        # for asking, a confident answer supersedes its room's unable seeds,
        # and a local answer must agree with the space; "s6" -- S6's rule.
        self.tier_rule = "s7"         # one of TIER_RULES
        self.retry_m = ROOM_RETRY_M
        self._unable_ids: set = set()   # id() of seeds an unable ask wrote
        self._local_ids: set = set()    # id() of seeds a local tier wrote
        self._seeds_ver = 0             # bumped on every change to `seeds`
        self._cut: Optional[_Cut] = None
        self._geo = None               # spacing: (cut, seeds version, distances)
        self._retry_at: Optional[float] = None
        self._failures = 0
        self.names = names
        self._frame_id: Optional[str] = None
        # 3.70.S8 (`room_label_doors`): cut with `segment_doors()` -- doorways
        # found first -- for asking and for labelling alike.
        self.doors = bool(doors)

    def _cut_map(self, m: dict):
        return (segment_doors if self.doors else segment)(m, self.neck_ratio)

    def _person_rooms(self) -> list:
        """The person's rooms on the current saved map; [] when there is none
        or the store cannot be read (a survey never stops for it)."""
        if not self._frame_id:
            return []
        try:
            store = self.names if self.names is not None else room_names.default_store()
            return store.rooms(self._frame_id)
        except Exception as e:  # noqa: BLE001 -- the names are a help, never the survey
            logger.warning("room names unreadable for %s: %s", self._frame_id, e)
            return []

    @staticmethod
    def _key(m: dict) -> tuple:
        return (m.get("map_id"), m.get("map_version"), m["width"], m["height"],
                m.get("origin_x_m"), m.get("origin_y_m"))

    def _due(self, cached: Optional[_Cut], m: dict) -> bool:
        """A new cut is made for a new map at most every RESEGMENT_S -- and at
        once for another map altogether (another map_id)."""
        if cached is None or cached.key[0] != m.get("map_id"):
            return True
        return cached.key != self._key(m) and self.clock() - cached.at >= RESEGMENT_S

    def _segments(self, m: dict, fresh: bool = False) -> _Cut:
        if fresh or self._due(self._cut, m):
            seg, d = self._cut_map(m)
            peaks = np.zeros(int(seg.max()) + 1 if seg.size and seg.max() >= 0 else 0)
            if len(peaks):
                np.maximum.at(peaks, seg[seg >= 0], d[seg >= 0])
            self._cut = _Cut(m, seg, d, peaks, self.clock())
        return self._cut

    def _wants(self, m: dict, x: float, y: float) -> bool:
        """Whether the robot standing at (x, y) is in space no ask covers --
        judged on the last cut; floor that cut has not seen is never asked
        about (wait for the next)."""
        cut = self._segments(m)
        if self.mode == "spacing":
            c = cut.cell(x, y)
            if c is None or cut.seg[c] < 0:
                return False           # not floor in the last cut: wait
            hold = self.seeds
            if self._s7():
                # Amendment 3 point 1: an unable ask does not hold its space;
                # the next ask there waits only for another viewpoint.
                if (self._unable_at is not None
                        and math.hypot(x - self._unable_at[0], y - self._unable_at[1]) < self.retry_m):
                    return False
                hold = [s for s in self.seeds if id(s) not in self._unable_ids]
            if not hold:
                return True
            if self._geo is None or self._geo[0] is not cut or self._geo[1] != self._seeds_ver:
                d = _walk_dist(cut.seg, [cut.cell(sx, sy) or (-1, -1) for sx, sy, _ in hold],
                               cut.res, self.door_m)
                self._geo = (cut, self._seeds_ver, d)
            return bool(self._geo[2][c] > self.spacing_m)
        c = cut.cell(x, y)
        if c is None or cut.seg[c] < 0:
            return False
        room = int(cut.seg[c])
        if cut.d[c] < self.neck_ratio * cut.peaks[room]:
            return False               # a doorway or a corner: not inside yet
        return not any(cut.room(sx, sy) == room for sx, sy, _ in self.seeds)

    def observe(self, m: Optional[dict], pose: Optional[dict],
                look: Callable[[], Optional[dict]],
                alive: Callable[[], bool] = lambda: True,
                fits: Callable[[], bool] = lambda: True) -> Optional[str]:
        """Called once a step with the map and the robot's pose. If the
        robot stands in space no ask covers, `look()` takes the frame to ask
        about -- now, at this pose; None means do not ask -- and the answer
        is returned; None if it did not ask. `alive()` is checked again
        after the frame: a stop that lands while it is read asks nobody.
        Errors from `look()` or the label source propagate (the caller
        skips the label, never the survey); a source error backs off."""
        if self.no_source:
            return None
        if self.max_calls and self.calls >= self.max_calls:
            self.capped = True
            return None
        if self._retry_at is not None and self.clock() < self._retry_at:
            return None
        if (not m or not m.get("usable", True) or "cells" not in m
                or not pose or not pose.get("usable")):
            return None
        x, y = pose["x_m"], pose["y_m"]
        self._frame_id = pose.get("frame_id")
        person = self._person_rooms()
        if person and room_names.named_at(person, x, y):
            return None                # a person named this room: nobody is asked
        if not self._wants(m, x, y):
            return None
        # An ask is due. `fits()` -- the caller's: does a paid call still end
        # inside its loop's deadline? -- before the frame and again after
        # it; a skip is counted (`skipped_for_time`), a later step asks.
        if not fits():
            self.skipped_for_time += 1
            return None
        frame = look()
        if frame is None or not alive():
            return None
        if not fits():
            self.skipped_for_time += 1
            return None
        tiered = getattr(self.label_fn, "tiered", False)
        if tiered:
            return self._observe_tiered(m, x, y, frame)
        self.calls += 1                # counted when SENT: a failed paid call may be billed
        try:
            name = self.label_fn(frame)
        except SourceRefused as e:
            self.no_source = True      # the call stays counted: it was sent
            self.source_error = str(e)[:200]
            return None
        except Exception:
            self._back_off()
            raise
        if name is NO_SOURCE:
            self.calls -= 1            # nobody was asked
            self.no_source = True
            return None
        if name is BUSY:
            self.calls -= 1
            return None
        if name is NOT_HERE:
            self.calls -= 1
            self._back_off()
            return None
        self._failures, self._retry_at = 0, None
        name = clean_room_name(name)
        self._add_seed(x, y, name)
        if self.max_calls and self.calls >= self.max_calls:
            self.capped = True
        return name

    @property
    def seeds_version(self) -> int:
        """Changes whenever `seeds` does; a cache of anything cut from the
        seeds keys on it (3.70.S7 drops seeds, so a length is not enough)."""
        return self._seeds_ver

    def _s7(self) -> bool:
        if not getattr(self.label_fn, "tiered", False):
            return False
        if self.tier_rule not in TIER_RULES:
            raise ValueError(f"Unknown tier rule {self.tier_rule!r}. Known: {', '.join(TIER_RULES)}")
        return getattr(self.label_fn, "tiered", False) and self.tier_rule == "s7"

    def _add_seed(self, x: float, y: float, name: str) -> list:
        seed = [round(x, 3), round(y, 3), name]
        self.seeds.append(seed)
        self._seeds_ver += 1
        return seed

    def _drop_seeds(self, drop: Callable[[list], bool]) -> None:
        keep = [s for s in self.seeds if not drop(s)]
        if len(keep) != len(self.seeds):
            gone = {id(s) for s in self.seeds} - {id(s) for s in keep}
            self._unable_ids -= gone
            self._local_ids -= gone
            self.seeds = keep          # rebound, never changed in place: a reader's list stays whole
            self._seeds_ver += 1

    def _held(self, cut: "_Cut", x: float, y: float) -> Optional[list]:
        """The seed of the nearest confident answer in this room of the cut
        (amendment 3 point 3: its name is what the space holds); None if
        there is none."""
        room = cut.room(x, y)
        if room < 0:
            return None
        best = None
        for s in self.seeds:
            if s[2] == UNCLEAR or id(s) in self._unable_ids or cut.room(s[0], s[1]) != room:
                continue
            d = math.hypot(s[0] - x, s[1] - y)
            if best is None or d < best[0]:
                best = (d, s)
        return best[1] if best else None

    def _observe_tiered(self, m: dict, x: float, y: float, frame: dict) -> Optional[str]:
        """3.70.S6: the ask goes through `label_fn.ask(frame, escalate)`. The
        cloud is due after `local_max_unable` asks in a row, in the same room
        of the cut, that no local tier answered; an unable ask costs nothing,
        keeps its place as `unclear` and is tried again at the next ask
        point. `calls` counts only the paid ones (a failed one too: sent)."""
        # "The same space": the last unable ask and this one lie in one room
        # of the CURRENT cut (a cut numbers its rooms afresh, so the room is
        # looked up by position, never remembered by id).
        cut = self._segments(m)
        run = 0
        if self._unable_at is not None:
            here = cut.room(x, y)
            if self.unable_scope == "any" or (here >= 0 and here == cut.room(*self._unable_at)):
                run = self._unable_run
        src = self.label_fn
        s7 = self._s7()
        held = self._held(cut, x, y) if s7 else None
        # S7 amendment 1 (A1): with no tier 2, no other viewpoint can help a
        # frame of a room tier 1 has no example of -- the cloud is due at once.
        need = (self.local_max_unable if not s7 or getattr(src, "local_fn", None) is not None
                else 0)
        self.asks += 1
        try:
            if s7:
                name, tier = src.ask(frame, run >= need, held=held[2] if held else None)
            else:
                name, tier = src.ask(frame, run >= self.local_max_unable)
        except SourceRefused as e:
            self.calls += 1 if src.cloud_sent else 0
            self.no_source = True
            self.source_error = str(e)[:200]
            return None
        except Exception:
            self.calls += 1 if src.cloud_sent else 0
            self._back_off()
            raise
        if name is NO_SOURCE:
            self.no_source = True
            return None
        if name is BUSY:
            return None
        if name is NOT_HERE:
            self._back_off()
            return None
        self._failures, self._retry_at = 0, None
        if name is UNABLE:
            self.unable_asks += 1
            self._unable_run, self._unable_at = run + 1, (x, y)
            seed = self._add_seed(x, y, UNCLEAR)
            if s7:
                self._unable_ids.add(id(seed))
            name = UNCLEAR
        else:
            self.calls += 1 if src.cloud_sent else 0
            self._unable_run, self._unable_at = 0, None
            name = clean_room_name(name)
            if s7 and name != UNCLEAR:
                # Amendment 3 points 2-3: the answer supersedes its room's
                # unable seeds and, when the cloud settled a disagreement,
                # the one local answer it overruled (S7 amendment 1, A2: an
                # open plan the cut leaves whole keeps its other answers).
                room = cut.room(x, y)
                settled = getattr(src, "conflicted", False) and tier == "cloud"
                self._drop_seeds(lambda s: (
                    (room >= 0 and id(s) in self._unable_ids and cut.room(s[0], s[1]) == room)
                    or (settled and s is held and id(s) in self._local_ids and s[2] != name)))
            seed = self._add_seed(x, y, name)
            if s7 and tier in ("clip", "local"):
                self._local_ids.add(id(seed))
        if self.max_calls and self.calls >= self.max_calls:
            self.capped = True
        return name

    def _back_off(self) -> None:
        self._retry_at = self.clock() + min(RETRY_MAX_S, RETRY_S * 2 ** self._failures)
        self._failures += 1

    def layer(self, m: Optional[dict]) -> Optional[dict]:
        """The map's `room_labels` block, cut fresh from THIS map (so it
        lines up with the cells it is saved beside), a person's names over
        the models' (3.160). None without a usable map."""
        if not m or not m.get("usable", True) or "cells" not in m:
            return None
        base = self._model_layer(m)
        person = self._person_rooms()
        if not person:
            return base
        try:
            return self._with_person(m, base, person)
        except Exception as e:  # noqa: BLE001 -- the model's layer stands without the names
            logger.warning("room names not applied: %s", e)
            return base

    def model_layer(self, m: Optional[dict], seeds: Optional[list] = None) -> Optional[dict]:
        """3.70 S4: the models' layer alone, cut fresh from THIS map -- what
        a survey saves with the map (a person's names are kept by 3.160's
        own store, and laid over at read). None without a usable map."""
        if not m or not m.get("usable", True) or "cells" not in m:
            return None
        return self._model_layer(m, own_cut=True, seeds=seeds)

    @staticmethod
    def _with_person(m: dict, base: dict, person: list) -> dict:
        """Every free cell of a person's named room carries that name; the
        rest keeps the model's. Vectorised (numpy over the map's cells)."""
        own = room_names.owner_grid(m, person, named_only=True).ravel()
        free = np.asarray(m["cells"]) == CELL_FREE
        names = list(base["names"])
        idx = np.asarray(base["cells"], dtype=np.int64)
        pnames = [r.get("name", "") for r in person]
        used = sorted({names[c] for c in set(idx[idx >= 0].tolist())}
                      | {pnames[o] for o in set(own[(own >= 0) & free].tolist())})
        index = {n: k for k, n in enumerate(used)}
        model = np.array([index.get(n, -1) for n in names] + [-1], dtype=np.int64)
        pers = np.array([index.get(n, -1) for n in pnames] + [-1], dtype=np.int64)
        out = np.where(idx >= 0, model[idx], -1)
        take = (own >= 0) & free
        out[take] = pers[own[take]]
        kept = sorted(set(out[out >= 0].tolist()))
        final = {k: j for j, k in enumerate(kept)}
        lut = np.full(len(used) + 1, -1, dtype=np.int64)
        for k, j in final.items():
            lut[k] = j
        out = np.where(out >= 0, lut[out], -1)
        return {"names": [used[k] for k in kept], "cells": out.tolist(),
                "person": sorted({pnames[o] for o in set(own[take].tolist())})}

    def _model_layer(self, m: dict, own_cut: bool = False, seeds: Optional[list] = None) -> dict:
        seeds = self.seeds if seeds is None else seeds
        named = [(x, y, n) for x, y, n in seeds if n != UNCLEAR]
        if own_cut:
            # 3.70 S4: a cut of its own, never the shared cache -- called on
            # a save thread while a route may be cutting too.
            seg, d = self._cut_map(m)
            cut = _Cut(m, seg, d, None, self.clock())
        else:
            cut = self._segments(m, fresh=True)
        if self.mode == "spacing":
            # Every seed walks -- an `unclear` one holds its space and names
            # nothing -- and an answer reaches REACH_M at most: a cell it
            # reaches only through two doorways stays unlabelled.
            d, owner = _walk(cut.seg, [cut.cell(x, y) or (-1, -1) for x, y, _ in seeds],
                             cut.res, self.door_m)
            names = sorted({n for _x, _y, n in named})
            index = {n: k for k, n in enumerate(names)}
            lut = np.array([index.get(n, -1) for _x, _y, n in seeds] + [-1], dtype=int)
            cells = np.where((owner >= 0) & (d < self.reach_m), lut[owner], -1)
            return {"names": names, "cells": cells.ravel().tolist()}
        seg = cut.seg
        votes: dict = {}
        for x, y, name in named:
            room = cut.room(x, y)
            if room >= 0:
                votes.setdefault(room, Counter())[name] += 1
        winners = {room: c.most_common(1)[0][0] for room, c in votes.items()}
        names = sorted(set(winners.values()))
        index = {name: k for k, name in enumerate(names)}
        lut = np.full(int(seg.max()) + 2 if seg.size else 1, -1, dtype=int)
        for room, name in winners.items():
            lut[room] = index[name]
        cells = np.where(seg >= 0, lut[seg], -1)
        return {"names": names, "cells": cells.ravel().tolist()}

    def status(self) -> dict:
        return {"mode": self.mode, "doors": self.doors, "label_calls": self.calls,
                "label_call_limit": self.max_calls, "capped": self.capped,
                "no_source": self.no_source,
                "source_error": self.source_error,
                "skipped_for_time": self.skipped_for_time,
                "asks": self.asks, "unable_asks": self.unable_asks,
                "rooms_named": sorted({n for _x, _y, n in self.seeds if n != UNCLEAR}),
                "person_named": sorted({r["name"] for r in self._person_rooms() if r.get("name")}),
                "seeds": [list(s) for s in self.seeds]}


# ---------- 3.70 S4: the labels saved with the map ----------
#
# A survey's layer is written into its inventory report -- the local file
# keyed by the saved map's `frame_id` (3.50.D5) -- so the room labels and the
# landmarks are one file, one write, under one map. The block keeps the grid
# it was cut on (size, resolution, origin), so it reads back cell for cell
# whatever map the next session holds; the cells are run-length encoded
# (a 400 x 400 map is 160,000 cells, a few hundred runs).

SAVED_FORMAT = 1
# A block whose grid is larger than this is not decoded (a damaged file must
# not allocate without bound): 1,000 x 1,000 cells, 300 m a side at 0.3 m.
MAX_SAVED_CELLS = 1_000_000


def rle(cells) -> list:
    """Flat run-length list `[value, count, value, count, ...]`."""
    out: list = []
    for v in cells:
        v = int(v)
        if out and out[-2] == v:
            out[-1] += 1
        else:
            out += [v, 1]
    return out


def unrle(runs, size: int) -> Optional[list]:
    """`rle()`'s inverse, or None if the runs do not decode to `size` cells."""
    if not isinstance(runs, list) or len(runs) % 2:
        return None
    out: list = []
    for k in range(0, len(runs), 2):
        v, n = runs[k], runs[k + 1]
        if (isinstance(v, bool) or isinstance(n, bool) or not isinstance(v, int)
                or not isinstance(n, int) or n <= 0 or len(out) + n > size):
            return None
        out.extend([v] * n)
    return out if len(out) == size else None


def saved_block(layer: dict, m: dict, seeds: list, *, mode: str,
                mission_id: Optional[str], frame_id: Optional[str] = None) -> dict:
    """The block a survey's report carries: `layer()`'s names and cells on
    map `m`, with `m`'s grid and the seeds (the asks and their answers)."""
    size = int(m["width"]) * int(m["height"])
    cells = list(layer["cells"])
    if len(cells) != size:
        raise ValueError(f"layer has {len(cells)} cells, the map {size}")
    return {"format": SAVED_FORMAT, "frame_id": frame_id, "mission_id": mission_id, "mode": mode,
            "names": list(layer["names"]), "cells_rle": rle(cells),
            "width": int(m["width"]), "height": int(m["height"]),
            "resolution_m": float(m["resolution_m"]),
            "origin_x_m": float(m["origin_x_m"]), "origin_y_m": float(m["origin_y_m"]),
            "map_version": m.get("map_version"),
            "seeds": [[float(x), float(y), str(n)] for x, y, n in seeds]}


def read_saved(block) -> Optional[dict]:
    """A saved block checked whole, with `cells` decoded; None for anything
    this module did not write (no format, a bad grid, an index past the
    names) -- a damaged block names no room rather than a wrong one."""
    try:
        if not isinstance(block, dict) or block.get("format") != SAVED_FORMAT:
            return None
        names = block["names"]
        if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
            return None
        w, h = block["width"], block["height"]
        if (not _is_int(w) or not _is_int(h) or w <= 0 or h <= 0
                or w * h > MAX_SAVED_CELLS):
            return None
        nums = (block["resolution_m"], block["origin_x_m"], block["origin_y_m"])
        if not all(_is_num(v) for v in nums) or not nums[0] > 0:
            return None
        cells = unrle(block["cells_rle"], w * h)
        if cells is None or any(c < -1 or c >= len(names) for c in set(cells)):
            return None
        seeds = block["seeds"]
        if not isinstance(seeds, list) or not all(
                isinstance(sd, list) and len(sd) == 3 and _is_num(sd[0]) and _is_num(sd[1])
                and isinstance(sd[2], str) for sd in seeds):
            return None
        if block.get("frame_id") is not None and not isinstance(block["frame_id"], str):
            return None
    except (KeyError, TypeError, ValueError):
        return None
    return {**block, "cells": cells}


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _is_num(v) -> bool:
    return (isinstance(v, (int, float)) and not isinstance(v, bool)
            and bool(np.isfinite(v)))
