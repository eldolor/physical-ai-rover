# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.246 amendment 3: score rendered pan-tilt frames through the Rover's
own floor eye (`brain/floor_eye.make_floor_eye`, YOLOE-11s on CPU).

    python score_p3.py P3_DIR [--stairs P4PT_DIR] [--json OUT]

Needs the perception extras. P3: the hazard classes at the shipped gate
(DEFAULTS' `hazard_camera_confidence`); P4: with `stairs_watch` on, the
stairs prompts at `stairs_confidence`. Tilt: the test day's -15.
"""
import argparse
import glob
import json
import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
from brain.floor_eye import make_floor_eye  # noqa: E402
from brain.hazards import HAZARD_CLASSES  # noqa: E402
from brain.stairs import STAIRS_CLASSES  # noqa: E402
from control.brain_config import DEFAULTS  # noqa: E402

TILT = -15.0
HIT_M = 0.35


def floor_xy(d):
    b = math.radians(d["bearing_deg"])
    return d["distance_m"] * math.sin(b), d["distance_m"] * math.cos(b)


def score_p3(eye, d):
    rows = []
    for png in sorted(glob.glob(os.path.join(d, "p3-*.png"))):
        rec = json.load(open(png[:-4] + ".json"))
        dets = eye._work(open(png, "rb").read(), TILT, tuple(HAZARD_CLASSES))
        haz = [it for it in rec["items"] if it["role"] == "hazard" and it["placed"]]
        hit, false, flags = False, 0, []
        for det in dets:
            near = [h for h in haz if math.dist(floor_xy(det), floor_xy(h)) <= HIT_M]
            flags.append(not near)
            if near:
                hit = True
            else:
                false += 1
        rows.append({"i": rec["i"], "floor": rec["floor"], "hazard": haz[0]["category"] if haz else None,
                     "hazard_m": haz[0]["distance_m"] if haz else None, "hit": hit, "false": false,
                     "dets": [(x["label"], x["confidence"], x["distance_m"], f) for x, f in zip(dets, flags)]})
    no = [r for r in rows if r["hazard"] is None]
    yes = [r for r in rows if r["hazard"] is not None]
    # Recall only over hazards inside the eye's reach: floor_contact's
    # max range is from the lens, `hazard_camera_ahead_m` ahead of the
    # centre the truth is measured from; the eye ranges the box's nearest
    # edge, up to half a hazard (~0.14 m) nearer than the centre the truth
    # gives, so the limit on the centre is that much farther (review).
    lim = DEFAULTS["hazard_camera_max_range_m"] + DEFAULTS["hazard_camera_ahead_m"] + 0.14
    reach = [r for r in yes if r["hazard_m"] <= lim]
    summ = {"no_hazard_frames": len(no),
            "false_per_no_hazard_frame": round(sum(r["false"] for r in no) / max(1, len(no)), 3),
            "no_hazard_frames_with_false": sum(r["false"] > 0 for r in no),
            "hazard_frames": len(yes), "recall": round(sum(r["hit"] for r in reach) / max(1, len(reach)), 3),
            "false_per_hazard_frame": round(sum(r["false"] for r in yes) / max(1, len(yes)), 3),
            "false_labels": {}}
    for r in rows:
        for lab, conf, dist, is_false in r["dets"]:
            if is_false:
                summ["false_labels"][lab] = summ["false_labels"].get(lab, 0) + 1
    by_cat = {}
    for r in reach:
        c = by_cat.setdefault(r["hazard"], [0, 0])
        c[0] += r["hit"]
        c[1] += 1
    summ["recall_by_category"] = {k: f"{v[0]}/{v[1]}" for k, v in sorted(by_cat.items())}
    return summ, rows


def score_stairs(eye, d):
    rows = []
    for png in sorted(glob.glob(os.path.join(d, "stairs-*.png"))):
        rec = json.load(open(png[:-4] + ".json"))
        dets = eye._work(open(png, "rb").read(), TILT, tuple(STAIRS_CLASSES))
        rows.append({**rec, "fired": bool(dets),
                     "dets": [(x["label"], x["confidence"], x["distance_m"]) for x in dets]})
    return rows


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("p3_dir")
    ap.add_argument("--stairs")
    ap.add_argument("--json")
    a = ap.parse_args()
    cfg = dict(DEFAULTS)
    cfg["stairs_watch"] = "on"
    eye = make_floor_eye(cfg, device="cpu")
    out = {}
    if glob.glob(os.path.join(a.p3_dir, "p3-*.png")):
        out["p3_summary"], out["p3_frames"] = score_p3(eye, a.p3_dir)
        print(json.dumps(out["p3_summary"]))
    if a.stairs:
        out["stairs"] = score_stairs(eye, a.stairs)
        for r in out["stairs"]:
            print(r["stairs"], r["floor"], r["edge_from_lens_m"], r["fired"], r["dets"][:2])
    if a.json:
        json.dump(out, open(a.json, "w"), indent=1)
