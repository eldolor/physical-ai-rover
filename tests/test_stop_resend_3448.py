# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.448: a Stop, and the put-back of one, whose robot server does not answer. In
process; the real two-process runs are evaluations/stop-resend-3448/run.py's.
"""
import asyncio
import inspect
import json
import re
import threading
import time

import httpx
import pytest
from fastapi.testclient import TestClient

import control.brain_server as bs
from control import nogo_store, shutdown_stop
from control.mission_runner import CameraUnavailable, LinkLost, MissionRunner
from control.remote_robot import VOID_TIMEOUT_S, RemoteRobot, StartUnanswered
from control.shutdown_stop import ShutdownStop
from control.stop_sent import StopSent
from tests.test_arrival_reconfirm import _wait_outcome, reconfirm_app  # noqa: F401
from tests.test_mission_record_3373 import _lines, record_config  # noqa: F401
from tests.test_mission_start_gap_3443 import Held, _start_held
from tests.test_no_go_restore import FRAME, START as ZONE_START, _slow, rig  # noqa: F401
from tests.test_restart_mid_mission_3434 import MOVES, START, _app, _running, _until
from tests.test_trace_header import loggers_enabled  # noqa: F401 -- autouse: a sweep module's logging.disable()

SILENT_S = 20.0
REAL_ANSWER_S = bs.STOP_ANSWER_S


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    """The answer's wait, cut short where the test is not about its length."""
    monkeypatch.setattr(bs, "STOP_ANSWER_S", 0.4)


def _no_thread(monkeypatch, name=None):
    """No thread starts: none at all, or none of that name."""
    real = threading.Thread.start

    def start(self):
        if name is None or self.name == name:
            raise RuntimeError("can't start new thread")
        return real(self)
    monkeypatch.setattr(threading.Thread, "start", start)


class Silence:
    """The robot server's answer to `/stop`, held back until `end()`; `end(error)` fails it."""

    def __init__(self, robot):
        self.robot, self.asked, self.over, self.error = robot, 0, threading.Event(), None
        self.threads = []
        robot.at_stop = self

    def __call__(self):
        self.asked += 1
        self.threads.append(threading.current_thread().name)
        if not self.over.wait(SILENT_S):
            raise httpx.ReadTimeout("silent")
        if self.error is not None:
            raise self.error

    def end(self, error=None):
        self.error = error
        self.over.set()

    def again(self):
        self.error, self.over = None, threading.Event()


@pytest.fixture
def brain(record_config):  # noqa: F811
    app, robot = _app(record_config)
    robot.at_stop = None
    with TestClient(app) as client:
        yield client, app, robot
        robot.at_stop = None
        client.post("/mission/stop")


def _in_thread(fn):
    got = {}

    def run():
        t0 = time.monotonic()
        got["r"] = fn()
        got["s"] = time.monotonic() - t0
    t = threading.Thread(target=run)
    t.start()
    return t, got


# ---------- a Stop on a mission that runs ----------

def test_a_stop_on_a_silent_robot_server_does_not_hold_the_brain(brain):
    """Fault 3. Red on dev: /health waits for the `/stop`."""
    client, app, robot = brain
    runner, _d = _running(client, app, robot)
    silent = Silence(robot)
    t, got = _in_thread(lambda: client.post("/mission/stop"))
    assert _until(lambda: silent.asked)
    worst = 0.0
    for path in ("/health", "/mission/status") * 5:
        t0 = time.monotonic()
        assert client.get(path).status_code == 200
        worst = max(worst, time.monotonic() - t0)
    t.join(5)
    assert not t.is_alive() and worst < 0.3, worst
    assert got["r"].status_code == 200
    body = got["r"].json()
    assert body["stopped"] is True and body["robot_answered"] is False
    assert body["status"]["running"] is False and not runner.is_running()
    silent.end()


def test_a_stop_is_answered_before_the_pages_own_limit(brain, monkeypatch):
    monkeypatch.setattr(bs, "STOP_ANSWER_S", REAL_ANSWER_S)
    client, app, robot = brain
    _running(client, app, robot)
    silent = Silence(robot)
    t0 = time.monotonic()
    r = client.post("/mission/stop")
    assert r.json()["robot_answered"] is False and time.monotonic() - t0 < 2.8
    silent.end()


