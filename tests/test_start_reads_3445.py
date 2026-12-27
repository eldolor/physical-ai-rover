# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.445 (M86): a mission start asks the robot server nothing on the brain's
event loop. A read of the body, the second pose or the odometry that hangs
holds the start, never a Stop. The real two-process runs are
evaluations/start-reads-3445/run.py's.
"""
import asyncio
import json
import threading
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

import control.brain_server as bs
from control.mission_runner import MissionRunner
from control.stream_recorder import MissionRecorder
from tests.conftest import fresh_mock_robot, mock_world_for
from tests.test_mission_record_3373 import record_config  # noqa: F401
from tests.test_mission_start_gap_3443 import _module
from tests.test_restart_mid_mission_3434 import MOVES, ROOT, START, _app, _until
from tests.test_trace_header import loggers_enabled  # noqa: F401 -- autouse: a sweep module's logging.disable()

CASES = ("body", "dock", "odometry")
HELD_S = 20
UNUSABLE = {"usable": False, "reason": "no pose yet"}
ZONE = {"id": "z1", "x0": 4.0, "y0": 4.0, "x1": 4.3, "y1": 4.3, "kind": "area"}
STOPPED = "Stopped while the mission was being set up."


def _on_loop():
    try:
        return asyncio.get_running_loop() is not None
    except RuntimeError:
        return False


class Reads:
    """The start's own reads in one of the three cases, each noted with whether the
    event loop made it. The case's own is held until `go`."""

    def __init__(self, monkeypatch, robot, case):
        self.here, self.go, self.asked = threading.Event(), threading.Event(), []
        world = type(mock_world_for(robot.delegate))
        real_pose, real_body, real_odometry = world.get_pose, robot.describe, robot.get_odometry

        def held(name, real):
            self.asked.append((name, _on_loop()))
            if name == case and not self.here.is_set():
                self.here.set()
                self.go.wait(HELD_S)
            return real()

        def get_pose(w):
            if case == "body":
                return {**real_pose(w), "usable": True, "frame_id": "a-saved-map"}
            return UNUSABLE

        real_read = MissionRunner.read_dock

        def read_dock(runner, pose=None):
            return real_read(runner, held("dock", lambda: UNUSABLE) if pose is None else pose)

        def describe():
            # The keeper asks for the body on a thread of its own.
            if threading.current_thread().name == "nogo-keeper":
                raise RuntimeError("not read yet")
            return held("body", real_body)
        monkeypatch.setattr(world, "get_pose", get_pose)
        monkeypatch.setattr(MissionRunner, "read_dock", read_dock)
        monkeypatch.setattr(robot, "describe", describe)
        monkeypatch.setattr(robot, "get_odometry", lambda: held("odometry", real_odometry))
        self.sent = []
        if case == "body":
            monkeypatch.setattr(robot, "base_url", "http://127.0.0.1:9", raising=False)
            monkeypatch.setattr(bs, "_return_navigator", lambda *_a: None)
            monkeypatch.setattr(bs.nogo_store_mod.NoGoStore, "load",
                                lambda _s, f: {"frame_id": f, "rev": 1, "zones": self.stored, **self.damage})
            monkeypatch.setattr(bs.nogo_store_mod, "push",
                                lambda _b, _s, _f, zones, **_k: (self.sent.append(zones), {"accepted": True})[1])
            self.stored, self.damage = [ZONE], {}
        if case == "odometry":
            monkeypatch.setattr(bs, "_return_navigator", lambda *_a: MagicMock())


def _post(client, path, got, **kw):
    t = threading.Thread(target=lambda: got.update(r=client.post(path, **kw)))
    t.start()
    return t


@pytest.mark.parametrize("case", CASES)
def test_a_stop_is_answered_while_the_starts_own_read_hangs(record_config, monkeypatch, case):  # noqa: F811
    app, robot = _app(record_config)
    robot.lifted_by = "twin-dpad"
    with TestClient(app) as client:
        reads = Reads(monkeypatch, robot, case)
        start, stop, second = {}, {}, {}
        s = _post(client, "/mission/start", start, json=START)
        assert reads.here.wait(HELD_S), "the start never asked"
        p = _post(client, "/mission/stop", stop)
        p.join(5)
        q = _post(client, "/mission/start", second, json=START)
        q.join(5)
        answered = "r" in stop and "r" in second and s.is_alive()
        reads.go.set()
        for t in (s, p, q):
            t.join(HELD_S)
        assert answered, "the event loop was held"
        assert stop["r"].status_code == 200 and second["r"].status_code == 409
        assert start["r"].status_code == 409 and start["r"].json()["detail"] == STOPPED
        state = app.state.brain_state
        assert state["runner"] is None and state["building"] is None and state["nogo_starting"] == 0
    assert (case, False) in reads.asked and not [a for a in reads.asked if a[1]]
    assert robot.relatched == ["twin-dpad"] and not MOVES & set(robot.calls)
    assert reads.sent == []                     # a start already refused sends no zones


