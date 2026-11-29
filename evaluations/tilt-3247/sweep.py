# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/tilt-3247/sweep.py -- 3.247.A's bar run (T1-T5), on
`tests/tilt_sweep.py`. Writes `summary.json` (and `rows.json`) here.

    python evaluations/tilt-3247/sweep.py [--quick]
"""

import json
import logging
import os
import sys
import time
from collections import defaultdict
from multiprocessing import Pool

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))

from tests import tilt_sweep as ts  # noqa: E402

SPEEDS = ts.SPEEDS


def _quiet():
    logging.disable(logging.WARNING)


def _pool(fn, args):
    with Pool(max(1, (os.cpu_count() or 2)), initializer=_quiet) as p:
        return p.map(fn, args, chunksize=4)


def share_table(rows, kinds):
    """Per body and speed: runs, falls, the share stopped before the edge."""
    out = {}
    for r in rows:
        if r["kind"] not in kinds:
            continue
        d = out.setdefault(r["body"], {}).setdefault(str(r["speed"]), {"runs": 0, "falls": 0})
        d["runs"] += 1
        d["falls"] += r["fell"]
    for body in out.values():
        for d in body.values():
            d["stopped_share"] = round(1 - d["falls"] / d["runs"], 4)
    return out


def highest_clean(table, bodies):
    """The highest speed band at which every listed body had no fall, with
    every lower band clean too."""
    best = None
    for v in SPEEDS:
        if all(table.get(b, {}).get(str(v), {"falls": 1})["falls"] == 0 for b in bodies):
            best = v
        else:
            break
    return best


def main(quick=False):
    t0 = time.time()
    n = 3 if quick else 8
    summary = {"trip_drop_cm": None, "quick": quick}
    from robot.tilt_guard import TRIP_DROP_M
    summary["trip_drop_cm"] = TRIP_DROP_M * 100

    t1 = _pool(ts.one, ts.edge_args(n=n))
    control = _pool(ts.one, ts.edge_args(bodies=("nominal",), n=n, guard=False))
    brakes = []
    for decel in (1.0, 2.0):
        brakes += _pool(ts.one, ts.edge_args(n=n, decel=decel, kinds=("edge",)))
    t2 = _pool(ts.one, ts.reverse_args(n=n))
    t4 = _pool(ts.one, ts.bump_args(n=2 if quick else 6))
    level = _pool(ts.one, ts.level_args(minutes=10 if quick else 60))
    t5 = _pool(ts.mission, ts.mission_args(n=2 if quick else 5))

    bodies = tuple(ts.BODIES)
    summary["T1"] = {
        "straight_edges": share_table(t1, ("edge",)),
        "corner": share_table(t1, ("corner",)),
        "threshold_edge": share_table(t1, ("threshold_edge",)),
        "highest_clean_band_straight_all_bodies": highest_clean(share_table(t1, ("edge",)), bodies),
        "highest_clean_band_straight_nominal": highest_clean(share_table(t1, ("edge",)), ("nominal",)),
        "highest_clean_band_all_geometries_all_bodies": highest_clean(
            share_table(t1, ("edge", "corner", "threshold_edge")), bodies),
        "nominal_0.1_falls": share_table(t1, ("edge", "corner", "threshold_edge"))["nominal"]["0.1"]["falls"],
        "control_guard_off": share_table(control, ("edge", "corner", "threshold_edge")),
    }
    summary["T1_braking"] = {}
    for decel in (1.0, 2.0):
        tab = share_table([r for r in brakes if r["decel"] == decel], ("edge",))
        summary["T1_braking"][str(decel)] = {
            "table": tab, "highest_clean_band_all_bodies": highest_clean(tab, bodies),
            "highest_clean_band_nominal": highest_clean(tab, ("nominal",))}
    summary["T2"] = {"table": share_table(t2, ("edge",)),
                     "nominal_0.05_falls": share_table(t2, ("edge",))["nominal"]["0.05"]["falls"]}
    after = [r for r in t1 + t2 if r["tripped"] and not r["fell"] and "backed_cm" in r]
    summary["T3"] = {
        "tripped_not_fallen": len(after),
        "backed_13_to_17cm": sum(13.0 <= r["backed_cm"] <= 17.0 for r in after),
        "backed_cm_range": [min((r["backed_cm"] for r in after), default=None),
                            max((r["backed_cm"] for r in after), default=None)],
        "held_refuses_all": sum(bool(r["held_refuses_all"]) for r in after),
        "forward_after_clear": [sum(r["forward_after_clear"] is True for r in after),
                                sum(r["forward_after_clear"] is not None for r in after)],
        "fell_during_backoff": 0,   # a fall ends the run and is counted in T1/T2
    }
    fs = defaultdict(lambda: {"crossings": 0, "false_stops": 0})
    for r in t4:
        k = f"{r['body']} {r['bump']} {r['speed']}"
        fs[k]["crossings"] += 1
        fs[k]["false_stops"] += r["trips"] > 0
    per10 = {}
    for body in bodies:
        for bump in ("threshold", "doormat", "cable"):
            for v in (0.1, 0.2, 0.3):
                d = fs[f"{body} {bump} {v}"]
                per10[f"{body} {bump} {v}"] = round(60 * d["false_stops"] / max(1, d["crossings"]), 1)
    nominal_le_03 = max(per10[f"nominal {b} {v}"] for b in ("threshold", "doormat", "cable")
                        for v in (0.1, 0.2, 0.3))
    summary["T4"] = {"per_crossing": dict(fs),
                     "per_10_min_at_one_crossing_per_10s": per10,
                     "worst_nominal_up_to_0.3_per_10_min": nominal_le_03,
                     "level_floor_minutes": round(sum(r["travel_cm"] / 100 / r["speed"] for r in level) / 60, 1),
                     "level_floor_false_stops": sum(r["trips"] > 0 for r in level)}
    pairs = defaultdict(dict)
    for r in t5:
        pairs[(r["house"], r["x"], r["y"], r["heading"])][r["guard"]] = r
    same = [p[False]["outcome"] == p[True]["outcome"] and p[False]["steps"] == p[True]["steps"]
            and p[False]["distance_m"] == p[True]["distance_m"] for p in pairs.values()]
    summary["T5"] = {"missions": len(pairs), "identical": sum(same),
                     "trips": sum(r["trips"] for r in t5)}
    summary["wall_s"] = round(time.time() - t0, 1)
    json.dump(summary, open(os.path.join(HERE, "summary.json"), "w"), indent=1, sort_keys=True)
    json.dump({"t1": t1, "control": control, "brakes": brakes, "t2": t2, "t4": t4,
               "level": level, "t5": t5}, open(os.path.join(HERE, "rows.json"), "w"))
    print(json.dumps({k: summary[k] for k in ("T3", "T5", "wall_s")}, indent=1))
    print("T1 nominal 0.1 falls", summary["T1"]["nominal_0.1_falls"],
          "clean straight all", summary["T1"]["highest_clean_band_straight_all_bodies"],
          "nominal", summary["T1"]["highest_clean_band_straight_nominal"])
    print("T4 worst nominal per10", nominal_le_03, "level", summary["T4"]["level_floor_false_stops"])


if __name__ == "__main__":
    main(quick="--quick" in sys.argv)
