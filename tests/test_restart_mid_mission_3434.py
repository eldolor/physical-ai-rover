# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.434.F: a brain shut down while a mission runs stops the robot first, sends
no motion after that, and then finishes the mission's record. In process; the
real two-process runs are evaluations/restart-after-end-3434/run.py's `mid*`.
"""
import json
import os
import re
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

import control.brain_server as bs
from control import shutdown_stop
from control.ports import free_port
from control.mission_runner import CANCELLED, MissionRunner
from control.remote_navigator import RemoteNavigator
from control.remote_robot import MissionHalted, MoveDoor, RemoteRobot
from control.shutdown_stop import ShutdownStop
from control.stream_recorder import MissionRecorder
from robot.interface import StoppedByPerson
from tests.conftest import RecordingRobot, fresh_mock_robot, mock_world_for
from tests.test_mission_record_3373 import _lines, record_config  # noqa: F401
from tests.test_trace_header import loggers_enabled  # noqa: F401 -- autouse: a sweep module's logging.disable()

ROOT = Path(__file__).resolve().parent.parent
START = {"target_object": "red backpack", "max_steps": 100000, "mission_time_limit_s": 600}


def _until(what, timeout=10.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if what():
            return True
        time.sleep(0.005)
    return False


# ---------- a whole brain, its robot in process ----------

class DoorRobot(RecordingRobot):
    """The recording robot with the real one's door in front of its verbs."""

    def __init__(self, delegate):
        super().__init__(delegate)
        self.door = MoveDoor()
        self.at_stop = None         # called as each stop arrives
        self.lifted_by = None       # what resume_autonomy() lifts
        self.relatched = []

    def _through(self, name, *args, **kwargs):
        with self.door.passing(name):
            return getattr(RecordingRobot, name)(self, *args, **kwargs)

    def drive_forward(self, *a, **k):
        return self._through("drive_forward", *a, **k)

    def reverse(self, *a, **k):
        return self._through("reverse", *a, **k)

    def turn_left(self, *a, **k):
        return self._through("turn_left", *a, **k)

    def turn_right(self, *a, **k):
        return self._through("turn_right", *a, **k)

    def stop(self):
        if self.at_stop is not None:
            self.at_stop()
        return super().stop()

    def resume_autonomy(self):
        lifted, self.lifted_by = self.lifted_by, None
        return lifted

    def relatch_autonomy(self, reason):
        self.relatched.append(reason)


MOVES = {"drive_forward", "reverse", "turn_left", "turn_right"}


def _app(config, **kwargs):
    robot = DoorRobot(fresh_mock_robot())
    app = bs.create_app(config_path=config, robot_factory=lambda: robot,
                        world_factory=lambda _r: mock_world_for(robot.delegate), **kwargs)
    return app, robot


def _running(client, app, robot):
    r = client.post("/mission/start", json=START)
    assert r.status_code == 200, r.text
    runner = app.state.brain_state["runner"]
    assert _until(lambda: MOVES & set(robot.calls)), "the mission never moved"
    assert runner.is_running()
    return runner, Path(client.get("/mission/status").json()["record"]["dir"])


def test_a_mission_shut_down_mid_run_ends_and_its_record_is_whole(record_config):  # noqa: F811
    """Red on dev at 8fb3b1b7a: `unfinished: true`, no `end` row."""
    app, robot = _app(record_config)
    with TestClient(app) as client:
        runner, d = _running(client, app, robot)
    meta, trace = json.loads((d / "meta.json").read_text()), _lines(d / "trace.jsonl")
    assert meta["unfinished"] is False and trace[-1]["kind"] == "end"
    st = runner.status()
    assert st["outcome"] == CANCELLED and st["end_via"] == "loop_cancelled"
    # 3.99: no person stopped it.
    assert not [r for r in trace if r["kind"] == "intervention"]


def test_the_stop_comes_before_every_wait_and_no_move_after_it(record_config, monkeypatch):  # noqa: F811
    app, robot = _app(record_config)
    waits, seen = [], []
    real = MissionRecorder.finish_by
    monkeypatch.setattr(MissionRecorder, "finish_by",
                        lambda self, s: (waits.append("record"), real(self, s))[1])
    robot.at_stop = lambda: seen.append((list(waits), len(robot.calls)))
    with TestClient(app) as client:
        runner, _d = _running(client, app, robot)
        for name in ("finished", "debrief_done", "intervention_done"):
            event = getattr(runner, name)
            monkeypatch.setattr(event, "wait", lambda t=None, n=name, w=event.wait:
                                (waits.append(n), w(t))[1])
    assert seen and seen[0][0] == [], seen
    assert {"record", "finished", "debrief_done"} <= set(waits)
    moved = [c for c in robot.calls[seen[-1][1]:] if c in MOVES]
    assert moved == []


