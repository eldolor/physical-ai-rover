# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.353.C: the cold search's spin guard counts the turn the body REPORTS.

The Rover pivots about 0.45 of what it is told on hardwood (3.352's D2), and
in the gym (3.353.A) many turns were not carried out at all, so a guard that
summed commanded degrees fired after about 330 turned. The criteria are in
`docs/plans/ros-alignment/3.353-find-gym-tuning.md` section C.

The simulator models no pivot scrub (`track_scrub` lives only in `robot/`),
so the 0.45 body here is a test double: `MockRobot` with every turn's target
scaled, whose odometry then reports the turn it really made.
"""

import json
from pathlib import Path

from brain.perceive import FrameReportedPipeline
from brain.tiered import (DEFAULT_SPIN_GUARD_AFTER, SPIN_GUARD_COMMANDED_CEILING,
                          TieredVision)
from control.mission_runner import MissionRunner
from sim.maps import build_world
from sim.mock_robot import MockRobot
from tests.conftest import mock_world_for

BAR = DEFAULT_SPIN_GUARD_AFTER * 90          # 720
RESULTS = Path(__file__).resolve().parents[1] / "evaluations" / "find-gym-3353" / "results"


def _cloud(frame):
    """A cloud that never sees the target and always says search right."""
    return {"obstacles_ahead": [], "free_space": "unknown", "doorway_visible": False,
            "important_objects": [], "safest_direction": "RIGHT",
            "_navigate": {"target_visible": False}}


def _tier(**kw):
    return TieredVision(FrameReportedPipeline("unicorn"), _cloud, hold_goal=True, **kw)


def _odo(heading, usable=True):
    return {"usable": usable, "distance_m": 0.0 if usable else None,
            "heading_deg": heading if usable else None}


class _ScrubbingRobot(MockRobot):
    """Pivots carry `ratio` of what they are told."""

    ratio = 1.0

    def verb_plan(self, action, speed=50, duration=0.5, angle=90):
        if action in ("LEFT", "RIGHT") and angle:
            angle = abs(angle) * self.ratio
        return super().verb_plan(action, speed=speed, duration=duration, angle=angle)


def _spin_on(ratio, *, measured=True, steps=60):
    """A mission that never sees its target, through the whole path; the
    body's own turning (ground truth) before the guard's first FORWARD."""
    grid = build_world("scaled_house")
    grid.x, grid.y = 13.5, 4.5
    robot = _ScrubbingRobot(grid, render=False)
    robot.ratio = ratio
    tier = _tier(spin_guard_measured=measured)
    runner = MissionRunner(robot, target_object="unicorn", max_steps=steps,
                           policy="tiered", vision_fn=tier, world=mock_world_for(robot))
    runner.start()
    turned, last = 0.0, grid.heading_deg
    while runner.tick():
        h = runner.agent.history[-1]
        if "spin guard" in ((h.scene.get("_navigate") or {}).get("reasoning") or ""):
            return turned, h
        now = grid.heading_deg
        turned += abs((now - last + 180.0) % 360.0 - 180.0)
        last = now
    raise AssertionError(f"the guard never fired in {steps} steps")


# -- C1 -----------------------------------------------------------------------

def test_c1_a_body_turning_045_of_commanded_turns_two_rotations_before_the_guard():
    """C1's lower bar MET; its upper bound (720 + one step, 740.25) FAILED as
    written: the frame the measured count crossed 720 (729) was a
    cold-search cloud frame, and a cloud's turn is not spin-guarded (dev's
    rule too), so the guard fired one step later, at 37 x 20.25."""
    turned, step = _spin_on(0.45)
    assert turned >= 700, turned
    assert round(turned, 2) == round(37 * 45 * 0.45, 2), turned
    # The line carries the count that fired it, read before the reset
    # (review: it read 0): 37 turns of 20.25 read back, each to 0.1 deg.
    assert "(turned 747.4 by odometry; 1665 commanded)" in step.scene["_navigate"]["reasoning"]
    assert step.scene["_tier"]["spin_guard"]["basis"] == "odometry"


def test_c1_the_defect_commanded_count_fires_after_about_330_turned():
    """dev's count, kept behind the switch: the gym's "720" was ~330."""
    turned, _ = _spin_on(0.45, measured=False)
    assert 300 <= turned < 340, turned


def test_c1_a_body_that_turns_as_told_fires_where_it_always_did():
    turned_measured, _ = _spin_on(1.0)
    turned_commanded, _ = _spin_on(1.0, measured=False)
    assert round(turned_measured, 6) == round(turned_commanded, 6) == BAR


# -- C3 and C5 ----------------------------------------------------------------

def _actions(tier, headings):
    out = []
    for h in headings:
        frame = {"detections": []}
        if h is not None:
            frame["odometry"] = _odo(h)
        out.append(tier(frame)["safest_direction"])
    return out


def test_c3_a_held_turn_adds_nothing_and_c5_the_ceiling_still_fires():
    tier = _tier()
    acts = _actions(tier, [10.0] * 60)        # the heading never moves
    first = acts.index("FORWARD")
    ceiling = BAR * SPIN_GUARD_COMMANDED_CEILING  # 1,800
    # Every turn before it a 45-degree search step: 40 of them reach 1,800.
    assert set(acts[:first]) == {"RIGHT"}, acts
    assert first == int(ceiling // 45), (first, acts)
    assert tier._turn_measured_deg == 0.0 or first == 0


def test_c3_a_part_carried_turn_adds_what_it_carried():
    tier = _tier()
    _actions(tier, [0.0])                      # mission start: one 45 told
    headings = [10.0 * i for i in range(1, 6)]  # each 45 told carries 10
    _actions(tier, headings)
    # Five turns read back at 10 each, the sixth still pending at its 45 --
    # and 270 commanded over the ceiling (108) is the larger.
    assert tier._turn_measured_deg == 50.0
    assert tier._consecutive_turn_deg == max(50.0 + 45.0,
                                             6 * 45 / SPIN_GUARD_COMMANDED_CEILING)
    assert tier._spin_readout()["basis"] == "odometry"


def test_c3_a_heading_that_wraps_counts_the_short_way_round():
    tier = _tier()
    _actions(tier, [350.0, 25.0])
    assert tier._turn_measured_deg == 35.0


def test_a_turn_counts_at_most_what_it_was_told():
    """A heading that jumps (a backend restarted under the mission) must not
    fire the guard early (review)."""
    tier = _tier()
    _actions(tier, [0.0, 170.0])
    assert tier._turn_measured_deg == 45.0


def test_a_missions_end_clears_a_pending_turn():
    tier = _tier()
    _actions(tier, [0.0, 20.0])
    tier.reset_epoch()
    assert (tier._consecutive_turn_deg, tier._turn_pending_deg,
            tier._turn_measured_deg, tier._last_heading) == (0.0, 0.0, 0.0, None)


def test_a_forward_clears_the_run():
    tier = _tier()
    _actions(tier, [0.0, 20.0, 40.0])
    tier._note_action("FORWARD")
    assert (tier._consecutive_turn_deg, tier._turn_commanded_deg,
            tier._turn_measured_deg, tier._turn_pending_deg) == (0.0, 0.0, 0.0, 0.0)


# -- C4 -----------------------------------------------------------------------

def test_c4_no_odometry_heading_counts_commanded_exactly_as_before():
    on, off = _tier(), _tier(spin_guard_measured=False)
    assert _actions(on, [None] * 40) == _actions(off, [None] * 40)
    assert on._spin_readout()["basis"] == "commanded (no odometry heading)"
    assert on._spin_readout()["fallbacks"] > 0
    assert off._spin_readout()["basis"] == "commanded (measured count off)"


def test_c4_an_unusable_reading_falls_back_for_that_turn_only():
    tier = _tier()
    tier({"detections": [], "odometry": _odo(0.0)})
    tier({"detections": [], "odometry": _odo(None, usable=False)})   # 45 told, unread
    tier({"detections": [], "odometry": _odo(5.0)})                  # from None: told
    tier({"detections": [], "odometry": _odo(15.0)})                 # 10 measured
    assert tier._turn_measured_deg == 45.0 + 45.0 + 10.0
    assert tier._spin_fallbacks == 2


def test_c4_the_guards_line_names_its_basis():
    tier = _tier()
    acts = []
    for _ in range(25):
        scene = tier({"detections": []})
        acts.append(scene["safest_direction"])
        if scene["safest_direction"] == "FORWARD":
            why = scene["_navigate"]["reasoning"]
            break
    assert "by commanded (no odometry heading)" in why, why


# -- the switch -----------------------------------------------------------------

def test_the_switch_is_on_by_default():
    # No `tier_spin_guard_measured` config key yet: config/robot.yaml and
    # control/brain_config.py are inside 3.335's claim (3.353.C's results).
    assert _tier().spin_guard_measured is True
    assert "measured=True" in _tier().describe_tree()


# -- C2 and C6: the recorded sweep ---------------------------------------------

def _summary(name):
    return json.loads((RESULTS / name).read_text())["summary"]


def test_c2_and_c6_the_recorded_sweep():
    """The numbers 3.353.C records (evaluations/find-gym-3353/sweep.py), pinned
    so a later edit of the files is seen; the sweep itself is too slow for
    the suite (690 missions an arm)."""
    dev, new = _summary("dev-1.0-60.json"), _summary("measured-1.0-60.json")
    assert new["missions"] == dev["missions"] == 690
    # C2: not below dev's by more than 0.5 points, >= 95 %; steps not up > 0.5.
    assert new["rate"] >= dev["rate"] - 0.005 and new["rate"] >= 0.95
    assert new["mean_steps_to_arrive"] <= dev["mean_steps_to_arrive"] + 0.5
    # Measured 2026-12-08: every one of the 690 missions identical to dev's.
    assert (new["arrived"], new["mean_steps_to_arrive"], new["spin_guard_fires"]) == (
        dev["arrived"], dev["mean_steps_to_arrive"], dev["spin_guard_fires"]) == (689, 15.41, 25)
    # C6: the 0.45 body at 120 steps arrives >= 95 %. Dev's arrived as often
    # (690/690): these starts all see the target within one rotation, so the
    # sweep does not tell the two counts apart; what changed is the guard's
    # 13 early FORWARDs, now 0.
    scrub_dev, scrub_new = _summary("dev-0.45-120.json"), _summary("measured-0.45-120.json")
    assert scrub_new["missions"] == scrub_dev["missions"] == 690
    assert scrub_new["rate"] >= 0.95
    assert (scrub_dev["rate"], scrub_dev["spin_guard_fires"]) == (1.0, 13)
    assert scrub_new["spin_guard_fires"] == 0
