# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.431 bars 5-8, 12 and 13: 3.252's mission harness, the setting off and on.

`evaluations/near-field-3252/sweep.py`'s `_run`, unchanged: 3.239's starts,
MissionRunner -> explore -> the safety layer -> MockRobot, the floor band on.
With the setting ON every SafetyController a mission makes shares ONE memory,
as the robot server's two do (amendment 1, D9), and each mission reports how
many used it. Arms by phantoms: C clean, Q `SIM_DEPTH_PHANTOM=0.2`, P 0.6,
W `0.2,20,30` (bar 12, outside 3.252's model).

Every vet the memory decides is checked on ground truth: a straight vet whose
binding reading is the memory's, and a turn the memory refuses (it is asked
only after the turn guard, the drop and the stairs passed, so a refusal there
is the memory's alone). For a straight vet the same vet is asked again with
the memory taken out; it is the memory's refusal when its room is at or under
the bar the vet is held to and the other answer's is not. `true`: a wall,
solid or low cell lies within TRUE_CM of the binding point.

    python evaluations/blind-strip-3431/missions.py <OFF|ON> <C|Q|P|W> <survey|find> <out.json>
"""

import json
import logging
import math
import os
import sys
import time
from multiprocessing import Pool
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

ARMS = {"C": None, "Q": "0.2", "P": "0.6", "W": "0.2,20,30"}
TRUE_CM = 3.0
CELL_CM = 30.0


def _load(name, rel):
    import importlib.util
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _truth_near(world, x_cells, y_cells):
    """Is a wall, solid or low cell within TRUE_CM of the point (cells)?"""
    from sim import renderer
    r = TRUE_CM / CELL_CM
    solid = world.solid_cells
    for cy in range(int(math.floor(y_cells - r)), int(math.floor(y_cells + r)) + 1):
        for cx in range(int(math.floor(x_cells - r)), int(math.floor(x_cells + r)) + 1):
            if renderer._cell_at(world.layout, cx, cy) == "#" or (cx, cy) in solid:
                dx = max(cx - x_cells, 0.0, x_cells - (cx + 1))
                dy = max(cy - y_cells, 0.0, y_cells - (cy + 1))
                if math.hypot(dx, dy) <= r:
                    return True
    return False


def _instrument(SC, world_of, events):
    """Wrap the class's memory answers; restore with the returned undo."""
    import numpy as np
    from robot.safety import _corridor_rooms, _BandHold
    fwd, rev, piv = SC.forward_clearance, SC.reverse_clearance, SC.blind_strip_pivot_blocked

    def where(self, x, y_left):
        w = world_of()
        th = w.theta                     # grid y-down: theta grows to the RIGHT
        X = w.x + (x * math.cos(th) + y_left * math.sin(th)) / CELL_CM
        Y = w.y + (x * math.sin(th) - y_left * math.cos(th)) / CELL_CM
        return _truth_near(w, X, Y)

    def straight(orig, direction):
        def wrapped(self, *a, **k):
            out = orig(self, *a, **k)
            if out[1] != "blind_strip_memory" or self.blind_strip is None:
                return out
            mem, self.blind_strip = self.blind_strip, None
            try:
                other = orig(self, *a, **k)
            finally:
                self.blind_strip = mem
            need = self.required_clearance_cm(self._asked_v_m_s, self._creep_asked)
            decided = out[0] <= need and (other[0] is None or other[0] > need)
            xs, ys = mem.points(_BandHold._pose(self.robot))
            rooms = _corridor_rooms(direction * xs, np.abs(ys), self.geometry)
            i = int(np.argmin(rooms))
            events.append({"kind": "forward" if direction > 0 else "reverse",
                           "decided": bool(decided), "room": out[0], "other": other[0],
                           "true": where(self, float(xs[i]), float(ys[i]))})
            return out
        return wrapped

    def turn(self, omega, exact=False):
        out = piv(self, omega, exact)
        if out and "blind_strip_memory" in out:
            xs, ys = self.blind_strip.points(_BandHold._pose(self.robot))
            hl, hw = self.geometry.half_len_cm, self.geometry.half_wid_cm
            d = np.hypot(np.maximum(np.abs(xs) - hl, 0.0), np.maximum(np.abs(ys) - hw, 0.0))
            i = int(np.argmin(d))
            events.append({"kind": "turn", "decided": True, "room": float(d[i]), "other": None,
                           "true": where(self, float(xs[i]), float(ys[i]))})
        return out

    SC.forward_clearance = straight(fwd, +1)
    SC.reverse_clearance = straight(rev, -1)
    SC.blind_strip_pivot_blocked = turn

    def undo():
        SC.forward_clearance, SC.reverse_clearance, SC.blind_strip_pivot_blocked = fwd, rev, piv
    return undo


def job(task):
    setting, arm, house, x, y, heading, kind = task
    if ARMS[arm] is None:
        os.environ.pop("SIM_DEPTH_PHANTOM", None)
    else:
        os.environ["SIM_DEPTH_PHANTOM"] = ARMS[arm]
    os.environ.pop("ROBOT_BLIND_STRIP_MEMORY", None)
    logging.disable(logging.WARNING)
    from robot import safety
    from robot.blind_strip import BlindStripMemory
    SC = safety.SafetyController
    s52 = _load("sweep3252", "evaluations/near-field-3252/sweep.py")
    init = SC.__init__
    made, events, worlds = [], [], []
    mem = BlindStripMemory() if setting == "ON" else False
    s37 = _load("sweep3239", "evaluations/hazard-kit-3239/sweep.py").s37
    hw = s37.house_world

    def kept(*a, **k):
        w = hw(*a, **k)
        worlds.append(w)
        return w

    def forced(self, robot, *a, **k):
        k["blind_strip_memory"] = mem
        init(self, robot, *a, **k)
        made.append(self)
    SC.__init__ = forced
    s37.house_world = kept
    undo = _instrument(SC, lambda: worlds[-1], events) if setting == "ON" else (lambda: None)
    t0 = time.time()
    try:
        row = s52.run((arm, house, x, y, heading, kind))
    finally:
        SC.__init__ = init
        s37.house_world = hw
        undo()
    row.update(setting=setting, phantom=ARMS[arm], controllers=len(made),
               sharing=sum(c.blind_strip is mem for c in made) if mem else 0,
               memory=mem.stats() if mem else None,
               binds=len(events),
               decided=sum(e["decided"] for e in events),
               decided_true=sum(e["decided"] and e["true"] for e in events),
               decided_false=sum(e["decided"] and not e["true"] for e in events),
               decided_kinds={k: sum(e["decided"] and e["kind"] == k for e in events)
                              for k in ("forward", "reverse", "turn")},
               wall_s_job=round(time.time() - t0, 1))
    return row


def summary(rows):
    good = [r for r in rows if "error" not in r and not r.get("capped")]
    med = lambda v: sorted(v)[len(v) // 2] if v else None  # noqa: E731
    return {"missions": len(rows), "left_out": len(rows) - len(good),
            "coverage_median": med([r["coverage"] for r in good]),
            "low_contacts": sum(r["low_contacts"] for r in good),
            "other_contacts": sum(r["other_contacts"] for r in good),
            "outcomes": {o: sum(r["outcome"] == o for r in good)
                         for o in sorted({r["outcome"] for r in good})},
            "binds": sum(r["binds"] for r in good), "decided": sum(r["decided"] for r in good),
            "decided_true": sum(r["decided_true"] for r in good),
            "decided_false": sum(r["decided_false"] for r in good),
            "controllers": sorted({r["controllers"] for r in good}),
            "sharing": sorted({r["sharing"] for r in good})}


def main(setting, arm, kind, out, limit=None):
    s39 = _load("sweep3239", "evaluations/hazard-kit-3239/sweep.py")
    s37 = s39.s37
    jobs = [(h, *st) for h in s37.HOUSES for st in s37.starts(h, s39.SCATTER, s39.SALT)]
    if limit:
        jobs = jobs[:int(limit)]
    tasks = [(setting, arm, h, x, y, hd, kind) for h, x, y, hd in jobs]
    t = time.time()
    with Pool(4, maxtasksperchild=1) as pool:
        rows = pool.map(job, tasks, chunksize=1)
    res = {"setting": setting, "arm": arm, "kind": kind, "summary": summary(rows),
           "wall_s": round(time.time() - t), "rows": rows}
    Path(out).write_text(json.dumps(res, indent=1, default=str) + "\n")
    print(json.dumps({"setting": setting, "arm": arm, "kind": kind, **res["summary"]}), flush=True)


if __name__ == "__main__":
    main(*sys.argv[1:])
