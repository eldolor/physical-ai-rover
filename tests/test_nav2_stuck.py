# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_nav2_stuck.py

3.105.B: a nav2 that never comes up ends the mission as `nav2_stuck`.

* B1 (the bridge): once nav2 has been inactive for NAV2_STUCK_S (120 s) of
  SLAM-ready time, a goal refusal carries `fault: nav2_stuck` (and `hold`
  null); before then 3.133's `hold` stands. `/health` says so.
* B2 (the robot server): `POST /world/goal` refuses it as `nav2_stuck`, a
  hold by its hold's name, and a bridge truly down as `ros_unavailable`.
* B3 (explore, in process, the real path): MissionRunner -> explore ->
  RemoteNavigator -> the robot server's `POST /world/goal` -> RosWorld -> a
  fake bridge whose nav2 is inactive until a set mission time. Held from
  the start, the mission ends `failed` with `end_code` `nav2_stuck` within
  NAV2_STUCK_S + 30 s; nav2 up at 60 s or 110 s, it ends as the same
  mission with nav2 up from the start does. Once the robot server takes a
  goal, tests/test_explore.py's FakeNav drives the simulated robot to it.
"""
import pathlib
import re

import httpx
import pytest

import robot.server as server
from brain.explore import Nav2Stuck
from control.mission_runner import FAILED, MissionRunner
from control.remote_navigator import RemoteNavigator
from sim.maps import build_world
from sim.mock_robot import MockRobot
from sim.mock_world import MockWorld
from tests.conftest import ASGI_BASE_URL, asgi_client
from tests.test_bridge_hold import _give_up
from tests.test_explore import FakeNav
from tests.test_nav2_ready_gate import _bridge, _Manager
from tests.test_review_376h1 import bridge_mod  # noqa: F401  (the fixture)
from tests.test_ros_goals import world_with
from tests.test_ros_world import FakeTruth
from tests.test_stop_cancels_goal import SlowBridge
from world import bridge_faults

BRIDGE_SRC = (pathlib.Path(__file__).resolve().parents[1] / "service/slam/src/picar_bridge"
              / "picar_bridge/bridge.py")
NAV2_STUCK_S = 120.0       # the user's bar (2026-12-06); pinned to the bridge's below


def _refusal(b):
    code, body = b.send_goal({"x_m": 1.0, "y_m": 0.0})
    assert code == 503, (code, body)
    assert b.nav.futures == [], "nothing may be sent to nav2"
    return body


def _as_error(code, body):
    req = httpx.Request("POST", "http://bridge/goal")
    return httpx.HTTPStatusError("x", request=req,
                                 response=httpx.Response(code, json=body, request=req))


def _spend(b, seconds):
    """`seconds` pass since the bridge's last tally (its clock is monotonic)."""
    b._nav2_tally_at -= seconds


# ---------- B1: the bridge ----------

def test_the_bridges_bar_is_the_users(bridge_mod):
    assert bridge_mod.NAV2_STUCK_S == NAV2_STUCK_S
    assert bridge_mod.FAULT_NAV2_STUCK == bridge_faults.NAV2_STUCK == "nav2_stuck"


def test_a_nav2_that_never_comes_up_is_starting_then_stuck(bridge_mod):
    """Red on dev 1591f76d4: the body has no `fault`, and stays a hold for
    the bridge's START_HOLD_MAX_S, then reads as an outage."""
    m = _Manager()
    b = _bridge(bridge_mod, m)
    b._poll_nav2()
    _spend(b, NAV2_STUCK_S - 1)
    body = _refusal(b)
    assert body["hold"] == "nav2_starting" and body["fault"] is None, body
    assert b.health()[1]["nav2"]["stuck"] is False
    _spend(b, 2)
    body = _refusal(b)
    assert body["fault"] == "nav2_stuck" and body["hold"] is None, body
    assert "nav2 is stuck" in body["error"], body
    # Review: the user's bar comes first -- still inside 3.133's start
    # ceiling (START_HOLD_MAX_S, 300 s), 120 s of SLAM-ready time is stuck.
    assert b._nav2_starting() and bridge_mod.NAV2_STUCK_S < bridge_mod.START_HOLD_MAX_S
    assert body["nav2"]["stuck"] is True and body["nav2"]["inactive_ready_s"] >= NAV2_STUCK_S
    health = b.health()[1]["nav2"]
    assert health["stuck"] is True and health["inactive_ready_s"] >= NAV2_STUCK_S, health
    assert bridge_faults.refusal_reason(_as_error(503, body)) == "nav2_stuck"


