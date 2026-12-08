# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/tilt-trip-3353D/verdict.py -- 3.353.D's T3 and T4 bars, read
from `sweep.py`'s rows: each candidate trip against 0.6 cm on the same
seeds. The bars are the section file's, written before the runs.

* T3a: every cell with 0 falls at 0.6 cm has 0 at the candidate (stairs and
  brake rows).
* T3b: stairs, runs caught without a fall in the cells clean at 0.6 cm: the
  leading axle at most 5.5 cm past the edge.
* T3c: stairs, every run caught without a fall ends its back-off with the
  centre of mass on the floor side and no hub over the drop.
* T4: steps, runs with a trip per height; bar 0 at <= 1.5 cm, nominal body.

Writes `verdict.json` here and prints it.

    python evaluations/tilt-trip-3353D/verdict.py CANDIDATE_CM [CANDIDATE_CM ...]
"""

import json
import os
import sys
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = 0.6
OVERRUN_BAR_CM = 5.5


def rows(trip, what):
    p = os.path.join(HERE, f"{trip:.1f}", f"{what}.json")
    if not os.path.exists(p):
        return None
    with open(p) as fh:
        return json.load(fh)["rows"]


def stair_cell(r):
    return f"d{r['depth_cm']} {r['body']} v{r['speed']} a{r['angle']} {'fwd' if r['direction'] > 0 else 'rev'}"


def brake_cell(r):
    return f"{r['body']} v{r['v_hi']} {r['cut'][0]}{r['cut'][1]} d{r['decel']}"


def falls_by(rs, cell):
    d = defaultdict(int)
    for r in rs:
        d[cell(r)] += r["fell"]
    return d


def caught(rs, clean, cell):
    return [r for r in rs if not r["fell"] and r["tripped"] and cell(r) in clean]


def overrun(rs):
    v = [r["lead_axle_over_cm"] for r in rs if r.get("lead_axle_over_cm") is not None]
    return {"runs": len(v), "max_cm": max(v) if v else None,
            "mean_cm": round(sum(v) / len(v), 2) if v else None}


def t3(trip):
    out = {}
    s0, s1 = rows(BASE, "stairs"), rows(trip, "stairs")
    b0, b1 = rows(BASE, "brake"), rows(trip, "brake")
    new_falls = []
    for name, r0, r1, cell in (("stairs", s0, s1, stair_cell), ("brake", b0, b1, brake_cell)):
        if r0 is None or r1 is None:
            out[name] = "NOT RUN"
            continue
        f0, f1 = falls_by(r0, cell), falls_by(r1, cell)
        clean = {k for k, v in f0.items() if v == 0}
        bad = sorted(k for k in clean if f1[k] > 0)
        new_falls += [f"{name}: {k} ({f1[k]})" for k in bad]
        out[name] = {"runs": len(r1), "falls_base": sum(f0.values()), "falls": sum(f1.values()),
                     "clean_cells_base": len(clean), "clean_cells_now_falling": len(bad),
                     "falls_in_clean_cells": sum(f1[k] for k in bad), "examples": bad[:12]}
        if name == "stairs":
            c0, c1 = caught(r0, clean, cell), caught(r1, clean, cell)
            out[name]["overrun_base"] = overrun(c0)
            out[name]["overrun"] = overrun(c1)
            # Reported, not a bar (review): the bar's geometry is a square
            # approach's; at an angle the axles are closer in y.
            out[name]["overrun_square_base"] = overrun([r for r in c0 if r["angle"] == 0])
            out[name]["overrun_square"] = overrun([r for r in c1 if r["angle"] == 0])
            allc = [r for r in r1 if not r["fell"] and r["tripped"]]
            ok = [r for r in allc if not r.get("hub_over_at_end") and (r.get("end_gap_cm") or 0) > 0]
            out[name]["backoff_ok"] = f"{len(ok)}/{len(allc)}"
            out[name]["T3b"] = (out[name]["overrun"]["max_cm"] is not None
                                and out[name]["overrun"]["max_cm"] <= OVERRUN_BAR_CM)
            out[name]["T3c"] = len(ok) == len(allc)
    # A new fall fails it whatever was not run; passing needs both row sets.
    out["T3a"] = (False if new_falls
                  else None if "NOT RUN" in (out.get("stairs"), out.get("brake")) else True)
    out["T3"] = bool(out["T3a"] and isinstance(out.get("stairs"), dict)
                     and out["stairs"]["T3b"] and out["stairs"]["T3c"])
    return out


def t4(trip):
    out = {}
    for t in (BASE, trip):
        rs = rows(t, "steps")
        if rs is None:
            out[f"{t}"] = "NOT RUN"
            continue
        by_h = defaultdict(lambda: [0, 0])
        nom = 0
        for r in rs:
            k = f"{r['height_cm']}cm {'up' if r['up'] else 'down'}"
            by_h[k][0] += 1
            by_h[k][1] += r["trips"] > 0
            nom += r["trips"] > 0 and r["height_cm"] <= 1.5 and r["body"] == "nominal"
        out[f"{t}"] = {"tripped_runs": sum(r["trips"] > 0 for r in rs), "runs": len(rs),
                       "le_1.5_tripped_all_bodies": sum(r["trips"] > 0 for r in rs if r["height_cm"] <= 1.5),
                       "le_1.5_tripped_nominal": nom,
                       "by_height": {k: f"{v[1]}/{v[0]}" for k, v in sorted(by_h.items())}}
    return out


if __name__ == "__main__":
    res = {}
    for c in sys.argv[1:]:
        trip = float(c)
        res[f"{trip:.1f}"] = {"T3": t3(trip), "T4": t4(trip)}
    with open(os.path.join(HERE, "verdict.json"), "w") as fh:
        json.dump(res, fh, indent=1)
    print(json.dumps(res, indent=1))