# A brain under a real uvicorn, its robot in process; what the robot is told, on stdout.
BRAIN = """
import os, sys, threading, uvicorn
from tests.test_restart_mid_mission_3434 import MOVES, _app, mock_world_for
config, port, limit, held_start = sys.argv[1], int(sys.argv[2]), sys.argv[3], sys.argv[4] == "held"
app, robot = _app(config)
def say(*words): os.write(1, (" ".join(map(str, words)) + "\\n").encode())      # a line whole, from any thread
robot.at_stop = lambda: say("stop", app.state.stopping.began)
robot.relatch_autonomy = lambda by: say("relatched", by)
if held_start:
    robot.lifted_by = "twin-dpad"
    type(mock_world_for(robot.delegate)).get_pose = lambda self: (say("held"), threading.Event().wait())
uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning",
            timeout_graceful_shutdown=int(limit) or None)
"""


@pytest.fixture
def real_brain(record_config, tmp_path):  # noqa: F811
    """start(limit_s, held) -> (process, port, what it has said)."""
    running = []

    def start(limit_s, held=""):
        # A tick paced, so the mission (some 60 steps in this house) outlasts the test.
        config = Path(record_config)
        config.write_text(config.read_text().replace("tick_interval_s: 0.0", "tick_interval_s: 0.25"))
        port, said = free_port(), tmp_path / "said"
        out = open(said, "w")
        dirs = {f"{n}_DIR": str(tmp_path / n.lower())
                for n in ("INTERVENTION", "INVENTORY", "WHAT_I_SAW", "SCHEDULE", "EXPLORE_CHOICE")}
        proc = subprocess.Popen([sys.executable, "-c", BRAIN, record_config, str(port), str(limit_s), held],
                                cwd=ROOT, stdout=out, stderr=subprocess.STDOUT,
                                env={**os.environ, **dirs, "INVENTORY_BUCKET": "", "METRICS_URL": ""})
        running.append((proc, out))

        def up():
            assert proc.poll() is None, said.read_text()
            try:
                return httpx.get(f"http://127.0.0.1:{port}/health", timeout=2).status_code == 200
            except httpx.HTTPError:
                return False
        assert _until(up, 60), said.read_text()
        return proc, port, lambda: said.read_text().splitlines()
    yield start
    for proc, out in running:
        proc.kill()
        proc.wait(10)
        out.close()


def test_a_real_sigterm_stops_the_robot_while_a_request_is_still_open(real_brain, tmp_path):
    """The wiring itself: with a request half sent and no limit on the wait,
    uvicorn runs no hook, so only the handler `install()` chained can stop the
    robot."""
    proc, port, said = real_brain(0)
    r = httpx.post(f"http://127.0.0.1:{port}/mission/start", json=START, timeout=30)
    assert r.status_code == 200, r.text
    record = httpx.get(f"http://127.0.0.1:{port}/mission/status", timeout=30).json()["record"]["dir"]
    trace = Path(record) / "trace.jsonl"
    assert _until(lambda: trace.exists() and any(x["kind"] == "step" for x in _lines(trace)), 30)
    with socket.create_connection(("127.0.0.1", port)) as half:
        half.sendall(b"POST /mission/start HTTP/1.1\r\nHost: x\r\nContent-Length: 9\r\n\r\n{")
        time.sleep(0.2)                     # read by the server before the signal
        assert httpx.get(f"http://127.0.0.1:{port}/mission/status", timeout=30).json()["running"]
        proc.send_signal(signal.SIGTERM)
        assert _until(lambda: "stop True" in said(), 10), said()
        assert proc.poll() is None          # the request is still open: no hook has run
    assert proc.wait(20) == -signal.SIGTERM
    assert _lines(trace)[-1]["kind"] == "end"


def test_a_start_uvicorn_cancels_has_its_persons_stop_put_back_by_the_hook(real_brain):
    """A start past `/autonomy/resume`, held; uvicorn cancels it at its limit,
    so its own `put_back()` never runs."""
    proc, port, said = real_brain(1, "held")

    def start():
        try:
            httpx.post(f"http://127.0.0.1:{port}/mission/start", json=START, timeout=30)
        except httpx.HTTPError:
            pass                            # cut by the shutdown
    t = threading.Thread(target=start)
    t.start()
    assert _until(lambda: "held" in said(), 30), said()
    proc.send_signal(signal.SIGTERM)
    assert proc.wait(20) == -signal.SIGTERM
    t.join(20)
    assert said().count("relatched twin-dpad") == 1, said()


