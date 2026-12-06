# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.329.B-1: the MuJoCo body library (`sim/mujoco_body/`) and its bars.

Skipped cleanly without MuJoCo (`pip install -r requirements-mujoco.txt`):
the rest of the suite never needs it. The bars' numbers were measured by
`evaluations/mujoco-3329/B/bars.py` and `drive.py` and are recorded in
docs/plans/ros-alignment/3.329-mujoco-contact-body.md; each is pinned here
so a regression fails the suite.
"""

from __future__ import annotations

import hashlib
import importlib.util
import math
import re
import sys
from pathlib import Path

import pytest

mujoco = pytest.importorskip("mujoco", reason="MuJoCo is optional: requirements-mujoco.txt (3.329)")

ROOT = Path(__file__).resolve().parents[1]
B1 = ROOT / "evaluations" / "mujoco-3329" / "B"

from sim.mujoco_body import model as M  # noqa: E402
from sim.mujoco_body.body import MujocoBody  # noqa: E402
from sim.mujoco_body.params import PARAMS, load_params  # noqa: E402


def _b1(name):
    spec = importlib.util.spec_from_file_location(f"b1_{name}", B1 / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# -- the parameter file and the geometry ----------------------------------------

def test_requirements_pin_the_version_a1_measured():
    text = (ROOT / "requirements-mujoco.txt").read_text()
    assert re.search(r"^mujoco==4\.1\.0$", text, re.M)
    assert mujoco.__version__ == "4.1.0"


def test_every_physical_value_without_a_source_is_a_placeholder():
    """A.1: one parameter file; a value with no CAD, BOM or code source is
    tagged [PLACEHOLDER] (none invented in code)."""
    sourced = ("[V]", "fake_esp32.py", "THRESHOLD_PWM", "A1 round 2")
    for line in PARAMS.read_text().splitlines():
        body = line.split("#", 1)[0].strip()
        if not body or body.endswith(":") or ":" not in body:
            continue
        comment = line.split("#", 1)[1] if "#" in line else ""
        key = body.split(":")[0].strip()
        if key in ("integrator", "cone", "impratio", "timestep_s", "settle_s"):
            continue           # the solver: A1 round 2's setup, named in its section's comment
        assert "[PLACEHOLDER]" in comment or any(s in comment for s in sourced), line


def test_params_refuse_unknown_keys():
    with pytest.raises(ValueError):
        load_params(tyre__grip=1.0)


def test_geometry_is_body_yaml_and_the_xacro():
    g = M.Geometry()
    assert (g.wheel_r, g.track, g.axle_x) == (0.040, 0.172, (0.0855, 0.0, -0.0855))
    assert (g.length, g.width) == (0.253, 0.231)
    assert g.wheel_w == 0.0425 and g.deck_h == 0.040
    assert g.lidar_x == 0.040


def test_springs_follow_the_design():
    """A.1: k on the sprung mass (3.52 kg at the start) is 576 N/m; each
    wheel rests mid-travel."""
    mm = M.mass_model(load_params(), M.Geometry())
    assert mm["sprung"] == pytest.approx(3.52)
    assert mm["k"] == pytest.approx(575.5, abs=0.5)
    # the whole Rover's centre of mass is where params put it
    whole = mm["sprung"] * mm["com"][2] + 6 * 0.08 * 0.040
    assert whole / 4.0 == pytest.approx(0.10)


def test_every_house_geom_has_a_class():
    from sim.maps import build_world
    w = build_world("scaled_house")
    boxes = M.house_boxes(w, load_params(), 0.30)
    assert boxes and all(cls == "obstacle" for _, cls, _, _ in boxes)
    with pytest.raises(ValueError):
        M.mjcf(load_params(), M.Geometry(), boxes=[("x", "", (0, 0, 0), (1, 1, 1))], visuals=False)


def test_the_house_matches_the_grid():
    """Every wall and object cell of scaled_house is inside a box; every floor
    and door cell centre is outside all of them."""
    from sim.grid_world import CELL_DOOR, CELL_FLOOR, CELL_WALL
    from sim.maps import build_world
    w = build_world("scaled_house")
    boxes = M.house_boxes(w, load_params(), 0.30)

    def inside(x, y):
        return any(abs(x - c[0]) < hs[0] and abs(y - c[1]) < hs[1] for _, _, c, hs in boxes)
    for gy, row in enumerate(w.layout):
        for gx, ch in enumerate(row):
            x, y = (gx + 0.5) * 0.3, -(gy + 0.5) * 0.3
            if ch == CELL_WALL or (gx, gy) in w.objects:
                assert inside(x, y), (gx, gy)
            elif ch in (CELL_FLOOR, CELL_DOOR):
                assert not inside(x, y), (gx, gy)


def test_the_start_pose_is_the_houses():
    b = MujocoBody("scaled_house", settle=False)
    gx, gy, th = b.pose_grid()
    assert (gx, gy) == pytest.approx((6.5, 4.5), abs=1e-6) and th == pytest.approx(0.0, abs=1e-9)


# -- the bars (recorded numbers, pinned) ----------------------------------------

def test_s1_at_rest():
    r = _b1("bars").s1()
    assert r["met"]
    assert r["max_displacement_m"] < 1e-6      # recorded: 4.4e-8 m
    assert r["max_penetration_m"] < 0.0006     # recorded: 0.48 mm


def test_b5_same_seed_same_trajectory():
    r = _b1("bars").b5()
    assert r["same"] == r["runs"] == 10


def test_b2_scrub_fit_recorded():
    """B2's calibration pivot: the recorded fit (4.279, above 3: the
    amendment's finding), frozen before the 50 (amendment 7)."""
    bars = _b1("bars")
    cal = bars.fit_scrub(load_params(tyre__friction=bars.B2_FRICTION))
    assert cal["track_scrub"] == pytest.approx(4.279, abs=0.05)


