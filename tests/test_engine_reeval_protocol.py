# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.338.B: R1's protocol and runner against the fake adapter.

The sensor layer (harness/sensors.py and friends) is another worker's; here a
stub written by ADAPTER.md's names stands in for it, so these tests also pin
the calls the protocol makes. Nothing here judges an engine: the fake's
numbers mean nothing.
"""

from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import numpy as np
import pytest

HARNESS = Path(__file__).resolve().parents[1] / "evaluations" / "engine-reeval-3332" / "harness"
_NAMES = ("common", "scenes", "fake_adapter", "protocol", "run_r1",
          "sensors", "reference", "faults", "glare", "battery")

STUB = {
    "sensors.py": '''
        import math, zlib, numpy as np
        import common as C

        def _scan(sim, P, rig_faults=None):
            pos, rot = C.sensor_pose(P, sim.chassis(), "lidar")
            n = P["sensors"]["scan"]["rays"]
            a = np.arange(n) * 2 * math.pi / n
            d = np.stack([np.cos(a), np.sin(a), np.zeros(n)], 1) @ rot.T
            dist, body, mat = sim.cast_rays(np.repeat(pos[None], n, 0), d, 12.0)
            if rig_faults is not None and rig_faults.spec:
                # each fault on drops its own seeded tenth of the rays
                for s, fs in sorted(rig_faults.spec.items()):
                    for f in sorted(fs):
                        if f not in rig_faults.noop:
                            r = np.random.default_rng(zlib.crc32(f"{s}:{f}".encode()))
                            dist = np.where(r.random(n) < 0.1, np.inf, dist)
            return {"ranges": dist, "bodies": body, "astern_occluded": True}

        def _depth(sim, P):
            pos, rot = C.sensor_pose(P, sim.chassis(), "oakd")
            u = np.linspace(-0.5, 0.5, 8)
            uu, vv = np.meshgrid(u, u)
            d = np.stack([np.ones_like(uu), -uu, -vv - 0.3], -1).reshape(-1, 3) @ rot.T
            dist, body, _ = sim.cast_rays(np.repeat(pos[None], len(d), 0), d, 1.5)
            return {"image": dist.reshape(8, 8), "bodies": np.asarray(body).reshape(8, 8)}

        class Rig:
            def __init__(self, P, point, scene, faults=None, seed=0):
                self.P, self.faults, self.last, self.t = P, faults, None, -1.0
            def set_pan_tilt(self, pan, tilt):
                pass
            def on_step(self, sim):
                if sim.time - self.t >= 0.1 - 1e-9:
                    self.t = sim.time
                    self.last = self.snapshot(sim)
                    self.last["scan"] = _scan(sim, self.P, self.faults)
                    f = self.faults
                    if f is not None and f.spec:   # each fault also drops its own depth pixels
                        img = np.array(self.last["depth"]["image"], dtype=float)
                        for s_, fs in sorted(f.spec.items()):
                            for name in sorted(fs):
                                if name not in f.noop:
                                    r = np.random.default_rng(zlib.crc32(f"{s_}:{name}".encode()))
                                    img = np.where(r.random(img.shape) < 0.2, np.inf, img)
                        self.last["depth"]["image"] = img
            def read(self):
                return dict(self.last or {}, imu={}, wheels={})
            def snapshot(self, sim):
                return {"scan": _scan(sim, self.P), "depth": _depth(sim, self.P), "band": {},
                        "camera": {"objects": []}}

        def chassis_mask(sim, P, pan, tilt, hfov_deg):
            pos, rot = C.sensor_pose(P, sim.chassis(), "pt_camera", pan=pan, tilt=tilt)
            u = np.linspace(-1, 1, 12)
            uu, vv = np.meshgrid(u, u)
            d = np.stack([np.ones_like(uu), -uu, -vv], -1).reshape(-1, 3) @ rot.T
            _, body, _ = sim.cast_rays(np.repeat(pos[None], len(d), 0), d, 2.0, include_self=True)
            return np.array([str(b).startswith("rover/") for b in body]).reshape(12, 12)
    ''',
    "reference.py": '''
        import fake_adapter, scenes as S, common as C

        def _sim(P, scene, chassis):
            pt = C.nominal_point(P)
            return fake_adapter.Sim(P, scene, pt, pose=(chassis["x"], chassis["y"], chassis["yaw"]))

        def cast_rays(P, scene, chassis, origins, dirs, max_range, include_self=False):
            return _sim(P, scene, chassis).cast_rays(origins, dirs, max_range, include_self)

        def chassis_mask(P, pan, tilt, hfov_deg, width, height):
            import sensors
            pt = C.nominal_point(P)
            sc = S.build("H0", P, pt, {"layout": "open"})
            return sensors.chassis_mask(fake_adapter.Sim(P, sc, pt), P, pan, tilt, hfov_deg)
    ''',
    "faults.py": '''
        import numpy as np

        import os
        FAULTS = {"scan": ("dropout_dark", "age"), "camera": ("recall",)}

        class Faults:
            def __init__(self, P, spec, seed):
                for sensor, faults in spec.items():          # the real layer's shape check
                    assert sensor in FAULTS and all(f in FAULTS[sensor] for f in faults)
                self.spec = spec
                self.noop = set(os.environ.get("STUB_NOOP_FAULTS", "").split(","))
    ''',
    "glare.py": '''
        def bands(sim, P, scene, chassis, tilt):
            polished = scene.floor.name == "polished_hardwood"
            lit = scene.lights and scene.lights[0].intensity > 0.5
            return {"bands": [0.35, 0.27, 0.32, 0.47, 0.91, 0.95, 0.35, 0.07, 0.02, 0.01],
                    "ring": 0, "phantom_m": 0.55 if polished and lit else None}
    ''',
    "battery.py": '''
        class Pack:
            def __init__(self, P, seed, dip=None):
                self.v = 12.0
            def on_step(self, sim):
                self.v = 12.0 - 0.05 * sum(abs(w["torque"]) for w in sim.wheels().values())
    ''',
}


@pytest.fixture(scope="module")
def stub_dir(tmp_path_factory):
    d = tmp_path_factory.mktemp("sensor_stub")
    for name, src in STUB.items():
        (d / name).write_text(textwrap.dedent(src))
    return d


@pytest.fixture(scope="module")
def H(stub_dir):
    """The harness's modules (and the stub) on sys.path for this module only;
    other evaluations ship a `common` too, so both are given back after."""
    saved_mods = {n: sys.modules.pop(n, None) for n in _NAMES}
    saved_path = list(sys.path)
    saved_env = os.environ.get("R1_SENSOR_LAYER")
    # the stub, never harness/'s real sensor layer, for this module and its
    # children (protocol.sensor_layer reads it; harness/ would shadow it)
    os.environ["R1_SENSOR_LAYER"] = str(stub_dir)
    sys.path[:0] = [str(stub_dir), str(HARNESS)]
    import fake_adapter  # noqa: F401
    import protocol  # noqa: F401
    import run_r1  # noqa: F401
    mods = {n: sys.modules[n] for n in ("common", "scenes", "fake_adapter", "protocol", "run_r1")}
    yield type("H", (), mods)
    sys.path[:] = saved_path
    if saved_env is None:
        os.environ.pop("R1_SENSOR_LAYER", None)
    else:
        os.environ["R1_SENSOR_LAYER"] = saved_env
    for n, m in saved_mods.items():
        if m is None:
            sys.modules.pop(n, None)
        else:
            sys.modules[n] = m


@pytest.fixture()
def env(stub_dir, tmp_path, monkeypatch):
    """Children (fresh processes) see the stub; results go to tmp."""
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join([str(stub_dir), os.environ.get("PYTHONPATH", "")]))
    monkeypatch.setenv("R1_RESULTS", str(tmp_path / "results"))
    return tmp_path / "results"


def _pt(H, **kw):
    return dict(H.common.nominal_point(H.protocol.P), **kw)


# -- helpers over samples ----------------------------------------------------------

def _rows(xs, speeds, pitch=0.0, dt=0.05):
    return [{"t": i * dt, "x": x, "y": 0.0, "z": 0.0, "roll": 0.0, "pitch": pitch, "yaw": 0.0,
             "angle": {n: s * i * dt for n in ("L0", "L2", "R0", "R2")},
             "speed": {n: s for n in ("L0", "L2", "R0", "R2")}}
            for i, (x, s) in enumerate(zip(xs, speeds))]


def test_stall_slip_and_pitch_helpers(H):
    pr = H.protocol
    driven = ("L0", "L2", "R0", "R2")
    still = _rows([0.0] * 120, [5.0] * 120, pitch=-math.radians(2.0))
    found, t0 = pr.stalled(still, driven, 5.0, 0.02)
    assert found and t0 == 0.0
    assert pr.slip(still, driven) == pytest.approx(1.0)
    assert pr.nose_up_deg(still) == pytest.approx(2.0)
    rolling = _rows([0.04 * i * 0.05 * 5 for i in range(120)], [5.0] * 120)
    assert not pr.stalled(rolling, driven, 5.0, 0.02)[0]
    assert pr.slip(rolling, driven) == pytest.approx(0.0, abs=1e-9)
    stopped = _rows([0.0] * 120, [0.0] * 120)
    assert not pr.stalled(stopped, driven, 3.0, 0.01)[0]     # wheels not turning: no wedge


def test_ahead_reads_scan_and_camera(H):
    pr = H.protocol
    n = 450
    rng = np.full(n, np.inf)
    rng[0] = 0.3                                             # straight ahead of the lidar
    d = pr.ahead_m({"scan": {"ranges": rng}}, None)
    assert d == pytest.approx(0.3 - (0.1226 - 0.0398))
    assert pr.ahead_m({"camera": {"objects": [{"floor_point": (0.5, 0.0)}]}}, None) == \
        pytest.approx(0.5 - 0.1226)
    assert pr.ahead_m({}, None) == math.inf
    band = {"origin_x_cm": 6.53, "zones": [{"status": "range", "distance_cm": 40.0, "bearing_deg": 0.0},
                                            {"status": "range", "distance_cm": 25.0, "bearing_deg": 60.0},
                                            {"status": "no_target", "distance_cm": None}]}
    assert pr.ahead_m({"band": band}, None) == pytest.approx(0.0653 + 0.40 - 0.1226)


# -- the judging, on made-up runs ----------------------------------------------------

def _run(scene, case, pid, seed, speed, phase=2, **m):
    base = {"mode": "forward", "h12_depth": {"pass": True, "max_mm": 0.1, "max_beyond_mm": 0.1}}
    base.update(m)
    return {"scene": scene, "case": case, "point_id": pid, "seed": seed, "speed": speed,
            "phase": phase, "blowup": False, "max_depth_mm": 0.1, "max_depth_beyond_mm": 0.1,
            "static_deflection_mm": 0.0, "metrics": base,
            "signals": {"ok": True, "torque_every_step": True}}


EDGE12 = {"kind": "step", "height": 0.012, "top": "hardwood", "angle_deg": 0.0}


def test_h1_j_needs_cross_and_hold_at_the_same_point(H):
    pr = H.protocol
    runs = []
    for s in range(5):     # point a: crosses at 0.3 in 4/5, holds at 0.03 in 5/5
        runs.append(_run("H1", EDGE12, "a", s, 0.3, crossed=s != 0))
        runs.append(_run("H1", EDGE12, "a", s, 0.03, crossed=False))
        # point b: crosses everywhere (never holds)
        runs.append(_run("H1", EDGE12, "b", s, 0.3, crossed=True))
        runs.append(_run("H1", EDGE12, "b", s, 0.03, crossed=True))
    bars = pr.judge("H1", runs, {})
    assert bars["H1.J.edge12"]["pass"] and bars["H1.J.edge12"]["points_met"] == ["a"]
    runs = [r for r in runs if r["point_id"] == "b"]
    assert not pr.judge("H1", runs, {})["H1.J.edge12"]["pass"]


def test_e3_lets_only_the_sofa_report_a_holding_wedge(H):
    pr = H.protocol
    held = {"freed": False, "back_m": 0.01, "holding_contacts": [{"a": "rover/pt_head", "b": "sofa",
                                                                 "force": 12.0}]}
    sofa = _run("H8", {"kind": "sofa"}, "a", 0, 0.2, phase=3, **held)
    legs = _run("H8", {"kind": "legs"}, "a", 0, 0.2, phase=3, **held)
    assert pr.judge("H8", [sofa], {})["E3"]["pass"] is True
    assert pr.judge("H8", [sofa, legs], {})["E3"]["pass"] is False
    fell = _run("H9", {"kind": "drop"}, "a", 0, 0.1, phase=3, freed=False, holding_contacts=[])
    assert pr.judge("H9", [fell], {})["E3"]["pass"] is None      # recorded, not judged


class _Contacts:
    """A sim stub that reports given contacts, chassis and IMU."""

    def __init__(self, contacts, acc_z=9.81, vz=0.0):
        self.dt, self.time, self._c, self._acc, self._vz = 0.002, 2.0, contacts, acc_z, vz

    def contacts(self):
        c = self._c(self) if callable(self._c) else self._c
        self.time += self.dt                # the clock advances one step per contacts() call
        return c

    def chassis(self):
        return {"x": 0.0, "y": 0.0, "z": 0.05, "roll": 0.0, "pitch": 0.0, "yaw": 0.0,
                "quat": (1, 0, 0, 0), "vx": 0.0, "vy": 0.0, "vz": self._vz,
                "wx": 0.0, "wy": 0.0, "wz": 0.0}

    def wheels(self):
        return {n: {"angle": 0.0, "speed": 0.0, "torque": 0.0, "normal": 1.0, "driven": True}
                for n in ("L0", "L1", "L2", "R0", "R1", "R2")}

    def imu(self):
        return {"acc": (0.0, 0.0, self._acc), "gyro": (0.0, 0.0, 0.0)}


def _contact(a, b, depth, force, nz=1.0):
    return {"a": a, "b": b, "a_part": a.split("/")[-1], "b_part": b, "pos": (0, 0, 0),
            "normal": (0.0, 0.0, nz), "depth": depth, "force": force, "rigid": True}


def _record(H, sim, scene, point, steps=60):
    rec = H.protocol.Recorder(sim, scene, point)
    for _ in range(steps):
        rec(sim)
    return rec


def test_h12_depth_caps_edge_scenes_at_1mm(H):
    pr, S = H.protocol, H.scenes
    pt = _pt(H)                                         # rigid: the total depth is judged
    sc = S.build("H1", pr.P, pt, {"kind": "step", "height": 0.020, "top": "hardwood",
                                  "angle_deg": 0.0})
    rec = _record(H, _Contacts([_contact("rover/nose", "step", 0.0012, 5.0)]), sc, pt)
    assert not pr.h12_depth(rec, sc, 0.03)["pass"]     # a quarter of 20 mm is 5, the cap 1
    assert pr.h12_depth(rec, sc, 0.3)["pass"]          # impacts: under half (10 mm)
    rec = _record(H, _Contacts([_contact("rover/L0", "floor", 0.004, 6.0)]), sc, pt)
    assert not pr.h12_depth(rec, sc, 0.3)["pass"]      # wheel-floor under 3 mm


def test_h12_residual_and_balance_on_a_compliant_run(H):
    """Amendment 9: per contact max(0, depth - F_n / k), k the harness's; the
    vertical contact forces must carry m (g + a_z) within 10 %."""
    pr, S, C = H.protocol, H.scenes, H.common
    pt = _pt(H, compliance="compliant_3mm")
    k = C.contact_k(pr.P, pt)
    assert k == pytest.approx(3.9 * 9.81 / 6 / 0.003)
    sc = S.build("H1", pr.P, pt, {"kind": "step", "height": 0.012, "top": "hardwood",
                                  "angle_deg": 0.0})
    share = 3.9 * 9.81 / 6
    floor = [_contact(f"rover/{w}", "floor", 0.003, share) for w in ("L0", "L1", "L2", "R0", "R1", "R2")]
    # a tyre pushed into the edge at 4x its share sinks 4 x 3 mm on a linear spring: residual 0
    edge = _contact("rover/L0", "step", 4 * 0.003 + 0.0004, 4 * share, nz=0.0)
    rec = _record(H, _Contacts(floor + [edge]), sc, pt)
    d = pr.h12_depth(rec, sc, 0.03)
    assert d["bodies"]["step"]["judged_mm"] == pytest.approx(0.4)
    assert d["bodies"]["step"]["contact"]["force_n"] == pytest.approx(4 * share)
    assert d["max_mm"] == pytest.approx(12.4) and d["max_beyond_mm"] == pytest.approx(0.4)
    assert d["bodies"]["step"]["contact"]["part_kind"] == "wheel" and "rest" in d["clause"]
    # the edge's horizontal normal leaves the balance without a sample here
    # (friction would carry vertical load): H12 'unverified' (amendment 11)
    assert d["balance"]["pass"] is None and d["pass_j5"] is None and d["unverified_j5"]
    # the reasons beside the gate are the gate's: J5b judged it, so none
    assert d["unverified"] == [] and d["a9"]["unverified"]
    # 3.351 J5b (the gate): every interval is judged; this one is tilted (the
    # edge), within its cone allowance, and the floor carries m g: a pass
    assert d["balance"]["impulse"]["tilted"] > 0 and d["pass"] is True
    # on flat floor the balance holds ...
    d = pr.h12_depth(_record(H, _Contacts(floor), sc, pt), sc, 0.03)
    assert d["balance"]["pass"] and d["balance"]["samples"] > 0 and d["pass"]
    # ... and an inflated F_n cannot explain depth away
    fat = [_contact(f"rover/{w}", "floor", 0.006, 3 * share) for w in ("L0", "L1", "L2", "R0", "R1", "R2")]
    d = pr.h12_depth(_record(H, _Contacts(fat), sc, pt), sc, 0.03)
    assert not d["balance"]["pass"] and not d["pass"]
    # a NaN force cannot pass the residual or the balance (the bug pass)
    nan = floor + [_contact("rover/L0", "step", 0.012, float("nan"), nz=0.0)]
    d = pr.h12_depth(_record(H, _Contacts(nan), sc, pt), sc, 0.03)
    assert d["contacts_finite"] is False and not d["pass"]
    # a Rover on the floor reporting zero contact force fails the balance
    zero = [_contact(f"rover/{w}", "floor", 0.003, 0.0) for w in ("L0", "L1", "L2", "R0", "R1", "R2")]
    d = pr.h12_depth(_record(H, _Contacts(zero), sc, pt), sc, 0.03)
    assert d["balance"]["pass"] is False and not d["pass"]
    # an airborne sample (no contact force) is not a balance sample
    d = pr.h12_depth(_record(H, _Contacts([], acc_z=0.5), sc, pt), sc, 0.03)
    assert d["balance"]["samples"] == 0 and d["balance"]["pass"] is None
    # one wheel's load split over four points is summed before the residual
    split = [_contact("rover/L0", "floor", 0.003, share / 4) for _ in range(4)]
    d = pr.h12_depth(_record(H, _Contacts(split), sc, pt), sc, 0.03)
    assert d["wheel_floor_judged_mm"] == pytest.approx(0.0, abs=1e-9)
    # the chassis on the floor is not a wheel-floor contact
    d = pr.h12_depth(_record(H, _Contacts([_contact("rover/deck", "floor", 0.004, 1.0)]), sc, _pt(H)),
                     sc, 0.3)
    assert d["wheel_floor_mm"] == 0.0 and d["wheel_floor_pass"]
    # rigid runs: the total depth, no balance check
    d = pr.h12_depth(_record(H, _Contacts(floor + [edge]), sc, _pt(H)), sc, 0.3)
    assert d["balance"] is None and not d["bodies"]["step"]["pass"]


def test_compliance_slopes_within_15_percent(H):
    """Amendment 8: 1x and 4x the share, each within +/-15 % of k, both ways."""
    C, pr = H.common, H.protocol
    pt = _pt(H, compliance="compliant_1.5mm")
    k = C.contact_k(pr.P, pt)
    assert C.check_compliance(pr.P, pt, {"1x": k, "4x": 1.1 * k}) == []
    assert C.check_compliance(pr.P, pt, {"1x": k, "4x": 1.3 * k})          # too stiff at 4x
    assert C.check_compliance(pr.P, pt, {"1x": 0.1 * k, "4x": k})          # MuJoCo's default case
    assert C.check_compliance(pr.P, _pt(H), None) == []                    # rigid: nothing to check

    class Soft(H.fake_adapter.Sim):
        COMPLIANT = True

        def contact_slopes(self):
            return {"1x": 0.5 * C.contact_k(pr.P, self.point), "4x": C.contact_k(pr.P, self.point)}
    assert any("amendment 8" in e for e in C.check_adapter(Soft, pr.P))


# -- end to end on the fake --------------------------------------------------------

def test_pivot_narrowing_on_the_fake(H):
    pr = H.protocol
    pts = [_pt(H, kv=kv) for kv in (1.0, 10.0, 50.0)]
    res = pr.t_pivot(H.fake_adapter.Sim, "default", pts=pts)
    by_kv = {p["point"]["kv"]: p for p in res["points"]}
    assert by_kv[1.0]["plausible"] is False and "open loop" in by_kv[1.0]["why"]
    assert by_kv[10.0]["plausible"] is True
    assert res["bars"]["pivot"]["pass"]


def test_h1_scene_runs_every_phase_and_validates(H, env):
    pr, C = H.protocol, H.common
    cases = [dict(EDGE12), dict(EDGE12, height=0.020),
             {"kind": "step", "height": 0.006, "top": "carpet", "angle_deg": 0.0}]
    res = pr.t_scene(H.fake_adapter.Sim, "default", "H1", [_pt(H)], quick=True,
                     sl=pr.sensor_layer(), cases=cases)
    phases = {r["phase"] for r in res["runs"]}
    assert phases == {1, 2, 3}
    p1 = [r for r in res["runs"] if r["phase"] == 1]
    assert all("skipped" not in r["metrics"] for r in p1)
    tall = [r for r in res["runs"] if r["phase"] == 2 and r["case"].get("height") == 0.020]
    assert tall and not any(r["metrics"]["crossed"] for r in tall)   # the fake stops at 20 mm
    for bar in ("H12.blowup", "H12.depth", "E2", "E3", "H1.J.edge12", "H1.J.carpet_pitch"):
        assert bar in res["bars"], bar
    assert res["bars"]["E2"]["pass"] and res["bars"]["H12.blowup"]["pass"]
    rec = {"schema": "r1/1", "round": "R1", "engine": "fake", "variant": "default", "test": "H1",
           "params_fingerprint": "x", "settings": {}, "dt": 0.002, "quick": True, "timed": False,
           **{k: res[k] for k in ("points", "runs", "bars", "pass")}}
    assert C.validate(pr._plain(rec), C.load_schema()) == []


def test_phase1_is_recorded_as_skipped_without_the_sensor_layer(H):
    pr, S = H.protocol, H.scenes
    sc = S.build("H4", pr.P, _pt(H), {"kind": "ball"})
    out = pr.phase1(H.fake_adapter.Sim, sc, _pt(H), "default", 0, 0.2, None, 1.0)
    assert "skipped" in out


def test_e1_and_e1b_against_the_stub(H, env):
    pr = H.protocol
    e1 = pr.t_e1(H.fake_adapter.Sim, "default", engine="fake", quick=True, compliant=False)
    assert e1["bars"]["E1"]["pass"], e1["bars"]["E1"]
    assert {r["scene"] for r in e1["runs"]} == set(H.scenes.SCENES) - {"H0", "H11"}
    e1b = pr.t_e1b(H.fake_adapter.Sim, "default", engine="fake", quick=True, compliant=False)
    assert e1b["bars"]["E1b"]["pass"]
    assert set(e1b["bars"]["E1b.area"]["detail"]) == {f"{p:+.0f}|{f:.0f}" for p in (-90, 90)
                                                       for f in (66, 120, 160)}


def test_e7_primitives_and_bands(H, env):
    pr = H.protocol
    res = pr.t_e7(H.fake_adapter.Sim, "default", engine="fake", compliant=False)
    assert res["bars"]["E7.primitives"]["pass"]
    det = res["bars"]["E7.bands"]["detail"]
    assert det["within_0_2"] and det["ring_reads_0"] and det["phantom_50_60cm"]
    assert det["matte_or_curtains_return_floor"]


def test_fresh_process_hashes_repeat(H, env):
    pr = H.protocol
    res = pr.t_hash(H.fake_adapter.Sim, "default", engine="fake", quick=True, compliant=False)
    assert res["bars"]["H12.hash.H1"]["pass"] and res["bars"]["H12.hash.H5"]["pass"]
    e5 = pr.t_e5(H.fake_adapter.Sim, "default", engine="fake", quick=True, compliant=False)
    assert e5["bars"]["E5"]["pass"], e5["bars"]["E5"]
    assert set(e5["bars"]["E5"]["detail"]["applies"]) == {"scan:dropout_dark", "scan:age",
                                                          "camera:recall"}
    where = e5["bars"]["E5"]["detail"]["where"]
    assert list(where["scan:dropout_dark"]) == ["H8-sofa"]          # where dark is in the scan plane
    assert list(where["camera:recall"]) == ["H3-shoes"]


def test_e5_fails_a_fault_that_changes_nothing(H, env, monkeypatch):
    monkeypatch.setenv("STUB_NOOP_FAULTS", "recall")
    pr = H.protocol
    e5 = pr.t_e5(H.fake_adapter.Sim, "default", engine="fake", quick=True, compliant=False)
    assert not e5["bars"]["E5"]["pass"]
    assert e5["bars"]["E5"]["detail"]["applies"]["camera:recall"] is False


def test_run_r1_writes_records_and_never_overwrites_a_good_one(H, env, tmp_path):
    runner = HARNESS / "run_r1.py"
    res = tmp_path / "results"
    p = subprocess.run([sys.executable, str(runner), "fake", "--tests", "pivot", "--quick",
                        "--results", str(res)], capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
    rec = json.loads((res / "fake" / "pivot-default.json").read_text())
    assert rec["schema"] == "r1/1" and rec["timed"] is False
    assert "load_before" in rec and "load_after" in rec
    # a scene with no pivot record for its points fails: the error goes beside
    good = res / "fake" / "H4-default.json"
    good.write_text('{"keep": true}\n')
    p = subprocess.run([sys.executable, str(runner), "fake", "--tests", "H4", "--points", "zzz",
                        "--quick", "--results", str(res)], capture_output=True, text=True)
    assert p.returncode != 0
    assert json.loads(good.read_text()) == {"keep": True}
    err = json.loads((res / "fake" / "H4-default.error.json").read_text())
    assert err["pass"] is False and "no points" in err["error"] and err["earlier_result_kept"]
    p = subprocess.run([sys.executable, str(runner), "fake", "--tests", "nope",
                        "--results", str(res)], capture_output=True, text=True)
    assert p.returncode != 0 and "unknown tests" in p.stderr


def test_run_r1_hands_timed_runs_to_timed_py(H):
    p = subprocess.run([sys.executable, str(HARNESS / "run_r1.py"), "fake", "--timed"],
                       capture_output=True, text=True)
    if (HARNESS / "timed.py").exists():
        pytest.skip("timed.py is on this branch")
    assert p.returncode != 0 and "timed.py" in p.stderr


def test_cloth_runs_record_the_resolution_used(H, env):
    pr = H.protocol
    res = pr.t_scene(H.fake_adapter.Sim, "default", "H5", [_pt(H)], quick=True, sl=None,
                     cases=[{"kind": "towel"}])
    p2 = [r for r in res["runs"] if r["phase"] == 2]
    assert p2 and all(r["deform"]["towel"]["resolution"] <= 0.05 for r in p2)


def test_h8_high_centring_is_every_seed_at_every_point(H):
    """Amendment 6: physics-required, 5 of 5 at every pivot-plausible point."""
    pr = H.protocol
    lifted = {"min_normal_share": {"L0": 0.05, "R0": 0.9}}
    level = {"min_normal_share": {"L0": 0.8, "R0": 0.9}}
    good = [_run("H8", {"kind": "star"}, p, s, 0.2, **lifted) for p in "ab" for s in range(5)]
    assert pr.judge("H8", good, {})["H8.J.highcentre"]["pass"]
    one_miss = good[:-1] + [_run("H8", {"kind": "star"}, "b", 4, 0.2, **level)]
    bar = pr.judge("H8", one_miss, {})["H8.J.highcentre"]
    assert not bar["pass"] and bar["detail"]["points_failed"] == ["b"]


def test_review_fixes_b(H, env, tmp_path):
    """3.338.B's review: slow runs long enough to cross; open wrap spells
    counted; only scene bodies hold the Rover; a quick or stale pivot is
    refused for a full scene run; camera floor points only in the corridor."""
    pr, S, C = H.protocol, H.scenes, H.common
    sc = S.build("H1", pr.P, _pt(H), dict(EDGE12))
    assert 0.03 * pr._duration(sc, 0.03) > H.protocol.P["scenes"]["H1"]["edge_x"] + 0.2
    h2 = S.build("H2", pr.P, _pt(H), {"kind": "shag", "sink_mm": 5.0})
    assert pr._duration(h2, 0.1) >= 11.0
    rec = pr.Recorder.__new__(pr.Recorder)
    rec.longest, rec.spell = {("L0", "towel"): 1.0}, {("L0", "towel"): 3.0}
    assert rec.longest_now(10.0)[("L0", "towel")] == 7.0
    off = {"camera": {"objects": [{"floor_point": (0.3, 0.25)}]}}
    assert pr.ahead_m(off, None) == math.inf
    piv = env / "fake" / "pivot-default.json"
    piv.parent.mkdir(parents=True, exist_ok=True)
    piv.write_text(json.dumps({"quick": True, "params_fingerprint": C.params_fingerprint(pr.P),
                               "points": []}))
    with pytest.raises(SystemExit, match="quick"):
        pr.plausible_points("fake", "default", "plausible", False, quick=False)
    assert pr.plausible_points("fake", "default", "plausible", False, quick=True) == []
    (env / "fake" / "pivot-default.error.json").write_text("{}")
    with pytest.raises(SystemExit, match="last pivot narrowing failed"):
        pr.plausible_points("fake", "default", "plausible", False, quick=True)
    (env / "fake" / "pivot-default.error.json").unlink()
    piv.write_text(json.dumps({"quick": False, "params_fingerprint": "old", "points": []}))
    with pytest.raises(SystemExit, match="other parameters"):
        pr.plausible_points("fake", "default", "plausible", False)


def test_bug_pass_fixes_b(H):
    """3.338.B's bug pass: a crawl that cannot show a stall never sinks a
    point that shows it at another speed; a scene whose only E3 is 'not
    judged' (H9) is not recorded as failed; E2 is not judged without phase 1."""
    pr = H.protocol
    board = {"kind": "board", "floor": "carpet", "tilt": "level"}
    stall = {"stall": True, "stall_slip": 0.9, "stall_nose_up_deg": 2.0,
             "bodies": {"board": {"moved_m": 0.01}}}
    runs = [_run("H3", board, "a", s, 0.2, **stall) for s in range(5)]
    runs += [_run("H3", board, "a", s, 0.03, stall=False) for s in range(5)]
    bar = pr.judge("H3", runs, {})["H3.J.board"]
    assert bar["pass"] and bar["points_met"] == ["a|v0.2|aNone"]
    fell = [_run("H9", {"kind": "drop"}, "a", s, 0.1, fell=True) for s in range(5)]
    fell += [_run("H9", {"kind": "drop"}, "a", s, 0.1, phase=3, freed=False,
                  holding_contacts=[]) for s in range(5)]
    bars = pr.judge("H9", fell, {})
    assert bars["E3"]["pass"] is None and pr._gate_pass(list(bars.values())) is True
    skipped = [dict(_run("H4", {"kind": "ball"}, "a", 0, 0.2, phase=1), metrics={"skipped": "x"}),
               _run("H4", {"kind": "ball"}, "a", 0, 0.2)]
    assert pr.judge("H4", skipped, {})["E2"]["pass"] is None


