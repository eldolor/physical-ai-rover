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
