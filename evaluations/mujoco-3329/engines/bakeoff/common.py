# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.329.A1: what every engine's adapter shares -- the parameters, the
scenes' geometry, the start poses a seed gives, the camera, and the scan's
reference answer.

Pure Python and numpy, so it runs in every engine's own environment
(Python 3.12 or 3.13). An adapter builds its scene from these helpers and
nothing else, so the four engines see the same world.
"""

from __future__ import annotations

import json
import math
import random
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
SCENES = ("flat", "lip", "patch", "board", "walls")


def params() -> dict:
    return json.loads((HERE / "params.json").read_text())


def wheel_positions(P: dict) -> list[tuple[str, float, float]]:
    """(side, x, y) of the six wheel centres in the chassis frame; side is
    "L" (+y) or "R" (-y). Wheel centres sit at z = radius on a flat floor."""
    w = P["wheel"]
    half = w["track"] / 2.0
    return [(s, x, half if s == "L" else -half)
            for s in ("L", "R") for x in w["axle_x"]]


def chassis_centre_z(P: dict) -> float:
    """The chassis box's centre height when the Rover stands on a flat floor."""
    c = P["chassis"]
    return c["bottom_z"] + c["height"] / 2.0


def seed_pose(seed: int, x: float = 0.0) -> tuple[float, float, float]:
    """K2/K5's seeds: a start within +/-1 cm and +/-2 degrees (amendment 4).
    Seed 0 is the nominal pose, so K3 and K8 start where the sweeps do."""
    if seed == 0:
        return (x, 0.0, 0.0)
    r = random.Random(seed)
    return (x + r.uniform(-0.01, 0.01), r.uniform(-0.01, 0.01),
            math.radians(r.uniform(-2.0, 2.0)))


def wheel_speeds(P: dict, v: float, w: float = 0.0) -> tuple[float, float]:
    """Kinematic wheel angular velocities (rad/s) for body speed v (m/s) and
    yaw rate w (rad/s), skid steer."""
    r, half = P["wheel"]["radius"], P["wheel"]["track"] / 2.0
    return ((v - w * half) / r, (v + w * half) / r)


# -- the board ---------------------------------------------------------------

def board_arc_vertices(P: dict, n: int = 24) -> np.ndarray:
    """The rocker's convex base, in the board's frame (origin on the deck's
    underside, centre): an arc segment of radius R spanning the chord along x,
    extruded across y. Its lowest point is at z = -sagitta. Convex, so every
    engine can use it as a convex hull."""
    b = P["board"]
    R, c, wy = b["arc_radius"], b["arc_chord"], b["deck_width"] / 2.0
    half = math.asin((c / 2.0) / R)
    s = board_sagitta(P)
    verts = []
    for y in (-wy, wy):
        for i in range(n + 1):
            a = -half + 2 * half * i / n
            # chord ends at z = 0 (the deck's underside), the arc's bottom at -s
            verts.append((R * math.sin(a), (R - s) - R * math.cos(a), y))
    verts = [(x, y, z) for x, z, y in verts]
    return np.asarray(verts, dtype=float)


def board_sagitta(P: dict) -> float:
    b = P["board"]
    R, c = b["arc_radius"], b["arc_chord"]
    return R - math.sqrt(R * R - (c / 2.0) ** 2)


def write_obj(path: Path, verts: np.ndarray) -> Path:
    """A point-cloud OBJ (vertices and a hull's faces) for engines that load
    a convex mesh from a file."""
    faces = _hull_faces(verts)
    lines = [f"v {x:.6f} {y:.6f} {z:.6f}" for x, y, z in verts]
    lines += [f"f {a+1} {b+1} {c+1}" for a, b, c in faces]
    path.write_text("\n".join(lines) + "\n")
    return path


def _hull_faces(v: np.ndarray) -> list[tuple[int, int, int]]:
    """Faces of the extruded arc segment (two arc caps and the side quads),
    wound outward. Built from the known structure, not a general hull."""
    n = len(v) // 2
    faces = []
    # side strips between consecutive arc points (including the flat top chord)
    ring = list(range(n)) + [0]
    for i in range(n):
        a, b = ring[i], ring[i + 1]
        faces.append((a, b + n, b))
        faces.append((a, a + n, b + n))
    # caps (fans), y = -wy and y = +wy
    for i in range(1, n - 1):
        faces.append((0, i, i + 1))
        faces.append((n, n + i + 1, n + i))
    return faces


# -- the walls (K6) ----------------------------------------------------------

def walls() -> dict:
    """scaled_house's walls as axis-aligned boxes (walls_scaled_house.json,
    exported from sim/maps by export_walls.py)."""
    return json.loads((HERE / "walls_scaled_house.json").read_text())


def scan_reference(x: float, y: float, yaw: float, boxes: list, n: int,
                   max_range: float) -> np.ndarray:
    """The scan's right answer: 2-D ray against each wall box (slab test),
    rays from yaw counter-clockwise over a full turn. inf past max_range."""
    a = yaw + np.arange(n) * (2 * math.pi / n)
    dx, dy = np.cos(a), np.sin(a)
    best = np.full(n, np.inf)
    with np.errstate(divide="ignore", invalid="ignore"):
        for (x0, y0, x1, y1) in boxes:
            tx0, tx1 = (x0 - x) / dx, (x1 - x) / dx
            ty0, ty1 = (y0 - y) / dy, (y1 - y) / dy
            tmin = np.maximum(np.minimum(tx0, tx1), np.minimum(ty0, ty1))
            tmax = np.minimum(np.maximum(tx0, tx1), np.maximum(ty0, ty1))
            hit = (tmax >= np.maximum(tmin, 0)) & (tmin > 0)
            best = np.where(hit & (tmin < best), tmin, best)
    best[best > max_range] = np.inf
    return best


def scan_poses(count: int, seed: int = 329) -> list[tuple[float, float, float]]:
    """K6's poses: free cells of scaled_house, seeded, at least 0.2 m from a wall."""
    W = walls()
    r = random.Random(seed)
    out = []
    while len(out) < count:
        x, y = r.uniform(0, W["size"][0]), r.uniform(0, W["size"][1])
        if all(not (x0 - 0.2 < x < x1 + 0.2 and y0 - 0.2 < y < y1 + 0.2)
               for x0, y0, x1, y1 in W["boxes"]):
            out.append((x, y, r.uniform(-math.pi, math.pi)))
    return out


# -- the patch calibration caches --------------------------------------------

def params_fingerprint(P: dict) -> str:
    """What a patch calibration depends on: the Rover, the motor, the patch
    and gravity. A cache made under other values is not reused (review,
    2026-12-04: 3.329.D will replace the placeholders)."""
    import hashlib
    keep = {k: P[k] for k in ("gravity", "chassis", "wheel", "motor", "patch")}
    return hashlib.sha256(json.dumps(keep, sort_keys=True).encode()).hexdigest()[:16]


def cal_load(path: Path, P: dict) -> dict:
    """The cache's entries, or {} when it was made under other parameters."""
    if not path.exists():
        return {}
    table = json.loads(path.read_text())
    return table if table.get("_params") == params_fingerprint(P) else {}


def cal_save(path: Path, P: dict, table: dict) -> None:
    table["_params"] = params_fingerprint(P)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(table, indent=1, sort_keys=True) + "\n")


def camera(P: dict, target: tuple[float, float, float]) -> dict:
    c = P["camera"]
    pos = tuple(t + o for t, o in zip(target, c["offset"]))
    return {"pos": pos, "target": tuple(target), "fovy_deg": c["fovy_deg"],
            "width": c["width"], "height": c["height"]}