def test_a_held_stop_holds_no_wait_and_no_thread_outlives_the_brain(record_config, monkeypatch,  # noqa: F811
                                                                    caplog):
    """The robot server hung: every `/stop` held. The hooks still end at their
    deadline, every thread this started is a daemon, and none of them sends a
    `/stop` once the hooks are done."""
    monkeypatch.setattr(bs, "END_SHUTDOWN_WAIT_S", 1.5)
    app, robot = _app(record_config)
    free, asked = threading.Event(), []

    def held():
        asked.append(time.monotonic())
        free.wait(30)
    try:
        with TestClient(app) as client:
            _running(client, app, robot)
            passing = robot.door.passing("a move whose answer never comes")
            passing.__enter__()                 # so the repeats run too
            robot.at_stop = held
            t0 = time.monotonic()
        assert time.monotonic() - t0 < 4.0
        assert "a /stop or a move still unanswered" in caplog.text      # and it was waited for
        stopping, n = app.state.stopping, len(asked)
        assert n >= 2 and stopping.over.is_set()
        assert {t.name for t in stopping._threads} == {"shutdown-stop", "shutdown-end",
                                                       "shutdown-repeat", "shutdown-put-back"}
        assert all(t.daemon for t in stopping._threads)
    finally:
        free.set()
    assert _until(lambda: not any(t.is_alive() for t in stopping._threads))
    assert len(asked) == n


def test_no_new_thread_is_one_the_interpreter_waits_for():
    """Every thread the module starts, the waiter included."""
    src = Path(shutdown_stop.__file__).read_text()
    assert src.count("threading.Thread(") == src.count("daemon=True") == 2


def test_a_goal_not_seen_canceled_is_waited_for_and_named(record_config, monkeypatch, caplog):  # noqa: F811
    monkeypatch.setattr(bs, "END_SHUTDOWN_WAIT_S", 4.0)
    waited = []

    class Never(threading.Event):
        def wait(self, timeout=None):
            waited.append(timeout)
            return super().wait(timeout)
    monkeypatch.setattr(MissionRunner, "goal_done", property(lambda self, e=Never(): e))
    app, robot = _app(record_config)
    with TestClient(app) as client:
        _running(client, app, robot)
    assert waited and "the mission's nav2 goal (its lease ends it)" in caplog.text


@pytest.mark.parametrize("stopping", [False, True])
def test_no_late_confirmation_begins_once_the_brain_is_stopping(tmp_path, monkeypatch, stopping):
    """3.53's, which would ask the paid cloud: begun by a mission's own end."""
    config, asked = tmp_path / "robot.yaml", []
    config.write_text("brain:\n  tick_interval_s: 0.0\n  vision_url: http://127.0.0.1:9\n"
                      "  reconfirm_window_s: 60\n  reconfirm_probe_s: 5\n"
                      f"  mission_record_dir: {tmp_path / 'missions'}\n")

    class Asks:
        def __init__(self, runner, *_a, **_k):
            asked.append(runner)

        def start(self):
            return self

        def cancel(self, _reason):
            pass
    monkeypatch.setattr(bs, "Reconfirmer", Asks)
    monkeypatch.setattr(MissionRunner, "late_confirmation_pending", lambda self: True)
    app, robot = _app(str(config))
    with TestClient(app) as client:
        client.post("/mission/start", json={**START, **({} if stopping else {"max_steps": 1})})
        task = app.state.brain_state["task"]
        if stopping:
            app.state.stopping.begin("a test")
        assert _until(task.done, 20)
    assert len(asked) == (0 if stopping else 1)


def test_an_idle_brain_sends_no_stop_and_refuses_a_start(record_config):  # noqa: F811
    app, robot = _app(record_config)
    with TestClient(app) as client:
        client.post("/mission/start", json={**START, "max_steps": 1})
        runner = app.state.brain_state["runner"]
        assert runner.finished.wait(20)
        stops = robot.calls.count("stop")
        app.state.stopping.begin("a test")
        r = client.post("/mission/start", json=START)
        assert r.status_code == 503 and "shutting down" in r.json()["detail"]
        assert app.state.brain_state["runner"] is runner
    assert robot.calls.count("stop") == stops