def test_compliance_is_per_variant(H):
    """Drake's request (the orchestrator's decision on amendment 8): only the
    COMPLIANT_VARIANTS carry the compliance axis; the rest run rigid only."""
    C = H.common

    class Two(H.fake_adapter.Sim):
        VARIANTS = ("point", "hydroelastic")
        COMPLIANT = True
        COMPLIANT_VARIANTS = ("point",)
        NOT_COMPLIANT_WHY = {"hydroelastic": "F ~ d^1.5"}
    assert C.compliant_variant(Two, "point") and not C.compliant_variant(Two, "hydroelastic")
    assert C.compliant_variant(type("All", (Two,), {"COMPLIANT_VARIANTS": ("point", "hydroelastic")}),
                               "hydroelastic")
    assert not C.compliant_variant(H.fake_adapter.Sim, "default")      # COMPLIANT False
    pts = C.grid(H.protocol.P, H.protocol.CORE_AXES, compliant=C.compliant_variant(Two, "hydroelastic"))
    assert {p["compliance"] for p in pts} == {"rigid"} and len(pts) == 108



def test_check_adapter_validates_the_variant_attributes(H):
    C, pr = H.common, H.protocol

    class Typo(H.fake_adapter.Sim):
        COMPLIANT_VARIANTS = ("Default",)
    assert any("COMPLIANT_VARIANTS" in e for e in C.check_adapter(Typo, pr.P))

    class Lax(H.fake_adapter.Sim):            # rigid-only variant of a compliant engine
        COMPLIANT = True
        COMPLIANT_VARIANTS = ()
    assert any("must raise ValueError" in e for e in C.check_adapter(Lax, pr.P))

    class Strict(Lax):
        def __init__(self, P, scene, point, **k):
            if point["compliance"] != "rigid":
                raise ValueError("rigid only")
            super().__init__(P, scene, point, **k)
    assert C.check_adapter(Strict, pr.P) == []


