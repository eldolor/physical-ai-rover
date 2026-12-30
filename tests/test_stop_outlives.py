# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""tests/test_stop_outlives.py

`PLAN-ros-alignment.md` 3.454: a command that the server had before a person's STOP does not start
to move the robot after it, whichever way it is carried out and wherever it waited. One pressed
after the STOP drives.

The order is forced, not timed. A command is held at one of four places while the STOP runs:

* `door`: in its pool thread, before the route's own first line (the gate stands in for
  `require_secret`, a sync dependency, so the request has its number and nothing else);
* `read`: in the goal read that a person's move makes on the bridge;
* `taken`: just after arbitration gave it the robot;
* `lock`: at `motion_lock`, as behind a running verb.
"""

import logging
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx
import pytest
import uvicorn
from fastapi import Header

import robot.server as server
from tests.conftest import asgi_client, free_port
from tests.test_person_wheels_ends_goal import CountingBridge
from tests.test_ros_fallback import Stack
from tests.test_ros_goals import world_with
from tests.test_ros_world import FakeTruth

ME = {"x-driver": "twin-dpad"}
LEFT, RIGHT = {"action": "LEFT", "angle": 90}, {"action": "RIGHT", "angle": 90}
SPIN, ZERO = {"left_rad_s": -1.0, "right_rad_s": 1.0}, {"left_rad_s": 0.0, "right_rad_s": 0.0}
WAIT_S = 10.0
ROWS = Path(__file__).resolve().parents[1] / "evaluations" / "stop-outlives-3454"


class Hold:
    """One stop on a command's way: `reached` when it is there, `go` lets it on."""

    def __init__(self):
        self.reached, self.go = threading.Event(), threading.Event()

    def here(self):
        self.reached.set()
        assert self.go.wait(WAIT_S), "the test never let the held command go"


class SpyLock:
    """A lock that says how many threads wait for it."""

    def __init__(self):
        self.lock, self.waiting, self.count = threading.Lock(), 0, threading.Lock()

    def __enter__(self):
        with self.count:
            self.waiting += 1
        self.lock.acquire()
        with self.count:
            self.waiting -= 1

    def __exit__(self, *_a):
        self.lock.release()


def cells_of(app):
    """The server's own closure variables, by name: {name: cell}."""
    found, seen = {}, set()
    todo = [r.endpoint for r in app.routes if hasattr(r, "endpoint")]
    while todo:
        fn = todo.pop()
        if id(fn) in seen or not hasattr(fn, "__code__"):
            continue
        seen.add(id(fn))
        for name, cell in zip(fn.__code__.co_freevars, fn.__closure__ or ()):
            try:
                value = cell.cell_contents
            except ValueError:
                continue
            found.setdefault(name, cell)
            todo.append(value)
        todo.append(getattr(fn, "__wrapped__", None))
    return found


class Asked:
    """One request, in a thread of its own."""

    def __init__(self, client, path, body, headers):
        def go():
            self.got = client.post(path, json=body, headers=headers)
        self.got, self.thread = None, threading.Thread(target=go, daemon=True)
        self.thread.start()

    def answer(self):
        self.thread.join(WAIT_S)
        assert self.got is not None, "never answered"
        return self.got.json()


