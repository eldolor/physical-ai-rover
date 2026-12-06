# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.337.B: Drake's ray cast pinned (evaluations/engine-reeval-3332/drake/adapter_drake.py).

Drake has no ray-cast query, so its adapter serves cast_rays from rendered
depth and label images. A regular pinhole grid of rays (a depth or camera
image cast as rays) must be rendered on its own grid, every ray through a
pixel centre: without it, E1's first recorded run (superseded/e1-point-a6df367bd.json)
read the far chair leg in one column of H8's depth image where the analytic
ray grazed the near one. Random rays must stay within 1 cm of the analytic
cast. The check runs in Drake's own venv (R1I's setup.sh), and skips where it
is not installed.

3.337.F: a soft layer under point contact (H2's shag) is a box twice its
thickness, so the sink stays linear in 1 / k past half the layer's thickness.
3.337.G: a cable's or a cloth strip's twist past 90 degrees does not lock its
chain joint.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

EVAL = Path(__file__).resolve().parents[1] / "evaluations" / "engine-reeval-3332"
PY = EVAL / ".engines" / "venv-drake" / "bin" / "python"

CHECK = r'''
import math, sys
import numpy as np
sys.path[:0] = ["harness", "drake"]
import common as C, scenes as S, adapter_drake as A, protocol as PR
sl = PR.sensor_layer()
P = C.params()
pt = C.nominal_point(P)

# 1. a pinhole grid is recognised; random directions are not
rng = np.random.default_rng(3)
tx, ty = np.meshgrid(np.linspace(-0.5, 0.5, 9), np.linspace(-0.25, 0.25, 5))
lat = A._lattice(tx.ravel(), ty.ravel())
assert lat is not None and lat[1] == 9 and lat[2] == 5, lat
assert A._lattice(rng.uniform(-1, 1, 40), rng.uniform(-1, 1, 40)) is None

# 2. H8's chair legs: the depth image's bodies match the analytic cast's at the
#    pose E1 failed on (leg3 is hidden behind leg1 at the start)
scene = S.build("H8", P, pt, {"kind": "legs"})
sim = A.Sim(P, scene, pt, variant="point", pose=scene.start)
eng = sl["sensors"].Rig(P, pt, scene, seed=0).snapshot(sim)
ref = sl["sensors"].Rig(P, pt, scene, seed=0).snapshot(PR._RefSim(sim, sl["reference"], scene))
be, br = np.asarray(eng["depth"]["bodies"]), np.asarray(ref["depth"]["bodies"])
names = {b.name for b in scene.bodies}
assert set(map(str, be.ravel())) & names == set(map(str, br.ravel())) & names, (
    sorted(set(map(str, be.ravel())) & names), sorted(set(map(str, br.ravel())) & names))
assert int((be == "leg3").sum()) == int((br == "leg3").sum())

# 3. random rays over H1's 20 mm step at 30 degrees: all within 1 cm of the analytic cast
sc = S.build("H1", P, pt, {"kind": "step", "height": 0.02, "top": "hardwood", "angle_deg": 30.0})
s1 = A.Sim(P, sc, pt, variant="point", pose=sc.start)
o = np.array([0.0, 0.0, 0.12]); n = 500
az = rng.uniform(-math.pi, math.pi, n); el = rng.uniform(-0.6, -0.02, n)
d = np.stack([np.cos(el) * np.cos(az), np.cos(el) * np.sin(az), np.sin(el)], 1)
d1, b1, _ = s1.cast_rays(np.repeat(o[None], n, 0), d, 12.0)
d2, b2, _ = sl["reference"].cast_rays(P, sc, s1.chassis(), np.repeat(o[None], n, 0), d, 12.0)
ok = np.isfinite(d1) & np.isfinite(d2)
assert ok.mean() > 0.95 and (np.abs(d1 - d2)[ok] < 0.01).all(), np.abs(d1 - d2)[ok].max()
assert (b1 == b2).mean() > 0.99
print("OK")
'''


@pytest.mark.skipif(not PY.exists(), reason="Drake's venv is not installed (R1I's setup.sh drake)")
def test_drake_ray_grid_through_pixel_centres():
    p = subprocess.run([str(PY), "-c", CHECK], cwd=EVAL, capture_output=True, text=True, timeout=600)
    assert p.returncode == 0 and p.stdout.strip().endswith("OK"), (p.stdout[-2000:] + p.stderr[-3000:])


SOFT_CHECK = r'''
import sys
sys.path[:0] = ["harness", "drake"]
import common as C, scenes as S, adapter_drake as A
P = C.params(); pt = C.nominal_point(P)
sc = S.build("H2", P, pt, {"kind": "shag", "sink_mm": 15.0})
body = sc.bodies[0]
only = S.Scene(name=sc.name, case=sc.case, floor=sc.floor, bodies=(body,), start=A._soft_start(sc, body),
               start_z=body.pos[2] + body.shapes[0].size[2] / 2, pairs=sc.pairs)
z_flat = A._rest_z(P, A._flat(P, pt), pt, "point")
sink = {}
for k in (700.0, 500.0, 400.0):
    d = A._soft_dissipation("point", k, 0.015, 0.7, P)
    z = A._rest_z(P, only, pt, "point", soft=(k, d))
    sink[k] = (only.start_z - z) + z_flat
print(sink)
# a point contact is linear (F = k d): the sink scales as 1 / k
assert sink[700.0] < sink[500.0] < sink[400.0], sink
assert abs(sink[500.0] / sink[700.0] / 1.4 - 1) < 0.10, sink
assert sink[400.0] < 0.017, sink
print("OK")
'''


@pytest.mark.skipif(not PY.exists(), reason="Drake's venv is not installed (R1I's setup.sh drake)")
def test_drake_soft_layer_linear_past_half_its_thickness():
    """3.337: under point contact the 20 mm shag was its own 20 mm box, and a
    box's depth is measured to its nearest face, so past 10 mm the normal
    flipped and the sink jumped towards the floor (H2-point.error.json: 19.76 mm
    for 15 mm). With the 2*th box the sink stays linear in 1 / k (old box:
    500 N/m 15.1 mm, 400 N/m 18.7 mm; new: 12.75 and 14.94 mm, 700 N/m 9.11 mm)."""
    p = subprocess.run([str(PY), "-c", SOFT_CHECK], cwd=EVAL, capture_output=True, text=True, timeout=600)
    assert p.returncode == 0 and p.stdout.strip().endswith("OK"), (p.stdout[-2000:] + p.stderr[-3000:])


TWIST_CHECK = r'''
import math, sys
import numpy as np
sys.path[:0] = ["harness", "drake"]
import common as C, scenes as S, adapter_drake as A
from pydrake.common.eigen_geometry import AngleAxis
from pydrake.math import RollPitchYaw, RotationMatrix
P = C.params(); pt = C.nominal_point(P)

def twist(scene, case, joint, axis_P, deg=90.0):
    """One chain joint turned `deg` about the piece's own axis (axis_P, in the
    parent body's frame), then one step: the bushing and the joint evaluate."""
    sc = S.build(scene, P, pt, case)
    sim = A.Sim(P, sc, pt, variant="point", pose=sc.start)
    j = sim.plant.GetJointByName(joint)
    u = j.frame_on_parent().GetFixedPoseInBodyFrame().rotation().inverse().multiply(np.asarray(axis_P, float))
    j.set_angles(sim.pc, RollPitchYaw(RotationMatrix(AngleAxis(math.radians(deg), u))).vector())
    sim.step(1)

twist("H6", {"kind": "cord"}, "cord_j1", [0, 0, 1])          # a cable segment's twist
twist("H5", {"kind": "towel"}, "towel_j1_3", [1, 0, 0])      # the towel's spine strip twisted
twist("H5", {"kind": "towel"}, "towel_j0_4", [0, 1, 0])      # a rib strip twisted
# the axes left on the pitch (they turn least, SETTINGS.md section 9): still singular
for args in (("H6", {"kind": "cord"}, "cord_j1", [1, 0, 0]),          # the cable's out-of-plane bend
             ("H5", {"kind": "towel"}, "towel_j0_4", [0, 0, 1])):     # a rib's in-plane swing
    try:
        twist(*args)
    except RuntimeError as e:
        assert "gimbal" in str(e), e
    else:
        raise AssertionError(f"{args[2]}: the axis on the pitch moved")
print("OK")
'''


@pytest.mark.skipif(not PY.exists(), reason="Drake's venv is not installed (R1I's setup.sh drake)")
def test_drake_chain_twist_past_90_degrees():
    """3.337.G: a cable's twist and a cloth strip's twist are not the pitch of
    their BallRpyJoint and RPY bushing, which lock at pitch +/-90 degrees.
    H6 point crashed there (H6-point.error.json: a cable twisted 90 degrees
    between two segments). On the old frames each of these three twists raised
    "LinearBushingRollPitchYaw ... gimbal-lock". The axes left on the pitch
    (a cable's out-of-plane bend, a tile's in-plane swing) still lock, pinned
    so a change that moves them shows."""
    p = subprocess.run([str(PY), "-c", TWIST_CHECK], cwd=EVAL, capture_output=True, text=True, timeout=600)
    assert p.returncode == 0 and p.stdout.strip().endswith("OK"), (p.stdout[-2000:] + p.stderr[-3000:])
