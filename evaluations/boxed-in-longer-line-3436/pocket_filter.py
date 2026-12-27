# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.436: draws the `pocket` starts again and counts what amendment 1's check threw out, by house set and stop.

    python evaluations/boxed-in-longer-line-3436/pocket_filter.py [--jobs=2]
"""
import json
import logging
import math
import random
import sys
from collections import Counter
from multiprocessing import Pool

import missions3436 as m


def one(a):
    logging.disable(logging.CRITICAL)
    house, n, used, kept = a
    from sim.maps import build_world
    seen, out, held = Counter(), [], m.old.HOUSES
    w, real = build_world(house), m._way

    def way(w_, x, y, deg):
        ok = real(w_, x, y, deg)
        seen["poses with no clear way"] += not ok
        return ok

    def holds(house_, start):
        good = True
        for cm in (5, 20):
            r = m.mission(house_, start, "frontier", cm, stands_s=math.inf, limit_s=60.0)
            s = r["still"]
            ok = bool(s and not s[-1]["later"] and s[-1]["at_s"] <= 10.0)
            seen[f"thrown out at {cm} cm"] += not ok
            good = good and ok
        seen["poses tried by the check"] += 1
        seen["thrown out"] += not good
        return good
    m._way, m._holds = way, holds
    out = m._draw(("pocket", house, n, used))
    assert out == kept, (house, out, kept)
    return ("simulator" if house in held else "ProcTHOR"), seen, len(out), w is not None


def main(jobs):
    from sim.maps.procthor import usable
    starts = json.loads((m.HERE / "starts.json").read_text())
    used = {h: set() for h in m.old.HOUSES}
    for h, s in ([(h, s) for _, _, h, s in m.old.starts("known") + m.old.starts("fresh")] + [(h, s) for h, _, s in m.old.pockets()]
                 + [(r["house"], r["start"]) for k in ("design", "judge") for r in starts[k] if r["house"] in used]):
        used[h].add((int(s[0]), int(s[1])))
    kept = {}
    for r in starts["pocket"]:
        kept.setdefault(r["house"], []).append(r["start"])
    pool = [f"procthor:train:{n}" for n in _shuffled(usable("train"))]
    first = 1 + max(pool.index(r["house"]) for k in ("design", "judge") for r in starts[k] if r["house"] in pool)
    last = max(pool.index(h) for h in kept if h in pool)
    todo = [(h, 4, used[h], kept[h]) for h in m.old.HOUSES] + [(h, 1, (), kept.get(h, [])) for h in pool[first:last + 1]]
    with Pool(jobs) as p:
        rows = p.map(one, todo, chunksize=1)
    for which in ("simulator", "ProcTHOR"):
        mine = [r for r in rows if r[0] == which]
        print(which, json.dumps({"houses tried": len(mine), "houses with none": sum(not r[2] for r in mine),
                                 "kept": sum(r[2] for r in mine), **sum((r[1] for r in mine), Counter())}))


def _shuffled(pool):
    random.Random("3436-houses").shuffle(pool)
    return pool


if __name__ == "__main__":
    main(int(dict(a[2:].split("=") for a in sys.argv[1:]).get("jobs", 2)))
