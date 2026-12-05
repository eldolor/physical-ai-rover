# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.339.A: R1's shared sensor layer (evaluations/engine-reeval-3332/harness:
sensors.py, reference.py, faults.py, glare.py, battery.py).

Pure Python and numpy, no physics engine: the answer key's primitives
against hand-worked distances; the key against the harness's fake adapter's
own box caster (both exact on boxes); the D500 scan's per-point timing and
astern occlusion; the floor band through the robot server's own
`robot/oakd_depth.py`; E5's faults applying, seeded, bit-identical across
fresh processes; E1b's CAD-mesh mask; E7's model and E8's pack.
"""

from __future__ import annotations

import math
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
HARNESS = ROOT / "evaluations" / "engine-reeval-3332" / "harness"
_NAMES = ("common", "scenes", "fake_adapter", "reference", "faults", "sensors", "glare", "battery")
# Other evaluations ship a `common` too (test_engine_reeval_harness.py's pattern).
_SAVED = {n: sys.modules.pop(n, None) for n in _NAMES}
sys.path.insert(0, str(HARNESS))
try:
    import battery as B  # noqa: E402
    import common as C  # noqa: E402
    import fake_adapter as F  # noqa: E402
    import faults as FL  # noqa: E402
    import glare as G  # noqa: E402
    import reference as R  # noqa: E402
    import scenes as S  # noqa: E402
    import sensors as SN  # noqa: E402
finally:
    sys.path.remove(str(HARNESS))
    for _n, _m in _SAVED.items():
        if _m is None:
            sys.modules.pop(_n, None)
        else:
            sys.modules[_n] = _m
_OURS = {"common": C, "scenes": S, "fake_adapter": F, "reference": R, "faults": FL,
         "sensors": SN, "glare": G, "battery": B}


@pytest.fixture(autouse=True, scope="module")
def _harness_modules():
    saved = {n: sys.modules.get(n) for n in _NAMES}
    sys.modules.update(_OURS)
    yield
    for n, m in saved.items():
        if m is None:
            sys.modules.pop(n, None)
        else:
            sys.modules[n] = m


P = C.params()
PT = C.nominal_point(P)


def _scene(name, k=0):
    return S.build(name, P, PT, S.cases(name, P)[k])


def _fake(sc, **kw):
    return F.Sim(P, sc, PT, pose=C.seed_pose(0, *sc.start), **kw)


# -- the answer key's primitives -------------------------------------------------------

def test_primitives_hand_worked():
    o = np.array([[-1.0, 0.0, 0.0]])
    d = np.array([[1.0, 0.0, 0.0]])
    assert R.hit_box(o, d, (0.2, 0.4, 0.6))[0] == pytest.approx(0.9)
    assert R.hit_sphere(o, d, 0.25)[0] == pytest.approx(0.75)
    # a cylinder along z, hit on its side, and through a cap from above
    assert R.hit_cylinder(o, d, 0.1, 0.5)[0] == pytest.approx(0.9)
    assert R.hit_cylinder(np.array([[0.0, 0.0, 1.0]]), np.array([[0.0, 0.0, -1.0]]),
                          0.1, 0.5)[0] == pytest.approx(0.75)
    # a capsule's rounded end
    assert R.hit_capsule(np.array([[0.0, 0.0, 1.0]]), np.array([[0.0, 0.0, -1.0]]),
                         0.1, 0.5)[0] == pytest.approx(0.65)
    # a prism hull: the unit cube as a convex shape
    cube = tuple((x, y, z) for x in (-0.5, 0.5) for y in (-0.5, 0.5) for z in (-0.5, 0.5))
    assert R.hit_convex(o, d, cube)[0] == pytest.approx(0.5)
    # from inside a solid: no hit on it
    assert np.isinf(R.hit_box(np.zeros((1, 3)), d, (1, 1, 1))[0])
    assert np.isinf(R.hit_sphere(np.zeros((1, 3)), d, 0.5)[0])


def test_key_floor_patch_and_self():
    sc = S.build("H7", P, PT, {"kind": "spill"})
    ch = R.resting_chassis(sc)
    sp = P["scenes"]["H7"]["spill"]
    o = np.array([[sp["x0"] + 0.1, 0.3, 0.5], [sp["x0"] - 0.1, 0.3, 0.5]])
    dist, body, mat = R.cast_rays(P, sc, ch, o, [[0, 0, -1]] * 2, 5.0)
    assert list(body) == ["floor", "floor"] and list(mat) == ["spill", sc.floor.name]
    assert dist[0] == pytest.approx(0.5)
    # the Rover: transparent, unless include_self
    down = [[0.0, 0.0, 0.5]], [[0.0, 0.0, -1.0]]
    assert R.cast_rays(P, sc, ch, *down, 5.0)[1][0] == "floor"
    d2, b2, m2 = R.cast_rays(P, sc, ch, *down, 5.0, include_self=True)
    assert b2[0] == "rover/pt_head" and m2[0] == "rover"
    assert d2[0] == pytest.approx(0.5 - 0.23)


def test_key_agrees_with_the_fake_on_boxes():
    """scaled_house's walls are boxes, which the fake casts exactly too:
    two independent casters, every scan ray and depth pixel within 1 cm."""
    sc = S.build("H0", P, PT, {"layout": "walls"})
    rig = SN.Rig(P, PT, sc)
    a = rig.snapshot(_fake(sc))
    b = rig.snapshot(R.RefSim(P, sc, R.resting_chassis(sc)))
    cmp = SN.e1_compare(a, b)
    assert cmp["scan_share"] == 1.0 and cmp["depth_share"] == 1.0
    assert cmp["band_zone_share"] == 1.0 and cmp["presence_equal"]
    assert np.isfinite(a["scan"]["ranges"]).sum() > 200


# -- the scan --------------------------------------------------------------------------

def test_scan_astern_occluded_and_bearings():
    sc = S.build("H0", P, PT, {"layout": "walls"})
    rig = SN.Rig(P, PT, sc)
    snap = rig.snapshot(R.RefSim(P, sc, R.resting_chassis(sc)))
    s = snap["scan"]
    assert len(s["ranges"]) == P["sensors"]["scan"]["rays"] == 450
    lo, hi = P["sensors"]["scan"]["astern_occluded_deg"]
    deg = np.arange(450) * 0.8
    arc = (deg >= lo) & (deg <= hi)
    assert s["astern_occluded"] is True
    assert np.array_equal(s["occluded"], arc) and np.all(np.isinf(s["ranges"][arc]))
    # ray 0 is ahead, ray 112 (89.6 deg) to the left: compare with A1's 2-D key
    x, y, yaw = sc.start
    pos, _ = C.sensor_pose(P, R.resting_chassis(sc), "lidar")
    W = C.walls(P)
    ref2d = C.scan_reference(pos[0], pos[1], yaw, W["boxes"], 450, 12.0)
    ok = ~arc & np.isfinite(ref2d)
    assert np.allclose(s["ranges"][ok], ref2d[ok], atol=1e-6)


def test_scan_timing_per_point():
    sc = S.build("H0", P, PT, {"layout": "open"})
    sim = _fake(sc)
    rig = SN.Rig(P, PT, sc)
    sim.set_wheels(*C.wheel_speeds(P, 0.2))
    for _ in range(int(0.35 / sim.dt)):
        sim.step(1)
        rig.on_step(sim)
    scans = rig.hist["scan"]
    assert [s["k"] for s in scans] == [0, 1, 2]
    pps = 450 * P["sensors"]["scan"]["hz"]
    assert np.allclose(np.diff(scans[0]["point_t"]), 1.0 / pps)
    assert scans[1]["point_t"][0] == pytest.approx(rig.t0 + 450 / pps)
    assert scans[0]["t"] == pytest.approx(scans[0]["point_t"][-1])


def test_scan_points_cast_from_their_own_pose():
    """A moving body: each point is cast from where the body was at its own
    step, so the scan of a wall ahead is skewed (3.42)."""
    sc = S.build("H1", P, PT, {"kind": "step", "height": 0.20, "top": "hardwood",
                                "angle_deg": 0.0})
    sim = _fake(sc)
    rig = SN.Rig(P, PT, sc)
    sim.set_wheels(*C.wheel_speeds(P, 0.3))
    for _ in range(int(0.25 / sim.dt)):
        sim.step(1)
        rig.on_step(sim)
    first = rig.hist["scan"][0]
    # point 0 (ahead) was cast at t0; the same bearing in scan 1, 0.1 s on, nearer
    second = rig.hist["scan"][1]
    assert second["ranges"][0] < first["ranges"][0] - 0.02


# -- depth and the band ------------------------------------------------------------------

def test_band_is_the_robot_servers_code():
    import robot.oakd_depth as od
    assert SN.OD is od


def test_band_reads_a_box_ahead():
    sc = S.build("H3", P, PT, {"kind": "box"})
    rig = SN.Rig(P, PT, sc)
    snap = rig.snapshot(R.RefSim(P, sc, R.resting_chassis(sc)))
    zones = snap["band"]["zones"]
    mid = zones[len(zones) // 2]
    near_face = P["scenes"]["H3"]["box"]["x"] - P["rover"]["oakd"]["pos"][0]
    assert mid["status"] == "range" and mid["distance_cm"] == pytest.approx(100 * near_face, abs=3)
    assert "box" in snap["band_bodies"] and "box" in [o["name"] for o in snap["camera"]["objects"]]
    ob = next(o for o in snap["camera"]["objects"] if o["name"] == "box")
    assert ob["class"] == "box" and ob["floor_point"][0] == pytest.approx(0.5, abs=0.05)
    # the floor point is in the body frame: the same box seen from a turned,
    # displaced Rover reads the same body-frame point
    yaw = math.radians(40.0)
    ch = dict(R.resting_chassis(sc), x=1.0, y=-2.0, yaw=yaw, quat=C.rpy_to_quat(0, 0, yaw))
    moved = S.Scene(name="H3", case=sc.case, floor=sc.floor, start=(1.0, -2.0, yaw),
                    bodies=tuple(S.Body(name=b.name, kind="static", material=b.material,
                                        shapes=b.shapes, quat=C.rpy_to_quat(0, 0, yaw),
                                        pos=(1.0 + math.cos(yaw) * b.pos[0] - math.sin(yaw) * b.pos[1],
                                             -2.0 + math.sin(yaw) * b.pos[0] + math.cos(yaw) * b.pos[1],
                                             b.pos[2])) for b in sc.bodies))
    snap2 = SN.Rig(P, PT, moved).snapshot(R.RefSim(P, moved, ch))
    ob2 = next(o for o in snap2["camera"]["objects"] if o["name"] == "box")
    assert ob2["floor_point"] == pytest.approx(ob["floor_point"], abs=1e-6)


def test_a_thin_cable_is_in_no_depth_reading():
    """E1's fusion map: 'a 1 cm cable in no depth reading' -- the band's
    own floor tolerance hides it; the camera still sees it."""
    sc = S.build("H6", P, PT, {"kind": "cord"})
    snap = SN.Rig(P, PT, sc).snapshot(R.RefSim(P, sc, R.resting_chassis(sc)))
    assert "cord" not in snap["band_bodies"] and "cord" not in snap["scan"]["bodies"]
    assert "cord" in [o["name"] for o in snap["camera"]["objects"]]


def test_camera_does_not_see_through_the_rover():
    """At pan +90, tilt -30, a small box beside the rear wheel is hidden by
    the shell; one further out is seen."""
    base = S.build("H0", P, PT, {"layout": "open"})
    card = S.material(P, PT, "cardboard")
    near = S.Body(name="box_near", kind="static", material=card,
                  shapes=(S.Shape("box", (0.02, 0.02, 0.02)),), pos=(-0.05, 0.16, 0.01))
    far = S.Body(name="box_far", kind="static", material=card,
                 shapes=(S.Shape("box", (0.04, 0.04, 0.04)),), pos=(0.0, 0.45, 0.02))
    sc = S.Scene(name="H0", case={}, floor=base.floor, bodies=(near, far), start=(0.0, 0.0, 0.0))
    rig = SN.Rig(P, PT, sc)
    rig.set_pan_tilt(math.pi / 2, math.radians(-30))
    names = [o["name"] for o in rig.snapshot(R.RefSim(P, sc, R.resting_chassis(sc)))["camera"]["objects"]]
    assert names == ["box_far"]
    with pytest.raises(ValueError):
        rig.set_pan_tilt(math.radians(100), 0.0)


def test_small_helpers():
    assert SN._advance(0.10, 0.05, 0.12) == pytest.approx(0.15)
    assert SN._advance(0.10, 0.05, 0.31) == pytest.approx(0.35)        # skipped, not queued
    P2 = dict(P, sensors=dict(P["sensors"], scan=dict(P["sensors"]["scan"],
                                                       astern_occluded_deg=[350.0, 10.0])))
    occ = SN.Rig(P2, PT, _scene("H0")).occluded
    deg = np.arange(450) * 0.8
    assert np.array_equal(occ, (deg >= 350) | (deg <= 10))
    snap = {"scan": {"ranges": np.array([1.0, np.inf]), "occluded": np.array([False, False]),
                     "bodies": np.array(["a", ""], dtype=object)},
            "depth": {"image": np.array([[np.inf, np.inf]]), "bodies": np.array([["", ""]], dtype=object)},
            "band": {"zones": [{"status": "no_target", "distance_cm": None}] * 4},
            "band_bodies": [], "camera": {"objects": []}}
    short = dict(snap, band={"zones": snap["band"]["zones"][:2]})
    cmp = SN.e1_compare(snap, short)
    assert cmp["band_zone_share"] == 0.5
    miss = dict(snap, scan=dict(snap["scan"], ranges=np.array([np.inf, np.inf])))
    c2 = SN.e1_compare(miss, snap)
    assert c2["scan_share"] == 0.5 and c2["scan_share_returned"] == 0.0


# -- E5's faults ------------------------------------------------------------------------

def test_faults_validate_and_apply():
    with pytest.raises(ValueError):
        FL.Faults(P, {"scan": {"recall": True}})
    with pytest.raises(ValueError):
        FL.Faults(P, {"lidar": {}})
    sc = _scene("H3", 3)                   # the shoes: dark
    ref = R.RefSim(P, sc, R.resting_chassis(sc))
    f = FL.Faults(P, {"depth": {"dropout_dark": True}}, seed=1)
    rig0 = SN.Rig(P, PT, sc)
    depth, bodies, mats, floor = rig0._depth_cast(ref, ref.chassis(), 2)
    lost = f.drop_mask("depth", 0, mats, P["materials"])
    shoe = np.isin(bodies, ["shoe_l", "shoe_r"])
    rate = P["sensors"]["faults"]["dropout_dark"]
    assert abs(lost[shoe].mean() - rate) < 0.05 and not lost[~shoe].any()
    # the band blind on gloss: only the floor, scaled by its gloss
    g = FL.Faults(P, {"depth": {"band_blind_on_gloss": True}}, seed=1)
    lost = g.drop_mask("depth", 0, mats, P["materials"], floor=floor)
    gl = P["materials"][sc.floor.name]["gloss"] * P["sensors"]["faults"]["band_blind_on_gloss"]
    assert abs(lost[floor].mean() - gl) < 0.05 and not lost[~floor].any()
    # recall and false positives
    objs = [{"name": f"box{i}", "class": "box", "box": (0, 0, 1, 1), "floor_point": None}
            for i in range(400)]
    h = FL.Faults(P, {"camera": {"recall": True, "false_positive": True}}, seed=2)
    kept = h.detections(0, objs, ("box",), 640, 480)
    real = [o for o in kept if not o.get("false_positive")]
    assert abs(len(real) / 400 - P["sensors"]["faults"]["recall"]) < 0.06
    fps = sum(1 for k in range(400)
              for o in h.detections(k, [], ("box",), 640, 480) if o.get("false_positive"))
    assert abs(fps / 400 - P["sensors"]["faults"]["false_positive"]) < 0.04


def test_ages_follow_the_jetson():
    f = FL.Faults(P, {"scan": {"age": True}, "imu": {"age": "load"}, "camera": {"age": 100}},
                  seed=4)
    a = np.array([f.age("scan", k) for k in range(4000)])
    assert np.median(a) == pytest.approx(0.061, rel=0.05)
    assert np.quantile(a, 0.9) == pytest.approx(0.110, rel=0.07)
    med, p90 = f._age_params["imu"]
    assert 0.067 <= med <= 0.083 and 0.124 <= p90 <= 0.141
    assert f.age("camera", 7) == pytest.approx(0.1) and f.age("depth", 0) == 0.0


def test_read_applies_ages_and_near_blind():
    sc = S.build("H0", P, PT, {"layout": "walls"})
    sim = _fake(sc)
    f = FL.Faults(P, {"scan": {"age": 150}, "depth": {"near_blind": True}}, seed=0)
    rig = SN.Rig(P, PT, sc, faults=f)
    for _ in range(int(0.6 / sim.dt)):
        sim.step(1)
        rig.on_step(sim)
    r = rig.read()
    assert r["scan"]["age"] >= 0.15 and r["imu"]["age"] < 0.06
    # the wedge: the robot code's blind pixels read no return
    blind = rig.geometry(True)._blind
    assert blind.any() and np.all(np.isinf(r["depth"]["image"][blind]))


_REPRO = r"""
import sys, hashlib, numpy as np
sys.path[:0] = [sys.argv[1]]
import common as C, scenes as S, sensors as SN, faults as FL, battery as B, fake_adapter as F
P = C.params(); pt = C.nominal_point(P)
sc = S.build("H3", P, pt, {"kind": "shoes"})
sim = F.Sim(P, sc, pt, pose=C.seed_pose(3, *sc.start, P=P))
spec = {"scan": {"dropout_dark": True, "dropout_glossy": True, "age": True},
        "depth": {"dropout_dark": True, "band_blind_on_gloss": True, "near_blind": True, "age": "load"},
        "camera": {"recall": True, "false_positive": True, "age": True},
        "imu": {"age": True}, "wheels": {"age": True}}
