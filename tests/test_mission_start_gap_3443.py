# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.443 (M81): a mission start holds its build slot until its runner is in.
Between the build and `state["runner"] = runner` the start awaits the pose, the
no-go zones and the record. The real two-process runs are
evaluations/mission-start-gap-3443/run.py's.
"""
import importlib.util
import json
import linecache
import sys
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import control.brain_server as bs
from control.mission_runner import MissionRunner
from control.shutdown_stop import ShutdownStop
from control.stream_recorder import MissionRecorder
from tests.test_mission_record_3373 import record_config  # noqa: F401
from tests.test_restart_mid_mission_3434 import MOVES, ROOT, START, Robot, _app, _until, mock_world_for
from tests.test_trace_header import loggers_enabled  # noqa: F401 -- autouse: a sweep module's logging.disable()

AWAITS = ("pose", "zones", "record")
HELD_S = 20


class Held:
    """The first start through one of the gap's awaits, held there; `fail` raises after it."""

    def __init__(self, monkeypatch, robot, at):
        self.here, self.go, self.at = threading.Event(), threading.Event(), at
        world = type(mock_world_for(robot.delegate))
        if at == "zones":                   # sent only when the pose names a saved map
            real = world.get_pose
            monkeypatch.setattr(world, "get_pose",
                                lambda s: {**real(s), "usable": True, "frame_id": "a-saved-map"})
            monkeypatch.setattr(robot, "base_url", "http://127.0.0.1:9", raising=False)
        owner, name = {"pose": (world, "get_pose"), "zones": (bs.nogo_store_mod, "push"),
                       "record": (MissionRecorder, "open")}[at]
        real_call = getattr(owner, name)

        def held(*args, **kwargs):
            # The keeper reads the pose and sends zones on a thread of its own, and
            # the scheduler reads the pose, not through `_pose_and_frame()`.
            starts = at != "pose" or sys._getframe(1).f_code.co_name == "_pose_and_frame"
            if starts and threading.current_thread().name != "nogo-keeper" and not self.here.is_set():
                self.here.set()
                self.go.wait(HELD_S)
            return real_call(*args, **kwargs)
        monkeypatch.setattr(owner, name, held)


def _start_held(client, held):
    """A start in a thread of its own, now held: (thread, its answer to come)."""
    got = {}
    t = threading.Thread(target=lambda: got.update(r=client.post("/mission/start", json=START)))
    t.start()
    assert held.here.wait(HELD_S), "the start never got there"
    return t, got


def _launch(app):
    """`launch()` itself: a schedule's start has no route."""
    return next(c.cell_contents for r in app.routes if getattr(r, "path", "") == "/mission/start"
                for c in r.endpoint.__closure__ if getattr(c.cell_contents, "__name__", "") == "launch")


@pytest.mark.parametrize("at", AWAITS)
def test_a_second_start_in_the_gap_gets_the_409(record_config, monkeypatch, at):  # noqa: F811
    app, robot = _app(record_config)
    started, real = [], MissionRunner.start
    monkeypatch.setattr(MissionRunner, "start", lambda self: (started.append(self), real(self))[1])
    with TestClient(app) as client:
        held = Held(monkeypatch, robot, at)
        t, got = _start_held(client, held)
        second = client.post("/mission/start", json=START)
        held.go.set()
        t.join(HELD_S)
        assert (got["r"].status_code, second.status_code) == (200, 409), second.text
        assert second.json()["detail"] == "A mission is already running."
        assert started == [app.state.brain_state["runner"]]
        client.post("/mission/stop")


