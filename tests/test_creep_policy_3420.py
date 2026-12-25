# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.420: `CREEP_M_S` and `CREEP_MARGIN_CM` are safety policy, not body
description (PLAN-body-agnostic.md, follow-up item 8).

Every clearance is measured from the body's own outline (`Geometry`) before a
bar is compared, so the creep pair is the gap kept to that outline, the same
kind of number as `CORRIDOR_SIDE_MARGIN_CM` (3.278 decision 6). These tests
pin the decision: body.yaml carries no creep key, the pair is one object in
`robot.motion` and `robot.safety`, and a body of another size gets the same
creep bar.
"""

from pathlib import Path

import yaml

import robot.motion as motion
import robot.safety as safety
from robot.body import BODIES_DIR, describe_file, nominal

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "bodies"


def _keys(node):
    if isinstance(node, dict):
        for k, v in node.items():
            yield str(k)
            yield from _keys(v)
    elif isinstance(node, list):
        for v in node:
            yield from _keys(v)


def test_no_body_file_carries_a_creep_number():
    """A creep key in a body file would read as if it were honored there."""
    files = sorted(BODIES_DIR.rglob("body.yaml")) + sorted(FIXTURES.rglob("body.yaml"))
    assert files
    for path in files:
        keys = list(_keys(yaml.safe_load(path.read_text())))
        assert not [k for k in keys if "creep" in k.lower()], path
    assert not [k for k in _keys(nominal().to_dict()) if "creep" in k.lower()]


def test_the_pair_is_the_safety_layer_s_own_one_object():
    assert (motion.CREEP_M_S, motion.CREEP_MARGIN_CM) == (0.03, 3.0)
    assert safety.CREEP_M_S is motion.CREEP_M_S
    assert safety.CREEP_MARGIN_CM is motion.CREEP_MARGIN_CM


def test_a_body_of_another_size_gets_the_same_creep_bar():
    """The outline enters the distance a bar is compared with (the corridor's
    room, through `Geometry`); the creep bar and the stop distance's base do
    not move with it."""
    large = describe_file(FIXTURES / "large" / "body.yaml")
    assert large.footprint.length_m != nominal().footprint.length_m
    rover = safety.SafetyController(None, 20.0, body=nominal())
    other = safety.SafetyController(None, 20.0, body=large)
    assert rover.geometry != other.geometry
    # The same point dead ahead: the bigger body has less room to it.
    near = safety._corridor_room(40.0, 0.0, rover.geometry)
    far = safety._corridor_room(40.0, 0.0, other.geometry)
    assert near is not None and far is not None and far < near
    # A guard more than a probe today: required_clearance_cm() reads no
    # geometry, so these hold by construction. They fail if a body term is
    # ever added to the bar itself.
    for v in (0.0, 0.01, -0.02, motion.CREEP_M_S, -motion.CREEP_M_S):
        assert rover.required_clearance_cm(v, True) == motion.CREEP_MARGIN_CM
        assert other.required_clearance_cm(v, True) == motion.CREEP_MARGIN_CM
    for v in (0.05, 0.2, 0.4, 0.6):
        assert rover.required_clearance_cm(v) == other.required_clearance_cm(v)