class Rig:
    """The robot server under one drive, with a hold for each place a command can wait."""

    def __init__(self, monkeypatch, drive="direct", goals=False, bridge=CountingBridge):
        monkeypatch.delenv("APP_SHARED_SECRET", raising=False)
        monkeypatch.delenv("ROBOT_DRIVE", raising=False)
        real = server.require_secret
        self.door, self.bridge, self.stack = {}, None, None

        def gate(x_app_secret: str = Header(default=""), x_hold: str = Header(default="")):
            real(x_app_secret)
            if x_hold:
                self.door[x_hold].here()
        monkeypatch.setattr(server, "require_secret", gate)
        if goals:
            truth = FakeTruth(1.0, 1.0, 90.0)
            self.bridge = bridge(
                start_truth={k: truth.pose[k] for k in ("x_m", "y_m", "heading_deg")})
            world, _ = world_with(truth=truth, bridge=self.bridge)
            monkeypatch.setattr(server, "get_world", lambda *a, **kw: world)
        else:
            monkeypatch.setenv("WORLD_MODE", "none")
        if drive == "direct":
            real_get_robot = server.get_robot

            def keep(*a, **kw):
                self.robot = real_get_robot(*a, **kw)
                return self.robot
            monkeypatch.setattr(server, "get_robot", keep)
            self.app = server.create_app()
            self.client = asgi_client(self.app)
        else:
            self.stack = Stack(monkeypatch)
            self.client, self.robot = self.stack.client, self.stack.inner
            self.app = self.client.app
            if drive == "ros":
                self.stack.ros_up()
                end = time.monotonic() + WAIT_S
                while not self.client.get("/health").json()["drive"]["ros_up"]:
                    assert time.monotonic() < end, "the ROS side never came up"
                    time.sleep(0.02)
        self.cells = cells_of(self.app)

    def cell(self, name):
        return self.cells[name].cell_contents

    def send(self, path, body, hold=None, **headers):
        """A request in a thread; with `hold`, returned once it waits at the door."""
        if hold:
            self.door[hold] = Hold()
        asked = Asked(self.client, path, body, {**ME, **headers, **({"x-hold": hold} if hold else {})})
        if hold:
            assert self.door[hold].reached.wait(WAIT_S), "it never came to the door"
        return asked

    def held(self, place, path, body):
        """`body` sent and waiting at `place`. Returns (the request, how to let it on)."""
        if place == "door":
            return self.send(path, body, hold="old"), self.door["old"].go.set
        if place == "read":
            self.bridge.hold_read = go = threading.Event()
            asked = self.send(path, body)
            assert self.bridge.read_out.wait(WAIT_S), "it never read the goal"
            return asked, go.set
        if place == "taken":
            real, hold, once = self.cell("arbitrate"), Hold(), threading.Lock()

            def arbitrate(*a, **kw):
                got = real(*a, **kw)
                if once.acquire(blocking=False):
                    hold.here()
                return got
            self.cells["arbitrate"].cell_contents = arbitrate
            asked = self.send(path, body)
            assert hold.reached.wait(WAIT_S), "it was never arbitrated"
            return asked, hold.go.set
        spy = self.cells["motion_lock"].cell_contents = SpyLock()
        spy.lock.acquire()                      # a verb that runs
        asked = self.send(path, body)
        self.wait_for(lambda: spy.waiting == 1, "it never waited for the running verb")
        return asked, spy.lock.release

    @staticmethod
    def wait_for(cond, why):
        end = time.monotonic() + WAIT_S
        while not cond():
            assert time.monotonic() < end, why
            time.sleep(0.005)

    def stop(self, **headers):
        r = self.client.post("/stop", json={}, headers={**ME, **headers})
        assert r.status_code == 200 and r.json()["executed"], r.text
        return r.json()

    def pose(self):
        w = self.robot.world
        return w.x, w.y, w.theta

    def wheels(self):
        w = self.robot.get_wheel_state()
        return w["left"]["velocity_rad_s"], w["right"]["velocity_rad_s"]

    def goal(self, **kw):
        return self.client.post("/world/goal", json={"x_m": 2.0, "y_m": 1.0}, headers={**ME, **kw}).json()

    def close(self):
        if self.stack:
            self.stack.close()


@pytest.fixture
def rig(monkeypatch):
    made = []

    def make(*a, **kw):
        made.append(Rig(monkeypatch, *a, **kw))
        return made[-1]
    yield make
    for r in made:
        r.close()


def dropped(answer):
    return not answer.get("executed", answer.get("accepted")) and answer.get("reason") == "stopped"


# ---------- an older command does not move the robot ----------

@pytest.mark.parametrize("drive,goals,place", [
    ("direct", False, "door"), ("direct", True, "read"), ("direct", False, "taken"), ("direct", False, "lock"),
    ("fallback", False, "door"), ("fallback", False, "taken"), ("fallback", False, "lock"),
    ("ros", False, "door"), ("ros", True, "read"), ("ros", False, "taken")])
def test_a_verb_that_waits_as_the_stop_runs_does_not_move(rig, drive, goals, place):
    r = rig(drive, goals)
    asked, let_go = r.held(place, "/action", LEFT)
    r.stop()
    before = r.pose()
    let_go()
    answer = asked.answer()
    assert r.pose() == before, f"it moved after the STOP: {answer}"
    assert dropped(answer), answer
    assert "LEFT" in answer["detail"]


