# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.432: a boxed-in search ends early and says why.

`boxed_in_s` seconds with nothing gained (the body's own path length) while
the safety layer refuses at least `BOXED_IN_REFUSED` moves ends a mission
`blocked`, under a policy that says `ends_boxed_in`. A robot that waits on
purpose is not boxed in: a pause, a person in the way, a held nav2 goal, a
cloud answer owed and a dock return each have their case here.
"""
import importlib.util
import json
import logging
import math
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from brain.agent import StepResult
from brain.perceive import FrameReportedPipeline
from brain.tiered import TieredVision
from control import brain_server, mission_policies
from control.brain_config import DEFAULTS, load_brain_config
from control.mission_runner import (BLOCKED, BOXED_IN_GAIN_M, BOXED_IN_REFUSED, OUT_OF_BUDGET,
                                    MissionRunner)
from robot.interface import BATTERY_CHECK
from robot.safety import SafetyViolation
from sim.maps import build_world
from sim.mock_robot import MockRobot
from sim.mock_world import MockWorld
from tests.test_bearing_turns import _quiet_cloud
from tests.test_explore import FakeNav

TARGET, TICK_S, BOXED_S = "red backpack", 0.25, 120.0


@pytest.fixture(autouse=True)
def _quiet_logs():
    logging.disable(logging.CRITICAL)
    yield
    logging.disable(logging.NOTSET)


@pytest.fixture
def every_policy(monkeypatch):
    """The rule on for every built-in, so a wait is what spares a mission
    here and never the policy's own switch."""
    for p in mission_policies.BUILTINS:
        monkeypatch.setitem(mission_policies._REGISTRY, p.name,
                            type(p)(**{**p.__dict__, "ends_boxed_in": True}))


def _runner(policy="frontier", boxed=BOXED_S, limit=600.0, **kw):
    grid = build_world("scaled_house")
    robot = MockRobot(grid, render=False)
    if policy == "tiered":
        kw["vision_fn"] = TieredVision(FrameReportedPipeline(TARGET), _quiet_cloud)
    elif policy == "vision":
        kw["vision_fn"] = _quiet_cloud
    if policy == "explore":
        kw["navigator"] = FakeNav(robot)
    runner = MissionRunner(robot, policy=policy, target_object=TARGET, world=MockWorld(grid),
                           clock=lambda: grid.sim_time, idle=robot.pass_time,
                           mission_time_limit_s=limit, boxed_in_s=boxed, **kw)
    return runner, robot, grid


def _script(runner, robot, step):
    """The agent's steps from `step(n)` -> (action, executed, detail[, seconds
    the step takes]); nothing of the body moves unless `step` moves it."""
    n = [0]

    def go():
        n[0] += 1                       # counted if it raises, too
        action, executed, detail, *took = step(n[0] - 1)
        robot.pass_time(took[0] if took else 0.0)
        r = StepResult(step=n[0], frame={}, scene={}, action=action, executed=executed, detail=detail)
        runner.agent.history.append(r)
        return r
    runner.agent.step = go


def _drive(runner, robot, until=10 ** 6, each=None):
    runner.start()
    for n in range(until):
        if each is not None:
            each(n)
        if not runner.tick():
            break
        robot.pass_time(TICK_S)
    return runner.status()


def boxed(n):
    """3.425's nine that stand still: three STOPs, then a refused RIGHT."""
    return ("RIGHT", False, "Blocked RIGHT: no room to turn") if n % 4 == 3 else ("STOP", True, {})


# ---------- the end ----------

def test_a_robot_boxed_in_ends_blocked_and_says_how_long_and_what_refused_last():
    runner, robot, grid = _runner()
    _script(runner, robot, boxed)
    s = _drive(runner, robot)
    assert s["outcome"] == BLOCKED
    assert BOXED_S <= grid.sim_time <= BOXED_S + 3
    assert s["end_reason"].startswith("boxed in: nothing gained for 120 s (moved 0 cm)")
    assert s["end_reason"].endswith("the last was RIGHT: Blocked RIGHT: no room to turn")
    assert s["stuck_episodes"] == 0


@pytest.mark.parametrize("policy", [p.name for p in mission_policies.BUILTINS])
def test_the_shipped_config_has_it_off_for_each_policy(every_policy, policy):
    """M52. Every policy's own switch is on here, so only the config spares it."""
    shipped = load_brain_config()["boxed_in_s"]
    assert shipped == 0 and DEFAULTS["boxed_in_s"] == 0
    for given in (shipped, shipped or None):        # as read, and as `brain_server` passes it
        runner, robot, _ = _runner(policy, boxed=given, limit=200.0)
        _script(runner, robot, boxed)
        assert _drive(runner, robot)["outcome"] == OUT_OF_BUDGET


@pytest.mark.parametrize("line, passed", [(None, 0.0), (240, 240.0)])
def test_the_brain_server_passes_the_configs_line(tmp_path, monkeypatch, line, passed):
    """None: the shipped file, untouched."""
    path = None
    if line:
        path = tmp_path / "robot.yaml"
        path.write_text(f"brain:\n  boxed_in_s: {line}\n")
    made, init = [], MissionRunner.__init__

    def kept(self, *args, **kw):
        init(self, *args, **kw)
        made.append(self.boxed_in_s)
    monkeypatch.setattr(MissionRunner, "__init__", kept)
    robot = MockRobot(build_world("scaled_house"), render=False)
    app = brain_server.create_app(config_path=path and str(path), robot_factory=lambda: robot)
    with TestClient(app) as client:
        client.post("/mission/start", json={"target_object": TARGET, "policy": "frontier",
                                            "max_steps": 1}).raise_for_status()
    assert made == [passed]


def test_the_constructor_has_it_off():
    assert MissionRunner(MockRobot(build_world("scaled_house"), render=False), target_object=TARGET).boxed_in_s == 0


def test_only_a_policy_that_says_so_is_ended():
    assert [p.name for p in mission_policies.BUILTINS if p.ends_boxed_in] == ["frontier"]
    for policy in ("explore", "tiered", "vision"):
        runner, robot, _ = _runner(policy, limit=200.0)
        _script(runner, robot, boxed)
        assert _drive(runner, robot)["outcome"] == OUT_OF_BUDGET, policy


def test_a_few_refusals_are_not_enough():
    runner, robot, _ = _runner(limit=200.0)
    _script(runner, robot, lambda n: ("RIGHT", False, "no") if n < BOXED_IN_REFUSED - 1
            else ("LEFT", True, {}))
    assert _drive(runner, robot)["outcome"] == OUT_OF_BUDGET


@pytest.mark.parametrize("metres", [BOXED_IN_GAIN_M + 0.01, -1.0])
def test_a_gain_or_a_restarted_odometer_begins_again(metres):
    """At 60 s the path grows, or falls back to 0 as after a robot server's
    restart: the 120 s are counted from there."""
    runner, robot, grid = _runner()
    real, extra = robot.get_odometry, [2.0]
    robot.get_odometry = lambda: {**real(), "distance_m": real()["distance_m"] + extra[0]}

    def step(n):
        if grid.sim_time >= 60.0 and extra[0] == 2.0:
            extra[0] += metres
        return boxed(n)
    _script(runner, robot, step)
    assert _drive(runner, robot)["outcome"] == BLOCKED
    assert 180.0 <= grid.sim_time <= 183.0


def test_one_lost_odometry_read_does_not_begin_again():
    runner, robot, grid = _runner()
    real, reads = robot.get_odometry, [0]

    def flaky():
        reads[0] += 1
        if reads[0] % 7 == 0:
            raise OSError("timed out")
        return real()
    robot.get_odometry = flaky
    _script(runner, robot, boxed)
    assert _drive(runner, robot)["outcome"] == BLOCKED
    assert grid.sim_time <= BOXED_S + 5


@pytest.mark.parametrize("bad", ["-1", ".nan", ".inf", "true", "'120'"])
def test_a_line_that_is_no_number_of_seconds_is_refused(tmp_path, bad):
    path = tmp_path / "robot.yaml"
    path.write_text(f"brain:\n  boxed_in_s: {bad}\n")
    with pytest.raises(ValueError, match="boxed_in_s"):
        load_brain_config(path)


def test_the_servers_battery_check_is_not_counted():
    """60 s of it in the middle: the end comes 60 s later."""
    runner, robot, grid = _runner()
    _script(runner, robot, lambda n: ("RIGHT", False, f"{BATTERY_CHECK}: reading it at rest")
            if 50.0 <= grid.sim_time < 110.0 else boxed(n))
    assert _drive(runner, robot)["outcome"] == BLOCKED
    assert BOXED_S + 60 <= grid.sim_time <= BOXED_S + 64


def test_a_body_with_no_odometry_is_never_called_boxed_in():
    runner, robot, _ = _runner(limit=200.0)
    robot.get_odometry = lambda: {"usable": False, "distance_m": None, "heading_deg": None}
    _script(runner, robot, boxed)
    assert _drive(runner, robot)["outcome"] == OUT_OF_BUDGET


# ---------- waits on purpose: none of their time is counted ----------

def _ends_later_by(s, runner, robot, grid):
    """The same boxed-in robot, `s` seconds of whose time was a wait: it is
    ended by exactly that much more (a tick or two either way)."""
    status = _drive(runner, robot)
    assert status["outcome"] == BLOCKED, status["end_reason"]
    assert status["end_reason"].startswith("boxed in: nothing gained for 12"), status["end_reason"]
    assert BOXED_S + s - 1 <= grid.sim_time <= BOXED_S + s + 5


def test_a_pause_is_not_counted(every_policy):
    """A person's hold: `_hold()` and `_held_tick()`, the D-pad's own path.
    They may have cleared the way without driving it, so the 120 s begin again
    when they let go."""
    from robot.interface import Preempted
    runner, robot, grid = _runner()
    let_go = [None]

    def step(n):
        if n == 40:
            let_go[0] = grid.sim_time + 120.0
            raise Preempted("twin-dpad is driving -- the brain waits")
        return boxed(n)
    _script(runner, robot, step)
    look = runner._gated.look_center

    def probe():
        if let_go[0] is not None and grid.sim_time < let_go[0]:
            raise Preempted("twin-dpad is driving -- the brain waits")
        return look()
    runner._gated.look_center = probe
    status = _drive(runner, robot)
    assert status["outcome"] == BLOCKED and status["holds"]["count"] == 1
    assert let_go[0] + BOXED_S <= grid.sim_time <= let_go[0] + BOXED_S + 5


def test_a_held_nav2_goal_is_not_counted(every_policy):
    """Explore's WAIT, refused goals and nav2 still starting included."""
    runner, robot, grid = _runner("explore")
    _script(runner, robot, lambda n: ("WAIT", n % 2 == 0, "nav2 active: frontier")
            if 20.0 <= grid.sim_time < 140.0 else boxed(n))
    _ends_later_by(120.0, runner, robot, grid)


def test_a_cloud_answer_owed_is_not_counted(every_policy):
    """A tier with a question in flight, tick after tick."""
    runner, robot, grid = _runner("tiered")

    def step(n):
        return boxed(n)
    _script(runner, robot, step)
    go = runner.agent.step

    def asked():
        r = go()
        r.scene["_tier"] = {"in_flight": "sighting" if 20.0 <= grid.sim_time < 140.0 else None}
        return r
    runner.agent.step = asked
    _ends_later_by(120.0, runner, robot, grid)


def test_a_slow_model_call_is_not_counted(every_policy):
    """The vision policy's call takes 5 s of every step: the 120 s are the
    robot's own, not the model's."""
    runner, robot, grid = _runner("vision", limit=6000.0)
    took = [0.0]

    def slow(frame):
        robot.pass_time(5.0)
        took[0] += 5.0
        return _quiet_cloud(frame)
    runner.vision_fn = slow
    seen = runner._guarded_vision
    n = [0]

    def step():
        seen({"detections": []})
        n[0] += 1
        action, executed, detail = boxed(n[0])
        r = StepResult(step=n[0], frame={}, scene={}, action=action, executed=executed, detail=detail)
        runner.agent.history.append(r)
        return r
    runner.agent.step = step
    s = _drive(runner, robot)
    assert s["outcome"] == BLOCKED
    assert BOXED_S - 1 <= grid.sim_time - took[0] <= BOXED_S + 5


def test_the_cooldown_after_a_back_off_is_not_counted(every_policy):
    """3.31's own wait of 30 s: five refused FORWARDs, then the boxed-in cycle."""
    runner, robot, grid = _runner()
    _script(runner, robot, lambda n: ("FORWARD", False, "Blocked FORWARD") if n < 5 else boxed(n))

    def closed(*a, **k):
        raise SafetyViolation("Blocked REVERSE")
    runner.agent.safety.check_and_execute = closed      # nothing gained by the back-off
    _ends_later_by(30.0, runner, robot, grid)
    assert runner.status()["stuck_episodes"] == 1


def test_a_dead_command_route_is_not_counted(every_policy):
    """3.353.F's hold: the refusals were the route's, so it begins again."""
    from control.mission_runner import ROUTE_DOWN_S
    runner, robot, grid = _runner()
    _script(runner, robot, boxed)
    runner._route_get_health = lambda: {}
    runner._route_age = lambda: ROUTE_DOWN_S + 1 if 60.0 <= grid.sim_time < 75.0 else None
    status = _drive(runner, robot)
    assert status["outcome"] == BLOCKED and status["route_hold"]["holds"] == 1
    assert 75.0 + BOXED_S <= grid.sim_time <= 75.0 + BOXED_S + 6


def test_a_picks_question_and_the_charger_are_not_counted(every_policy):
    """Both are seconds of `_paused_s()`; the charger's ticks never reach the
    rule either (`_tick_body`)."""
    runner, robot, grid = _runner()
    _script(runner, robot, boxed)
    real = runner._paused_s
    runner._paused_s = lambda: real() + min(120.0, max(0.0, grid.sim_time - 20.0))
    _ends_later_by(120.0, runner, robot, grid)


def test_a_charge_begins_the_count_again():
    runner, robot, _ = _runner()
    _script(runner, robot, boxed)
    _drive(runner, robot, until=80)
    assert runner._still_s > 10 and runner._still_refused > 1
    runner._start_charge()
    assert (runner._still_mark, runner._still_from_m, runner._still_s, runner._still_refused) == (None, None, 0.0, 0)


def test_a_person_in_the_way_who_moves_on_is_waited_for():
    """Someone boxes the robot in for 60 s, `test_stuck_retry.py`'s wait, and
    goes: the mission drives on."""
    runner, robot, grid = _runner()
    gone = [False]

    def step(n):
        if grid.sim_time < 60.0:
            return boxed(n)
        if not gone[0]:
            gone[0] = True
            grid.x += 1.0
        robot.drive_forward()
        return "FORWARD", True, {}
    _script(runner, robot, step)
    before = robot.get_odometry()["distance_m"]
    runner.start()
    while grid.sim_time < 180.0 and runner.tick():
        robot.pass_time(TICK_S)
        if gone[0] and robot.get_odometry()["distance_m"] - before > 0.5:
            break
    assert runner.is_running() and gone[0]


def test_a_dock_return_is_never_judged(every_policy, monkeypatch):
    """The trip home is the mission's last phase, not its search."""
    runner, robot, grid = _runner("explore")
    _script(runner, robot, boxed)
    ticks = [0]

    def home():
        ticks[0] += 1
        return True
    runner.start()
    runner._pending_end = ("exhausted", "nothing left", {})
    monkeypatch.setattr(runner, "_return_tick", home)
    monkeypatch.setattr(runner, "_boxed_in", lambda *a: pytest.fail("the trip home was judged"))
    for _ in range(1000):
        assert runner.tick()
        robot.pass_time(TICK_S)
    assert ticks[0] == 1000 and runner.is_running() and math.isfinite(grid.sim_time)


# ---------- the bars, pinned on the recorded rows ----------

EVAL = Path(__file__).resolve().parents[1] / "evaluations" / "boxed-in-search-3432"


def _module(name):
    spec = importlib.util.spec_from_file_location(f"boxed_in_3432_{name}", EVAL / f"{name}.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


@pytest.mark.parametrize("off, on, ended, cm", [
    ("known-frontier", "on-known-frontier", 50, 5), ("known-frontier", "on-known-frontier", 50, 20),
    ("off-frontier", "on-frontier", 40, 5), ("off-frontier", "on-frontier", 40, 20),
    ("off-movers", "on-movers", 23, 5)])
def test_the_recorded_bars_1_to_5(off, on, ended, cm):
    bars = _module("bars")
    d = bars.frontier(bars.at(bars.load(off), cm), bars.at(bars.load(on), cm))
    assert d["ended"] == ended
    assert d["1_2_ended_that_gained_later"] == []
    assert d["3_found"][0] == d["3_found"][1] and d["3_rooms"][0] == d["3_rooms"][1]
    assert d["3_metres_apart_max"] <= 0.05 and d["3_not_ended_that_differ"] == []
    assert d["4_missed"] == [] and d["4_seconds_to_end"][1] <= 130.0
    assert not d["5_stayed_not_ended"]
    assert d["8_contacts"] == [0, 0]


def test_the_recorded_miss_with_a_person_about_at_20_cm():
    """Bars 2, 3 and 5 FAILED here, by one mission each: a person stood 1.3 cm
    from the robot's corner for 195 s and moved on, and one mission closed in
    0.5 m with only 49 s of it still."""
    bars = _module("bars")
    d = bars.frontier(bars.at(bars.load("off-movers"), 20), bars.at(bars.load("on-movers"), 20))
    assert d["ended"] == 23 and d["3_found"] == [20, 20] and d["3_rooms"] == [178, 177]
    assert [x[:3] for x in d["1_2_ended_that_gained_later"]] == [["complex_house", "fresh", 12]]
    assert [x[:3] for x in d["5_stayed_not_ended"]] == [["complex_house", "fresh", 13]]
    assert d["3_not_ended_that_differ"] == [] and d["4_missed"] == [] and d["8_contacts"] == [0, 0]


def test_the_recorded_missions_behind_term_4_lose_nothing():
    rows = _module("bars").load("bar10")
    pairs = list(zip(rows[::2], rows[1::2]))
    assert len(pairs) == 112
    changed = [(a, b) for a, b in pairs if {**a, "rule": 0} != {**b, "rule": 0}]
    assert len(changed) == 23 and all(a["long"] for a, _ in changed)
    assert all((a["metres"], a["rooms"]) == (b["metres"], b["rooms"]) and a["outcome"] != "found"
               and b["outcome"] == "blocked" for a, b in changed)


@pytest.mark.parametrize("which, row, headings", [("g4", 10, 1), ("3425", 23, 3), ("3425", 1, None)])
def test_three_known_missions_run_as_recorded(which, row, headings):
    """One that stands still, one that turns in place, one that finds. The rows
    are 3.446's rerun of 3.432's known set: the simulator's distances are measured
    to the bumper since. 3.432's own rows stay as its bars above read them."""
    rows = EVAL.parent / "sim-depth-bumper-3446" / "pins" / "on-known-frontier.jsonl"
    kept = next(r for r in map(json.loads, rows.read_text().splitlines())
                if (r["set"], r["row"], r["cm"]) == (which, row, 5))
    got = _module("missions").mission("frontier", which, row, kept["house"], kept["start"], 5, BOXED_S)
    assert json.loads(json.dumps(got)) == kept
    assert got["outcome"] == ("found" if headings is None else BLOCKED)
    assert headings is None or got["still"][-1]["headings"] == headings
