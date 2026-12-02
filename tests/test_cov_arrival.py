# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_cov_arrival.py

`PLAN-ros-alignment.md` 3.300.C -- coverage of `brain/arrival.py`'s refusals:
arrival is never judged blind, a streak on a stale local answer is dropped, and
an edge (returns that disagree, or mixed with beams that hit nothing) is not a
face. The real `ArrivalCheck` over a scripted scan. Run with:
pytest tests/test_cov_arrival.py -v
"""

import math

from tests.rover_geometry import LIDAR_X_M
from brain.arrival import APPROACHING, ARRIVED, NOT_JUDGED, SOURCE_LOCAL, ArrivalCheck


class _Lidar:
    def __init__(self, ranges=None, usable=True):
        self.ranges, self.usable = ranges if ranges is not None else [0.3] * 360, usable

    def describe(self):
        # Y8 (3.278): the brain reads its body's geometry from the robot.
        from tests.rover_geometry import BODY
        return BODY

    def get_scan(self):
        return {"usable": self.usable, "angle_min_deg": -180.0, "angle_increment_deg": 1.0,
                "ranges_m": self.ranges}


def _scene(local=None):
    landed = {"answer": "yes", "bearing_deg": local} if local is not None else None
    return {"_perception": {"status": "absent", "bearing_deg": None}, "_tier": {"local_landed": landed}}


def test_a_held_local_arrival_with_a_dead_lidar_is_not_judged_not_assumed():          # 183
    t = [0.0]
    check = ArrivalCheck(clock=lambda: t[0])
    assert check.observe(_scene(local=0.0), _Lidar())["state"] == APPROACHING
    t[0] = 0.4                                    # between answers: the hold re-reads the lidar
    r = check.observe(_scene(), _Lidar(usable=False))
    assert r["state"] == NOT_JUDGED and "no range sensor" in r["reason"]
    # An empty scan is the same: no sensor to judge by.
    check = ArrivalCheck(clock=lambda: t[0])
    t[0] = 0.0
    check.observe(_scene(local=0.0), _Lidar())
    t[0] = 0.4
    assert check.observe(_scene(), _Lidar(ranges=[]))["state"] == NOT_JUDGED


def test_a_held_arrival_ends_when_something_moves_into_the_beam():
    t = [0.0]
    check = ArrivalCheck(clock=lambda: t[0])
    check.observe(_scene(local=0.0), _Lidar())
    t[0] = 0.4
    r = check.observe(_scene(), _Lidar(ranges=[5.0] * 360))     # nothing at the target any more
    assert r["state"] == APPROACHING and r["streak"] == 0


def test_a_new_local_answer_after_a_stale_one_starts_the_streak_over():               # 200-201
    t = [0.0]
    check = ArrivalCheck(clock=lambda: t[0])
    lidar = _Lidar()
    assert check.observe(_scene(local=0.0), lidar)["streak"] == 1
    t[0] = 3.5                                    # past LOCAL_FRESH_S: the last frame is too old
    r = check.observe(_scene(local=0.0), lidar)
    assert r["state"] == APPROACHING and r["streak"] == 1     # not 2: no arrival on a stale frame
    t[0] = 3.9
    assert check.observe(_scene(local=0.0), lidar)["state"] == ARRIVED   # a fresh pair arrives


def test_a_fresh_pair_of_local_answers_arrives_and_says_local():
    t = [0.0]
    check = ArrivalCheck(clock=lambda: t[0])
    check.observe(_scene(local=0.0), _Lidar())
    t[0] = 1.0
    r = check.observe(_scene(local=0.0), _Lidar())
    assert r["state"] == ARRIVED and r["source"] == SOURCE_LOCAL


def test_returns_that_agree_are_a_face_and_beams_that_hit_nothing_are_an_edge():     # 265, 267
    edge = ArrivalCheck._is_edge
    inf = math.inf
    assert edge([inf, inf, inf]) is False                  # nothing at all: not an edge (a miss elsewhere)
    assert edge([0.30, 0.31, 0.30]) is False               # a face
    assert edge([0.30, inf, 0.30]) is True                 # a hole beside it: an edge
    assert edge([0.30, 0.50, 0.30]) is True                # a spread over ARRIVAL_EDGE_M: an edge


def _arrives(ranges):
    t = [0.0]
    check = ArrivalCheck(clock=lambda: t[0])
    state = None
    for step in range(3):
        t[0] = step * 0.5
        state = check.observe(_scene(local=0.0), _Lidar(ranges=ranges))
    return state


def test_a_hole_beside_the_returns_is_an_edge_and_never_arrives():
    ranges = [0.3] * 360
    assert _arrives(ranges)["state"] == ARRIVED            # the control: a face arrives
    holed = list(ranges)
    holed[181] = None                                       # a beam that hit nothing
    scan = _Lidar(ranges=holed).get_scan()
    assert math.inf in ArrivalCheck._window(scan, 0.0, LIDAR_X_M)      # ...and it is inside the window
    r = _arrives(holed)
    assert r["state"] == APPROACHING and "edge" in r["reason"]


def test_returns_that_disagree_are_an_edge_and_never_arrive():
    ranges = [0.3] * 360
    ranges[181], ranges[182] = 0.55, 0.55                   # a step of 25 cm across the window
    r = _arrives(ranges)
    assert r["state"] == APPROACHING and "edge" in r["reason"]