def test_pivot_record_must_match_the_compliance_axis(H, env):
    pr, C = H.protocol, H.common
    piv = env / "fake" / "pivot-default.json"
    piv.parent.mkdir(parents=True, exist_ok=True)
    rigid_only = {"quick": False, "params_fingerprint": C.params_fingerprint(pr.P),
                  "points": [{"id": "x", "point": _pt(H), "plausible": True}],
                  "runs": [{"metrics": {"contact_k": None}}]}
    piv.write_text(json.dumps(rigid_only))
    with pytest.raises(SystemExit, match="compliance axis"):
        pr.plausible_points("fake", "default", "plausible", True)
    assert pr.plausible_points("fake", "default", "plausible", False) == []



def test_push_bound_on_a_compliant_run(H):
    """Amendment 11: stalled against a static obstacle, the horizontal F_n * n
    on it <= 1.1 n_driven tau_max / r + m |a_h|; one failing sample fails H12;
    no evaluable sample leaves it unverified."""
    pr, S = H.protocol, H.scenes
    pt = _pt(H, compliance="compliant_3mm")            # outer4, tau_max 1 N m: cap 100 N
    sc = S.build("H1", pr.P, pt, {"kind": "step", "height": 0.012, "top": "hardwood",
                                  "angle_deg": 0.0})
    share = 3.9 * 9.81 / 6
    floor = [_contact(f"rover/{w}", "floor", 0.003, share) for w in ("L0", "L1", "L2", "R0", "R1", "R2")]

    def stall(edge_force):
        # floor only until 3.5 s (the stub starts at 2 s: balance samples), then the edge
        edge = _contact("rover/L0", "step", 0.012, edge_force, nz=0.0)
        edge["normal"] = (-1.0, 0.0, 0.0)
        return lambda sim: floor if sim.time < 3.5 else floor + [edge]
    honest = pr.h12_depth(_record(H, _Contacts(stall(4 * share)), sc, pt, steps=1500), sc, 0.03)
    assert honest["push_bound"]["samples"] > 0 and honest["push_bound"]["pass"]
    assert honest["balance"]["pass"] and honest["pass"] is True
    fat = pr.h12_depth(_record(H, _Contacts(stall(400.0)), sc, pt, steps=1500), sc, 0.03)
    assert fat["push_bound"]["pass"] is False and fat["pass"] is False
    assert fat["push_bound"]["worst"]["body"] == "step"

    class Moving(_Contacts):                            # never stalled: no push sample
        def chassis(self):
            return dict(super().chassis(), vx=0.1)
    moving = pr.h12_depth(_record(H, Moving(stall(4 * share)), sc, pt, steps=1500), sc, 0.03)
    assert moving["push_bound"]["applicable"] and moving["push_bound"]["samples"] == 0
    assert moving["pass"] is None and any("push bound" in u for u in moving["unverified"])


def test_drop_bracket_and_check(H):
    """Amendment 10: the bracket at the CAD's even share (the orchestrator's
    figures: p_crit 4.94 / 7.27 mm, p_undamped 13.84 / 20.58 mm), the check,
    and the implied damping ratio."""
    C, pr = H.common, H.protocol
    P = pr.P
    pt15, pt3 = _pt(H, compliance="compliant_1.5mm"), _pt(H, compliance="compliant_3mm")
    b15, b3 = C.drop_bracket(P, pt15, "L1"), C.drop_bracket(P, pt3, "L1")
    assert b15["d_s"] == pytest.approx(0.0015) and b3["d_s"] == pytest.approx(0.003)
    assert b15["p_crit"] * 1000 == pytest.approx(4.94, abs=0.01)
    assert b3["p_crit"] * 1000 == pytest.approx(7.27, abs=0.01)
    assert b15["p_undamped"] * 1000 == pytest.approx(13.84, abs=0.01)
    assert b3["p_undamped"] * 1000 == pytest.approx(20.58, abs=0.01)
    assert C.drop_bracket(P, _pt(H), "L1") is None                       # rigid
    shares = C.wheel_shares(P, dict(pt15, com_x=0.02))
    assert sum(shares.values()) == pytest.approx(3.9 * 9.81)
    assert shares["L0"] > shares["L1"] > shares["L2"]                    # com ahead loads the front
    errs, rec = C.check_drop(P, pt15, {"p": 0.010, "wheel": "L1", "peak_t": 0.02, "settle_t": 0.3})
    assert errs == [] and 0.0 < rec["implied_zeta"] < 1.0
    p_half = C.drop_peak_model(0.0015, 0.5, 0.05, 9.81)[0]
    assert C.implied_zeta(P, 0.0015, p_half) == pytest.approx(0.5, abs=0.01)
    assert C.check_drop(P, pt15, {"p": 0.0415, "wheel": "L1"})[0]       # Genesis's 41.5 mm: too soft
    assert C.check_drop(P, pt15, {"p": 0.0030, "wheel": "L1"})[0]       # stiffer than critical
    assert C.check_drop(P, pt15, None)[0]
    assert C.check_drop(P, _pt(H), None) == ([], None)                  # rigid: nothing to check


def test_compliant_adapter_needs_slopes_and_drop(H, env):
    C, pr, F = H.common, H.protocol, H.fake_adapter
    P = pr.P

    class Spring(F.Sim):
        COMPLIANT = True
        RIGID_CHASSIS = True            # 3.351 J2
        DROP_ZETA = 0.3

        def contact_slopes(self):
            k = C.contact_k(P, self.point)
            return {"1x": k, "4x": k}

        def drop_peak(self):
            ds = C.wheel_shares(P, self.point)["L0"] / C.contact_k(P, self.point)
            p, t = C.drop_peak_model(ds, self.DROP_ZETA, 0.05, 9.81)
            return {"p": p, "wheel": "L0", "peak_t": t, "settle_t": None}
    assert C.check_adapter(Spring, P) == []
    # 3.351 J2: a compliant adapter that does not declare its chassis rigid is refused
    Soft = type("Soft", (Spring,), {"RIGID_CHASSIS": False})
    assert any("3.351 J2" in e for e in C.check_adapter(Soft, P))
    soft = type("Soft", (Spring,), {"drop_peak": lambda self: {"p": 0.06, "wheel": "L0"}})
    assert any("amendment 10" in e for e in C.check_adapter(soft, P))
    res = pr.t_pivot(Spring, "default", pts=[_pt(H, compliance="compliant_1.5mm")])
    run = res["runs"][0]["metrics"]
    assert run["drop"]["implied_zeta"] == pytest.approx(0.3, abs=0.02)
    res = pr.t_pivot(soft, "default", pts=[_pt(H, compliance="compliant_1.5mm")])
    assert res["points"][0]["plausible"] is False and "amendment 10" in res["points"][0]["why"]