def test_no_move_passes_while_the_stop_is_out(brain):
    client, app, robot = brain
    _running(client, app, robot)
    silent = Silence(robot)
    client.post("/mission/stop")
    at = len(robot.calls)
    time.sleep(0.3)
    assert not MOVES & set(robot.calls[at:])
    silent.end()
    time.sleep(0.1)
    assert not MOVES & set(robot.calls[at:])


def test_a_stop_heard_says_so_and_the_record_is_whole(brain):
    client, app, robot = brain
    runner, d = _running(client, app, robot)
    r = client.post("/mission/stop").json()
    assert r["robot_answered"] is True and r["stopped"] is True
    rec = app.state.brain_state["mission_recorder"]
    assert rec.finished.wait(10)
    trace = _lines(d / "trace.jsonl")
    assert trace[-1]["kind"] == "end"
    assert json.loads((d / "meta.json").read_text())["unfinished"] is False
    st = runner.status()
    assert (st["outcome"], st["end_via"]) == ("cancelled", "brain_stop")
    # A second Stop: nothing to send, nothing known anew.
    n = robot.calls.count("stop")
    again = client.post("/mission/stop").json()
    assert again["robot_answered"] is None and robot.calls.count("stop") == n


def test_the_next_stop_sends_an_unheard_one_again(brain):
    client, app, robot = brain
    runner, _d = _running(client, app, robot)
    silent = Silence(robot)
    client.post("/mission/stop")
    # Still out: the second Stop waits for the first's, and sends nothing.
    assert client.post("/mission/stop").json()["robot_answered"] is False
    assert silent.asked == 1
    silent.end(httpx.ReadTimeout("lost"))
    assert runner.end_stop.done.wait(5) and runner.end_stop.heard is False
    robot.at_stop = None
    n = robot.calls.count("stop")
    r = client.post("/mission/stop")
    assert r.json()["robot_answered"] is True and robot.calls.count("stop") == n + 1


@pytest.mark.parametrize("status", [401, 500])
def test_a_refused_stop_is_not_an_answered_one(brain, status):
    client, app, robot = brain
    _running(client, app, robot)
    refusing = RemoteRobot("http://robot", client=httpx.Client(transport=httpx.MockTransport(
        lambda _r: httpx.Response(status, json={"detail": "no"}))))
    robot.at_stop = refusing.stop
    assert client.post("/mission/stop").json()["robot_answered"] is False


def test_a_stop_in_mid_mission_says_nothing_of_the_ends(brain):
    """An earlier `/stop` of this mission was answered; the end's was not."""
    client, app, robot = brain
    runner, _d = _running(client, app, robot)
    runner._safe_stop()
    assert runner.end_stop.heard is None
    silent = Silence(robot)
    assert client.post("/mission/stop").json()["robot_answered"] is False
    silent.end()


@pytest.mark.parametrize("handler, error", [("_handle_vision_failure", TimeoutError("lost")),
                                            ("_handle_camera_failure", CameraUnavailable("lost")),
                                            ("_handle_link_failure", LinkLost("lost"))])
def test_a_failed_tick_says_nothing_of_the_ends_stop(brain, handler, error):
    """The third review: through the callers themselves. Each stops the car in mid-mission."""
    client, app, robot = brain
    runner, _d = _running(client, app, robot)
    n = robot.calls.count("stop")
    getattr(runner, handler)(error)
    assert robot.calls.count("stop") > n and runner.is_running()
    assert not (runner.end_stop.out or runner.end_stop.done.is_set())
    silent = Silence(robot)
    assert client.post("/mission/stop").json()["robot_answered"] is False
    silent.end()


def test_only_the_missions_end_writes_the_ends_record():
    """The two callers that no failure of one tick reaches, too."""
    calls = re.findall(r"self\._safe_stop\((.*)\)", inspect.getsource(MissionRunner))
    assert len(calls) == 6 and [c for c in calls if c] == ["self.end_stop"]


def test_a_stop_that_meets_a_missions_own_end_is_answered_in_time(brain):
    """The end began on the mission's thread, and its `/stop` hangs."""
    client, app, robot = brain
    runner, _d = _running(client, app, robot)
    silent = Silence(robot)
    t = threading.Thread(target=runner.abort, args=("a test",))
    t.start()
    assert _until(lambda: silent.asked and not runner.is_running())
    t0 = time.monotonic()
    r = client.post("/mission/stop").json()
    assert r["robot_answered"] is False and time.monotonic() - t0 < 1.0
    assert silent.asked == 1
    silent.end()
    t.join(5)


