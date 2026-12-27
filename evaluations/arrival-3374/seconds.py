# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/arrival-3374/seconds.py

3.374.C's diagnosis: where C4's seconds go. Runs again the missions of an
arm's committed rows that arrived, through `sweep.py`'s own `run`, and keeps
one line a tick from the first detected frame within 0.6 m to the first
arrived frame: the arrival readout, the ground-truth distance, what explore
did and the simulated seconds it took. Reads and records only: nothing here
steers. `rows_match` says whether each run gave the committed row again.

    python evaluations/arrival-3374/seconds.py run A2 OUT.jsonl
    python evaluations/arrival-3374/seconds.py show OUT.jsonl
"""

import importlib.util
import json
import math
import re
import statistics
import sys
from multiprocessing import Pool
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
KINDS = ("graze", "low")
NEAR_M = 0.6
# (Not `sim_s`: it ends up to 0.4 s apart from run to run, after the arrival.)
SAME = ("outcome", "ticks", "frames_detected", "frames_near", "first_gate_near_s",
        "first_near_s", "first_arrived_s", "arrivals_judged", "target_contacts")


def _sweep():
    if "sweep3374" not in sys.modules:
        spec = importlib.util.spec_from_file_location("sweep3374", Path(__file__).with_name("sweep.py"))
        mod = importlib.util.module_from_spec(spec)
        sys.modules["sweep3374"] = mod
        spec.loader.exec_module(mod)
    return sys.modules["sweep3374"]


def kind_of(tick):
    """What a tick spent its time on."""
    d, a = str(tick["detail"]), tick["action"]
    if d.startswith("closing in"):
        turn = a in ("LEFT", "RIGHT")
        return ("close-in " + ("turn" if turn else "forward")
                + ("" if tick["executed"] else " refused"))
    if "holding for the arrival's next frame" in d:
        return "hold (B4)"
    if d.startswith("nav2 ") or a == "GOAL":
        return "goal: " + str(tick["goal"])
    if a in ("LOOK_LEFT", "LOOK_RIGHT", "LOOK_CENTER"):
        return "look"
    if a in ("LEFT", "RIGHT"):
        return "queued turn" + ("" if tick["executed"] else " refused")
    if a in ("REVERSE", "FORWARD"):
        return "queued " + a.lower() + ("" if tick["executed"] else " refused")
    return "other: " + re.sub(r"[-\d.]+", "#", d)[:40]


def _off(point, cells):
    """Metres from a place in the house to the nearest point of the target's
    cells (0 on them), or None."""
    if point is None or not cells:
        return None
    x, y = point[0] / 0.3, point[1] / 0.3
    return round(0.3 * min(math.hypot(max(cx - x, 0, x - cx - 1), max(cy - y, 0, y - cy - 1))
                           for cx, cy in cells), 3)


def traced(args):
    sweep = _sweep()
    from brain.explore import ExploreAgent
    ticks, held = [], {}
    record = sweep._Frames.record

    def noted(self, scene, readout):
        record(self, scene, readout)
        held.update(cells=self.cells, row={**self.rows[-1], "floor_m": readout.get("floor_m"),
                                           "bearing": (scene.get("_perception") or {}).get("bearing_deg"),
                                           "pan": (scene.get("_perception") or {}).get("pan_deg")})
    sweep._Frames.record = noted
    choose = ExploreAgent._choose_tick

    def chosen(self, frame, scene):
        pose = self._pose()
        out = choose(self, frame, scene)
        row = held.get("row", {})
        memo = self._sighting_memo
        seen = memo[3] if memo is not None and memo[0] == self._ticks else None
        floor = None
        if row.get("floor_m") is not None and row.get("bearing") is not None:
            a = math.radians(pose["heading_deg"] + row["bearing"])
            floor = (pose["x_m"] + row["floor_m"] * math.sin(a), pose["y_m"] - row["floor_m"] * math.cos(a))
        ticks.append({**row, "seen_err_m": _off(seen, held.get("cells")),
                      "floor_err_m": _off(floor, held.get("cells")), "goal": (self._goal or {}).get("kind"),
                      "action": out[0], "executed": bool(out[1]), "detail": str(out[2])[:140]})
        return out
    ExploreAgent._choose_tick = chosen
    row = sweep.run(args)
    for a, b in zip(ticks, ticks[1:]):
        a["took_s"] = round(b["t"] - a["t"], 2)
    g, n = row.get("first_gate_near_s"), row.get("first_arrived_s")
    keep = [t for t in ticks if g is not None and n is not None and g - 1e-6 <= round(t["t"], 2) <= n]
    return {"row": row, "ticks": keep}


def run(arm, out):
    sweep = _sweep()
    out.parent.mkdir(parents=True, exist_ok=True)
    old, todo = {}, []
    for kind in KINDS:
        for r in sweep.rows_of(arm, kind):
            if r.get("first_arrived_s") is not None:
                key = (arm, kind, r["house"], r["x"], r["y"], r["heading"])
                old[key] = r
                todo.append((*key, False))
    with Pool(sweep.WORKERS, maxtasksperchild=1) as pool, out.open("w") as f:
        for t in pool.imap_unordered(traced, todo):
            r = t["row"]
            was = old[(r["arm"], r["kind"], r["house"], r["x"], r["y"], r["heading"])]
            t["rows_match"] = all(r.get(k) == was.get(k) for k in SAME)
            f.write(json.dumps(t) + "\n")
            f.flush()
            print(r["kind"], r["house"], r.get("outcome"), "match", t["rows_match"], r.get("error") or "",
                  file=sys.stderr, flush=True)


# The seconds' groups, in the order `split` tries them.
GROUPS = ("goal, target in view and within 0.6 m", "goal, target in view, farther",
          "goal, target out of view", "close-in turns", "close-in forward and hold",
          "back off, look, queued turn, wait")


def group_of(tick):
    k = kind_of(tick)
    if k.startswith("goal"):
        if not tick["detected"]:
            return GROUPS[2]
        return GROUPS[0] if tick["range_m"] is not None and tick["range_m"] <= NEAR_M else GROUPS[1]
    if k.startswith("close-in turn"):
        return GROUPS[3]
    return GROUPS[4] if k.startswith(("close-in", "hold")) else GROUPS[5]


def _arrived(traces):
    """The traces that reach an arrival after their first near frame."""
    return [t for t in traces if t["ticks"]
            and None not in (t["row"]["first_arrived_s"], t["row"]["first_gate_near_s"])
            and t["row"]["first_arrived_s"] >= t["row"]["first_gate_near_s"]]


def split(traces):
    """C4's seconds over the traces that arrived: the median, how many are
    over 15 s, the seconds by group, and how far the sightings and the
    approach goals' targets lie from the target."""
    arrived = _arrived(traces)
    totals = [t["row"]["first_arrived_s"] - t["row"]["first_gate_near_s"] for t in arrived]
    ticks = [x for t in arrived for x in t["ticks"]]
    spent = dict.fromkeys(GROUPS, 0.0)
    for t in arrived:
        for x in t["ticks"][:-1]:          # the last tick is the arrival's own
            spent[group_of(x)] += x.get("took_s", 0.0)
    both = [x for x in ticks if x["seen_err_m"] is not None and x["floor_err_m"] is not None]
    goals = [x["seen_err_m"] for x in ticks
             if "goal sent (approach)" in str(x["detail"]) and x["seen_err_m"] is not None]

    def med(v):
        return round(statistics.median(v), 2) if v else None
    return {"arrived": len(arrived), "median_s": round(statistics.median(totals), 1) if totals else None,
            "over_15_s": sum(v > 15.0 for v in totals), "sum_s": round(sum(totals), 1),
            "spent_s": {k: round(v, 1) for k, v in spent.items()},
            "sightings": len(both), "seen_err_median_m": med([x["seen_err_m"] for x in both]),
            "floor_err_median_m": med([x["floor_err_m"] for x in both]),
            "approach_goals": len(goals), "approach_goal_err_median_m": med(goals)}