def test_slam_time_not_ready_is_not_counted(bridge_mod):
    """A reload, a re-map or SLAM's own start spends none of the 120 s."""
    b = _bridge(bridge_mod, _Manager())
    _spend(b, 60)
    b.slam_state = "remapping"           # the 60 s ready so far are counted here
    _spend(b, 600)
    b.slam_state = "ready"               # ... and none of the 600 s re-mapping
    assert 59 <= b._nav2_ready_inactive_s <= 61, b._nav2_ready_inactive_s
    body = b._nav2_refusal()
    assert body["fault"] is None, body
    _spend(b, 61)
    assert b._nav2_refusal()["fault"] == "nav2_stuck"


def test_an_answer_of_active_resets_the_count(bridge_mod):
    """A crash after nav2 was active is 3.133's no-hold (an outage) for its
    first 120 s, then stuck as well."""
    m = _Manager()
    b = _bridge(bridge_mod, m)
    b._poll_nav2()
    _spend(b, 100)
    m.answer(True)
    assert b._nav2_ready_inactive_s == 0.0
    b._poll_nav2()
    m.answer(False)
    _spend(b, 100)
    body = _refusal(b)
    assert body["hold"] is None and body["fault"] is None, body
    assert bridge_faults.refusal_reason(_as_error(503, body)) == "ros_unavailable"
    _spend(b, 21)
    assert _refusal(b)["fault"] == "nav2_stuck"


def test_active_time_is_never_counted(bridge_mod):
    m = _Manager()
    b = _bridge(bridge_mod, m)
    b._poll_nav2()
    m.answer(True)
    _spend(b, 600)
    b._poll_nav2()                       # a tick while active
    assert b._nav2_ready_inactive_s == 0.0
    assert b.health()[1]["nav2"]["stuck"] is False


def test_the_asks_tick_tallies_unanswered_time(bridge_mod):
    """Humble answers no ask during its start-up: the timer's tick still counts."""
    m = _Manager()
    b = _bridge(bridge_mod, m)
    b._poll_nav2()
    _spend(b, NAV2_STUCK_S + 1)
    _give_up(b, bridge_mod)
    assert b._nav2_ready_inactive_s >= NAV2_STUCK_S
    assert _refusal(b)["fault"] == "nav2_stuck"


def test_stuck_ends_on_an_answer_of_active_and_goals_go(bridge_mod):
    m = _Manager()
    b = _bridge(bridge_mod, m)
    b._poll_nav2()
    _spend(b, NAV2_STUCK_S + 1)
    assert _refusal(b)["fault"] == "nav2_stuck"
    m.answer(True)
    code, body = b.send_goal({"x_m": 1.0, "y_m": 0.0})
    assert code == 200 and len(b.nav.futures) == 1, (code, body)


def test_slam_not_ready_is_refused_first_whatever_nav2(bridge_mod):
    b = _bridge(bridge_mod, _Manager())
    _spend(b, NAV2_STUCK_S + 1)
    b.slam_state = "checking"
    body = _refusal(b)
    assert body["hold"] == "slam_not_ready" and "fault" not in body, body


def test_every_fault_the_bridge_sends_is_one_the_robot_server_reads(bridge_mod):
    src = BRIDGE_SRC.read_text()
    sent = set(re.findall(r'"fault":\s*([A-Z0-9_]+|None)\b', src))
    assert sent == {"FAULT_NAV2_STUCK", "None"}, sent
    assert len(re.findall(r'["\']fault["\']', src)) == 2, "a fault set another way"
    assert {bridge_mod.FAULT_NAV2_STUCK} == set(bridge_faults.FAULTS)


# ---------- B2: the robot server ----------

def _post_goal(monkeypatch, reply):
    from tests.test_nav2_hold_reason import _post_goal as post
    return post(monkeypatch, reply)


STUCK_BODY = {"error": "nav2 is stuck: not active for 120 s while SLAM was ready",
              "nav2": {"active": False, "why": "nav2's nodes are not active", "answer_age_s": 0.2,
                       "inactive_s": 130.0, "inactive_ready_s": 121.0, "stuck": True},
              "hold": None, "fault": "nav2_stuck"}
