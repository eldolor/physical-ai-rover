# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.460.B: where bar 4's wrong landmarks come from, on a TUNING seed only
(4608, 4609). SIMULATOR, synthetic boxes. The `floor` arm of sweep.py, with
every landmark's sightings kept beside it.

    python evaluations/real-sightings-3460/diagnose.py 4608 [--no-top]

`--no-top`: the rule as it was at 1069150a, before M216: what the section's
table of causes was read from.
"""
import json
import math
import statistics
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import sweep as sw  # noqa: E402
from brain import inventory as inv  # noqa: E402

REACH_M = sw.CAMERA["max_range_m"] + sw.CAMERA["ahead_m"]


class Kept(inv.Inventory):
    """The inventory, with each landmark's sightings: (cell, source, range,
    bearing error, pose)."""

    def __init__(self):
        super().__init__()
        self.kept, self._now, self._pose = {}, None, None

    def observe(self, detections, pose, scan, **kw):
        self._pose, self._pan = pose, kw.get("pan_deg", 0.0)
        super().observe(detections, pose, scan, **kw)

    def _range_of(self, det, returns, bearing, camera):
        r, source = super()._range_of(det, returns, bearing, camera)
        if r is not None and self._pose is not None:      # None: the sweep's own count, before the first frame
            x, y = ((c + .5) * sw.CELL_M for c in det["cell"])
            true_b, true_r = inv._bearing_to(self._pose, x, y)
            px, py = inv._place(self._pose, bearing, r)
            bx, by = inv._place(self._pose, bearing, true_r)
            self._now = {"cell": det["cell"], "source": source, "true_m": true_r, "range_m": r,
                         "off_m": math.hypot(px - x, py - y), "bearing_off_m": math.hypot(bx - x, by - y)}
        return r, source

    def _count_look(self, lm, *a):
        self.kept.setdefault(lm.id, []).append(self._now)
        super()._count_look(lm, *a)

    def _absorb(self, keep, others):
        for o in others:
            self.kept[keep.id] += self.kept.pop(o.id, [])
        super()._absorb(keep, others)


class Bench(sw.Bench):
    def __init__(self, *a):
        super().__init__(*a)
        self.stores = {"floor": Kept()}

    def _bar2(self, *a):
        pass

    def result(self):
        store, out = self.stores["floor"], []
        for lm in store.landmarks:
            d = lm.as_dict()
            seen = store.kept[lm.id]
            off = self._off(d, True)
            bad = [s for s in seen if s["off_m"] > sw.RIGHT_M] or seen
            sources = {s["source"] for s in bad}
            merged = len({s["cell"] for s in seen}) > 1
            cause = ("merged" if merged else
                     "bearing" if statistics.median(s["bearing_off_m"] for s in bad) > sw.RIGHT_M else
                     "range")
            out.append({"right": off <= sw.RIGHT_M, "looks": min(3, lm.hits), "cause": cause,
                        "source": sources.pop() if len(sources) == 1 else "both",
                        "beyond": statistics.median(s["true_m"] for s in bad) > REACH_M,
                        "longer": statistics.median(s["range_m"] - s["true_m"] for s in bad) > 0,
                        "sightings": len(seen), "reported": d["reported"]})
        return {"marks": out}


def job(j):
    if NO_TOP:
        inv.LIDAR_PLANE_M = -1.0
    sw.Bench, sw.ARMS = Bench, ("floor",)
    full = sw.Bench._detections

    def only(self, frame):
        # Every arm's draws are made, in the sweep's order, so these are its frames.
        sw.ARMS = ALL
        try:
            return {"floor": full(self, frame)["floor"]}
        finally:
            sw.ARMS = ("floor",)
    Bench._detections = only
    return sw.mission(j)["marks"]


ALL, NO_TOP = sw.ARMS, "--no-top" in sys.argv


def main(seed):
    with ProcessPoolExecutor(max_tasks_per_child=1) as ex:
        marks = [m for r in ex.map(job, [(h, k, seed) for h in sw.HOUSES for k in range(sw.MISSIONS)])
                 for m in r]
    wrong = [m for m in marks if not m["right"]]

    def table(*keys):
        return {" / ".join(map(str, k)): v for k, v in
                sorted(Counter(tuple(m[f] for f in keys) for m in wrong).items(), key=lambda t: -t[1])}
    print(json.dumps({"seed": seed, "note": "tuning; simulator, no detector runs here",
                      "rule": "1069150a" if NO_TOP else "M216",
                      "landmarks": len(marks), "wrong": len(wrong),
                      "by_looks_all": {str(k): v for k, v in sorted(Counter(m["looks"] for m in marks).items())},
                      "wrong_by_source_beyond_reach": table("source", "beyond"),
                      "wrong_by_looks": table("looks"), "wrong_by_cause": table("cause", "source"),
                      "wrong_range_too_long": table("source", "longer"),
                      "wrong_by_all": table("source", "beyond", "looks", "cause", "longer")}, indent=1))


if __name__ == "__main__":
    main(int(sys.argv[1]))
