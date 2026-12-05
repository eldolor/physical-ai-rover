# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.341.B-E1F: MuJoCo's adapter moves a ray's hit on a cloth FACE to the
cloth's radius surface (mj_rayFlex casts faces at the mid-surface; vertex and
edge hits, and every geom, are left alone). Run in the engine's own venv
(R1I's setup.sh); skipped where MuJoCo is not installed.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

EVAL = Path(__file__).resolve().parents[1] / "evaluations" / "engine-reeval-3332"
sys.path.insert(0, str(EVAL / "harness"))
try:
    import common as _C          # noqa: E402
    PY = _C.engine_python("mujoco")
finally:
    sys.path.remove(str(EVAL / "harness"))
    sys.modules.pop("common", None)

PROBE = r"""
import json, sys, numpy as np
sys.path[:0] = [sys.argv[1] + "/harness", sys.argv[1] + "/mujoco"]
import common as C, scenes as S, adapter_mujoco as A
P = C.params(); pt = C.nominal_point(P)
sc = S.build("H5", P, pt, {"kind": "towel"})
sim = A.Sim(P, sc, pt, pose=sc.start)
f = sim.flex_ids["towel"]
m, d = sim.m, sim.d
thick = 2 * float(m.flex_radius[f])
a0 = m.flex_vertadr[f]
xs = d.flexvert_xpos[a0:a0 + m.flex_vertnum[f]].copy()
# a face centroid of the flat towel (its first element) and a vertex
e = m.flex_elem[m.flex_elemdataadr[f]:m.flex_elemdataadr[f] + 3]
cen = xs[e].mean(axis=0)
down = np.array([[0.0, 0.0, -1.0]])
def z(x, y):
    o = np.array([[x, y, 0.12]])
    dd, bb, _ = sim.cast_rays(o, down, 1.0)
    return 0.12 - float(dd[0]), str(bb[0])
raw = 0.12 - mujoco_t if (mujoco_t := __import__("mujoco").mj_rayFlex(
    m, d, 0, 1, 1, 1, 0, f, np.array([cen[0], cen[1], 0.12]), down[0], None, None)) >= 0 else None
out = {"thick": thick, "mid": float(cen[2]), "raw_face": raw,
       "face": z(cen[0], cen[1]), "vertex": z(xs[e[0]][0], xs[e[0]][1]),
       "floor": z(sc.start[0] - 0.3, sc.start[1])}
print(json.dumps(out))
"""


@pytest.mark.skipif(not PY.exists(), reason="MuJoCo's venv (R1I's setup.sh) is not installed here")
def test_cloth_face_hits_are_on_the_radius_surface():
    p = subprocess.run([str(PY), "-c", PROBE, str(EVAL)], capture_output=True, text=True,
                       timeout=600, env={"MUJOCO_GL": "egl", "PATH": "/usr/bin:/bin"})
    assert p.returncode == 0, p.stderr[-2000:]
    r = json.loads(p.stdout.strip().splitlines()[-1])
    t, mid = r["thick"], r["mid"]
    assert r["raw_face"] == pytest.approx(mid, abs=1e-6)            # the engine's own answer: mid-surface
    assert r["face"][1] == "towel" and r["face"][0] == pytest.approx(mid + t / 2, abs=1e-6)
    assert r["face"][0] == pytest.approx(t, abs=1e-6)                # the flat towel's top, z = t
    assert r["vertex"][1] == "towel" and r["vertex"][0] == pytest.approx(mid + t / 2, abs=1e-6)
    assert r["floor"][1] == "floor" and r["floor"][0] == pytest.approx(0.0, abs=1e-9)
