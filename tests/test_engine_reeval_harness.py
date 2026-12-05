# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.338.A: R1's frozen engine interface (evaluations/engine-reeval-3332/harness).

Pins what the engine builders and the sensor layer conform to: params.json's
keys, units and 3.332's frozen values; the CAD Rover's mass model; the grid
over P; the engine-neutral scenes H0-H11 and G; the record schema; and the
adapter contract, through a pure-Python fake adapter that must pass
common.check_adapter on every scene. No physics engine is needed.
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np
import pytest

HARNESS = Path(__file__).resolve().parents[1] / "evaluations" / "engine-reeval-3332" / "harness"
_NAMES = ("common", "scenes", "fake_adapter")
# Other evaluations ship a `common` too: import the harness's modules, then
# give sys.path and sys.modules back, and put ours in place only while this
# module's tests run (check_adapter imports `scenes` lazily).
_SAVED = {n: sys.modules.pop(n, None) for n in _NAMES}
sys.path.insert(0, str(HARNESS))
try:
    import common as C  # noqa: E402
    import fake_adapter as F  # noqa: E402
    import scenes as S  # noqa: E402
finally:
    sys.path.remove(str(HARNESS))
    for _n, _m in _SAVED.items():
        if _m is None:
            sys.modules.pop(_n, None)
        else:
            sys.modules[_n] = _m
_OURS = {"common": C, "scenes": S, "fake_adapter": F}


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
ALL_CASES = [(n, c) for n in S.SCENES for c in S.cases(n, P)]


def _id(nc):
    n, c = nc
    return n + ":" + ",".join(f"{k}={v}" for k, v in c.items())


# -- params.json ----------------------------------------------------------------

def test_params_top_level_keys_are_frozen():
    assert set(k for k in P if not k.startswith("_")) == {
        "gravity", "rover", "P", "compliance_check", "grid", "runs", "blowup", "materials", "pairs", "scenes",
        "sensors", "render"}


def test_every_placeholder_path_exists():
    for dotted in C.placeholders(P):
        C.lookup(P, dotted)          # raises KeyError on a stale path


def test_p_axes_have_values_and_units_and_match_3332():
    """3.332's P table, frozen 2026-12-04."""
    ax = P["P"]
    assert set(k for k in ax if not k.startswith("_")) == set(C.P_AXES)
    for a in C.P_AXES:
        assert ax[a]["values"] and "unit" in ax[a], a
    assert ax["mass"]["values"] == [3.9, 4.4]                       # its two ends
    assert ax["com_x"]["values"] == [-0.02, 0.0, 0.02]
    assert ax["driven"]["values"] == ["outer4", "all6"]
    assert ax["kv"]["values"] == [1.0, 10.0, 50.0]
    assert ax["tau_max"]["values"] == [0.5, 1.0, 2.0]
    assert ax["floor_friction"]["range"] == [0.3, 1.0] and ax["floor_friction"]["judged"] == 0.7
    assert ax["carpet_friction"]["range"] == [1.0, 1.5]
    assert ax["board_mass"]["range"] == [1.5, 3.0]
    assert ax["board_friction"]["range"] == [0.6, 1.5]
    # amendment 1 (the orchestrator, 12-05): three values, each a static deflection
    assert ax["compliance"]["values"] == ["rigid", "compliant_1.5mm", "compliant_3mm"]
    assert ax["compliance"]["static_deflection"] == {"rigid": 0.0, "compliant_1.5mm": 0.0015,
                                                     "compliant_3mm": 0.003}
    for a in ("floor_friction", "carpet_friction", "board_mass", "board_friction"):
        lo, hi = ax[a]["range"]
        assert all(lo <= v <= hi for v in ax[a]["values"]), a


def test_rover_geometry_is_the_cads():
    """3.332 F4's departure: the CAD Rover's numbers."""
    R = P["rover"]
    w = R["wheel"]
    assert w["radius"] == 0.040 and w["axle_x"] == [0.0855, 0.0, -0.0855]
    assert abs(w["track"] - 0.1745) < 0.0005
    parts = {p["name"]: p for p in R["collision"]}
    assert parts["belly"]["min"][2] == 0.0234                       # under the centre
    assert parts["nose"]["min"][2] == 0.0376 and parts["tail"]["min"][2] == 0.0376
    assert parts["deck"]["max"][2] == 0.120                         # the deck top
    assert R["top_plate"] in parts
    assert R["lidar"]["pos"] == [0.0398, 0.0, 0.120]
    assert R["oakd"]["pos"][0] == 0.0653 and R["oakd"]["pos"][2] == 0.102
    for rel in (R["urdf"], R["meshes"], P["scenes"]["H0"]["walls_file"]):
        assert C.repo_path(rel).exists(), rel


