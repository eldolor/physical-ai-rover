# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.332.R1 (sensor layer, 3.339.A): E7's geometric glare model.

3.332's E7: "the engine gives what our geometric glare model needs: rays it
can cast from any point, a material tag per surface (gloss, texture), and
light positions. The model, our sensor layer on top of the engine, then
gives in G: the near-floor return share for each of ten 64 px column bands;
the ring count; a below-floor phantom." The gate is the primitives; the
bands are "judged once and recorded per engine" against the Rover's 0.35,
0.27, 0.32, 0.47, 0.91, 0.95, 0.35, 0.07, 0.02, 0.01 (3.222's glare
re-check of 2026-11-29, `a7-recheck`: near-floor rows v 380-480 of the
OAK-D's 480-row frame).

    glare.bands(sim, P, scene, chassis, tilt) -> {"bands": [10 floats], "ring": int,
                                                  "phantom_m": float | None, ...}

**The model** (written before it was run on G; judgement, not fitted):
1. The OAK-D's pixel rays (`rover.oakd`'s field and size) from its lens at
   `chassis`, its elevation `tilt` (rad, up-positive: G's
   `camera_tilt_deg`; it replaces `rover.oakd.pitch_deg`), cast by the
   ENGINE (`sim.cast_rays`). The material each returns is the engine's tag;
   its gloss, colour and emission are `materials` in params.json.
2. A pixel on the floor (body 'floor') of gloss g sees two things: the
   floor's own texture, with radiance `D = (1 - k) rho_floor`, and the mirror
   image along the reflected ray, cast again by the engine from the floor
   point, with radiance `M = k rho_seen`. `k = g F(theta)`, Schlick's Fresnel
   term for varnish (`F0` 0.04, a refractive index of 1.5) at the ray's
   incidence: a floor mirrors little looking down and much at a grazing view.
   `rho` is a surface's mean colour plus its emission times the intensity of
   the scene light nearest it (`scene.lights`; the curtains case dims them);
   a reflected ray that escapes the room (G has no ceiling) sees 0.
3. Where `M > D` the stereo matches the mirror image, not the floor:
   * the image is featureless (an emissive surface, or a `plain` texture:
     the door's and windows' daylight, the white column and walls): **no
     return** (3.222: "the polished hardwood mirrors the front door's and
     windows' daylight on the right and the white column and wainscot on the
     left");
   * the image is textured (wood, tile, carpet): a return at the mirror
     image's depth, the two legs' length: **below the floor** (3.222 (d):
     "two of a mirrored wall at -100 to -120 cm").

   Elsewhere the floor returns. Surfaces other than the floor return.
4. The near-floor share per band: the returned share of the pixels in
   3.222's near-floor rows (v 380-480 of its 480-row frame, `REF_ROWS`),
   mapped to this frame by their offset from the image centre (the same fx,
   so the same rays: rows 340-400 of a 400-row frame), in each 64 px column
   band (`sensors.glare`), on the pixels the robot code reads (every
   `Tuning.stride`-th). The stereo's blind wedge (3.222 amendment 7: floor
   near on the right never returns) is part of the camera the Rover's
   numbers came from, so it is applied, by the robot code's own
   `DepthGeometry._blind` at the board's 7.5 cm baseline
   (`faults.NEAR_BLIND_BASELINE_CM`); the shares without it are recorded
   beside (`bands_no_wedge`).