@pytest.mark.parametrize("at", AWAITS)
def test_a_stop_in_the_gap_refuses_the_mission_and_frees_the_slot(record_config, monkeypatch, at):  # noqa: F811
    app, robot = _app(record_config)
    robot.lifted_by = "twin-dpad"
    discarded, real = [], MissionRunner.discard
    monkeypatch.setattr(MissionRunner, "discard", lambda self: (discarded.append(self), real(self))[1])
    with TestClient(app) as client:
        held = Held(monkeypatch, robot, at)
        t, got = _start_held(client, held)
        assert client.post("/mission/stop").status_code == 200
        held.go.set()
        t.join(HELD_S)
        assert got["r"].status_code == 409, got["r"].text
        assert got["r"].json()["detail"] == "Stopped while the mission was being set up."
        state = app.state.brain_state
        assert state["runner"] is None and state["building"] is None and state["nogo_starting"] == 0
        assert not MOVES & set(robot.calls)
        assert len(discarded) == 1
        assert robot.relatched == ["twin-dpad"]     # 3.76 K2: no mission began, so the Stop stands
        assert client.post("/mission/start", json=START).status_code == 200
        assert _until(lambda: MOVES & set(robot.calls))
        client.post("/mission/stop")


@pytest.mark.parametrize("at", AWAITS)
def test_a_stop_is_answered_while_the_start_it_ends_still_hangs(record_config, monkeypatch, at):  # noqa: F811
    """M85: a hung start holds the slot, never the Stop. Let go only once the
    Stop is answered, or 5 s have passed."""
    app, robot = _app(record_config)
    with TestClient(app) as client:
        held = Held(monkeypatch, robot, at)
        t, got = _start_held(client, held)
        stop = {}
        s = threading.Thread(target=lambda: stop.update(r=client.post("/mission/stop")))
        s.start()
        s.join(5)
        answered, waiting = "r" in stop, t.is_alive() and not held.go.is_set()
        stops = robot.calls.count("stop")
        held.go.set()
        t.join(HELD_S)
        s.join(HELD_S)
    assert answered and waiting and stops >= 1
    assert stop["r"].status_code == 200 and got["r"].status_code == 409


def test_a_stop_in_the_gap_leaves_the_last_missions_record_in_place(record_config, monkeypatch):  # noqa: F811
    """The one the shutdown hook waits for and the status shows; the refused
    start's own is closed as failed."""
    app, robot = _app(record_config)
    with TestClient(app) as client:
        client.post("/mission/start", json={**START, "max_steps": 1})
        state = app.state.brain_state
        last, before = state["runner"], state["mission_recorder"]
        assert last.finished.wait(HELD_S)
        missions = Path(client.get("/mission/status").json()["record"]["dir"]).parent
        earlier = set(missions.iterdir()) - {missions / before.walk}
        held = Held(monkeypatch, robot, "record")
        t, got = _start_held(client, held)
        client.post("/mission/stop")
        held.go.set()
        t.join(HELD_S)
        assert got["r"].status_code == 409, got["r"].text
        assert state["runner"] is last and state["mission_recorder"] is before
        assert client.get("/mission/status").json()["record"]["walk"] == before.walk
    metas = [json.loads((d / "meta.json").read_text()) for d in set(missions.iterdir()) - earlier]
    assert sorted(m.get("start_failed") is not None for m in metas) == [False, True]
    assert not any(m["unfinished"] for m in metas)


@pytest.mark.parametrize("where", ["dock", "start"])
def test_a_start_that_fails_in_the_gap_frees_the_slot(record_config, monkeypatch, where):  # noqa: F811
    app, robot = _app(record_config)
    robot.lifted_by = "twin-dpad"
    discarded, real = [], MissionRunner.discard
    monkeypatch.setattr(MissionRunner, "discard", lambda self: (discarded.append(self), real(self))[1])
    name = {"dock": "read_dock", "start": "start"}[where]

    def fails(self, *_a, **_k):
        raise RuntimeError("a fault in the gap")
    with TestClient(app, raise_server_exceptions=False) as client:
        with monkeypatch.context() as m:
            m.setattr(MissionRunner, name, fails)
            assert client.post("/mission/start", json=START).status_code == 500
        state = app.state.brain_state
        assert state["building"] is None and state["nogo_starting"] == 0 and state["runner"] is None
        assert not MOVES & set(robot.calls)
        assert len(discarded) == 1 and robot.relatched == ["twin-dpad"]
        assert client.post("/mission/start", json=START).status_code == 200
        client.post("/mission/stop")