@pytest.mark.parametrize("case", CASES)
def test_a_start_whose_reads_answer_asks_nothing_on_the_event_loop(record_config, monkeypatch, case):  # noqa: F811
    app, robot = _app(record_config)
    with TestClient(app) as client:
        reads = Reads(monkeypatch, robot, case)
        reads.go.set()
        seen, real = [], MissionRunner.start
        monkeypatch.setattr(MissionRunner, "start",
                            lambda self: (real(self), seen.extend(reads.asked), seen.append(self._dock_odom0)))
        assert client.post("/mission/start", json=START).status_code == 200
        client.post("/mission/stop")
    assert (case, False) in seen and not [a for a in seen[:-1] if a[1]]
    assert (seen[-1] is not None) == (case == "odometry")


@pytest.mark.parametrize("case", CASES)
def test_a_shutdown_while_the_starts_own_read_hangs_refuses_it(record_config, monkeypatch, case):  # noqa: F811
    app, robot = _app(record_config)
    with TestClient(app) as client:
        reads = Reads(monkeypatch, robot, case)
        start = {}
        s = _post(client, "/mission/start", start, json=START)
        assert reads.here.wait(HELD_S)
        app.state.stopping.begin("a test")
        reads.go.set()
        s.join(HELD_S)
        assert start["r"].status_code == 503 and app.state.brain_state["runner"] is None
    assert not MOVES & set(robot.calls)


@pytest.mark.parametrize("name", ["_dock_clear_m", "read_for_start"])
def test_a_start_that_fails_in_its_own_reads_frees_the_slot(record_config, monkeypatch, name):  # noqa: F811
    app, robot = _app(record_config)
    robot.lifted_by = "twin-dpad"
    with TestClient(app, raise_server_exceptions=False) as client:
        with monkeypatch.context() as m:
            Reads(m, robot, "body").go.set()
            m.setattr(MissionRunner, name, lambda self: 1 / 0)
            assert client.post("/mission/start", json=START).status_code == 500
        state = app.state.brain_state
        assert state["building"] is None and state["nogo_starting"] == 0 and state["runner"] is None
        assert robot.relatched == ["twin-dpad"]
        assert client.post("/mission/start", json=START).status_code == 200
        client.post("/mission/stop")


def test_a_zone_drawn_while_the_body_is_read_is_in_the_set_sent(record_config, monkeypatch):  # noqa: F811
    """The store is read after that wait, never before it."""
    app, robot = _app(record_config)
    with TestClient(app) as client:
        reads = Reads(monkeypatch, robot, "body")
        s = _post(client, "/mission/start", {}, json=START)
        assert reads.here.wait(HELD_S)
        reads.stored = [ZONE, {**ZONE, "id": "z2"}]
        reads.go.set()
        s.join(HELD_S)
        assert [z["id"] for z in reads.sent[0]] == ["z1", "z2"]
        assert [z["id"] for z in app.state.brain_state["runner"].nogo_zones] == ["z1", "z2"]
        client.post("/mission/stop")


def test_a_zone_drawn_during_the_last_reads_reaches_the_mission(record_config, monkeypatch):  # noqa: F811
    """`/code-review`: the edit's own route knows only the runner in place."""
    app, robot = _app(record_config)
    with TestClient(app) as client:
        reads = Reads(monkeypatch, robot, "body")
        reads.go.set()
        real = MissionRunner.read_for_start

        def drawn(self):
            real(self)
            reads.stored = [ZONE, {**ZONE, "id": "z2"}]
        monkeypatch.setattr(MissionRunner, "read_for_start", drawn)
        assert client.post("/mission/start", json=START).status_code == 200
        assert [z["id"] for z in app.state.brain_state["runner"].nogo_zones] == ["z1", "z2"]
        assert _until(lambda: [[z["id"] for z in s] for s in reads.sent][:2] == [["z1"], ["z1", "z2"]])
        client.post("/mission/stop")


def test_a_zones_file_unreadable_the_second_time_empties_nothing(record_config, monkeypatch):  # noqa: F811
    """Both reviews: the store answers `[]` for a file it cannot read."""
    app, robot = _app(record_config)
    with TestClient(app) as client:
        reads = Reads(monkeypatch, robot, "body")
        reads.go.set()

        def damaged(_self):
            reads.stored, reads.damage = [], {"unreadable": "damaged"}
        monkeypatch.setattr(MissionRunner, "read_for_start",
                            lambda self, real=MissionRunner.read_for_start: (real(self), damaged(self)))
        assert client.post("/mission/start", json=START).status_code == 200
        assert [z["id"] for z in app.state.brain_state["runner"].nogo_zones] == ["z1"]
        client.post("/mission/stop")