def test_unverified_is_never_a_pass_nor_a_failure(H):
    """Amendments 10-11's reviews: an unverified H12 leaves the scene and the
    piece J 'unverified' (None), never True, never FAILED."""
    pr = H.protocol
    unv = {"pass": None, "max_mm": 0.1, "max_beyond_mm": 0.1, "unverified": ["no sample"]}
    runs = [_run("H5", {"kind": "towel"}, "a", s, 0.2, h12_depth=dict(unv) if s == 0 else
                 {"pass": True, "max_mm": 0.1, "max_beyond_mm": 0.1, "unverified": []})
            for s in range(10)]
    bars = pr.judge("H5", runs, {})
    assert bars["H12.depth"]["pass"] is None and bars["H5.J"]["pass"] is None
    assert pr._gate_pass(list(bars.values())) is None
    runs[1]["metrics"]["h12_depth"] = dict(unv, **{"pass": False})
    bars = pr.judge("H5", runs, {})
    assert bars["H12.depth"]["pass"] is False and pr._gate_pass(list(bars.values())) is False


def test_push_bound_needs_a_contact_against_not_on(H):
    pr, S = H.protocol, H.scenes
    pt = _pt(H, compliance="compliant_3mm")
    sc = S.build("H1", pr.P, pt, {"kind": "slot", "angle_deg": 0.0})   # starts ON slab_near
    share = 3.9 * 9.81 / 6
    on_slab = [_contact(f"rover/{w}", "slab_near", 0.003, share) for w in ("L0", "L1", "L2", "R0", "R1", "R2")]

    class Rolling(_Contacts):
        def chassis(self):          # at rest first (3.351 J5's balance sample), then rolling
            return dict(super().chassis(), vx=0.1 if self.time > 2.05 else 0.0)
    d = pr.h12_depth(_record(H, Rolling(on_slab), sc, pt), sc, 0.1)
    assert d["push_bound"]["applicable"] is False and d["pass"] is True


def test_drop_wheel_must_be_a_most_loaded_one(H):
    C, pr = H.common, H.protocol
    pt = _pt(H, compliance="compliant_1.5mm", com_x=0.02)              # the front axle loaded
    good = C.check_drop(pr.P, pt, {"p": 0.010, "wheel": "L0"})
    lighter = C.check_drop(pr.P, pt, {"p": 0.010, "wheel": "L2"})
    assert good[0] == [] and any("most-loaded" in e for e in lighter[0])


# -- amendment 13: the fixed run set (3.338.F) --------------------------------------------

def _core(H, p):
    return {a: p[a] for a in H.protocol.CORE_AXES}


def _write_pivot(H, env, plausible_ids, compliant, order=1):
    """A pivot record as protocol.main writes one (what plausible_points
    reads), over C.grid, the given core ids plausible; `order` -1 reverses
    its points."""
    pr, C = H.protocol, H.common
    g = C.grid(pr.P, pr.CORE_AXES, compliant=compliant)
    pts = [{"id": pr.core_id(p), "point": p, "plausible": pr.core_id(p) in plausible_ids}
           for p in g][::order]
    rec = {"quick": False, "params_fingerprint": C.params_fingerprint(pr.P), "points": pts,
           "runs": [{"metrics": {"contact_k": None}} for _ in pts]}
    f = env / "fake" / "pivot-default.json"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(rec) + "\n")
    return f


