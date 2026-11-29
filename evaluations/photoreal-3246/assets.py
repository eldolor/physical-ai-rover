# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.246 amendment 3: draw P3's Objaverse objects by seed (never by eye).

    python assets.py OUT_DIR        # needs `pip install objaverse`

Per LVIS category, uids in seeded order; keep the first N whose licence is
CC0 or CC-BY and whose face count is under 300k. Writes OUT_DIR/assets.json
(uid, category, licence, name, author, local path); the meshes stay out of
the repository.
"""
import json
import os
import random
import sys

import objaverse

FURNITURE = ["chair", "armchair", "dining_table", "coffee_table", "sofa", "stool",
             "footstool", "bench"]
HAZARDS = ["shoe", "slipper_(footwear)", "sock", "boot", "sandal_(type_of_shoe)",
           "teddy_bear", "toy"]
PER_CAT = 6
OK_LICENCES = {"by", "cc0"}
SEED = 3246


def licence_ok(ann):
    lic = (ann.get("license") or "").lower()
    return lic in OK_LICENCES


def main(out):
    os.makedirs(out, exist_ok=True)
    lvis = objaverse.load_lvis_annotations()
    rng = random.Random(SEED)
    picked = []
    for cat in FURNITURE + HAZARDS:
        uids = sorted(lvis[cat])
        rng.shuffle(uids)
        cands = uids[:40]
        anns = objaverse.load_annotations(cands)
        keep = []
        for u in cands:
            a = anns.get(u) or {}
            if licence_ok(a) and 0 < int(a.get("faceCount") or 0) < 300_000:
                keep.append(u)
            if len(keep) == PER_CAT:
                break
        paths = objaverse.load_objects(keep, download_processes=4)
        for u in keep:
            a = anns[u]
            picked.append({"uid": u, "category": cat, "role": "hazard" if cat in HAZARDS else "furniture",
                           "license": a.get("license"), "name": a.get("name"),
                           "author": (a.get("user") or {}).get("username"),
                           "url": a.get("viewerUrl"), "path": paths[u]})
        print(cat, len(keep), flush=True)
    with open(os.path.join(out, "assets.json"), "w") as f:
        json.dump(picked, f, indent=1)


if __name__ == "__main__":
    main(sys.argv[1])
