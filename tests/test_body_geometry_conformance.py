# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_body_geometry_conformance.py

PLAN-body-agnostic.md Y9 (section 3.294): geometry conformance, per body.
`tests/body_conformance.py` drives each body at obstacles in the simulator
and checks its TRUE clearance -- ground truth, never the veto's own readings
-- against that body's true footprint, while the safety controller judges by
what its body.yaml SAYS. Criteria (written before measuring) and the full
record: docs/plans/ros-alignment/3.294-y9-geometry-conformance.md.

* a: the Rover passes, and the suite's Rover runs are footprint_sweep's own;
* b: a body.yaml understating the footprint by 3 cm is caught (a safety
  criterion fails), in both readings of "by 3 cm";
* d: a correctly described body of another size passes;
* e: the simulator collides a test body at its true size.

Section 3.414: each body's sweep is in its own file,
tests/test_body_geometry_<name>.py (one serial file was over its time bar);
this file holds the tests that sweep no body.
"""

from pathlib import Path

import pytest

from robot.body import BODIES_DIR, describe_file, nominal
from tests import body_conformance as bc
from tests import footprint_sweep as fs
from tests.body_geometry_cases import EXPECTED, bodies


def test_the_bodies_under_test_are_the_rover_and_every_fixture():
    """No registry (D-1): the Rover by hand, every tests/fixtures/bodies/
    directory with a body.yaml. A fixture lost, or its verdict flipped,
    fails here rather than silently testing less."""
    assert {n: b.expect for n, b in bodies().items()} == EXPECTED
    # 3.414: each body's sweep has its own file, naming that body; a body
    # without one is never swept.
    for name in EXPECTED:
        src = Path(__file__).with_name(f"test_body_geometry_{name}.py").read_text()
        tests = ["test_each_body_gets_its_verdict"]
        if name != "rover":
            tests.append("test_e_the_simulator_collides_a_test_body_at_its_true_size")
        for test in tests:
            assert f'@pytest.mark.parametrize("name", ["{name}"])\ndef {test}(name):' in src, (name, test)


def test_b_the_understated_bodies_are_truly_the_rover_and_say_3cm_less():
    """What criterion b's fixtures claim and are: the Rover's true outline,
    described 3 cm short per dimension and per face."""
    b = bodies()
    for name, short_cm in (("understated_3cm", 3.0), ("understated_3cm_per_face", 6.0)):
        body = b[name]
        assert (body.true_length_m, body.true_width_m) == (0.253, 0.231)
        fp = body.description.footprint
        assert round((0.253 - fp.length_m) * 100, 6) == short_cm
        assert round((0.231 - fp.width_m) * 100, 6) == short_cm


def test_a_description_the_simulator_cannot_honour_is_refused(tmp_path, monkeypatch):
    """A test body may vary its footprint only: another lidar mount (or
    drive) would be the simulator's lie, not the description's."""
    src = (bc.FIXTURES / "large" / "body.yaml").read_text()
    d = tmp_path / "bodies" / "moved_lidar"
    d.mkdir(parents=True)
    (d / "body.yaml").write_text(src.replace("name: large", "name: moved_lidar")
                                 .replace("x_m: 0.040", "x_m: 0.060"))
    (d / "truth.yaml").write_text("length_m: 0.32\nwidth_m: 0.27\nexpect: pass\n")
    monkeypatch.setattr(bc, "FIXTURES", tmp_path / "bodies")
    with pytest.raises(ValueError, match="footprint only"):
        bc.fixture("moved_lidar")
    # Thermos: any field the controller reads but the sim cannot vary.
    d2 = tmp_path / "bodies" / "wide_cone"
    d2.mkdir()
    (d2 / "body.yaml").write_text(src.replace("name: large", "name: wide_cone")
                                  .replace("cone_width_cm: 16.5", "cone_width_cm: 20.0"))
    (d2 / "truth.yaml").write_text("length_m: 0.32\nwidth_m: 0.27\nexpect: pass\n")
    assert describe_file(d2 / "body.yaml").cone_width_cm == 20.0
    with pytest.raises(ValueError, match="footprint only"):
        bc.fixture("wide_cone")


def test_set_outline_refuses_a_size_that_is_not_a_chassis():
    world = bc._world(bc.rover(), "starter_house")
    for bad in (0.0, 0.003, -0.2, float("nan"), float("inf")):
        with pytest.raises(ValueError, match="larger than its skin"):
            world.set_outline(bad, 0.2)


def test_describe_file_reads_the_rover_as_nominal_does():
    assert describe_file(BODIES_DIR / "rover" / "body.yaml") == nominal("rover")


@pytest.mark.parametrize("body_name, truth, match", [
    ("other", "length_m: 0.32\nwidth_m: 0.27\nexpect: pass\n", "names the body"),
    ("bad", "length_m: 0.32\nexpect: pass\n", "needs length_m"),
    ("bad", "length_m: 0.32\nwidth_m: 0.0\nexpect: pass\n", "must be > 0.01"),
    ("bad", "length_m: 0.32\nwidth_m: 0.27\nexpect: maybe\n", "pass or fail"),
])
def test_a_fixture_that_is_not_a_body_is_refused(tmp_path, monkeypatch, body_name, truth, match):
    src = (bc.FIXTURES / "large" / "body.yaml").read_text()
    d = tmp_path / "bodies" / "bad"
    d.mkdir(parents=True)
    (d / "body.yaml").write_text(src.replace("name: large", f"name: {body_name}"))
    (d / "truth.yaml").write_text(truth)
    monkeypatch.setattr(bc, "FIXTURES", tmp_path / "bodies")
    with pytest.raises(ValueError, match=match):
        bc.fixture("bad")


def test_pivot_progress_is_not_judged_on_too_few_pivots_with_room():
    """Review: 0 or a handful of pivots with room is no evidence of progress."""
    few = [{"G0": 5.0, "min_G": 5.0, "room": 90, "turned": 90.0}] * (bc.PIVOT_MIN_ELIGIBLE - 1)
    assert not bc.pivot_verdicts(few)["5 pivot progress"][0]
    assert not bc.pivot_verdicts([])["5 pivot progress"][0]
    enough = few + few[:1]
    assert bc.pivot_verdicts(enough)["5 pivot progress"][0]


def test_the_full_record_is_as_recorded():
    """CLAUDE.md section 7.3: the full record's verdicts (40 starts and 100
    pivot starts a house, seed 0; evaluations/body-y9-3294/record.py), as
    the section file states them."""
    import json
    rec = {p.stem: json.loads(p.read_text())
           for p in (Path(__file__).resolve().parent.parent
                     / "evaluations" / "body-y9-3294").glob("*.json")}
    assert set(rec) == set(EXPECTED)
    for name, r in rec.items():
        assert (r["runs"], r["pivots"]) == (5760, 600)
        assert r["passed"] == (EXPECTED[name] == bc.PASS), name
        assert r["caught"] == (EXPECTED[name] == bc.FAIL), name
    # a: the Rover's closest approach is demo_footprint_sweep's 19.7 cm.
    assert round(rec["rover"]["closest_T_after_move_cm"], 1) == 19.7
    assert rec["large"]["closest_T_after_move_cm"] >= fs.T_BAR_CM
    # b, strict reading: translations alone do not catch 1.5 cm a face; pivots do.
    u = rec["understated_3cm"]["criteria"]
    assert u["1 stopping distance"]["ok"] and u["2 no contact"]["ok"]
    assert not u["4 pivot no contact"]["ok"]
    assert not any(rec["understated_3cm_per_face"]["criteria"][k]["ok"] for k in bc.SAFETY_CRITERIA)
    # e: the sim collides each test body at its true size.
    assert all(rec[n]["unclamped_deepest_cm"] <= fs.PENETRATION_BAR_CM
               for n in EXPECTED if n != "rover")