def test_material_friction_refs_name_p_axes():
    for name, m in P["materials"].items():
        if name.startswith("_"):
            continue
        assert {"friction", "gloss", "dark", "texture", "rgba"} <= set(m), name
        f = m["friction"]
        assert (isinstance(f, (int, float)) or f[2:] in C.P_AXES), name
    for k, v in P["pairs"].items():
        if not k.startswith("_"):
            a, b = k.split("|")
            assert a < b and a in P["materials"] and b in P["materials"], k
            assert isinstance(v, (int, float)) or v[2:] in C.P_AXES


def test_resolve_reads_the_point():
    assert C.resolve("P:floor_friction", {"floor_friction": 0.3}) == 0.3
    assert C.resolve(0.4, None) == 0.4
    with pytest.raises(KeyError):
        C.resolve("P:kv", {})


# -- P's grid and the mass model -----------------------------------------------------

def test_grid_is_within_3332s_cap():
    pts = C.grid(P, ("mass", "com_x", "driven", "kv", "tau_max", "compliance"))
    # amendment 3: mass 2 x com_x 3 x driven 2 x kv 3 x tau_max 3 x compliance 3, the cap exactly
    assert len(pts) == 2 * 3 * 2 * 3 * 3 * 3 == P["grid"]["max_points"]
    assert len({C.point_id(p) for p in pts}) == len(pts)
    assert C.static_deflection(P, dict(PT, compliance="compliant_3mm")) == 0.003
    rigid = C.grid(P, ("kv", "compliance"), compliant=False)
    assert {p["compliance"] for p in rigid} == {"rigid"} and len(rigid) == 3
    forced = C.grid(P, ("kv",), fixed={"compliance": "compliant_3mm"}, compliant=False)
    assert {p["compliance"] for p in forced} == {"rigid"}
    with pytest.raises(ValueError):
        C.grid(P, ("mass", "com_x", "driven", "kv", "tau_max", "compliance", "floor_friction"))


def test_nominal_point_is_the_cads_end():
    assert PT == {"mass": 3.9, "com_x": 0.0, "driven": "outer4", "kv": 10.0, "tau_max": 1.0,
                  "floor_friction": 0.7, "carpet_friction": 1.25, "board_mass": 1.8,
                  "board_friction": 1.0, "compliance": "rigid"}


@pytest.mark.parametrize("mass,com_x", [(3.9, -0.02), (4.4, 0.0), (4.4, 0.02)])
def test_mass_model_puts_the_whole_where_p_says(mass, com_x):
    pt = dict(PT, mass=mass, com_x=com_x)
    m = C.mass_model(P, pt)
    ch, wh = m["chassis"], m["wheels"]
    total = ch["mass"] + sum(w["mass"] for w in wh.values())
    assert abs(total - mass) < 1e-9
    pos = C.wheel_positions(P)
    cx = (ch["mass"] * ch["com"][0] + sum(wh[n]["mass"] * pos[n][0] for n in wh)) / total
    cz = (ch["mass"] * ch["com"][2] + sum(wh[n]["mass"] * pos[n][2] for n in wh)) / total
    assert abs(cx - com_x) < 1e-9
    assert abs(cz - P["rover"]["chassis"]["com_z"]) < 1e-9
    assert all(i > 0 for i in ch["inertia"])


def test_driven_wheels():
    assert C.driven_wheels({"driven": "outer4"}) == ("L0", "L2", "R0", "R2")
    assert C.driven_wheels({"driven": "all6"}) == C.WHEELS


def test_seed_pose_jitter_is_a1s():
    assert C.seed_pose(0, 1.0, 2.0, 0.5) == (1.0, 2.0, 0.5)
    for s in range(1, 30):
        x, y, yaw = C.seed_pose(s, P=P)
        assert abs(x) <= 0.01 and abs(y) <= 0.01 and abs(yaw) <= math.radians(2.0)
    assert C.seed_pose(3) == C.seed_pose(3)


def test_wheel_speeds_skid_steer():
    wl, wr = C.wheel_speeds(P, 0.2)
    assert wl == wr == pytest.approx(5.0)
    wl, wr = C.wheel_speeds(P, 0.0, 1.0)
    assert wl == -wr and wr > 0


# -- the sensor mounts ----------------------------------------------------------------

