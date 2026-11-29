# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.246 stage 1: render the OAK-D Lite's mono stereo pair in Cycles.

Run with Blender's Python module (`pip install bpy`, Python 3.11), NOT the
repo's venv:

    python render.py --scene room --floor glossy --spp 64 --out OUT

Writes OUT/<scene>-<floor>/pose_NN_{left,right}.npy: linear luminance,
float32, 480x640 (amendment 1's geometry). Exposure, noise and 8-bit
happen in stereo.py, so one render serves any exposure rule.

Scenes (all ours; none is the user's house):
  box     neutral test box, to choose the sample count
  room    a polished wood floor, sunlit windows on the right, a glazed door
          ahead, a white column and wainscot on the left (3.222's glare
          re-check described in words)
  up      the room with three steps up ahead (18 cm risers, 28 cm treads)
  down    the room with a stairwell down ahead (2.5 m)
"""
import argparse
import math
import os
import sys
import time

import bpy
import numpy as np

W, H, F = 640, 480, 433.0
BASELINE = 0.075
LENS_H = 0.14


def clear():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def mat_simple(name, rgb, rough=0.6):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    b = m.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (*rgb, 1)
    b.inputs["Roughness"].default_value = rough
    return m


def mat_floor(glossy):
    """Wood: plank bands along the view (y), grain noise, seams."""
    m = bpy.data.materials.new("floor_glossy" if glossy else "floor_matte")
    m.use_nodes = True
    nt = m.node_tree
    b = nt.nodes["Principled BSDF"]
    tc = nt.nodes.new("ShaderNodeTexCoord")
    mp = nt.nodes.new("ShaderNodeMapping")
    mp.inputs["Scale"].default_value = (1.0, 0.06, 1.0)   # grain runs along y
    nt.links.new(tc.outputs["Object"], mp.inputs["Vector"])
    # Grain: noise stretched along the boards (aperiodic, unlike a wave
    # texture, whose period gives the matcher false matches).
    wave = nt.nodes.new("ShaderNodeTexNoise")
    wave.inputs["Scale"].default_value = 40.0
    wave.inputs["Detail"].default_value = 6.0
    wave.inputs["Distortion"].default_value = 0.5
    nt.links.new(mp.outputs["Vector"], wave.inputs["Vector"])
    noise = nt.nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 120.0
    noise.inputs["Detail"].default_value = 8.0
    nt.links.new(tc.outputs["Object"], noise.inputs["Vector"])
    mix = nt.nodes.new("ShaderNodeMix")
    mix.data_type = "FLOAT"
    mix.inputs["Factor"].default_value = 0.4
    nt.links.new(wave.outputs["Fac"], mix.inputs["A"])
    nt.links.new(noise.outputs["Fac"], mix.inputs["B"])
    # Plank seams: boards 12 cm wide (x), 1.2 m long (y).
    brick = nt.nodes.new("ShaderNodeTexBrick")
    brick.inputs["Scale"].default_value = 1.0
    brick.inputs["Brick Width"].default_value = 0.12
    brick.inputs["Row Height"].default_value = 1.2
    brick.inputs["Mortar Size"].default_value = 0.003
    brick.inputs["Color1"].default_value = (1, 1, 1, 1)
    brick.inputs["Color2"].default_value = (0.85, 0.85, 0.85, 1)
    brick.inputs["Mortar"].default_value = (0.3, 0.3, 0.3, 1)
    sw = nt.nodes.new("ShaderNodeMapping")
    nt.links.new(tc.outputs["Object"], sw.inputs["Vector"])
    nt.links.new(sw.outputs["Vector"], brick.inputs["Vector"])
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].color = (0.08, 0.035, 0.015, 1)
    ramp.color_ramp.elements[1].color = (0.50, 0.30, 0.15, 1)
    nt.links.new(mix.outputs["Result"], ramp.inputs["Fac"])
    mul = nt.nodes.new("ShaderNodeMix")
    mul.data_type = "RGBA"
    mul.blend_type = "MULTIPLY"
    mul.inputs["Factor"].default_value = 1.0
    nt.links.new(ramp.outputs["Color"], mul.inputs["A"])
    nt.links.new(brick.outputs["Color"], mul.inputs["B"])
    nt.links.new(mul.outputs["Result"], b.inputs["Base Color"])
    if glossy:
        b.inputs["Roughness"].default_value = 0.06
        b.inputs["Coat Weight"].default_value = 1.0
        b.inputs["Coat Roughness"].default_value = 0.02
    else:
        b.inputs["Roughness"].default_value = 0.65
        b.inputs["Coat Weight"].default_value = 0.0
    return m


def box(name, x0, x1, y0, y1, z0, z1, mat):
    bpy.ops.mesh.primitive_cube_add(location=((x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2))
    o = bpy.context.object
    o.name = name
    o.scale = ((x1 - x0) / 2, (y1 - y0) / 2, (z1 - z0) / 2)
    o.data.materials.append(mat)
    # World-scale texture coordinates: the wood's grain and planks are in
    # metres, not stretched with the object.
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    return o


def plane(name, x0, x1, y0, y1, z, mat):
    bpy.ops.mesh.primitive_plane_add(location=((x0 + x1) / 2, (y0 + y1) / 2, z))
    o = bpy.context.object
    o.name = name
    o.scale = ((x1 - x0) / 2, (y1 - y0) / 2, 1)
    o.data.materials.append(mat)
    # World-scale texture coordinates: the wood's grain and planks are in
    # metres, not stretched with the object.
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    return o


def wall_x(name, x, t, y0, y1, holes, mat, h=2.5):
    """A wall in the y-z plane at x (thickness t outward), with rectangular
    holes [(ya, yb, za, zb)]."""
    xs = (x, x + t) if t > 0 else (x + t, x)
    ys = sorted({y0, y1, *[v for hh in holes for v in hh[:2]]})
    for ya, yb in zip(ys, ys[1:]):
        hole = [hh for hh in holes if hh[0] <= ya and yb <= hh[1]]
        if not hole:
            box(name, *xs, ya, yb, 0, h, mat)
        else:
            _, _, za, zb = hole[0]
            if za > 0:
                box(name, *xs, ya, yb, 0, za, mat)
            box(name, *xs, ya, yb, zb, h, mat)


def wall_y(name, y, t, x0, x1, holes, mat, h=2.5):
    ys = (y, y + t) if t > 0 else (y + t, y)
    xs = sorted({x0, x1, *[v for hh in holes for v in hh[:2]]})
    for xa, xb in zip(xs, xs[1:]):
        hole = [hh for hh in holes if hh[0] <= xa and xb <= hh[1]]
        if not hole:
            box(name, xa, xb, *ys, 0, h, mat)
        else:
            _, _, za, zb = hole[0]
            if za > 0:
                box(name, xa, xb, *ys, 0, za, mat)
            box(name, xa, xb, *ys, zb, h, mat)


def world_daylight():
    w = bpy.data.worlds.new("sky")
    bpy.context.scene.world = w
    w.use_nodes = True
    nt = w.node_tree
    bg = nt.nodes["Background"]
    sky = nt.nodes.new("ShaderNodeTexSky")
    sky.sky_type = "MULTIPLE_SCATTERING" if "MULTIPLE_SCATTERING" in [
        e.identifier for e in sky.bl_rna.properties["sky_type"].enum_items] else "NISHITA"
    sky.sun_elevation = math.radians(35)
    # The sky's sun where the lamp's is: 60 deg clockwise of +y (toward the
    # windows, +x), 35 deg up. Convention checked by an equirectangular
    # render: the sky's brightest azimuth, clockwise of +y, equals
    # sun_rotation (2026-11-29; -60 had put it behind the left wall).
    sky.sun_rotation = math.radians(60)
    # The direct sun is the SUN lamp below; no second sun disc (review).
    sky.sun_disc = False
    nt.links.new(sky.outputs["Color"], bg.inputs["Color"])
    bg.inputs["Strength"].default_value = 0.3


def build(scene, glossy):
    clear()
    white = mat_simple("white", (0.8, 0.8, 0.78), 0.5)
    wain = mat_simple("wainscot", (0.85, 0.85, 0.83), 0.35)
    ceil = mat_simple("ceiling", (0.85, 0.85, 0.85), 0.9)
    floor = mat_floor(glossy)
    X0, X1, Y0, Y1 = -1.75, 1.75, -1.0, 6.0
    plane("floor", X0, X1, Y0, Y1, 0.0, floor)
    plane("ceiling", X0, X1, Y0, Y1, 2.5, ceil)
    # Right: two windows, sill 0.5, head 2.2.
    wall_x("right", X1, 0.15, Y0, Y1, [(1.0, 2.2, 0.5, 2.2), (2.8, 4.2, 0.5, 2.2)], white)
    # Left: white wall, a white wainscot band and a white column.
    wall_x("left", X0, -0.15, Y0, Y1, [], white)
    box("wainscot", X0, X0 + 0.02, Y0, Y1, 0.0, 0.9, wain)
    box("column", -1.05, -0.75, 2.0, 2.3, 0.0, 2.5, white)
    # Ahead: a door opening with glass-free daylight beyond, and a window.
    wall_y("front", Y1, 0.15, X0, X1, [(0.4, 1.3, 0.0, 2.1), (-1.2, -0.2, 0.9, 2.1)], white)
    wall_y("back", Y0, -0.15, X0, X1, [], white)
    # A bright ground outside so the door shows daylight, not black.
    plane("outside", -20, 20, -20, 30, -0.01, mat_simple("lawn", (0.25, 0.3, 0.2), 0.9))
    if scene == "up":
        for i in range(3):
            box(f"step{i}", -0.6, 0.6, 1.6 + 0.28 * i, 3.0, 0.0, 0.18 * (i + 1), floor)
    if scene == "down":
        # Cut a stairwell: replace the floor with pieces around a hole
        # y 1.6..3.0, x -0.6..0.6, and a deep shaft below.
        bpy.data.objects.remove(bpy.data.objects["floor"])
        plane("floor_a", X0, X1, Y0, 1.6, 0.0, floor)
        plane("floor_b", X0, X1, 3.0, Y1, 0.0, floor)
        plane("floor_c", X0, -0.6, 1.6, 3.0, 0.0, floor)
        plane("floor_d", 0.6, X1, 1.6, 3.0, 0.0, floor)
        box("shaft_floor", -0.6, 0.6, 1.6, 3.0, -2.6, -2.5, white)
        box("shaft_l", -0.7, -0.6, 1.6, 3.0, -2.5, 0.0, white)
        box("shaft_r", 0.6, 0.7, 1.6, 3.0, -2.5, 0.0, white)
        box("shaft_f", -0.6, 0.6, 3.0, 3.1, -2.5, 0.0, white)
        box("shaft_n", -0.6, 0.6, 1.5, 1.6, -2.5, -0.02, white)
    if scene == "box":
        for o in list(bpy.data.objects):
            if o.name.startswith(("right", "front", "outside")):
                bpy.data.objects.remove(o)
        wall_x("right", X1, 0.15, Y0, Y1, [], white)
        wall_y("front", Y1, 0.15, X0, X1, [], white)
        bpy.ops.object.light_add(type="AREA", location=(0, 2.5, 2.4))
        bpy.context.object.data.energy = 400
        bpy.context.object.data.size = 1.5
        return
    world_daylight()
    bpy.ops.object.light_add(type="SUN")
    sun = bpy.context.object
    sun.data.energy = 4.0
    sun.data.angle = math.radians(0.6)
    # Sunlight in through the right windows, falling on the floor: the
    # lamp's light travels along its -Z, here (-0.71, -0.41, -0.57), i.e.
    # from the +x side (the windows), 35 deg up, toward the camera (review:
    # Z -60 deg sent it from behind the windowless left wall).
    sun.rotation_euler = (math.radians(55), 0, math.radians(120))


def setup_render(spp, denoise=False):
    s = bpy.context.scene
    s.render.engine = "CYCLES"
    s.cycles.device = "CPU"
    s.cycles.samples = spp
    s.cycles.use_denoising = denoise
    if denoise:
        s.cycles.denoiser = "OPENIMAGEDENOISE"
    s.cycles.use_adaptive_sampling = False
    s.cycles.seed = 0
    s.render.resolution_x, s.render.resolution_y = W, H
    s.render.resolution_percentage = 100
    s.view_settings.view_transform = "Standard"
    s.view_settings.look = "None"
    s.render.image_settings.file_format = "OPEN_EXR"
    s.render.image_settings.color_depth = "32"


def camera(x, y):
    cam = bpy.data.cameras.new("cam")
    cam.sensor_fit = "VERTICAL"
    cam.sensor_height = 4.8
    cam.lens = F * 4.8 / H          # focal in mm on a 4.8 mm sensor
    cam.clip_start = 0.01
    o = bpy.data.objects.new("cam", cam)
    bpy.context.scene.collection.objects.link(o)
    o.location = (x, y, LENS_H)
    o.rotation_euler = (math.pi / 2, 0, 0)    # look along +y, level
    bpy.context.scene.camera = o
    return o


def render_lum(path):
    bpy.context.scene.render.filepath = path
    bpy.ops.render.render(write_still=True)
    img = bpy.data.images.load(path)
    px = np.array(img.pixels[:], dtype=np.float32).reshape(H, W, 4)[::-1]
    bpy.data.images.remove(img)
    os.remove(path)
    return (0.2126 * px[..., 0] + 0.7152 * px[..., 1] + 0.0722 * px[..., 2]).astype(np.float32)


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--scene", required=True, choices=["box", "room", "up", "down"])
    ap.add_argument("--floor", default="glossy", choices=["glossy", "matte"])
    ap.add_argument("--spp", type=int, default=64)
    ap.add_argument("--poses", default="0:20", help="a:b of 5 cm steps ahead")
    ap.add_argument("--y0", type=float, default=0.0, help="lens y at pose 0 (m)")
    ap.add_argument("--denoise", action="store_true")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    build(a.scene, a.floor == "glossy")
    setup_render(a.spp, a.denoise)
    cam = camera(0.0, 0.0)
    d = os.path.join(a.out, f"{a.scene}-{a.floor}-{a.spp}" + ("d" if a.denoise else ""))
    os.makedirs(d, exist_ok=True)
    lo, hi = (int(v) for v in a.poses.split(":"))
    for i in range(lo, hi):
        y = a.y0 + 0.05 * i
        for k, (side, dx) in enumerate((("left", -BASELINE / 2), ("right", BASELINE / 2))):
            cam.location = (dx, y, LENS_H)
            # Each eye and pose its own path-tracing seed: shared render
            # noise between the eyes would match at zero disparity (review).
            bpy.context.scene.cycles.seed = 2 * i + k
            t = time.time()
            lum = render_lum(os.path.join(d, "tmp.exr"))
            np.save(os.path.join(d, f"pose_{i:02d}_{side}.npy"), lum)
            print(f"{d} pose {i} {side} {time.time() - t:.1f}s", flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
