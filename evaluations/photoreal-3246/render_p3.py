# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.246 amendment 3: the pan-tilt camera's view of seeded furniture and
hazards in the room (P3), or of the stairs scenes (P4's stairs detector).

Run with Blender's Python module (as render.py):

    python render_p3.py --assets ASSETS/assets.json --out OUT [--first 0 --count 200]
    python render_p3.py --stairs up|down --out OUT

Writes OUT/<name>.png (8-bit sRGB after amendment 1's exposure rule, in
colour) and OUT/<name>.json (what is in the frame: each item's category,
role, and floor position from the robot's centre: distance_m, bearing_deg
clockwise positive).
"""
import argparse
import json
import math
import os
import random
import sys

import bpy
import cv2
import numpy as np
from mathutils import Vector

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import render as R  # noqa: E402

W, H = 640, 480
HFOV, LENS_H, AHEAD, PITCH_DOWN = 66.0, 0.210, 0.039, 30.0
SIZE = {"chair": 0.9, "armchair": 0.9, "dining_table": 1.4, "coffee_table": 1.0, "sofa": 1.9,
        "stool": 0.5, "footstool": 0.45, "bench": 1.2, "shoe": 0.28, "slipper_(footwear)": 0.27,
        "sock": 0.25, "boot": 0.30, "sandal_(type_of_shoe)": 0.26, "teddy_bear": 0.30, "toy": 0.25}
SEED = 3246


def pantilt_camera(x, y):
    cam = bpy.data.cameras.new("pt")
    cam.sensor_fit = "HORIZONTAL"
    cam.sensor_width = 36.0
    cam.lens = 18.0 / math.tan(math.radians(HFOV / 2))
    cam.clip_start = 0.01
    o = bpy.data.objects.new("pt", cam)
    bpy.context.scene.collection.objects.link(o)
    o.location = (x, y + AHEAD, LENS_H)
    o.rotation_euler = (math.radians(90 - PITCH_DOWN), 0, 0)
    bpy.context.scene.camera = o
    return o


def place(path, size, x, y, yaw):
    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=path)
    new = [o for o in bpy.data.objects if o not in before]
    meshes = [o for o in new if o.type == "MESH"]
    if not meshes:
        return None
    bpy.context.view_layer.update()
    pts = [o.matrix_world @ Vector(c) for o in meshes for c in o.bound_box]
    lo = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
    hi = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
    dims = hi - lo
    k = size / max(dims.x, dims.y, dims.z, 1e-6)
    root = bpy.data.objects.new("root", None)
    bpy.context.scene.collection.objects.link(root)
    centre = Vector(((lo.x + hi.x) / 2, (lo.y + hi.y) / 2, lo.z))
    for o in new:
        if o.parent is None:
            o.parent = root
            o.matrix_parent_inverse = root.matrix_world.inverted()
    root.location = -centre
    bpy.context.view_layer.update()
    holder = bpy.data.objects.new("holder", None)
    bpy.context.scene.collection.objects.link(holder)
    root.parent = holder
    holder.scale = (k, k, k)
    holder.rotation_euler = (0, 0, yaw)
    holder.location = (x, y, 0.0)
    return {"dims_m": [round(d * k, 3) for d in dims]}


def exposed(lin_rgb, seed):
    lum = 0.2126 * lin_rgb[..., 0] + 0.7152 * lin_rgb[..., 1] + 0.0722 * lin_rgb[..., 2]
    x = np.clip(lin_rgb * (0.18 / max(1e-6, float(lum.mean()))), 0, None)
    srgb = np.where(x <= 0.0031308, 12.92 * x, 1.055 * np.power(x, 1 / 2.4) - 0.055)
    dn = np.clip(srgb, 0, 1) * 255.0 + np.random.default_rng(seed).normal(0, 2.0, x.shape)
    return np.clip(np.round(dn), 0, 255).astype(np.uint8)


def render_rgb(path):
    bpy.context.scene.render.filepath = path
    bpy.ops.render.render(write_still=True)
    img = bpy.data.images.load(path)
    px = np.array(img.pixels[:], dtype=np.float32).reshape(H, W, 4)[::-1, :, :3]
    bpy.data.images.remove(img)
    os.remove(path)
    return px


def truth(rx, ry, x, y):
    dx, dy = x - rx, y - ry
    return {"distance_m": round(math.hypot(dx, dy), 3), "bearing_deg": round(math.degrees(math.atan2(dx, dy)), 2)}


def frame_plan(assets, n_frames, seed=SEED):
    """Every frame's draws, fixed by the seed before any render.

    KNOWN GAP (review, 2026-11-29; P3 not run): no check that a hazard is
    inside the field of view, clear of furniture, the column and the walls,
    or that furniture does not enclose the camera. Add a visibility check
    (or a hazard-only mask pass) before P3 is ever scored. Also owed
    (review): a Cycles seed per frame (setup_render leaves 0), and the PNG
    written to a temporary name and renamed after imwrite succeeds."""
    rng = random.Random(seed)
    furn = [a for a in assets if a["role"] == "furniture"]
    haz = [a for a in assets if a["role"] == "hazard"]
    plans = []
    for i in range(n_frames):
        rx, ry = rng.uniform(-0.6, 0.6), rng.uniform(-0.5, 1.5)
        items = []
        for _ in range(2):
            a = rng.choice(furn)
            items.append({"asset": a, "x": rx + rng.uniform(-0.7, 0.7),
                          "y": ry + rng.uniform(0.5, 1.8), "yaw": rng.uniform(0, 2 * math.pi)})
        h = None
        if i % 2 == 1:
            a = rng.choice(haz)
            h = {"asset": a, "x": rx + rng.uniform(-0.4, 0.4), "y": ry + rng.uniform(0.4, 1.5),
                 "yaw": rng.uniform(0, 2 * math.pi)}
        plans.append({"i": i, "floor": "glossy" if (i // 2) % 2 == 0 else "matte",
                      "robot": (rx, ry), "furniture": items, "hazard": h})
    return plans


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--assets")
    ap.add_argument("--stairs", choices=["up", "down"])
    ap.add_argument("--out", required=True)
    ap.add_argument("--first", type=int, default=0)
    ap.add_argument("--count", type=int, default=200)
    ap.add_argument("--spp", type=int, default=128)
    a = ap.parse_args(argv)
    os.makedirs(a.out, exist_ok=True)
    if a.stairs:
        # P4: the stairs' near edge at 1.6 m (render.py); lens-to-edge ranges.
        for floor in ("matte", "glossy"):
            for rng_m in (0.3, 0.6, 1.0, 1.5, 2.0):
                R.build(a.stairs, floor == "glossy")
                R.setup_render(a.spp, True)
                ry = 1.6 - rng_m - AHEAD
                pantilt_camera(0.0, ry)
                name = f"stairs-{a.stairs}-{floor}-{rng_m:.1f}"
                img = exposed(render_rgb(os.path.join(a.out, f"tmp-{name}.exr")), 7)
                with open(os.path.join(a.out, name + ".json"), "w") as f:
                    json.dump({"stairs": a.stairs, "floor": floor, "edge_from_lens_m": rng_m,
                               "edge_from_centre_m": round(rng_m + AHEAD, 3)}, f)
                cv2.imwrite(os.path.join(a.out, name + ".png"), img[..., ::-1])
                print(name, flush=True)
        return
    assets = json.load(open(a.assets))
    for p in frame_plan(assets, 200)[a.first:a.first + a.count]:
        name = f"p3-{p['i']:03d}"
        # The PNG is written last, so its presence means the frame is whole.
        if os.path.exists(os.path.join(a.out, name + ".png")):
            continue
        R.build("room", p["floor"] == "glossy")
        R.setup_render(a.spp, True)
        rx, ry = p["robot"]
        pantilt_camera(rx, ry)
        rec = {"i": p["i"], "floor": p["floor"], "robot": [rx, ry], "items": []}
        for it in p["furniture"] + ([p["hazard"]] if p["hazard"] else []):
            asst = it["asset"]
            got = place(asst["path"], SIZE[asst["category"]], it["x"], it["y"], it["yaw"])
            rec["items"].append({"uid": asst["uid"], "category": asst["category"], "role": asst["role"],
                                 "placed": got is not None, **truth(rx, ry, it["x"], it["y"]),
                                 **(got or {})})
        img = exposed(render_rgb(os.path.join(a.out, f"tmp-{name}.exr")), p["i"])
        with open(os.path.join(a.out, name + ".json"), "w") as f:
            json.dump(rec, f)
        cv2.imwrite(os.path.join(a.out, name + ".png"), img[..., ::-1])
        print(name, flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
