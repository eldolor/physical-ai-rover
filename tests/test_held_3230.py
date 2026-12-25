# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_held_3230.py -- 3.230.C: wheels driven and held (traction-stuck),
detected where the applied setpoint meets the measured travel
(`robot/hold_run.py`), reported on `GET /world/goal` as `held`, and acted on
by explore (`explore_held`): the goal ended at once and a felt mark laid.

The sweeps' numbers (C1-C5) are `evaluations/mat-stall-3230/held_baseline.py
--steps inf --held`, recorded in `c-held.json` and pinned at the end.
"""
import json
import math
import os
import random
import statistics
import threading
import time

import httpx
import pytest
from fastapi.testclient import TestClient

import robot.server as server
from brain.explore import ExploreAgent
from brain.memory import MissionMemory
from robot.hold_run import (GAP_S, HOLD_MAX_M, HOLD_S, MIN_LINEAR_M_S, NOT_DELIVERED, TRACTION,
                            HoldRun, hold_line, wheel_mean_m)
from robot.ros_drive import RosDriveRobot
from sim.grid_world import GridWorld
from sim.maps import build_world
from sim.mock_robot import WHEEL_RADIUS_M, MockRobot
from sim.mock_world import MockWorld
from tests.test_explore import FakeNav
from tests.test_ros_goals import world_with
from tests.test_ros_world import FakeTruth

EVAL = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                    "evaluations", "mat-stall-3230")
DT = 0.05


def _wheels(pos_m, usable=True):
    rad = pos_m / WHEEL_RADIUS_M
    return {"usable": usable, "wheel_radius_m": WHEEL_RADIUS_M,
            "left": {"position_rad": rad, "velocity_rad_s": 0.0, "counts": 0},
            "right": {"position_rad": rad, "velocity_rad_s": 0.0, "counts": 0}}


def _feed(run, v, seconds, moving_share=0.0, t0=0.0, pos0=0.0, **kw):
    """`seconds` of setpoint `v` whose wheels travel `moving_share` of it.
    Returns (records found, t, pos)."""
    found, t, pos = [], t0, pos0
    for _ in range(int(round(seconds / DT))):
        rec = run.sample(t, v, _wheels(pos), **kw)
        if rec is not None:
            found.append(rec)
        t += DT
        pos += v * DT * moving_share
    return found, t, pos


# ---------------- the rule ----------------

def test_a_delivered_setpoint_whose_wheels_stay_still_is_a_hold_after_hold_s():
    run = HoldRun()
    found, t, _ = _feed(run, 0.03, HOLD_S - 2 * DT)
    assert not found and run.snapshot(t) is None           # not yet
    found, t, _ = _feed(run, 0.03, 4 * DT, t0=t)
    assert len(found) == 1 and found[0]["verdict"] == TRACTION
    snap = run.snapshot(t)
    assert snap["verdict"] == TRACTION and snap["delivered"] and snap["setpoint_m_s"] == 0.03
    found, t, _ = _feed(run, 0.03, 2.0, t0=t)
    assert not found and run.holds == 1                     # one run, one verdict
    assert run.snapshot(t)["for_s"] >= 2.5


def test_wheels_that_turn_are_never_a_hold():
    run = HoldRun()
    for share in (1.0, 0.5, 0.3):
        found, _, _ = _feed(run, 0.2, 5.0, moving_share=share)
        assert not found, share


def test_a_backup_held_reads_astern():
    run = HoldRun()
    found, _, _ = _feed(run, -0.1, 1.5)
    assert found and found[0]["setpoint_m_s"] < 0


def test_c1_a_route_that_did_not_deliver_is_a_fault_not_a_hold():
    run = HoldRun()
    found, t, _ = _feed(run, 0.03, 0.5)
    found, t, _ = _feed(run, 0.03, 1.0, t0=t, delivered=False)
    assert found and found[0]["verdict"] == NOT_DELIVERED and not found[0]["delivered"]
    assert run.holds == 0 and run.not_delivered == 1
    assert "NOT delivered" in hold_line(found[0])


def test_c1_the_line_names_setpoint_delivery_measured_speed_and_clearance():
    run = HoldRun()
    found, _, _ = _feed(run, 0.03, 1.5, driver="ros",
                        clearance=lambda v: (84.0, "scan_footprint"))
    line = hold_line(found[0])
    for part in ("traction", "for ros", "setpoint +0.030 m/s", "delivered", "measured",
                 "ahead 84.0cm", "(scan_footprint)"):
        assert part in line, (part, line)


def test_c4_ii_a_vet_stop_zeroes_the_setpoint_and_ends_the_stretch():
    run = HoldRun()
    for _ in range(100):
        # Held 0.9 s, then the vet's zero (the applied setpoint), again and again.
        found, t, _ = _feed(run, 0.2, HOLD_S - 2 * DT)
        assert not found
        assert run.sample(t, 0.0, _wheels(0.0)) is None
    assert run.holds == 0


def test_c4_iii_under_the_floor_speed_never_counts():
    run = HoldRun()
    found, _, _ = _feed(run, MIN_LINEAR_M_S * 0.9, 30.0)
    found2, _, _ = _feed(run, 0.0, 30.0)
    assert not found and not found2 and run.holds == 0


def test_c4_iii_10000_s_of_level_driving_with_a_feedback_gap_every_60_s():
    """10,000 synthetic seconds at the robot's speeds, the wheels carrying out
    the setpoint (with a ramp from rest and noise), a 0.6 s freeze of the
    readings every 60 s: 0 holds."""
    rng = random.Random(3230)
    run, t, pos, n = HoldRun(), 0.0, 0.0, 0
    while t < 10_000.0:
        v = rng.choice((0.03, 0.05, 0.1, 0.2, 0.3, -0.1))
        leg = rng.uniform(1.0, 8.0)
        ramp, s = 0.0, 0.0
        while s < leg:
            frozen = (t % 60.0) < 0.6
            ramp = min(1.0, ramp + DT / 0.3)
            if run.sample(t, v, _wheels(pos)) is not None:
                n += 1
            if not frozen:
                pos += v * ramp * DT * rng.uniform(0.85, 1.05)
            t += DT
            s += DT
        run.idle()
    assert n == 0 and run.holds == 0


def test_c4_iv_stale_feedback_is_no_feedback_never_a_hold():
    run = HoldRun()
    found, t, _ = _feed(run, 0.03, 0.8)
    for _ in range(40):
        assert run.sample(t, 0.03, _wheels(0.0, usable=False)) is None
        t += DT
    assert run.no_feedback == 1 and run.holds == 0
    assert wheel_mean_m({"usable": False}) is None and wheel_mean_m(None) is None


def test_a_gap_in_the_samples_restarts_the_stretch():
    run = HoldRun()
    found, t, _ = _feed(run, 0.03, 0.7)
    found, t, _ = _feed(run, 0.03, 0.7, t0=t + GAP_S + 0.1)
    assert not found


def test_a_wheel_jitter_under_hold_max_m_still_holds():
    run = HoldRun()
    found, t, _ = _feed(run, 0.2, 0.5)
    run.sample(t, 0.2, _wheels(HOLD_MAX_M * 0.8))
    found, _, _ = _feed(run, 0.2, 1.2, t0=t + DT, pos0=HOLD_MAX_M * 0.8)
    assert found


# ---------------- the robot server ----------------

ROOM = ["#" * 14] + ["#" + "." * 12 + "#" for _ in range(8)] + ["#" * 14]


@pytest.fixture
def held_rig(monkeypatch):
    """The real app (its wheel loop running) on a body with a step that never
    yields a cell ahead, the floor band off (it would see the step)."""
    monkeypatch.delenv("APP_SHARED_SECRET", raising=False)
    monkeypatch.setenv("SIM_FLOOR_BAND", "0")
    grid = GridWorld(ROOM, {"r": set()}, objects={(8, 4): "mat"}, object_heights={"mat": 0.02})
    grid.x, grid.y, grid.theta = 7.2, 4.5, 0.0             # facing east, the mat 12 cm ahead
    body = MockRobot(grid, render=False, low_steps=math.inf)
    monkeypatch.setattr(server, "get_robot", lambda cfg: body)
    world, _bridge = world_with(truth=FakeTruth(1.0, 1.0, 90.0))
    monkeypatch.setattr(server, "get_world", lambda *a, **kw: world)
    with TestClient(server.create_app()) as client:
        yield client, grid


def _push(client, v, seconds, driver="ros"):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        client.post("/wheels", json={"left_rad_s": v / WHEEL_RADIUS_M,
                                     "right_rad_s": v / WHEEL_RADIUS_M},
                    headers={"x-driver": driver})
        time.sleep(0.05)


@pytest.mark.timing
def test_c1_nav2_held_at_a_step_reads_as_held_on_the_goal_route(held_rig, caplog):
    client, grid = held_rig
    assert client.post("/world/goal", json={"x_m": 3.0, "y_m": 1.0}).json()["accepted"]
    assert "held" not in client.get("/world/goal").json()
    with caplog.at_level("WARNING"):
        _push(client, 0.1, 3.5)                        # up to the step, then held
        reply = client.get("/world/goal").json()
    assert "held" in reply, client.get("/health").json().get("wheel_hold")
    h = reply["held"]
    assert h["verdict"] == "traction" and h["delivered"] and h["for_s"] >= HOLD_S - 0.05
    assert abs(h["setpoint_m_s"] - 0.1) < 1e-6
    assert h["clearance_cm"] is None or h["clearance_cm"] > 20     # open ahead: not an obstacle
    assert "vetoed" not in reply                       # not the vet's
    assert any(r.getMessage().startswith("hold (traction) for ros") for r in caplog.records)
    assert client.get("/health").json()["wheel_hold"]["holds"] == 1
    client.delete("/world/goal")
    assert "held" not in client.get("/world/goal").json()


@pytest.mark.timing
def test_c4_ii_a_wall_the_vet_stops_is_never_held(monkeypatch):
    """Against the wall the lidar sees, the vet's zero is the applied
    setpoint: refused, never a hold."""
    monkeypatch.delenv("APP_SHARED_SECRET", raising=False)
    world, _bridge = world_with(truth=FakeTruth(1.0, 1.0, 90.0))
    monkeypatch.setattr(server, "get_world", lambda *a, **kw: world)
    grid = GridWorld(ROOM, {"r": set()})
    grid.x, grid.y, grid.theta = 11.9, 4.5, 0.0                # 0.3 m from the east wall
    monkeypatch.setattr(server, "get_robot", lambda cfg: MockRobot(grid, render=False))
    with TestClient(server.create_app()) as client:
        assert client.post("/world/goal", json={"x_m": 3.0, "y_m": 1.0}).json()["accepted"]
        _push(client, 0.1, 3.0)
        reply = client.get("/world/goal").json()
        assert "held" not in reply and client.get("/health").json()["wheel_hold"]["holds"] == 0


# ---------------- explore ----------------

class HeldNav(FakeNav):
    """nav2 keeping its goal active, the robot not moving; from `held_from`
    s after the send the robot server reports `held` (`verdict`)."""

    def __init__(self, robot, held_from=1.0, verdict="traction", dt=0.5):
        super().__init__(robot)
        self.held_from, self.verdict, self.dt, self.sent_at = held_from, verdict, dt, None

    def set_goal(self, x_m, y_m):
        self.sent_at = self.grid.sim_time
        return super().set_goal(x_m, y_m)

    def get_goal(self):
        self.calls.append(("get",))
        self.robot.pass_time(self.dt)
        reply = {"goal": self.goal, "plan": []}
        if self.goal and self.goal.get("state") == "active" and self.verdict:
            since = self.grid.sim_time - self.sent_at - self.held_from
            if since >= 0:
                reply["held"] = {"verdict": self.verdict, "for_s": round(1.0 + since, 2),
                                 "age_s": 0.05, "setpoint_m_s": 0.2, "wheel_m": 0.001,
                                 "delivered": self.verdict == "traction",
                                 "clearance_cm": None, "clearance_source": "scan_footprint"}
        return reply


def _agent(on=True, **nav_kw):
    grid = build_world("scaled_house")
    robot = MockRobot(grid, render=False)
    nav = HeldNav(robot, **nav_kw)
    agent = ExploreAgent(robot, MissionMemory(mission="m", target_object="purple elephant"),
                         navigator=nav, clock=lambda: grid.sim_time, world=MockWorld(grid))
    agent.held_on = on
    return grid, nav, agent


def _run_goal(grid, agent, limit_s=40.0):
    assert agent.step().action == "GOAL"
    t0 = grid.sim_time
    while agent._goal is not None and grid.sim_time - t0 < limit_s:
        agent.step()
    return [e for e in agent.events if e["event"] == "goal_ended"]


def test_c1_explore_ends_a_held_goal_at_once_and_marks_it():
    grid, nav, agent = _agent()
    ended = _run_goal(grid, agent)
    assert ended and ended[0]["state"] == "stalled" and ended[0]["seconds"] <= 2.5
    felt = [e for e in agent.events if e["event"] == "felt"]
    assert len(felt) == 1 and felt[0]["cause"] == "held" and felt[0]["during"] == "goal"
    assert agent.held_events == 1 and agent.felt_marks == 1
    assert ("cancel",) in nav.calls and "held" in agent.last_event
    assert agent.felt_stats()["held"] == 1


def test_c1_a_hold_not_delivered_is_a_fault_never_a_mark():
    grid, nav, agent = _agent(verdict="not_delivered")
    _run_goal(grid, agent, limit_s=25.0)
    assert not [e for e in agent.events if e["event"] == "felt"]
    assert agent.held_faults == 1 and agent.held_events == 0
    assert [e for e in agent.events if e["event"] == "held_fault"]


def test_off_nothing_changes():
    grid, nav, agent = _agent(on=False)
    ended = _run_goal(grid, agent)
    assert not [e for e in agent.events if e["event"] in ("felt", "held_fault")]
    assert ended[0]["seconds"] >= 20.0                   # explore's STALL_S, as before
    assert agent.felt_stats() is None


def test_an_own_creep_the_wheels_did_not_carry_out_is_marked_if_the_way_is_open(monkeypatch):
    monkeypatch.setenv("SIM_FLOOR_BAND", "0")
    grid = GridWorld(ROOM, {"r": set()}, objects={(8, 4): "mat"}, object_heights={"mat": 0.02})
    grid.x, grid.y, grid.theta = 7.2, 4.5, 0.0
    robot = MockRobot(grid, render=False, low_steps=math.inf)
    agent = ExploreAgent(robot, MissionMemory(mission="m", target_object="x"),
                         navigator=FakeNav(robot), clock=lambda: grid.sim_time,
                         world=MockWorld(grid))
    agent.held_on = True
    out = agent._verb("FORWARD", speed=5)
    assert out[1] and out[2]["stopped_short"] == "stalled"
    felt = [e for e in agent.events if e["event"] == "felt"]
    assert len(felt) == 1 and felt[0]["cause"] == "held" and felt[0]["by"] == "stalled"
    # The ROS path's refusal with the way shut is the vet's: never marked.
    monkeypatch.setattr(agent.safety, "forward_clearance", lambda grid=None: (5.0, "depth_grid"))
    agent._verb_held("FORWARD", refusal="Blocked FORWARD: stopped after 0.2cm through ROS -- "
                                        "the wheels did not carry it out (...)")
    assert agent.held_events == 1
    monkeypatch.setattr(agent.safety, "forward_clearance", lambda grid=None: (None, "scan"))
    agent._verb_held("FORWARD", refusal="Blocked FORWARD: stopped after 0.2cm through ROS -- "
                                        "the wheels did not carry it out (...)")
    assert agent.held_events == 2


# ---------------- the record (C1-C5) ----------------

def _load(name):
    with open(os.path.join(EVAL, name)) as fh:
        return json.load(fh)


# ---------------- the climb (C6-C7) ----------------

def _at_the_lip(threshold, wall_at=None):
    """A robot whose front is at a step's lip, facing east, held_on and
    climb_on; `wall_at`: a wall column to close the way beyond."""
    rows = [list(r) for r in ROOM]
    if wall_at is not None:
        for y in range(1, len(rows) - 1):
            rows[y][wall_at] = "#"
    grid = GridWorld(["".join(r) for r in rows], {"r": set()}, objects={(8, 4): "mat"},
                     object_heights={"mat": 0.02})
    grid.x, grid.y, grid.theta = 7.6, 4.5, 0.0
    robot = MockRobot(grid, render=False, low_steps={(8, 4): threshold})
    agent = ExploreAgent(robot, MissionMemory(mission="m", target_object="x"),
                         navigator=FakeNav(robot), clock=lambda: grid.sim_time,
                         world=MockWorld(grid))
    agent.held_on = agent.climb_on = True
    return grid, robot, agent


def test_c6_a_creep_held_at_a_climbable_step_climbs_once_and_crosses(monkeypatch):
    monkeypatch.setenv("SIM_FLOOR_BAND", "0")
    from brain.explore import CLIMB_SPEED
    grid, robot, agent = _at_the_lip(0.25)
    out = agent._verb("FORWARD", speed=5)                   # a creep: held
    assert out[2]["stopped_short"] == "stalled"
    assert agent._pending and agent._pending[0][0] == "CLIMB"
    assert not [e for e in agent.events if e["event"] == "felt"]      # no mark yet
    x0, th0 = grid.x, grid.theta
    agent._do_pending()
    climb = [e for e in agent.events if e["event"] == "climb"][-1]
    assert climb["crossed"] and any((8, 4) in m for m in robot._mounted)     # on the step
    assert (grid.x - x0) * 0.3 <= 0.45 and abs(grid.theta - th0) < math.radians(5)
    verbs = [e for e in agent.events if e["event"] == "verb" and e.get("speed") == CLIMB_SPEED]
    assert len(verbs) == 1
    assert not [e for e in agent.events if e["event"] == "felt"]


def test_c6_a_failed_climb_is_marked_and_never_tried_again_there(monkeypatch):
    monkeypatch.setenv("SIM_FLOOR_BAND", "0")
    grid, robot, agent = _at_the_lip(math.inf)
    agent._verb("FORWARD", speed=5)
    h0 = robot.step_hold_s
    agent._do_pending()
    climb = [e for e in agent.events if e["event"] == "climb"][-1]
    assert not climb["crossed"] and robot.step_hold_s - h0 <= 1.0      # 3.35 ends the push
    felt = [e for e in agent.events if e["event"] == "felt"]
    assert len(felt) == 1 and felt[0]["during"] == "climb" and felt[0]["climbed"]
    assert agent._pending[0] == "REVERSE"                    # the escape
    # Held here again: marked (refreshed), no second climb.
    agent._pending = []
    agent._verb_held("FORWARD", result={"stopped_short": "stalled"}, speed=5)
    assert not any(isinstance(p, tuple) and p[0] == "CLIMB" for p in agent._pending)
    assert len([e for e in agent.events if e["event"] == "climb_queued"]) == 1


def test_c7_no_climb_unless_the_way_is_open_past_its_bar_and_length(monkeypatch):
    monkeypatch.setenv("SIM_FLOOR_BAND", "0")
    # A wall 0.45 m past the bumper: under the bar at 0.30 m/s plus 0.30 m.
    grid, robot, agent = _at_the_lip(0.25, wall_at=9)
    agent._verb("FORWARD", speed=5)
    assert not any(isinstance(p, tuple) and p[0] == "CLIMB" for p in agent._pending)
    assert [e for e in agent.events if e["event"] == "felt"]          # marked instead


def test_the_climb_off_queues_none(monkeypatch):
    monkeypatch.setenv("SIM_FLOOR_BAND", "0")
    grid, robot, agent = _at_the_lip(0.25)
    agent.climb_on = False
    agent._verb("FORWARD", speed=5)
    assert not any(isinstance(p, tuple) and p[0] == "CLIMB" for p in agent._pending)


def test_a_held_goal_climbs_before_it_is_charged():
    grid, nav, agent = _agent()
    agent.climb_on = True
    agent._climb_ok = lambda pose: True
    _run_goal(grid, agent)
    # The goal's end queued the climb and the same tick ran it (nothing held
    # it in this house: it crossed, unmarked, uncharged).
    assert [e for e in agent.events if e["event"] == "climb_queued"][0]["during"] == "goal"
    assert [e for e in agent.events if e["event"] == "climb"]
    assert not [e for e in agent.events if e["event"] == "felt"]


def test_c1_to_c5_as_recorded():
    """`c-held.json` against `c-before.json` (amendment 2's counter; the
    bars are amendment 1's). C2's no-return bar FAILED, recorded."""
    before = _load("c-before.json")["verdict"]
    held = _load("c-held.json")["verdict"]
    # C1: every episode at most 4.0 s, median start-to-mark at most 2.0 s.
    assert held["episode_s_max"] <= 4.0 and held["latency_median"] <= 2.0
    assert held["held_false"] == 0                       # no verdict without a hold
    # C2: the time bars met; the returns bar (0) FAILED.
    assert held["episode_s_total"] <= 291 and held["hold_s_total"] <= 235
    assert held["marked_returns"] == 18                  # FAILED (bar 0)
    # C3: progress at least amendment 1's floor and the re-measured before.
    for key, floor in (("free_m2_mean", 56.56), ("rooms_mean", 5.75), ("goals_reached_mean", 11.0)):
        assert held[key] >= floor and held[key] >= before[key], key
    # C5: no contact with a wall or tall thing in either arm.
    assert held["blocked_other_s"] <= before["blocked_other_s"] == 0.0
    assert before["episode_s_total"] == 3142.0 and before["returns"] == 112


def test_c3_the_slip_arm_is_unchanged_and_c4_is_clean():
    slip = _load("c-slip.json")["verdict"]
    f = slip["felt"]
    assert slip["holds_found"] == 0 and slip["held_events"] == 0
    # 3.263's criteria 1-3 (its recorded felt arm, to the digit).
    assert f["episode_s_max"] <= 8.0 and f["episode_slip_m_max"] <= 1.0
    assert f["latency_median"] <= 5.0 and f["resends"] == 0
    assert f["free_m2_mean"] >= 56.35 and f["rooms_mean"] >= 5.54 and f["push_s_total"] <= 3306.5 / 2
    level = _load("c-level.json")["verdict"]
    assert level["level"]["missions"] == 16 and level["held_events"] == 0
    assert level["holds_found"] == 0 and level["level"]["felt_events"] == 0
    vet = _load("c-vet.json")["verdict"]
    assert vet["verbs"] == 1440 and vet["traction"] == 0 and vet["own_verb_marks"] == 0


def test_c6_to_c9_as_recorded():
    off = _load("c-climb-off.json")["verdict"]
    on = _load("c-climb-on.json")["verdict"]
    c = on["climb"]
    # C6
    assert c["second_climbs"] == 0 and c["travel_m_max"] <= 0.45 and c["s_max"] <= 2.0
    assert c["held_s_max"] <= 1.0 and c["turn_deg_max"] < 5.0
    # C7: clear floor past the climb's length plus the stopping bar; no contact.
    assert c["climbs_under_48cm_ahead"] == 0 and c["ahead_cm_min"] >= 48.0
    assert on["blocked_other_s"] <= off["blocked_other_s"] == 0.0
    # C8: crossed 100 % (bar 80 %); returns to a failed non-climbable board 3 (bar 0: FAILED).
    assert c["climbable_crossed"] / c["climbable_first"] >= 0.8 and c["hard_crossed"] == 0
    assert c["hard_returns_after_failed_climb"] == 3
    assert on["free_m2_mean"] >= off["free_m2_mean"]
    assert off["climb"]["climbs"] == 0
    # C9: no climb went on after a trip; the share reported (11 of 25).
    t = _load("c-climb-tilt.json")["verdict"]["climb"]
    assert t["went_on_after_trip"] == 0 and (t["climbs_tripped"], t["climbs"]) == (11, 25)


def test_both_keys_ship_off():
    from control.brain_config import load_brain_config
    cfg = load_brain_config()
    assert cfg["explore_held"] == "off" and cfg["explore_climb"] == "off"
    assert cfg["explore_held_keep"] == "off"


HELD_KEYS = ("episodes", "episode_s", "hold_s", "returns", "held_events", "latencies",
             "free_m2", "goals_reached", "ticks")


def _held_again(seed, stop_cm, monkeypatch):
    """The recorded survey's start again, brain and nav stand-in at `stop_cm`;
    the row and the record."""
    from tests.stop_distance import set_stop
    monkeypatch.setenv("SIM_FLOOR_BAND", "0")
    monkeypatch.delenv("SIM_LOW_STEP", raising=False)
    monkeypatch.syspath_prepend(EVAL)
    set_stop(monkeypatch.setattr, stop_cm)
    import held_baseline
    rec = next(r for r in _load("c-held.json")["rows"]
               if r["house"] == "scaled_house" and r["seed"] == seed)
    return held_baseline.mission((rec["house"], rec["x"], rec["y"], rec["heading"], rec["seed"],
                                  math.inf, True)), rec


@pytest.mark.parametrize("seed", [0, 10])
def test_two_seeded_held_missions_repeat_at_the_recorded_20cm(seed, monkeypatch):
    """`c-held.json` was made at a 20 cm stop distance (before 3.370): proof of
    the code against its record, no 5 cm measurement (3.427)."""
    from tests.stop_distance import RECORDED_CM
    row, rec = _held_again(seed, RECORDED_CM, monkeypatch)
    assert {k: row[k] for k in HELD_KEYS} == {k: rec[k] for k in HELD_KEYS}


# The same starts at the shipped 5 cm stop distance (3.428's rows, bars-5cm.jsonl).
HELD_AT_5CM = {
     0: {"episodes": [[132.5, 2.85, [21, 2], False], [161.87, 1.35, [9, 3], False],
                      [227.59, 0.05, [18, 10], False], [232.91, 1.85, [18, 10], False]],
         "episode_s": 6.1,
         "hold_s": 5.05,
         "returns": 1,
         "held_events": 3,
         "latencies": [2.85, 1.35, 1.85],
         "free_m2": 23.85,
         "goals_reached": 8,
         "ticks": 256},
     10: {"episodes": [[6.9, 0.05, [13, 4], False], [9.3, 1.8, [13, 6], False],
                       [13.13, 1.7, [13, 6], True], [30.85, 0.05, [20, 5], False],
                       [31.85, 2.05, [20, 5], False], [120.17, 0.15, [13, 6], True],
                       [121.12, 1.7, [13, 6], True], [126.43, 0.4, [13, 6], True],
                       [127.88, 1.85, [13, 6], True]],
          "episode_s": 9.75,
          "hold_s": 8.2,
          "returns": 6,
          "held_events": 6,
          "latencies": [1.7, 1.7, 2.05, 1.7, 1.85],
          "free_m2": 23.85,
          "goals_reached": 5,
          "ticks": 243}}


@pytest.mark.parametrize("seed", [0, 10])
def test_two_seeded_held_missions_repeat(seed, monkeypatch):
    """At the shipped stop distance; the bars are 3.427's cases 4 and 5 (3.230
    C1 and C4, and the floor the 20 cm row knew)."""
    from tests.stop_distance import SHIPPED_CM
    row, _ = _held_again(seed, SHIPPED_CM, monkeypatch)
    assert row["outcome"] == "exhausted" and row["free_m2"] >= 23.85
    assert row["held_events"] >= 1 and row["held_false"] == 0
    assert max(e[1] for e in row["episodes"]) <= 4.0
    assert statistics.median(row["latencies"]) <= 2.0
    assert {k: row[k] for k in HELD_KEYS} == HELD_AT_5CM[seed]


# ---------------- review fixes ----------------

def test_one_stretch_is_one_run_however_its_delivery_reads():
    run = HoldRun()
    _feed(run, 0.03, 1.2)
    found, t, _ = _feed(run, 0.03, 0.1, t0=1.2, delivered=False)
    found2, _, _ = _feed(run, 0.03, 1.5, t0=t)
    assert not found and not found2
    assert run.holds == 1 and run.not_delivered == 0
    assert run.snapshot(t)["verdict"] == NOT_DELIVERED       # marked, not counted again


def test_a_close_in_move_or_a_hold_at_the_target_is_never_marked(monkeypatch):
    monkeypatch.setenv("SIM_FLOOR_BAND", "0")
    grid = GridWorld(ROOM, {"r": set()}, objects={(8, 4): "mat"}, object_heights={"mat": 0.02})
    grid.x, grid.y, grid.theta = 7.2, 4.5, 0.0
    robot = MockRobot(grid, render=False, low_steps=math.inf)
    agent = ExploreAgent(robot, MissionMemory(mission="m", target_object="x"),
                         navigator=FakeNav(robot), clock=lambda: grid.sim_time,
                         world=MockWorld(grid))
    agent.held_on = agent.climb_on = True
    agent._verb("FORWARD", gate=False, speed=5)              # close-in: not judged
    assert agent.held_events == 0
    agent._last_seen = (8.5 * 0.3, 4.5 * 0.3)                # the target on the lip
    agent._verb_held("FORWARD", result={"stopped_short": "stalled"}, speed=5)
    assert agent.held_events == 0 and not agent._pending


def test_a_climb_whose_body_did_not_move_is_not_crossed(monkeypatch):
    """Wheels spinning on the lip: the odometry grows, the pose does not."""
    monkeypatch.setenv("SIM_FLOOR_BAND", "0")
    grid, robot, agent = _at_the_lip(0.25)
    agent._verb("FORWARD", speed=5)
    real = agent._odo_pose
    calls = {"n": 0}

    def fake():
        odo, pose = real()
        calls["n"] += 1
        if calls["n"] > 1:                                   # after the push
            odo = dict(odo, distance_m=odo["distance_m"] + 0.2)
            pose = dict(pose, x_m=agent._climbs[-1][0], y_m=agent._climbs[-1][1])
        return odo, pose
    agent._odo_pose = fake
    agent._do_pending()
    climb = [e for e in agent.events if e["event"] == "climb"][-1]
    assert not climb["crossed"] and [e for e in agent.events if e["event"] == "felt"]


def test_a_climb_queued_at_one_place_is_not_pushed_from_another(monkeypatch):
    monkeypatch.setenv("SIM_FLOOR_BAND", "0")
    grid, robot, agent = _at_the_lip(0.25)
    agent._verb("FORWARD", speed=5)
    grid.x -= 1.0                                            # backed off 0.30 m meanwhile
    agent._do_pending()
    climb = [e for e in agent.events if e["event"] == "climb"][-1]
    assert not climb["executed"] and not climb["crossed"]
    felt = [e for e in agent.events if e["event"] == "felt"]
    assert felt and felt[0]["during"] == "climb"


# ---------------- bug pass fixes ----------------

def test_a_hold_that_flickers_is_one_run():
    run = HoldRun()
    found, t, _ = _feed(run, 0.03, 1.5)
    run.sample(t, 0.03, _wheels(0.009))                     # a blip: un-held for a while
    found2, _, _ = _feed(run, 0.03, 1.5, t0=t + DT, pos0=0.009)
    assert len(found) == 1 and not found2 and run.holds == 1
    run.reset()                                             # a new goal: a new run
    found3, _, _ = _feed(run, 0.03, 1.5, t0=10.0)
    assert len(found3) == 1 and run.holds == 2


def test_an_own_move_shut_before_it_ran_is_never_judged(monkeypatch):
    """Something that crossed ahead, stopped the move and left: open after,
    shut before -- not a hold."""
    monkeypatch.setenv("SIM_FLOOR_BAND", "0")
    grid, robot, agent = _at_the_lip(0.25)
    reads = iter([(5.0, "depth_grid")] + [(None, "scan")] * 10)
    monkeypatch.setattr(agent.safety, "forward_clearance", lambda grid=None: next(reads))
    monkeypatch.setattr(agent.safety, "check_and_execute", lambda a, **kw: (_ for _ in ()).throw(
        __import__("robot.motion", fromlist=["SafetyViolation"]).SafetyViolation(
            "Blocked FORWARD: stopped after 0.2cm through ROS -- the wheels did not carry it out")))
    agent._verb("FORWARD", speed=5)
    assert agent.held_events == 0 and not agent._pending


@pytest.mark.timing
def test_a_person_pushing_the_lip_is_not_the_goals_hold(held_rig):
    client, grid = held_rig
    assert client.post("/world/goal", json={"x_m": 3.0, "y_m": 1.0}).json()["accepted"]
    _push(client, 0.1, 3.5, driver="twin-dpad")
    assert "held" not in client.get("/world/goal").json()
    assert client.get("/health").json()["wheel_hold"]["holds"] == 1     # seen, not reported


# ---------------- 3.230.C12: under `drive: ros`, labelled by who writes the wheels ----------------

@pytest.fixture
def ros_held_rig(monkeypatch):
    """`held_rig` under `drive: ros`: the body is a `RosDriveRobot` (so
    `/wheels` takes the actuator's by-velocity route, which never stamps the
    driver slot), its bridge a stub that takes every twist and moves nothing
    (only the test's `ros` posts move the wheels), and `gate`, when set,
    holds each twist in flight so a brain verb stays running."""
    monkeypatch.delenv("APP_SHARED_SECRET", raising=False)
    monkeypatch.setenv("SIM_FLOOR_BAND", "0")
    grid = GridWorld(ROOM, {"r": set()}, objects={(8, 4): "mat"}, object_heights={"mat": 0.02})
    grid.x, grid.y, grid.theta = 7.2, 4.5, 0.0
    body = RosDriveRobot(MockRobot(grid, render=False, low_steps=math.inf), "http://bridge")
    stub = {"gate": None, "twists": 0}

    def handler(request):
        if request.url.path == "/cmd_vel":
            stub["twists"] += 1
            if stub["gate"] is not None:
                stub["gate"].wait(8.0)
        return httpx.Response(200, json={"ok": True})
    body._http = httpx.Client(base_url="http://bridge", transport=httpx.MockTransport(handler))
    monkeypatch.setattr(server, "get_robot", lambda cfg: body)
    world, _bridge = world_with(truth=FakeTruth(1.0, 1.0, 90.0))
    monkeypatch.setattr(server, "get_world", lambda *a, **kw: world)
    with TestClient(server.create_app()) as client:
        yield client, grid, stub


def _hold_lines(caplog):
    return [r.getMessage() for r in caplog.records if r.getMessage().startswith("hold (")]


@pytest.mark.timing
def test_c12_nav2_held_through_the_actuator_route_is_ros_and_reaches_the_goal(ros_held_rig,
                                                                             caplog):
    """C11's bug: the brain's last verb left `brain` in the driver slot, the
    actuator's posts never restamp it, and nav2's hold was logged `for brain`
    and dropped by `GET /world/goal`. Red before C12."""
    client, grid, stub = ros_held_rig
    _push(client, 0.0, 0.2)                                # ROS up: its actuator posting
    out = client.post("/action", json={"action": "LEFT", "speed": 50},
                      headers={"x-driver": "brain"}).json()
    assert stub["twists"], out                             # the brain's verb went through ROS
    # The goal waits out the brain's claim (as live: `preempted`, then sent);
    # the slot keeps the name `brain` after it lapses.
    end = time.monotonic() + 5.0
    while not client.post("/world/goal", json={"x_m": 3.0, "y_m": 1.0}).json()["accepted"]:
        assert time.monotonic() < end, "the goal was never accepted"
        _push(client, 0.0, 0.1)                            # ROS stays up meanwhile
    with caplog.at_level("WARNING"):
        _push(client, 0.1, 4.0)                            # nav2: up to the step, then held
        reply = client.get("/world/goal").json()
    lines = _hold_lines(caplog)
    assert any(m.startswith("hold (traction) for ros") for m in lines), lines
    assert "held" in reply and reply["held"]["verdict"] == "traction", lines
    assert reply["held"]["driver"] == "ros"


@pytest.mark.timing
@pytest.mark.parametrize("driver", ["brain", "twin-dpad"])
def test_c12_a_verb_held_under_drive_ros_stays_its_drivers(ros_held_rig, caplog, driver):
    """A brain's or a person's verb also reaches the wheels as `ros` posts
    under this drive; while it runs, a hold is the verb's (`_verb_held`
    judges the brain's), never the goal's."""
    client, grid, stub = ros_held_rig
    _push(client, 0.0, 0.2)                                # ROS up
    stub["gate"] = threading.Event()
    answer = {}
    verb = threading.Thread(target=lambda: answer.setdefault("r", client.post(
        "/action", json={"action": "FORWARD", "speed": 30, "duration": 0.5},
        headers={"x-driver": driver})), daemon=True)
    verb.start()
    try:
        end = time.monotonic() + 2.0
        while not stub["twists"] and time.monotonic() < end:
            time.sleep(0.01)
        assert stub["twists"], "the brain's verb never reached the bridge"
        with caplog.at_level("WARNING"):
            _push(client, 0.1, 4.0)                        # its twists, relayed: held
    finally:
        stub["gate"].set()
        verb.join(10.0)
    lines = _hold_lines(caplog)
    assert any(m.startswith(f"hold (traction) for {driver}") for m in lines), lines
    assert not any(" for ros" in m for m in lines), lines


def _slot(driver="brain", driver_at=0.0, verbs=0, last_post=99.9):
    return {"driver": driver, "driver_at": driver_at, "verbs_running": verbs,
            "last_ros_post_at": last_post}


def test_c12_the_writer_rule():
    """`wheel_writer_of()` row by row: nav2 only when every condition holds."""
    now = 100.0
    assert server.wheel_writer_of(_slot(), True, now, None) == "ros"
    assert server.wheel_writer_of(_slot(driver=None), True, now, None) == "ros"
    # drive: direct: the slot, always (every writer stamps it).
    assert server.wheel_writer_of(_slot(), False, now, None) == "brain"
    # A verb running: its own.
    assert server.wheel_writer_of(_slot(verbs=1), True, now, None) == "brain"
    # The tilt guard's back-off is the command: not nav2's.
    assert server.wheel_writer_of(_slot(), True, now, (-1.0, -1.0)) == "brain"
    # The actuator silent (ROS_SILENCE_S) or never heard: the slot.
    silent = now - server.ROS_SILENCE_S
    assert server.wheel_writer_of(_slot(last_post=silent), True, now, None) == "brain"
    assert server.wheel_writer_of(_slot(last_post=None), True, now, None) == "brain"


@pytest.mark.parametrize("driver", ["brain", "twin-dpad"])
def test_c12_a_verbs_tail_stays_its_own_until_verb_tail_s(driver):
    """The last twist of a verb that just ended is still on its way through
    ROS: the label stays the claimant's for VERB_TAIL_S, then is nav2's."""
    now = 100.0
    tail = server.VERB_TAIL_S
    assert tail == pytest.approx(0.6)
    just = _slot(driver=driver, driver_at=now - tail + 1e-3)
    assert server.wheel_writer_of(just, True, now, None) == driver
    at = _slot(driver=driver, driver_at=now - tail - 1e-9)     # at it (float rounding)
    assert server.wheel_writer_of(at, True, now, None) == "ros"