AT_REST = {"x": 0.0, "y": 0.0, "z": 0.0, "quat": (1.0, 0.0, 0.0, 0.0)}


def test_pt_camera_mount_agrees_with_robot_yaml():
    """config/robot.yaml: hazard_camera_ahead_m 0.039, hazard_camera_height_m 0.210."""
    pos, rot = C.sensor_pose(P, AT_REST, "pt_camera")
    assert pos == pytest.approx([0.039, 0.0, 0.211], abs=0.001)
    assert rot[:, 0] == pytest.approx([1, 0, 0])
    pos, rot = C.sensor_pose(P, AT_REST, "pt_camera", pan=math.pi / 2)
    assert rot[:, 0] == pytest.approx([0, 1, 0], abs=1e-12)        # pan +90 looks left
    _, rot = C.sensor_pose(P, AT_REST, "pt_camera", tilt=math.radians(30))
    assert rot[2, 0] > 0                                            # tilt up looks up


def test_sensor_pose_follows_the_chassis():
    q = C.rpy_to_quat(0.0, 0.0, math.pi / 2)
    pos, rot = C.sensor_pose(P, {"x": 1.0, "y": 2.0, "z": 0.0, "quat": q}, "lidar")
    assert pos == pytest.approx([1.0, 2.0398, 0.120])
    assert rot[:, 0] == pytest.approx([0, 1, 0], abs=1e-12)


def test_quaternion_round_trip():
    for rpy in ((0.1, -0.2, 0.3), (0.0, 0.5, -2.0)):
        assert C.quat_to_rpy(C.rpy_to_quat(*rpy)) == pytest.approx(rpy)


# -- the scenes ------------------------------------------------------------------

def test_every_3332_scene_is_built():
    assert S.SCENES == ("H0", "H1", "H2", "H3", "H4", "H5", "H6", "H7", "H8", "H9", "H10",
                        "H11", "G")


@pytest.mark.parametrize("nc", ALL_CASES, ids=_id)
def test_scene_is_well_formed(nc):
    name, case = nc
    sc = S.build(name, P, PT, case)
    assert sc.name == name and sc.case == case
    assert sc.edge_scene == (name in ("H1", "H3", "H8"))
    assert len(sc.start) == 3 and sc.start_z >= 0
    for b in sc.bodies:
        assert b.kind in S.KINDS, b.name
        assert b.feature_m > 0, b.name
        for sh in b.shapes:
            assert sh.kind in S.SHAPES and len(sh.quat) == 4
            if sh.kind == "convex":
                assert len(sh.vertices) >= 4
            else:
                assert all(v > 0 for v in sh.size), (b.name, sh)
        if b.kind in ("free", "cloth", "cable"):
            assert b.mass > 0, b.name
        if b.kind == "kinematic":
            S.kinematic_pose(b, 0.0)
        if b.kind == "soft":
            assert b.soft["sink_mm"] > 0
        if b.kind == "cable":
            assert len(b.deform["path"]) >= 2 and b.deform["diameter"] > 0
        assert 0 <= b.material.friction <= 2.0


def test_scene_frictions_follow_the_point():
    lo = dict(PT, floor_friction=0.3, carpet_friction=1.5, board_friction=0.6, board_mass=3.0)
    assert S.build("H0", P, lo, {"layout": "open"}).floor.friction == 0.3
    sc = S.build("H3", P, lo, {"kind": "board", "floor": "carpet", "tilt": "level"})
    assert sc.floor.friction == 1.5
    assert sc.body("board").mass == 3.0
    assert S.pair_friction(sc, sc.body("board").material, sc.floor) == 0.6
    sp = S.build("H7", P, lo, {"kind": "spill"})
    assert sp.patches[0].material.friction == 0.1


def test_h1_step_edge_meets_the_path_at_edge_x():
    for ang in (0.0, 30.0):
        sc = S.build("H1", P, PT, {"kind": "step", "height": 0.012, "top": "hardwood", "angle_deg": ang})
        b = sc.body("step")
        R = C.quat_to_mat(b.quat)
        near_edge_mid = np.array(b.pos) + R @ np.array([-b.shapes[0].size[0] / 2, 0, 0])
        a = math.radians(ang)
        # the near edge's line passes through (edge_x, 0)
        d = np.array([P["scenes"]["H1"]["edge_x"], 0.0]) - near_edge_mid[:2]
        assert abs(d @ np.array([math.cos(a), math.sin(a)])) < 1e-9
        assert b.shapes[0].size[2] == 0.012


