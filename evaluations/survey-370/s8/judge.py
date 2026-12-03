# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/survey-370/s8/judge.py -- 3.70.S8's bars D1-D4 from the judged
sweeps (`sweep-<set>-{control,doors}.jsonl`, written by `tests.survey_sweep
--mode=spacing [--doors] --seed=3708 --keep`).

D1's ceiling -- true rooms joined across every opening wider than 1.2 m (a
perfect door finder) over the CONTROL run's own seeds and final maps -- needs
the maps, which the rows do not carry: the control surveys are re-traced
(`diagnose/trace.py`, the same doors-off path) into pickles, checked against
the control rows (same label calls and rooms >= 95% per survey), and the
ceiling written to `ceiling.json`:

    python evaluations/survey-370/s8/diagnose/trace.py houses houses3708.pkl 3708
    python evaluations/survey-370/s8/diagnose/trace.py procthor procthor200.pkl 200 300   # and 300 400
    python evaluations/survey-370/s8/judge.py ceiling houses-3708 houses3708.pkl          # each set
    python evaluations/survey-370/s8/judge.py                      # the table, judged.json
"""

import importlib.util
import json
import math
import os
import pickle
import statistics
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SETS = ("houses-3708", "procthor-200", "procthor-300")
CAP = 60


def rows(name: str) -> list:
    with open(os.path.join(HERE, name)) as fh:
        return [json.loads(line) for line in fh if line.strip()]


def summary(rs: list) -> dict:
    return {"surveys": len(rs),
            "rooms_ok": sum(len(r["per_room"]) - len(r["rooms_below_95"]) for r in rs),
            "rooms": sum(len(r["per_room"]) for r in rs),
            "wrong_deep": sum(r["wrong_deep"] for r in rs),
            "median_calls": statistics.median(r["label_calls"] for r in rs),
            "capped": sum(r["label_calls"] >= CAP for r in rs),
            "exhausted": sum(r["outcome"] == "exhausted" for r in rs),
            "median_coverage": statistics.median(r["coverage"] for r in rs)}


def judge(ctl: dict, doors: dict, ceiling: int) -> dict:
    need = ctl["rooms_ok"] + math.ceil((ceiling - ctl["rooms_ok"]) / 2)
    return {"D1": {"bar": need, "got": doors["rooms_ok"], "met": doors["rooms_ok"] >= need},
            "D2": {"bar": ctl["wrong_deep"], "got": doors["wrong_deep"],
                   "met": doors["wrong_deep"] <= ctl["wrong_deep"]},
            "D3": {"bar": [1.2 * ctl["median_calls"], ctl["capped"]],
                   "got": [doors["median_calls"], doors["capped"]],
                   "met": (doors["median_calls"] <= 1.2 * ctl["median_calls"]
                           and doors["capped"] <= ctl["capped"])},
            "D4": {"bar": [ctl["exhausted"], ctl["median_coverage"]],
                   "got": [doors["exhausted"], doors["median_coverage"]],
                   "met": (doors["exhausted"] >= ctl["exhausted"]
                           and doors["median_coverage"] >= ctl["median_coverage"])}}


def _oracle():
    spec = importlib.util.spec_from_file_location("s8_oracle", os.path.join(HERE, "diagnose", "oracle.py"))
    mod = importlib.util.module_from_spec(spec)
    argv, sys.argv = sys.argv, sys.argv[:1]
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.argv = argv
    return mod


def ceiling(name: str, pkl: str) -> dict:
    from sim.maps import build_world
    o = _oracle()
    traced = pickle.load(open(pkl, "rb"))
    ctl = rows(f"sweep-{name}-control.jsonl")
    assert len(traced) == len(ctl), (len(traced), len(ctl))
    ok = 0
    for t, r in zip(traced, ctl):
        assert (t["house"], t["start"]) == (r["house"], r["start"]), (t["house"], r["house"])
        assert t["calls"] == r["label_calls"], (t["house"], t["calls"], r["label_calls"])
        assert t["score"]["rooms_below_95"] == r["rooms_below_95"], t["house"]
        m = t["m"]
        seg, _ = o.door_cut(t)
        ok += o.count(build_world(t["house"]), o.layer_from(seg, t["seeds"], m["resolution_m"], m["width"]),
                      m["width"])[0]
    path = os.path.join(HERE, "ceiling.json")
    got = json.load(open(path)) if os.path.exists(path) else {}
    got[name] = ok
    with open(path, "w") as fh:
        json.dump(got, fh, indent=1, sort_keys=True)
    return got


def main(argv):
    if argv and argv[0] == "ceiling":
        print(ceiling(argv[1], argv[2]))
        return
    ceil = json.load(open(os.path.join(HERE, "ceiling.json")))
    missing = [n for n in SETS if n not in ceil]
    if missing:
        sys.exit(f"no ceiling for {', '.join(missing)}: run `judge.py ceiling <set> <pkl>` first")
    out = {}
    for name in SETS:
        ctl, doors = summary(rows(f"sweep-{name}-control.jsonl")), summary(rows(f"sweep-{name}-doors.jsonl"))
        out[name] = {"control": ctl, "doors": doors, "ceiling": ceil[name],
                     "bars": judge(ctl, doors, ceil[name])}
        print(name, json.dumps(out[name]))
    with open(os.path.join(HERE, "judged.json"), "w") as fh:
        json.dump(out, fh, indent=1, sort_keys=True)


if __name__ == "__main__":
    main(sys.argv[1:])
