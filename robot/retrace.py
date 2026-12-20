# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
retrace.py -- 3.224: reverse along the body's own track
(`docs/plans/ros-alignment/3.224-reverse-retrace.md`).

With the lidar's view astern hidden by the mast (3.218), the only ground
known to be clear behind the body is ground the body itself occupied a
moment ago. `RetraceTrack` keeps that track -- a pose dead-reckoned from the
signed wheel travel and the body's heading -- and answers how far straight
back the body may go while staying on it.

3.248 (`docs/plans/ros-alignment/3.248-covered-floor-escape.md`): the track
also keeps the floor the chassis outline actually covered -- small cells in
the track's own frame, each stamped with when the outline last lay wholly
over it -- and `covered_room_cm()` answers how far straight back the body may
go with its outline staying on that floor. It is never less than the 3.224
room: `reverse_clearance()` takes the larger.

Pure and thread-safe: `robot/safety.py` feeds it from whichever thread asks
for a clearance (the wheel loop, a verb, a request), and it never touches
the robot itself.
"""
import math
import threading
from collections import deque
from typing import Optional

import numpy as np

# The user's choice and its bounds (3.224's design; criteria 1-3).
RETRACE_MAX_CM = 50.0        # never offer more than this behind the body
RETRACE_WINDOW_S = 120.0     # older track is forgotten: something may have moved in
RETRACE_LATERAL_CM = 3.0     # off the reverse line by more: not the same ground
RETRACE_HEADING_DEG = 10.0   # turned by more: the swept footprint differs
RETRACE_V_M_S = 0.10         # the ROS path's reverse speed cap while retracing
# A jump in the wheel travel between two samples larger than this is not
# motion (a board reboot, an odometer reset): the track is dropped.
JUMP_M = 0.5
# Samples closer than this along the path add nothing (the wheel loop asks
# 20 times a second); a heading change of a degree still records one.
MIN_STEP_M = 0.005
# 3.248: driving forward this far from the lowest wheel travel of a back-out
# ends it, and the next back-out gets the full cap again. Above explore's
# escape creep (about 10 cm: CREEP_SPEED for NUDGE_S), so a reverse, creep,
# reverse cycle stays one back-out (review); far above a turn's scrub;
# below a goal's drive, so a long mission never wears the cap down.
RENEW_M = 0.20
MAX_SAMPLES = 2000
# Motion seen across a gap longer than this was not watched (review: the
# fallback controller's track across a ROS spell, the brain's sparse asks,
# an idle reboot): its shape is unknown, so the track starts afresh there.
GAP_S = 0.5
# 3.286: there is deliberately no bridge for a gap over GAP_S. Net wheel
# travel and net heading do not bound the path between two late samples (a
# metre forward, a pivot, a metre back and a pivot back nets to nothing), so
# a track kept across a gap could place the body on floor it is not on; the
# gap's measured cause (the brain's own advisory track, not the robot
# server's) needed none. Code review, 2026-12-02.

# 3.248: the covered floor. Since 3.311 the outline is the body's own
# (`RetraceTrack(body)`: its description's footprint, `robot/body.py`), the
# expression robot/safety.py's `Geometry` uses; it was the Rover's, written
# out here (Y8's grep missed it, Y9 recorded it).
COVER_CELL_CM = 1.0          # a cell counts only when the outline lay wholly over it
# A point of the outline tested against the cells is moved this far inward
# first. A covered cell lies wholly inside an outline the body occupied, so
# a tested point on one is truly covered floor, and the outline itself lies
# at most this far beyond it: the body may sweep at most this (plus the
# spacing between tested points) outside floor it truly covered. 3.224's
# tolerances allow up to ~5 cm (3 cm lateral plus a corner swung 10 deg).
# It is also the slack a line-up turn needs: at 2 cm a heading 2-4 deg off
# the old track still backs out 30 cm.
COVER_INSET_CM = 2.0
COVER_STEP_CM = 0.5          # how finely a back-out is walked
COVER_EDGE_STEP_CM = 1.0     # spacing of the tested points along the rear edge
# Old cells are dropped every this many stamps (they are ignored once older
# than RETRACE_WINDOW_S either way; this only bounds the memory).
COVER_PRUNE_EVERY = 200
# The line-up (3.248 design A; since 3.256 a person's REVERSE too, the
# user's D1): a REVERSE refused for want of room astern may first turn
# in place by at most this much, to a heading from which the covered room
# clears the bar by at least this much more (a back-out worth the turn).
LINE_UP_MAX_DEG = 60.0
LINE_UP_GAIN_CM = 10.0
# A line-up that lands short of that (a real turn ends a degree or so off)
# may be corrected by one more, smaller, line-up: this many in all.
LINE_UP_TRIES = 2
# 3.256 (D2, the user's "back out in legs"): autonomy's REVERSE whose lane
# ends before the distance it asked for lines up again with the next part of
# the track and backs out again, at most this many legs in one REVERSE. A
# leg is worth its turn when the covered room clears the bar by at least
# LEG_GAIN_CM: the line-up first looks for LINE_UP_GAIN_CM, then this. The
# bar at each leg's end is the REVERSE's own (20 cm, or 3 cm at creep).
LINE_UP_LEGS = 4
# 3.256: a line-up turn keeps the outline, inset by this on every side, on
# covered floor at every degree it passes -- the same tolerance a back-out
# has (COVER_INSET_CM). Without it a leg's line-up swept a corner 2.99 cm
# outside floor truly covered (criterion 2's bar 2.5); with it the most was
# 2.3 cm. Tighter cost legs (1.5 cm: 16 of 24 backed out; 1.75: 21; 2.0: 24;
# 3.256 amendment 1). This binds only the turns the line-up chooses; every
# turn also meets the pivot guard (blind, on a lidar body, refused: 3.274).
PIVOT_COVER_INSET_CM = COVER_INSET_CM
LEG_GAIN_CM = 4.0

# 3.376.B (3.248.C, the user's "trust the lidar astern", 2026-12-02; its form,
# "seen floor", the user's choice 2026-12-20): the floor the lidar saw clear.
# The mast hides every beam from about 134 to 180 degrees either side (3.218's
# 40 scans), and a straight 10 cm reverse sweeps beams 139-157 degrees: no
# single scan sees that floor, so the track remembers what earlier scans saw.
SEEN_CELL_CM = 2.0           # the cells a scan stamps, in the track's frame
SEEN_WINDOW_S = 10.0         # a cell is seen this long: something may move in
SEEN_REVERSE_CM = 10.0       # the seen room is offered until a back-out has gone this far
SEEN_RANGE_CM = 60.0         # a beam stamps at most this far from the lidar
SEEN_SHORT_CM = 3.0          # ... and stops this short of its return
SEEN_EVERY_S = 0.1           # at most one stamp per this (10 a second)
# A turning body smears a scan: a beam's bearing now may be off by the turn
# during the revolution and the scan's age. The turn is read over this either
# side of the scan's time; each beam's clear length is cut to the shortest of
# its neighbours within that turn plus the pad; past the max nothing is stamped.
SEEN_SPREAD_S = 0.1
SEEN_SMEAR_PAD_DEG = 1.0
SEEN_SMEAR_MAX_DEG = 20.0
SEEN_SIDE_CM = 1.0           # the swept outline is tested this much wider a side
SEEN_STEP_CM = 0.5           # how finely a back-out is walked
SEEN_ROOM_MAX_CM = 50.0      # the walk stops here: room past it changes no vet
SEEN_PRUNE_EVERY = 100
_SEEN_KEY = 1 << 32          # a cell (i, j) is the int i * _SEEN_KEY + j


def outline_of(body) -> tuple:
    """3.311: `body`'s outline as the covered floor uses it, `(half_length,
    half_width)` in cm from its description's footprint -- the expression
    robot/safety.py's `Geometry` uses, so the Rover's is exactly 12.65 by
    11.55. Raises ValueError unless both are positive and finite."""
    hl = float(body.footprint.length_m) * 50.0
    hw = float(body.footprint.width_m) * 50.0
    if not (math.isfinite(hl) and math.isfinite(hw) and hl > 0.0 and hw > 0.0):
        raise ValueError(f"retrace: footprint {body.footprint!r} is not a positive size")
    return (hl, hw)


def _wrap_deg(a: float) -> float:
    return (a + 180.0) % 360.0 - 180.0


class RetraceTrack:
    """The body's recent poses, newest last: `(t, x_m, y_m, heading_deg)`."""

    # 3.376.B: the floor the lidar saw counts (a straight reverse's room, a
    # line-up turn's floor). False holds it off: dev before 3.376.B, and the
    # tests that pin 3.224's and 3.248's mechanisms on a body with no mast.
    seen_on = True

    def __init__(self, body):
        """`body`: the `robot.body.BodyDescription` whose outline covers the
        floor (only its `footprint` is read). None: an outline not known yet
        (a controller whose body could not be read when it was built): poses
        are kept, but no floor is stamped or offered as covered until
        `set_body()` gives one -- never guessed, so it can only refuse more."""
        self._lock = threading.Lock()
        # The outline's (half-length, half-width) in cm, one tuple: one write,
        # one read, never a half-changed pair (review). None: not known yet.
        self._outline: Optional[tuple] = None
        self._poses: deque = deque(maxlen=MAX_SAMPLES)
        self._s: Optional[float] = None       # the last signed wheel travel, m
        self._t: Optional[float] = None       # when the last sample came, kept or not
        # 3.248: (i, j) -> when the outline last lay wholly over that cell.
        self._cells: dict = {}
        self._stamps = 0
        # 3.376.B: cell key -> when the lidar last saw that floor clear.
        self._seen: dict = {}
        self._seen_t: Optional[float] = None  # the last stamp's clock time
        self._seen_stamps = 0
        self._backed_m = 0.0                  # how far back from the most forward travel
        self._peak_s: Optional[float] = None  # the most forward wheel travel of this back-out
        self._low_s: Optional[float] = None   # the least since that peak
        # 3.253: the last time a track that held poses was dropped, and why
        # (`DROP_REASONS`), for the refusal's diagnosis; `drops` counts them.
        self.last_drop: Optional[tuple] = None
        self.drops = 0
        # 3.286: the silence (s) before the sample that was dropped for being
        # unwatched, for the log line; None for any other drop.
        self.last_gap_s: Optional[float] = None
        if body is not None:
            self.set_body(body)

    def set_body(self, body) -> None:
        """Judge the covered floor by `body`'s outline from now on. Raises
        (keeping nothing) on a footprint that is not a positive, finite size
        (`outline_of`). A changed outline forgets the floor stamped under the
        old one: those cells say where a different rectangle lay. An outline
        given to a track that had none (a body read late) stamps the newest
        pose at once: the floor under the body now is covered; the floor
        driven before the body was read is not (its poses are kept for
        3.224's straight-line room, but a stamp each would hold the lock for
        up to a second)."""
        self.set_outline(outline_of(body))

    def set_outline(self, outline: tuple) -> None:
        """`set_body()` with the outline already checked (`outline_of`)."""
        with self._lock:
            if outline == self._outline:
                return
            had = self._outline is not None
            self._cells = {}
            self._outline = outline
            if not had and self._poses:
                self._stamp(*self._poses[-1])

    @property
    def outline_cm(self) -> Optional[tuple]:
        """`(half_length, half_width)` in cm, or None while not known."""
        return self._outline

    def reset(self, reason: str = "reset", t: Optional[float] = None) -> None:
        with self._lock:
            self.last_gap_s = None
            self._drop(reason, t)

    def _drop(self, reason: str, t: Optional[float]) -> None:
        """Clear the track, noting why when it held anything. Lock held."""
        if self._poses:
            self.drops += 1
            self.last_drop = (t if t is not None else self._t, reason)
        self._clear()

    def _clear(self) -> None:
        self._poses.clear()
        self._s = None
        self._t = None
        self._cells.clear()
        self._seen.clear()
        self._seen_t = None
        self._backed_m = 0.0
        self._peak_s = None
        self._low_s = None

    def update(self, t: float, travel_m: Optional[float], heading_deg: Optional[float]) -> None:
        """One sample: `travel_m` the signed mean wheel travel since start
        (forward positive), `heading_deg` the body's heading. Either None
        (unusable wheels or odometry) drops the track: an unknown motion
        cannot be retraced."""
        if (travel_m is None or heading_deg is None
                or not math.isfinite(travel_m) or not math.isfinite(heading_deg)):
            self.reset("unusable wheels or odometry", t)
            return
        with self._lock:
            last_t, self._t = self._t, t
            gap_s = None
            fresh = self._s is None or not self._poses or abs(travel_m - self._s) > JUMP_M
            why = ("a jump in the wheel travel"
                   if self._s is not None and abs(travel_m - self._s) > JUMP_M else None)
            if not fresh:
                ds = travel_m - self._s
                _, x, y, h0 = self._poses[-1]
                turn = _wrap_deg(heading_deg - h0)
                moved = abs(ds) >= MIN_STEP_M or abs(turn) >= 1.0
                if not moved:
                    return
                gap = None if last_t is None else t - last_t
                fresh = gap is None or gap > GAP_S
                if fresh:
                    why = f"unwatched motion (no sample for over {GAP_S:g} s)"
                    gap_s = gap
            if fresh:
                self.last_gap_s = gap_s
                self._drop(why, t)
                self._t = t
                self._poses.append((t, 0.0, 0.0, heading_deg))
                self._s = travel_m
                self._peak_s = self._low_s = travel_m
                self._stamp(t, 0.0, 0.0, heading_deg)
                return
            mid = math.radians(h0 + turn / 2.0)
            nx, ny = x + ds * math.cos(mid), y + ds * math.sin(mid)
            self._poses.append((t, nx, ny, heading_deg))
            self._s = travel_m
            # One back-out is measured from its most forward wheel travel, as
            # 3.224's cap is from the run's most forward pose. A turn's
            # samples (ds ~ 0, scrub either sign) barely move it; driving
            # forward RENEW_M from the back-out's lowest point ends it, and
            # the next one starts from there (reviews: turn scrub used the
            # cap up; a peak kept for the whole track wore it to nothing).
            if self._peak_s is None or travel_m - self._low_s >= RENEW_M:
                self._peak_s = self._low_s = travel_m
            else:
                self._peak_s = max(self._peak_s, travel_m)
                self._low_s = min(self._low_s, travel_m)
            self._backed_m = self._peak_s - travel_m
            self._stamp(t, nx, ny, heading_deg)

    def _stamp(self, t: float, x_m: float, y_m: float, heading_deg: float) -> None:
        """Mark every cell the outline at this pose lies wholly over (all
        four of its corners inside the rectangle). Lock held."""
        if self._outline is None:
            return                                # no outline yet: nothing covered
        hl, hw = self._outline
        c = COVER_CELL_CM
        cx, cy = x_m * 100.0, y_m * 100.0
        h = math.radians(heading_deg)
        ux, uy = math.cos(h), math.sin(h)
        reach = math.hypot(hl, hw)
        i0, i1 = math.floor((cx - reach) / c), math.floor((cx + reach) / c)
        j0, j1 = math.floor((cy - reach) / c), math.floor((cy + reach) / c)
        eps = 1e-9

        def inside(px, py):
            dx, dy = px - cx, py - cy
            return (abs(dx * ux + dy * uy) <= hl + eps
                    and abs(-dx * uy + dy * ux) <= hw + eps)

        # Corner membership per grid vertex, then each cell from its four.
        verts = {}
        for i in range(i0, i1 + 2):
            for j in range(j0, j1 + 2):
                verts[i, j] = inside(i * c, j * c)
        cells = self._cells
        for i in range(i0, i1 + 1):
            for j in range(j0, j1 + 1):
                if (verts[i, j] and verts[i + 1, j] and verts[i, j + 1]
                        and verts[i + 1, j + 1]):
                    cells[i, j] = t
        self._stamps += 1
        if self._stamps % COVER_PRUNE_EVERY == 0:
            old = [k for k, v in cells.items() if t - v > RETRACE_WINDOW_S]
            for k in old:
                del cells[k]

    def _covered(self, px_cm: float, py_cm: float, now: float) -> bool:
        c = COVER_CELL_CM
        seen = self._cells.get((math.floor(px_cm / c), math.floor(py_cm / c)))
        return seen is not None and now - seen <= RETRACE_WINDOW_S

    def covered_room_cm(self, now: float, turn_deg: float = 0.0) -> float:
        """3.248: how far straight back the body may go with its outline
        (inset by `COVER_INSET_CM` at its sides, the room counted from the
        bumper) staying on covered floor, in cm -- at its
        heading, or after turning in place by `turn_deg` (clockwise positive,
        the project's heading sense: a RIGHT turn adds). The area a straight
        reverse newly sweeps is traced by the rear edge, so that edge is walked back in `COVER_STEP_CM`
        steps until a point of it leaves covered cells. Capped at
        `RETRACE_MAX_CM` less how far the body has backed from the most
        forward wheel travel of this back-out (one back-out never covers more
        than the cap; driving forward `RENEW_M` ends a back-out). 0.0 with no
        track."""
        with self._lock:
            return self._covered_room(now, turn_deg)

    def line_up_deg(self, now: float, need_cm: float, max_deg: float = LINE_UP_MAX_DEG,
                    step_deg: float = 1.0, also=None, on_cover: bool = False
                    ) -> Optional[float]:
        """3.248: a turn in place (clockwise positive, at most `max_deg`
        either way, in `step_deg` steps) after which `covered_room_cm()`
        exceeds `need_cm` and `also(turn)`, when given, is true; None if
        there is none. The band of such turns nearest the current heading
        (clockwise first between two of the same size) is found, and its
        MIDDLE is answered: a real turn lands a degree or two off, and the
        band's edge would then fall short. 0.0 when the heading already
        has the room. The search runs on a snapshot, outside the lock, so
        the wheel loop's samples never wait on it (review). `on_cover`
        (3.256): the turn itself must also keep the outline on covered floor
        at every step it passes (`_pivot_pose_covered`)."""
        snap = self._snapshot()
        if snap is None:
            return None
        swept = {}

        def pivot_on_cover(turn):
            # 3.256: every heading the turn passes keeps the outline on
            # covered floor (see `_pivot_pose_covered`), memoised per step.
            # Not the heading it starts at (review): the body is there, and
            # a doubt about its own cells must not silence every line-up.
            k = int(round(turn / step_deg))
            sign = 1 if k >= 0 else -1
            for j in range(sign, k + sign, sign):
                if j not in swept:
                    swept[j] = snap._pivot_pose_covered(now, j * step_deg)
                if not swept[j]:
                    return False
            return True

        def ok(turn):
            return (snap._covered_room(now, turn) > need_cm
                    and (not on_cover or pivot_on_cover(turn))
                    and (also is None or also(turn)))

        n = int(max_deg / step_deg + 1e-9)
        for k in range(n + 1):
            for sign in ((1.0,) if k == 0 else (1.0, -1.0)):
                if not ok(sign * k * step_deg):
                    continue
                if k == 0:
                    return 0.0
                far = k
                while far + 1 <= n and ok(sign * (far + 1) * step_deg):
                    far += 1
                return sign * (k + far) / 2.0 * step_deg
        return None

    def _snapshot(self) -> Optional["RetraceTrack"]:
        """A copy of what the covered room reads (the newest pose, the
        cells, the reverse travel), taken under the lock; None with no
        track."""
        with self._lock:
            if not self._poses:
                return None
            snap = RetraceTrack(None)
            snap._outline = self._outline              # the outline it was stamped by
            snap._poses.append(self._poses[-1])
            snap._cells = dict(self._cells)
            snap._seen = dict(self._seen) if self.seen_on else {}
            snap._backed_m = self._backed_m
            return snap

    def _pivot_pose_covered(self, now: float, turn_deg: float) -> bool:
        """3.256: whether the outline, turned in place by `turn_deg` and
        inset by `PIVOT_COVER_INSET_CM`, lies on covered cells all round
        (its perimeter tested every `COVER_EDGE_STEP_CM`). Lock held or a
        snapshot. A corner inset by the inset on both axes lies that times
        sqrt(2) inside the real corner, so a pivot passing it sweeps at most
        about that outside floor truly covered."""
        outline = self._outline
        if not self._poses or outline is None:
            return False
        _, x, y, h = self._poses[-1]
        h = math.radians(h + turn_deg)
        ux, uy = math.cos(h), math.sin(h)
        nx, ny = -uy, ux
        hl = outline[0] - PIVOT_COVER_INSET_CM
        hw = outline[1] - PIVOT_COVER_INSET_CM
        cx, cy = x * 100.0, y * 100.0
        na = max(1, math.ceil(2.0 * hl / COVER_EDGE_STEP_CM))
        nb = max(1, math.ceil(2.0 * hw / COVER_EDGE_STEP_CM))
        pts = ([(-hl + 2.0 * hl * k / na, s * hw) for k in range(na + 1) for s in (-1, 1)]
               + [(s * hl, -hw + 2.0 * hw * k / nb) for k in range(1, nb) for s in (-1, 1)])
        # 3.376.B: floor the lidar saw clear counts as the turn's floor too
        # (a seen-floor back-out leaves the body off covered floor, and the
        # creep's line-up must still find its lane).
        seen = self.seen_on and bool(self._seen)
        return all(self._covered(px, py, now) or (seen and self._seen_at(px, py, now))
                   for px, py in ((cx + a * ux + b * nx, cy + a * uy + b * ny) for a, b in pts))

    def _covered_room(self, now: float, turn_deg: float) -> float:
        """`covered_room_cm()` with the lock held."""
        outline = self._outline
        if not self._poses or outline is None:
            return 0.0
        _, x, y, h = self._poses[-1]
        h += turn_deg
        cap = RETRACE_MAX_CM - self._backed_m * 100.0
        if cap <= 0.0:
            return 0.0
        ux, uy = math.cos(math.radians(h)), math.sin(math.radians(h))
        nx, ny = -uy, ux
        hl = outline[0] - COVER_INSET_CM
        hw = outline[1] - COVER_INSET_CM
        n = max(1, math.ceil(2.0 * hw / COVER_EDGE_STEP_CM))
        edge = [-hw + 2.0 * hw * k / n for k in range(n + 1)]
        bx, by = x * 100.0 - hl * ux, y * 100.0 - hl * uy     # rear edge's centre
        room, d = 0.0, 0.0
        while d <= cap + COVER_INSET_CM + 1e-9:
            px, py = bx - d * ux, by - d * uy
            if not all(self._covered(px + b * nx, py + b * ny, now) for b in edge):
                break
            room = d
            d += COVER_STEP_CM
        # The tested edge sits COVER_INSET_CM inside the bumper: counted from
        # the bumper, so along the heading the room ends where covered floor
        # does (the inset is lateral slack only), and a body that has been
        # nowhere has none (its inset edge can slide over its own footprint).
        return round(max(0.0, min(room - COVER_INSET_CM, cap)), 1)

    def best_lane(self, now: float, max_deg: float = LINE_UP_MAX_DEG,
                  step_deg: float = 2.0) -> tuple:
        """3.253: the most covered room within `max_deg` of the heading, as
        `(room_cm, turn_deg)` (clockwise positive); `(0.0, 0.0)` with no
        track. A diagnosis for a refusal, not a vet: it ignores the lidar."""
        snap = self._snapshot()
        if snap is None:
            return 0.0, 0.0
        n = int(max_deg / step_deg + 1e-9)
        best = (snap._covered_room(now, 0.0), 0.0)
        for k in range(1, n + 1):
            for sign in (1.0, -1.0):
                turn = sign * k * step_deg
                room = snap._covered_room(now, turn)
                if room > best[0]:
                    best = (room, turn)
        return best

    # ---- 3.376.B: the floor the lidar saw clear ----

    def _pose_at(self, t: float) -> Optional[tuple]:
        """The track's pose at clock time `t`, `(t, x_m, y_m, heading_deg)`:
        the newest pose for `t` at or after it (nothing recorded since), the
        two poses around `t` interpolated, None before the oldest pose (the
        motion before the track began is unknown). Lock held."""
        poses = self._poses
        if not poses:
            return None
        if t >= poses[-1][0]:
            return poses[-1]
        if t < poses[0][0]:
            return None
        later = None
        for p in reversed(poses):
            if p[0] <= t:
                if later is None or later[0] <= p[0]:
                    return p
                f = (t - p[0]) / (later[0] - p[0])
                return (t, p[1] + (later[1] - p[1]) * f, p[2] + (later[2] - p[2]) * f,
                        p[3] + _wrap_deg(later[3] - p[3]) * f)
            later = p
        return None

    def see_due(self, now: float) -> bool:
        """3.376.B: whether `see()` would stamp now (its rate limit), so the
        caller samples the track's pose first only when it will (review: a
        stale newest pose placed the scan, and read its turn, too early)."""
        if not self.seen_on:
            return False
        with self._lock:
            last = self._seen_t
            return last is None or not 0.0 <= now - last < SEEN_EVERY_S

    def see(self, now: float, scan: dict, lidar_x_m: float,
            scan_t: Optional[float] = None) -> bool:
        """3.376.B: stamp the floor `scan` shows clear, as seen at `scan_t`
        (the clock time it was taken; `now` when not known: an instant scan).
        Along each beam, 2 cm cells from the lidar (`lidar_x_m` ahead of
        base_link) to `SEEN_SHORT_CM` short of its return, at most
        `SEEN_RANGE_CM`; a beam with no return is clear to `SEEN_RANGE_CM`.
        Each beam's length is first cut to the shortest of its neighbours
        within the body's turn over `SEEN_SPREAD_S` either side of `scan_t`
        plus `SEEN_SMEAR_PAD_DEG`, so a bearing the turn smeared by that much
        still lands on floor truly clear; past `SEEN_SMEAR_MAX_DEG` nothing
        is stamped. A cell is seen when its CENTRE lies within the clear
        length of both beams either side of its bearing. The mast is not
        special: its beams return at about 3 cm and stamp nothing (the
        Rover's scans, 3.218), and a single dropped beam among them is cut by
        its neighbours. A simulator that casts no mast sees through it, so
        a simulated Rover must cast one (`evaluations/reverse-refused-376/`).
        At most one stamp per `SEEN_EVERY_S`; none without a track, an
        outline, or a pose over the turn window. True when it stamped."""
        if not scan or not scan.get("usable") or not scan.get("ranges_m"):
            return False
        with self._lock:
            if not self._poses or self._outline is None:
                return False
            last = self._seen_t
            if last is not None and 0.0 <= now - last < SEEN_EVERY_S:
                return False
            t = now if scan_t is None else min(float(scan_t), now)
            pose = self._pose_at(t)
            # The turn is always read over 2 x SEEN_SPREAD_S: around the
            # scan's time when the track has poses after it, else the span
            # ending now (an instant scan reads the same window a real
            # one's revolution and age would).
            end = min(now, t + SEEN_SPREAD_S)
            after = self._pose_at(end)
            before = self._pose_at(end - 2.0 * SEEN_SPREAD_S)
            if pose is None or before is None or after is None:
                return False
            smear = abs(_wrap_deg(after[3] - before[3]))
            if smear > SEEN_SMEAR_MAX_DEG:
                return False
            self._seen_t = now
            ranges = scan["ranges_m"]
            inc = float(scan["angle_increment_deg"])
            a0 = float(scan["angle_min_deg"])
            n = len(ranges)
            r = np.array([SEEN_RANGE_CM if v is None else float(v) * 100.0 - SEEN_SHORT_CM
                          for v in ranges], dtype=float)
            r = np.clip(np.nan_to_num(r, nan=0.0), 0.0, SEEN_RANGE_CM)
            a = np.radians(a0 + inc * np.arange(n))
            lx = lidar_x_m * 100.0
            k = math.ceil((smear + SEEN_SMEAR_PAD_DEG) / abs(inc)) if inc else 0
            if k:
                full = abs(n * inc - 360.0) < abs(inc) / 2.0
                cut = r.copy()
                for sft in range(1, min(k, n) + 1):
                    if full:
                        cut = np.minimum(cut, np.minimum(np.roll(r, sft), np.roll(r, -sft)))
                    else:                           # not a full circle: no neighbour is clear
                        cut[:sft] = 0.0
                        cut[-sft:] = 0.0
                        cut[sft:] = np.minimum(cut[sft:], r[:-sft])
                        cut[:-sft] = np.minimum(cut[:-sft], r[sft:])
                r = cut
            # Each cell whose CENTRE lies within the clear length of both
            # beams either side of its bearing is seen: a centre is never
            # judged by a beam that only grazed its cell.
            _, x, y, h = pose
            ux, uy = math.cos(math.radians(h)), math.sin(math.radians(h))
            # The lidar in the track's frame (its heading is clockwise, so
            # body-left is (uy, -ux)).
            lx_t, ly_t = x * 100.0 + lx * ux, y * 100.0 + lx * uy
            c = SEEN_CELL_CM
            i = np.arange(math.floor((lx_t - SEEN_RANGE_CM) / c),
                          math.floor((lx_t + SEEN_RANGE_CM) / c) + 1)
            j = np.arange(math.floor((ly_t - SEEN_RANGE_CM) / c),
                          math.floor((ly_t + SEEN_RANGE_CM) / c) + 1)
            ci, cj = np.meshgrid(i, j, indexing="ij")
            ci, cj = ci.ravel(), cj.ravel()
            ex, ey = (ci + 0.5) * c - lx_t, (cj + 0.5) * c - ly_t
            bx = ex * ux + ey * uy                  # body frame: ahead
            by = ex * uy - ey * ux                  # body frame: left
            d = np.hypot(bx, by)
            bearing = np.degrees(np.arctan2(-by, bx))     # clockwise, 0 ahead
            f = (bearing - a0) / inc
            full = abs(n * inc - 360.0) < abs(inc) / 2.0
            lo = np.floor(f).astype(np.int64)
            hi = lo + 1
            if full:
                clear = np.minimum(r[lo % n], r[hi % n])
            else:
                ok = (lo >= 0) & (hi < n)
                clear = np.where(ok, np.minimum(r[np.clip(lo, 0, n - 1)],
                                                r[np.clip(hi, 0, n - 1)]), 0.0)
            hit = d <= clear
            keys = ci[hit].astype(np.int64) * _SEEN_KEY + cj[hit].astype(np.int64)
            self._seen.update(dict.fromkeys(set(keys.tolist()), t))
            self._seen_stamps += 1
            if self._seen_stamps % SEEN_PRUNE_EVERY == 0:
                self._seen = {kk: v for kk, v in self._seen.items() if now - v <= SEEN_WINDOW_S}
            return True

    def _seen_at(self, px_cm: float, py_cm: float, now: float) -> bool:
        c = SEEN_CELL_CM
        v = self._seen.get(math.floor(px_cm / c) * _SEEN_KEY + math.floor(py_cm / c))
        return v is not None and now - v <= SEEN_WINDOW_S

    def seen_cells(self, now: float) -> list:
        """3.376.B: the centres `(x_cm, y_cm)` of the cells seen within
        `SEEN_WINDOW_S`, in the track's frame (for ground-truth checks)."""
        c = SEEN_CELL_CM
        with self._lock:
            out = []
            for kk, v in self._seen.items():
                if now - v > SEEN_WINDOW_S:
                    continue
                i, j = divmod(kk, _SEEN_KEY)
                if j >= _SEEN_KEY // 2:
                    i, j = i + 1, j - _SEEN_KEY
                out.append(((i + 0.5) * c, (j + 0.5) * c))
            return out

    def newest_pose(self) -> Optional[tuple]:
        """`(t, x_m, y_m, heading_deg)`, the newest pose, or None."""
        with self._lock:
            return self._poses[-1] if self._poses else None

    def seen_room_cm(self, now: float) -> float:
        """3.376.B: how far straight back the body may go with every point
        its outline (plus `SEEN_SIDE_CM` a side) newly sweeps on floor seen
        within `SEEN_WINDOW_S` or covered (3.248), in cm counted from the
        bumper: the rear edge is walked back in `SEEN_STEP_CM` steps until a
        point of it is on neither. Offered only until this back-out has
        travelled `SEEN_REVERSE_CM` (the user's short reverse), 0.0 after,
        and 0.0 with no track or nothing seen."""
        if not self.seen_on:
            return 0.0
        with self._lock:
            outline = self._outline
            if not self._poses or outline is None or not self._seen:
                return 0.0
            if self._backed_m * 100.0 >= SEEN_REVERSE_CM:
                return 0.0
            _, x, y, h = self._poses[-1]
            ux, uy = math.cos(math.radians(h)), math.sin(math.radians(h))
            nx, ny = -uy, ux
            hl, hw = outline[0], outline[1] + SEEN_SIDE_CM
            m = max(1, math.ceil(2.0 * hw / COVER_EDGE_STEP_CM))
            edge = [-hw + 2.0 * hw * k / m for k in range(m + 1)]
            bx, by = x * 100.0 - hl * ux, y * 100.0 - hl * uy     # the rear bumper's centre
            room, d = 0.0, 0.0
            while d <= SEEN_ROOM_MAX_CM + 1e-9:
                px, py = bx - d * ux, by - d * uy
                if not all(self._seen_at(qx, qy, now) or self._covered(qx, qy, now)
                           for qx, qy in ((px + b * nx, py + b * ny) for b in edge)):
                    break
                room = d
                d += SEEN_STEP_CM
            return round(room, 1)

    def describe(self, now: float) -> dict:
        """3.253: what the track holds now, for a refusal's diagnosis: its
        poses, the covered cells still inside `RETRACE_WINDOW_S`, the oldest
        such cell's age, and the last drop (`last_drop`) and how long ago."""
        with self._lock:
            ages = [now - v for v in self._cells.values() if now - v <= RETRACE_WINDOW_S]
            seen = sum(1 for v in self._seen.values() if now - v <= SEEN_WINDOW_S)
            drop = self.last_drop
            return {"poses": len(self._poses), "cells": len(ages), "seen": seen,
                    "oldest_s": round(max(ages), 1) if ages else None,
                    "last_drop": drop[1] if drop else None,
                    "last_drop_ago_s": (round(now - drop[0], 1)
                                        if drop and drop[0] is not None else None)}

    def room_cm(self, now: float) -> float:
        """How far straight back the body may go on its own track, in cm:
        walking back from the newest pose, the farthest distance behind it
        (along its heading) of a contiguous run of poses within
        `RETRACE_LATERAL_CM` of the reverse line and `RETRACE_HEADING_DEG`
        of the heading, none older than `RETRACE_WINDOW_S`; capped at
        `RETRACE_MAX_CM` less how far the body has already backed up from
        the run's most forward pose, so one back-out never covers more
        than `RETRACE_MAX_CM` of track, however long the track. 0.0 with no
        such run."""
        with self._lock:
            if not self._poses:
                return 0.0
            _, px, py, ph = self._poses[-1]
            ux, uy = math.cos(math.radians(ph)), math.sin(math.radians(ph))
            best, ahead = 0.0, 0.0
            for t, x, y, h in reversed(self._poses):
                if now - t > RETRACE_WINDOW_S or abs(_wrap_deg(h - ph)) > RETRACE_HEADING_DEG:
                    break
                dx, dy = px - x, py - y
                along = dx * ux + dy * uy             # positive: that pose is behind now
                if abs(dx * uy - dy * ux) * 100.0 > RETRACE_LATERAL_CM:
                    break
                best = max(best, along * 100.0)
                ahead = max(ahead, -along * 100.0)    # backed up from there already
            return round(max(0.0, min(best, RETRACE_MAX_CM - ahead)), 1)