def test_a_missions_failed_end_is_sent_again_by_a_stop(brain):
    client, app, robot = brain
    runner, _d = _running(client, app, robot)

    def lost():
        raise httpx.ReadTimeout("lost")
    robot.at_stop = lost
    runner.abort("a test")
    robot.at_stop = None
    n = robot.calls.count("stop")
    assert client.post("/mission/stop").json()["robot_answered"] is True
    assert robot.calls.count("stop") == n + 1


def test_an_end_that_is_no_stop_keeps_to_the_handlers_own_thread(record_config):  # noqa: F811
    """M117, condition 1: a thread begun as the process ends can die unsent."""
    app, robot = _app(record_config)
    with TestClient(app) as client:
        runner, _d = _running(client, app, robot)
        by, real = [], runner.stop
        runner.stop = lambda *a, **k: (by.append(threading.current_thread().name), real(*a, **k))[1]
        loop = client.portal.call(lambda: threading.current_thread().name)
        client.portal.call(app.state.brain_state["task"].cancel)
        assert _until(lambda: not runner.is_running())
        assert by[0] == loop
        assert runner.loop_cancelled is True and getattr(runner, "stop_work", None) is None


def test_with_no_thread_to_be_had_the_stop_is_sent_all_the_same(brain, monkeypatch):
    client, app, robot = brain
    runner, _d = _running(client, app, robot)
    real = threading.Thread.start

    def start(self):
        if self.name == "mission-stop":
            raise RuntimeError("can't start new thread")
        return real(self)
    monkeypatch.setattr(threading.Thread, "start", start)
    n = robot.calls.count("stop")
    r = client.post("/mission/stop").json()
    assert r["robot_answered"] is True and robot.calls.count("stop") > n
    assert not runner.is_running()


def test_with_no_thread_the_event_loop_waits_for_no_other_ends_stop(brain, monkeypatch):
    """`/code-review`: the mission's own end has begun and its `/stop` hangs; the
    fallback held the event loop for it, up to 40 s."""
    client, app, robot = brain
    runner, _d = _running(client, app, robot)
    silent, real, real_ended = Silence(robot), threading.Thread.start, runner.is_running
    t = threading.Thread(target=runner.abort, args=("a test",))
    t.start()
    assert _until(lambda: silent.asked)

    def start(self):
        if self.name == "mission-stop":
            raise RuntimeError("can't start new thread")
        return real(self)
    monkeypatch.setattr(threading.Thread, "start", start)
    runner.is_running = lambda: True                    # the Stop looked just before it
    t0 = time.monotonic()
    r = client.post("/mission/stop").json()
    took, runner.is_running = time.monotonic() - t0, real_ended
    silent.end()
    t.join(5)
    assert r["robot_answered"] is False and took < 1.5


@pytest.mark.parametrize("no_thread", [True, False])
def test_an_end_that_raises_before_its_stop_still_sends_one(brain, monkeypatch, no_thread):
    """Both reviewers: `_end()` starts threads of its own before its `/stop`."""
    client, app, robot = brain
    runner, _d = _running(client, app, robot)
    real = threading.Thread.start

    def start(self):
        if self.name == "mission-stop" and no_thread:
            raise RuntimeError("can't start new thread")
        return real(self)
    monkeypatch.setattr(threading.Thread, "start", start)
    monkeypatch.setattr(runner, "_close_mission", lambda: (_ for _ in ()).throw(RuntimeError("no thread")))
    n = robot.calls.count("stop")
    r = client.post("/mission/stop")
    assert r.status_code == 200 and r.json()["robot_answered"] is True
    assert robot.calls.count("stop") > n and not runner.end_stop.out


