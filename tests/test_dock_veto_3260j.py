# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.260.J: the dock return gives up a goal the robot server's veto run calls
`vetoed` (explore's 3.245 rule), not at its own STUCK_S
(docs/plans/ros-alignment/3.260-nav2-cancel-on-drop.md, bars J1-J3).

`ReturnTrip` over a nav whose `get_goal()` carries the server's `vetoed`
snapshot (`robot/veto_run.py`'s shape: `for_s`, `age_s`, `n`, `source`) for a
run of refused twists that starts a moment after each goal is sent and lasts
while the goal is active, on the test clock (the trip's idle advances it).
"""

import pytest

import brain.dock as dock
import brain.explore as explore
from tests.test_trap_3172 import _STILL, _Clock, _Nav, _Safety

DOCK = {"x_m": 1.0, "y_m": 1.0, "theta": 0.0}
RUN_DELAY_S = 0.2           # the first refused twist after the goal is taken
J1_SLACK_S = 2.0            # J1: cancelled <= VETO_STALL_S + 2 s after the run began
J3_BOUND_S = 90.0


class _VetoNav(_Nav):
    """nav2 holding a goal it cannot drive, the server refusing its twists.

    `run`: "live" -- one run from RUN_DELAY_S after each send while the goal is
    active (for_s grows with the clock); "old" -- a run already `old_s` long at
    the send (3.260.I's replay: `for_s` 99); "short" -- runs of `short_s` with
    the server's 1 s gap and more between them (for_s never reaches 3);
    None -- no `vetoed` key at all."""

    def __init__(self, clock, run="live", source="floor_band", short_s=2.5, old_s=99.0):
        super().__init__()
        self.clock, self.run, self.source = clock, run, source
        self.short_s, self.old_s = short_s, old_s
        self.sent_at = None
        self.cancelled_at = []

    def set_goal(self, x, y):
        self.sent_at = self.clock()
        return super().set_goal(x, y)

    def cancel_goal(self):
        self.cancelled_at.append(self.clock())
        super().cancel_goal()

    def _snapshot(self):
        now = self.clock()
        since = now - self.sent_at
        if self.run == "live":
            if since < RUN_DELAY_S:
                return None
            return {"for_s": round(since - RUN_DELAY_S, 2), "age_s": 0.0, "n": 1,
                    "source": self.source}
        if self.run == "old":
            return {"for_s": round(self.old_s + since, 2), "age_s": 0.0, "n": 900,
                    "source": self.source}
        if self.run == "short":
            period = self.short_s + 1.5         # a run, then quiet past the 1 s gap
            into = since % period
            if into <= self.short_s:
                return {"for_s": round(into, 2), "age_s": 0.0, "n": 1, "source": self.source}
            age = into - self.short_s
            if age > 1.0:                       # VETO_GAP_S: over
                return None
            return {"for_s": self.short_s, "age_s": round(age, 2), "n": 1, "source": self.source}
        return None

    def get_goal(self):
        reply = {"goal": self.goal}
        if self.goal and self.goal.get("state") == "active":
            snap = self._snapshot()
            if snap is not None:
                reply["vetoed"] = snap
        return reply


def _trip(run="live", pose=lambda: dict(_STILL), refuse=("REVERSE",), **kw):
    clock = _Clock()
    nav, safety = _VetoNav(clock, run=run, **kw), _Safety(refuse=refuse)
    trip = dock.ReturnTrip(DOCK, nav, safety, pose, clock, idle=clock.idle)
    return trip, nav, safety, clock


def _until(trip, done, n=5000):
    for _ in range(n):
        if done():
            return
        assert trip.step() is None
    raise AssertionError("never happened")


def _run(trip, n=20000):
    for _ in range(n):
        got = trip.step()
        if got is not None:
            return got
    raise AssertionError("never ended")


def test_the_rule_uses_explores_values():
    assert dock.VETO_STALL_S == explore.VETO_STALL_S == 3.0
    assert dock.VETO_RESTART_S == explore.VETO_RESTART_S


# ---------- J1: a vetoed goal is given up within VETO_STALL_S + 2 s ----------

@pytest.mark.parametrize("source", ["floor_band", "drop_edge", "depth_grid"])
def test_j1_a_vetoed_goal_is_cancelled_soon_after_the_run_reaches_3_s(source):
    """Red on dev: held 45.0 s (`return_stretches.py reproduce()`)."""
    trip, nav, _, clock = _trip(source=source)
    _until(trip, lambda: nav.cancels)
    run_began = nav.sent_at + RUN_DELAY_S
    held = nav.cancelled_at[0] - run_began
    assert explore.VETO_STALL_S <= held <= explore.VETO_STALL_S + J1_SLACK_S, held
    assert held < dock.STUCK_S
    assert any("vetoed: refused" in ln and source in ln for ln in trip.log)


def test_j1_a_run_older_than_the_goal_counts_from_the_send():
    """The send clamp, defensively: the robot server resets its run when a
    goal is taken or cancelled (`ros_veto.reset()`), so a run older than the
    goal is only a race (a refusal stamped before the reset landing after it)
    or an older server. 3.260.I's replay shape, `for_s` 99 at the send: given
    up 3 s after the goal was taken, never at once."""
    trip, nav, _, _ = _trip(run="old")
    _until(trip, lambda: nav.cancels)
    held = nav.cancelled_at[0] - nav.sent_at
    assert explore.VETO_STALL_S <= held <= explore.VETO_STALL_S + J1_SLACK_S, held


def test_j1_the_cancel_is_followed_by_the_same_back_off_and_a_new_goal():
    trip, nav, safety, _ = _trip()
    _until(trip, lambda: safety.asked)
    assert nav.cancels == 1 and safety.asked[0][0] == "REVERSE"
    trip.step()                                     # the refused back-off's creep
    assert safety.asked[1] == ("FORWARD", {"speed": dock.NUDGE_SPEED, "duration": dock.NUDGE_S})
    trip.step()
    assert nav.sent == 2 and trip.stuck_rounds == 1


# ---------- J2: no vetoed, a short run or a moving robot: as before ----------

def test_j2_no_vetoed_key_waits_out_stuck_s():
    trip, nav, _, _ = _trip(run=None)
    _until(trip, lambda: nav.cancels)
    assert nav.cancelled_at[0] - nav.sent_at >= dock.STUCK_S


@pytest.mark.parametrize("short_s", [1.0, 2.5, 2.95])
def test_j2_runs_under_3_s_never_give_the_goal_up_early(short_s):
    trip, nav, _, _ = _trip(run="short", short_s=short_s)
    _until(trip, lambda: nav.cancels)
    assert nav.cancelled_at[0] - nav.sent_at >= dock.STUCK_S


def test_j2_a_moving_robot_is_never_cancelled_under_a_vetoed_run():
    pose = dict(_STILL)

    def moving():
        pose["x_m"] += 0.02                         # 0.06 m between two half-second polls
        return dict(pose)
    trip, nav, safety, clock = _trip(pose=moving)
    for _ in range(600):
        assert trip.step() is None
    assert clock.t >= 200.0 and nav.cancels == 0 and not safety.asked


def test_j2_an_unusable_pose_decides_nothing():
    trip, nav, _, _ = _trip(pose=lambda: {"usable": False})
    for _ in range(200):
        assert trip.step() is None
    assert nav.cancels == 0


@pytest.mark.parametrize("bad", [{"for_s": "x"}, {"for_s": float("nan")}, {"n": 3},
                                 {"for_s": 9.0, "age_s": float("inf")}, "vetoed", 7])
def test_j2_an_unreadable_vetoed_decides_nothing(bad):
    trip, nav, _, _ = _trip(run=None)
    real = nav.get_goal

    def odd():
        r = real()
        if r["goal"]:
            r["vetoed"] = bad
        return r
    nav.get_goal = odd
    _until(trip, lambda: nav.cancels)
    assert nav.cancelled_at[0] - nav.sent_at >= dock.STUCK_S


# ---------- J3: a return wedged at one place ends no_motion fast ----------

def test_j3_a_wedged_return_ends_no_motion_within_the_rounds_and_90_s():
    """Red on dev: 4 x 45 s = 180 s+ (the trap test's 240 s bound)."""
    trip, nav, _, clock = _trip()
    state, reason = _run(trip)
    assert state == dock.FAILED and reason.startswith("no_motion")
    assert nav.cancels == dock.STUCK_ROUNDS
    assert trip.stuck_rounds == dock.STUCK_ROUNDS + 1
    assert clock.t <= J3_BOUND_S, clock.t


def test_j3_the_last_stall_names_the_veto_in_the_reason():
    trip, _, _, _ = _trip()
    _, reason = _run(trip)
    assert reason.startswith("no_motion") and "vetoed, refused" in reason


def test_a_correcting_goal_keeps_stuck_s_under_a_vetoed_run():
    """Review: beside the dock a correcting goal's pivot under clamped forward
    moves is its work; the veto rule is not applied there (no data on it)."""
    trip, nav, safety, clock = _trip(refuse=())
    trip.fine, trip.state = True, "goal"
    _until(trip, lambda: trip.state == "final")
    assert nav.cancels == 1 and not safety.asked
    assert nav.cancelled_at[0] - nav.sent_at >= dock.STUCK_S