rig = SN.Rig(P, pt, sc, faults=FL.Faults(P, spec, seed=3), seed=3)
pack = B.Pack(P, seed=3, dip=True)
h = hashlib.sha256()
sim.set_wheels(*C.wheel_speeds(P, 0.2))
for i in range(250):
    sim.step(1); rig.on_step(sim); pack.on_step(sim)
    if i % 25 == 24:
        r = rig.read()
        h.update(repr(pack.v).encode())
        for k in ("scan", "depth", "camera", "imu", "wheels"):
            if r[k] is not None:
                h.update(repr(sorted((kk, repr(vv.tolist() if hasattr(vv, "tolist") else vv))
                                     for kk, vv in r[k].items())).encode())
print(h.hexdigest())
"""


def test_seeded_faults_bit_identical_in_fresh_processes():
    outs = {subprocess.run([sys.executable, "-c", _REPRO, str(HARNESS)], capture_output=True,
                           text=True, check=True, cwd=ROOT).stdout.strip() for _ in range(3)}
    assert len(outs) == 1 and len(next(iter(outs))) == 64


# -- E1b ------------------------------------------------------------------------------

def test_cad_mask_and_rear_area():
    m90 = R.chassis_mask(P, math.pi / 2, math.radians(-30), 160.0, 160, 120)
    m0 = R.chassis_mask(P, 0.0, math.radians(90), 66.0, 160, 120)
    assert 0.05 < m90.mean() < 0.6
    assert m0.mean() == 0.0              # looking straight up, nothing of the Rover
    # the camera's own housing is not in the mask: looking ahead, level
    assert R.chassis_mask(P, 0.0, 0.0, 66.0, 64, 48)[:24].sum() == 0
    a = R.rear_floor_area(P, math.pi / 2, math.radians(-30), 160.0, m90)
    assert a > 0.05
    # the CAD's six wheel bottoms on the body frame's floor plane
    tris = R.cad_triangles(P)
    assert tris[..., 2].min() == pytest.approx(0.0, abs=1e-3)


def test_engine_mask_from_cast_rays():
    sc = S.build("H0", P, PT, {"layout": "open"})
    ref = R.RefSim(P, sc, R.resting_chassis(sc))
    m = SN.chassis_mask(ref, P, math.pi / 2, math.radians(-30), 160.0, 160, 120)
    k = R.chassis_mask(P, math.pi / 2, math.radians(-30), 160.0, 160, 120)
    # the collision boxes (rover.collision) against the CAD meshes, measured
    # 2026-12-05: 0.899 here, 0.21 at a 66-degree field (the shells and deck
    # boxes hide more than the meshes do): an engine casting against the
    # boxes alone cannot meet E1b's 0.95
    assert R.iou(m, k) == pytest.approx(0.899, abs=0.02)
    m66 = SN.chassis_mask(ref, P, math.pi / 2, math.radians(-30), 66.0, 160, 120)
    k66 = R.chassis_mask(P, math.pi / 2, math.radians(-30), 66.0, 160, 120)
    assert R.iou(m66, k66) < 0.5
    out = SN.e1b(ref, P, pans=(90.0,), tilts=(-30.0,), width=80, height=60)
    assert len(out["rows"]) == 3 and "rear_floor_m2" in out["rows"][0]


# -- E7 ---------------------------------------------------------------------------------

def test_glare_bands_shape_and_ring():
    sc = S.build("G", P, PT, S.cases("G", P)[0])
    ch = R.resting_chassis(sc)
    out = G.bands(R.RefSim(P, sc, ch), P, sc, ch, 0.0)
    assert len(out["bands"]) == 10 and all(0.0 <= b <= 1.0 for b in out["bands"])
    assert out["ring"] in (0, 30) and out["ring_of"] == 30


def test_glare_mirror_of_a_bright_window():
    """A polished floor before a bright emissive wall: where the mirror
    image outshines the floor's texture, no return (the model's rule 3)."""
    base = S.build("G", P, PT, S.cases("G", P)[0])
    win = S.material(P, PT, "window")
    wall = S.Body(name="window_ahead", kind="static", material=win,
                  shapes=(S.Shape("box", (0.05, 3.0, 2.0)),), pos=(1.6, 1.75, 1.0))
    lights = (S.Light((1.6, 1.75, 1.0), 4.0),)
    sc = S.Scene(name="G", case=base.case, floor=base.floor, bodies=(wall,),
                 start=base.start, lights=lights)
    ch = R.resting_chassis(sc)
    _, outcome, _ = G.depth_with_glare(R.RefSim(P, sc, ch), P, sc, ch, 0.0)
    assert (outcome == 2).any()
    matte = S.Scene(name="G", case=base.case, floor=S.material(P, PT, "hardwood"),
                    bodies=(wall,), start=base.start, lights=lights)
    _, out2, _ = G.depth_with_glare(R.RefSim(P, matte, ch), P, matte, ch, 0.0)
    assert (out2 == 2).sum() < (outcome == 2).sum()


def test_ring_through_the_drop_guard():
    """An all-floor drop block passes the robot's ring; an empty one does not."""
    sc = S.build("H0", P, PT, {"layout": "open"})
    snap = SN.Rig(P, PT, sc).snapshot(R.RefSim(P, sc, R.resting_chassis(sc)))
    assert G.ring_seen(P, snap["drop"]) is True
    blank = dict(snap["drop"], zones=[{"status": "unusable", "distance_cm": None}
                                      for _ in snap["drop"]["zones"]])
    assert G.ring_seen(P, blank) is False