def test_a_back_off_refused_at_the_door_fails_no_mission():
    """The one verb the tick sends outside its own `except MissionHalted`."""
    robot = DoorRobot(fresh_mock_robot())
    runner = MissionRunner(robot, "red backpack")
    runner.start()
    robot.door.shut()
    runner._back_off()
    assert runner.is_running() and "reverse" not in robot.calls
    runner.loop_cancelled = True
    runner.stop("the brain is shutting down")
    assert runner.status()["outcome"] == CANCELLED


def test_an_app_started_again_in_process_runs_a_mission_again(record_config):  # noqa: F811
    app, robot = _app(record_config)
    for _ in range(2):
        robot.calls.clear()
        with TestClient(app) as client:
            _running(client, app, robot)
        assert app.state.stopping.began


def test_a_start_in_flight_is_refused_and_the_persons_stop_put_back(record_config):  # noqa: F811
    """The runner built as the signal lands: it never starts, nothing moves."""
    began, go = threading.Event(), threading.Event()

    def slow(robot, _req):
        began.set()
        go.wait(20)
        return MissionRunner(robot, "red backpack")
    app, robot = _app(record_config, runner_factory=slow)
    robot.lifted_by = "person_stop"
    got = {}
    with TestClient(app) as client:
        t = threading.Thread(target=lambda: got.update(r=client.post("/mission/start", json=START)))
        t.start()
        assert began.wait(20)
        app.state.stopping.begin("a test")
        assert _until(lambda: "stop" in robot.calls)       # a start may have moved nothing: one all the same
        go.set()
        t.join(20)
    assert got["r"].status_code == 503, got["r"].text
    assert robot.relatched == ["person_stop"]
    assert not MOVES & set(robot.calls)


@pytest.mark.parametrize("opens", [True, False])
def test_a_start_refused_as_its_record_opens_keeps_the_record_before_it(record_config, monkeypatch,  # noqa: F811
                                                                        opens):
    """Thermos: the mission just ended still writes its record, and the hook
    waits only for the one the brain's state holds."""
    app, robot = _app(record_config)
    with TestClient(app) as client:
        client.post("/mission/start", json={**START, "max_steps": 1})
        assert app.state.brain_state["runner"].finished.wait(20)
        before = app.state.brain_state["mission_recorder"]
        real = MissionRecorder.open

        def at_the_open(self):
            app.state.stopping.begin("a test")
            if not opens:
                raise OSError("the disk is full")
            return real(self)
        monkeypatch.setattr(MissionRecorder, "open", at_the_open)
        assert client.post("/mission/start", json=START).status_code == 503
        assert app.state.brain_state["mission_recorder"] is before


@pytest.mark.parametrize("held_at", ["pose", "record"])
def test_a_start_past_its_build_slot_is_refused_too(record_config, monkeypatch, held_at):  # noqa: F811
    """M81: awaits sit between the build and the runner's being in (the pose,
    the zones, the record). A start held in one of them as the signal lands
    never runs."""
    here, go, got = threading.Event(), threading.Event(), {}
    app, robot = _app(record_config)

    def hold(real):
        def held(*args, **kwargs):
            here.set()
            go.wait(20)
            return real(*args, **kwargs)
        return held
    started, opened = [], []
    monkeypatch.setattr(MissionRunner, "start", lambda self: started.append(self))
    real_open = MissionRecorder.open
    monkeypatch.setattr(MissionRecorder, "open", lambda self: (opened.append(self), real_open(self))[1])
    with TestClient(app) as client:
        if held_at == "record":
            monkeypatch.setattr(MissionRecorder, "open", hold(MissionRecorder.open))
        else:
            world = type(mock_world_for(robot.delegate))
            monkeypatch.setattr(world, "get_pose", hold(world.get_pose))
        t = threading.Thread(target=lambda: got.update(r=client.post("/mission/start", json=START)))
        t.start()
        state = app.state.brain_state
        assert here.wait(20)
        assert state["building"] is not None and state["runner"] is None     # its slot held (3.443)
        app.state.stopping.begin("a test")
        go.set()
        t.join(20)
    assert got["r"].status_code == 503 and started == []
    assert len(opened) == (held_at == "record")         # refused at the pose: no record is begun
    assert robot.calls.count("stop") >= 1 and not MOVES & set(robot.calls)


