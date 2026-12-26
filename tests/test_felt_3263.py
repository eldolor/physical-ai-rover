# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.263: stuck with the wheels slipping -- the rule (`brain/felt.py`), the
simulator's slip (`sim/mock_robot.py` `slip_low`), explore's felt mark, its
work-around and its switch. The sweep's numbers are in
`tests/test_felt_sweep_3263.py`; this file is the mechanism."""

import math
import random

import pytest

from brain import felt
from brain import hazards as hazards_mod
from brain.explore import ExploreAgent
from brain.memory import MissionMemory
from robot.safety import FOOTPRINT_LENGTH_M
from sim.grid_world import GridWorld
from sim.mock_robot import WHEEL_RADIUS_M, MockRobot
from sim.mock_world import MockWorld


def _odo(d):
    return {"usable": True, "distance_m": d, "heading_deg": 0.0}


def _pose(x, y, h=90.0, map_id="m"):
    return {"usable": True, "x_m": x, "y_m": y, "heading_deg": h, "map_id": map_id}


# ---------------- the rule ----------------

def test_the_constants_agree_with_the_hazard_list():
    assert felt.FELT_HALF_M == hazards_mod.HALF_M
    assert felt.felt_ahead_m(FOOTPRINT_LENGTH_M) == pytest.approx(FOOTPRINT_LENGTH_M / 2 + hazards_mod.HALF_M)
    assert felt.FELT_TTL_S <= hazards_mod.NAV_MAX_TTL_S


def test_slip_is_wheels_turning_while_the_world_stays():
    w = felt.SlipWatch()
    out = None
    for k in range(6):                       # 0.2 m/s by the wheels, the pose still
        out = w.sample(float(k), _odo(0.2 * k), _pose(1.0, 1.0)) or out
    assert out is not None and out["wheel_m"] >= felt.SLIP_WHEEL_M and out["world_m"] == 0.0


def test_driving_is_not_slip():
    w = felt.SlipWatch()
    for k in range(20):
        assert w.sample(float(k), _odo(0.2 * k), _pose(1.0 + 0.2 * k, 1.0)) is None


def test_standing_still_and_pivots_are_not_slip():
    w = felt.SlipWatch()
    for k in range(20):                      # a pivot adds no path
        assert w.sample(float(k), _odo(0.5), _pose(1.0, 1.0, h=10.0 * k)) is None


def test_a_verdict_needs_its_span_and_a_second_sample():
    w = felt.SlipWatch()
    assert w.sample(0.0, _odo(0.0), _pose(0, 0)) is None
    assert w.sample(1.5, _odo(0.5), _pose(0, 0)) is None    # 1.5 s < SLIP_SPAN_S
    assert w.sample(2.0, _odo(0.6), _pose(0, 0)) is None    # the first that reads stuck
    assert w.sample(2.5, _odo(0.7), _pose(0, 0)) is not None
    w = felt.SlipWatch()                                     # one stuck reading between two clear
    for t, d, x in ((0, 0, 0), (2, 0.4, 0.0), (3, 0.6, 0.6), (4, 0.8, 0.8)):
        assert w.sample(float(t), _odo(d), _pose(x, 0)) is None


def test_a_turn_about_is_not_slip():
    """Out 0.12 m, about 180 degrees, back 0.12 m: the wheels claim 0.24 m and
    the pose nets nothing -- not judged."""
    w = felt.SlipWatch()
    seq = [(0.0, 0.0, 0.0, 90.0), (0.5, 0.06, 0.06, 90.0), (1.0, 0.12, 0.12, 90.0),
           (2.0, 0.12, 0.12, 180.0), (3.0, 0.12, 0.12, 270.0), (3.5, 0.18, 0.06, 270.0),
           (4.0, 0.24, 0.0, 270.0), (4.5, 0.24, 0.0, 270.0)]
    for t, d, x, h in seq:
        assert w.sample(t, _odo(d), _pose(x, 0.0, h)) is None


def test_anything_unusable_starts_the_window_again():
    for bad in ({"usable": False}, None, {"usable": True, "distance_m": float("nan")}):
        w = felt.SlipWatch()
        w.sample(0.0, _odo(0.0), _pose(0, 0))
        w.sample(1.0, _odo(0.3), _pose(0, 0))
        w.sample(1.5, bad, _pose(0, 0))
        assert w.sample(2.5, _odo(0.6), _pose(0, 0)) is None      # only 1 s since the gap
    w = felt.SlipWatch()
    w.sample(0.0, _odo(0.0), _pose(0, 0))
    w.sample(1.0, _odo(0.3), _pose(0, 0, map_id="other"))         # a new map
    assert w.sample(2.5, _odo(0.6), _pose(0, 0, map_id="other")) is None
    w = felt.SlipWatch()
    w.sample(0.0, _odo(5.0), _pose(0, 0))
    w.sample(1.0, _odo(0.1), _pose(0, 0))                          # a board reboot
    assert w.sample(2.5, _odo(0.6), _pose(0, 0)) is None


def test_a_slam_snap_back_is_still_slip():
    """The pose rides the wheels for 5 cm, then snaps back (net, not path)."""
    w = felt.SlipWatch()
    out = None
    for k in range(12):
        t = 0.25 * k
        lead = (0.05 * k) % 0.05 + 0.04 * (k % 2)
        out = w.sample(t, _odo(0.2 * t), _pose(1.0 + lead, 1.0)) or out
    assert out is not None


def test_the_absolute_cap_keeps_a_loop_closure_from_reading_as_slip():
    assert not felt.slipped(1.0, 0.2)        # under the ratio, over the cap
    assert felt.slipped(1.0, 0.1)
    assert not felt.slipped(0.1, 0.0)        # under the wheels' floor


def test_level_driving_never_slips_over_ten_thousand_seconds():
    """Criterion 4's synthetic half: straight runs, arcs, pivots and stops,
    2 cm of pose jitter, SLAM snaps up to 5 cm, 1 % wheel scale error, at
    a 0.5 s tick: no verdict."""
    rng = random.Random(3263)
    w = felt.SlipWatch()
    t, x, y, h, wheel, lead = 0.0, 0.0, 0.0, 0.0, 0.0, 0.0
    verdicts = 0
    while t < 10000.0:
        kind = rng.choice(("straight", "arc", "pivot", "stop", "slow"))
        v = {"straight": 0.2, "arc": 0.15, "pivot": 0.0, "stop": 0.0, "slow": 0.06}[kind]
        om = {"arc": rng.choice((-0.8, 0.8)), "pivot": rng.choice((-1.0, 1.0))}.get(kind, 0.0)
        for _ in range(rng.randint(2, 30)):
            dt = 0.5
            h += math.degrees(om * dt)
            x += v * dt * math.sin(math.radians(h))
            y -= v * dt * math.cos(math.radians(h))
            wheel += v * dt * (1.0 + 0.01)
            lead = 0.0 if lead > 0.05 else lead + v * dt * rng.uniform(0.0, 0.1)
            t += dt
            p = _pose(x + lead + rng.gauss(0, 0.02), y + rng.gauss(0, 0.02), h)
            verdicts += w.sample(t, _odo(wheel), p) is not None
    assert verdicts == 0


def test_a_straight_move_judged_whole():
    assert felt.verb_slip(_odo(1.0), _odo(1.458), _pose(0.84, 1.21), _pose(0.84, 1.22)) is not None
    assert felt.verb_slip(_odo(1.0), _odo(1.3), _pose(0, 0), _pose(0, 0.3)) is None
    assert felt.verb_slip(_odo(1.0), _odo(1.1), _pose(0, 0), _pose(0, 0)) is None   # a creep
    assert felt.verb_slip({"usable": False}, _odo(2.0), _pose(0, 0), _pose(0, 0)) is None
    assert felt.verb_slip(_odo(1.0), _odo(2.0), _pose(0, 0), _pose(0, 0, map_id="n")) is None


def test_the_mark_is_ahead_of_the_bumper_or_astern():
    # compass heading 90 = east (+x)
    x, y = felt.felt_point(_pose(1.0, 1.0, 90.0), 1.0, felt.felt_ahead_m(FOOTPRINT_LENGTH_M))
    assert (x, y) == pytest.approx((1.0 + felt.felt_ahead_m(FOOTPRINT_LENGTH_M), 1.0))
    x, y = felt.felt_point(_pose(1.0, 1.0, 0.0), -1.0, felt.felt_ahead_m(FOOTPRINT_LENGTH_M))          # facing -y, astern is +y
    assert (x, y) == pytest.approx((1.0, 1.0 + felt.felt_ahead_m(FOOTPRINT_LENGTH_M)))


def test_crosses():
    assert felt.crosses((0, 0), (2, 0), (1, 0.2), 0.15, 0.1)
    assert not felt.crosses((0, 0), (2, 0), (1, 0.5), 0.15, 0.1)
    assert not felt.crosses((0, 0), (0.5, 0), (1, 0), 0.15, 0.1)
    assert felt.crosses((1, 0), (1, 0), (1, 0), 0.15, 0.0)


# ---------------- the simulator ----------------

ROOM = ["#" * 12] + ["#" + "." * 10 + "#" for _ in range(10)] + ["#" * 12]


def _push(height, slip):
    w = GridWorld(ROOM, {"r": set()}, objects={(7, 5): "board"}, object_heights={"board": height})
    w.x, w.y, w.theta = 4.5, 5.5, 0.0
    r = MockRobot(w, render=False, slip_low=slip)
    r.set_wheel_velocity(0.2 / WHEEL_RADIUS_M, 0.2 / WHEEL_RADIUS_M)
    for _ in range(100):
        r.advance(0.05)
    return w, r


def test_held_by_a_low_thing_the_wheels_count_the_command():
    w, r = _push(0.04, True)
    assert r.get_odometry()["distance_m"] == pytest.approx(1.0, abs=1e-3)   # 5 s at 0.2 m/s
    assert r.slip_m > 0.3 and r.slip_s > 1.5 and r.slip_fwd_m == pytest.approx(r.slip_m)
    moved = (w.x - 4.5) * 0.3
    assert r.get_odometry()["distance_m"] - r.slip_m == pytest.approx(moved, abs=1e-3)


def test_a_tall_thing_or_slip_off_stops_the_encoders_as_before():
    for height, slip in ((0.5, True), (0.04, False)):
        w, r = _push(height, slip)
        assert r.slip_m == 0.0
        assert r.get_odometry()["distance_m"] == pytest.approx((w.x - 4.5) * 0.3, abs=1e-6)


def test_slip_is_off_unless_asked(monkeypatch):
    monkeypatch.delenv("SIM_SLIP_LOW", raising=False)
    assert MockRobot(GridWorld(ROOM, {"r": set()}), render=False).slip_low is False
    monkeypatch.setenv("SIM_SLIP_LOW", "1")
    assert MockRobot(GridWorld(ROOM, {"r": set()}), render=False).slip_low is True


# ---------------- explore ----------------

class _Nav:
    def __init__(self):
        self.goal, self.sent, self.spots = None, [], None

    def set_goal(self, x, y):
        self.sent.append((x, y))
        self.goal = {"state": "active", "x_m": x, "y_m": y}
        return {"accepted": True}

    def get_goal(self):
        return {"goal": self.goal, "plan": []}

    def cancel_goal(self):
        if self.goal:
            self.goal["state"] = "canceled"
        return {}

    def set_hazards(self, spots, map_id=None):
        self.spots = spots
        return {"accepted": True}


def _agent(felt_on=True):
    w = GridWorld(ROOM, {"r": set()}, objects={(7, 5): "board"}, object_heights={"board": 0.04})
    w.x, w.y, w.theta = 4.5, 5.5, 0.0            # facing east (+x)
    robot = MockRobot(w, render=False, slip_low=True)
    nav = _Nav()
    agent = ExploreAgent(robot, MissionMemory(mission="m", target_object="purple elephant"),
                         navigator=nav, clock=lambda: w.sim_time, world=MockWorld(w))
    if felt_on:
        agent.felt = felt.SlipWatch()
    return agent, robot, w, nav


def _drive_goal_into_the_board(agent, robot, w, nav, ticks=12):
    agent._send(2.85, 1.65, "frontier", w.sim_time)
    for _ in range(ticks):
        robot.set_wheel_velocity(0.2 / WHEEL_RADIUS_M, 0.2 / WHEEL_RADIUS_M)
        for _ in range(10):
            robot.advance(0.05)
        robot.set_wheel_velocity(0.0, 0.0)
        agent.step()
        if agent._goal is None:
            break


def test_a_goal_held_by_a_board_ends_felt_marked_and_charged():
    agent, robot, w, nav = _agent()
    _drive_goal_into_the_board(agent, robot, w, nav)
    felt_ev = [e for e in agent.events if e["event"] == "felt"]
    assert len(felt_ev) == 1 and felt_ev[0]["during"] == "goal"
    ended = [e for e in agent.events if e["event"] == "goal_ended"]
    assert ended and ended[0]["state"] == "stalled"
    esc = [e for e in agent.events if e["event"] == "escape"]
    assert esc and esc[0]["again"] is True
    # The mark: ahead of the bumper, on the board's cell (2.1-2.4 m east).
    mx, my = felt_ev[0]["x_m"], felt_ev[0]["y_m"]
    assert 2.0 < mx < 2.45 and abs(my - 1.65) < 0.05
    zones = [z for z in agent.zones if z.get("source") == "felt"]
    assert len(zones) == 1
    assert nav.spots and nav.spots[0]["ttl_s"] <= hazards_mod.NAV_MAX_TTL_S
    assert agent.retry.entries and agent.retry.entries[0].failures == 1
    assert agent.felt_stats() == {"events": 1, "marks": 1, "resends_refused": 0}


def test_off_nothing_is_felt():
    agent, robot, w, nav = _agent(felt_on=False)
    _drive_goal_into_the_board(agent, robot, w, nav)
    assert not [e for e in agent.events if e["event"] == "felt"]
    assert agent.hazards is None and agent.felt_stats() is None


def test_the_goal_is_not_sent_again_straight_across_a_fresh_mark():
    agent, robot, w, nav = _agent()
    _drive_goal_into_the_board(agent, robot, w, nav)
    agent._pending = []
    n = len(nav.sent)
    out = agent._send(2.85, 1.65, "frontier", w.sim_time + 5.0)
    assert out[0] == "WAIT" and len(nav.sent) == n
    assert agent.felt_resends_refused == 1
    assert [e for e in agent.events if e["event"] == "goal_through_felt"]
    # Elsewhere, or once the mark is no longer fresh, it goes.
    assert agent._send(1.35, 0.75, "frontier", w.sim_time + 6.0)[0] == "GOAL"
    agent._goal = None
    assert agent._send(2.85, 1.65, "frontier", w.sim_time + felt.FELT_FRESH_S + 1)[0] == "GOAL"


def test_a_felt_mark_refuses_a_forward_into_it_but_never_a_turn():
    agent, robot, w, nav = _agent()
    _drive_goal_into_the_board(agent, robot, w, nav)
    assert agent._onto_hazard("FORWARD", {"speed": 50, "duration": 0.5})
    assert agent._onto_hazard("RIGHT", {"angle": 45}) is None
    assert agent._onto_hazard("LEFT", {"angle": 90}) is None
    assert agent._onto_hazard("REVERSE", {"speed": 50, "duration": 0.5}) is None


def test_a_straight_move_that_slipped_marks_ahead():
    agent, robot, w, nav = _agent()
    w.x = 6.45                                       # the bumper at the board
    out = agent._verb("FORWARD", speed=50, duration=0.5)
    assert out[1] is True
    ev = [e for e in agent.events if e["event"] == "felt"]
    assert ev and ev[0]["during"] == "FORWARD" and ev[0]["way"] == "ahead"


def test_the_same_board_felt_again_refreshes_its_mark():
    agent, robot, w, nav = _agent()
    pose = agent._pose()
    a = agent._mark_felt(pose, 1.0, 0.0)
    shifted = dict(pose, y_m=pose["y_m"] + 0.1)
    b = agent._mark_felt(shifted, 1.0, 1.0)
    assert a == b and agent.felt_marks == 1 and agent.felt_events == 2


def test_the_chassis_over_a_mark_sweeps_it():
    agent, robot, w, nav = _agent()
    agent._mark_felt(agent._pose(), 1.0, 0.0)
    w.x += felt.felt_ahead_m(FOOTPRINT_LENGTH_M) / 0.3                  # the body now stands where it was felt
    agent._update_hazards({}, 1.0)
    assert len(agent.hazards) == 0 and agent.hazards_swept == 1


def test_the_switch():
    import os
    from control.brain_config import load_brain_config
    from control.mission_runner import MissionRunner
    assert load_brain_config()["explore_felt"] == "on"
    os.environ["EXPLORE_FELT"] = "off"
    try:
        assert load_brain_config()["explore_felt"] == "off"
        os.environ["EXPLORE_FELT"] = "maybe"
        with pytest.raises(ValueError, match="explore_felt"):
            load_brain_config()
    finally:
        del os.environ["EXPLORE_FELT"]
    w = GridWorld(ROOM, {"r": set()})
    w.x, w.y = 4.5, 5.5
    robot = MockRobot(w, render=False)
    run = MissionRunner(robot, policy="explore", navigator=_Nav(), world=MockWorld(w),
                        job="survey", clock=lambda: w.sim_time, explore_felt="on")
    assert isinstance(run.agent.felt, felt.SlipWatch)
    assert "felt" in run.status()["explore"]
    run = MissionRunner(robot, policy="explore", navigator=_Nav(), world=MockWorld(w),
                        job="survey", clock=lambda: w.sim_time)
    assert run.agent.felt is None and "felt" not in run.status()["explore"]
    with pytest.raises(ValueError, match="explore_felt"):
        MissionRunner(robot, policy="explore", navigator=_Nav(), world=MockWorld(w),
                      job="survey", clock=lambda: w.sim_time, explore_felt="maybe")


def test_the_safety_layer_never_reads_a_felt_mark():
    import robot.safety as safety_src
    import robot.safety_geometry as geometry_src
    import robot.safety_hold as hold_src
    import robot.server as server_src
    for mod in (safety_src, geometry_src, hold_src, server_src):
        text = open(mod.__file__).read()
        assert "brain.felt" not in text and "felt_mod" not in text


# ---------------- review fixes ----------------

def test_a_goal_slipping_astern_marks_astern():
    """nav2's BackUp recovery drives astern inside a goal (review)."""
    agent, robot, w, nav = _agent()
    robot.set_wheel_velocity(-5.0, -5.0)
    assert agent._travel_sign() == -1.0
    robot.set_wheel_velocity(0.0, 0.0)
    assert agent._travel_sign() == 1.0