5. The ring and the phantom come from the robot server's own code on that
   depth: `robot.oakd_depth.DepthGeometry.blocks()`'s drop block (at the
   same tilt), folded by `robot.drop_guard.DropGuard` (`ring_seen`: "every
   corridor column sees floor from its MinZ ring"), the corridor the
   Rover's collision footprint and `robot.safety`'s
   `CORRIDOR_SIDE_MARGIN_CM` (read from its source: importing
   robot.safety needs yaml, which not every engine's venv has). The ring
   count is the frames of `sensors.glare.ring_points` (30) whose ring is
   seen: the model has no noise and the Rover stands still, so it is 0 or
   30. The phantom: the nearest drop zone read as an edge below the floor
   (m), None if none.
"""

from __future__ import annotations

import ast
import copy
import math

import numpy as np

import common as C
import reference
from faults import NEAR_BLIND_BASELINE_CM
from sensors import OD, _mm

F0 = 0.04                    # Schlick's normal-incidence reflectance, n = 1.5 (varnish)
REF_ROWS, REF_HEIGHT = (380, 480), 480    # 3.222's near-floor rows of its 480-row frame
FEATURELESS = ("plain",)


def _robot_const(rel: str, name: str):
    """A module-level constant of the robot code, read from its source."""
    tree = ast.parse(C.repo_path(rel).read_text())
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == name for t in node.targets):
            return ast.literal_eval(node.value)
    raise KeyError(f"{name} not in {rel}")


def _radiance(P: dict, scene, mats, points) -> np.ndarray:
    """rho per hit: mean colour plus emission times the nearest light's
    intensity; 0 where nothing was hit."""
    rho = np.zeros(len(mats))
    lights = [(np.asarray(li.pos, dtype=float), li.intensity) for li in scene.lights]
    for name in set(mats.tolist()) - {""}:
        sel = mats == name
        m = P["materials"].get(name)
        if m is None:            # the Rover, or an engine-only tag: a grey diffuse
            rho[sel] = 0.5
            continue
        base = float(np.mean(m["rgba"][:3]))
        em = float(m.get("emissive", 0.0))
        if em and lights:
            d = np.stack([np.linalg.norm(points[sel] - p, axis=1) for p, _ in lights], axis=1)
            inten = np.array([i for _, i in lights])[np.argmin(d, axis=1)]
        else:
            inten = 0.0
        rho[sel] = base + em * inten
    return rho


def depth_with_glare(sim, P: dict, scene, chassis: dict, tilt: float):
    """The OAK-D's depth (m, (H, W), inf = none) under the model, and the
    per-pixel outcome: 0 not floor, 1 floor returned, 2 glare (no return),
    3 mirror image (below the floor)."""
    P2 = copy.deepcopy(P)
    P2["rover"]["oakd"]["pitch_deg"] = -math.degrees(tilt)
    o = P2["rover"]["oakd"]
    pos, R = C.sensor_pose(P2, chassis, "oakd")
    W, H = int(o["width"]), int(o["height"])
    dirs, _, _, _ = reference.pinhole(R, o["hfov_deg"], W, H)
    flat = dirs.reshape(-1, 3)
    norm = np.linalg.norm(flat, axis=1)
    dhat = flat / norm[:, None]
    far = o["far"] * float(norm.max())
    o_ = np.broadcast_to(pos, flat.shape).copy()
    dist, body, mat = sim.cast_rays(o_, dhat, far)
    dist = np.asarray(dist, dtype=float)
    body = np.asarray(body, dtype=object)
    mat = np.asarray(mat, dtype=object)
    depth = dist / norm
    outcome = np.zeros(len(flat), dtype=np.int8)
    fl = (body == "floor") & np.isfinite(dist)
    outcome[fl] = 1
    if fl.any():
        p = pos + dist[fl, None] * dhat[fl]
        n = np.array([0.0, 0.0, 1.0])
        cos_i = np.clip(-(dhat[fl] @ n), 0.0, 1.0)
        F = F0 + (1.0 - F0) * (1.0 - cos_i) ** 5
        gloss = np.array([float(P["materials"].get(m, {"gloss": 0.0})["gloss"]) for m in mat[fl]])
        k = gloss * F
        r = dhat[fl] - 2.0 * (dhat[fl] @ n)[:, None] * n
        d2, _b2, m2 = sim.cast_rays(p + 1e-4 * n, r, 50.0)
        d2 = np.asarray(d2, dtype=float)
        m2 = np.asarray(m2, dtype=object)
        p2 = p + np.where(np.isfinite(d2), d2, 0.0)[:, None] * r
        seen = np.where(np.isfinite(d2), _radiance(P, scene, m2, p2), 0.0)
        floor_rho = _radiance(P, scene, mat[fl], p)
        mirror = k * seen > (1.0 - k) * floor_rho
        texture = np.array([P["materials"].get(m, {}).get("texture", "plain") for m in m2])
        emissive = np.array([float(P["materials"].get(m, {}).get("emissive", 0.0)) for m in m2])
        flat_img = (emissive > 0) | np.isin(texture, FEATURELESS)
        glare = mirror & flat_img
        image = mirror & ~flat_img & np.isfinite(d2)
        idx = np.flatnonzero(fl)
        outcome[idx[glare]] = 2
        outcome[idx[image]] = 3
        dd = depth[idx]
        dd[glare] = np.inf
        # the mirror image's depth along the optical axis: both legs
        dd[image] = (dist[fl][image] + d2[image]) / norm[fl][image]
        depth[idx] = dd
    out = (depth < o["near"]) | (depth > o["far"]) | ~np.isfinite(depth)
    depth[out] = np.inf
    return depth.reshape(H, W), outcome.reshape(H, W), P2


def bands(sim, P: dict, scene, chassis: dict, tilt: float) -> dict:
    """E7's numbers in G (module docstring)."""
    g = P["sensors"]["glare"]
    depth, outcome, P2 = depth_with_glare(sim, P, scene, chassis, tilt)
    H, W = depth.shape
    o = P2["rover"]["oakd"]
    fx = (W / 2.0) / math.tan(math.radians(o["hfov_deg"]) / 2.0)
    intr = OD.Intrinsics(width=W, height=H, fx=fx, fy=fx, cx=(W - 1) / 2.0, cy=(H - 1) / 2.0,
                         baseline_cm=NEAR_BLIND_BASELINE_CM)
    mount = OD.Mount(height_cm=100.0 * o["pos"][2], pitch_deg=float(o["pitch_deg"]),
                     x_cm=100.0 * o["pos"][0], lateral_cm=100.0 * o["pos"][1])
    geom = OD.DepthGeometry(intr, mount, OD.Tuning(), cols=OD.COLS, fov_deg=o["hfov_deg"])
    s_ = int(geom.tuning.stride)
    mm = _mm(depth)
    seen = mm[::s_, ::s_] > 0
    blind = geom._blind                       # the robot code's wedge, on its strided grid
    mm[::s_, ::s_][blind] = 0
    shift = (H - 1) / 2.0 - (REF_HEIGHT - 1) / 2.0
    r0, r1 = REF_ROWS[0] + shift, REF_ROWS[1] + shift
    rows = np.arange(0, H, s_)
    near_r = (rows >= r0) & (rows < r1)
    cols = np.arange(0, W, s_)

    def shares(ok):
        out = []
        for b in range(int(g["bands"])):
            sel = (cols >= b * int(g["band_px"])) & (cols < (b + 1) * int(g["band_px"]))
            px = ok[near_r][:, sel]
            out.append(float(px.mean()) if px.size else float("nan"))
        return out
    share = shares(seen & ~blind)
    share_nw = shares(seen)
    blocks = geom.blocks(mm, drop="on")
    ring = ring_seen(P, blocks["drop"])
    edges = [z["distance_cm"] / 100.0 for z in blocks["drop"]["zones"]
             if z.get("status") == OD.ZONE_RANGE and z.get("kind") == "edge"]
    near_out = outcome[int(math.ceil(r0)):int(math.ceil(r1))]
    return {"bands": share, "bands_no_wedge": share_nw, "near_rows": [r0, min(r1, H)],
            "ring": int(g["ring_points"]) if ring else 0,
            "ring_of": int(g["ring_points"]), "ring_seen": bool(ring),
            "phantom_m": min(edges) if edges else None, "edges_m": sorted(edges),
            "near_glare_share": float((near_out == 2).mean()),
            "near_mirror_share": float((near_out == 3).mean()),
            "tilt_deg": math.degrees(tilt)}


class _Still:
    """A body at rest for DropGuard: wheels and odometry that never move."""

    def __init__(self, radius: float):
        self.r = radius

    def get_wheel_state(self):
        return {"usable": True, "left": {"position_rad": 0.0}, "right": {"position_rad": 0.0},
                "wheel_radius_m": self.r}

    def get_odometry(self):
        return {"usable": True, "heading_deg": 0.0}


def ring_seen(P: dict, drop_block: dict) -> bool:
    """robot.drop_guard's verdict on one drop block, the Rover at rest."""
    from robot.drop_guard import DropGuard
    boxes = [c for c in P["rover"]["collision"] if c["type"] == "box"]
    half_len = 100.0 * max(max(abs(c["min"][0]), abs(c["max"][0])) for c in boxes)
    half_wid = 100.0 * max(max(abs(c["min"][1]), abs(c["max"][1])) for c in boxes)
    margin = _robot_const("robot/safety_geometry.py", "CORRIDOR_SIDE_MARGIN_CM")
    guard = DropGuard(half_len, half_wid, margin)
    guard.update(_Still(P["rover"]["wheel"]["radius"]), {"drop": drop_block})
    return bool(guard.ring_seen)
