# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/tilt-record-3331G/pin.py -- 3.331.G's instrument: the tilt
guard on 3.247's and 3.315's sweep rows (`tests/tilt_sweep.py`), with and
without record mode.

Every call into the guard (`update`, `limit`, `confirm`, `refuses_verb`,
`backoff_command`, `stop_backoff`, `clear`) and its answer is traced and
hashed, with the row's own answer, so "unchanged to the bit" is a digest
compare (criterion 6). `dev.json` was written by this script at `origin/dev`
before any of G's code; `tests/test_tilt_record_3331g.py` re-runs `ROWS`
with the key unset and compares.

With record mode (`--record`), `TiltGuard(record=True)` is put in the
sweep's place, and every read that sees a leading end's dip at or over the
hard limit while watching is checked to trip on that read (criterion 1).

    python evaluations/tilt-record-3331G/pin.py --out dev.json        # at origin/dev
    python evaluations/tilt-record-3331G/pin.py --record --out record.json
    python evaluations/tilt-record-3331G/pin.py --full --record --out full-record.json
"""

from __future__ import annotations

import argparse
import functools
import hashlib
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from robot import tilt_guard as tg          # noqa: E402
from tests import tilt_sweep as ts          # noqa: E402

TRACED = ("update", "limit", "confirm", "refuses_verb", "backoff_command", "stop_backoff", "clear")

# The pinned rows: 3.247's edges (front and reverse) and false-stop bumps,
# 3.315's transitions (up, down, every manoeuvre) and its stairwell. Small
# enough for the suite; `--full` adds the rest of the sweeps' grid.
ROWS = (
    [("run", ("edge", b, v, 0, 1, 1, True, None, None)) for b in ("nominal", "stiff")
     for v in (0.05, 0.2, 0.6)]
    + [("run", ("edge", "nominal", v, 40, 2, 1, True, None, None)) for v in (0.1, 0.3)]
    + [("run", (k, "nominal", 0.2, 0, 3, 1, True, None, None)) for k in ("corner", "threshold_edge")]
    + [("run", ("edge", "nominal", v, 20, 1, -1, True)) for v in (0.05, 0.1)]
    + [("run", ("flat", "nominal", 0.3, 20, 1, 1, True, bump)) for bump in ("threshold", "doormat", "cable")]
    + [("transition", (h, up, False, 30, m, 0.2, "nominal", 1)) for h in (0.006, 0.02)
       for up in (False, True) for m in ("forward", "reverse", "stop_go", "pivot")]
    + [("stair", (0.15, "nominal", 0.1, 0, 1, d)) for d in (1, -1)]
)


def full_rows() -> list:
    return ([("run", a) for a in ts.edge_args(n=2)]
            + [("run", a) for a in ts.reverse_args(n=2)]
            + [("run", a) for a in ts.bump_args(n=1)]
            + [("transition", a) for a in ts.transition_args(bodies=("nominal", "stiff"), n=1)]
            + [("stair", a) for a in ts.stair_args(n=1)])


class Tracer:
    """Wraps the guard's methods for one row: every call and its answer
    into a digest; with `hard_m`, the reads that should have tripped."""

    def __init__(self, hard_m=None):
        self.h = hashlib.sha256()
        self.calls = 0
        self.hard_m = hard_m
        self.missed = []        # reads at or over the hard limit, watching, that did not trip
        self.guard = None

    def wrap(self, name, fn):
        tracer = self

        @functools.wraps(fn)
        def inner(self_, *a, **kw):
            tracer.guard = self_
            before = (self_.state, self_.trips)
            out = fn(self_, *a, **kw)
            tracer.calls += 1
            tracer.h.update(repr((name, a, kw, out, self_.state, self_.trips,
                                  self_.front_drop, self_.rear_drop)).encode())
            if (tracer.hard_m is not None and name == "update" and a and a[0] is not None
                    and before[0] == tg.WATCHING):
                d = a[0]
                over = ((d >= 0 and self_.front_drop >= tracer.hard_m)
                        or (d <= 0 and self_.rear_drop >= tracer.hard_m))
                if over and self_.trips == before[1]:
                    tracer.missed.append((round(self_.front_drop * 100, 3),
                                          round(self_.rear_drop * 100, 3), d))
            return out
        return inner


def run_row(row, record: bool = False) -> dict:
    kind, args = row
    hard = getattr(tg, "HARD_DROP_M", None) if record else None
    tracer = Tracer(hard)
    saved = {n: getattr(tg.TiltGuard, n) for n in TRACED}
    saved_cls = ts.TiltGuard
    try:
        for n in TRACED:
            setattr(tg.TiltGuard, n, tracer.wrap(n, saved[n]))
        if record:
            ts.TiltGuard = functools.partial(tg.TiltGuard, record=True)
        if kind == "run":
            out = ts.one(args)
        elif kind == "transition":
            out = ts.transition(*args)
        else:
            out = ts.stair_one(args)
    finally:
        for n, fn in saved.items():
            setattr(tg.TiltGuard, n, fn)
        ts.TiltGuard = saved_cls
    g = tracer.guard
    res = {"row": [kind, list(args)], "out": out, "calls": tracer.calls,
           "trace": tracer.h.hexdigest()}
    if record and g is not None:
        res["would_trips"] = g.would_trips
        res["missed_hard"] = tracer.missed
        res["real_trips"] = g.trips
        res["trip_drop_cm"] = (g.last_trip or {}).get("drop_cm") if g.trips else None
    return res


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--record", action="store_true")
    ap.add_argument("--full", action="store_true")
    ap.add_argument("--out", required=True)
    ap.add_argument("--jobs", type=int, default=1)
    a = ap.parse_args(argv)
    rows = full_rows() if a.full else ROWS
    if a.jobs > 1:
        import multiprocessing
        with multiprocessing.Pool(a.jobs) as pool:
            out = pool.starmap(run_row, [(r, a.record) for r in rows], chunksize=4)
    else:
        out = [run_row(r, a.record) for r in rows]
    path = a.out if os.path.isabs(a.out) else os.path.join(os.path.dirname(__file__), a.out)
    with open(path, "w") as f:
        json.dump(out, f, indent=1, sort_keys=True)
    print(f"{len(out)} rows -> {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
