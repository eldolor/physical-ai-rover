# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/tilt-edges-3315/compare.py -- 3.315 amendment 1's verdicts,
`after/` (this branch's guard) against `before/` (dev's), run by run on the
same seeds. Ground truth only (falls; a wheel's hub over a drop).

* C1a: trips on C1's step-up rows at <= 1.5 cm (bar 0), 4 seeds.
* (b): a run that falls after but not before (bar: none).
* (c), (d), (e): a run where dev's guard had tripped when a hub first went
  over a drop but this one had not (bar: none); and falls as (b). Also
  reported: runs where this guard let a hub over a drop untripped and dev's
  did not, and how many runs reached the scenario's phase (past the climb).
* (f): trips on the step-up rows' `forward` and `stop_go` manoeuvres
  once the front has crossed (the rear mounting), from C1a (bar 0).
* C2: 3.247's T1/T2 cells (`after/summary.json` against
  `before/summary.json`, `share_table` cells; and run by run from
  `rows.json`) and 3.276's C4 (`brake.json`): no cell worse.
* C3: every cell dev catches in every run is caught in every run.
* Level floor: 0 false stops.

Writes `verdict.json` and prints it.

    python evaluations/tilt-edges-3315/compare.py
"""

import json
import os
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))


def _load(label, name):
    path = os.path.join(HERE, label, name)
    if not os.path.exists(path):
        return None
    with open(path) as fh:
        return json.load(fh)


def _key_stress(r):
    if "extra" in r:
        return (tuple(r["extra"]), r["body"], r["speed"], r["angle"], r["seed"], r["direction"])
    return (r["scenario"], r["height_cm"], r["angle"], r["direction"], r["speed"], r["body"],
            r["seed"])


def stress(name):
    b, a = _load("before", f"{name}.json"), _load("after", f"{name}.json")
    if not (a and b):
        return None
    before = {_key_stress(r): r for r in b["rows"]}
    after_keys = {_key_stress(r) for r in a["rows"]}
    if after_keys != set(before):
        return {"error": "before and after hold different runs (seeds or grid)",
                "only_after": len(after_keys - set(before)),
                "only_before": len(set(before) - after_keys), "met": None}
    new_falls, missed, exposed = [], [], []
    for r in a["rows"]:
        k = _key_stress(r)
        o = before[k]
        if r["fell"] and not o["fell"]:
            new_falls.append(list(map(str, k)))
        # Dev's guard had tripped when a hub first went over a drop; this
        # one had not (review: a trip only after the hub is over, or dev's
        # trip at the step with no hub over later, is no catch).
        if o["hub_over"] and o["tripped_before_hub_over"] and not r["tripped_before_hub_over"]:
            missed.append(list(map(str, k)))
        # A hub over a drop with no trip first, where dev's never was.
        if (r["hub_over"] and not r["tripped_before_hub_over"]
                and not (o["hub_over"] and not o["tripped_before_hub_over"])):
            exposed.append(list(map(str, k)))
    reached = None
    if "phase_end" in a["rows"][0]:
        reached = [sum(x["phase_end"] not in ("climb", "stand") for x in rows)
                   for rows in (b["rows"], a["rows"])]
    return {"runs": len(a["rows"]), "falls_before": sum(r["fell"] for r in b["rows"]),
            "falls_after": sum(r["fell"] for r in a["rows"]),
            "tripped_before": sum(r["trips"] > 0 for r in b["rows"]),
            "tripped_after": sum(r["trips"] > 0 for r in a["rows"]),
            "hub_over_runs": [sum(r["hub_over"] for r in b["rows"]),
                              sum(r["hub_over"] for r in a["rows"])],
            "reached_scenario_phase_before_after": reached,
            "new_falls": new_falls,
            "dev_tripped_before_hub_over_this_did_not": missed,
            "hub_over_untripped_where_dev_was_not": exposed,
            "met": not new_falls and not missed}


def c1a():
    a, b = _load("after", "c1a.json"), _load("before", "c1a.json")
    if not a:
        return None
    rows = [r for r in a["rows"] if r["height_cm"] <= 1.5]
    out = {"runs_le_1.5cm": len(rows), "trips_le_1.5cm": sum(r["trips"] > 0 for r in rows),
           "trips_2.0cm": sum(r["trips"] > 0 for r in a["rows"] if r["height_cm"] == 2.0),
           "by_maneuver": dict(Counter(r["maneuver"] for r in rows if r["trips"])),
           "by_angle": dict(Counter(r["angle"] for r in rows if r["trips"]))}
    if b:
        rb = [r for r in b["rows"] if r["height_cm"] <= 1.5]
        out["dev_trips_le_1.5cm"] = sum(r["trips"] > 0 for r in rb)
    out["met"] = out["trips_le_1.5cm"] == 0
    # (f): the rear mounting -- forward and stop-and-go crossings that
    # tripped after the front axle was past the edge (the rotation centre
    # less than 8.55 cm short of it; along the travel, so approximate at
    # 30/60 deg).
    f = [r for r in rows if r["maneuver"] in ("forward", "stop_go") and r["trips"]
         and r["trip"] and r["trip"]["along_cm"] > -8.55]
    out["f_rear_mounting_trips"] = len(f)
    return out


def c2():
    a, b = _load("after", "summary.json"), _load("before", "summary.json")
    ra, rb = _load("after", "rows.json"), _load("before", "rows.json")
    out = {}
    if a and b:
        worse = []
        for kind in ("straight_edges", "corner", "threshold_edge"):
            for body, tab in a["T1"][kind].items():
                for v, d in tab.items():
                    if d["falls"] > b["T1"][kind][body][v]["falls"]:
                        worse.append(f"T1 {kind} {body} {v}")
        for body, tab in a["T2"]["table"].items():
            for v, d in tab.items():
                if d["falls"] > b["T2"]["table"][body][v]["falls"]:
                    worse.append(f"T2 {body} {v}")
        for dc in ("1.0", "2.0"):
            for body, tab in a["T1_braking"][dc]["table"].items():
                for v, d in tab.items():
                    if d["falls"] > b["T1_braking"][dc]["table"][body][v]["falls"]:
                        worse.append(f"T1 braking {dc} {body} {v}")
        out["T_cells_worse"] = worse
        out["level_floor_false_stops"] = a["T4"]["level_floor_false_stops"]
        out["T5_identical"] = [a["T5"]["identical"], a["T5"]["missions"], a["T5"]["trips"]]
    if ra and rb:
        def key(r):
            return (r["kind"], r["body"], r["speed"], r["angle"], r["seed"], r["direction"],
                    r.get("decel"))
        before = {key(r): r["fell"] for r in rb["t1"] + rb["t2"] + rb["brakes"]}
        out["runs_new_falls"] = [list(map(str, key(r))) for r in ra["t1"] + ra["t2"] + ra["brakes"]
                                 if r["fell"] and not before[key(r)]]
    ba, bb = _load("after", "brake.json"), _load("before", "brake.json")
    if ba and bb:
        sa, sb = ba["summary"], bb["summary"]
        out["C4_falls"] = [sb["C4_total"]["falls"], sa["C4_total"]["falls"]]
        out["C4_cells_worse"] = [k for k, d in sa["C4"].items() if d["falls"] > sb["C4"][k]["falls"]]
        out["C2_brake_trips"] = sa["C2_total"]["trips"]
    if out:
        complete = all(k in out for k in ("T_cells_worse", "runs_new_falls", "C4_cells_worse"))
        out["met"] = None if not complete else (
            not out["T_cells_worse"] and not out["runs_new_falls"] and not out["C4_cells_worse"]
            and out["level_floor_false_stops"] == 0)
    return out or None


def c3():
    a, b = _load("after", "c3.json"), _load("before", "c3.json")
    if not (a and b):
        return None
    lost = sorted(set(b["summary"]["cells_all_caught"]) - set(a["summary"]["cells_all_caught"]))
    margins = {k: [b["summary"]["cells"][k]["margin_cm_min"], d["margin_cm_min"]]
               for k, d in a["summary"]["cells"].items()}
    return {"falls": [b["summary"]["falls"], a["summary"]["falls"]],
            "cells_all_caught": [len(b["summary"]["cells_all_caught"]),
                                 len(a["summary"]["cells_all_caught"])],
            "lost": lost, "met": not lost,
            "margin_cm_min_before_after": margins}


def main():
    v = {"C1a": c1a(), "b": stress("b"), "c": stress("c"), "d": stress("d"), "e": stress("e"),
         "C2": c2(), "C3": c3()}
    with open(os.path.join(HERE, "verdict.json"), "w") as fh:
        json.dump(v, fh, indent=1)
    short = {k: (None if d is None else {x: y for x, y in d.items()
                                         if not isinstance(y, (list, dict)) or len(str(y)) < 300})
             for k, d in v.items()}
    print(json.dumps(short, indent=1))
    return v


if __name__ == "__main__":
    main()
    sys.exit(0)