def test_a_read_that_failed_is_not_asked_again_by_start(monkeypatch):
    """However long after: the record's wait is past the body's own retry."""
    robot = fresh_mock_robot()
    asked = []

    def unread(name):
        def ask(*_a, **_k):
            asked.append(name)
            raise RuntimeError("no answer")
        return ask
    world = mock_world_for(robot)
    runner = MissionRunner(robot, target_object="red backpack", policy="frontier", world=world,
                           return_to_dock=True, navigator=MagicMock())
    runner.set_nogo("a-saved-map", [ZONE], ask=False)
    assert asked == []
    monkeypatch.setattr(world, "get_pose", unread("pose"))
    monkeypatch.setattr(robot, "describe", unread("body"))
    monkeypatch.setattr(robot, "get_odometry", unread("odometry"))
    runner.read_for_start()
    assert asked == ["pose", "body", "odometry"]
    runner._dock_clear_retry_at = 0.0
    runner.start()
    assert asked == ["pose", "body", "odometry"]
    assert runner.is_running() and runner._dock is None and runner._dock_odom0 is None
    assert [z["id"] for z in runner.nogo_zones] == ["z1"]       # in force, the body unread
    runner.stop()


def test_a_start_stopped_while_its_record_opens_makes_no_last_reads(record_config, monkeypatch):  # noqa: F811
    """They could hold the slot for 30 s more."""
    app, robot = _app(record_config)
    here, go, read, real = threading.Event(), threading.Event(), [], MissionRecorder.open
    monkeypatch.setattr(MissionRecorder, "open", lambda self: (here.set(), go.wait(HELD_S), real(self))[2])
    monkeypatch.setattr(MissionRunner, "read_for_start", lambda self: read.append(self))
    with TestClient(app) as client:
        start = {}
        s = _post(client, "/mission/start", start, json=START)
        assert here.wait(HELD_S)
        client.post("/mission/stop")
        go.set()
        s.join(HELD_S)
    assert start["r"].status_code == 409 and read == []


def test_the_recorded_runs_meet_the_bars():
    """The section's bars 1 to 6, and 7's two harnesses (the simulator, a cloud container)."""
    here = ROOT / "evaluations/start-reads-3445"
    rows = lambda name: json.loads((here / f"{name}.json").read_text())  # noqa: E731
    bars, after, dev_same = _module(here / "bars.py"), rows("after"), rows("dev-same")
    assert bars.judge(after, dev_same) == []
    # The judge itself: one run gone, or one word changed in a good row, is a miss.
    assert bars.judge(after[1:], dev_same)
    assert bars.judge(after, [r for r in after if r["cell"] == "same"])     # the branch against itself
    assert bars.judge([{k: v for k, v in r.items() if k != "code"} for r in after], dev_same)
    good = {(r["cell"], r["mode"] if "mode" in r else None): r for r in after}
    for key, wrong in ((("stop", "reads"), {"stop_answered_s": 0.6}), (("stop", "all"), {"stop_sent_s": 9.96}),
                       (("stop", "reads"), {"latch": None}), (("stop", "all"), {"on_loop": ["GET /body"]}),
                       (("signal", "all"), {"exit_s": 11.8}), (("through", "reads"), {"worst_status_s": 10.0}),
                       (("time", None), {"median_diff": 3.1})):
        assert len(bars.misses({**good[key], **wrong})) == 1, (key, wrong)
    same = next(r for r in after if r["cell"] == "same")
    theirs = next(r for r in dev_same if r["case"] == same["case"])
    assert bars.misses(same, theirs) == []
    assert bars.misses({**same, "moves": same["moves"][1:]}, theirs) == ["moves is not dev's"]
    # What the change is for: on dev's code no Stop met it, in any of the three cases.
    stops = [r for r in rows("before") if r["cell"] == "stop"]
    assert len(stops) == 18 and all(r["stop_sent_s"] > 9 for r in stops)
    # Bar 7: 3.443's cells and 3.434's two, by their own judges.
    gap, old = (_module(ROOT / f"evaluations/{d}/bars.py")
                for d in ("mission-start-gap-3443", "restart-after-end-3434"))
    time_row = [r for r in after if r["cell"] == "time" and r["case"] == "plain"]
    assert gap.judge(rows("gap") + time_row) == []
    mids = rows("gap-3434")
    assert [r["kind"] for r in mids] == ["mid-start"] * 5 + ["mid"] * 10
    assert [m for r in mids for m in old.misses(r)] == []