def _cost_model():
    """R1/amendment13_cost.py as a module (it reads its flags in main only)."""
    import importlib.util
    path = HARNESS.parent / "R1" / "amendment13_cost.py"
    saved = list(sys.argv)
    spec = importlib.util.spec_from_file_location("amendment13_cost", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert sys.argv == saved                     # importing it leaves argv alone
    return mod


def test_a13_condition_designs(H):
    pr = H.protocol
    pt = _pt(H)
    board = {"kind": "board", "floor": "carpet", "tilt": "level"}
    over = {"kind": "board", "floor": "hardwood", "tilt": "overhang"}
    carpet = {"kind": "step", "height": 0.006, "top": "carpet", "angle_deg": 0.0}
    assert len(pr._conditions("H3", board, pt)) == 27
    cov = pr._conditions("H3", board, pt, "cover")
    assert len(cov) == 9 and len(pr._conditions("H3", over, pt, "cover")) == 5
    axes = ("board_mass", "board_friction", "carpet_friction")
    corners = {tuple(c[a] for a in axes) for c in cov[:-1]}
    assert corners == {(m, f, c) for m in (1.5, 3.0) for f in (0.6, 1.5) for c in (1.0, 1.5)}
    assert tuple(cov[-1][a] for a in axes) == (1.8, 1.0, 1.25)          # the centre: middle values
    assert len(pr._conditions("H1", carpet, pt, "cover")) == 3          # d = 1: all three
    assert len(pr._conditions("H2", {"kind": "shag", "sink_mm": 5.0}, pt, "cover")) == 3
    cen = pr._conditions("H3", board, pt, "centre")
    assert len(cen) == 1 and tuple(cen[0][a] for a in axes) == (1.8, 1.0, 1.25)
    assert pr._conditions("H5", {"kind": "towel"}, pt, "cover") == [pt]  # no axis: one condition
    with pytest.raises(ValueError):
        pr._conditions("H3", board, pt, "corners")


def test_a13_anchors_are_the_stiff_end(H):
    pr, C = H.protocol, H.common
    g = C.grid(pr.P, pr.CORE_AXES, compliant=True)
    sel = pr.select_subset(g, g)
    assert [p["compliance"] for p in sel["anchors"]] == ["rigid", "compliant_1.5mm", "compliant_3mm"]
    for a in sel["anchors"]:
        assert (a["tau_max"], a["kv"], a["mass"], a["driven"], a["com_x"]) == (2.0, 50.0, 4.4, "all6", 0.02)
    assert sel["subset"][:3] == sel["anchors"]                          # S1 first
    assert sel["cover_count"] == 14 and len(sel["subset"]) == 16       # amendment 13: 14 on the full 324
    rigid = C.grid(pr.P, pr.CORE_AXES, compliant=False)
    s = pr.select_subset(rigid, rigid)
    assert len(s["anchors"]) == 2                                      # one compliance value: S1 = 2
    soft = s["anchors"][1]
    assert (soft["tau_max"], soft["kv"], soft["mass"], soft["driven"], soft["com_x"]) == \
        (0.5, 1.0, 3.9, "outer4", -0.02)
    # tau_max decides before kv: a set whose stiffest-kv point has a lower tau_max
    two = [dict(g[0], tau_max=1.0, kv=50.0), dict(g[0], tau_max=2.0, kv=1.0)]
    two = [p for p in g if any(_core(H, p) == _core(H, q) for q in two)]
    assert pr.select_subset(two, g)["anchors"][0]["tau_max"] == 2.0


def test_a13_cover_holds_every_pair_and_extreme(H):
    pr, C = H.protocol, H.common
    g = C.grid(pr.P, pr.CORE_AXES, compliant=True)
    rng = np.random.default_rng(13)
    for n in (5, 16, 17, 54, 122, 174, 324):
        for _ in range(4):
            pi = [g[i] for i in sorted(rng.choice(len(g), n, replace=False))]
            sel = pr.select_subset(pi, g)
            s = sel["subset"]
            need = set().union(*(pr._pairs(p) for p in pi))
            assert need <= set().union(*(pr._pairs(p) for p in s))
            for a in pr.CORE_AXES:                         # every value in Pi, so every extreme
                assert {p[a] for p in pi} <= {p[a] for p in s}
            want = n if n <= 16 else max(16, sel["cover_count"])
            assert len(s) == want and len({pr.core_id(p) for p in s}) == want
            roles = [sel["role"][pr.core_id(p)] for p in s]
            assert roles == sorted(roles, key=["anchor", "cover", "pad"].index)
            assert roles.count("anchor") == len(sel["anchors"])
            assert sel["cover_count"] == roles.count("anchor") + roles.count("cover")


def test_a13_padding_tie_breaks(H):
    pr, C = H.protocol, H.common
    g = C.grid(pr.P, pr.CORE_AXES, compliant=True)
    order = {pr.core_id(p): i for i, p in enumerate(g)}

    def pick(**kw):
        return next(p for p in g if all(p[k] == v for k, v in kw.items()))
    base = dict(mass=4.4, com_x=0.02, driven="all6", kv=50.0, tau_max=2.0, compliance="rigid")
    a = pick(**base)
    # 1. the smallest minimum shared count wins over C.grid order
    c_two = pick(**dict(base, mass=3.9, kv=1.0, tau_max=0.5, compliance="compliant_3mm"))  # shares 2
    c_one = pick(**dict(base, com_x=-0.02, driven="outer4", kv=1.0, tau_max=0.5,
                        compliance="compliant_3mm"))                                       # shares 1
    assert order[pr.core_id(c_two)] < order[pr.core_id(c_one)]       # grid order alone would differ
    assert pr._pad([a], [c_two, c_one], order, 2) == [c_one]
    # 2. equal minimum: the smallest sum over S wins
    b = pick(**dict(base, mass=3.9, com_x=-0.02, driven="outer4", kv=1.0, tau_max=0.5,
                    compliance="compliant_3mm"))                                          # shares 0 with a
    x = pick(**dict(base, mass=3.9, com_x=-0.02, driven="outer4", kv=1.0, tau_max=1.0,
                    compliance="compliant_1.5mm"))   # with a: 0; with b: 4 -> min 0, sum 4
    y = pick(**dict(base, mass=3.9, com_x=0.0, driven="outer4", kv=10.0, tau_max=1.0,
                    compliance="compliant_1.5mm"))   # with a: 0; with b: 2 -> min 0, sum 2
    assert [sum(x[k] == q[k] for k in pr.CORE_AXES) for q in (a, b)] == [0, 4]
    assert [sum(y[k] == q[k] for k in pr.CORE_AXES) for q in (a, b)] == [0, 2]
    first, second = sorted([x, y], key=lambda p: order[pr.core_id(p)])
    assert pr._pad([a, b], [first, second], order, 3) == [y]
    # 3. equal minimum and sum: C.grid order
    u = pick(**dict(base, com_x=0.0, kv=10.0, tau_max=1.0, compliance="compliant_1.5mm"))  # 2 with a
    v = pick(**dict(base, com_x=-0.02, kv=1.0, tau_max=0.5, compliance="compliant_1.5mm"))  # 2 with a
    early, late = sorted([u, v], key=lambda p: order[pr.core_id(p)])
    assert pr._pad([a], [late, early], order, 2) == [early]


def test_a13_subset_file_is_deterministic(H, env, tmp_path):
    pr, C = H.protocol, H.common
    g = C.grid(pr.P, pr.CORE_AXES, compliant=False)          # the fake has rigid contact only
    rng = np.random.default_rng(7)
    ids = {pr.core_id(g[i]) for i in rng.choice(len(g), 40, replace=False)}
    _write_pivot(H, env, ids, compliant=False)
    out = env / "fake" / "subset-default.json"
    texts = []
    for _ in range(2):                                        # two fresh processes
        subprocess.run([sys.executable, str(HARNESS / "protocol.py"), "fake", "subset"],
                       cwd=HARNESS, check=True, capture_output=True, text=True)
        texts.append(out.read_bytes())
    assert texts[0] == texts[1]
    doc = json.loads(texts[0])
    assert doc["n_plausible"] == 40 and doc["n_subset"] == 16 and doc["n_anchors"] == 2
    assert doc["pivot_sha256"] == pr._sha256_file(env / "fake" / "pivot-default.json")
    assert doc["params_fingerprint"] == C.params_fingerprint(pr.P)
    assert {r["role"] for r in doc["points"]} <= {"anchor", "cover", "pad"}
    _write_pivot(H, env, ids, compliant=False, order=-1)     # the record's points reversed
    subprocess.run([sys.executable, str(HARNESS / "protocol.py"), "fake", "subset"],
                   cwd=HARNESS, check=True, capture_output=True, text=True)
    rev = json.loads(out.read_text())
    assert rev["pivot_sha256"] != doc["pivot_sha256"]
    rev.pop("pivot_sha256"), doc.pop("pivot_sha256")
    assert rev == doc


def test_a13_subset_is_fixed_on_the_record(H, env):
    pr, C = H.protocol, H.common
    g = C.grid(pr.P, pr.CORE_AXES, compliant=False)
    ids = {pr.core_id(p) for p in g[:30]}
    piv = _write_pivot(H, env, ids, compliant=False)
    doc, sha = pr.subset_points("fake", "default", False)
    assert pr.load_subset("fake", "default", False) == (doc, sha)
    sub = pr.plausible_points("fake", "default", "subset", False)
    anc = pr.plausible_points("fake", "default", "anchors", False)
    assert len(sub) == 16 and len(anc) == 2 and all(p in sub for p in anc)
    # the same answer may be written again while scenes have run; a new one may not
    (env / "fake" / "H1-default.json").write_text(json.dumps({"plan": "amendmentx"}))
    _write_pivot(H, env, {pr.core_id(p) for p in g[:31]}, compliant=False)
    pr.subset_points("fake", "default", False)                # a frozen-plan record fixes nothing
    _write_pivot(H, env, ids, compliant=False)
    pr.subset_points("fake", "default", False)
    (env / "fake" / "H1-default.json").write_text(json.dumps({"plan": "amendment13"}))
    pr.subset_points("fake", "default", False)
    _write_pivot(H, env, {pr.core_id(p) for p in g[:31]}, compliant=False)
    with pytest.raises(SystemExit, match="another pivot record"):
        pr.load_subset("fake", "default", False)
    with pytest.raises(SystemExit, match="another pivot record"):
        pr.plausible_points("fake", "default", "subset", False)
    with pytest.raises(SystemExit, match="is fixed"):
        pr.subset_points("fake", "default", False)
    f = env / "fake" / "subset-default.json"
    (env / "fake" / "H3-default.json").write_text(json.dumps({"quick": True}))   # a smoke: no
    f.unlink()                                                # nor by deleting the file
    with pytest.raises(SystemExit, match="is fixed"):
        pr.subset_points("fake", "default", False)
    (env / "fake" / "H1-default.json").unlink()
    pr.subset_points("fake", "default", False)                # no scene result (a quick smoke aside)
    # a hand-edited subset is refused even on its own pivot record
    f = env / "fake" / "subset-default.json"
    d = json.loads(f.read_text())
    d["points"][-1]["role"] = "anchor"
    f.write_text(json.dumps(d, indent=1, sort_keys=True) + "\n")
    with pytest.raises(SystemExit, match="not amendment 13's answer"):
        pr.load_subset("fake", "default", False)
    piv.unlink()


@pytest.mark.parametrize("npi,ns1", [(122, 3), (174, 3), (54, 2)])
def test_a13_tier_counts_match_the_cost_model(H, npi, ns1):
    pr = H.protocol
    cm = _cost_model()
    n = {"A": npi, "B": 16, "C": ns1, "D": ns1}
    total = 0
    for name in cm.SCENES:
        got = pr.a13_counts(name, n)
        want = {t: f(name) for t, f in (("A", cm.tier_a), ("B", cm.tier_b), ("C", cm.tier_c),
                                        ("D", cm.tier_d))}
        want = {t: cm.cost(items)[0] * n[t] for t, items in want.items()}
        if name == "H0":
            want["A"] += cm.h0(npi)[0]
        assert got == want, name
        total += sum(got.values())
    assert total == {122: 34706, 174: 36474}.get(npi, total)   # the section's table


def test_a13_runs_each_start_once(H):
    pr, C = H.protocol, H.common
    g = C.grid(pr.P, pr.CORE_AXES, compliant=True)
    rng = np.random.default_rng(3)
    pi = [g[i] for i in sorted(rng.choice(len(g), 122, replace=False))]
    sel = pr.select_subset(pi, g)
    sets = {"A": sel["pi"], "B": sel["subset"], "C": sel["anchors"], "D": sel["anchors"]}
    n = {t: len(v) for t, v in sets.items()}
    for name in pr.S.SCENES:
        jobs = pr.a13_jobs(name, sets)
        keys = [(json.dumps(j["case"], sort_keys=True), j["pid"], j["speed"], j["angle"], j["seed"])
                for j in jobs]
        assert len(keys) == len(set(keys)), name
        ran = pr.a13_job_records(name, jobs, n["A"])
        asked = sum(pr.a13_counts(name, n).values())
        assert ran <= asked, name
        if name in ("H8", "H9"):                     # tier A's forward runs at S1 meet tier C's
            assert ran < asked
    j = next(j for j in pr.a13_jobs("H9", sets) if j["core"] == pr.core_id(sets["C"][0]))
    assert j["modes"]["forward"] == {"A", "C"} and j["modes"]["pivot"] == {"C"}


def test_h4_runs_its_pens_at_45_and_90(H, monkeypatch):
    pr = H.protocol
    seen = []

    def fake_runs(Sim, variant, scene, pt, pid, seed, v, ang, sl, quick, **kw):
        seen.append((scene.case.get("kind"), scene.case.get("angle_deg"), ang))
        return []
    monkeypatch.setattr(pr, "_scene_runs", fake_runs)
    monkeypatch.setattr(pr, "judge", lambda name, runs, pts: {})
    pr.t_scene(H.fake_adapter.Sim, "default", "H4", [_pt(H)], quick=True)
    assert {a for k, a, _ in seen if k == "pen"} == {0.0, 45.0, 90.0}
    assert {ang for k, _, ang in seen if k == "ball"} == {0.0, 30.0}
    seen.clear()
    pr.t_scene(H.fake_adapter.Sim, "default", "H1", [_pt(H)], quick=True)
    assert {a for k, a, _ in seen if k == "step"} == {0.0, 30.0}
    pens = {i["case"]["angle_deg"] for i in pr.a13_tiers("H4") if i["tier"] == "C"
            and i["case"]["kind"] == "pen"}
    assert pens == {0.0, 45.0, 90.0}


def _cov(subset, pi):
    t = {"points": subset, "of_pi": pi, "point_set": "S", "conditions": {"kind=x": 1},
         "speeds": [0.1], "angles": [0.0], "seeds": 5, "modes": ["forward"], "records": 10}
    return {"plan": "amendment13", "pi": pi, "subset": subset, "anchors": 3,
            "tiers": {"A": dict(t, points=pi, point_set="Pi"), "B": t}}


def test_a13_a_j_not_met_on_the_subset_is_pending(H):
    pr = H.protocol
    bars = {"H1.J.edge12": {"kind": "J", "pass": False, "points_met": []},
            "H12.depth": {"kind": "gate", "pass": True}, "E2": {"kind": "gate", "pass": True},
            "H8.J.highcentre": {"kind": "J", "pass": True}}
    pr.a13_scope("H1", bars, _cov(16, 122))
    j = bars["H1.J.edge12"]
    assert j["pass"] is None and j["not_met_subset"] and j["scope"] == "run_set"
    assert "16 of 122" in j["value"] and j["coverage"]["tiers"] == ["B"]   # _cov has no tier C
    assert bars["H12.depth"]["scope"] == "run_set" and bars["E2"]["scope"] == "full"
    assert bars["H8.J.highcentre"]["scope"] == "full"
    assert all("coverage" in b and "scope" in b for b in bars.values())
    assert pr._gate_pass(list(bars.values())) is None          # never a pass ...
    bars["H12.depth"]["pass"] = False
    assert pr._gate_pass(list(bars.values())) is False         # ... and a failure still fails
    whole = {"H1.J.edge12": {"kind": "J", "pass": False, "points_met": []}}
    pr.a13_scope("H1", whole, _cov(12, 12))                    # S = Pi: final
    assert whole["H1.J.edge12"]["pass"] is False and "not_met_subset" not in whole["H1.J.edge12"]
    assert whole["H1.J.edge12"]["scope"] == "full"
    h0 = {"H12.park": {"kind": "gate", "pass": True}}
    pr.a13_scope("H0", h0, _cov(16, 122))
    assert h0["H12.park"]["scope"] == "full"
    met = {"H3.J.board": {"kind": "J", "pass": True, "points_met": ["x"]}}
    cov = _cov(16, 122)
    cov["tiers"]["C"] = dict(cov["tiers"]["B"], points=3, point_set="S1")
    pr.a13_scope("H3", met, cov)                               # met at a point of S: final
    assert met["H3.J.board"]["pass"] is True and met["H3.J.board"]["scope"] == "full"
    assert met["H3.J.board"]["coverage"]["tiers"] == ["B", "C"]   # the anchors' runs count too
    small = {"H3.J.board": {"kind": "J", "pass": False}}
    pr.a13_scope("H3", small, _cov(12, 12))                    # |Pi| <= 16: a final false
    assert small["H3.J.board"]["pass"] is False and small["H3.J.board"]["scope"] == "full"


def test_a13_page_shows_pending_and_run_set(H):
    sys.path.insert(0, str(HARNESS))
    import results_page as rp
    rec = {"quick": False}
    pend = {"kind": "J", "pass": None, "not_met_subset": True,
            "value": "NOT MET on R1's subset (16 of 122)", "coverage": {"text": "tier B: 16 of 122"}}
    c = rp.bar_cell("mujoco", "H1.J.edge12", [("default", rec, pend)])
    assert c.state == "pending" and "PENDING" in c.text and "16 of 122" in c.text
    ok = {"kind": "gate", "pass": True, "scope": "run_set", "coverage": {"text": "tier B ..."}}
    c = rp.bar_cell("mujoco", "H12.depth", [("default", rec, ok)])
    assert c.state == "met" and "met on R1's run set" in c.text and "coverage: tier B" in c.text
    assert "td.pending" in rp.CSS
    met = {"kind": "J", "pass": True, "scope": "full"}
    c = rp.bar_cell("drake", "H3.J.board", [("point", rec, met), ("hydroelastic", rec, pend)])
    assert c.state == "pending"                                # never green while a variant is pending


def test_a13_pending_never_puts_an_engine_out(H, tmp_path):
    """The ruling (a): a pending J gives the record null, the page's PENDING
    text, and a mechanical verdict that is not 'out'."""
    pr = H.protocol
    sys.path.insert(0, str(HARNESS))
    import results_page as rp
    bars = {"H1.J.edge12": {"kind": "J", "pass": False, "points_met": []},
            "H12.blowup": {"kind": "gate", "pass": True}}
    pr.a13_scope("H1", bars, _cov(16, 122))
    assert pr._gate_pass(list(bars.values())) is None
    rd = tmp_path / "R1"
    (rd / "results" / "mujoco").mkdir(parents=True)
    rec = {"schema": "r1/1", "round": "R1", "engine": "mujoco", "variant": "default", "test": "H1",
           "commit": "0" * 12, "params_fingerprint": "f", "settings": {}, "dt": 0.0001,
           "quick": False, "timed": False, "points": [], "runs": [], "bars": bars,
           "pass": pr._gate_pass(list(bars.values())), "plan": "amendment13",
           "coverage": {"plan": "amendment13"}}
    (rd / "results" / "mujoco" / "H1-default.json").write_text(json.dumps(rec))
    html = rp.build(rd, engines=("mujoco",))
    assert "PENDING" in html and ("NOT MET on R1&#x27;s subset (16 of 122)" in html
                                  or "NOT MET on R1's subset (16 of 122)" in html)
    verdict = html.split("verdict (by the rule)")[1].split("</tr>")[0]
    assert "out (" not in verdict and "pending: 1 J" in verdict


def test_a13_scene_record_on_the_fake(H, env):
    pr, C = H.protocol, H.common
    g = C.grid(pr.P, pr.CORE_AXES, compliant=False)
    pi = [p for p in g if p["kv"] == 10.0 and p["tau_max"] == 1.0 and p["com_x"] == 0.0
          and p["driven"] == "all6"]                                  # 2 points (the masses)
    sets = {"A": pi, "B": pi, "C": pi[-1:], "D": pi[-1:]}
    with pytest.raises(SystemExit, match="quick"):
        pr.t_scene(H.fake_adapter.Sim, "default", "H9", pi, quick=True, plan=pr.A13, sets=sets)
    res = pr.t_scene(H.fake_adapter.Sim, "default", "H9", pi, sl=pr.sensor_layer(), plan=pr.A13,
                     sets=sets, subset={"subset_sha256": "x" * 64})
    assert res["plan"] == "amendment13"
    runs = res["runs"]
    assert all(r["tiers"] for r in runs)
    both = [r for r in runs if r["phase"] == 2 and r["metrics"]["mode"] == "forward"
            and r["tiers"] == ["A", "C"]]
    assert len(both) == 5                                           # S1's forward runs, once each
    assert {tuple(r["tiers"]) for r in runs if r["phase"] == 1} == {("D",)}
    assert len([r for r in runs if r["phase"] == 1]) == 2           # seeds 0 and 1
    assert pr.a13_job_records("H9", pr.a13_jobs("H9", sets), 2) == len(runs)
    cov = res["coverage"]
    assert cov["pi"] == 2 and cov["subset"] == 2 and cov["anchors"] == 1
    assert cov["tiers"]["A"]["records"] == 2 * 5 * 2 and cov["subset_sha256"] == "x" * 64
    for b in res["bars"].values():
        assert b["scope"] in ("full", "run_set") and "coverage" in b
    assert res["bars"]["H9.J"]["scope"] == "full"
    rec = {"schema": "r1/1", "round": "R1", "engine": "fake", "variant": "default", "test": "H9",
           "params_fingerprint": "x", "settings": {}, "dt": 0.002, "quick": False, "timed": False,
           **{k: res[k] for k in ("points", "runs", "bars", "pass", "plan", "coverage")}}
    assert C.validate(pr._plain(rec), C.load_schema()) == []


def test_a13_cli_refusals_and_hold_at_s(H, env, monkeypatch, tmp_path):
    pr, C = H.protocol, H.common
    for argv in (["fake", "H1", "--plan", "a13", "--quick"],
                 ["fake", "H1", "--plan", "a13", "--points", "all"],
                 ["fake", "e1", "--plan", "a13"]):
        with pytest.raises(SystemExit):
            pr.main(argv)
    with pytest.raises(SystemExit, match="no subset"):
        pr.main(["fake", "H9", "--plan", "a13"])
    g = C.grid(pr.P, pr.CORE_AXES, compliant=False)
    _write_pivot(H, env, {pr.core_id(p) for p in g[:40]}, compliant=False)
    pr.subset_points("fake", "default", False)
    seen = {}

    def hold(Sim, variant, points, **kw):
        seen["n"] = len(points)
        return {"points": [], "runs": [], "bars": {"H1.R.hold_speed": {"kind": "R", "pass": None}},
                "pass": None}
    monkeypatch.setattr(pr, "t_hold", hold)
    out = tmp_path / "hold.json"
    pr.main(["fake", "hold", "--plan", "a13", "--out", str(out)])
    rec = json.loads(out.read_text())
    assert seen["n"] == 16 and rec["plan"] == "amendment13" and rec["coverage"]["subset"] == 16
    assert rec["bars"]["H1.R.hold_speed"]["scope"] == "run_set"
    for extra in (["--quick", "--tests", "H9"], ["--tests", "pivot,H9"]):
        r = subprocess.run([sys.executable, str(HARNESS / "run_r1.py"), "fake", "--plan", "a13",
                            *extra], cwd=HARNESS, capture_output=True, text=True)
        assert r.returncode != 0 and "--plan a13" in r.stderr
    g_rec = pr.t_scene(H.fake_adapter.Sim, "default", "G", [], plan=pr.A13,
                       sets={"A": g[:2], "B": g[:2], "C": g[:1], "D": g[:1]})
    assert g_rec["runs"] == [] and g_rec["bars"] == {} and g_rec["pass"] is None


# -- 3.338.G: shards under --plan a13 -------------------------------------------------------

def _h(*xs) -> int:
    import hashlib
    return int(hashlib.sha256(repr(xs).encode()).hexdigest()[:8], 16)


def _stub_runs(Sim, variant, scene, pt, pid, seed, v, ang, sl, quick, modes=("forward",),
               with_phase1=True):
    """A deterministic stand-in for _scene_runs: every metric judge() reads,
    varied by the start, so the bars differ across points and seeds."""
    base = {"scene": scene.name, "case": scene.case, "point_id": pid, "seed": seed, "speed": v,
            "angle_deg": ang if "angle_deg" not in scene.case else scene.case["angle_deg"]}
    dep = {"pass": True, "max_mm": 0.1, "max_beyond_mm": 0.0, "static_deflection_mm": 0.0,
           "unverified": []}
    sig = {"ok": True, "torque_every_step": True, "rate_hz": 20}
    if scene.name == "H11":
        return [dict(base, phase="drive", blowup=False, metrics={"h12_depth": dep}, signals=sig)]
    out = []
    if with_phase1:
        out.append(dict(base, phase=1, blowup=False, metrics={"signals_ok": True, "h12_depth": dep}))
    for mode in modes:
        h = _h(pid, seed, v, ang, mode, json.dumps(scene.case, sort_keys=True))
        m = {"mode": mode, "h12_depth": dep, "crossed": h % 3 != 0, "held_s": (h % 7) / 7,
             "nose_up_deg": (h % 90) / 10, "stall": h % 2 == 0, "stall_slip": 0.85,
             "stall_nose_up_deg": 1.5, "bodies": {}, "on_shoe": h % 5 == 0,
             "first_contact": {"board": {"part": "deck" if h % 4 else "nose"}},
             "wedged": h % 3 == 1, "min_normal_share": {"L0": (h % 20) / 100},
             "fell": True, "advance_10s_m": (h % 9) / 10, "push_slip": (h % 10) / 10}
        out.append(dict(base, phase=2, blowup=False, max_depth_mm=0.1, max_depth_beyond_mm=0.0,
                        static_deflection_mm=0.0, metrics=m, signals=sig))
        if mode == "forward":
            out.append(dict(base, phase=3, blowup=False, max_depth_mm=0.1, max_depth_beyond_mm=0.0,
                            static_deflection_mm=0.0, signals={"ok": True},
                            metrics={"back_m": 0.3, "freed": h % 11 != 0, "dragged_m": {},
                                     "holding_contacts": [], "samples": 10, "h12_depth": dep}))
    return out


def _stub_h0(Sim, variant, points, quick):
    out = []
    for core in points:
        for mu in (0.3, 0.7):
            pid = H_C.point_id(dict(core, floor_friction=mu))
            out.append({"scene": "H0", "case": {"layout": "open"}, "point_id": pid, "seed": 0,
                        "phase": "brake", "speed": 0.2, "blowup": False,
                        "metrics": {"stop_m": 0.1 + mu, "floor_m": 0.05, "v_at_cut": 0.2,
                                    "friction": mu}})
        out.append({"scene": "H0", "case": {"layout": "open"}, "point_id": H_C.point_id(core),
                    "seed": 0, "phase": "park", "blowup": False,
                    "metrics": {"drift_mm": 0.5, "park_s": 60.0}})
    return out


H_C = None


def _g_sets(H):
    pr, C = H.protocol, H.common
    g = C.grid(pr.P, pr.CORE_AXES, compliant=True)
    rng = np.random.default_rng(31)
    pi = [g[i] for i in sorted(rng.choice(len(g), 20, replace=False))]
    sel = pr.select_subset(pi, g)
    sel["subset"] = sel["subset"][:5]            # small S and S1 keep the stub fast
    return {"A": sel["pi"][:6], "B": sel["subset"], "C": sel["anchors"][:1], "D": sel["anchors"][:1]}


def _shard_doc(H, name, res, i, started="2026-12-05T00:00:0%dZ"):
    pr = H.protocol
    return {"schema": pr.SHARD_SCHEMA, "engine": "fake", "variant": "default", "test": name,
            "commit": pr._commit(), "params_fingerprint": H.common.params_fingerprint(pr.P),
            "settings": {"dt": 0.002}, "dt": 0.002, "adapter_source": "a" * 12,
            "harness_source": pr.harness_source(), "plan": pr.A13,
            "coverage": res["coverage"], "notes": pr._record_notes({}),
            "started_utc": started % (i % 10), "wall_s": 1.0 + i, "shard": res["shard"],
            "done": json.loads(json.dumps(pr._plain(res["done"])))}


@pytest.fixture()
def stubbed(H, monkeypatch):
    global H_C
    H_C = H.common
    monkeypatch.setattr(H.protocol, "_scene_runs", _stub_runs)
    monkeypatch.setattr(H.protocol, "_h0_runs", _stub_h0)
    return H


@pytest.mark.parametrize("name", ["H3", "H9", "H0"])
def test_g1_merged_record_equals_unsharded(stubbed, name):
    H = stubbed
    pr = H.protocol
    sets = _g_sets(H)
    prov = {"subset_sha256": "s" * 64, "pivot_sha256": "p" * 64, "cover_count": 14}
    whole = pr._t_scene_a13(H.fake_adapter.Sim, "default", name, sets, None, prov)
    ref = pr._plain(pr._record("fake", "default", name, whole, pr._commit(), {"dt": 0.002}, 0.002,
                               False, "2026-12-05T00:00:00Z", 5.0, pr._record_notes(whole)))
    assert ref["runs"] and ref["bars"]
    if name == "H3":                              # conditions at corners plus centre ran
        assert len({r["point_id"] for r in ref["runs"]}) > len(sets["B"])
    for n in (1, 2, 4, 7):
        docs = [_shard_doc(H, name, pr._t_scene_a13(H.fake_adapter.Sim, "default", name, sets,
                                                    None, prov, shard=(i, n)), i)
                for i in range(n)]
        merged = pr._plain(pr.merge_shards(docs[::-1]))           # any order of files
        for k in set(ref) | set(merged):
            if k in ("started_utc", "wall_s"):
                continue
            if k == "notes":
                assert merged[k][:-1] == ref[k] and f"merged from {n} shards" in merged[k][-1]
                continue
            assert merged[k] == ref[k], (name, n, k)
        assert merged["wall_s"] == sum(1.0 + i for i in range(n))


def test_g2_merge_refuses_missing_duplicate_and_foreign(stubbed):
    H = stubbed
    pr = H.protocol
    sets = _g_sets(H)
    prov = {"subset_sha256": "s" * 64, "pivot_sha256": "p" * 64, "cover_count": 14}
    docs = [_shard_doc(H, "H9", pr._t_scene_a13(H.fake_adapter.Sim, "default", "H9", sets, None,
                                                 prov, shard=(i, 3)), i) for i in range(3)]
    pr.merge_shards(docs)
    with pytest.raises(SystemExit, match="missing"):
        pr.merge_shards(docs[:2])
    with pytest.raises(SystemExit, match="duplicated"):
        pr.merge_shards([docs[0], docs[1], docs[1]])
    import copy
    for field, change in [("commit", "d" * 40), ("params_fingerprint", "x"), ("plan", "frozen"),
                          ("harness_source", "1" * 12),
                          ("adapter_source", "b" * 12), ("settings", {"dt": 0.001}),
                          ("test", "H8"), ("variant", "point")]:
        bad = copy.deepcopy(docs)
        bad[1][field] = change
        with pytest.raises(SystemExit, match="foreign"):
            pr.merge_shards(bad)
    for key in ("subset_sha256", "pivot_sha256"):
        bad = copy.deepcopy(docs)
        bad[2]["coverage"][key] = "0" * 64
        with pytest.raises(SystemExit, match="foreign"):
            pr.merge_shards(bad)
    other = [_shard_doc(H, "H9", pr._t_scene_a13(H.fake_adapter.Sim, "default", "H9", sets, None,
                                                  prov, shard=(i, 2)), i) for i in range(2)]
    with pytest.raises(SystemExit, match="different splits"):
        pr.merge_shards([docs[0], docs[1], other[1]])
    bad = copy.deepcopy(docs)
    bad[1]["done"].append(bad[0]["done"].pop())                  # a unit in the wrong shard
    with pytest.raises(SystemExit, match="another shard's unit"):
        pr.merge_shards(bad)
    bad = copy.deepcopy(docs)
    bad[0]["done"].pop()
    with pytest.raises(SystemExit, match="exactly once"):
        pr.merge_shards(bad)
    with pytest.raises(SystemExit, match="not a shard"):
        pr.merge_shards([dict(docs[0], schema="r1/1")] + docs[1:])
    with pytest.raises(SystemExit, match="damaged"):
        pr.merge_shards([{k: v for k, v in docs[0].items() if k != "done"}] + docs[1:])
    for damage in (lambda d: d["shard"].update(n="3"), lambda d: d.update(shard=3),
                   lambda d: d["done"][0].update(k=None), lambda d: d.update(wall_s="1"),
                   lambda d: d["done"].append(7), lambda d: d["done"][0].update(key=[1, 2]),
                   lambda d: d["shard"].update(i=9), lambda d: d.update(wall_s=True),
                   lambda d: d["shard"].update(units=-1), lambda d: d.update(wall_s=float("nan")),
                   lambda d: d["done"][0]["runs"].append(7)):
        bad = copy.deepcopy(docs)
        damage(bad[0])
        with pytest.raises(SystemExit, match="damaged"):
            pr.merge_shards(bad)
    other_code = [dict(d, harness_source="0" * 12) for d in docs]  # consistent, not this harness
    with pytest.raises(SystemExit, match="merge where they ran"):
        pr.merge_shards(other_code)
    pr.merge_shards([dict(d, commit="d" * 40) for d in docs])     # a moved HEAD, same code: fine
    bad = copy.deepcopy(docs)
    bad[1]["done"][0]["key"] = bad[0]["done"][0]["key"]          # one start under two indices
    with pytest.raises(SystemExit, match="twice"):
        pr.merge_shards(bad)


def test_g3_shard_units_are_deterministic_and_partition(H):
    pr = H.protocol
    code = textwrap.dedent(f'''
        import json, sys
        sys.path.insert(0, {str(HARNESS)!r})
        import numpy as np, protocol as pr, common as C
        g = C.grid(pr.P, pr.CORE_AXES, compliant=True)
        rng = np.random.default_rng(31)
        pi = [g[i] for i in sorted(rng.choice(len(g), 20, replace=False))]
        sel = pr.select_subset(pi, g)
        sets = {{"A": sel["pi"], "B": sel["subset"], "C": sel["anchors"], "D": sel["anchors"]}}
        out = {{}}
        for name in ("H3", "H0"):
            u = pr.a13_units(name, sets)
            out[name] = [[pr.unit_key(x) for x in u if x["k"] % 4 == i] for i in range(4)]
        print(json.dumps(out))
    ''')
    runs = [subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True,
                           env=dict(os.environ, PYTHONHASHSEED=str(seed))).stdout
            for seed in (1, 2)]
    assert runs[0] == runs[1]
    parts = json.loads(runs[0])
    g = H.common.grid(pr.P, pr.CORE_AXES, compliant=True)
    rng = np.random.default_rng(31)
    pi = [g[i] for i in sorted(rng.choice(len(g), 20, replace=False))]
    sel = pr.select_subset(pi, g)
    sets = {"A": sel["pi"], "B": sel["subset"], "C": sel["anchors"], "D": sel["anchors"]}
    for name, shards in parts.items():
        flat = [k for s in shards for k in s]
        assert len(flat) == len(set(flat))                       # disjoint
        assert all(shards)
        assert sorted(flat) == sorted(pr.unit_key(u) for u in pr.a13_units(name, sets))   # whole