def test_a_runner_that_starts_as_the_signal_lands_is_ended(record_config, monkeypatch):  # noqa: F811
    """Thermos: past the last check, before the runner is in the brain's state.
    Ended by its own start: with no limit on open connections, the hook that
    would end it may never run."""
    app, robot = _app(record_config)
    real = MissionRunner.start

    def start(self):
        app.state.stopping.begin("a test")
        return real(self)
    monkeypatch.setattr(MissionRunner, "start", start)
    with TestClient(app) as client:
        client.post("/mission/start", json=START)
        runner = app.state.brain_state["runner"]
        assert runner.finished.wait(10)                 # the app still serves: no hook ran
        assert not app.state.stopping.over.is_set()
    assert runner.status()["outcome"] == CANCELLED and not MOVES & set(robot.calls)


# ---------- the robot server's own stop, and a person's (M80) ----------

def _stopped_mission(tmp_path, robot_over_asgi, *drivers):
    """A mission over the real robot server, `/stop`ped by each driver in
    turn, the brain's next verb after each: its intervention line."""
    from brain.intervention_log import InterventionLog
    runner = MissionRunner(robot_over_asgi, "red backpack", max_steps=100000,
                           world=mock_world_for(fresh_mock_robot()))
    runner.intervention_log = InterventionLog(tmp_path / "ends.jsonl")
    noted = []
    runner._note_intervention = noted.append
    robot_over_asgi.resume_autonomy()
    runner.start()
    assert runner.tick()
    for driver in drivers:
        robot_over_asgi._client.post("/stop", headers={"x-driver": driver}).raise_for_status()
        for _ in range(5):
            if not runner.tick():
                break
    assert runner.finished.wait(10) and runner.intervention_done.wait(10)
    lines = [json.loads(ln) for p in tmp_path.rglob("*.jsonl") for ln in p.read_text().splitlines()]
    return runner.status(), lines, noted


def test_the_robot_servers_own_stop_is_no_persons(tmp_path, robot_over_asgi):
    """Red on dev: one intervention, "stopped by a person"."""
    from robot import server
    from control.mission_runner import SERVER_SHUTDOWN
    assert SERVER_SHUTDOWN == server.DRIVER_SHUTDOWN
    st, lines, noted = _stopped_mission(tmp_path, robot_over_asgi, server.DRIVER_SHUTDOWN)
    assert (st["outcome"], st["end_via"]) == (CANCELLED, "robot_stop")
    assert SERVER_SHUTDOWN in st["end_reason"] and "by a person" not in st["end_reason"]
    assert [ln["intervention"] for ln in lines] == [None]
    assert noted == []                  # the mission record's rows


@pytest.mark.parametrize("who, kinds", [("server-shutdown", []), ("twin-dpad", ["stop"])])
def test_the_same_on_the_way_home_and_for_a_refused_goal(who, kinds):
    """Both refusals carry the robot server's one wording, a verb's and a goal's."""
    from control.mission_runner import _GatedNavigator
    detail = f"{who} pressed Stop -- autonomy stays stopped until a new mission starts, so brain was refused"

    class Nav:
        def set_goal(self, x, y):
            return {"accepted": False, "reason": "person_stop", "detail": detail}
    with pytest.raises(StoppedByPerson) as refused:
        _GatedNavigator(Nav(), lambda: True).set_goal(1.0, 2.0)
    runner = MissionRunner(DoorRobot(fresh_mock_robot()), "red backpack")
    noted = []
    runner._note_intervention = noted.append
    runner.start()
    (state, _why), interrupt = runner._refusal(refused.value)
    assert state == "cancelled"
    runner._end("exhausted", "a mission's own end", interrupt=interrupt)
    assert [n["kind"] for n in noted] == kinds


def _going_home(robot):
    """A mission over the real robot server on its way home, its next step a verb."""
    robot.resume_autonomy()
    runner = MissionRunner(robot, "red backpack", max_steps=100000, world=mock_world_for(fresh_mock_robot()))
    runner.start()
    assert runner.tick()

    class Trip:
        log = []

        def summary(self):
            return {}

        def step(self):
            robot.look_center()
    with runner._lock:
        runner._pending_end = ("exhausted", "a mission's own end", {})
        runner._return_trip, runner._return = Trip(), {"state": "returning"}
    return runner


@pytest.mark.parametrize("driver, ends, reason", [
    ("twin-dpad", "search", "stop: twin-dpad pressed Stop on the search"),
    ("twin-dpad", "", "stop: twin-dpad pressed Stop --"),
    ("server-shutdown", "", "stop: server-shutdown pressed Stop --")])
