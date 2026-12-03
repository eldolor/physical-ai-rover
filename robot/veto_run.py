# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
robot/veto_run.py -- 3.245: how long the safety has been refusing nav2.

nav2's twists reach the robot server at ~20 Hz; when the safety refuses
them (`safety_distance` for driver `ros`) the goal is going nowhere, and the
server knows it at once. Explore only saw it 20 s later, as a lack of
progress (3.83). `VetoRun` keeps the current run of such refusals -- one
that has not gone quiet for more than `VETO_GAP_S` -- so `GET /world/goal`
can say "refused for N s" and explore can give the goal up in seconds.

Read-only bookkeeping: it vetoes nothing and moves nothing (rule 4). Pure
and thread-safe: the wheel loop and request threads both refuse.

3.260: which refusals extend the run is `counts_as_halt()`'s: a twist the
vet stopped outright (3.245), or one whose translation was zeroed at a
confirmed drop edge while its turn passed -- nav2 kept pressing a lip for
20 s that way in 3.249.C's S5 and no refusal reached the run.

3.260.D: walls too. A translation zeroed at `depth_grid`, `scan_footprint`
or `floor_band` with the turn passing counts as the edge's does: in the live
logs 40 such presses of over 3 s under a nav2 goal (3.249.C, 3.252 P) all
ended `stalled` or `aborted`, the heading sweeping 50-130 degrees through
them, and in process no goal that went on to succeed pressed a wall for
more than 1.85 s (`evaluations/nav2-cancel-3260/walls_sweep.py`).
"""
import re
import threading
from typing import Optional

VETO_GAP_S = 1.0    # quiet longer than this: the run is over (twists come at ~20 Hz)

# 3.291: a tag is a code name in parentheses, closed at once or followed by
# its own detail -- "(floor_band)", "(scan_footprint (retrace))",
# "(stairs_pivot: a corner ...)" (a colon only after a snake_case name, so
# "(note: ...)" is prose) -- never a parenthesis that opens prose:
# "(the rear dipped 0.72cm)" was read as source `the`, "(line 30cm" as
# `line`, "(oldest 2s)" as `oldest`. A tag followed by a comma, the aged turn
# clamp's "(scan_footprint, aged 3.0 deg)", still reads none, as before: read
# as `scan_footprint` it would turn a halted run explore keeps as plain into
# a wall run (`brain/explore.py` `WALL_SOURCES`), a change of behaviour.
_TAG = re.compile(r"\((?:([a-z][a-z_]*)(?=\)| \()|([a-z]+_[a-z_]+)(?=:))")
# 3.291: a guard whose prose names itself first, with no tag in parentheses:
# the tilt guard's "tilt: backing away (...)", "tilt hold (...)", "tilt
# backing (...)", "tilt_unusable: ...", "tilt guard failed", and the stairs
# guard's "stairs near, ...", "stairs file damaged: ...". At the start of the
# detail or of a clause (after ":", ";" or "("), so "of stairs zone" is not one.
GUARD_NAMES = ("tilt_unusable", "tilt", "stairs")
_LEAD = re.compile(r"(?:^|[:;(])\s*(" + "|".join(GUARD_NAMES) + r")(?![a-z_])")


def source_tag(detail: str) -> Optional[str]:
    """The refusal's source tag, the first in its prose (a later clause, a
    pivot's, is not what stopped the move): a `(name)` tag, or a guard that
    names itself (`GUARD_NAMES`), whichever comes first --
    "forward clamped: 0.5cm <= 20cm (floor_band)" -> "floor_band";
    "rear clearance=0.0cm < min=20cm (scan_footprint (retrace))" ->
    "scan_footprint"; "tilt: backing away (the rear dipped 0.72cm)" ->
    "tilt" (3.291). None when it has none: never an English word."""
    d = detail or ""
    hits = [(m.start(), m.group(m.lastindex)) for m in (_TAG.search(d), _LEAD.search(d)) if m]
    return min(hits)[1] if hits else None


# 3.260: a translation refused at one of these counts as a halt even when the
# twist's turn passes. Only a CONFIRMED edge: it is sticky, so the move stays
# refused however the robot turns; `drop_seen` lapses and `drop_unseen` is
# floor a turn may show, so those keep 3.245's rule.
EDGE_TAGS = ("drop_edge",)
# 3.260.D: and the walls, on the data (module docstring): nav2's arcs that
# press one go nowhere, and nav2 turns more than 34 degrees by a pure
# rotation, which is never clamped and so breaks the run.
WALL_TAGS = ("depth_grid", "scan_footprint", "floor_band")
COUNTED_TAGS = EDGE_TAGS + WALL_TAGS
_TRANSLATION = re.compile(r"^\s*(forward|reverse) clamped:")


def _translation_tag(detail: str, tags) -> Optional[str]:
    for clause in (detail or "").split(";"):
        if _TRANSLATION.match(clause) and source_tag(clause) in tags:
            return source_tag(clause)
    return None


def edge_tag(detail: str) -> Optional[str]:
    """3.260: the tag of a clause "forward|reverse clamped: ... (drop_edge)"
    -- the translation zeroed at a confirmed edge -- in any position (a tilt
    or pivot clause may come first), else None."""
    return _translation_tag(detail, EDGE_TAGS)


def counted_tag(detail: str) -> Optional[str]:
    """3.260.D: the tag of the first translation clause zeroed at a confirmed
    edge, else at a wall (`COUNTED_TAGS`), else None."""
    return edge_tag(detail) or _translation_tag(detail, WALL_TAGS)


def counts_as_halt(detail: str, halted: bool) -> bool:
    """Does a `safety_distance` refusal of nav2's twist extend the veto run?
    `halted`: the vetted command was zero (3.245). Otherwise only a
    translation zeroed at a confirmed edge (3.260) or a wall (3.260.D), the
    turn let through; a turn clamp alone, `drop_seen` and `drop_unseen` are
    still moving."""
    return bool(halted or counted_tag(detail))


class VetoRun:
    def __init__(self, gap_s: float = VETO_GAP_S):
        self.gap_s = gap_s
        self._lock = threading.Lock()
        self._start: Optional[float] = None
        self._last: Optional[float] = None
        self._n = 0
        self._source: Optional[str] = None

    def note(self, t: float, detail: str = "") -> None:
        """One refusal of nav2's motion at monotonic time `t`. Its source is
        the tag of the translation clause that made it count (3.260, edge
        first), else the detail's first tag."""
        with self._lock:
            if self._last is None or t - self._last > self.gap_s:
                self._start, self._n = t, 0
            # Two threads refuse, each reading the clock before this lock: an
            # older stamp landing second is the same run (review), not a new one.
            self._last = t if self._last is None else max(self._last, t)
            self._start = min(self._start, t)
            self._n += 1
            self._source = counted_tag(detail) or source_tag(detail) or self._source

    def refused(self, t: float, detail: str, halted: bool) -> bool:
        """A `safety_distance` refusal of nav2's twist: noted when
        `counts_as_halt` says so. True when it counted."""
        if not counts_as_halt(detail, halted):
            return False
        self.note(t, detail)
        return True

    def reset(self) -> None:
        """A goal sent or cancelled: refusals before it were not its own."""
        with self._lock:
            self._start = self._last = self._source = None
            self._n = 0

    def snapshot(self, now: float) -> Optional[dict]:
        """The live run as `GET /world/goal` reports it, or None when there
        is none (never one, or its last refusal is more than `gap_s` old)."""
        with self._lock:
            if self._last is None or now - self._last > self.gap_s:
                return None
            return {"for_s": round(self._last - self._start, 2),
                    "age_s": round(max(0.0, now - self._last), 2),
                    "n": self._n, "source": self._source}