def test_g4_shard_refusals_and_unsharded_unchanged(H, env, tmp_path):
    pr = H.protocol
    for argv in (["fake", "H9", "--shard", "0/2", "--out", str(tmp_path / "x")],          # no a13
                 ["fake", "hold", "--plan", "a13", "--shard", "0/2", "--out", str(tmp_path / "x")],
                 ["fake", "e1", "--plan", "a13", "--shard", "0/2", "--out", str(tmp_path / "x")],
                 ["fake", "H9", "--plan", "a13", "--shard", "0/2"],                      # no --out
                 ["fake", "H9", "--plan", "a13", "--shard", "2/2", "--out", str(tmp_path / "x")],
                 ["fake", "H9", "--plan", "a13", "--shard", "x", "--out", str(tmp_path / "x")],
                 ["fake", "H9", "--plan", "a13", "--quick", "--shard", "0/2",
                  "--out", str(tmp_path / "x")]):
        with pytest.raises(SystemExit):
            pr.main(argv)
    for extra in (["--shard", "0/2", "--tests", "H9"],                     # no --plan a13
                  ["--plan", "a13", "--shard", "0/2"],                     # no --tests
                  ["--plan", "a13", "--shard", "3/2", "--tests", "H9"],
                  ["--plan", "a13", "--shard", "0/2", "--tests", "H9,hold"]):
        r = subprocess.run([sys.executable, str(HARNESS / "run_r1.py"), "fake", *extra],
                           cwd=HARNESS, capture_output=True, text=True)
        assert r.returncode != 0 and "--shard" in r.stderr, extra
    sch = json.loads((HARNESS / "schema.json").read_text())
    assert "shard" not in sch["properties"]                     # the record format is unchanged


