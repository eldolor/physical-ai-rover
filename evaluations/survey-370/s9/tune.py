# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/survey-370/s9/tune.py -- 3.70.S9's tuning grid, on the TUNING set
only (houses at seed 370, ProcTHOR usable()[200:300]): each control survey's
seeds and final map kept (`../s8/diagnose/trace.py`, pickles not committed),
labels recomputed through `segment_doors()` with S8's finder alone and with
each (DOOR_WIDE_CHORD_M, DOOR_WIDE_JAMB_M) of the grid. Not a measurement:
the rule that picks from it is in the section file, "3.70.S9".

    PYTHONPATH=. python evaluations/survey-370/s9/tune.py houses370.pkl p200a.pkl p200b.pkl p200c.pkl
"""
import importlib.util
import json
import os
import pickle
import sys
from multiprocessing import Pool

HERE = os.path.dirname(os.path.abspath(__file__))
CHORDS = (1.2, 1.5, 1.8)
JAMBS = (0.9, 1.2, 1.5, 1.8)
GRID = [None] + [(c, j) for c in CHORDS for j in JAMBS]


def _oracle():
    spec = importlib.util.spec_from_file_location(
        "s8_oracle", os.path.join(HERE, "..", "s8", "diagnose", "oracle.py"))
    mod = importlib.util.module_from_spec(spec)
    argv, sys.argv = sys.argv, sys.argv[:1]
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.argv = argv
    return mod


def one(r):
    from brain import room_labels as rl
    from sim.maps import build_world
    o = _oracle()
    m = r["m"]
    truth = build_world(r["house"])
    out = {}
    for g in GRID:
        rl.DOOR_WIDE_CHORD_M, rl.DOOR_WIDE_JAMB_M = (None, 1.2) if g is None else g
        seg, _ = rl.segment_doors(m)
        out[str(g)] = o.count(truth, o.layer_from(seg, r["seeds"], m["resolution_m"], m["width"]),
                              m["width"])
    return r["house"].startswith("procthor"), out


def main(pkls):
    rs = [r for p in pkls for r in pickle.load(open(p, "rb"))]
    with Pool(4) as pool:
        got = pool.map(one, rs)
    table = {}
    for g in GRID:
        k = str(g)
        row = {}
        for name, flag in (("houses", False), ("procthor", True)):
            part = [o[k] for p, o in got if p == flag]
            row[name] = {"rooms_ok": sum(x[0] for x in part), "rooms": sum(x[1] for x in part),
                         "wrong_deep": sum(x[2] for x in part), "surveys": len(part)}
        table[k] = row
        print(k, json.dumps(row))
    base = table["None"]
    ok = [g for g in GRID[1:]
          if table[str(g)]["houses"]["rooms_ok"] >= base["houses"]["rooms_ok"]
          and all(table[str(g)][n]["wrong_deep"] <= base[n]["wrong_deep"] for n in ("houses", "procthor"))]
    ok.sort(key=lambda g: (-table[str(g)]["procthor"]["rooms_ok"], g[0], -g[1]))
    pick = ok[0] if ok and table[str(ok[0])]["procthor"]["rooms_ok"] > base["procthor"]["rooms_ok"] else None
    print("pick", pick)
    with open(os.path.join(HERE, "tuning.json"), "w") as fh:
        json.dump({"grid": table, "qualifying": [list(g) for g in ok], "pick": pick}, fh,
                  indent=1, sort_keys=True)


if __name__ == "__main__":
    main(sys.argv[1:])