# Tolerances allow for another CPU's floating point (the Jetson runs the
# suite too); B5's bit-for-bit bar is a same-machine bar.
B2_RECORDED = {   # seed: (cm, deg) as bars.json recorded them at c942db422
    3329000: (11.03, 4.61), 3329001: (1.71, 1.58), 3329007: (0.75, 1.19), 3329013: (0.64, 0.59),
    3329019: (16.70, 7.90),
}


@pytest.mark.parametrize("seed", sorted(B2_RECORDED))
def test_b2_sequences_recorded(seed):
    """Five of B2's 50 re-run and pinned (the whole 50 is bars.py's: 12 of 50
    within 2 cm and 2 degrees, NOT MET; pivots are where it fails)."""
    bars = _b1("bars")
    params = load_params(tyre__friction=bars.B2_FRICTION)
    g = M.Geometry()
    segs = bars.sequence(seed, g.wheel_r, g.track)
    body, ref = bars.run_sequence(segs, params, 4.278717865699332)
    x, y, yaw = body.pose_world()
    cm, deg = B2_RECORDED[seed]
    assert math.hypot(x - ref.x, y - ref.y) * 100 == pytest.approx(cm, abs=0.3)
    assert abs(math.degrees(bars.wrap(yaw - ref.yaw))) == pytest.approx(deg, abs=0.2)


def test_v1_open_loop_drive_recorded():
    """V1's drive (no video): no Rover-obstacle contact, and it ends in the
    kitchen 39.5 cm from the planned cell (information, not a bar), as recorded."""
    summary, _ = _b1("drive").drive(None)
    assert summary["frames_with_contact"] == 0
    assert summary["ended_in_kitchen"]
    assert summary["end_error_m"] == pytest.approx(0.3947, abs=0.03)


def test_the_suite_needs_no_mujoco():
    """Nothing outside sim/mujoco_body/ and its evaluation imports MuJoCo."""
    hits = []
    for d in ("brain", "control", "robot", "sim", "world"):
        for f in (ROOT / d).rglob("*.py"):
            if "mujoco_body" in f.parts:
                continue
            if re.search(r"^\s*(import mujoco|from mujoco)", f.read_text(errors="ignore"), re.M):
                hits.append(str(f))
    assert not hits