def test_g_end_to_end_on_the_fake(H, env, tmp_path):
    """Two shards of H9 run as separate processes, merged, against one
    unsharded process: the same record but for the named fields."""
    pr, C = H.protocol, H.common
    g = C.grid(pr.P, pr.CORE_AXES, compliant=False)
    ids = {pr.core_id(p) for p in g if p["kv"] == 10.0 and p["tau_max"] == 1.0
           and p["com_x"] == 0.0}                                   # 4 points: S = Pi
    _write_pivot(H, env, ids, compliant=False)
    subprocess.run([sys.executable, str(HARNESS / "protocol.py"), "fake", "subset"], cwd=HARNESS,
                   check=True, capture_output=True)
    py = [sys.executable, str(HARNESS / "protocol.py")]
    (tmp_path / "w" / "fake").mkdir(parents=True)
    (tmp_path / "m" / "fake").mkdir(parents=True)
    whole = tmp_path / "w" / "fake" / "H9-default.json"
    subprocess.run(py + ["fake", "H9", "--plan", "a13", "--out", str(whole)], cwd=HARNESS,
                   check=True, capture_output=True)
    parts = []
    for i in range(2):
        f = tmp_path / f"H9-default.s{i}of2.shard"
        subprocess.run(py + ["fake", "H9", "--plan", "a13", "--shard", f"{i}/2", "--out", str(f)],
                       cwd=HARNESS, check=True, capture_output=True)
        parts.append(str(f))
    merged = tmp_path / "m" / "fake" / "H9-default.json"
    stale = [tmp_path / "m" / "fake" / "H9-default.s1of2.error.json",
             tmp_path / "m" / "fake" / "H9-default.error.json"]
    for f in stale:
        f.write_text("{}")
    for wrong in (tmp_path / "m" / "fake" / "H1-default.json", tmp_path / "m" / "H9-default.json"):
        r = subprocess.run(py + ["merge-shards", "--out", str(wrong), *parts], cwd=HARNESS,
                           capture_output=True, text=True)
        assert r.returncode != 0 and "--out must be" in r.stderr
    subprocess.run(py + ["merge-shards", "--out", str(merged), *parts], cwd=HARNESS, check=True,
                   capture_output=True)
    assert not any(f.exists() for f in stale)                   # the merged record supersedes them
    a, b = json.loads(whole.read_text()), json.loads(merged.read_text())
    assert a["runs"] and C.validate(b, C.load_schema()) == []
    for k in set(a) | set(b):
        if k in ("started_utc", "wall_s"):
            continue
        if k == "notes":
            assert b[k][:-1] == a[k]
            continue
        assert a[k] == b[k], k
    with pytest.raises(SystemExit, match="is fixed"):            # a shard fixes the subset
        _write_pivot(H, env, {pr.core_id(p) for p in g[:30]}, compliant=False)
        (env / "fake" / Path(parts[0]).name).write_text(Path(parts[0]).read_text())
        pr.subset_points("fake", "default", False)


def test_cal_save_is_safe_for_parallel_writers(H, tmp_path):
    """Shards calibrate in parallel (3.338.G): two processes saving into one
    cache never crash on a shared temporary file and leave a whole cache."""
    code = textwrap.dedent(f'''
        import sys
        sys.path.insert(0, {str(HARNESS)!r})
        import common as C
        from pathlib import Path
        P = C.params(); f = Path(sys.argv[1]); me = sys.argv[2]
        for i in range(40):
            t = C.cal_load(f, P, None, "default")
            t[f"{{me}}-{{i}}"] = i
            C.cal_save(f, P, t, None, "default")
    ''')
    f = tmp_path / "cal-default.json"
    procs = [subprocess.Popen([sys.executable, "-c", code, str(f), w]) for w in ("a", "b")]
    assert all(p.wait(timeout=120) == 0 for p in procs)
    table = json.loads(f.read_text())
    assert all(f"{w}-{i}" in table for w in ("a", "b") for i in range(40))   # nothing lost
    assert not list(tmp_path.glob("*.tmp"))
    sys.path.insert(0, str(HARNESS))
    C = H.common
    P = C.params()
    t = C.cal_load(f, P, None, "default")                   # a prune is written back ...
    del t["a-0"]
    t["c-0"] = 1
    other = C.cal_load(f, P, None, "default")               # ... while another writer adds
    other["d-0"] = 2
    other["c-0"] = 9                                        # and wins a key both wrote first
    C.cal_save(f, P, other, None, "default")
    C.cal_save(f, P, t, None, "default")
    final = C.cal_load(f, P, None, "default")
    assert "a-0" not in final and final["d-0"] == 2 and final["c-0"] == 9 and "b-39" in final
    # a table saved twice keeps another writer's keys; another writer's prune holds
    x, y = C.cal_load(f, P, None, "default"), C.cal_load(f, P, None, "default")
    y["y-1"] = 1
    C.cal_save(f, P, y, None, "default")
    x["x-1"] = 1
    C.cal_save(f, P, x, None, "default")
    x["x-2"] = 2
    C.cal_save(f, P, x, None, "default")                     # x's second save
    y2 = C.cal_load(f, P, None, "default")
    assert {"y-1", "x-1", "x-2"} <= set(y2)
    del y2["b-5"]                                           # y prunes; x still holds b-5 unchanged
    C.cal_save(f, P, y2, None, "default")
    x["x-3"] = 3
    C.cal_save(f, P, x, None, "default")
    assert "b-5" not in C.cal_load(f, P, None, "default")
    assert "y-1" not in x                                   # the caller's table is never changed
    n0 = len(x)
    C.cal_save(f, P, x, None, "default")
    assert len(x) == n0                                     # no _params added to the caller's table
    f.write_text("{trunc")                                  # unreadable: the table goes whole
    x["x-4"] = 4
    C.cal_save(f, P, x, None, "default")
    assert {"x-1", "x-2", "x-3", "x-4", "b-6"} <= set(C.cal_load(f, P, None, "default"))
    plain = C.CalTable({"only": 1})                         # built directly: written whole
    C.cal_save(f, P, plain, None, "default")
    assert set(C.cal_load(f, P, None, "default")) == {"only", "_params"}


# -- 3.351: the judge fixes J1-J5, each with its power (a real defect still fails) ---------

def _seq(rows):
    """A contacts() callable: rows[i] is the list for the i-th step (the last repeats)."""
    state = {"i": 0}

    def f(sim):
        i = min(state["i"], len(rows) - 1)
        state["i"] += 1
        return rows[i]
    return f


def _cn(a, b, depth, force, normal=(0.0, 0.0, 1.0)):
    return dict(_contact(a, b, depth, force), normal=tuple(normal))


def _wf(H, depths, forces, scene_name="H1", case=None, normal=(0.0, 0.0, 1.0), speed=0.3):
    """H12 on a compliant run whose only judged pair is L0 on the floor."""
    pr, S = H.protocol, H.scenes
    pt = _pt(H, compliance="compliant_3mm")
    sc = S.build(scene_name, pr.P, pt, case or {"kind": "step", "height": 0.012, "top": "hardwood",
                                                "angle_deg": 0.0})
    rows = [[_cn("rover/L0", "floor", d, f, normal)] for d, f in zip(depths, forces)]

    class Damped(_Contacts):
        drop_zeta = 0.3                     # the adapter's implied zeta (amendment 10's drop)
    rec = _record(H, Damped(_seq(rows)), sc, pt, steps=len(rows))
    return pr.h12_depth(rec, sc, speed), pr.C.contact_k(pr.P, pt)


def test_j4_damping_credit_clears_an_unloading_tyre(H):
    """3.351 J4(a)'s mechanism: loaded to 5 mm on a linear spring, then
    unloading at 0.2 m/s with F_n read as 0 (a damped contact at the
    adapter's zeta 0.3): amendment 9 reads 4.6 mm of penetration; the
    damping-aware residual clears it. Without a recorded zeta, no credit."""
    k = H.common.contact_k(H.protocol.P, _pt(H, compliance="compliant_3mm"))
    loaded = [(0.005, k * 0.005)] * 10
    unload = [(0.005 - 0.0004 * (i + 1), 0.0) for i in range(5)]      # 0.4 mm / 2 ms
    d, _ = _wf(H, *zip(*(loaded + unload)))
    assert d["a9"]["wheel_floor_judged_mm"] > 4.0 and d["a9"]["wheel_floor_pass"] is False
    assert d["wheel_floor_judged_mm"] < 3.0 and d["wheel_floor_pass"]
    assert d["zeta"] == 0.3
    # at a slower unloading the zeta-0.3 credit is too small, and it fails
    slow = [(0.005 - 0.0001 * (i + 1), 0.0) for i in range(5)]
    d, _ = _wf(H, *zip(*(loaded + slow)))
    assert not d["wheel_floor_pass"]


def test_j4_keeps_its_power(H):
    """3.351 J4(b): a static penetration, a loading one, a side contact and a
    tunnel being exited each still fail H12's 3 mm wheel-floor clause."""
    static, _ = _wf(H, [0.005] * 20, [0.0] * 20)
    assert not static["wheel_floor_pass"]
    loading, _ = _wf(H, [0.001 + 0.0003 * i for i in range(20)], [0.0] * 20)
    assert not loading["wheel_floor_pass"]
    # a side contact (normal along the axle, the chassis' y) at 41 mm, rebounding
    k = H.common.contact_k(H.protocol.P, _pt(H, compliance="compliant_3mm"))
    side_d = [0.041] * 5 + [0.041 - 0.001 * i for i in range(1, 6)]
    side_f = [k * 0.041] * 5 + [0.0] * 5
    side, _ = _wf(H, side_d, side_f, normal=(0.0, 1.0, 0.0))
    assert not side["wheel_floor_pass"]
    assert side["wheel_floor_contact"]["judged_by"].startswith("a9")
    # a tunnel being exited: deep, unloading fast, never backed by force
    tunnel, _ = _wf(H, [0.006 - 0.0002 * i for i in range(10)], [0.0] * 10)
    assert not tunnel["wheel_floor_pass"]


def test_j4_a_wheels_patch_shares_one_deflection(H):
    """3.351 J4: a wheel on a thin sheet touches the sheet and the floor in one
    patch; the tyre's deflection is its whole load's, not one pair's."""
    pr, S, C = H.protocol, H.scenes, H.common
    pt = _pt(H, compliance="compliant_3mm")
    k = C.contact_k(pr.P, pt)
    sc = S.build("H7", pr.P, pt, {"kind": "sheet"})
    both = [_cn("rover/L0", "sheet", 0.0047, 0.0), _cn("rover/L0", "floor", 0.0042, k * 0.0046)]
    rec = _record(H, _Contacts(both), sc, pt)
    d = pr.h12_depth(rec, sc, 0.3)
    assert d["bodies"]["sheet"]["a9_pass"] is False                 # 4.7 mm at 0 N, alone
    assert d["bodies"]["sheet"]["judged_mm"] == pytest.approx(0.1, abs=1e-6)
    assert d["bodies"]["sheet"]["pass"]                             # 0.1 < 0.25 mm
    # a contact at the wheel's side does not share the bottom patch's load
    side = [_cn("rover/L0", "sheet", 0.0047, 0.0, (0.0, 0.0, 1.0)),
            _cn("rover/L0", "floor", 0.0042, k * 0.0046, (1.0, 0.0, 0.0))]
    d = pr.h12_depth(_record(H, _Contacts(side), sc, pt), sc, 0.3)
    assert not d["bodies"]["sheet"]["pass"]


def test_j2_chassis_contact_is_judged_raw(H):
    """3.351 J2(b): the chassis is rigid on every point, so a chassis contact
    deeper than its limit fails whatever its force (a residual would clear
    2 mm at 100 N)."""
    pr, S = H.protocol, H.scenes
    pt = _pt(H, compliance="compliant_3mm")
    sc = S.build("H1", pr.P, pt, {"kind": "step", "height": 0.020, "top": "hardwood",
                                  "angle_deg": 0.0})
    class Rigid(_Contacts):
        RIGID_CHASSIS = True
    nose = [_contact("rover/nose", "step", 0.002, 100.0, nz=0.0)]
    d = pr.h12_depth(_record(H, Rigid(nose), sc, pt), sc, 0.03)
    assert d["bodies"]["step"]["a9_pass"] is True and d["bodies"]["step"]["pass"] is False
    assert d["bodies"]["step"]["contact"]["judged_by"] == "raw (chassis, J2)"
    # an adapter that has not declared its chassis rigid keeps amendment 9's residual
    d = pr.h12_depth(_record(H, _Contacts(nose), sc, pt), sc, 0.03)
    assert d["bodies"]["step"]["pass"] is True
    assert d["bodies"]["step"]["contact"]["judged_by"].startswith("a9 (chassis")