@pytest.mark.parametrize("goals,place", [(False, "door"), (True, "read"), (False, "taken"), (False, "lock")])
def test_a_wheel_command_that_waits_as_the_stop_runs_does_not_move(rig, goals, place):
    r = rig(goals=goals)
    asked, let_go = r.held(place, "/wheels", SPIN)
    r.stop()
    let_go()
    answer = asked.answer()
    assert r.wheels() == (0.0, 0.0), f"it drove after the STOP: {answer}"
    assert dropped(answer), answer


def test_a_goal_that_waits_as_the_stop_runs_is_not_sent(rig):
    r = rig(goals=True)
    asked = r.send("/world/goal", {"x_m": 2.0, "y_m": 1.0}, hold="old")
    r.stop()
    r.door["old"].go.set()
    assert dropped(asked.answer())
    assert r.bridge.goal is None


def test_a_camera_step_that_waits_is_dropped_too(rig):
    r = rig()
    asked = r.send("/action", {"action": "LOOK_LEFT"}, hold="old")
    r.stop()
    r.door["old"].go.set()
    assert dropped(asked.answer())


def test_every_tap_that_waits_is_dropped(rig):
    """The reported case: a row of taps behind a running turn."""
    r = rig()
    taps = [r.send("/action", LEFT, hold=f"t{i}") for i in range(7)]
    r.stop()
    before = r.pose()
    for i in range(7):
        r.door[f"t{i}"].go.set()
    assert all(dropped(t.answer()) for t in taps)
    assert r.pose() == before


def test_the_fallback_verb_has_the_servers_stop_baseline(rig):
    """A STOP after the check and before the verb's first motion: the verb ends unmoved (3.84's
    order), which the fallback had no baseline for."""
    r = rig("fallback")
    controller = r.cell("fallback_safety")
    real = controller.check_and_execute

    def late(*a, **kw):
        r.stop()
        return real(*a, **kw)
    controller.check_and_execute = late
    before = r.pose()
    r.client.post("/action", json=LEFT, headers=ME)
    assert r.pose() == before


# ---------- the ways a Stop comes, and what is not one ----------

def test_a_stop_through_action_is_a_stop(rig):
    r = rig()
    asked = r.send("/action", LEFT, hold="old")
    before = r.pose()
    assert r.client.post("/action", json={"action": "STOP"}, headers=ME).json()["executed"]
    r.door["old"].go.set()
    assert dropped(asked.answer()) and r.pose() == before


def test_the_signals_stop_has_no_number_and_is_after_all_the_server_has(rig):
    r = rig()
    asked = r.send("/action", LEFT, hold="old")
    r.cell("stop")(x_driver=server.DRIVER_SHUTDOWN, x_stop_tap=server.NO_TAP, x_stop_ends="")
    before = r.pose()
    r.door["old"].go.set()
    assert dropped(asked.answer()) and r.pose() == before
    assert r.client.post("/action", json=LEFT, headers=ME).json()["executed"]


def test_the_shutdown_buttons_stop_writes_its_number(rig):
    r = rig()
    r.cells["power_off"].cell_contents = lambda *a, **kw: None
    was = r.cell("goal_stop").get("halted", 0)
    assert r.client.post("/power/shutdown", headers=ME).json()["started"]
    assert r.cell("goal_stop").get("halted", 0) > was


def test_a_stop_with_a_wrong_secret_drops_nothing(rig, monkeypatch):
    r = rig()
    monkeypatch.setenv("APP_SHARED_SECRET", "right")
    asked = r.send("/action", LEFT, hold="old", **{"x-app-secret": "right"})
    assert r.client.post("/stop", json={}, headers={**ME, "x-app-secret": "wrong"}).status_code == 401
    r.door["old"].go.set()
    assert asked.answer()["executed"]


@pytest.mark.parametrize("driver", ["brain", "teleop", "ros"])
def test_a_stop_by_autonomy_drops_nothing_of_a_persons(rig, driver):
    r = rig()
    asked = r.send("/action", LEFT, hold="old")
    r.client.post("/stop", json={}, headers={"x-driver": driver})
    r.door["old"].go.set()
    assert asked.answer()["executed"]