def test_a_stop_gives_the_zones_back_after_its_answer(rig, monkeypatch):  # noqa: F811
    """3.161.B R-a, with the robot server silent for longer than the answer
    waits: with the generation of the Stop, or nothing is sent."""
    over, far = rig["ids"]
    runner = rig["runner"]
    go, asked, real = threading.Event(), threading.Event(), runner.robot.stop
    with TestClient(rig["make"](tick=_slow)) as c:
        assert c.post("/mission/start", json=ZONE_START).status_code == 200
        n = len(rig["sent"])
        monkeypatch.setattr(runner.robot, "stop", lambda: (asked.set(), go.wait(SILENT_S), real())[2])
        assert c.post("/mission/stop").json()["robot_answered"] is False
        assert asked.is_set() and len(rig["sent"]) == n     # after the car's stop, never before
        go.set()
        assert _until(lambda: len(rig["sent"]) > n)
        assert rig["sent"][-1] == (FRAME, [over, far])


@pytest.mark.parametrize("reconfirm_app", [1.0], indirect=True)
def test_a_stop_does_not_wait_out_a_late_checks_claim(reconfirm_app):  # noqa: F811
    """3.53's claim waits for the mission's last act by itself; the check still starts."""
    app, _cloud, runners = reconfirm_app
    with TestClient(app) as client:
        client.post("/mission/start", json={"target_object": "red backpack", "policy": "tiered"})
        _wait_outcome(client)               # its loop is in the sleep after the last tick
        state, last = app.state.brain_state, threading.Event()
        runners[0].finished = last
        t0 = time.monotonic()
        assert client.post("/mission/stop").status_code == 200
        assert time.monotonic() - t0 < 1.5 and state["reconfirm"] is not None
        assert not isinstance(state["reconfirm"], bs.Reconfirmer)       # claimed, no check yet
        last.set()
        assert _until(lambda: isinstance(state["reconfirm"], bs.Reconfirmer))


# ---------- a Stop with no mission ----------

def test_a_stop_with_no_mission_says_whether_the_robot_heard(brain):
    """Fault 2. Red on dev: a 500 after the client's own 10 s."""
    client, app, robot = brain
    r = client.post("/mission/stop")
    assert r.status_code == 200 and r.json()["robot_answered"] is True and r.json()["stopped"] is True
    silent = Silence(robot)
    t0 = time.monotonic()
    r = client.post("/mission/stop")
    assert r.status_code == 503 and time.monotonic() - t0 < 1.0
    assert r.json()["robot_answered"] is False and "Tap Stop again" in r.json()["detail"]
    assert "stopped" not in r.json()
    silent.end()


@pytest.mark.parametrize("status", [401, 500])
def test_a_refusal_with_no_mission_carries_the_robot_servers_words(brain, status):
    client, _app_, robot = brain
    robot.at_stop = RemoteRobot("http://robot", client=httpx.Client(transport=httpx.MockTransport(
        lambda _r: httpx.Response(status, json={"detail": "wrong access code"})))).stop
    r = client.post("/mission/stop")
    assert r.status_code == 503 and "wrong access code" in r.json()["detail"]
    robot.at_stop = None


def test_with_no_thread_a_stop_with_no_mission_is_sent_all_the_same(brain, monkeypatch):
    """The third review: it was not sent at all."""
    client, _app, robot = brain
    _no_thread(monkeypatch, "brain-stop")
    n = robot.calls.count("stop")
    r = client.post("/mission/stop")
    assert (r.status_code, r.json()["robot_answered"]) == (200, True)
    assert robot.calls.count("stop") == n + 1


# ---------- a start while a `/stop` is out ----------

@pytest.mark.parametrize("mission", [True, False])
def test_no_mission_starts_while_a_stop_is_out(brain, monkeypatch, mission):
    client, app, robot = brain
    if mission:
        _running(client, app, robot)
    silent = Silence(robot)
    client.post("/mission/stop")
    monkeypatch.setattr(bs, "STOP_OUT_WAIT_S", 0.3)
    robot.lifted_by, at = "twin-dpad", len(robot.calls)
    r = client.post("/mission/start", json=START)
    assert r.status_code == 503 and "has not answered the last Stop" in r.json()["detail"]
    assert robot.lifted_by == "twin-dpad", "refused before anything is lifted"
    assert app.state.brain_state["building"] is None and not MOVES & set(robot.calls[at:])
    # Once it is answered, a start that waits goes on.
    monkeypatch.setattr(bs, "STOP_OUT_WAIT_S", 10.0)
    t, got = _in_thread(lambda: client.post("/mission/start", json=START))
    time.sleep(0.2)
    assert t.is_alive()
    silent.end()
    t.join(20)
    assert got["r"].status_code == 200, got["r"].text


