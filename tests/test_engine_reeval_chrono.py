# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.347: Chrono's R1 adapter (evaluations/engine-reeval-3332/chrono/adapter_chrono.py)
conforms to harness/ADAPTER.md on the engine's own environment (R1I's
`setup.sh chrono`, micromamba), and does what its SETTINGS.md says: the
native servo reaches its target inside its torque limit, rays come from
Chrono's own RayHit (floor, scene bodies, the CAD ghost), the pair friction
is params.json's, NSC refuses a compliant point (an engine limit), a free
body's mass properties are exact, and a run is identical across fresh
processes. Each probe runs in a subprocess of the engine's Python; the tests
are skipped where Chrono is not installed.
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
    PY = _C.engine_python("chrono")
finally:
    sys.path.remove(str(EVAL / "harness"))
    sys.modules.pop("common", None)
    if _saved is not None:
        sys.modules["common"] = _saved

HEAD = r"""
import json, sys, numpy as np
sys.path[:0] = [sys.argv[1] + "/harness", sys.argv[1] + "/chrono"]
import common as C, scenes as S, adapter_chrono as A
P = C.params(); pt = C.nominal_point(P)
"""

pytestmark = pytest.mark.skipif(not PY.exists(), reason="Chrono's environment (R1I's setup.sh chrono) is not installed here")


def probe(body: str, timeout=600):
    p = subprocess.run([str(PY), "-I", "-c", HEAD + body, str(EVAL)], capture_output=True,
                       text=True, timeout=timeout)
    assert p.returncode == 0, p.stderr[-3000:]
    return json.loads(p.stdout.strip().splitlines()[-1])


@pytest.mark.parametrize("variant", ["nsc", "smc"])
def test_check_adapter_is_empty_on_open_floor_and_a_hurdle(variant):
    r = probe(f"""
out = {{}}
for name, case in (("H0", {{"layout": "open"}}), ("H1", S.cases("H1", P)[0])):
    sc = S.build(name, P, pt, case)
    point = pt
    out[name] = C.check_adapter(A.Sim, P, sc, {variant!r}) if {variant!r} == "nsc" else []
print(json.dumps(out))
""")
    assert r == {"H0": [], "H1": []}


def test_smc_check_adapter_including_the_compliance_checks():
    """Amendments 8 and 10 run inside check_adapter for the compliant variant."""
    r = probe("""
sc = S.build("H0", P, pt, {"layout": "open"})
print(json.dumps(C.check_adapter(A.Sim, P, sc, "smc")))
""", timeout=1500)
    assert r == []


def test_the_servo_reaches_its_target_inside_its_torque_limit():
    r = probe("""
sc = S.build("H0", P, pt, {"layout": "open"})
sim = A.Sim(P, sc, pt, variant="nsc", pose=sc.start)
v = 0.2
sim.set_wheels(*C.wheel_speeds(P, v))
tq = 0.0
for _ in range(40):
    sim.step(int(0.05 / sim.dt))
    tq = max(tq, max(abs(w["torque"]) for w in sim.wheels().values()))
ch = sim.chassis()
w = sim.wheels()
print(json.dumps({"vx": ch["vx"], "tq": tq, "tmax": pt["tau_max"], "dt": sim.dt,
                  "speed": w["L0"]["speed"], "target": C.wheel_speeds(P, v)[0],
                  "free": w["L1"]["torque"], "z": ch["z"]}))
""")
    assert r["vx"] == pytest.approx(0.2, rel=0.1)
    assert r["speed"] == pytest.approx(r["target"], rel=0.05)
    assert r["tq"] <= r["tmax"] + 1e-9
    assert r["free"] == 0.0                       # an undriven wheel has no servo torque
    assert r["z"] == pytest.approx(0.0, abs=2e-4)  # parked on the floor's plane (the body origin)
    assert r["dt"] <= 1e-4


def test_the_step_is_inside_the_servos_chatter_margin():
    """h < (I + armature) / kv at the lightest driven wheel (SETTINGS.md section 3)."""
    r = probe("""
sc = S.build("H0", P, pt, {"layout": "open"})
out = []
for kv in (1.0, 10.0, 50.0):
    for drv in ("outer4", "all6"):
        p = dict(pt, kv=kv, driven=drv)
        sim = A.Sim(P, sc, p, variant="smc", pose=sc.start)
        mm = C.mass_model(P, p)
        margin = min((mm["wheels"][n]["inertia_spin"] + mm["wheels"][n]["armature"]) / kv
                     for n in C.driven_wheels(p))
        out.append((sim.dt, margin))
print(json.dumps(out))
""")
    for dt, margin in r:
        assert dt <= 0.5 * margin + 1e-15


