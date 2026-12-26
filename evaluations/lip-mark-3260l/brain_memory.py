#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.260.L: what the BRAIN's own floor memory holds when a goal ends refused at
`drop_edge`. In process, uncounted, design seeds. The simulator shares one drop
guard between the server's and the brain's safety layers; on the real path each has
its own, so here the brain gets one that folds only when its own layer reads.

    python evaluations/lip-mark-3260l/brain_memory.py on|evidence [--poll]

--poll: it also folds once a tick (what the design would add).
"""
import json
import math
import sys
from multiprocessing import Pool
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "evaluations/lip-escape-3260k")]
MODE, POLL = sys.argv[1] if len(sys.argv) > 1 else "on", "--poll" in sys.argv


def chain(lips):
    """Samples chained to one in the corridor ahead, and their span in cm. The
    corridor is read by 5 cm cells, so a sample may lie one cell outside it."""
    from robot.drop_guard import LIP_LINK_CM, _linked
    near = _linked(lips, LIP_LINK_CM)
    seen = {i for i, (a, l) in enumerate(lips) if 0 < a <= 72.7 and abs(l) <= 19.6}
    stack = list(seen)
    while stack:
        for j in near[stack.pop()]:
            if j not in seen:
                seen.add(j)
                stack.append(j)
    pts = [lips[i] for i in seen]
    return len(pts), round(max((math.dist(p, q) for p in pts for q in pts), default=0.0))


def one(job):
    import brain.explore as ex
    import sweep
    from robot.drop_guard import DropGuard
    rows, init, ended = [], ex.ExploreAgent.__init__, ex.ExploreAgent._goal_ended

    def fresh(self, *a, **k):
        init(self, *a, **k)
        g = self.safety._drop_guard()
        mine = DropGuard(g.half_len, g.half_wid, g.side_margin)
        self.safety._drop_guard = lambda: mine
        if POLL:
            step = self.step

            def folded(*x, **y):
                mine.update(self.safety.robot, self.safety.robot.get_depth_grid())
                return step(*x, **y)
            self.step = folded

    def end(self, state, now):
        press = self._edge_press(self._goal, self.clock()) if self._goal else None
        if press or (self._goal or {}).get("veto_source") == "drop_edge":
            n, span = chain(self.safety._drop_guard().lips())
            g = self._goal
            p = self._pose()
            moved = round(math.hypot(p["x_m"] - g["from"][0], p["y_m"] - g["from"][1]), 2) if g.get("from") else None
            m = self.safety._drop_guard()
            rows.append([state, n, span, len(rows), moved, m.folds, [list(map(str, self.safety.forward_clearance()))]])
        return ended(self, state, now)
    ex.ExploreAgent.__init__, ex.ExploreAgent._goal_ended = fresh, end
    r = sweep.run(job)
    ex.ExploreAgent.__init__, ex.ExploreAgent._goal_ended = init, ended
    return {"held_by": r.get("held_by"), "fell": r.get("fell"), "skipped": bool(r.get("skipped")), "house": job["house"], "ends": rows}


if __name__ == "__main__":
    import sweep
    jobs = [{**j, "cm": 5, "limit": 60.0, "on": False, "drop": MODE} for j in sweep.lips(4, 1, "memory")]
    if MODE == "evidence":
        jobs = [{**j, "only": None} for j in jobs]      # any hold: most are not `drop_edge` there
    with Pool(2) as p:
        out = [r for r in p.imap_unordered(one, jobs) if not r["skipped"]]
    ends = [e for r in out for e in r["ends"]]
    print(json.dumps({"mode": MODE, "poll": POLL, "runs": len(out), "refused_ends": len(ends), "no_edge_held": sum(e[1] == 0 for e in ends),
                      "span_cm": sorted(e[2] for e in ends),
                      "held_by": [str(r["held_by"]) for r in out], "falls": sum(bool(r["fell"]) for r in out), "none_held": [e for e in ends if not e[1]], "folds": sum(e[5] for e in ends)}))
