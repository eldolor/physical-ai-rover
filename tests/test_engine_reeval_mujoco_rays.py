# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.341.B-E1F: MuJoCo's adapter casts a cloth shell at its true surface:
mj_rayFlex casts faces at the mid-surface (only vertex spheres and edge
capsules carry the radius), so the hit is the nearer of its answer and the
first crossing of a face's plane offset by the radius; every geom is left
alone. Run in the engine's own venv
(R1I's setup.sh); skipped where MuJoCo is not installed.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

EVAL = Path(__file__).resolve().parents[1] / "evaluations" / "engine-reeval-3332"
_saved = sys.modules.pop("common", None)     # other evaluations ship a `common` too
sys.path.insert(0, str(EVAL / "harness"))
try:
    import common as _C          # noqa: E402
    PY = _C.engine_python("mujoco")
finally:
    sys.path.remove(str(EVAL / "harness"))
    sys.modules.pop("common", None)
    if _saved is not None:
        sys.modules["common"] = _saved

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
# oblique rays (11-23 degrees down, as the OAK-D sees it) onto the interior:
# the truth is the flat top, z = mid + r, where an edge capsule's side is lower
lo, hi = xs.min(axis=0), xs.max(axis=0)
top = float(xs[:, 2].mean()) + thick / 2
rng = np.random.default_rng(0)
n = 400
el = np.radians(rng.uniform(11, 23, n)); az = np.radians(rng.uniform(-10, 10, n))
dirs = np.stack([np.cos(el) * np.cos(az), np.cos(el) * np.sin(az), -np.sin(el)], 1)
o = np.array([lo[0] - 0.5, (lo[1] + hi[1]) / 2, 0.20])
dd, bb, _ = sim.cast_rays(np.repeat(o[None], n, 0), dirs, 5.0)
tt = (o[2] - top) / np.sin(el)
q = o + tt[:, None] * dirs
inside = ((q[:, 0] > lo[0] + 0.01) & (q[:, 0] < hi[0] - 0.01)
          & (q[:, 1] > lo[1] + 0.01) & (q[:, 1] < hi[1] - 0.01))
oblique = {"n": int(inside.sum()),
           "max_err": float(np.abs(dd - tt)[inside].max()) if inside.any() else float("inf"),
           "all_towel": bool(all(str(b) == "towel" for b in bb[inside]))}
out = {"thick": thick, "mid": float(cen[2]), "raw_face": raw, "oblique": oblique,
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
    ob = r["oblique"]                                               # E1's grazing angles
    assert ob["n"] > 200 and ob["all_towel"] and ob["max_err"] < 1e-4
