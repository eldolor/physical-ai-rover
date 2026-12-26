# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.434.B: a brain shut down right after a mission's end still finishes that
mission's record, inside one deadline, and waits for nothing while a mission
runs. In process, with the map read held; the real two-process runs are
evaluations/restart-after-end-3434/run.py.
"""
import json
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import control.brain_server as bs
from control.stream_recorder import MissionRecorder
from control.walk_store import LocalWalkStore
from tests.conftest import RecordingRobot, fresh_mock_robot, mock_world_for
from tests.test_mission_record_3373 import FakeRunner, _lines, record_config  # noqa: F401
from tests.test_trace_header import loggers_enabled  # noqa: F401 -- autouse: a sweep module's logging.disable()


class HeldWorld:
    """The simulator's world with every map read held: for `hold_s`, or until
    `free` when it is None."""

    def __init__(self, inner, hold_s):
        self.inner, self.hold_s, self.free = inner, hold_s, threading.Event()

    def __getattr__(self, name):
        return getattr(self.inner, name)

    def get_map(self):
        self.free.wait(self.hold_s)
        return self.inner.get_map()


def _app(config, hold_s):
    robot = RecordingRobot(fresh_mock_robot())
    world = HeldWorld(mock_world_for(robot.inner if hasattr(robot, "inner") else robot), hold_s)
    app = bs.create_app(config_path=config, robot_factory=lambda: robot,
                        world_factory=lambda _robot: world)
    return app, world


def _ended(client, steps=3):
    r = client.post("/mission/start", json={"target_object": "red backpack", "max_steps": steps,
                                            "mission_time_limit_s": 600})
    assert r.status_code == 200, r.text
    end = time.monotonic() + 30
    while time.monotonic() < end:
        st = client.get("/mission/status").json()
        if not st["running"]:
            return Path(st["record"]["dir"])
        time.sleep(0.005)
    pytest.fail("the mission never ended")


def _never(runner, name):
    """`runner.<name>` as one never set. The real one is waited for first: its
    thread reads the attribute late and would set the stand-in (review)."""
    assert runner.finished.wait(10) and getattr(runner, name).wait(10)
    setattr(runner, name, threading.Event())


def test_a_brain_shut_down_at_the_end_finishes_the_record(record_config):  # noqa: F811
    """Red on dev at 6cf82b45a: `unfinished: true`, no `end` row, no last map."""
    app, _world = _app(record_config, 1.0)
    with TestClient(app) as client:
        d = _ended(client)
    # Read at once: the real process is gone here.
    meta, trace = json.loads((d / "meta.json").read_text()), _lines(d / "trace.jsonl")
    kinds = [r["kind"] for r in trace]
    assert meta["unfinished"] is False and meta["maps_failed"] == 0
    assert kinds[-1] == "end"
    assert "map" in kinds[max(i for i, k in enumerate(kinds) if k == "step"):]


def test_a_map_that_never_comes_is_given_up_and_counted(record_config, monkeypatch):  # noqa: F811
    """A robot server that hangs: the record is finished without its last map
    and says so."""
    monkeypatch.setattr(bs, "END_SHUTDOWN_WAIT_S", 1.5)
    app, world = _app(record_config, None)
    try:
        with TestClient(app) as client:
            d = _ended(client)
        meta, trace = json.loads((d / "meta.json").read_text()), _lines(d / "trace.jsonl")
    finally:
        world.free.set()
    assert meta["unfinished"] is False and meta["maps"] == 0 and meta["maps_failed"] >= 1
    assert trace[-1]["kind"] == "end"


def test_a_record_that_cannot_finish_still_says_unfinished(record_config, monkeypatch):  # noqa: F811
    """The write itself stuck: the shutdown gives up, and meta.json keeps a
    kill's truth."""
    monkeypatch.setattr(bs, "END_SHUTDOWN_WAIT_S", 1.2)
    free = threading.Event()
    real = MissionRecorder._finish
    monkeypatch.setattr(MissionRecorder, "_finish", lambda self: (free.wait(30), real(self)))
    app, _world = _app(record_config, 0)
    try:
        with TestClient(app) as client:
            d = _ended(client)
        assert json.loads((d / "meta.json").read_text())["unfinished"] is True
    finally:
        free.set()