def test_a_persons_move_that_ends_a_goal_drops_nothing(rig):
    r = rig(goals=True)
    assert r.goal()["accepted"]
    asked = r.send("/action", LEFT, hold="old")
    assert r.client.post("/action", json=RIGHT, headers=ME).json()["executed"]
    r.wait_for(lambda: r.bridge.goal is None, "the move never ended the goal")
    r.door["old"].go.set()
    assert asked.answer()["executed"]


# ---------- a press after the STOP ----------

@pytest.mark.parametrize("drive", ["direct", "fallback", "ros"])
def test_a_press_after_the_stop_drives_while_an_older_one_still_waits(rig, drive):
    r = rig(drive)
    asked = r.send("/action", LEFT, hold="old")
    r.stop()
    before = r.pose()
    assert r.client.post("/action", json=RIGHT, headers=ME).json()["executed"]
    after = r.pose()
    assert after != before
    r.door["old"].go.set()
    assert dropped(asked.answer()) and r.pose()[2] == pytest.approx(after[2], abs=0.05)


def test_a_press_after_the_stop_drives_from_behind_the_same_lock(rig):
    r = rig()
    old, let_go = r.held("lock", "/action", LEFT)
    r.stop()
    new = r.send("/action", RIGHT)
    r.wait_for(lambda: r.cell("motion_lock").waiting == 2, "the new press never got there")
    let_go()
    assert dropped(old.answer()) and new.answer()["executed"]


def test_a_wheel_command_after_the_stop_drives(rig):
    r = rig()
    r.stop()
    assert r.client.post("/wheels", json=SPIN, headers=ME).json()["executed"]
    assert r.wheels() == (-1.0, 1.0)


def test_a_zero_is_never_dropped(rig):
    r = rig()
    asked = r.send("/wheels", ZERO, hold="old")
    r.stop()
    r.door["old"].go.set()
    assert asked.answer()["executed"]


@pytest.mark.parametrize("path,body", [("/action", LEFT), ("/wheels", SPIN)])
def test_an_older_command_does_not_end_a_goal_sent_after_the_stop(rig, path, body):
    r = rig(goals=True)
    assert r.goal()["accepted"]                 # the goal its read finds
    asked, let_go = r.held("read", path, body)
    r.stop()
    r.wait_for(lambda: r.bridge.goal is None, "the STOP never ended the first goal")
    assert r.goal()["accepted"]
    cancelled, gen = r.bridge.cancelled, r.cell("goal_stop")["gen"]
    let_go()
    assert dropped(asked.answer())
    assert r.cell("goal_stop")["gen"] == gen and not r.cell("goal_stop")["hold"]
    assert r.bridge.goal is not None and r.bridge.cancelled == cancelled


def test_a_press_after_an_overtaken_wheel_post_still_ends_the_goal(rig):
    """The older post read the goal and spared it; the stream's next post must read it again."""
    r = rig(goals=True)
    assert r.goal()["accepted"]
    asked, let_go = r.held("read", "/wheels", SPIN)
    r.stop()
    r.wait_for(lambda: r.bridge.goal is None, "the STOP never ended the first goal")
    assert r.goal()["accepted"]
    let_go()
    asked.answer()
    assert r.client.post("/wheels", json=SPIN, headers=ME).json()["executed"]
    r.wait_for(lambda: r.bridge.goal is None, "the new press did not end the goal")


class SlowTakingBridge(CountingBridge):
    """Its answer to a goal post can be held once nav2 has the goal, or be a no (`refuse`: the answer)."""
    hold_take = refuse = None

    def handler(self, request):
        if request.method == "POST" and request.url.path == "/goal" and self.refuse:
            answer, self.refuse = self.refuse, None
            return answer
        answer = super().handler(request)
        if request.method == "POST" and request.url.path == "/goal" and self.hold_take:
            self.hold_take.here()
        return answer


@pytest.mark.parametrize("order,ends", [
    ("goal press read", True), ("press goal read", False),
    ("sent press taken read", True), ("sent press read taken", True), ("press sent read taken", False),
    ("goal press refused read", True), ("goal press failed read", True), ("press goal refused read", False)])