def test_a_refusal_that_ends_the_trip_home_names_who_stopped_it(robot_over_asgi, driver, ends, reason):
    """3.399.X: the trip's other end, past `_finish()`. It sets no `via`: the
    refusal's words, which the page reads, say who. A later stop changes nothing."""
    runner = _going_home(robot_over_asgi)
    robot_over_asgi._client.post("/stop", headers={"x-driver": driver, "x-stop-ends": ends}).raise_for_status()
    assert not runner.tick()
    runner.stop("mission loop cancelled")
    ret = runner.status()["return"]
    assert ret["state"] == "cancelled" and ret["reason"].startswith(reason) and "via" not in ret


@pytest.mark.parametrize("shutdown, via", [(True, "loop_cancelled"), (False, "brain_stop")])
def test_the_brains_own_stop_refuses_no_step_of_the_trip_home(robot_over_asgi, shutdown, via):
    """3.399.X: a `/stop` the brain sends latches nothing, so the trip's step
    after it is not refused and `_finish()` alone ends the trip."""
    runner = _going_home(robot_over_asgi)
    robot_over_asgi.stop()
    assert runner.tick()
    runner.loop_cancelled = shutdown
    runner.stop("mission loop cancelled")
    assert not runner.tick()
    ret = runner.status()["return"]
    assert (ret["state"], ret["reason"], ret["via"]) == ("cancelled", "stop", via)


def test_a_persons_stop_the_brain_heard_before_the_servers_is_an_intervention(tmp_path, robot_over_asgi):
    """Heard: a brain command met that latch before the server's stop wrote
    over it. One it had not met reads as the server's (the known limit)."""
    st, lines, _noted = _stopped_mission(tmp_path, robot_over_asgi, "twin-dpad", "server-shutdown")
    assert (st["outcome"], st["end_via"]) == (CANCELLED, "robot_stop")
    assert [ln["intervention"]["kind"] for ln in lines] == ["stop"]


# ---------- the parts, each at one exact line ----------

class Runner:
    def __init__(self, robot, running=True, paused=False):
        self.robot, self.running, self.paused = robot, running, paused
        self.finished, self.loop_cancelled, self.operator_stopped = threading.Event(), False, False
        self.reasons = []

    def is_running(self):
        return self.running

    def stop(self, reason):
        self.reasons.append(reason)
        if self.running:
            self.running = False
            self.robot.stop()
            self.finished.set()


class Robot:
    def __init__(self):
        self.door, self.stops, self.health = MoveDoor(), [], lambda: {"authority_holder": None}

    def stop(self):
        self.stops.append(time.monotonic())

    def get_health(self):
        return self.health()


def _stopping(robot, runner=None, **state):
    return ShutdownStop({"robot": robot, "runner": runner, "building": None, **state})


def test_a_mission_that_ended_just_before_with_its_stop_held_gets_the_direct_one():
    """`is_running()` is already false, so `runner.stop()` sends nothing."""
    robot = Robot()
    s = _stopping(robot, Runner(robot, running=False))
    s.begin("a test")
    assert s.settle(5) and len(robot.stops) == 1


def test_no_mission_no_stop():
    robot, done = Robot(), Runner(None, running=False)
    done.finished.set()
    for runner in (None, done):
        s = _stopping(robot, runner)
        s.begin("a test")
        assert s.settle(5) and robot.stops == [] and s._threads == []


def test_a_mission_paused_under_a_persons_hand_gets_exactly_one_stop():
    robot = Robot()
    runner = Runner(robot, paused=True)
    s = _stopping(robot, runner)
    with robot.door.passing("a look"):
        s.begin("a test")
        assert runner.finished.wait(5)
        time.sleep(3 * shutdown_stop.REPEAT_S)
    assert s.settle(5) and len(robot.stops) == 1


def test_a_running_mission_is_canceled_by_no_person():
    robot = Robot()
    runner, person = Runner(robot), Runner(robot)
    _stopping(robot, runner).begin("a test")
    person.operator_stopped = True
    _stopping(robot, person).begin("a test")
    assert runner.loop_cancelled is True and person.loop_cancelled is False


def _repeats(health, hold_s=0.6):
    """How many `/stop`s follow the first while one move is unanswered."""
    robot = Robot()
    robot.health = health
    runner = Runner(robot, running=False)
    s = _stopping(robot, runner)
    with robot.door.passing("drive_forward"):
        s.begin("a test")
        time.sleep(hold_s)
        during = len(robot.stops) - 1
    assert s.settle(5)
    return during, len(robot.stops) - 1 - during


