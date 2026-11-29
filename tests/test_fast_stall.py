# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_fast_stall.py -- 3.245: explore gives up on a refused goal in
seconds, not a minute (`docs/plans/ros-alignment/3.245-fast-stall.md`).

C1/C1b: explore ends a goal the robot server reports refused for
VETO_STALL_S with no progress, and not otherwise. C2/C2b: the robot
server's veto run (`robot/veto_run.py`) and `GET /world/goal`'s `vetoed`.
C3 (unchanged without `vetoed`) is the existing explore suite.
"""
import time

import pytest
from fastapi.testclient import TestClient

import robot.server as server
from brain.explore import STALL_S, VETO_STALL_S, ExploreAgent
from brain.memory import MissionMemory
from robot.veto_run import VETO_GAP_S, VetoRun, source_tag
from sim.maps import build_world
from sim.mock_robot import WHEEL_RADIUS_M, MockRobot
from sim.mock_world import MockWorld
from tests.test_explore import CELL, FakeNav
from tests.test_ros_goals import world_with
from tests.test_ros_world import FakeTruth


# ---------- C1 / C1b: explore ----------

class VetoNav(FakeNav):
    """nav2 keeping its goal active; each poll is `dt` s and moves the robot
    `step_m` east. The robot server's `vetoed` is reported from `veto_from`
    (sim seconds after the goal was sent), its run restarting every
    `restart_s` when given; `vetoed` = "bad" sends an unreadable one."""

    def __init__(self, robot, *, step_m=0.0, dt=0.5, veto_from=0.0, restart_s=None,
                 vetoed=True):
        super().__init__(robot)
        self.step_m, self.dt = step_m, dt
        self.veto_from, self.restart_s, self.vetoed = veto_from, restart_s, vetoed
        self.sent_at = None

    def set_goal(self, x_m, y_m):
        self.sent_at = self.grid.sim_time
        return super().set_goal(x_m, y_m)

    def get_goal(self):
        self.calls.append(("get",))
        self.robot.pass_time(self.dt)
        self.grid.x += self.step_m / CELL
        reply = {"goal": self.goal, "plan": []}
        if self.vetoed and self.goal and self.goal.get("state") == "active":
            since = self.grid.sim_time - self.sent_at - self.veto_from
            if since >= 0:
                for_s = since % self.restart_s if self.restart_s else since
                reply["vetoed"] = ({"for_s": "soon", "n": 1} if self.vetoed == "bad" else
                                   {"for_s": round(for_s, 2), "age_s": 0.05,
                                    "n": int(for_s * 20) + 1, "source": "floor_band"})
        return reply


def _agent(**nav_kw):
    grid = build_world("scaled_house")
    robot = MockRobot(grid, render=False)
    nav = VetoNav(robot, **nav_kw)
    agent = ExploreAgent(robot, MissionMemory(mission="m", target_object="purple elephant"),
                         navigator=nav, clock=lambda: grid.sim_time, world=MockWorld(grid))
    return grid, nav, agent


def _run_goal(grid, agent, limit_s=60.0):
    assert agent.step().action == "GOAL"
    t0 = grid.sim_time
    while agent._goal is not None and grid.sim_time - t0 < limit_s:
        agent.step()
    return [e for e in agent.events if e["event"] == "goal_ended"]


def test_c1_a_goal_refused_for_veto_stall_s_is_stalled_at_once_and_backed_out_of():
    grid, nav, agent = _agent()
    ended = _run_goal(grid, agent)
    assert ended and ended[0]["state"] == "stalled"
    assert ended[0]["seconds"] <= VETO_STALL_S + 1.0, ended[0]      # was STALL_S = 20 s
    assert ("cancel",) in nav.calls
    assert [e for e in agent.events if e["event"] == "escape"][0]["why"] == "wedged"
    veto = [e for e in agent.events if e["event"] == "veto_stall"]
    assert veto and veto[0]["source"] == "floor_band" and veto[0]["for_s"] >= VETO_STALL_S
    assert "refused" in agent.last_event and "floor_band" in agent.last_event


def test_c1_a_run_starting_late_is_counted_from_its_own_start():
    grid, nav, agent = _agent(veto_from=6.0)
    ended = _run_goal(grid, agent)
    assert ended[0]["state"] == "stalled"
    # (explore times the goal from its own send, up to a poll after the fake's)
    assert 6.0 + VETO_STALL_S - 1.0 <= ended[0]["seconds"] <= 6.0 + VETO_STALL_S + 1.0


def test_c1b_a_run_shorter_than_veto_stall_s_never_cuts_early():
    """Runs that restart every 2.9 s: only the 20 s rule may end the goal."""
    grid, nav, agent = _agent(restart_s=VETO_STALL_S - 0.1)
    ended = _run_goal(grid, agent)
    assert not [e for e in agent.events if e["event"] == "veto_stall"]
    assert ended[0]["seconds"] >= STALL_S


def test_c1b_a_refused_goal_that_still_makes_progress_is_not_cut():
    """0.1 m a 0.5 s poll while refused (a clamp it drives around): moving."""
    grid, nav, agent = _agent(step_m=0.1)
    agent.goal_timeout_s = 30.0
    _run_goal(grid, agent, limit_s=12.0)
    assert not [e for e in agent.events if e["event"] == "veto_stall"]


def test_c1b_no_vetoed_or_an_unreadable_one_decides_nothing():
    for kw in ({"vetoed": False}, {"vetoed": "bad"}):
        grid, nav, agent = _agent(**kw)
        ended = _run_goal(grid, agent)
        assert not [e for e in agent.events if e["event"] == "veto_stall"], kw
        assert ended[0]["seconds"] >= STALL_S, kw


def test_c1b_an_unusable_pose_decides_nothing():
    grid, nav, agent = _agent()
    assert agent.step().action == "GOAL"
    agent.world.get_pose = lambda: {"usable": False}
    t0 = grid.sim_time
    while grid.sim_time - t0 < VETO_STALL_S + 4.0:
        agent.step()
    assert agent._goal is not None
    assert not [e for e in agent.events if e["event"] == "veto_stall"]


# ---------- C2 / C2b: the veto run ----------

def test_c2_a_steady_stream_of_refusals_is_one_run():
    run = VetoRun()
    t = 100.0
    for i in range(65):                     # every 50 ms for 3.2 s
        run.note(t + i * 0.05, "forward clamped: 0.5cm <= 20cm (floor_band)")
    snap = run.snapshot(t + 64 * 0.05 + 0.01)
    assert snap["for_s"] >= 3.0 and snap["n"] == 65 and snap["source"] == "floor_band"
    assert snap["age_s"] == pytest.approx(0.01, abs=0.01)


def test_c2b_a_gap_restarts_the_run_and_a_quiet_run_is_gone():
    run = VetoRun()
    run.note(10.0, "x (retrace)")
    run.note(12.0, "y (astern_occluded)")
    assert run.snapshot(12.0)["for_s"] == 0.0 and run.snapshot(12.0)["n"] == 1
    assert run.snapshot(12.0 + VETO_GAP_S + 0.01) is None
    assert VetoRun().snapshot(1.0) is None


def test_source_tags_read_as_the_server_writes_them():
    assert source_tag("forward clamped: 0.5cm <= 20cm (floor_band)") == "floor_band"
    assert source_tag("Blocked REVERSE: rear clearance=0.0cm < min=20cm "
                      "(scan_footprint (retrace))") == "scan_footprint"
    assert source_tag("turn left clamped: a corner would come within 1.0cm < 1.3cm "
                      "(scan_footprint)") == "scan_footprint"
    assert source_tag("no tag here") is None
    assert source_tag("forward clamped: 0.5cm <= 20cm (floor_band); pivot (pivot_guard)") == "floor_band"


FWD = 0.1 / WHEEL_RADIUS_M


@pytest.fixture
def rig(monkeypatch):
    """The real app (its wheel loop running) with a goal-taking world."""
    monkeypatch.delenv("APP_SHARED_SECRET", raising=False)
    world, bridge = world_with(truth=FakeTruth(1.0, 1.0, 90.0))
    monkeypatch.setattr(server, "get_world", lambda *a, **kw: world)
    with TestClient(server.create_app()) as client:
        yield client


def _hold(client, seconds, driver, reach_s=8.0):
    """Forward at 20 Hz until the first refusal (the wall, at most `reach_s`),
    then `seconds` more (review: not a fixed span that must include both)."""
    end, refused = time.monotonic() + reach_s, False
    while time.monotonic() < end:
        r = client.post("/wheels", json={"left_rad_s": FWD, "right_rad_s": FWD},
                        headers={"x-driver": driver}).json()
        if r.get("clamped") and not refused and not any(r["applied"].values()):
            refused, end = True, time.monotonic() + seconds
        time.sleep(0.05)
    return refused


def _face_the_wall(client):
    # From the start (2.5, 2.5) face north: the wall's face is 1.5 cells away
    # (tests/test_wheels_command.py criterion 1).
    client.post("/action", json={"action": "LEFT", "angle": 90}, headers={"x-driver": "twin-dpad"})
    # The D-pad's authority lapses on silence (the watchdog's timeout).
    lapse = client.get("/health").json()["watchdog_timeout_s"]
    end = time.monotonic() + lapse + 2.0
    while client.get("/health").json().get("authority_holder") and time.monotonic() < end:
        time.sleep(0.1)


def test_c2_nav2_held_against_a_wall_reads_as_vetoed_on_the_goal_route(rig):
    client = rig
    _face_the_wall(client)
    assert client.post("/world/goal", json={"x_m": 2.0, "y_m": 1.0}).json()["accepted"]
    assert "vetoed" not in client.get("/world/goal").json()
    assert _hold(client, VETO_STALL_S + 0.5, "ros")    # up to the wall, then refused
    reply = client.get("/world/goal").json()
    assert "vetoed" in reply, client.get("/health").json()["last_refusal"]
    assert reply["vetoed"]["for_s"] >= VETO_STALL_S and reply["vetoed"]["n"] >= 20
    time.sleep(VETO_GAP_S + 0.3)
    assert "vetoed" not in client.get("/world/goal").json()


def test_c2b_a_new_goal_or_a_cancel_drops_the_old_run(rig):
    client = rig
    _face_the_wall(client)
    assert client.post("/world/goal", json={"x_m": 2.0, "y_m": 1.0}).json()["accepted"]
    assert _hold(client, 1.5, "ros")
    assert "vetoed" in client.get("/world/goal").json()
    client.delete("/world/goal")
    assert client.post("/world/goal", json={"x_m": 2.0, "y_m": 1.5}).json()["accepted"]
    assert "vetoed" not in client.get("/world/goal").json()


def test_c2b_another_drivers_refusals_never_start_a_run(rig):
    client = rig
    _face_the_wall(client)
    assert client.post("/world/goal", json={"x_m": 2.0, "y_m": 1.0}).json()["accepted"]
    assert _hold(client, VETO_STALL_S + 0.5, "twin-dpad")
    last = client.get("/health").json()["last_refusal"]
    assert last["reason"] == "safety_distance" and last["driver"] == "twin-dpad", last
    assert "vetoed" not in client.get("/world/goal").json()


def test_c2b_no_live_goal_carries_no_vetoed(rig):
    client = rig
    _face_the_wall(client)
    assert _hold(client, 1.5, "ros")
    assert "vetoed" not in client.get("/world/goal").json()


def test_c2b_out_of_order_stamps_stay_one_run():
    run = VetoRun()
    run.note(10.001, "a (floor_band)")
    run.note(10.000, "b (floor_band)")      # the other thread's older stamp, landing second
    run.note(10.050, "c (floor_band)")
    snap = run.snapshot(10.06)
    assert snap["n"] == 3 and snap["for_s"] == pytest.approx(0.05, abs=0.001)


def test_c1b_a_new_goal_does_not_inherit_the_last_goals_run():
    """A run older than the goal (3.5 s at its first poll) counts only from
    the goal's own send (review)."""
    grid, nav, agent = _agent(veto_from=-3.5)
    ended = _run_goal(grid, agent)
    assert ended[0]["state"] == "stalled"
    assert ended[0]["seconds"] >= VETO_STALL_S - 0.5, ended[0]