# -- E8 ---------------------------------------------------------------------------------

def test_pack_dip_and_load():
    sc = S.build("H0", P, PT, {"layout": "open"})

    def run(dip):
        sim = _fake(sc)
        pack = B.Pack(P, seed=5, dip=dip)
        sim.set_wheels(*C.wheel_speeds(P, 0.2))
        for _ in range(500):
            sim.step(1)
            pack.on_step(sim)
        return pack
    a, b = run(True), run(True)
    assert [x[1] for x in a.trace] == [x[1] for x in b.trace]          # (c) bit-repeatable
    lo, hi = P["sensors"]["battery"]["dip_v"]
    assert lo <= a.dip["v"] <= hi
    flat = run({"v": 1.0, "ms": 100})
    none = run(None)
    s = flat.summary(0.5)
    # the dip lasts its 100 ms past the start transient, 1.0 V deep
    diff = np.array([x[1] for x in none.trace]) - np.array([x[1] for x in flat.trace])
    t = np.array([x[0] for x in flat.trace])
    assert np.allclose(diff[(t > 0.002) & (t < 0.099)], 1.0)
    assert np.allclose(diff[t > 0.102], 0.0)
    assert s["v_rest"] < s["v0"]           # the board's own draw at rest


# -- E5: every fault applies (the orchestrator's backstop, 2026-12-05) --------------

