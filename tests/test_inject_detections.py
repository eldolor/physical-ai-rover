# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.250.B: the stairs injector's geometry and its refusal outside the sim."""
import pytest

from sim import inject_detections as inj


def pose(x=1.0, y=5.0, h=0.0):
    return {"x_m": x, "y_m": y, "heading_deg": h}


def test_nothing_before_frame_after_then_a_flight_ahead():
    i = inj.StairsInjector(after=3, ahead_m=1.2)
    assert i.detection(pose()) is None and i.detection(pose()) is None
    d = i.detection(pose())              # heading 0 faces -y: the flight is dead ahead
    assert d["label"] == "stairs" and d["bearing_deg"] == 0 and d["distance_m"] == pytest.approx(1.2)
    assert i.at == pytest.approx((1.0, 3.8))


def test_it_stays_fixed_in_the_world_and_leaves_view():
    i = inj.StairsInjector(after=1, ahead_m=1.2)
    i.detection(pose())
    assert i.detection(pose(y=4.4))["distance_m"] == pytest.approx(0.6)
    assert i.detection(pose(y=7.0)) is None              # 3.2 m: out of range
    assert i.detection(pose(h=90.0)) is None             # looking away: 90 deg off
    assert i.detection(pose(h=20.0))["bearing_deg"] == pytest.approx(-20.0)


def test_refuses_outside_the_sim(monkeypatch):
    monkeypatch.setenv("ROBOT_MODE", "hardware")
    with pytest.raises(RuntimeError):
        inj.refuse_unless_sim()
    with pytest.raises(RuntimeError):
        inj.install()