@pytest.mark.parametrize("ends", ["stop", "fail"])
def test_a_schedules_start_refused_in_the_gap_closes_the_mission_it_opened(record_config, monkeypatch, ends):  # noqa: F811
    """3.163.B: it lifts no Stop, and opened a mission on the robot server."""
    app, robot = _app(record_config)
    closed = []
    robot.open_mission = lambda: setattr(robot, "mission_id", 7)
    robot.close_mission = closed.append
    launch = _launch(app)
    if ends == "fail":
        monkeypatch.setattr(MissionRunner, "start", lambda self: 1 / 0)
    with TestClient(app) as client:
        held = Held(monkeypatch, robot, "record")
        going = client.portal.start_task_soon(
            lambda: launch(bs.MissionStartRequest(**START), lift=False, started_by="schedule:s1"))
        assert held.here.wait(HELD_S)
        if ends == "stop":
            client.post("/mission/stop")
        held.go.set()
        with pytest.raises(ZeroDivisionError if ends == "fail" else bs.HTTPException):
            going.result(HELD_S)
        assert closed == [7] and robot.relatched == []
        assert app.state.brain_state["building"] is None
    assert not MOVES & set(robot.calls)


def test_a_start_that_fails_before_its_record_leaves_the_last_one_and_its_mission_id(record_config, monkeypatch):  # noqa: F811
    app, robot = _app(record_config)
    with TestClient(app, raise_server_exceptions=False) as client:
        client.post("/mission/start", json={**START, "max_steps": 1})
        state, last = app.state.brain_state, bs.current_mission_id()
        rec = state["mission_recorder"]
        assert rec.finished.wait(HELD_S)
        monkeypatch.setattr(MissionRunner, "read_dock", lambda self, *_a: 1 / 0)
        assert client.post("/mission/start", json=START).status_code == 500
        assert state["mission_recorder"] is rec and bs.current_mission_id() == last
        assert "start_failed" not in json.loads((rec.store.root / rec.walk / "meta.json").read_text())


def test_a_relatch_that_failed_is_not_kept_for_a_later_shutdown(record_config, monkeypatch):  # noqa: F811
    """It would latch out a mission begun since."""
    app, robot = _app(record_config)
    robot.lifted_by, robot.relatch_autonomy = "twin-dpad", lambda _by: 1 / 0
    monkeypatch.setattr(MissionRunner, "read_dock", lambda self, *_a: 1 / 0)
    with TestClient(app, raise_server_exceptions=False) as client:
        assert client.post("/mission/start", json=START).status_code == 500
        assert app.state.stopping._lifted is None


@pytest.mark.parametrize("stopped", [True, False])
def test_only_a_mission_that_runs_drops_the_last_ones_late_confirmation(record_config, monkeypatch, stopped):  # noqa: F811
    """Thermos: `cancel()` is final, so a refused start must not call it (3.53)."""
    app, robot = _app(record_config)
    dropped = []

    class Waiting:
        def cancel(self, reason):
            dropped.append((reason, len(robot.calls)))
    with TestClient(app) as client:
        held = Held(monkeypatch, robot, "record")
        app.state.brain_state["reconfirm"] = waiting = Waiting()
        t, got = _start_held(client, held)
        if stopped:
            client.post("/mission/stop")
        before = len(robot.calls)
        held.go.set()
        t.join(HELD_S)
        kept, app.state.brain_state["reconfirm"] = app.state.brain_state["reconfirm"], None
        client.post("/mission/stop")
    assert got["r"].status_code == (409 if stopped else 200)
    assert kept is (waiting if stopped else None)
    assert dropped == ([] if stopped else [("a new mission started", before)])