def band(traces, deg, under_m=0.5):
    """The recorded runs read again with centering at `deg` under `under_m`
    (3 deg elsewhere). Until the band first counts a frame a run is the
    recorded one. Two counted frames running arrive; one counted on a
    close-in tick arrives a frame (0.25 s) later, since B4 holds there.
    Optimistic: the held frame may not count (a graze does not always
    return), and an edge on an off-center frame is not in the record."""
    totals = []
    for t in _arrived(traces):
        gate, end, run = t["row"]["first_gate_near_s"], t["row"]["first_arrived_s"], 0
        for x in t["ticks"]:
            if x["t"] >= end:
                break
            b = abs(x["bearing"]) if x["detected"] and x["bearing"] is not None else 180.0
            if (x["range_m"] is None or x["range_m"] > 0.40 or str(x["reason"]).startswith("an edge")
                    or not (b <= 3.0 or (b <= deg and x["range_m"] < under_m))):
                run = 0
                continue
            run += 1
            if run >= 2:
                end = x["t"]
            elif kind_of(x).startswith(("close-in", "hold")):
                end = min(end, x["t"] + 0.25)
        totals.append(end - gate)
    return {"deg": deg, "median_s": round(statistics.median(totals), 1) if totals else None,
            "over_15_s": sum(v > 15.0 for v in totals), "sum_s": round(sum(totals))}


def show(path):
    traces = [json.loads(line) for line in path.open()]
    print(json.dumps({**split(traces), "band": [band(traces, d) for d in (3, 6, 10)]}, indent=1))


if __name__ == "__main__":
    if sys.argv[1] == "run":
        run(sys.argv[2], Path(sys.argv[3]))
    else:
        show(Path(sys.argv[2]))