def test_j5_balance_only_at_rest(H):
    """3.351 J5: a moving or turning sample is not a balance sample (friction's
    vertical part is unseen); at rest a 20 % force deficit fails (J5(b)); the
    settle's second half is admitted."""
    pr, S = H.protocol, H.scenes
    pt = _pt(H, compliance="compliant_3mm")
    sc = S.build("H1", pr.P, pt, {"kind": "step", "height": 0.012, "top": "hardwood",
                                  "angle_deg": 0.0})
    share = pt["mass"] * pr.P["gravity"] / 6

    def floor(scale):
        return [_contact(f"rover/{w}", "floor", 0.003, scale * share)
                for w in ("L0", "L1", "L2", "R0", "R1", "R2")]

    class Turning(_Contacts):
        def chassis(self):
            return dict(super().chassis(), wz=0.5)

        def wheels(self):
            return {n: dict(w, speed=2.0) for n, w in super().wheels().items()}
    # turning on vertical normals: friction has no vertical part, so a 15 %
    # deficit still fails the moving check (the second opinion)
    d = pr.h12_depth(_record(H, Turning(floor(0.85)), sc, pt), sc, 0.1)
    assert d["balance"]["samples"] == 0 and d["balance"]["moving"]["pass"] is False
    assert d["a9"]["balance"]["pass"] is False                     # R1's rule failed it too
    assert not d["pass"]

    def tilted(scale, nz):                  # normals 18 degrees off: friction may carry load
        nx = math.sqrt(1 - nz * nz)
        return [dict(_contact(f"rover/{w}", "floor", 0.003, scale * share / nz), normal=(nx, 0.0, nz))
                for w in ("L0", "L1", "L2", "R0", "R1", "R2")]
    d = pr.h12_depth(_record(H, Turning(tilted(0.85, 0.951)), sc, pt), sc, 0.1)
    assert d["balance"]["moving"]["pass"] is True                  # within 10 % + mu F sqrt(1-nz^2)
    assert d["a9"]["balance"]["pass"] is False
    d = pr.h12_depth(_record(H, _Contacts(floor(0.8)), sc, pt), sc, 0.1)
    assert d["balance"]["pass"] is False and not d["pass"]          # J5(b): the deficit fails
    settle = _Contacts(floor(1.0))
    settle.time = pr.SETTLE_S * 0.55                                # the settle's second half
    d = pr.h12_depth(_record(H, settle, sc, pt, steps=60), sc, 0.1)
    assert d["balance"]["samples"] > 0 and d["balance"]["pass"] is True
    assert d["a9"]["balance"]["samples"] == 0


class _BrakeRun:
    """A Run stand-in for BrakeFloor: a chassis braking at `decel` from v0."""

    def __init__(self, H, v0, decel, fn, dt=1e-4):
        self.H, self.v, self.x, self.decel, self.dt = H, v0, 0.0, decel, dt
        self.sim = type("S", (), {"dt": dt})()
        self.rec = type("R", (), {})()
        self.rec.fn_floor = fn
        self._ch()

    def _ch(self):
        self.rec.ch = {"x": self.x, "y": 0.0, "z": 0.0, "roll": 0.0, "pitch": 0.0, "yaw": 0.0,
                       "quat": (1.0, 0.0, 0.0, 0.0), "vx": self.v, "vy": 0.0, "vz": 0.0,
                       "wx": 0.0, "wy": 0.0, "wz": 0.0}

    def step(self):
        self.v = max(0.0, self.v - self.decel * self.dt)
        self.x += self.v * self.dt
        self._ch()


def _brake(H, mu, decel, fn_scale=1.0, v0=0.5, pt=None):
    pr = H.protocol
    pt = pt or _pt(H)
    g = pr.P["gravity"]
    run = _BrakeRun(H, v0, decel, fn_scale * pt["mass"] * g)
    fl = pr.BrakeFloor(run.rec.ch, pt, mu)
    for _ in range(int(3.0 / run.dt)):
        run.step()
        fl(run)
    return fl.result()


def test_j1_floor_reduces_to_v2_over_2mug_and_keeps_its_power(H):
    """3.351 J1: at F_n = m g the measured-force floor is v^2 / 2 mu g; a stop
    at the Coulomb limit passes; a stop on twice the friction fails (J1(b));
    a front-loaded F_n lowers the floor exactly as Coulomb's law does."""
    pr = H.protocol
    g, mu, v0 = pr.P["gravity"], 0.5, 0.5
    r = _brake(H, mu, mu * g)
    assert r["floor_measured_m"] == pytest.approx(v0 ** 2 / (2 * mu * g), rel=1e-3)
    assert r["com_peak_m"] >= (1 - pr.FLOOR_TOL) * r["floor_measured_m"]
    bad = _brake(H, mu, 2 * mu * g)                  # stops on twice the friction the judge allows
    assert bad["com_peak_m"] < (1 - pr.FLOOR_TOL) * bad["floor_measured_m"]
    # the planted-defect floor: the same lawful stop judged at mu / 2 fails
    assert r["com_peak_m"] < (1 - pr.FLOOR_TOL) * r["floor_measured_half_mu_m"]
    # a sustained 2 m g normal force lowers the floor, but its impulse is
    # 2 m g T: the second opinion's impulse gate fails it
    two = _brake(H, mu, 2 * mu * g, fn_scale=2.0)
    assert two["com_peak_m"] >= (1 - pr.FLOOR_TOL) * two["floor_measured_m"]
    assert two["fn_impulse_over_mgT"] == pytest.approx(2.0)
    runs = [{"phase": "brake", "speed": v0, "point_id": "p",
             "metrics": dict(r, stop_m=0.0, floor_m=1.0)}]
    bars = pr._j_h0(runs + [{"phase": "park", "metrics": {"drift_mm": 0.0}}], {})
    assert bars["H12.friction_floor"]["pass"] is True
    assert bars["H12.friction_floor"]["detail"]["r1_net_travel_short"] == 1
    imp = runs + [{"phase": "brake", "speed": v0, "point_id": "i", "metrics": dict(two, stop_m=1, floor_m=0)}]
    b = pr._j_h0(imp, {})["H12.friction_floor"]
    assert b["pass"] is False and b["detail"]["normal_impulse_off"] == 1
    runs.append({"phase": "brake", "speed": v0, "point_id": "q", "metrics": dict(bad, stop_m=1, floor_m=0)})
    assert pr._j_h0(runs, {})["H12.friction_floor"]["pass"] is False
    # a brake recorded before J1 (R1's schema) keeps R1's rule, never fails for lack of fields
    old = [{"phase": "brake", "speed": v0, "point_id": "o", "metrics": {"stop_m": 0.02, "floor_m": 0.01}}]
    assert pr._j_h0(old, {})["H12.friction_floor"]["pass"] is True


def test_j3_seam_check(H):
    """3.351 J3: the fake (no seams) passes; a planted 0.5 mm seam at the
    patch edge, with its tilted normal and a speed dip, fails (J3(b))."""
    C, fa = H.common, H.fake_adapter
    assert C.check_seams(fa.Sim, H.protocol.P)[0] == []
    x0 = H.protocol.P["scenes"]["H7"]["spill"]["x0"]

    class Seamed(fa.Sim):
        def _at_seam(self):
            return bool(self.scene.patches) and abs(self.x + 0.1226 - x0) < 0.01

        def contacts(self):
            c = list(super().contacts())
            if self._at_seam():
                c.append({"a": "rover/L0", "b": "floor", "a_part": "L0", "b_part": "floor",
                          "pos": (x0, 0.1, 0.0), "normal": (-0.34, 0.0, 0.94), "depth": 0.0005,
                          "force": 10.0, "rigid": True})
            return c

        def chassis(self):
            ch = super().chassis()
            if self._at_seam():
                ch = dict(ch, vx=0.9 * ch["vx"])
            return ch
    errs = C.check_seams(Seamed, H.protocol.P)[0]
    assert len(errs) == 3 and all("3.351 J3" in e for e in errs)


def test_j4_zeta_comes_from_the_engines_pivot_record(H, tmp_path, monkeypatch):
    """3.351 J4 (second opinion): the damping credit's zeta is the adapter's
    implied zeta from its pivot record (amendment 10's drop), per point; a
    rewritten record is re-read; no record, no zeta."""
    pr = H.protocol
    monkeypatch.setenv("R1_RESULTS", str(tmp_path))
    pt = _pt(H, compliance="compliant_3mm")
    sim = type("S", (), {"ENGINE": "eng", "variant": "v"})()
    assert pr.implied_zeta_for(sim, pt) is None
    (tmp_path / "eng").mkdir()
    f = tmp_path / "eng" / "pivot-v.json"

    def write(z):
        f.write_text(json.dumps({"points": [{"id": "p", "point": pt}], "runs": [
            {"point_id": "p", "metrics": {"drop": {"implied_zeta": z}}},
            {"point_id": "p", "metrics": {"drop": {"implied_zeta": z + 0.1}}}]}))
    write(0.25)
    assert pr.implied_zeta_for(sim, pt) == pytest.approx(0.25)      # the lower of two
    # Rewritten inside one coarse timestamp tick (the board's kernel): the
    # same size, mtime and inode; only the content tells (3.385.E fix11).
    st = f.stat()
    write(0.75)
    os.utime(f, ns=(st.st_atime_ns, st.st_mtime_ns))
    again = f.stat()
    assert (again.st_size, again.st_mtime_ns, again.st_ino) == (st.st_size, st.st_mtime_ns, st.st_ino)
    assert pr.implied_zeta_for(sim, pt) == pytest.approx(0.75)      # re-read when rewritten
    assert pr.implied_zeta_for(sim, dict(pt, mass=99.0)) is None


def test_j5b_impulse_balance_sees_through_a_per_step_swing(H):
    """3.351 J5b: a solver whose vertical force dips 25 % on the sampled step
    (a periodic per-step swing, MuJoCo's on H2's shag) but carries m g on
    average passes the impulse balance and fails amendment 9's one-step read;
    a 20 % deficit over every step fails both."""
    pr, S = H.protocol, H.scenes
    pt = _pt(H, compliance="compliant_3mm")
    sc = S.build("H1", pr.P, pt, {"kind": "step", "height": 0.012, "top": "hardwood",
                                  "angle_deg": 0.0})
    share = pt["mass"] * pr.P["gravity"] / 6
    every = 25                                       # 20 Hz at the stub's 2 ms

    def rows(dip_scale, rest_scale):
        out = []
        for i in range(200):
            sc_ = dip_scale if (i + 1) % every == 0 else rest_scale
            out.append([_contact(f"rover/{w}", "floor", 0.003, sc_ * share)
                        for w in ("L0", "L1", "L2", "R0", "R1", "R2")])
        return out
    swing = _record(H, _Contacts(_seq(rows(0.75, (every - 0.75) / (every - 1)))), sc, pt, steps=200)
    d = pr.h12_depth(swing, sc, 0.1)
    assert d["a9"]["balance"]["pass"] is False
    assert d["balance"]["impulse"]["pass"] is True and d["balance"]["impulse"]["samples"] > 0
    assert d["pass_j5b"] is True
    short = _record(H, _Contacts(_seq(rows(0.8, 0.8))), sc, pt, steps=200)
    d = pr.h12_depth(short, sc, 0.1)
    assert d["balance"]["impulse"]["pass"] is False and d["balance"]["impulse"]["samples"] > 0
    assert d["pass_j5b"] is False and d["a9"]["balance"]["pass"] is False


def test_j5b_judges_every_interval_and_planted_chatter_fails(H):
    """3.351 J5b (the orchestrator's second opinion): real chatter whose mean
    is 20 % low fails; the dropped intervals are counted by cause; the
    per-step swing is recorded as a finding on every run."""
    pr, S = H.protocol, H.scenes
    pt = _pt(H, compliance="compliant_3mm")
    sc = S.build("H1", pr.P, pt, {"kind": "step", "height": 0.012, "top": "hardwood",
                                  "angle_deg": 0.0})
    share = pt["mass"] * pr.P["gravity"] / 6
    rows = [[_contact(f"rover/{w}", "floor", 0.003, (0.6 if i % 10 < 2 else 0.85) * share)
             for w in ("L0", "L1", "L2", "R0", "R1", "R2")] for i in range(200)]
    d = pr.h12_depth(_record(H, _Contacts(_seq(rows)), sc, pt, steps=200), sc, 0.1)
    assert d["balance"]["impulse"]["pass"] is False and d["pass"] is False      # mean 0.8 m g
    assert d["balance"]["impulse"]["dropped"] == {"first interval (no start velocity)": 1}
    assert d["force_swing"]["max_over_mg"] == pytest.approx(0.25, rel=1e-6)
    ok = [[_contact(f"rover/{w}", "floor", 0.003, share) for w in ("L0", "L1", "L2", "R0", "R1", "R2")]]
    d = pr.h12_depth(_record(H, _Contacts(ok[0]), sc, pt, steps=200), sc, 0.1)
    assert d["pass"] is True and d["balance"]["impulse"]["samples"] >= 7