def test_a_stop_ends_a_start_that_waits_for_the_last_one(brain):
    client, app, robot = brain
    silent = Silence(robot)
    client.post("/mission/stop")
    robot.lifted_by = "twin-dpad"
    t, got = _in_thread(lambda: client.post("/mission/start", json=START))
    assert _until(lambda: app.state.brain_state["building"] is not None)
    client.post("/mission/stop")
    silent.end()
    t.join(20)
    assert got["r"].status_code == 409 and app.state.brain_state["runner"] is None
    assert robot.lifted_by == "twin-dpad" and robot.relatched == [], "refused before anything is lifted"


@pytest.mark.parametrize("mission", [True, False])
def test_a_stop_is_out_before_its_thread_runs(brain, monkeypatch, mission):
    """M117, condition 2: a start that looks at that instant finds it."""
    client, app, robot = brain
    runner = _running(client, app, robot)[0] if mission else None
    name, seen, real = "mission-stop" if mission else "brain-stop", [], threading.Thread.start
    look = _cell(app, "a_stop_is_out")

    def start(self):
        if self.name == name:
            seen.append(look())
        return real(self)
    monkeypatch.setattr(threading.Thread, "start", start)
    client.post("/mission/stop")
    assert seen == [True]
    assert look() is False and (runner is None or runner.end_stop.heard)


def _cell(app, name):
    """A function `create_app` keeps to itself, reached through `launch()`."""
    launch = next(c.cell_contents for r in app.routes if getattr(r, "path", "") == "/mission/start"
                  for c in r.endpoint.__closure__ if getattr(c.cell_contents, "__name__", "") == "launch")
    return next(c.cell_contents for c in launch.__closure__
                if getattr(c.cell_contents, "__name__", "") == name)


def test_a_mission_that_ends_is_out_before_it_reads_as_over(brain):
    client, app, robot = brain
    runner, _d = _running(client, app, robot)
    look, seen = _cell(app, "a_stop_is_out"), []

    class Sent(StopSent):
        def begin(self):
            seen.append(runner.is_running())
            return super().begin()
    runner.end_stop = Sent()
    runner.abort("a test")                  # its own end, with no Stop to begin it first
    assert seen and seen[0] is True and look() is False


def test_a_stop_never_settled_does_not_hold_starts_for_ever(monkeypatch):
    sent = StopSent().begin()
    assert sent.out
    began = time.monotonic()
    monkeypatch.setattr("control.stop_sent.time.monotonic", lambda: began + 41.0)
    assert not sent.out


def test_a_stop_is_settled_once():
    sent = StopSent().begin()
    sent.settle(ValueError("x"))
    sent.settle()
    assert sent.heard is False and not sent.out


# ---------- the put-back of a Stop ----------

class Robot:
    """A robot client whose relatch fails and whose void is answered on the `n`th try."""
    start_id = "start-0001"

    def __init__(self, n=1):
        self.n, self.voids, self.relatches = n, [], []

    def relatch_autonomy(self, by):
        self.relatches.append(by)
        raise httpx.ReadTimeout("lost")

    def void_start(self, start_id):
        self.voids.append(start_id)
        return len(self.voids) >= self.n


def test_a_put_back_with_no_answer_is_held_and_undone(brain, monkeypatch):
    """Fault 1. Red on dev: the relatch is sent once, and the Stop is gone."""
    client, app, robot = brain
    monkeypatch.setattr(shutdown_stop, "VOID_EVERY_S", 0.05)
    fake = Robot(n=10 ** 6)
    robot.start_id, robot.relatch_autonomy, robot.void_start = "start-0001", fake.relatch_autonomy, fake.void_start
    robot.lifted_by = "twin-dpad"
    with monkeypatch.context() as m:
        m.setattr(MissionRunner, "read_dock", lambda self, *_a: (_ for _ in ()).throw(bs.HTTPException(400, "x")))
        assert client.post("/mission/start", json=START).status_code >= 400
    assert fake.relatches == ["twin-dpad"]
    assert _until(lambda: len(fake.voids) >= 3) and set(fake.voids) == {"start-0001"}
    stopping = app.state.stopping
    assert stopping.waiting and stopping._lifted is None
    assert client.post("/mission/start", json=START).status_code == 503      # not beside it
    fake.n = 0
    assert _until(lambda: not stopping.waiting)
    assert client.post("/mission/start", json=START).status_code == 200