def test_a_start_canceled_in_its_cleanup_has_closed_its_record(record_config, monkeypatch):  # noqa: F811
    """`/code-review`: uvicorn cancels a refused start at its limit, with the
    models' close or the relatch still out. The record says the start failed."""
    app, robot = _app(record_config)
    discarding, go = threading.Event(), threading.Event()
    monkeypatch.setattr(MissionRunner, "discard", lambda self: (discarding.set(), go.wait(HELD_S)))
    opened, real = [], MissionRecorder.open
    monkeypatch.setattr(MissionRecorder, "open", lambda self: (opened.append(self), real(self))[1])
    with TestClient(app) as client:
        held = Held(monkeypatch, robot, "record")
        going = client.portal.start_task_soon(_launch(app), bs.MissionStartRequest(**START))
        assert held.here.wait(HELD_S)
        client.post("/mission/stop")
        held.go.set()
        assert discarding.wait(HELD_S)
        going.cancel()
        go.set()
        state = app.state.brain_state
        assert _until(lambda: state["building"] is None and state["nogo_starting"] == 0)
        assert state["mission_recorder"] is None
        assert opened[0].finished.is_set()
        meta = json.loads((Path(opened[0].store.root) / opened[0].walk / "meta.json").read_text())
    assert meta["start_failed"] == "Stopped while the mission was being set up." and meta["unfinished"] is False


def test_a_signal_at_any_line_of_a_start_finds_it_in_flight(record_config):  # noqa: F811
    """3.434's "Open": what a `ShutdownStop` begun at each line would do, from
    the slot's taking to the runner's being in. Every one sends its `/stop`."""
    app, robot = _app(record_config)
    state, seen = app.state.brain_state, []

    def at_line(frame, event, _arg):
        runner = state["runner"]
        in_place = runner is not None and runner.is_running()
        if event == "line" and (state["building"] is not None or seen) and not in_place:
            probe = Robot()
            stopping = ShutdownStop({**state, "robot": probe})
            stopping.begin("a test")
            stopping.settle(5.0)
            seen.append((linecache.getline(frame.f_code.co_filename, frame.f_lineno).strip(),
                         len(probe.stops)))
        return at_line

    def on_call(frame, event, _arg):
        return at_line if frame.f_code.co_name == "launch" else None
    with TestClient(app) as client:
        client.portal.call(sys.settrace, on_call)
        try:
            assert client.post("/mission/start", json=START).status_code == 200
        finally:
            client.portal.call(sys.settrace, None)
        client.post("/mission/stop")
    assert len(seen) > 40, seen                 # the tracer saw the start
    assert [line for line, stops in seen if stops != 1] == []


def _module(path):
    spec = importlib.util.spec_from_file_location(path.stem + "_recorded", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_recorded_runs_meet_the_bars():
    """The section's bars 1 to 5, 7 and 8's two cells: `before.json` on dev's
    code, the others on this one (the simulator, a cloud container)."""
    here = ROOT / "evaluations/mission-start-gap-3443"
    bars, old = _module(here / "bars.py"), _module(ROOT / "evaluations/restart-after-end-3434/bars.py")
    before, *after = ([*json.loads((here / f"{n}.json").read_text())]
                      for n in ("before", "after", "after-signal", "time"))
    rows = [r for part in after for r in part]
    assert bars.judge(rows) == []
    # The judge itself: one run gone, or one word changed in a good row, is a miss.
    assert bars.judge(rows[1:])
    row = {r["cell"]: r for r in rows if r.get("first") != 200 or r["cell"] == "second"}
    for cell, wrong in (("second", {"second": 200}), ("stop", {"moves": 1}), ("race", {"latch": None}),
                        ("stop", {"detail": "A mission is already running."}),
                        ("fail", {"next": 409}), ("signal", {"stop_after_s": None})):
        assert len(bars.misses({**row[cell], **wrong})) == 1, (cell, wrong)
    # What the change is for, on dev's code at every one of the three awaits.
    for cell, bad in (("second", lambda r: r["second"] == 200 and r["missions"] == 2),
                      ("stop", lambda r: r["first"] == 200 and r["moves"] > 0 and r["running"])):
        runs = [r for r in before if r["cell"] == cell]
        assert len(runs) == 15 and all(bad(r) for r in runs), cell
    for name, n in (("after-3434", 5), ("after-3434-mid", 10)):
        mids = json.loads((here / f"{name}.json").read_text())
        assert len(mids) == n and [m for r in mids for m in old.misses(r)] == []