STARTING_BODY = {"error": "nav2 is not active: not asked yet",
                 "nav2": {"active": False, "why": "not asked yet", "answer_age_s": None,
                          "inactive_s": 5.0, "inactive_ready_s": 5.0, "stuck": False},
                 "hold": "nav2_starting", "fault": None}


def test_the_harness_bodies_are_the_bridges_own_shape(bridge_mod):
    m = _Manager()
    b = _bridge(bridge_mod, m)
    starting = _refusal(b)
    _spend(b, NAV2_STUCK_S + 1)
    stuck = _refusal(b)
    assert set(starting) == set(STARTING_BODY) and set(stuck) == set(STUCK_BODY)
    assert set(starting["nav2"]) == set(STARTING_BODY["nav2"]) == set(stuck["nav2"])
    for real, ours in ((starting, STARTING_BODY), (stuck, STUCK_BODY)):
        assert (real["hold"], real["fault"]) == (ours["hold"], ours["fault"])


def test_a_stuck_nav2_is_refused_as_nav2_stuck(monkeypatch):
    """Red on dev: `ros_unavailable`."""
    body = _post_goal(monkeypatch, (503, STUCK_BODY))
    assert body["reason"] == "nav2_stuck", body
    assert body["retryable"] is True and body["bridge_status"] == 503, body


def test_a_starting_nav2_is_still_refused_as_nav2_starting(monkeypatch):
    body = _post_goal(monkeypatch, (503, STARTING_BODY))
    assert body["reason"] == "nav2_starting", body


@pytest.mark.parametrize("reply", [
    httpx.ConnectError("bridge unreachable"),
    (503, {"error": "nav2 is not up (navigate_to_pose has no server)", "hold": None}),
    (503, {"error": "nav2 is not active", "hold": None, "fault": None}),
    (500, {"error": "boom", "fault": "nav2_stuck"}),           # not a 503
    (503, {"error": "x", "fault": "something_else"}),          # a name it does not know
    (503, {"error": "x", "fault": ["nav2_stuck"]}),            # not a string
], ids=["unreachable", "no-server", "outage", "500", "unknown", "list"])
def test_a_bridge_truly_down_is_still_ros_unavailable(monkeypatch, reply):
    body = _post_goal(monkeypatch, reply)
    assert body["reason"] == "ros_unavailable", body


def test_stuck_reason_reads_only_a_503s_known_fault():
    assert bridge_faults.stuck_reason(_as_error(503, STUCK_BODY)) == "nav2_stuck"
    assert bridge_faults.stuck_reason(_as_error(503, STARTING_BODY)) is None
    req = httpx.Request("POST", "http://bridge/goal")
    assert bridge_faults.stuck_reason(httpx.HTTPStatusError(
        "x", request=req, response=httpx.Response(503, content=b"<html>", request=req))) is None
    assert bridge_faults.stuck_reason(ValueError("not httpx")) is None


# ---------- B3: explore ends the mission ----------

class Nav2Bridge(SlowBridge):
    """A bridge whose nav2 is inactive until the mission's clock reaches
    `active_at` (None: never). SLAM is ready from t = 0, so the SLAM-ready
    inactive time is the clock itself; refusals use the bridge's shapes."""

    def __init__(self, clock, active_at, **kw):
        super().__init__(**kw)
        self.clock, self.active_at = clock, active_at
        self.refused = []

    def handler(self, request):
        if request.url.path == "/goal" and request.method == "POST":
            t = self.clock()
            if self.active_at is None or t < self.active_at:
                body = STUCK_BODY if t >= NAV2_STUCK_S else STARTING_BODY
                self.refused.append((round(t, 1), body["fault"] or body["hold"]))
                return httpx.Response(503, json=body)
        return super().handler(request)


class ServerThenSim:
    """The robot server's real goal route decides whether a goal is taken;
    one it takes, FakeNav drives in the simulator."""

    def __init__(self, remote, sim):
        self.remote, self.sim = remote, sim

    def set_goal(self, x_m, y_m):
        reply = self.remote.set_goal(x_m, y_m)
        return self.sim.set_goal(x_m, y_m) if reply.get("accepted") else reply

    def get_goal(self):
        return self.sim.get_goal()

    def cancel_goal(self):
        return self.sim.cancel_goal()

    def close(self):
        self.remote.close()