def test_a_running_mission_is_not_waited_for(record_config, monkeypatch):  # noqa: F811
    """The shutdown must not hold the loop's cancel, which stops the car."""
    asked = []
    monkeypatch.setattr(MissionRecorder, "finish_by", lambda self, s: asked.append(s))
    app, _world = _app(record_config, 0)
    with TestClient(app) as client:
        r = client.post("/mission/start", json={"target_object": "red backpack",
                                                "max_steps": 100000, "mission_time_limit_s": 600})
        assert r.status_code == 200, r.text
        runner = app.state.brain_state["runner"]
        waits = []
        for name in ("finished", "debrief_done", "intervention_done"):
            monkeypatch.setattr(getattr(runner, name), "wait",
                                lambda t=None, n=name: waits.append(n))
        assert runner.is_running()
    assert asked == [] and waits == []


def test_the_intervention_line_is_waited_for_and_a_loss_is_logged(record_config, monkeypatch,  # noqa: F811
                                                                  caplog):
    """Thermos: 3.99's line is written on a thread the process does not wait
    for either; one still missing at the deadline is named in the log."""
    monkeypatch.setattr(bs, "END_SHUTDOWN_WAIT_S", 1.5)
    app, _world = _app(record_config, 0)
    with TestClient(app) as client:
        _ended(client)
        _never(app.state.brain_state["runner"], "intervention_done")
    assert "gave up on: " in caplog.text and "the intervention line" in caplog.text


def test_a_saw_still_being_written_is_named(record_config, monkeypatch, caplog):  # noqa: F811
    monkeypatch.setattr(bs, "END_SHUTDOWN_WAIT_S", 1.5)
    free = threading.Event()
    monkeypatch.setattr(bs.what_i_saw_mod.ReportStore, "save",
                        lambda *a, **k: free.wait(30))
    app, _world = _app(record_config, 0)
    try:
        with TestClient(app) as client:
            _ended(client)
    finally:
        free.set()
    assert "gave up on: " in caplog.text
    assert "a saw report or debrief still being written" in caplog.text


@pytest.mark.timing
def test_the_whole_shutdown_runs_to_one_deadline(record_config, monkeypatch):  # noqa: F811
    """The map hung and the debrief never done: one limit, not a sum."""
    monkeypatch.setattr(bs, "END_SHUTDOWN_WAIT_S", 2.0)
    app, world = _app(record_config, None)
    try:
        with TestClient(app) as client:
            _ended(client)
            runner = app.state.brain_state["runner"]
            _never(runner, "debrief_done")
            t0 = time.monotonic()
        took = time.monotonic() - t0
    finally:
        world.free.set()
    # The waits before the writes' share end at 1 s, the whole at 2 s.
    assert 2.0 - bs.END_WRITE_S - 0.1 <= took < 2.5, took


def test_finish_by_gives_up_a_map_already_being_read(tmp_path):
    free, began = threading.Event(), threading.Event()

    def map_fn():
        began.set()
        free.wait(30)
        return {"map": {}, "pose": {}}

    runner = FakeRunner()
    rec = MissionRecorder(LocalWalkStore(tmp_path), "m1", runner, poll_s=0.01,
                          map_fn=map_fn).open().start()
    try:
        assert began.wait(5)
        runner.running = False
        rec.finish_by(0.1)
        assert rec.finished.wait(5)
    finally:
        free.set()
    meta = json.loads((tmp_path / "m1" / "meta.json").read_text())
    assert meta["unfinished"] is False and meta["maps"] == 0 and meta["maps_failed"] == 2
    assert _lines(tmp_path / "m1" / "trace.jsonl")[-1]["kind"] == "end"