def test_h1_slot_is_its_width_wide():
    for ang in (0.0, 30.0):
        sc = S.build("H1", P, PT, {"kind": "slot", "angle_deg": ang})
        a = math.radians(ang)
        u = np.array([math.cos(a), math.sin(a)])
        near, far = sc.body("slab_near"), sc.body("slab_far")
        lx = near.shapes[0].size[0]
        gap = (np.array(far.pos[:2]) - np.array(near.pos[:2])) @ u - lx
        assert gap == pytest.approx(P["scenes"]["H1"]["slot"]["width"])
        assert sc.start_z == P["scenes"]["H1"]["slot"]["depth"]


def test_h3_overhang_board_rests_on_its_far_end():
    sc = S.build("H3", P, PT, {"kind": "board", "floor": "hardwood", "tilt": "overhang"})
    b = sc.body("board")
    R = C.quat_to_mat(b.quat)
    half = P["scenes"]["H3"]["board"]["deck_length"] / 2
    far = np.array(b.pos) + R @ np.array([half, 0, 0])
    near_top = np.array(b.pos) + R @ np.array([-half, 0, P["scenes"]["H3"]["board"]["deck_thickness"]])
    assert far[2] == pytest.approx(0.0, abs=1e-6)
    rocker = np.array(b.pos) + (R @ np.asarray(S.board_vertices(P)).T).T
    assert rocker[:, 2].min() == pytest.approx(0.0, abs=1e-6)       # on its arc, not through it
    assert near_top[2] > 0.05                                       # the near edge is raised
    lvl = S.build("H3", P, PT, {"kind": "board", "floor": "hardwood", "tilt": "level"}).body("board")
    v = np.array(lvl.pos) + np.asarray(S.board_vertices(P))
    assert v[:, 2].min() == pytest.approx(0.0, abs=1e-9)


def test_h8_legs_heading_passes_through_the_gap():
    sc = S.build("H8", P, PT, {"kind": "legs"})
    x, y, yaw = sc.start
    g = P["scenes"]["H8"]["legs"]
    assert yaw == pytest.approx(math.radians(g["approach_off_deg"]))
    # the line from the start along yaw passes through (gap_x, 0)
    t = (g["gap_x"] - x) / math.cos(yaw)
    assert y + t * math.sin(yaw) == pytest.approx(0.0, abs=1e-9)


def test_h10_motions():
    pet = S.build("H10", P, PT, {"kind": "pet"}).body("pet")
    p = P["scenes"]["H10"]["pet"]
    pos0, _, v0, _ = S.kinematic_pose(pet, 0.0)
    pos1, _, v1, _ = S.kinematic_pose(pet, p["t0"] + 1.0)
    assert v0 == (0.0, 0.0, 0.0) and v1[1] == p["speed"]
    assert pos1[1] - pos0[1] == pytest.approx(p["speed"])
    door = S.build("H10", P, PT, {"kind": "door"}).body("door")
    d = P["scenes"]["H10"]["door"]
    shut, q, _, w = S.kinematic_pose(door, 100.0)
    assert w == (0.0, 0.0, 0.0)
    hx, hy = d["hinge"]
    # shut, the leaf lies along +y from the hinge, across the Rover's path at x = hinge x
    assert shut[0] == pytest.approx(hx) and shut[1] == pytest.approx(hy + d["width"] / 2)


def test_h11_is_seeded_and_clear():
    for seed in range(5):
        sc = S.build("H11", P, PT, seed=seed)
        sx, sy, _ = sc.start
        for body in sc.bodies:
            if not body.name.startswith("wall"):
                bx, by = (np.mean(np.asarray(body.deform["path"])[:, :2], axis=0)
                          if body.kind == "cable" else body.pos[:2])
                assert math.hypot(bx - sx, by - sy) >= (
                    P["scenes"]["H11"]["start_clear"] + S._extent(body) / 2 - 1e-9), body.name
    a = S.build("H11", P, PT, seed=0)
    b = S.build("H11", P, PT, seed=0)
    c = S.build("H11", P, PT, seed=1)
    assert a == b and a != c
    kinds = [x.kind for x in a.bodies if not x.name.startswith("wall")]
    assert kinds.count("cable") == 2 and kinds.count("cloth") == 1 and len(kinds) == 33
    boxes = C.walls(P)["boxes"]
    for body in a.bodies:
        if not body.name.startswith("wall") and body.kind != "cable":
            assert S._wall_clearance(body.pos[0], body.pos[1], boxes) > 0.05, body.name