def test_a_proxys_404_to_the_relatch_is_no_answer(brain, monkeypatch):
    client, app, robot = brain
    fake = Robot()
    proxied = RemoteRobot("http://robot", client=httpx.Client(transport=httpx.MockTransport(
        lambda _r: httpx.Response(404, text="<html>tunnel</html>"))))
    robot.start_id, robot.void_start = "start-0001", fake.void_start
    robot.relatch_autonomy, robot.lifted_by = proxied.relatch_autonomy, "twin-dpad"
    held = Held(monkeypatch, robot, "record")
    t, got = _start_held(client, held)
    client.post("/mission/stop")
    held.go.set()
    t.join(20)
    assert got["r"].status_code == 409
    assert _until(lambda: fake.voids == ["start-0001"])


def test_a_client_with_no_void_is_as_it_was():
    state = {"robot": object()}
    stopping = ShutdownStop(state)
    stopping._lifted = "twin-dpad"
    assert stopping.hold_put_back("start-0001") is False and not stopping.waiting
    state["robot"] = Robot()
    assert stopping.hold_put_back(None) is False and not stopping.waiting


def test_a_put_back_with_no_thread_blocks_no_start(monkeypatch):
    """The Thermos pass: held with nobody asking, it would refuse every start."""
    stopping = _stopping(Robot())
    monkeypatch.setattr(threading.Thread, "start", lambda self: (_ for _ in ()).throw(RuntimeError("no thread")))
    assert stopping.hold_put_back("start-0001") is False and not stopping.waiting


def test_a_shutdown_with_no_thread_puts_the_stop_back_itself(monkeypatch):
    """The third review: no thread at all. One void, at once, on the hook's own."""
    _no_thread(monkeypatch)
    robot = Robot(n=1)
    answer = _stopping(robot).put_back_beside(5.0)
    assert robot.voids == ["start-0001"] and not robot.relatches and answer() is True
    unheard = Robot(n=2)
    t0 = time.monotonic()
    assert _stopping(unheard).put_back_beside(5.0)() is False
    assert len(unheard.voids) == 1 and time.monotonic() - t0 < 0.4


def test_the_void_with_no_thread_keeps_to_the_hooks_deadline(monkeypatch):
    """Its own limit is all that bounds it: with less than that left, none is sent."""
    _no_thread(monkeypatch)
    robot = Robot()
    assert _stopping(robot).put_back_beside(VOID_TIMEOUT_S - 0.1)() is False and not robot.voids
    nothing = ShutdownStop({"robot": robot})
    assert nothing.put_back_beside(5.0)() is True and not robot.voids       # no Stop was lifted


def test_with_no_thread_the_whole_hook_still_stops_and_puts_back(record_config, monkeypatch):  # noqa: F811
    """`/code-review`: the hook raised at its own `/stop`, before the put-back. A start
    is still being built, and no thread starts."""
    app, robot = _app(record_config)
    fake = Robot(n=1)
    with TestClient(app):
        robot.start_id, robot.void_start = "start-0001", fake.void_start
        app.state.brain_state["building"] = {"stopped": False}
        app.state.stopping._lifted = "twin-dpad"
        n = robot.calls.count("stop")
        _no_thread(monkeypatch)
    assert robot.calls.count("stop") == n + 1 and fake.voids == ["start-0001"]


@pytest.mark.parametrize("paused", [False, True])
def test_with_no_thread_a_running_missions_end_still_stops(brain, monkeypatch, paused):
    """Both reviews: the end starts threads before its `/stop`, and raised out of the hook.
    A paused mission's `/stop` is the end's own alone, so none was sent."""
    client, app, robot = brain
    runner, _d = _running(client, app, robot)
    monkeypatch.setattr(MissionRunner, "paused", property(lambda self: paused), raising=False)
    monkeypatch.setattr(runner, "_navigator", type("Nav", (), {"end": lambda self: None})())
    # Counted by thread: a tick with no thread to be had stops the car too.
    here, by = threading.current_thread(), []
    robot.at_stop = lambda: by.append(threading.current_thread())
    with monkeypatch.context() as m:
        _no_thread(m)
        app.state.stopping.begin("a test")                  # raises nothing
    assert not runner.is_running() and runner.end_stop.heard is True
    assert by.count(here) == (1 if paused else 2)