def _raises():
    raise RuntimeError("no answer")


def test_the_stop_is_repeated_until_the_move_is_answered_and_once_after(monkeypatch):
    monkeypatch.setattr(shutdown_stop, "HOLDER_READ_S", 0.1)
    for health in (lambda: {"authority_holder": "brain"}, _raises, lambda: time.sleep(30)):
        during, after = _repeats(health)
        assert during >= 1 and after >= 1, health


def test_no_stop_is_repeated_once_a_person_drives():
    for who in ("twin-dpad", "someone-unnamed"):
        assert _repeats(lambda: {"authority_holder": who}) == (0, 0)


def test_no_stop_is_repeated_once_the_hooks_are_done(monkeypatch):
    robot = Robot()
    s = _stopping(robot, Runner(robot, running=False))
    with robot.door.passing("drive_forward"):
        s.begin("a test")
        assert _until(lambda: len(robot.stops) >= 2)
        s.over.set()
        assert s.settle(5)
        n = len(robot.stops)
        time.sleep(3 * shutdown_stop.REPEAT_S)
    assert len(robot.stops) == n
    # Nor by a repeat that was reading who drives as they ended.
    reading, go = threading.Event(), threading.Event()
    monkeypatch.setattr(shutdown_stop, "HOLDER_READ_S", 10.0)
    robot = Robot()
    robot.health = lambda: (reading.set(), go.wait(10), {"authority_holder": None})[-1]
    s = _stopping(robot, Runner(robot, running=False))
    with robot.door.passing("drive_forward"):
        s.begin("a test")
        assert reading.wait(5) and _until(lambda: len(robot.stops) == 1)
        s.over.set()
        go.set()
        assert s.settle(5)
    assert len(robot.stops) == 1
    n = 1
    # A thread that only gets to run then sends none either.
    runner = Runner(robot)
    s._stop_once(robot)
    s._end(runner)
    assert len(robot.stops) == n and runner.reasons == []


# ---------- the door ----------

def _wire(handler):
    client = httpx.Client(base_url="http://robot.test", transport=httpx.MockTransport(handler))
    return RemoteRobot("http://robot.test", client=client), client


def test_no_move_or_goal_leaves_once_the_door_is_shut_and_a_stop_does():
    sent = []

    def handler(request):
        sent.append((request.url.path, request.content))
        return httpx.Response(200, json={"executed": True, "accepted": True})
    robot, client = _wire(handler)
    nav = RemoteNavigator("http://robot.test", client=client, heartbeat_s=None, door=robot.door)
    robot.drive_forward()
    assert nav.set_goal(1.0, 2.0)["accepted"] and len(sent) == 2
    assert robot.door.shut() == 0
    for verb in (robot.drive_forward, robot.reverse, robot.turn_left, robot.turn_right,
                 robot.look_left, robot.look_right, robot.look_center):
        with pytest.raises(MissionHalted):
            verb()
    assert nav.set_goal(1.0, 2.0) == {"accepted": False, "reason": "mission_ended"}
    assert len(sent) == 2
    robot.stop()
    assert len(sent) == 3 and b"stop" in sent[-1][1] + sent[-1][0].encode()


def test_the_door_counts_a_move_already_on_the_wire():
    here, go = threading.Event(), threading.Event()

    def handler(request):
        here.set()
        go.wait(10)
        return httpx.Response(200, json={"executed": True})
    robot, _client = _wire(handler)
    t = threading.Thread(target=robot.drive_forward, daemon=True)
    t.start()
    assert here.wait(5)
    assert robot.door.shut() == 1 and not robot.door.wait_quiet(0.05)
    go.set()
    assert robot.door.wait_quiet(5)
    t.join(5)


def test_a_brains_navigators_share_its_robots_door():
    robot, _client = _wire(lambda r: httpx.Response(200, json={}))
    config = {"robot_url": "http://robot.test", "request_timeout_s": 1.0}
    assert bs._new_navigator(config, robot, None)._door is robot.door


