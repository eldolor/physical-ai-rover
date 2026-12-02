# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_arrival_reuse_3272.py

3.272.B (`docs/plans/ros-alignment/3.272-local-vlm-latency.md`), bar B1.
3.272.A found P7's slow tail: on the tick the arrival rule completes, the
tiered policy has already sent that frame's sighting to the local VLM (VE),
which serves one request at a time; a yes there was read on for its box
(+1.2 s), and the arrival then asked VE the same question about the same
frame again (+0.78 s, the same score). The fix, as designed before building:

  (a) an arrival on the frame of a sighting makes no second VE call and
      takes its verdict from that sighting's score;
  (b) a sighting on an arrival frame (the target centred, the lidar within
      the arrival radius) is asked without a box.

Each test here was seen failing against the bug re-introduced (the section
file records how). Every model call is a fake: nothing is paid.
"""

import functools
import logging
import threading

import pytest

from brain.arrival import ARRIVAL_RADIUS_M
from brain.perceive import FrameReportedPipeline
from brain.tiered import TieredVision
from control.mission_runner import FOUND, MissionRunner
from sim.maps import build_world
from sim.mock_robot import MockRobot
from sim.mock_world import MockWorld
from tests.test_explore import FakeNav
import tests.rover_geometry as rg

TARGET = "box"


@pytest.fixture(autouse=True)
def _quiet_logs():
    logging.disable(logging.WARNING)
    yield
    logging.disable(logging.NOTSET)


class Ve:
    """`LocalVLMClient`'s surface, scripted: every identity question (the
    sighting with `box`, the arrival without) answers `reply`; `gate`, when
    set, holds a sighting until released (VE busy reading on)."""

    def __init__(self, reply, gate=None):
        self.reply = reply
        self.gate = gate
        self.calls = []          # (box, seq) per call, in order
        self._lock = threading.Lock()

    def ask(self, frame, box=False):
        with self._lock:
            self.calls.append((box, ((frame.get("metadata") or {}).get("seq"))))
        if box and self.gate is not None:
            assert self.gate.wait(5.0), "the test never released the sighting"
        return dict(self.reply)

    __call__ = ask

    def direction(self, frame):
        return {"status": "unsupported", "score": None}


def _cloud(frame):
    return {"obstacles_ahead": [], "free_space": "clear", "doorway_visible": False,
            "important_objects": [], "safest_direction": "FORWARD",
            "_navigate": {"reasoning": "test"}}


def _tier(ve, async_cloud=True, scan=None):
    tier = TieredVision(FrameReportedPipeline(TARGET), _cloud, async_cloud=async_cloud,
                        local_identity_fn=ve,
                        local_sighting_fn=functools.partial(ve.ask, box=True),
                        local_direction_fn=ve.direction)
    if scan is not None:
        tier.set_scan_reader(scan, lambda: rg.BODY)
    return tier


def _frame(seq=7, bearing=1.0, image=None, pan=0.0):
    """A frame with its own pixels object (built at run time, never an
    interned literal), unless `image` is given; `image=False`: none."""
    f = {"detections": [{"label": TARGET, "bearing_deg": bearing, "distance_m": 0.3}],
         "pan_deg": pan}
    if image is not False:
        f["image_base64"] = image if image is not None else "".join(["/9j/", str(seq)])
    if seq is not None:
        f["metadata"] = {"seq": seq}
    return f


def _scan(range_m):
    """A 360-beam scan, every return at `range_m` (`ArrivalCheck._window`'s
    convention: body frame, clockwise-positive, 0 ahead)."""
    return lambda: {"usable": True, "ranges_m": [range_m] * 360,
                    "angle_min_deg": -180.0, "angle_increment_deg": 1.0}


class _Watched(threading.Event):
    """`local_done`, telling the test when the arrival has started waiting
    on it -- so a held sighting is released only behind a waiting arrival."""

    def __init__(self):
        super().__init__()
        self.waiting = threading.Event()

    def wait(self, timeout=None):
        self.waiting.set()
        return super().wait(timeout)


def _ask_and_confirm(tier, ve, frame, arrival_frame=None):
    """The tick asks the sighting (held by VE's gate when it has one), the
    arrival's question comes in behind it on another thread, VE finishes."""
    tier(frame)
    watched = None
    if ve.gate is not None:
        q = tier._inflight_question
        assert q is not None and not q.local_done.is_set()
        q.local_done = watched = _Watched()       # VE holds it: nothing set yet
    out = {}
    t = threading.Thread(target=lambda: out.setdefault(
        "v", tier.confirm_local(arrival_frame if arrival_frame is not None else frame)))
    t.start()
    if watched is not None:
        assert watched.waiting.wait(5.0), "the arrival never waited on the sighting"
        ve.gate.set()
    t.join(5.0)
    assert not t.is_alive()
    tier.close()
    return out["v"]


# -- (a) the arrival reuses its frame's sighting -----------------------------

@pytest.mark.parametrize("score,confirmed", [(0.71, True), (0.02, False)])
def test_a_arrival_on_the_sightings_frame_makes_no_second_call(score, confirmed):
    ve = Ve({"status": "answered", "score": score}, gate=threading.Event())
    tier = _tier(ve)
    verdict = _ask_and_confirm(tier, ve, _frame(seq=7))
    assert ve.calls == [(True, 7)], ve.calls          # the sighting alone
    assert verdict["confirmed"] is confirmed and not verdict.get("undecided")
    assert verdict["local_score"] == score and verdict["local_reused"] is True
    assert verdict["tier"] == "local" and verdict["cloud_called"] is False
    assert tier.stats.local["reused_sighting"] == 1
    assert tier.stats.local_calls == 0                # the arrival's own calls


def test_a_synchronous_policy_reuses_too():
    ve = Ve({"status": "answered", "score": 0.9})
    tier = _tier(ve, async_cloud=False)
    verdict = _ask_and_confirm(tier, ve, _frame(seq=3))
    assert ve.calls == [(True, 3)]
    assert verdict["confirmed"] is True and verdict["local_reused"] is True


def test_a_unseqd_frames_match_by_their_pixels_object():
    ve = Ve({"status": "answered", "score": 0.9})
    tier = _tier(ve)
    frame = _frame(seq=None)
    # The runner hands the policy a copy (odometry added); the agent keeps
    # the original: the same pixels object in both.
    tier({**frame, "odometry": {}})
    verdict = tier.confirm_local(frame)
    tier.close()
    assert len(ve.calls) == 1 and verdict["local_reused"] is True


def test_a_frames_without_pixels_match_by_seq():
    """The simulator unrendered: no pixels, so the robot's seq decides (the
    fake VE does not read pixels)."""
    ve = Ve({"status": "answered", "score": 0.9})
    tier = _tier(ve)
    tier(_frame(seq=4, image=False))
    tier.wait_local_free(5.0)
    same = tier.confirm_local(_frame(seq=4, image=False))
    other = tier.confirm_local(_frame(seq=5, image=False))
    tier.close()
    assert same["local_reused"] is True and "local_reused" not in other
    assert len(ve.calls) == 2


def test_a_a_seq_that_restarted_does_not_match_other_pixels():
    """Review: a seq starts again with the robot server; frames with pixels
    go by the pixels' object, never by an equal seq."""
    ve = Ve({"status": "answered", "score": 0.9})
    tier = _tier(ve)
    tier(_frame(seq=412))
    tier.wait_local_free(5.0)
    verdict = tier.confirm_local(_frame(seq=412, image="".join(["/9j/", "after-restart"])))
    tier.close()
    assert len(ve.calls) == 2 and "local_reused" not in verdict


def test_a_another_frame_is_asked_again():
    ve = Ve({"status": "answered", "score": 0.9})
    tier = _tier(ve)
    verdict = _ask_and_confirm(tier, ve, _frame(seq=7), arrival_frame=_frame(seq=8))
    assert ve.calls == [(True, 7), (False, 8)]
    assert verdict["confirmed"] is True and "local_reused" not in verdict
    assert tier.stats.local_calls == 1


def test_a_unseqd_equal_pixels_from_another_frame_are_asked_again():
    ve = Ve({"status": "answered", "score": 0.9})
    tier = _tier(ve)
    tier(_frame(seq=None, image="".join(["/9j/", "same"])))
    verdict = tier.confirm_local(_frame(seq=None, image="".join(["/9j/", "same"])))
    tier.close()
    assert len(ve.calls) == 2 and "local_reused" not in verdict


@pytest.mark.parametrize("reply", [{"status": "timeout", "score": None},
                                   {"status": "unparsed", "score": None},
                                   {"status": "busy", "score": None}])
def test_a_a_sighting_with_no_score_is_not_reused(reply):
    ve = Ve(reply)
    tier = _tier(ve)
    verdict = _ask_and_confirm(tier, ve, _frame(seq=7))
    assert len(ve.calls) == 2                          # asked again
    assert verdict.get("undecided") and "local_reused" not in verdict


def test_a_a_band_score_is_reused_and_stays_undecided():
    ve = Ve({"status": "answered", "score": 0.3})
    tier = _tier(ve)
    verdict = _ask_and_confirm(tier, ve, _frame(seq=7))
    assert len(ve.calls) == 1
    assert verdict["undecided"] is True and verdict["local_reused"] is True


def test_a_a_sighting_from_before_a_stop_is_not_reused():
    ve = Ve({"status": "answered", "score": 0.9})
    tier = _tier(ve)
    tier(_frame(seq=7))
    tier.wait_local_free(5.0)
    tier.reset_epoch()                                 # a new mission
    verdict = tier.confirm_local(_frame(seq=7))
    tier.close()
    assert len(ve.calls) == 2 and "local_reused" not in verdict


# -- (b) no box is read on at an arrival --------------------------------------

def _sighting_box(scan=None, **frame_kw):
    ve = Ve({"status": "answered", "score": 0.9})
    tier = _tier(ve, async_cloud=False, scan=scan)
    tier(_frame(**frame_kw))
    tier.close()
    assert len(ve.calls) == 1, ve.calls
    return ve.calls[0][0], tier


def test_b_a_sighting_on_an_arrival_frame_asks_no_box():
    box, tier = _sighting_box(scan=_scan(ARRIVAL_RADIUS_M - 0.15))
    assert box is False
    assert tier.stats.local["sighting_no_box"] == 1


@pytest.mark.parametrize("why,scan,frame_kw", [
    ("far", _scan(ARRIVAL_RADIUS_M + 0.30), {}),
    ("off centre", _scan(0.25), {"bearing": 10.0}),
    ("panned", _scan(0.25), {"pan": 20.0}),
    ("no scan reader", None, {}),
])
def test_b_any_other_sighting_asks_its_box(why, scan, frame_kw):
    box, _ = _sighting_box(scan=scan, **frame_kw)
    assert box is True, why


def test_b_a_scan_that_fails_or_is_unusable_asks_the_box():
    def broken():
        raise RuntimeError("robot server gone")
    assert _sighting_box(scan=broken)[0] is True
    assert _sighting_box(scan=lambda: {"usable": False, "ranges_m": []})[0] is True


# -- (b) through the mission path (MissionRunner -> agent -> safety) ----------

class SeqRobot(MockRobot):
    """MockRobot whose frames carry the robot's seq, as the Rover's camera
    stream stamps them (`robot/camera_stream.py`)."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._seq = 0

    def get_camera_frame(self):
        frame = super().get_camera_frame()
        self._seq += 1
        frame["metadata"] = {**(frame.get("metadata") or {}), "seq": self._seq}
        return frame


class TruthVe(Ve):
    """Yes when the frame's ground truth holds the target, no otherwise."""

    def __init__(self, target):
        super().__init__({})
        self.target = target

    def ask(self, frame, box=False):
        seen = any(self.target in str(d.get("label", "")).lower()
                   for d in frame.get("detections") or [])
        self.reply = {"status": "answered", "score": 1.0 if seen else 0.0}
        return super().ask(frame, box=box)

    __call__ = ask


def test_b_mission_the_runner_hands_over_the_scan_and_the_arrival_frame_asks_no_box():
    """The pinned case: `scaled_house`, the red backpack, the board's local
    pace (1), a staleness floor of 1 frame, the policy synchronous (no
    race between the worker and the next tick). VE answers at once, so the
    sighting lands on the arrival streak's first frame (centred, within the
    radius) and the arrival frame asks its own question: (a) does not arise
    here; (b) does, through the runner's scan reader."""
    target = "red backpack"
    grid = build_world("scaled_house")
    robot = SeqRobot(grid, render=False)
    sight, ident = TruthVe(target), TruthVe(target)
    tier = TieredVision(FrameReportedPipeline(target), _cloud, confirm_vision_fn=_cloud,
                        async_cloud=False, steer_on_sight=True, hold_goal=True,
                        local_cold_search_after=1, stale_after=1,
                        local_identity_fn=ident,
                        local_sighting_fn=functools.partial(sight.ask, box=True))
    readers = []
    hand_over = tier.set_scan_reader
    tier.set_scan_reader = lambda fn, body_fn=None: (readers.append(fn), hand_over(fn, body_fn))
    try:
        runner = MissionRunner(robot, target_object=target, policy="tiered",
                               vision_fn=tier, tier_search="explore",
                               navigator=FakeNav(robot), world=MockWorld(grid),
                               max_steps=200, clock=lambda: grid.sim_time,
                               idle=robot.pass_time, vision_timeout_s=5.0)
        runner.start()
        ticks = 0
        while runner.tick() and ticks < 5000:
            ticks += 1
        status = runner.status()
    finally:
        tier.close()
    assert status["outcome"] == FOUND, status["log_tail"][-3:]
    assert readers and all(callable(r) for r in readers)   # the runner's hand-over
    assert tier._scan_fn is None                           # close() drops it
    no_box = [seq for box, seq in sight.calls if box is False]
    assert len(no_box) == 1 and tier.stats.local["sighting_no_box"] == 1, sight.calls
    # The arrival's own question came on the next frame, about it.
    assert ident.calls == [(False, no_box[0] + 1)], ident.calls
    assert status["arrival_verdicts"][-1]["confirmed"] is True
    assert all(box is True for box, seq in sight.calls if seq < no_box[0])


# -- the bug pass's fixes ------------------------------------------------------

def test_a_reuse_needs_no_free_ve_behind_an_abandoned_check():
    """An earlier arrival check the runner gave up on still holds VE: the
    frame's own sighting score decides anyway (no call is made), where an
    ask would have been counted `busy`."""
    ve = Ve({"status": "answered", "score": 0.9})
    tier = _tier(ve)
    tier(_frame(seq=7))
    tier.wait_local_free(5.0)
    tier._local_inflight = 99                       # an abandoned check, still out
    verdict = tier.confirm_local(_frame(seq=7) | {"image_base64": tier._sighting_q.frame_image})
    tier.close()
    assert verdict["confirmed"] is True and verdict["local_reused"] is True
    assert "unable_inflight" not in tier.stats.local


def test_b_a_closed_policy_takes_no_scan_reader():
    tier = _tier(Ve({"status": "answered", "score": 0.9}))
    tier.close()
    tier.set_scan_reader(_scan(0.25))               # an abandoned frame, late
    assert tier._scan_fn is None and tier._sighting_q is None