def test_build_refuses_unknown_scene():
    with pytest.raises(ValueError):
        S.build("H12", P, PT)


# -- the adapter contract, through the fake --------------------------------------------

@pytest.mark.parametrize("nc", ALL_CASES, ids=_id)
def test_fake_adapter_conforms_on_every_scene(nc):
    name, case = nc
    assert C.check_adapter(F.Sim, P, S.build(name, P, PT, case)) == []


def test_check_adapter_catches_a_broken_adapter():
    class NoAttrs:
        pass
    assert C.check_adapter(NoAttrs, P)

    class NoDeflection(F.Sim):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            del self.static_deflection
    assert any("static_deflection" in e for e in C.check_adapter(NoDeflection, P))

    class OddRays(F.Sim):
        RAYS = "lasers"
    assert any("RAYS" in e for e in C.check_adapter(OddRays, P))

    class WrongWheels(F.Sim):
        def wheels(self):
            return {"left": {}, "right": {}}
    assert any("wheels()" in e for e in C.check_adapter(WrongWheels, P))

    class SeesItself(F.Sim):
        def cast_rays(self, o, d, r, include_self=False):
            return super().cast_rays(o, d, r, include_self=True)
    assert any("straight down" in e for e in C.check_adapter(SeesItself, P))

    class BlindToSelf(F.Sim):
        def cast_rays(self, o, d, r, include_self=False):
            return super().cast_rays(o, d, r, include_self=False)
    assert any("include_self" in e for e in C.check_adapter(BlindToSelf, P))


def test_fake_drives_and_is_stopped_by_a_tall_step():
    sim = F.Sim(P, S.build("H0", P, PT, {"layout": "open"}), PT, variant="default")
    sim.set_wheels(*C.wheel_speeds(P, 0.2))
    sim.step(int(round(2.0 / sim.dt)))
    assert 0.3 < sim.chassis()["x"] < 0.41
    sc = S.build("H1", P, PT, {"kind": "step", "height": 0.020, "top": "hardwood", "angle_deg": 0.0})
    sim = F.Sim(P, sc, PT, variant="default")
    sim.set_wheels(*C.wheel_speeds(P, 0.2))
    sim.step(int(round(6.0 / sim.dt)))
    ch, wh = sim.chassis(), sim.wheels()
    assert ch["x"] < 0.6 - 0.12 + 0.01 and sim.contacts()
    assert wh["L0"]["speed"] > 4.0                                # the wheels still turn


def test_state_hash_repeats():
    def digest():
        sim = F.Sim(P, S.build("H1", P, PT), PT, variant="default", pose=C.seed_pose(2))
        h = C.StateHasher(sim)
        sim.set_wheels(*C.wheel_speeds(P, 0.3))
        for _ in range(500):
            sim.step(1)
            h(sim)
        return h.hexdigest()
    assert digest() == digest()


def test_blown_is_a1s():
    ok = {"x": 0.0, "y": 0.0, "z": 0.05, "vx": 0.1, "vy": 0.0, "vz": 0.0}
    assert not C.blown(ok, P)
    assert C.blown(dict(ok, vx=6.0), P)
    assert C.blown(dict(ok, z=-0.06), P)
    assert C.blown(dict(ok, x=float("nan")), P)


def test_engine_pythons_are_r1is_venvs():
    assert C.engine_python("drake").parent.parent.name == "venv-drake"
    assert C.engine_python("chrono").parts[-5:-2] == ("root", "envs", "chrono")


# -- the record schema ----------------------------------------------------------

def _record():
    pid = C.point_id(PT)
    return {"schema": "r1/1", "round": "R1", "engine": "fake", "variant": "default",
            "test": "H1", "commit": None, "params_fingerprint": C.params_fingerprint(P),
            "settings": {"variant": "default", "dt": 0.002}, "dt": 0.002, "quick": True,
            "timed": False, "points": [{"id": pid, "point": PT, "plausible": None}],
            "runs": [{"scene": "H1", "case": {"height": 0.012}, "point_id": pid, "seed": 0,
                      "phase": 2, "speed": 0.3, "angle_deg": 0.0, "blowup": False,
                      "max_depth_mm": 0.2, "metrics": {"x_end": 1.0}}],
            "bars": {"H1.J.edge12": {"kind": "J", "pass": True, "points_met": [pid],
                                     "outside_P": None}},
            "pass": True}