def _fault_scene():
    """A scene where every E5 fault can act: a polished (glossy) floor, a
    dark shoe-class box in the lidar's plane and in the camera's reach, and
    a glossy pane beside it in the scan plane."""
    mat = lambda n: S.material(P, PT, n)  # noqa: E731
    shoe = S.Body(name="shoe_tall", kind="static", material=mat("shoe"),
                  shapes=(S.Shape("box", (0.10, 0.30, 0.30)),), pos=(0.6, 0.0, 0.15))
    pane = S.Body(name="window_pane", kind="static", material=mat("window"),
                  shapes=(S.Shape("box", (0.05, 0.6, 0.5)),), pos=(0.0, 0.8, 0.25))
    return S.Scene(name="E5", case={}, floor=mat("polished_hardwood"), bodies=(shoe, pane),
                   start=(0.0, 0.0, 0.0))


def _reads(sc, spec, n=300, every=37):
    sim = _fake(sc)
    rig = SN.Rig(P, PT, sc, faults=None if spec is None else FL.Faults(P, spec, seed=1), seed=1)
    out = []
    for i in range(n):
        sim.step(1)
        rig.on_step(sim)
        if i % every == every - 1:        # reads off the frames' grid
            out.append(rig.read())
    return out


def _content(reads, sensor):
    keep = []
    for r in reads:
        v = r[sensor]
        if v is None:
            keep.append(None)
            continue
        keep.append(repr(sorted((k, repr(x.tolist() if hasattr(x, "tolist") else x))
                                for k, x in v.items() if k not in ("age", "age_drawn"))))
    return keep


@pytest.mark.parametrize("sensor,fault", [(s, f) for s, fs in FL.FAULTS.items() for f in fs])
def test_every_fault_applies(sensor, fault):
    sc = _fault_scene()
    base = _reads(sc, None)
    got = _reads(sc, {sensor: {fault: True}})
    if fault == "age":
        # the reading handed to a decision is older (its own age, not only its content)
        assert any(g[sensor] is not None and b[sensor] is not None and g[sensor]["age"] > b[sensor]["age"]
                   for g, b in zip(got, base))
    else:
        assert _content(got, sensor) != _content(base, sensor)
