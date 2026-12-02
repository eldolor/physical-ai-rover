# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/survey-370/s9/judge.py -- 3.70.S9's bars on the HELD-OUT sets
(houses at seed 3709, ProcTHOR usable()[400:570]) from three sweeps each,
`sweep-<set>-{control,s8,s9}.jsonl` (`tests.survey_sweep --mode=spacing
--cap=60 --keep [--doors [--wide=off | --wide=C,J]]`).

The ceiling is S8's (true rooms joined across every opening wider than 1.2 m,
over the CONTROL run's seeds and final maps), from control traces checked
against the control rows (S8's `judge.ceiling`, pointed at this directory):

    python evaluations/survey-370/s8/diagnose/trace.py houses houses3709.pkl 3709
    python evaluations/survey-370/s8/diagnose/trace.py procthor p400.pkl 400 570
    python evaluations/survey-370/s9/judge.py ceiling houses-3709 houses3709.pkl
    python evaluations/survey-370/s9/judge.py ceiling procthor-400 p400.pkl
    python evaluations/survey-370/s9/judge.py          # the table, judged.json
"""

import importlib.util
import json
import math
import os
import pickle
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SETS = ("houses-3709", "procthor-400")


def _s8():
    spec = importlib.util.spec_from_file_location("s8_judge", os.path.join(HERE, "..", "s8", "judge.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def rows(name: str) -> list:
    with open(os.path.join(HERE, name)) as fh:
        return [json.loads(line) for line in fh if line.strip()]


def judge(ctl: dict, s8: dict, s9: dict, ceiling: int, houses: bool) -> dict:
    need = ctl["rooms_ok"] + math.ceil((ceiling - ctl["rooms_ok"]) / 2)
    return {"D1": {"bar": need, "got": s9["rooms_ok"], "met": s9["rooms_ok"] >= need},
            "W1": {"bar": s8["rooms_ok"] if houses else s8["rooms_ok"] + 1, "got": s9["rooms_ok"],
                   "met": s9["rooms_ok"] >= s8["rooms_ok"] if houses else s9["rooms_ok"] > s8["rooms_ok"]},
            "D2": {"bar": [ctl["wrong_deep"], s8["wrong_deep"]], "got": s9["wrong_deep"],
                   "met": s9["wrong_deep"] <= min(ctl["wrong_deep"], s8["wrong_deep"])},
            "D3": {"bar": [1.2 * ctl["median_calls"], ctl["capped"]],
                   "got": [s9["median_calls"], s9["capped"]],
                   "met": s9["median_calls"] <= 1.2 * ctl["median_calls"] and s9["capped"] <= ctl["capped"]},
            "D4": {"bar": [ctl["exhausted"], ctl["median_coverage"]],
                   "got": [s9["exhausted"], s9["median_coverage"]],
                   "met": (s9["exhausted"] >= ctl["exhausted"]
                           and s9["median_coverage"] >= ctl["median_coverage"])}}


def ceiling(name: str, pkl: str) -> dict:
    """S8's ceiling, with this directory's control rows and ceiling.json."""
    from sim.maps import build_world
    s8 = _s8()
    o = s8._oracle()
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
    s8 = _s8()
    ceil = json.load(open(os.path.join(HERE, "ceiling.json")))
    missing = [n for n in SETS if n not in ceil]
    if missing:
        sys.exit(f"no ceiling for {', '.join(missing)}: run `judge.py ceiling <set> <pkl>` first")
    out = {}
    for name in SETS:
        arms = {a: s8.summary(rows(f"sweep-{name}-{a}.jsonl")) for a in ("control", "s8", "s9")}
        out[name] = {**arms, "ceiling": ceil[name],
                     "bars": judge(arms["control"], arms["s8"], arms["s9"], ceil[name],
                                   name.startswith("houses"))}
        print(name, json.dumps(out[name]))
    with open(os.path.join(HERE, "judged.json"), "w") as fh:
        json.dump(out, fh, indent=1, sort_keys=True)


if __name__ == "__main__":
    main(sys.argv[1:])