def test_schema_accepts_a_record_and_refuses_bad_ones():
    schema = C.load_schema()
    assert C.validate(_record(), schema) == []
    bad = _record()
    del bad["runs"][0]["seed"]
    bad["bars"]["x"] = {"kind": "maybe", "pass": True}
    bad["surprise"] = 1
    errs = C.validate(bad, schema)
    assert any("seed" in e for e in errs)
    assert any("maybe" in e for e in errs)
    assert any("surprise" in e for e in errs)
    assert set(C.ENGINES) <= set(schema["properties"]["engine"]["enum"])
    for wrong in (True, 1.0):                         # an enum matches the type too
        r = _record()
        r["runs"][0]["phase"] = wrong
        assert C.validate(r, schema), wrong


def test_calibration_cache_is_keyed_by_point(tmp_path):
    f = tmp_path / "calib.json"
    C.cal_save(f, P, {"5.0": 4.8}, PT, "default")
    assert C.cal_load(f, P, PT, "default")["5.0"] == 4.8
    assert C.cal_load(f, P, dict(PT, mass=4.4), "default") == {}
    assert C.cal_load(f, P, PT, "point") == {}


def test_check_adapter_starts_at_the_scenes_start():
    seen = []

    class Recorder(F.Sim):
        def __init__(self, *a, pose=(0.0, 0.0, 0.0), **k):
            seen.append(pose)
            super().__init__(*a, pose=pose, **k)
    sc = S.build("G", P, PT, S.cases("G", P)[0])
    assert C.check_adapter(Recorder, P, sc) == []
    assert seen[-1] == sc.start


def test_check_adapter_takes_numpy_numbers():
    class Np(F.Sim):
        def max_penetration(self):
            return np.float32(0.0)
    assert C.check_adapter(Np, P) == []


def test_video_pipe_leaves_no_partial_file(tmp_path):
    import shutil
    if not shutil.which("ffmpeg"):
        pytest.skip("no ffmpeg")
    out = tmp_path / "v.mp4"
    with pytest.raises(RuntimeError):
        with C.video_pipe(out, 64, 48, 30) as write:
            write(np.zeros((48, 64, 3), np.uint8))
            raise RuntimeError("crashed mid-run")
    assert not out.exists()
    with C.video_pipe(out, 64, 48, 30) as write:
        for _ in range(3):
            write(np.zeros((48, 64, 3), np.uint8))
    assert out.stat().st_size > 0


def test_deformable_resolution_is_a_bound():
    """Amendment 5: cloth tile <= 0.05 m, cable segment <= 0.03 m, the value used reported."""
    assert P["scenes"]["H5"]["model"]["max_resolution"] == 0.05
    assert P["scenes"]["H6"]["model"]["max_segment"] == 0.03
    towel = S.build("H5", P, PT, {"kind": "towel"})

    class Coarse(F.Sim):
        def deform_info(self, name):
            return {"model": "grid", "resolution": 0.08}
    assert any("deform_info" in e for e in C.check_adapter(Coarse, P, towel))
    assert C.check_adapter(F.Sim, P, towel) == []


def test_motor_armature_on_the_driven_wheels_only():
    """Amendment 12: 9e-4 kg m^2 [PLACEHOLDER], range 4.5e-4..1.8e-3, on the
    wheels a point drives (four under outer4, six under all6)."""
    w = P["rover"]["wheel"]
    assert w["motor_armature"] == 9e-4 and w["motor_armature_range"] == [4.5e-4, 1.8e-3]
    assert "rover.wheel.motor_armature" in C.placeholders(P)
    outer = C.mass_model(P, dict(PT, driven="outer4"))["wheels"]
    assert {n for n, v in outer.items() if v["armature"] > 0} == {"L0", "L2", "R0", "R2"}
    assert outer["L1"]["armature"] == 0.0
    six = C.mass_model(P, dict(PT, driven="all6"))["wheels"]
    assert all(v["armature"] == 9e-4 for v in six.values())


def test_fake_servo_settles_at_the_largest_gain():
    """The fake's implicit servo with the armature: no chatter at kv 50."""
    pt = dict(PT, kv=50.0)
    sim = F.Sim(P, S.build("H0", P, pt, {"layout": "open"}), pt, variant="default")
    sim.set_wheels(5.0, 5.0)
    speeds = []
    for _ in range(500):
        sim.step(1)
        speeds.append(sim.wheels()["L0"]["speed"])
    tail = np.array(speeds[-100:])
    assert abs(tail.mean() - 5.0) < 0.05 and tail.std() < 1e-6
    assert sim.settings()["armature_on"] == ["L0", "L2", "R0", "R2"]