def test_a_felt_point_on_another_hazard_leaves_its_life_alone():
    agent, robot, w, nav = _agent()
    agent.hazards = hazards_mod.HazardList()
    pose = agent._pose()
    x, y = felt.felt_point(pose, 1.0, felt.felt_ahead_m(FOOTPRINT_LENGTH_M))
    agent.hazards.add(x + 0.05, y, 0.0, "camera", "sock")
    mark = agent._mark_felt(pose, 1.0, 0.0)
    assert mark == pytest.approx((x + 0.05, y))
    (_hx, _hy, left), = agent.hazards.live(0.0)
    assert left == pytest.approx(hazards_mod.TTL_S)          # not stretched to FELT_TTL_S
    assert agent.felt_marks == 0 and agent.felt_events == 1


def test_the_resend_refusal_never_drops_the_place():
    """Refused every time while the mark is fresh, charged only up to one
    short of the retry limit, then cooled uncharged (review)."""
    agent, robot, w, nav = _agent()
    _drive_goal_into_the_board(agent, robot, w, nav)
    agent._pending = []
    t = w.sim_time
    n = len(nav.sent)
    for k in range(6):
        assert agent._send(2.85, 1.65, "frontier", t + 1.0 + k)[0] == "WAIT"
    assert len(nav.sent) == n and agent.felt_resends_refused == 6
    assert not agent.retry.dropped(2.85, 1.65)
    e = agent._felt_entry(2.85, 1.65)
    assert e.failures == agent.retry.limit - 1 and e.last_t == pytest.approx(t + 6.0)