def test_rays_are_chronos_own_raycast_floor_scene_and_ghost():
    r = probe("""
import numpy as np
sc = S.build("H1", P, pt, {"kind": "step", "height": 0.012, "top": "hardwood", "angle_deg": 0.0})
sim = A.Sim(P, sc, pt, variant="nsc", pose=sc.start)
down = np.array([[0.0, 0.0, -1.0]])
d, b, m = sim.cast_rays(np.array([[-1.0, 0.1, 0.5]]), down, 3.0)
# the step: a platform at x >= edge; a ray from above it hits the top
edge = [s for s in sc.bodies if s.name == "step"][0]
top = edge.pos[2] + edge.shapes[0].size[2] / 2
x_in = edge.pos[0]
d2, b2, m2 = sim.cast_rays(np.array([[x_in, 0.0, 0.5]]), down, 3.0)
# the Rover is transparent to the scene's cast and visible to include_self
o = np.array([[sc.start[0], sc.start[1], 0.5]])
d3, b3, _ = sim.cast_rays(o, down, 3.0)
d4, b4, m4 = sim.cast_rays(o, down, 3.0, include_self=True)
# a miss
d5, b5, m5 = sim.cast_rays(np.array([[0.0, 0.0, 0.5]]), np.array([[0.0, 0.0, 1.0]]), 3.0)
print(json.dumps({"floor": [float(d[0]), str(b[0]), str(m[0])], "top": [float(d2[0]), str(b2[0]), top],
                  "through": [float(d3[0]), str(b3[0])], "self": [float(d4[0]), str(b4[0]), str(m4[0])],
                  "miss": [float(d5[0]) if np.isfinite(d5[0]) else None, str(b5[0]), str(m5[0])]}))
""")
    assert r["floor"][0] == pytest.approx(0.5, abs=2e-3) and r["floor"][1] == "floor"
    assert r["top"][1] == "step" and r["top"][0] == pytest.approx(0.5 - r["top"][2], abs=2e-3)
    assert r["through"][1] == "floor" and r["through"][0] == pytest.approx(0.5, abs=2e-3)
    assert r["self"][1].startswith("rover/") and r["self"][2] == "rover" and r["self"][0] < 0.45
    assert r["miss"] == [None, "", ""]


def test_nsc_refuses_a_compliant_point_and_smc_takes_it():
    r = probe("""
sc = S.build("H0", P, pt, {"layout": "open"})
out = {}
try:
    A.Sim(P, sc, dict(pt, compliance="compliant_3mm"), variant="nsc", pose=sc.start)
    out["nsc"] = "accepted"
except ValueError as e:
    out["nsc"] = "ValueError"
out["compliant"] = [A.Sim.COMPLIANT, list(A.Sim.COMPLIANT_VARIANTS), sorted(A.Sim.NOT_COMPLIANT_WHY)]
try:
    A.Sim(P, sc, pt, variant="bogus", pose=sc.start)
    out["bogus"] = "accepted"
except ValueError:
    out["bogus"] = "ValueError"
print(json.dumps(out))
""")
    assert r["nsc"] == "ValueError" and r["bogus"] == "ValueError"
    assert r["compliant"] == [True, ["smc"], ["nsc"]]


def test_a_pair_friction_override_is_exactly_the_harness_value():
    """The board on a floor takes scenes.pair_friction (1.0 by P's board axis),
    not the lower of the two materials; a tyre takes the surface's own."""
    r = probe("""
sc = S.build("H3", P, pt, S.cases("H3", P)[0])
sim = A.Sim(P, sc, pt, variant="nsc", pose=sc.start)
sim.step(int(0.3 / sim.dt))
mus = {f"{a}|{b}": mu for (a, b), mu in sim._pairs._mu.items()}
want = S.pair_friction(sc, sc.body("board").material, sc.floor)
print(json.dumps({"mus": mus, "want": want, "floor": sc.floor.friction}))
""")
    board_floor = [mu for k, mu in r["mus"].items() if "board" in k and "floor" in k]
    assert board_floor and all(mu == pytest.approx(r["want"]) for mu in board_floor)
    tyre = [mu for k, mu in r["mus"].items() if "rover" in k and "floor" in k]
    assert tyre and all(mu == pytest.approx(r["floor"]) for mu in tyre)


def test_a_free_bodys_mass_and_inertia_are_the_solids():
    r = probe("""
import numpy as np
mass, com, I = A._compose_inertia(S.build("H4", P, pt, S.cases("H4", P)[-1]).body("ball"))
b = P["scenes"]["H4"]["ball"]
rr = b["diameter"] / 2
print(json.dumps({"mass": mass, "m_want": b["mass"], "com": list(com), "i": float(I[0, 0]),
                  "i_want": 0.4 * b["mass"] * rr * rr}))
""")
    assert r["mass"] == pytest.approx(r["m_want"]) and r["com"] == pytest.approx([0, 0, 0], abs=1e-12)
    assert r["i"] == pytest.approx(r["i_want"], rel=1e-9)


def test_the_hull_inertia_of_a_convex_shape_matches_a_box():
    """A convex hull of a box's eight corners has the box's volume, centre and inertia."""
    r = probe("""
import itertools, numpy as np
lx, ly, lz = 0.3, 0.2, 0.1
verts = tuple(itertools.product((-lx / 2, lx / 2), (-ly / 2, ly / 2), (-lz / 2, lz / 2)))
hull = A._shape_props(S.Shape("convex", vertices=verts))
box = A._shape_props(S.Shape("box", size=(lx, ly, lz)))
print(json.dumps({"v": [hull[0], box[0]], "c": list(hull[1]), "i": [np.diag(hull[2]).tolist(), np.diag(box[2]).tolist()]}))
""")
    assert r["v"][0] == pytest.approx(r["v"][1], rel=1e-9)
    assert r["c"] == pytest.approx([0, 0, 0], abs=1e-12)
    assert r["i"][0] == pytest.approx(r["i"][1], rel=1e-9)


def test_runs_are_identical_across_fresh_processes():
    body = """
sc = S.build("H1", P, pt, S.cases("H1", P)[0])
sim = A.Sim(P, sc, pt, variant="nsc", pose=C.seed_pose(0, *sc.start, P=P))
sim.set_wheels(*C.wheel_speeds(P, 0.2))
h = C.StateHasher(sim)
for _ in range(int(0.4 / sim.dt)):
    sim.step(1)
    h(sim)
sim.cast_rays(np.array([[0.5, 0.0, 0.3]]), np.array([[0.0, 0.0, -1.0]]), 2.0, True)   # a cast leaves the run alone
sim.step(50)
h.h.update(sim.state_bytes())
print(json.dumps(h.hexdigest()))
"""
    assert probe(body) == probe(body)