START = {"x_m": 1.0, "y_m": 1.0, "heading_deg": 90.0}
TICK_CAP = 4000


def run_mission(monkeypatch, active_at):
    """One explore mission; returns (status, bridge, sim seconds at its end)."""
    monkeypatch.delenv("APP_SHARED_SECRET", raising=False)
    grid = build_world("scaled_house")
    robot = MockRobot(grid, render=False)
    t0 = grid.sim_time
    bridge = Nav2Bridge(lambda: grid.sim_time - t0, active_at, start_truth=START)
    world, _ = world_with(truth=FakeTruth(1.0, 1.0, 90.0), bridge=bridge)
    monkeypatch.setattr(server, "get_world", lambda *a, **kw: world)
    client = asgi_client(server.create_app())
    nav = ServerThenSim(RemoteNavigator(ASGI_BASE_URL, client=client), FakeNav(robot))
    runner = MissionRunner(robot, target_object="red backpack", policy="explore",
                           navigator=nav, world=MockWorld(grid), max_steps=400,
                           clock=lambda: grid.sim_time, idle=robot.pass_time)
    runner.start()
    ticks = 0
    while runner.tick() and ticks < TICK_CAP:
        ticks += 1
    status = runner.status()
    if runner.is_running():
        runner.stop()
    return status, bridge, grid.sim_time - t0


@pytest.fixture(scope="module")
def baseline():
    mp = pytest.MonkeyPatch()
    try:
        return run_mission(mp, active_at=0.0)
    finally:
        mp.undo()


def test_a_nav2_held_from_the_start_ends_the_mission_nav2_stuck(monkeypatch):
    """B3. Red on dev: explore waited on every refusal to its time limit."""
    status, bridge, ended_s = run_mission(monkeypatch, active_at=None)
    assert status["outcome"] == FAILED, status
    assert status["end_code"] == "nav2_stuck", status
    assert str(status["end_reason"]).startswith("nav2_stuck:"), status
    assert ended_s <= NAV2_STUCK_S + 30, ended_s
    assert bridge.refused and bridge.refused[-1][1] == "nav2_stuck", bridge.refused[-3:]
    assert status["explore"]["goals_failed"] == 0, status["explore"]
    assert bridge.goal is None, "no goal may have reached nav2"


def test_the_baseline_mission_reaches_its_outcome(baseline):
    status, bridge, _ = baseline
    assert status["outcome"] != FAILED and status["end_code"] is None, status
    assert not bridge.refused


@pytest.mark.parametrize("active_at", [60.0, 110.0])
def test_a_nav2_that_comes_up_late_ends_no_mission(monkeypatch, baseline, active_at):
    """B3's progress pair: held up to 110 s, nav2 is never called stuck and
    the mission ends as the baseline's does."""
    status, bridge, ended_s = run_mission(monkeypatch, active_at=active_at)
    assert status["end_code"] is None, status
    assert status["outcome"] == baseline[0]["outcome"], (status["outcome"], status["end_reason"])
    assert bridge.refused and all(r[1] == "nav2_starting" for r in bridge.refused), bridge.refused
    assert bridge.refused[-1][0] < active_at
    assert ended_s > active_at


def test_explore_raises_nav2_stuck_on_the_robot_servers_reason():
    from brain.explore import ExploreAgent

    class _StuckNav:
        def set_goal(self, x_m, y_m):
            return {"accepted": False, "reason": "nav2_stuck", "retryable": True,
                    "bridge_status": 503, "detail": "nav2 is stuck"}

    agent = ExploreAgent.__new__(ExploreAgent)
    agent.navigator = _StuckNav()
    agent._choice_t0 = None
    agent._aside_at = []
    agent._attempts = []
    agent.events = []
    agent._event = lambda name, **kw: agent.events.append((name, kw))
    agent.goals_failed = 0
    with pytest.raises(Nav2Stuck, match="nav2 is stuck"):
        agent._send(2.0, 1.0, "frontier", now=0.0)
    assert agent.goals_failed == 0 and agent.goal_refused == "nav2_stuck"