# ---------------- the recorded runs (evaluations/felt-3263/) ----------------

def _record(name):
    import json
    import os
    path = os.path.join(os.path.dirname(__file__), "..", "evaluations", "felt-3263", name)
    with open(path) as fh:
        return json.load(fh)


def test_the_recorded_paired_run_meets_criteria_1_to_3_and_5():
    from tests.felt_sweep import verdict
    d = _record("paired.json")
    assert verdict(d["rows"]) == d["verdict"]            # the verdict is the rows'
    today, felt_ = d["verdict"]["today"], d["verdict"]["felt"]
    assert today["missions"] == felt_["missions"] == 24
    # 1: bounded detection
    assert felt_["episode_s_max"] <= 8.0 and felt_["episode_slip_m_max"] <= 1.0
    assert felt_["latency_median"] <= 5.0
    # 2: no re-send across a fresh mark
    assert felt_["resends"] == 0
    # 3: progress, and the push halved
    assert felt_["free_m2_mean"] >= today["free_m2_mean"]
    assert felt_["rooms_mean"] >= today["rooms_mean"]
    assert felt_["push_s_total"] <= 0.5 * today["push_s_total"]
    # 5: no more contact with walls and tall things
    assert felt_["blocked_tall_s"] <= today["blocked_tall_s"]


def test_the_recorded_level_run_has_no_felt_mark():
    d = _record("level.json")
    assert d["verdict"]["level"]["missions"] == 16
    assert d["verdict"]["level"]["felt_events"] == 0


def test_the_first_recorded_paired_run_failed_criterion_2():
    """Kept as recorded: the review's 'send at the retry limit' let 2 goals
    across a fresh mark; the fix (cool, uncharged) is what run 2 measured."""
    assert _record("paired-run1.json")["verdict"]["felt"]["resends"] == 2
