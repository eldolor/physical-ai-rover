# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.325 criterion b: one digest per consumer of a round-3 outline value.

Run from the repo root of the tree being measured (before: dev, after: the
branch):  python evaluations/body-outline-3325/digest.py [part ...]

Parts (all by default):
  wedge     robot/wedge_watch.py: the spot centres `spot_ahead` puts at the
            ahead the robot server uses (SPOT_AHEAD_M before; the body's
            `spot_ahead_m` after) and the sets SpotBook posts for a fixed
            series of wedges, some within the dedupe distance of a live spot
            (SPOT_DEDUPE_M before; the book's 2r after), with their radii
  survey    tests/survey_sweep.py's 9 surveys (3 starts in each of its three
            houses), each row plus every small-room goal `_small_room_goal`
            returned (SMALL_ROOM_CLEARANCE_M before; the body's after)
  frontier  3.316's frontier part (evaluations/body-outline-3316/digest.py),
            unchanged: MIN_FRONTIER_M keeps its value
"""
import hashlib
import importlib.util
import json
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))
logging.disable(logging.CRITICAL)


def _sha(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=repr).encode()).hexdigest()


def _rover():
    from robot.body import nominal
    return nominal().footprint


def wedge():
    from robot import wedge_watch as ww
    fp = _rover()
    ahead = ww.spot_ahead_m(fp) if hasattr(ww, "spot_ahead_m") else ww.SPOT_AHEAD_M
    r = ww.spot_r_m(fp, ahead) if hasattr(ww, "spot_ahead_m") else ww.spot_r_m(fp)
    book = ww.SpotBook(r_m=r)
    out = []
    for k in range(16):
        # every fourth pose 0.2 m from the one before: its spot within the
        # dedupe distance of a live one (posts nothing)
        x0 = 0.1 * k if k % 4 else 0.1 * (k - 1) + 0.2
        x, y = ww.spot_ahead(x0, 0.05 * k * k % 1.0, 30.0 * (k - (k % 4 == 0)), ahead)
        out.append([round(x, 9), round(y, 9), book.add(10.0 * k, x, y, session="s")])
    print(f"wedge    {_sha(out)}  {len(out)} adds, ahead {ahead!r} r {r!r}, "
          f"{sum(o[2] is None for o in out)} deduped")


def survey():
    from brain import explore as E
    from tests import survey_sweep as sw
    goals = []
    orig = E.ExploreAgent._small_room_goal

    def spy(self, *a, **kw):
        g = orig(self, *a, **kw)
        if g is not None:
            goals.append(repr(g))
        return g

    E.ExploreAgent._small_room_goal = spy
    rows = []
    for h in sw.HOUSES:
        for st in sw.starts(h):
            del goals[:]
            row = sw.run(h, st)
            rows.append([row, list(goals)])
    print(f"survey   {_sha(rows)}  {len(rows)} surveys: "
          f"{[(r[0]['house'], r[0].get('outcome'), len(r[1])) for r in rows]}")


def frontier():
    path = Path.cwd() / "evaluations/body-outline-3316/digest.py"
    spec = importlib.util.spec_from_file_location("digest3316", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.frontier()


if __name__ == "__main__":
    parts = sys.argv[1:] or ["wedge", "survey", "frontier"]
    for p in parts:
        globals()[p]()