def test_a_put_back_held_is_the_voids_alone():
    """The third review. Once held, a shutdown puts back nothing by the old name."""
    robot = Robot(n=1)
    stopping = _stopping(robot)
    assert stopping.hold_put_back("start-0001") is True and stopping._lifted is None
    assert _until(lambda: not stopping.waiting)
    assert stopping.put_back_lifted(1.0) is True and not robot.relatches


def test_the_shutdowns_relatch_leaves_time_for_the_void():
    """The third review: a dropped relatch took all the time, and the link was back after 1 s."""
    up, voids = time.monotonic() + 1.0, []

    class Dropped(Robot):
        def relatch_autonomy(self, by):
            time.sleep(10)

        def void_start(self, start_id):
            time.sleep(0.05 if time.monotonic() >= up else 3.0)
            voids.append(start_id)
            return True
    t0 = time.monotonic()
    assert _stopping(Dropped()).put_back_lifted(4.0) is True
    assert voids == ["start-0001"] and time.monotonic() - t0 < 2.5


def _stopping(robot):
    stopping = ShutdownStop({"robot": robot})
    stopping._lifted = "twin-dpad"
    return stopping


def test_the_shutdown_tries_again_until_its_deadline():
    """Red before: one try."""
    robot = Robot(n=3)
    stopping = _stopping(robot)
    assert stopping.put_back_lifted(4.0) is True
    assert robot.relatches == ["twin-dpad"] and len(robot.voids) == 3
    never = Robot(n=10 ** 6)
    t0 = time.monotonic()
    assert _stopping(never).put_back_lifted(1.2) is False
    assert len(never.voids) >= 2 and time.monotonic() - t0 < 2.0


def test_the_shutdown_goes_on_with_a_void_still_unanswered(monkeypatch):
    monkeypatch.setattr(shutdown_stop, "VOID_EVERY_S", 60.0)
    robot = Robot(n=4)
    stopping = ShutdownStop({"robot": robot})

    def resume():
        raise StartUnanswered("start-0001", "lost")
    with pytest.raises(StartUnanswered):
        stopping.lift(resume)
    assert _until(lambda: robot.voids)
    assert stopping.put_back_lifted(4.0) is True and not stopping.waiting
    stopping.over.set()


def test_a_shutdown_with_a_put_back_unanswered_still_waits_for_the_debrief(record_config, monkeypatch):  # noqa: F811
    """`/code-review`: asked again to the deadline, the void took the wait that
    the reports have."""
    app, robot = _app(record_config)
    monkeypatch.setattr(bs, "END_SHUTDOWN_WAIT_S", 3.0)
    fake = Robot(n=10 ** 6)
    late = threading.Event()
    with TestClient(app) as client:
        runner, _d = _running(client, app, robot)
        client.post("/mission/stop")
        assert runner.debrief_done.wait(10)
        runner.debrief_done = late
        robot.start_id, robot.void_start = "start-0001", fake.void_start
        app.state.stopping._voiding = "start-0001"
        waited, real = [], late.wait
        late.wait = lambda t=None: (waited.append(t), real(t))[1]
    assert waited and waited[0] > 1.0, waited
    assert len(fake.voids) >= 2


def test_a_shutdown_right_after_a_stop_waits_for_the_zones(rig, monkeypatch):  # noqa: F811
    """The Thermos pass: the thread that sends them dies with the process."""
    runner = rig["runner"]
    go = threading.Event()
    with TestClient(rig["make"](tick=_slow)) as c:
        assert c.post("/mission/start", json=ZONE_START).status_code == 200
        real = nogo_store.push              # held until the hook waits for it
        monkeypatch.setattr(nogo_store, "push", lambda *a, **k: (go.wait(SILENT_S), real(*a, **k))[1])
        c.post("/mission/stop")
        waited, work = [], runner.stop_work
        wait = work.wait
        work.wait = lambda t=None: (waited.append(t), go.set(), wait(t))[2]
    assert waited and work.is_set() and rig["sent"][-1] == (FRAME, rig["ids"])


def test_until_set_asks_at_least_once():
    done = threading.Event()
    assert asyncio.run(bs._until_set(done, 0.0)) is False
    done.set()
    assert asyncio.run(bs._until_set(done, 0.0)) is True