def test_a_press_while_an_older_read_is_out_ends_the_goals_sent_before_it_alone(rig, order, ends):
    """The reviews: one read per driver at a time, so a press after the STOP makes none while the older
    post's is out. That read, back at last, speaks for the press: it ends a goal sent before the press,
    also one whose answer is late (`sent`, then `taken`), and never one sent after it. A goal
    that the bridge refused or never answered is no goal, and does not shield the one before it."""
    r = rig(goals=True, bridge=SlowTakingBridge)
    assert r.goal()["accepted"]
    old, let_go = r.held("read", "/wheels", SPIN)
    r.stop()
    ending = r.cell("goal_stop")        # its loop done: until then `owned` counts no press's goal (3.335.C)
    r.wait_for(lambda: ending["over"] == ending["gen"], "the STOP never ended the first goal")
    late_goal = None
    for step in order.split():
        if step == "press":
            for body in (SPIN, ZERO):
                assert r.client.post("/wheels", json=body, headers=ME).json()["executed"]
        elif step == "goal":
            assert r.goal()["accepted"]
        elif step in ("refused", "failed"):
            r.bridge.refuse = (httpx.Response(200, json={"accepted": False, "reason": "refused"})
                               if step == "refused" else httpx.Response(500, json={"detail": "test"}))
            assert not r.goal()["accepted"]
        elif step == "sent":
            r.bridge.hold_take = Hold()
            late_goal = r.send("/world/goal", {"x_m": 2.0, "y_m": 1.0})
            assert r.bridge.hold_take.reached.wait(WAIT_S)
        elif step == "taken":
            r.bridge.hold_take.go.set()
            late_goal.answer()
        else:
            let_go()
            assert dropped(old.answer())
    if ends:
        r.wait_for(lambda: r.bridge.goal is None, "the goal outlived the press")
    else:
        time.sleep(3 * server.GOAL_STOP_POLL_S)         # a loop that ended it would have by now
        assert r.bridge.goal is not None and not r.cell("goal_stop")["hold"]


@pytest.mark.parametrize("path,body", [("/action", LEFT), ("/wheels", SPIN)])
@pytest.mark.parametrize("place", ["door", "read"])
def test_one_dropped_early_takes_the_robot_from_nobody_and_reads_no_bridge(rig, place, path, body):
    r = rig(goals=True)
    asked, let_go = r.held(place, path, body)
    r.stop()
    reads = r.bridge.goal_reads
    state = r.cell("state")
    was = {k: state[k] for k in ("driver", "driver_at", "last_command_at", "verb_seq")}
    let_go()
    assert dropped(asked.answer())
    assert {k: state[k] for k in was} == was
    assert r.bridge.goal_reads == reads


# ---------- the number ----------

def test_the_number_reaches_the_routes_pool_thread_over_real_http(rig):
    """M162 b: through uvicorn's socket, every middleware and the thread pool."""
    r = rig()

    def seen():
        return {"no": server.REQUEST_NO.get(), "thread": threading.current_thread().name}
    r.app.add_api_route("/seen", seen)
    r.app.router.routes.insert(0, r.app.router.routes.pop())     # before the twin's catch-all mount
    port = free_port()
    srv = uvicorn.Server(uvicorn.Config(r.app, host="127.0.0.1", port=port, log_level="warning", lifespan="off"))
    loop = threading.Thread(target=srv.run, daemon=True)
    loop.start()
    try:
        r.wait_for(lambda: srv.started, "uvicorn never started")
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=WAIT_S) as r.client:
            a, b = (r.client.get("/seen").json() for _ in range(2))
            assert a["no"] is not None and b["no"] > a["no"]
            assert "worker" in a["thread"].lower(), a
            asked = r.send("/action", LEFT, hold="old")
            r.stop()
            before = r.pose()
            r.door["old"].go.set()
            assert dropped(asked.answer()) and r.pose() == before
    finally:
        srv.should_exit = True
        loop.join(WAIT_S)


def test_a_persons_motion_with_no_number_runs_and_is_logged_once(rig, caplog):
    r = rig()
    r.stop()
    act = next(x.endpoint for x in r.app.routes if getattr(x, "path", "").endswith("/action"))
    with caplog.at_level(logging.WARNING):
        for _ in range(2):
            assert act(server.ActionRequest(**LEFT), x_driver="twin-dpad")["executed"]
            assert act(server.ActionRequest(**LEFT), x_driver="ros") is not None
    assert sum("no arrival number" in m for m in caplog.messages) == 1