def test_a_goal_on_the_wire_at_the_end_is_canceled_after_its_answer():
    """The hook waits for `goal_done`, which turns only then."""
    from control.mission_runner import _GatedNavigator
    here, go, calls = threading.Event(), threading.Event(), []

    class Nav:
        def set_goal(self, x, y):
            here.set()
            go.wait(10)
            calls.append("answered")
            return {"accepted": True, "goal_id": "g1"}

        def get_goal(self):
            return {"goal": {"state": "active", "x_m": 1.0, "y_m": 2.0}}

        def cancel_goal(self):
            calls.append("canceled")
            return {"cancelled": True}

        def close(self):
            calls.append("closed")
    running = [True]
    nav = _GatedNavigator(Nav(), lambda: running[0])
    t = threading.Thread(target=nav.set_goal, args=(1.0, 2.0), daemon=True)
    t.start()
    assert here.wait(5)
    running[0] = False
    nav.end()
    assert not nav.done.is_set()
    go.set()
    assert nav.done.wait(5)
    t.join(5)
    assert calls[0] == "answered" and "canceled" in calls[1:]


# ---------- the signal ----------

def test_the_handler_is_chained_and_put_back():
    robot, uvicorns = Robot(), []

    def handle_exit(signum, frame):
        uvicorns.append(signum)
    before = signal.getsignal(signal.SIGTERM)
    signal.signal(signal.SIGTERM, handle_exit)
    try:
        s = _stopping(robot, Runner(robot))
        s.install()
        os.kill(os.getpid(), signal.SIGTERM)
        assert _until(lambda: robot.stops), "no /stop at the signal"
        assert uvicorns == [signal.SIGTERM] and s.began
        s.uninstall()
        assert signal.getsignal(signal.SIGTERM) is handle_exit
    finally:
        signal.signal(signal.SIGTERM, before)


def test_the_waits_fit_every_launchers_limit():
    """0.2 s of uvicorn's own, the connections' limit and the hooks, under
    what run.sh, picar-stack.service and restart.sh each give the brain."""
    run_sh = (ROOT / "service/tunnel/run.sh").read_text()
    limit = re.search(r"control\.brain_server:app[^&]*--timeout-graceful-shutdown (\d+)", run_sh)
    total = 0.2 + int(limit.group(1)) + bs.END_SHUTDOWN_WAIT_S
    tries, nap = re.search(r"seq 1 (\d+)\).*?sleep ([\d.]+)", run_sh, re.S).groups()
    given = int(tries) * float(nap)
    assert total <= 7.5 < given
    unit = next(ROOT.rglob("picar-stack.service")).read_text()
    assert "KillMode=mixed" in unit
    assert int(re.search(r"TimeoutStopSec=(\d+)", unit).group(1)) >= given + 2.0
    # restart.sh kills only what still listens; uvicorn closes that first.
    assert re.search(r"kill -9", (ROOT / "service/tunnel/restart.sh").read_text())


# ---------- the recorded runs ----------

def test_the_recorded_runs_meet_the_bars():
    """`before-mid.json` on dev's code, `after-mid.json` on this one (the
    simulator, a cloud container); judged by the harness's own `bars.py`."""
    import importlib.util
    here = ROOT / "evaluations/restart-after-end-3434"
    spec = importlib.util.spec_from_file_location("bars_3434", here / "bars.py")
    bars = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bars)
    before, after = (json.loads((here / f"{n}-mid.json").read_text()) for n in ("before", "after"))
    assert bars.judge(after, before) == []
    # The judge itself: one word changed in a good row is a miss.
    row = {r["kind"]: r for r in after if not r.get("replaced")}
    assert row["mid-hung"]["saw"] == "missing" and bars.misses(row["mid-hung"]) == []
    for kind, wrong in (("mid", {"record_interventions": 1}), ("mid-hung", {"gave_up": ["the debrief"]}),
                        ("mid-slow", {"saw": "cut"}), ("mid-dead", {"walk": "cut"}),
                        ("mid-write", {"outcome": "failed"})):
        assert len(bars.misses({**row[kind], **wrong})) == 1, (kind, wrong)
    # What the change is for: a request held open. On dev the brain drove on.
    held = [r for r in before if r["kind"] in ("mid-conn", "mid-conn-nolimit")]
    assert len(held) == 15 and min(r["last_motion_s"] for r in held) > 12
    assert max(r["wheels_zero_s"] for r in after if r["kind"] in ("mid-conn", "mid-conn-nolimit")) <= 0.35
    assert [r["via"] for r in after if r["kind"] == "mid-both"].count("robot_stop") == 1    # M80's fix, for real
    old = json.loads((here / "after-f.json").read_text())       # 3.434.B's cells, bar 8
    grid = [r for r in old if r["kind"] == "grid"]
    assert len(grid) == 60 and len(old) == 80 and max(r["exit_s"] for r in old) <= 7.5
    assert all(r[f] == "whole" for r in grid for f in ("meta", "walk", "trace", "map", "saw"))
