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
"""
import re
import threading
from typing import Optional

VETO_GAP_S = 1.0    # quiet longer than this: the run is over (twists come at ~20 Hz)

_TAG = re.compile(r"\(([a-z_]+)[ )]")


def source_tag(detail: str) -> Optional[str]:
    """The refusal's source tag, the first `(name)` of its prose (a later
    clause, a pivot's, is not what stopped the move):
    "forward clamped: 0.5cm <= 20cm (floor_band)" -> "floor_band";
    "rear clearance=0.0cm < min=20cm (scan_footprint (retrace))" ->
    "scan_footprint". None when it has none."""
    m = _TAG.search((detail or "") + " ")
    return m.group(1) if m else None


class VetoRun:
    def __init__(self, gap_s: float = VETO_GAP_S):
        self.gap_s = gap_s
        self._lock = threading.Lock()
        self._start: Optional[float] = None
        self._last: Optional[float] = None
        self._n = 0
        self._source: Optional[str] = None

    def note(self, t: float, detail: str = "") -> None:
        """One refusal of nav2's motion at monotonic time `t`."""
        with self._lock:
            if self._last is None or t - self._last > self.gap_s:
                self._start, self._n = t, 0
            # Two threads refuse, each reading the clock before this lock: an
            # older stamp landing second is the same run (review), not a new one.
            self._last = t if self._last is None else max(self._last, t)
            self._start = min(self._start, t)
            self._n += 1
            self._source = source_tag(detail) or self._source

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
