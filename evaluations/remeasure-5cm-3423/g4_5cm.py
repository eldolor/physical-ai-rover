# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.423 criterion 5: 3.156.E's G4 rows (`evaluations/dock-3156e/g4_off.py`,
return off) at a 5 cm stop distance.

    python evaluations/remeasure-5cm-3423/g4_5cm.py ROOT OUT.json [ROW ...] [--cm=5] [--react=S]

ROOT is the tree whose code runs: this one, or an unpacked older commit. The
starts are read from `g4-dev.json`, the same 20 on every tree; OUT is a list
in ROW order, which `g4_off.py compare` reads. `--react` sets
`robot.safety.T_REACT_S` on a tree from before 3.216.C (0.15 s then, 0.25 s
since), the one change since 3.156.E that moves row 12 at 5 cm.
`g4-ref-5cm.json` is the commit before 3.156.E (`11a025842`) with
`--react=0.25`.
"""
import importlib.util
import json
import logging
import os
import sys
from pathlib import Path

G4 = Path(__file__).resolve().parents[1] / "dock-3156e/g4_off.py"


def main(argv):
    opts = dict(a[2:].split("=") for a in argv if a.startswith("--"))
    root, out, *rows = [a for a in argv if not a.startswith("--")]
    out = Path(out).resolve()
    os.chdir(root)
    sys.path.insert(0, os.getcwd())
    logging.disable(logging.WARNING)
    spec = importlib.util.spec_from_file_location("g4_off", G4)
    g4 = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(g4)
    import control.mission_runner as runner
    import robot.safety as safety
    if "react" in opts:
        safety.T_REACT_S = float(opts["react"])
    real = runner.MissionRunner
    runner.MissionRunner = lambda *a, **kw: real(*a, min_distance_cm=float(opts.get("cm", 5)), **kw)
    dev = json.loads(G4.with_name("g4-dev.json").read_text())
    got = [g4.one(dev[int(i)]["house"], dev[int(i)]["start"]) for i in (rows or range(len(dev)))]
    out.write_text(json.dumps(got, indent=1) + "\n")


if __name__ == "__main__":
    main(sys.argv[1:])