def test_halted_never_goes_down_and_a_start_does_not_reset_it(rig):
    """M162 c. Two STOPs that run in the other order, then a mission's start."""
    r = rig()
    first = r.send("/stop", {}, hold="stop1")
    between = r.send("/action", LEFT, hold="old")
    mark = r.stop()["stop_mark"]
    high = r.cell("goal_stop")["halted"]
    r.door["stop1"].go.set()
    first.answer()
    assert r.cell("goal_stop")["halted"] == high
    r.client.post("/autonomy/resume", json={}, headers={"x-driver": "brain"})
    r.cell("goal_stop")["autonomy_stopped"] = None      # whatever the start's mark said (3.399.R)
    assert r.cell("goal_stop")["halted"] == high and mark is not None
    r.door["old"].go.set()
    assert dropped(between.answer())


def test_arrival_order_is_outermost_then_the_caller_watch(rig):
    """M162 a: 3.147's watcher still hears the socket; tests/test_verb_caller_gone.py proves it does."""
    names = [m.cls.__name__ for m in rig().app.user_middleware]
    assert names[:2] == ["ArrivalOrder", "CallerWatch"]


# ---------- the brain and nav2: nothing new ----------

def test_the_brain_is_still_answered_by_the_latch(rig):
    r = rig()
    asked = r.send("/action", LEFT, hold="old", **{"x-driver": "brain"})
    r.stop()
    r.door["old"].go.set()
    assert asked.answer()["reason"] == "person_stop"


def test_nav2s_wheel_posts_are_not_judged_by_the_number(rig):
    r = rig()
    asked = r.send("/wheels", SPIN, hold="old", **{"x-driver": "ros"})
    r.stop()
    r.door["old"].go.set()
    assert asked.answer().get("reason") != "stopped"


# ---------- the counted rows, read by their own judges ----------
def judged(script, rows):
    """(exit code, {bar: how many missed it}, all it printed). In a process of its own: its modules have
    plain names (`count`, `show`)."""
    p = subprocess.run([sys.executable, str(ROWS / script), "judge", str(ROWS / rows)],
                       capture_output=True, text=True, timeout=120)
    bars = re.findall(r"^bar (\d): (?:PASS|MISS \((\d+)\))", p.stdout, re.M)
    return p.returncode, {int(bar): int(missed or 0) for bar, missed in bars}, p.stdout + p.stderr


def test_the_count_failed_two_bars_by_one_run_each():
    code, bars, said = judged("count.py", "counted.jsonl")
    assert (code, bars) == (1, {1: 0, 2: 0, 3: 0, 4: 1, 5: 0, 6: 0, 7: 1, 8: 0}), said
    assert "branch page8-ros 4: 0 ms, 8.5 deg" in said and "branch go1 9: turned 95.1 deg" in said


def test_the_turn_check_met_every_bar():
    code, bars, said = judged("turns.py", "turns.jsonl")
    assert (code, bars) == (0, {1: 0, 2: 0, 3: 0}), said
    for number in ("3a angle: branch less dev +0.11, dev 90.56,", "3b spread: branch less dev +0.0984 of dev, dev 1.605,",
                   "3c off by more than 5: branch less dev -0.00667, dev 0.03333,",
                   "3d correction time: branch less dev -15.3, dev 113.7,",
                   "3e length of the turn: branch less dev -13.2, dev 3134,",
                   "3f corrected over 0.3 s: branch less dev -0.02, dev 0.1067,",
                   "old motion: {'dev': '1.2 deg left at most', 'branch': '1.3 deg left at most'}",
                   "when a correction began, least: {'dev': 84.1, 'branch': 84.8}",
                   "longest gap in the heading, ms: 155", "void: []"):
        assert number in said, said


def test_the_turn_check_still_has_the_limits_it_ran_with():
    """Its rows are well inside them, so a looser one would not show in the result."""
    text = (ROWS / "turns.py").read_text()
    for line in ('RUNS = {"go1": 150, **dict.fromkeys(ROS, 150)}', "AFTER_MS, OLD_DEG, OFF_DEG, LONG_MS = 100.0, 8.0, 5.0, 300.0",
                 "TURN_DEG, GAP_MS = 12.0, 500 ", "ALPHA, SHUFFLES = 0.01, 99_999"):
        assert f"\n{line}" in text, line
