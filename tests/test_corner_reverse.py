# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_corner_reverse.py

PLAN-ros-alignment.md 3.253 criterion 5 (fast): after 3.248's line-up turn
the REVERSE is judged again only on readings cast after the turn -- a wait
that moves nothing, is bounded, and runs only where it means something --
and an unseen-rear refusal says what the track held. The sweeps (criteria
1-4) are `tests/test_corner_reverse_sweep.py` (slow tier).
"""
import logging
import math

import pytest

import robot.safety as safety_mod
from robot import retrace
from robot.body import nominal
from robot.retrace import RetraceTrack
from robot.safety import (LINE_UP_POLL_S, LINE_UP_SETTLE_MAX_S, LINE_UP_STILL_S, SafetyController,
                          SafetyViolation)
from tests.test_covered_floor import _straight, _turned_in_corner


class _Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, dt):
        self.t += dt


class _AgedBody:
    """A body whose readings have an age, a heading that may still be
    settling, and no wheels the wait may touch."""

    def __init__(self, clock, ages, headings):
        self.clock, self._ages, self._headings = clock, ages, headings
        self.commands = []

    def sensor_age_s(self):
        return self._ages(self.clock.t)

    def get_odometry(self):
        return {"usable": True, "heading_deg": self._headings(self.clock.t)}

    def set_wheel_velocity(self, left, right):
        self.commands.append((left, right))

    def get_scan(self, max_range_m=None):
        return {"usable": False}


def _controller(body, clock):
    c = SafetyController.__new__(SafetyController)
    c.robot = body
    c._retrace = None
    c.settle_clock, c.settle_sleep = clock, clock.sleep
    return c


def test_the_wait_ends_once_a_scan_was_cast_after_the_turn_settled():
    clock = _Clock()
    # The heading still turning until 0.08 s; a scan every 0.1 s, its oldest
    # point the revolution's start: age = time since the last 0.1 s mark.
    body = _AgedBody(clock, ages=lambda t: (t % 0.1) + 0.05,
                     headings=lambda t: 30.0 - max(0.0, 0.08 - t) * 100.0)
    waited = _controller(body, clock)._settle_after_line_up()
    settled = 0.08
    assert waited is not None
    # Never before the heading had been still LINE_UP_STILL_S, and then only
    # once the readings were younger than that stillness.
    assert waited >= settled + LINE_UP_STILL_S - LINE_UP_POLL_S
    assert (waited % 0.1) + 0.05 < waited - settled + LINE_UP_POLL_S
    assert waited < LINE_UP_SETTLE_MAX_S
    assert body.commands == []


def test_the_wait_is_bounded_and_moves_nothing():
    clock = _Clock()
    body = _AgedBody(clock, ages=lambda t: 5.0, headings=lambda t: 0.0)
    waited = _controller(body, clock)._settle_after_line_up()
    assert LINE_UP_SETTLE_MAX_S <= waited <= LINE_UP_SETTLE_MAX_S + LINE_UP_POLL_S + 1e-9
    assert body.commands == []


def test_a_heading_that_never_settles_is_waited_for_only_so_long():
    clock = _Clock()
    body = _AgedBody(clock, ages=lambda t: 0.0, headings=lambda t: t * 100.0)
    waited = _controller(body, clock)._settle_after_line_up()
    assert waited <= LINE_UP_SETTLE_MAX_S + LINE_UP_POLL_S + 1e-9


def test_a_body_without_reading_ages_does_not_wait():
    world, robot, safety = _turned_in_corner()
    assert not hasattr(robot, "sensor_age_s")
    assert safety._settle_after_line_up() is None


def _count_waits(safety, monkeypatch):
    calls = []
    real = safety._settle_after_line_up
    monkeypatch.setattr(safety, "_settle_after_line_up", lambda: calls.append(1) or real())
    return calls


def test_the_line_up_waits_before_its_search_and_after_each_turn(monkeypatch):
    world, robot, safety = _turned_in_corner()
    calls = _count_waits(safety, monkeypatch)
    x, y = world.x, world.y
    safety.check_and_execute("REVERSE", speed=50, duration=1.0, line_up=True)
    assert math.hypot(world.x - x, world.y - y) * 30.0 >= 15.0
    assert 2 <= len(calls) <= 1 + retrace.LINE_UP_TRIES


def test_a_persons_reverse_and_a_reverse_with_room_do_not_wait(monkeypatch):
    world, robot, safety = _turned_in_corner()
    calls = _count_waits(safety, monkeypatch)
    with pytest.raises(SafetyViolation):
        safety.check_and_execute("REVERSE", speed=50, duration=1.0)   # no line-up asked
    assert calls == []
    world, robot, safety = _turned_in_corner()
    safety.check_and_execute("LEFT", angle=25)                        # back onto its lane
    calls = _count_waits(safety, monkeypatch)
    safety.check_and_execute("REVERSE", speed=50, duration=0.5, line_up=True)
    assert calls == []


def test_a_refused_line_up_turn_is_not_waited_after(monkeypatch):
    world, robot, safety = _turned_in_corner()
    calls = _count_waits(safety, monkeypatch)
    safety.pivot_scale = lambda omega, scan=None: (0.0, "turn clamped (test)")
    with pytest.raises(SafetyViolation, match="line-up .* refused"):
        safety.check_and_execute("REVERSE", speed=50, duration=1.0, line_up=True)
    assert len(calls) == 1                  # the one before the search only


def test_a_fresh_scan_with_room_needs_no_turn(monkeypatch):
    """The REVERSE first read a smeared corridor; after the wait it has room,
    so it runs straight, no line-up turn."""
    world, robot, safety = _turned_in_corner()
    safety.check_and_execute("LEFT", angle=25)          # back onto its lane
    real = safety.reverse_clearance
    reads = []

    def smeared_once():
        reads.append(1)
        return (0.4, "scan_footprint (retrace)") if len(reads) == 1 else real()
    monkeypatch.setattr(safety, "reverse_clearance", smeared_once)
    monkeypatch.setattr(safety, "_settle_after_line_up", lambda: 0.2)
    turned = []
    monkeypatch.setattr(safety, "_line_up_for_reverse",
                        lambda *a, **k: turned.append(1) or (None, None))
    x, y = world.x, world.y
    safety.check_and_execute("REVERSE", speed=50, duration=1.0, line_up=True)
    assert turned == [] and math.hypot(world.x - x, world.y - y) * 30.0 >= 15.0


def test_a_stop_during_the_first_wait_runs_no_reverse(monkeypatch):
    world, robot, safety = _turned_in_corner()

    def wait_and_stop():
        robot.stop()
        return 0.2
    monkeypatch.setattr(safety, "_settle_after_line_up", wait_and_stop)
    x, y = world.x, world.y
    out = safety.check_and_execute("REVERSE", speed=50, duration=1.0, line_up=True)
    assert out["stopped_short"] == "stopped" and out["moved_m"] == 0.0
    assert (world.x, world.y) == (x, y)


def test_an_unseen_rear_refusal_says_what_the_track_held():
    world, robot, safety = _turned_in_corner()
    safety.pivot_scale = lambda omega, scan=None: (0.0, "turn clamped (test)")
    with pytest.raises(SafetyViolation) as e:
        safety.check_and_execute("REVERSE", speed=50, duration=1.0)    # no line-up
    msg = str(e.value)
    assert "[track " in msg and " poses, " in msg and " cells" in msg
    assert "best lane " in msg and "deg" in msg
    # The source tag stays the first `(name)`: robot/veto_run.py reads it.
    from robot.veto_run import source_tag
    assert source_tag(msg) in ("astern_occluded", "retrace", "scan_footprint")


def test_the_best_lane_is_the_most_covered_room_within_the_bound():
    track = RetraceTrack(nominal())
    t, s = _straight(track, 40)
    for k in range(1, 26):
        track.update(t + 0.05 * k, s, float(k))           # turned 25 deg clockwise
    room, turn = track.best_lane(t + 2.0)
    assert room >= 30.0 and turn == pytest.approx(-25.0, abs=2.0)
    assert RetraceTrack(nominal()).best_lane(0.0) == (0.0, 0.0)


@pytest.mark.parametrize("how, reason", [
    ("unusable", "unusable wheels or odometry"),
    ("jump", "a jump in the wheel travel"),
    ("gap", "unwatched motion"),
])
def test_a_dropped_track_says_why(how, reason):
    track = RetraceTrack(nominal())
    t, s = _straight(track, 20)
    if how == "unusable":
        track.update(t + 0.05, None, 0.0)
    elif how == "jump":
        track.update(t + 0.05, s + retrace.JUMP_M + 0.1, 0.0)
    else:
        track.update(t + retrace.GAP_S + 0.5, s + 0.02, 0.0)
    assert track.drops == 1 and track.last_drop[1].startswith(reason)
    d = track.describe(t + 1.0)
    assert d["last_drop"].startswith(reason) and d["last_drop_ago_s"] is not None
    # An empty track dropped again is not a new drop.
    track.update(t + 2.0, None, 0.0)
    track.update(t + 2.05, None, 0.0)
    assert track.drops == (1 if how == "unusable" else 2)


def test_the_controller_logs_a_drop(caplog):
    world, robot, safety = _turned_in_corner()
    robot.get_wheel_state = lambda: {"usable": False}
    with caplog.at_level(logging.INFO, logger=safety_mod.logger.name):
        safety._retrace_sample()
    assert any("retrace track dropped: unusable wheels or odometry" in r.getMessage()
               for r in caplog.records)


# ---- criterion 2: the corner under the D500's real timing (~13 s) ----------

@pytest.fixture(scope="module")
def timed_corner():
    from tests import corner_reverse_sweep as crs
    logging.disable(logging.WARNING)        # every refused move logs a line
    try:
        return crs.sweep(lidar=True)
    finally:
        logging.disable(logging.NOTSET)


def test_criterion_2_every_corner_backs_out_under_the_lidars_real_timing(timed_corner):
    """Today's code backed out 6 of 24 here (criterion 1): the REVERSE was
    judged on a scan its own line-up turn (or the turn before it) smeared."""
    from tests import corner_reverse_sweep as crs
    s = crs.summary(timed_corner)
    assert s["n"] == crs.N_STARTS
    assert s["backed"] == crs.N_STARTS, [(r["seed"], round(r["back_cm"], 1), r["refusals"][:1])
                                         for r in timed_corner if r["back_cm"] < crs.BACK_MIN_CM]
    assert s["gap_min_cm"] >= crs.G_BAR_CM
    assert s["outside_max_cm"] <= crs.OUTSIDE_BAR_CM


def test_with_no_heading_the_wait_judges_on_the_readings_age_alone():
    clock = _Clock()
    body = _AgedBody(clock, ages=lambda t: 0.0, headings=lambda t: None)
    body.get_odometry = lambda: {"usable": False}
    waited = _controller(body, clock)._settle_after_line_up()
    assert LINE_UP_STILL_S <= waited < LINE_UP_SETTLE_MAX_S


def test_a_stop_ends_the_wait_at_once():
    clock = _Clock()
    body = _AgedBody(clock, ages=lambda t: 5.0, headings=lambda t: 0.0)
    body.stop_count = 0
    real_sleep = clock.sleep

    def sleep(dt):
        real_sleep(dt)
        body.stop_count = 1
    c = _controller(body, clock)
    c.settle_sleep = sleep
    assert c._settle_after_line_up() <= 2 * LINE_UP_POLL_S + 1e-9


def test_a_reverse_with_no_track_does_not_wait(monkeypatch):
    world, robot, safety = _turned_in_corner()
    safety._retrace.reset()
    robot.get_wheel_state = lambda: {"usable": False}     # and it stays empty
    calls = _count_waits(safety, monkeypatch)
    with pytest.raises(SafetyViolation):
        safety.check_and_execute("REVERSE", speed=50, duration=1.0, line_up=True)
    assert calls == []


def test_a_controller_built_without_init_has_the_wait_clock():
    c = SafetyController.__new__(SafetyController)
    assert c.settle_clock is not None and c.settle_sleep is not None
