# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/real-sightings-3460/absent_floor.py

Where `brain.inventory.ABSENT_FLOOR_P` comes from (the plan's C10 point 1):
what each floor would have made of the `absent` answers already recorded on
phone walks, with the shipped detector and no floor mask. Nothing is run
again: no model, no cloud. Phone walks are not the Rover's camera; 3.460.E
checks the floor there.

A record with the thing in the frame (`visible`) that read `absent` is a false
look when it has no score (no crop), or one under the floor. The same with
`visible` false is a true look.

    python evaluations/real-sightings-3460/absent_floor.py
"""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FILES = ("evaluations/inventory-346/heldout-live.json",
         "evaluations/gpu-yoloe/yoloe-11s-seg_none.json")
FLOORS = (None, 0.05, 0.10)            # None: every `absent` is a look


def counts(path, floor):
    """One file at one floor: the looks it leaves, of the frames there were."""
    records = json.loads((ROOT / path).read_text())["records"]
    out = {"visible": 0, "false_looks": 0, "false_no_crop": 0, "true_absent": 0, "true_looks": 0}
    for r in records:
        out["visible"] += bool(r["visible"])
        if r["status"] != "absent":
            continue
        score = r["score"]
        look = score is None or floor is None or score < floor
        if r["visible"]:
            out["false_looks"] += look
            out["false_no_crop"] += score is None
        else:
            out["true_absent"] += 1
            out["true_looks"] += look
    return out


def main():
    for path in FILES:
        print(path)
        for floor in FLOORS:
            c = counts(path, floor)
            print(f"  floor {floor}: {c['false_looks']} of {c['visible']} frames with the thing in them "
                  f"a look ({c['false_looks'] / c['visible']:.1%}; {c['false_no_crop']} with no crop); "
                  f"{c['true_looks']} of {c['true_absent']} true ones "
                  f"({c['true_looks'] / c['true_absent']:.1%})")


if __name__ == "__main__":
    main()
