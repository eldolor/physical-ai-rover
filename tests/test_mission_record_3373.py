# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
3.373.B: every mission and survey recorded like a walk, on by default.

`control/stream_recorder.py`'s MissionRecorder writes each decided step's
frame, its walk.jsonl row and its trace.jsonl row off the tick; the brain
opens one per mission (`brain.mission_record`, a start's `record: false`);
a disk below the floor stops the recording, never the mission.
"""

import json
import statistics
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from control.brain_config import load_brain_config
from control.brain_server import create_app
from control.stream_recorder import MissionRecorder, record_name
from control.walk_store import LocalWalkStore
from tests.conftest import RecordingRobot, fresh_mock_robot

JPEG = (b"\xff\xd8\xff\xc0\x00\x11\x08\x00\xc8\x01\x40\x03\x01\x22\x00\x02\x11\x01\x03\x11\x01"
        b"\xff\xd9")


def _frame(i=0):
    import base64
    return {"image_base64": base64.b64encode(JPEG).decode(), "media_type": "image/jpeg",
            "captured_at": 1000.0 + i, "metadata": {"source": "sim"}}


class FakeRunner:
    def __init__(self):
        self.running = True

    def is_running(self):
        return self.running

    def status(self):
        return {"outcome": "found", "end_reason": "seen", "ticks": 3, "step": 3,
                "budget": {"elapsed_s": 1.5}}


def _lines(path):
    return [json.loads(x) for x in Path(path).read_text().splitlines() if x.strip()]


def test_record_name_is_a_walk_name():
    assert record_name("20261210T023605.983536Z-Running shoes") == \
        "20261210T023605.983536Z-Running_shoes"
    assert len(record_name("x" * 200)) == 64
    assert record_name("") == "mission"


def test_every_step_has_its_frame_and_rows(tmp_path):
    runner = FakeRunner()
    rec = MissionRecorder(LocalWalkStore(tmp_path), "m1", runner,
                          meta={"kind": "find", "mission_id": "m1"}, poll_s=0.01).open()
    assert json.loads((tmp_path / "m1" / "meta.json").read_text())["unfinished"] is True
    rec.start()
    for i in range(3):
        rec.note_step(_frame(i), {"kind": "step", "tick": i + 1, "action": "FORWARD",
                                  "scene": {"x": i}})
    runner.running = False
    assert rec.finished.wait(5)
    walk = _lines(tmp_path / "m1" / "walk.jsonl")
    trace = _lines(tmp_path / "m1" / "trace.jsonl")
    meta = json.loads((tmp_path / "m1" / "meta.json").read_text())
    assert [r["file"] for r in walk] == ["frame-0000.jpg", "frame-0001.jpg", "frame-0002.jpg"]
    assert (tmp_path / "m1" / "frame-0000.jpg").read_bytes() == JPEG     # never re-encoded
    kinds = [r["kind"] for r in trace]
    assert kinds == ["start", "step", "step", "step", "end"]
    steps = [r for r in trace if r["kind"] == "step"]
    assert [r["frame"] for r in steps] == [r["file"] for r in walk]
    assert [r["trace_seq"] for r in walk] == [r["seq"] for r in steps]
    assert trace[-1]["outcome"] == "found"
    assert meta["unfinished"] is False and meta["frames"] == 3 and meta["steps"] == 3
    assert meta["frames_failed"] == 0 and meta["frames_without_rows"] == 0
    assert meta["rows_dropped"] == 0 and meta["capture"] == {"width": 320, "height": 200}


def test_disk_floor_stops_the_recording_not_the_mission(tmp_path):
    runner = FakeRunner()
    free = {"b": 10 * 1024 * 1024 * 1024}
    rec = MissionRecorder(LocalWalkStore(tmp_path), "m2", runner, floor_mb=100,
                          root=str(tmp_path), disk_free=lambda p: free["b"], poll_s=0.01,
                          clock=iter(range(0, 10_000, 5)).__next__).open().start()
    rec.note_step(_frame(), {"kind": "step", "tick": 1})
    deadline = time.monotonic() + 5
    while rec.written < 1 and time.monotonic() < deadline:
        time.sleep(0.01)
    free["b"] = 50 * 1024 * 1024
    rec.note_step(_frame(), {"kind": "step", "tick": 2})
    rec.note_step(_frame(), {"kind": "step", "tick": 3})
    time.sleep(0.2)
    runner.running = False
    assert rec.finished.wait(5)
    meta = json.loads((tmp_path / "m2" / "meta.json").read_text())
    assert meta["recording_stopped"] == "disk_floor"
    assert meta["frames"] == 1 and meta["steps"] == 3 and meta["steps_unrecorded"] == 2


def test_a_full_queue_drops_and_counts(tmp_path):
    runner = FakeRunner()
    rec = MissionRecorder(LocalWalkStore(tmp_path), "m3", runner, max_queue=2).open()
    for i in range(5):                 # the writer is not started: the queue fills
        rec.note_step(_frame(i), {"kind": "step", "tick": i})
    assert rec.rows_dropped == 4       # the start row took one place
    runner.running = False
    rec.start()
    assert rec.finished.wait(5)
    meta = json.loads((tmp_path / "m3" / "meta.json").read_text())
    assert meta["rows_dropped"] == 4


def test_config_mission_record_on_by_default_and_checked(tmp_path, monkeypatch):
    monkeypatch.delenv("MISSION_RECORD", raising=False)
    assert load_brain_config()["mission_record"] == "on"
    cfg = tmp_path / "r.yaml"
    cfg.write_text("brain:\n  mission_record: off\n")       # YAML's bare off is False
    assert load_brain_config(str(cfg))["mission_record"] == "off"
    cfg.write_text("brain:\n  mission_record: sometimes\n")
    with pytest.raises(ValueError, match="mission_record"):
        load_brain_config(str(cfg))
    monkeypatch.setenv("MISSION_RECORD", "off")
    assert load_brain_config()["mission_record"] == "off"


# ---------- through the brain server ----------

@pytest.fixture
def record_config(tmp_path):
    config = tmp_path / "robot.yaml"
    config.write_text("brain:\n  tick_interval_s: 0.0\n"
                      f"  mission_record_dir: {tmp_path / 'missions'}\n")
    return str(config)


def _run(client, **extra):
    r = client.post("/mission/start", json={"target_object": "red backpack",
                                            "max_steps": 40, **extra})
    assert r.status_code == 200, r.text
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        st = client.get("/mission/status").json()
        if not st["running"]:
            return st
        time.sleep(0.05)
    pytest.fail("mission still running")


def _finished(st, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        meta = Path(st["record"]["dir"]) / "meta.json"
        try:
            doc = json.loads(meta.read_text())
        except (OSError, ValueError):        # not there yet, or mid-write
            doc = {}
        if doc.get("unfinished") is False:
            return doc
        time.sleep(0.05)
    pytest.fail("record not finished")


def test_a_sim_mission_is_recorded_whole(record_config, monkeypatch):
    monkeypatch.delenv("MISSION_RECORD", raising=False)
    monkeypatch.delenv("MISSION_RECORD_DIR", raising=False)
    app = create_app(config_path=record_config,
                     robot_factory=lambda: RecordingRobot(fresh_mock_robot()))
    with TestClient(app) as client:
        st = _run(client)
        meta = _finished(st)
    d = Path(st["record"]["dir"])
    trace = _lines(d / "trace.jsonl")
    steps = [r for r in trace if r["kind"] == "step"]
    walk = _lines(d / "walk.jsonl")
    assert st["ticks"] > 0
    assert len(steps) == st["ticks"] == len(walk) == meta["frames"]
    assert all(r["frame"] for r in steps)
    assert meta["frames_failed"] == 0 and meta["frames_without_rows"] == 0
    assert meta["rows_dropped"] == 0
    assert meta["identity"]["git_revision"] and "dirty" in meta["identity"]
    assert meta["brain_config"]["mission_record"] == "on"
    assert meta["kind"] == "find" and meta["body"] and meta["outcome"] == st["outcome"]
    assert trace[0]["kind"] == "start" and trace[-1]["kind"] == "end"
    # 3.373.L: the mission's own, for a replay; none given and not asked here.
    assert meta["room_hint"] is None and meta["explore_ask"] is False
    assert all("inputs" in r and "inputs_after" in r for r in steps)
    # C2's measure, read the same way with recording on or off.
    tt = st["tick_time_s"]
    assert tt["n"] >= st["ticks"] and 0 <= tt["p50"] <= tt["p90"] <= tt["max"]
    assert meta["tick_time_s"]["n"] == tt["n"]
    # Named by the id every hop carries, so the robot server finds it: a name
    # from the report's own slug left robot.jsonl and the scan nowhere.
    assert d.name == record_name(meta["mission_id"]) and meta["report_id"] == st["mission_id"]
    assert " " not in meta["mission_id"] and meta["mission_id"].endswith("red_backpack")


# ---------- 3.373.H: the last tick's time and the end are one moment ----------

class _HeldTick:
    """One tick on its own thread, held at `at` until `let_go()`: the window
    between the mission's end and the tick's return, open on purpose."""

    def __init__(self, runner, owner, name, when=lambda: True):
        self.runner, self.held, self._go = runner, threading.Event(), threading.Event()
        real = getattr(owner, name)

        def hold(*a, **kw):
            if threading.current_thread() is self.thread and when() and not self.held.is_set():
                self.held.set()
                assert self._go.wait(30), "the test never let the tick go"
            return real(*a, **kw)
        setattr(owner, name, hold)
        self.thread = threading.Thread(target=runner.tick, daemon=True)

    def __enter__(self):
        self.thread.start()
        assert self.held.wait(30), "the tick never reached the hold"
        return self

    def let_go(self):
        self._go.set()
        self.thread.join(30)
        assert not self.thread.is_alive()

    def __exit__(self, *exc):
        self._go.set()


def _runner(**kw):
    from tests.conftest import fresh_mock_runner
    runner = fresh_mock_runner(target_object="red backpack", **kw)
    runner.start()
    return runner


def _tick_ends_it(runner):          # the end is decided inside the tick, held at its stop
    return _HeldTick(runner, runner, "_safe_stop"), None


def _step_raises(runner):
    def broken():
        raise RuntimeError("backend fault")
    runner.agent.step = broken
    return _HeldTick(runner, runner, "_safe_stop"), None


def _stop_on_a_counted_step(runner):
    return (_HeldTick(runner, runner, "_out_of_budget", when=lambda: runner._ticks > 0),
            lambda: runner.stop("a person's Stop"))


def _stop_before_the_count(runner):
    return _HeldTick(runner, runner.agent, "step"), lambda: runner.stop("a person's Stop")


def _hung_and_aborted(runner):
    return _HeldTick(runner, runner.agent, "step"), lambda: runner.abort("brain loop hung")


def _on_the_way_home(runner):
    runner._pending_end = {"held": True}        # only its presence is read by tick()
    runner._return_tick = lambda: False
    return (_HeldTick(runner, runner, "_return_tick"),
            lambda: runner._end("found", "home"))


@pytest.mark.parametrize("how, ticks", [
    (_tick_ends_it, 1), (_step_raises, 0), (_stop_on_a_counted_step, 1),
    (_stop_before_the_count, 0), (_hung_and_aborted, 0), (_on_the_way_home, 0)])
def test_an_ended_mission_already_counts_its_last_ticks_time(how, ticks):
    runner = _runner(max_steps=1)
    held, end = how(runner)
    with held:
        if end is not None:
            assert runner.status()["tick_time_s"] is None       # running: not timed yet
            end()
        st = runner.status()
        assert st["running"] is False and st["ticks"] == ticks
        assert st["tick_time_s"] is not None and st["tick_time_s"]["n"] == 1
        assert runner.status()["tick_time_s"] == st["tick_time_s"]      # up to the end
        held.let_go()
    after = runner.status()
    assert after["ticks"] == ticks and after["tick_time_s"]["n"] == 1   # never twice
    assert after["tick_time_s"]["max"] >= st["tick_time_s"]["max"]      # its full time


def test_a_tick_that_meets_the_end_at_its_start_is_no_tick():
    """The Stop lands after the loop asked for a tick and before it began."""
    runner = _runner()
    at_lock, real = threading.Event(), runner._lock

    class Lock:
        def __enter__(self):
            if threading.current_thread() is tick:
                at_lock.set()
            return real.__enter__()

        def __exit__(self, *exc):
            return real.__exit__(*exc)
    tick = threading.Thread(target=runner.tick, daemon=True)
    runner._lock = Lock()
    with real:
        tick.start()
        assert at_lock.wait(30)
        runner.stop("a person's Stop")
        ended = runner.status()["tick_time_s"]
    tick.join(30)
    assert not tick.is_alive()
    assert runner.status()["tick_time_s"] == ended


def test_the_record_and_a_later_status_count_the_same_ticks(tmp_path):
    """A Stop, or a hung tick's abort, finishes the record with the tick still
    in flight; the tick's return must not put the status past the record."""
    runner = _runner()
    assert runner.tick() is True
    rec = MissionRecorder(LocalWalkStore(tmp_path), "m8", runner, poll_s=0.01).open().start()
    with _HeldTick(runner, runner.agent, "step") as held:
        runner.stop("a person's Stop")
        rec.stop()
        assert rec.finished.wait(10)
        meta = json.loads((tmp_path / "m8" / "meta.json").read_text())
        end = _lines(tmp_path / "m8" / "trace.jsonl")[-1]
        assert end["kind"] == "end" and end["tick_time_s"] == meta["tick_time_s"]
        assert meta["tick_time_s"] == runner.status()["tick_time_s"]
        held.let_go()
    st = runner.status()
    assert meta["ticks"] == st["ticks"] == 1
    assert meta["tick_time_s"]["n"] == st["tick_time_s"]["n"] == 2


def test_a_start_can_turn_recording_off(record_config, monkeypatch, tmp_path):
    monkeypatch.delenv("MISSION_RECORD", raising=False)
    monkeypatch.delenv("MISSION_RECORD_DIR", raising=False)
    app = create_app(config_path=record_config,
                     robot_factory=lambda: RecordingRobot(fresh_mock_robot()))
    with TestClient(app) as client:
        st = _run(client, record=False)
    assert st["record"] == {"off": "turned off for this mission"}
    assert not (tmp_path / "missions").exists() or not any((tmp_path / "missions").iterdir())


def test_secrets_never_reach_meta():
    from control.brain_server import _record_config
    out = _record_config({"recording_proxy_secret": "abc", "x": 1, "local_secret": ""})
    assert out == {"recording_proxy_secret": "(set)", "x": 1, "local_secret": ""}


# ---------- the robot server's half ----------

def test_both_servers_name_a_record_the_same():
    from robot.server import mission_record_name
    for mid in ("20261210T023605.983536Z-Running shoes", "a:b c", "", "x" * 200, "-.weird-"):
        assert mission_record_name(mid) == record_name(mid)


class _ScanBody:
    def get_scan(self, max_range_m=None):
        return {"usable": True, "angle_min_deg": 0.0, "angle_increment_deg": 90.0,
                "ranges_m": [1.0, None, 2.5, 0.31234]}


def _wait_for(path, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.exists() and path.read_text().strip():
            return _lines(path)
        time.sleep(0.02)
    pytest.fail(f"{path} never written")


def test_robot_files_go_only_into_an_opened_record(tmp_path):
    from robot.server import MissionFiles
    mid = "20261222T000000.000000Z-red_backpack"
    open_mission = {"id": mid}
    files = MissionFiles(tmp_path, _ScanBody(), mission_fn=lambda: open_mission["id"])
    files.SCAN_EVERY_S = 0.02
    files.DIR_CHECK_S = 0.0
    try:
        files.refusal("safety_distance", "FORWARD: 12 cm", "brain")     # no record yet
        none_rows = _wait_for(tmp_path / "_none" / "robot.jsonl")
        assert none_rows[0]["reason"] == "safety_distance"
        d = tmp_path / record_name(mid)
        d.mkdir()                                       # the brain opened it
        (d / "meta.json").write_text(json.dumps({"unfinished": True}))
        files.refusal("preempted", "twin-dpad holds", "brain")
        rows = _wait_for(d / "robot.jsonl")
        assert rows[0]["driver"] == "brain" and rows[0]["reason"] == "preempted"
        scans = _wait_for(d / "sensors" / "scan.jsonl")
        assert scans[0]["r"] == [1.0, None, 2.5, 0.312] and scans[0]["usable"] is True
        # The brain finished the record: a close that never came writes no more.
        (d / "meta.json").write_text(json.dumps({"unfinished": False}))
        time.sleep(0.1)
        n = len(_lines(d / "sensors" / "scan.jsonl"))
        time.sleep(0.2)
        assert len(_lines(d / "sensors" / "scan.jsonl")) == n
        files.refusal("preempted", "after the end", "brain")
        time.sleep(0.1)
        assert len(_lines(d / "robot.jsonl")) == 1
    finally:
        files.close()
    assert not files._thread.is_alive()


def test_robot_files_follow_the_open_mission_not_a_header(tmp_path):
    """The brain keeps sending the last mission's id after it ended: rows
    follow this server's open mission, and none is open."""
    from robot.identity import clear_mission_id, set_mission_id
    from robot.server import MissionFiles
    mid = "20261222T000000.000000Z-red_backpack"
    (tmp_path / record_name(mid)).mkdir()
    files = MissionFiles(tmp_path, _ScanBody(), mission_fn=lambda: None)
    set_mission_id(mid)
    try:
        files.refusal("preempted", "late", "brain")
        _wait_for(tmp_path / "_none" / "robot.jsonl")
        assert not (tmp_path / record_name(mid) / "robot.jsonl").exists()
    finally:
        clear_mission_id()
        files.close()


def test_both_servers_read_the_same_switch_words(tmp_path, monkeypatch):
    from robot.server import record_switch
    for word, on in (("on", True), ("off", False), ("true", True), ("false", False),
                     ("1", True), ("0", False), ("OFF", False), (True, True), (False, False)):
        assert record_switch(word) is on
        monkeypatch.setenv("MISSION_RECORD", str(word))
        assert load_brain_config()["mission_record"] == ("on" if on else "off")
    with pytest.raises(ValueError):
        record_switch("sometimes")


def test_a_tick_in_flight_after_a_stop_is_still_recorded(tmp_path):
    runner = FakeRunner()
    rec = MissionRecorder(LocalWalkStore(tmp_path), "m4", runner, poll_s=0.01,
                          grace_s=30.0).open().start()
    runner.running = False                  # a person's Stop, mid-tick
    time.sleep(0.1)
    rec.note_step(_frame(), {"kind": "step", "tick": 1})   # the tick returns
    time.sleep(0.1)
    assert not rec.finished.is_set()
    rec.stop()                              # the loop's last tick returned
    assert rec.finished.wait(5)
    meta = json.loads((tmp_path / "m4" / "meta.json").read_text())
    assert meta["steps"] == 1 and meta["frames"] == 1


def test_a_failed_start_says_so(tmp_path):
    rec = MissionRecorder(LocalWalkStore(tmp_path), "m5", FakeRunner()).open()
    rec.abandon("the start failed")
    meta = json.loads((tmp_path / "m5" / "meta.json").read_text())
    assert meta["unfinished"] is False and meta["start_failed"] == "the start failed"


def test_a_nan_in_a_row_keeps_the_words():
    from control.stream_recorder import _safe_dumps
    out = json.loads(_safe_dumps({"v": float("nan"), "w": [float("inf")],
                                  "why": "distance Infinity, NaN seen"}))
    assert out == {"v": None, "w": [None], "why": "distance Infinity, NaN seen"}


def test_robot_files_off_writes_nothing(tmp_path):
    from robot.server import MissionFiles
    files = MissionFiles(tmp_path, _ScanBody(), enabled=False)
    files.refusal("safety_distance", "x", "brain")
    time.sleep(0.1)
    assert not any(tmp_path.iterdir())


class _Unprintable:
    def __str__(self):
        raise RuntimeError("changed under the writer")


def test_one_bad_row_is_counted_and_the_record_goes_on(tmp_path):
    runner = FakeRunner()
    rec = MissionRecorder(LocalWalkStore(tmp_path), "m6", runner, poll_s=0.01).open().start()
    rec.note_step(_frame(0), {"kind": "step", "tick": 1, "detail": _Unprintable()})
    rec.note_step(_frame(1), {"kind": "step", "tick": 2})
    time.sleep(0.2)
    assert not rec.finished.is_set()
    runner.running = False
    assert rec.finished.wait(5)
    meta = json.loads((tmp_path / "m6" / "meta.json").read_text())
    assert meta["write_errors"] == 1 and meta["unfinished"] is False
    assert [r["tick"] for r in _lines(tmp_path / "m6" / "trace.jsonl") if r["kind"] == "step"] == [2]


def test_maps_are_capped_and_kept_beside_the_frames(tmp_path, monkeypatch):
    import control.stream_recorder as sr
    monkeypatch.setattr(sr, "MAX_MAPS", 2)
    runner = FakeRunner()
    rec = MissionRecorder(LocalWalkStore(tmp_path), "m7", runner, poll_s=0.01,
                          map_fn=lambda: {"map": {"map_version": 3}, "pose": {"usable": False}},
                          map_every_s=0.0).open().start()
    time.sleep(0.2)
    runner.running = False
    assert rec.finished.wait(5)
    meta = json.loads((tmp_path / "m7" / "meta.json").read_text())
    assert meta["maps"] == 2 and meta["maps_skipped"] >= 1
    assert sorted(p.name for p in (tmp_path / "m7" / "sensors").iterdir()) == \
        ["map-0000.json", "map-0001.json"]


def test_a_suite_mission_writes_nothing_under_the_checkout(tmp_path):
    """conftest points MISSION_RECORD_DIR at a temporary directory: a mission
    on the shipped config, recording on, leaves the checkout's recordings/
    as it was."""
    import os
    checkout = Path(__file__).resolve().parent.parent / "recordings" / "missions"

    def listing():
        return sorted(str(p) for p in checkout.rglob("*")) if checkout.exists() else []
    before = listing()
    suite_dir = Path(os.environ["MISSION_RECORD_DIR"]).resolve()
    assert checkout.resolve() not in suite_dir.parents
    config = tmp_path / "robot.yaml"
    config.write_text("brain:\n  tick_interval_s: 0.0\n")     # only the pace changed
    app = create_app(config_path=str(config),
                     robot_factory=lambda: RecordingRobot(fresh_mock_robot()))
    with TestClient(app) as client:
        st = _run(client, max_steps=10)
        meta = _finished(st)
    assert meta["brain_config"]["mission_record"] == "on"
    assert Path(st["record"]["dir"]).parent == suite_dir
    assert listing() == before


def test_abandon_after_the_writer_started_is_the_last_word(tmp_path):
    runner = FakeRunner()
    rec = MissionRecorder(LocalWalkStore(tmp_path), "m8", runner, poll_s=0.01).open().start()
    rec.abandon("the start failed")
    meta = json.loads((tmp_path / "m8" / "meta.json").read_text())
    assert meta["start_failed"] == "the start failed" and meta["unfinished"] is False


EVAL = Path(__file__).resolve().parent.parent / "evaluations" / "mission-record-3373"


def test_c2_the_boards_cost_is_pinned():
    """C2 (the Jetson board, 2026-12-21, `91bd7e6e8`): recording on against
    off over 3 explore missions each. Tick p90 rises at most 10%, and no late
    wheel-loop ticks are added; disk a minute is recorded."""
    c2 = json.loads((EVAL / "c2.json").read_text())
    on = [r for r in c2["runs"] if r["record"] == "on"]
    off = [r for r in c2["runs"] if r["record"] == "off"]
    assert len(on) == 3 and len(off) == 3
    p90_on = sum(r["tick_time_s"]["p90"] for r in on) / 3
    p90_off = sum(r["tick_time_s"]["p90"] for r in off) / 3
    assert p90_on / p90_off - 1 <= 0.10
    assert c2["p90_rise_pct"] == pytest.approx(6.3, abs=0.05)
    assert all(r["wheel_late_ticks"] == 0 for r in c2["runs"])
    assert c2["late_ticks_added"] == 0
    for r in on:
        assert r["frames"] == r["steps"] == r["ticks"]
        assert r["frames_failed"] == 0 and r["rows_dropped"] == 0
    assert max(c2["mb_per_min"]) == pytest.approx(1.364, abs=0.001)


def test_j_the_boards_cost_after_i_is_pinned():
    """3.373.J (the Jetson board, simulated body, 2026-12-22 to 23,
    `05077aa68`): C2's six runs again after 3.373.I. Every bar met, and no
    perception load ran, as in C2: the row says both."""
    j = json.loads((EVAL / "j.json").read_text())
    assert [r["record"] for r in j["runs"]] == ["on", "off"] * 3
    p90 = [r["tick_time_s"]["p90"] for r in j["runs"]]
    rise = sum(p90[::2]) / sum(p90[1::2]) - 1
    assert rise <= 0.10
    assert rise * 100 == pytest.approx(j["p90_rise_pct"], abs=0.05)
    assert j["p90_rise_pct"] == pytest.approx(-4.4, abs=0.05)
    assert j["paired_rise_pct"] == [-4.1, -8.4, -0.2]
    assert j["paired_rise_pct"] == pytest.approx(
        [(on / off - 1) * 100 for on, off in zip(p90[::2], p90[1::2])], abs=0.05)
    assert all(r["valid"] and r["wheel_late_ticks"] == 0 for r in j["runs"])
    for r in j["runs"][::2]:
        assert r["frames"] == r["steps"] == r["ticks"] == r["step_rows"]
        assert r["with_pose"] == r["with_odometry"] == r["step_rows"] > 0
        assert r["with_halted"] == r["robot_rows"] > 0
        assert r["frames_failed"] == 0 and r["rows_dropped"] == 0
    assert j["perception_load"]["frames"] == 0
    assert (j["p90_on_mean"], j["p90_off_mean"]) == pytest.approx(
        (sum(p90[::2]) / 3, sum(p90[1::2]) / 3), abs=0.0001)
    assert [r["outcome"] for r in j["runs"]] == ["found"] * 3 + ["out_of_budget"] + ["found"] * 2
    assert sum(r["wheel_moving_ticks"] for r in j["runs"]) == 53306
    assert min(r["mem_min_mb"] for r in j["runs"]) == 5340
    assert all(r["oom_events"] == 0 for r in j["runs"])


def test_k_the_boards_cost_with_perception_running_is_pinned():
    """3.373.K (the Jetson board, simulated body, 2026-12-23, `244c8d933`):
    six pairs with the harness's perception load running. The mean met the
    10% bar; the paired rises' interval reaches past it, and the row says so."""
    k = json.loads((EVAL / "k.json").read_text())
    runs = k["runs"]
    assert [r["record"] for r in runs] == ["on", "off", "off", "on"] * 3
    p90 = {a: [r["tick_time_s"]["p90"] for r in runs if r["record"] == a] for a in ("on", "off")}
    assert sum(p90["on"]) / sum(p90["off"]) - 1 <= 0.10
    assert (sum(p90["on"]) / sum(p90["off"]) - 1) * 100 == pytest.approx(k["p90_rise_pct"], abs=0.05)
    assert k["p90_rise_pct"] == 3.7
    assert (k["p90_on_mean"], k["p90_off_mean"]) == pytest.approx((0.7461, 0.7197), abs=0.00005)
    assert (k["p90_on_mean"], k["p90_off_mean"]) == pytest.approx(
        (sum(p90["on"]) / 6, sum(p90["off"]) / 6), abs=0.0001)
    # Runs 1-2 are pair 1, 3-4 pair 2: each arm's nth run is the nth pair's.
    rises = [(on / off - 1) * 100 for on, off in zip(p90["on"], p90["off"])]
    assert k["paired_rise_pct"] == [-1.0, -4.1, 13.9, -3.9, 13.4, 5.3]
    assert k["paired_rise_pct"] == pytest.approx(rises, abs=0.05)
    mean = statistics.mean(rises)
    half = 2.571 * statistics.stdev(rises) / 6 ** 0.5      # t, 5 degrees of freedom
    assert k["paired_rise_ci95_pct"] == [-4.7, 12.6]
    assert k["paired_rise_ci95_pct"] == pytest.approx([mean - half, mean + half], abs=0.05)
    assert all(r["valid"] and r["wheel_late_ticks"] == 0 and r["oom_events"] == 0 for r in runs)
    assert k["late_ticks_added"] == 0 and k["runs_repeated"] == 0
    # The load ran, to the end of every mission.
    assert all(r["perception_fps"] >= 3.5 and r["last_frame_before_end_s"] <= 1 for r in runs)
    assert all(r["gpu_load_mean_pct"] > 15 for r in runs)
    for r in runs:
        if r["record"] == "on":
            assert r["frames"] == r["steps"] == r["ticks"]
            assert r["frames_failed"] == 0 and r["rows_dropped"] == 0
    assert k["mb_per_min"] == [r["mb_per_min"] for r in runs if r["record"] == "on"]
    assert (min(k["mb_per_min"]), max(k["mb_per_min"])) == (1.255, 1.349)
    assert sum(r["steps"] for r in runs if r["record"] == "on") == 4863
    assert sum(r["wheel_moving_ticks"] for r in runs) == 131781
    assert min(r["mem_min_mb"] for r in runs) == 3984


def test_c1_every_decided_tick_has_its_row_and_frame():
    """C1 (the desktop simulator, 2026-12-21 to 22): 20 missions and 5
    surveys, through the live local stack, every one whole."""
    rows = [json.loads(line) for line in (EVAL / "c1.jsonl").read_text().splitlines() if line.strip()]
    kinds = [(r["kind"], r["house"]) for r in rows]
    for kind in ("tiered", "explore"):
        for house in ("scaled_house", "home_first_floor"):
            assert kinds.count((kind, house)) == 5
    assert sum(r["kind"] == "survey" for r in rows) == 5
    for r in rows:
        assert r["whole"] and not r["unfinished"]
        assert r["ticks"] == r["step_rows"] == r["walk_rows"] == r["frames"] == r["meta_frames"]
        assert r["frames_failed"] == r["frames_without_rows"] == r["rows_dropped"] == 0
        assert r["steps_without_frame"] == r["steps_unrecorded"] == 0
        assert r["git_revision"] and r["dirty"] is False and r["config_keys"] > 0
    assert sum(r["ticks"] for r in rows) == 16217


# ---------- 3.373.I: interventions, `via`, a cancel's reason, pose, odometry ----------

def _recorded(runner, tmp_path, name="i1", map_fn=None, robot_rows=None, scans=True):
    """`runner`'s record, opened as the brain opens it; the robot server's
    files are put in when given."""
    rec = MissionRecorder(LocalWalkStore(tmp_path), name, runner, poll_s=0.01, map_fn=map_fn,
                          grace_s=30.0).open()
    runner.record_sink = rec
    rec.start()
    d = tmp_path / name
    if scans:
        (d / "sensors").mkdir(exist_ok=True)
        (d / "sensors" / "scan.jsonl").write_text("{}\n")
    if robot_rows is not None:
        (d / "robot.jsonl").write_text("".join(json.dumps(r) + "\n" for r in robot_rows))
    return rec, d


def _close(rec, d):
    rec.stop()
    assert rec.finished.wait(10)
    trace = _lines(d / "trace.jsonl")
    assert trace[-1]["kind"] == "end"
    return (json.loads((d / "meta.json").read_text()), trace,
            [r["event"] for r in trace if r["kind"] == "intervention"])


def _held_runner():
    """A runner whose robot a person holds until `let_go()`."""
    from control.mission_runner import MissionRunner
    from robot.interface import Preempted
    from tests.conftest import mock_world_for
    from tests.test_mission_ends import _TakenOver

    class Held(_TakenOver):
        taken = True

        def look_center(self):
            if self.taken:
                raise Preempted(self.message)
            return self.inner.look_center()

    inner = fresh_mock_robot()
    body = Held(inner)
    runner = MissionRunner(body, target_object="red backpack", world=mock_world_for(inner))
    runner._camera_centred = True           # the first tick reaches a move
    return runner, body


def _until(runner, when, ticks=400):
    for _ in range(ticks):
        if when():
            return
        runner.tick()
    pytest.fail(str(runner.status()["log_tail"]))


@pytest.mark.parametrize("policy", ["frontier", "vision", "tiered"])
def test_each_step_row_holds_the_pose_and_odometry_the_tick_read(tmp_path, policy):
    """Two keys, each saying when it was read; and no request is added to a
    tick: the robot and the world are asked as often with recording off."""
    from collections import Counter
    from control.mission_runner import MissionRunner
    from tests.conftest import mock_world_for

    def run(record):
        inner = fresh_mock_robot()
        world, asked = mock_world_for(inner), Counter()

        class Counting(RecordingRobot):
            def __getattribute__(self, name):
                if name.startswith("get_"):
                    asked[name] += 1
                return super().__getattribute__(name)

        class World:
            def __getattr__(self, name):
                asked["world." + name] += 1
                return getattr(world, name)
        kw = {} if policy == "frontier" else {
            "policy": policy, "vision_fn": lambda frame: {"safest_direction": "FORWARD"}}
        runner = MissionRunner(Counting(inner), target_object="purple elephant", max_steps=20,
                               world=World(), **kw)
        out = _recorded(runner, tmp_path, f"{policy}-1") if record else None
        runner.start()
        for _ in range(6):
            runner.tick()
        seen = dict(asked)
        runner.stop()
        return out, seen

    (rec, d), on = run(True)
    _, trace, _ = _close(rec, d)
    steps = [r for r in trace if r["kind"] == "step"]
    assert len(steps) == 6
    for r in steps:
        assert set(r["odometry"]) == {"distance_m", "heading_deg", "read"}
        assert r["odometry"]["read"] == "before_decision"
        assert set(r["pose"]) == {"x_m", "y_m", "heading_deg", "map_id", "read"}
        assert r["pose"]["read"] == "after_action"
    # Before the move: the first row has driven nothing, whatever it then did.
    assert steps[0]["odometry"]["distance_m"] == 0.0
    assert steps[-1]["odometry"]["distance_m"] > 0.0
    assert on == run(False)[1]


def test_a_tick_that_read_no_pose_or_odometry_writes_null(tmp_path):
    """Never a guess, and never the last tick's: a stalled camera hands the
    agent the same frame dict again, with the old pose still on it."""
    from control.mission_runner import MissionRunner
    from tests.conftest import mock_world_for
    from world.interface import unusable_pose
    inner = fresh_mock_robot()
    world, frame = mock_world_for(inner), inner.get_camera_frame()
    real_pose, real_odo = world.get_pose, inner.get_odometry
    inner.get_camera_frame = lambda: frame
    runner = MissionRunner(inner, target_object="purple elephant", world=world)
    rec, d = _recorded(runner, tmp_path)
    runner.start()
    runner.tick()
    world.get_pose = lambda: unusable_pose()
    inner.get_odometry = lambda: {"usable": False, "distance_m": None, "heading_deg": None}
    runner.tick()

    def boom():
        raise RuntimeError("no encoders")
    inner.get_odometry = boom
    runner.tick()
    world.get_pose, inner.get_odometry = real_pose, real_odo
    runner.tick()
    runner.stop()
    _, trace, _ = _close(rec, d)
    steps = [r for r in trace if r["kind"] == "step"]
    assert [r["pose"] is None for r in steps] == [False, True, True, False]
    assert [r["odometry"] is None for r in steps] == [False, True, True, False]


def test_a_dpad_hold_and_a_cancel_are_one_row_each_and_counted(tmp_path):
    runner, body = _held_runner()
    rec, d = _recorded(runner, tmp_path, robot_rows=[])
    runner.idle = lambda s: None
    runner.start()
    _until(runner, lambda: runner.status()["paused"])
    runner._held_probe_at = 0.0             # one more probe while they still drive
    runner.tick()
    body.taken = False
    runner._held_probe_at = 0.0
    assert runner._held_tick() is True      # let go
    runner.cancel_reason = "test over"      # what POST /mission/stop sets
    runner.stop("mission loop cancelled")
    meta, trace, events = _close(rec, d)
    assert [e["kind"] for e in events] == ["dpad", "cancel"]
    hold, cancel = events
    assert hold["by"] == "twin-dpad" and hold["held_s"] >= 0 and hold["resumed"] is True
    assert hold["refusals"] == 2 and abs(hold["at"] - time.time()) < 60
    assert cancel["via"] == "brain_stop" and cancel["reason"] == "test over"
    assert meta["interventions"] == {"tilt_clear": 0, "dpad": 1, "stop": 0, "cancel": 1}
    assert meta["via"] == "brain_stop" and meta["cancel_reason"] == "test over"
    end = trace[-1]
    assert (end["via"], end["cancel_reason"], end["interventions"]) == (
        meta["via"], meta["cancel_reason"], meta["interventions"])


def test_a_mission_ended_in_a_hold_says_it_did_not_resume(tmp_path):
    runner, _ = _held_runner()
    rec, d = _recorded(runner, tmp_path)
    runner.start()
    _until(runner, lambda: runner.status()["paused"])
    runner.stop()
    meta, _, events = _close(rec, d)
    assert [(e["kind"], e.get("resumed")) for e in events] == [("dpad", False), ("cancel", None)]
    assert "cancel_reason" not in meta


def test_the_robot_servers_stop_is_a_stop_and_not_a_cancel(tmp_path):
    from control.mission_runner import MissionRunner
    from tests.conftest import mock_world_for
    from tests.test_intervention_log import _Latched
    inner = fresh_mock_robot()
    runner = MissionRunner(_Latched(inner), target_object="red backpack", world=mock_world_for(inner))
    rec, d = _recorded(runner, tmp_path)
    runner.start()
    _until(runner, lambda: not runner.is_running())
    meta, _, events = _close(rec, d)
    assert [(e["kind"], e["via"]) for e in events] == [("stop", "robot_stop")]
    assert meta["interventions"] == {"tilt_clear": 0, "dpad": 0, "stop": 1, "cancel": 0}
    assert meta["via"] == "robot_stop"


@pytest.mark.parametrize("how,outcome,via", [
    ("shutdown", "cancelled", "loop_cancelled"), ("abort", "failed", None)])
def test_an_end_no_person_made_is_no_intervention(tmp_path, how, outcome, via):
    runner = _runner()
    rec, d = _recorded(runner, tmp_path)
    runner.tick()
    if how == "shutdown":
        runner.loop_cancelled = True
        runner.stop("mission loop cancelled")
    else:
        runner.abort("hung")
    meta, trace, events = _close(rec, d)
    assert events == [] and meta["outcome"] == outcome
    assert meta["interventions"] == {"tilt_clear": 0, "dpad": 0, "stop": 0, "cancel": 0}
    assert trace[-1]["via"] == via and trace[-1]["cancel_reason"] is None


def test_a_cancel_on_the_way_home_is_a_row_and_leaves_the_outcome(tmp_path):
    runner = _runner()
    rec, d = _recorded(runner, tmp_path)
    runner.tick()
    runner._pending_end = ("found", "seen", {})
    runner._return = {"state": "returning"}
    runner.cancel_reason = "stuck"
    runner.stop("mission loop cancelled")
    meta, trace, events = _close(rec, d)
    assert [(e["kind"], e["reason"]) for e in events] == [("cancel", "stuck")]
    assert meta["outcome"] == "found" and trace[-1]["via"] is None
    assert trace[-1]["cancel_reason"] is None       # the mission itself was not canceled


def test_tilt_clears_come_from_the_robot_servers_rows(tmp_path):
    runner = _runner()
    rows = [{"wall": 5.0, "reason": "tilt", "driver": "brain", "detail": "tilt_clear in words"},
            {"wall": 9.0, "kind": "tilt_clear", "driver": "twin-dpad", "held_s": 4.0}]
    rec, d = _recorded(runner, tmp_path, robot_rows=rows)
    with (d / "robot.jsonl").open("a") as f:
        f.write('{"kind": "tilt_clear", "dri')          # a kill cut it
    runner.stop()
    meta, _, events = _close(rec, d)
    assert [e for e in events if e["kind"] == "tilt_clear"] == [
        {"kind": "tilt_clear", "at": 9.0, "by": "twin-dpad", "held_s": 4.0}]
    assert meta["interventions"]["tilt_clear"] == 1


def test_tilt_clears_are_unknown_when_the_robot_server_wrote_nothing(tmp_path):
    runner = _runner()
    rec, d = _recorded(runner, tmp_path, scans=False)
    runner.stop()
    meta, _, _ = _close(rec, d)
    assert meta["interventions"] == {"tilt_clear": None, "dpad": 0, "stop": 0, "cancel": 1}


def test_a_runner_that_keeps_no_list_has_no_count(tmp_path):
    rec, d = _recorded(FakeRunner(), tmp_path)
    meta, trace, _ = _close(rec, d)
    assert "interventions" not in meta and trace[-1]["interventions"] is None


def test_a_recorder_that_fails_never_reaches_the_hold_or_the_end():
    runner, body = _held_runner()

    class Broken:
        def note_step(self, *a):
            raise RuntimeError("disk")
        note = note_step
    runner.record_sink = Broken()
    runner.start()
    _until(runner, lambda: runner.status()["paused"])
    runner.stop()
    assert not runner.is_running() and body.stops >= 1
    assert runner.status()["outcome"] == "cancelled"


@pytest.mark.parametrize("query,want", [
    ("?reason=stuck", "stuck"), ("?reason=wrong%20place", "wrong place"),
    ("?reason=Test%20Over", "test over"), ("", None), ("?reason=", None),
    ("?reason=" + "x" * 5000, None), ("?reason=stuck&reason=other&x=1", "other")],
    ids=["stuck", "spaced", "cased", "none", "empty", "long", "twice"])
def test_a_cancels_reason_is_kept_and_never_refuses_the_stop(record_config, monkeypatch,
                                                             query, want):
    monkeypatch.delenv("MISSION_RECORD", raising=False)
    monkeypatch.delenv("MISSION_RECORD_DIR", raising=False)
    robot = RecordingRobot(fresh_mock_robot())
    app = create_app(config_path=record_config, robot_factory=lambda: robot)
    with TestClient(app) as client:
        assert client.post("/mission/start", json={"target_object": "purple elephant"}
                           ).status_code == 200
        r = client.post("/mission/stop" + query)
        assert r.status_code == 200 and "stop" in robot.calls
        st = client.get("/mission/status").json()
        meta = _finished(st)
        assert st["outcome"] == "cancelled" and st["cancel_reason"] == want
        assert (meta["via"], meta.get("cancel_reason")) == ("brain_stop", want)
        assert meta["interventions"]["cancel"] == 1
        # A later Stop ends nothing, so its reason is nobody's.
        client.post("/mission/stop?reason=unsafe")
        assert client.get("/mission/status").json()["cancel_reason"] == want


def test_the_card_knows_every_reason_that_blames_the_robot():
    from control.mission_runner import CANCEL_REASONS
    from control.walk_eval import CANCEL_BLAMES_ROBOT
    assert set(CANCEL_BLAMES_ROBOT) < set(CANCEL_REASONS)
    assert CANCEL_REASONS == ("wrong place", "stuck", "unsafe", "test over", "other")


# ---------- 3.373.I: the robot server's rows ----------

def _robot_server(tmp_path, monkeypatch, mid):
    """The robot server over the simulator, its mission open and recorded."""
    import robot.server as server
    monkeypatch.delenv("APP_SHARED_SECRET", raising=False)
    monkeypatch.setenv("MISSION_RECORD", "on")
    monkeypatch.setenv("MISSION_RECORD_DIR", str(tmp_path))
    d = tmp_path / record_name(mid)
    d.mkdir()
    (d / "meta.json").write_text(json.dumps({"unfinished": True}))
    return server.create_app(), d


def test_a_twist_the_vet_only_slowed_says_so(tmp_path, monkeypatch):
    mid = "20261222T000000.000000Z-red_backpack"
    app, d = _robot_server(tmp_path, monkeypatch, mid)
    vets = iter([(1.0, 1.0, "slowed"), (0.0, 0.0, "stopped"), (0.0, 1.0, "turn kept")])
    app.state.safety.vet_wheel_velocity = lambda *a, **k: next(vets)
    c = TestClient(app)             # no lifespan: the wheel loop does not vet too
    c.post("/autonomy/resume", headers={"x-driver": "brain", "x-mission-id": mid})
    for _ in range(3):
        r = c.post("/wheels", json={"left_rad_s": 2.0, "right_rad_s": 2.0},
                   headers={"x-driver": "brain"})
        assert r.status_code == 200, r.text
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and len(_wait_for(d / "robot.jsonl")) < 3:
        time.sleep(0.02)
    rows = _lines(d / "robot.jsonl")
    assert [(r["detail"], r["halted"]) for r in rows] == [
        ("slowed", False), ("stopped", True), ("turn kept", False)]


def test_a_persons_tilt_clear_is_a_row_with_its_seconds(tmp_path, monkeypatch):
    mid = "20261222T000000.000000Z-red_backpack"
    app, d = _robot_server(tmp_path, monkeypatch, mid)
    guard = app.state.tilt_guard
    c = TestClient(app)
    c.post("/autonomy/resume", headers={"x-driver": "brain", "x-mission-id": mid})
    assert not c.post("/safety/tilt/clear", headers={"x-driver": "twin-dpad"}).json()["cleared"]
    guard.state, guard.last_trip = "holding", {"at": guard._clock() - 3.0}
    assert c.post("/safety/tilt/clear", headers={"x-driver": "twin-dpad"}).json()["cleared"]
    rows = _wait_for(d / "robot.jsonl")
    assert len(rows) == 1                   # a clear that took nothing off is no row
    [row] = rows
    assert (row["kind"], row["driver"], row["mission"]) == ("tilt_clear", "twin-dpad", mid)
    assert 3.0 <= row["held_s"] < 10.0 and "reason" not in row


@pytest.mark.parametrize("trip", [{"at": "not a number"}, {"at": float("nan")}, "not a dict"])
def test_a_clear_that_worked_is_never_a_500_for_its_record(tmp_path, monkeypatch, trip):
    """The record's seconds are worked out after the clear took: a surprise
    there leaves them null, and the clear is still answered and counted."""
    mid = "20261222T000000.000000Z-red_backpack"
    app, d = _robot_server(tmp_path, monkeypatch, mid)
    guard = app.state.tilt_guard
    c = TestClient(app, raise_server_exceptions=False)
    c.post("/autonomy/resume", headers={"x-driver": "brain", "x-mission-id": mid})
    monkeypatch.setattr(guard, "status", lambda: {})        # its own answer is not on trial
    guard.state, guard.last_trip = "holding", trip
    r = c.post("/safety/tilt/clear", headers={"x-driver": "twin-dpad"})
    assert r.status_code == 200 and r.json()["cleared"]
    [row] = _wait_for(d / "robot.jsonl")
    assert (row["kind"], row["held_s"]) == ("tilt_clear", None)


def test_a_writer_that_cannot_start_never_reaches_the_caller(tmp_path):
    from robot.server import MissionFiles
    files = MissionFiles(tmp_path, _ScanBody(), mission_fn=lambda: None)

    def no_thread():
        raise RuntimeError("can't start new thread")
    files._start = no_thread
    files.tilt_clear("twin-dpad", 2.0)
    files.refusal("tilt", "x", "brain")
    assert files.dropped == 2


# ---------- 3.373.I review ----------

def test_a_tilt_clear_is_kept_when_refusals_fill_the_queue_or_the_file(tmp_path):
    """Lost in silence it read as `tilt_clear: 0`, a count nobody made."""
    from robot.server import MissionFiles
    mid = "20261222T000000.000000Z-red_backpack"
    d = tmp_path / record_name(mid)
    d.mkdir()
    (d / "meta.json").write_text(json.dumps({"unfinished": True}))
    (d / "robot.jsonl").write_text('{"reason": "tilt"}\n')
    files = MissionFiles(tmp_path, _ScanBody(), mission_fn=lambda: mid)
    files.RECORD_CAP_BYTES = 1              # the file is full
    real_start, files._start = files._start, lambda: None       # no writer yet
    try:
        for i in range(files.QUEUE + 5):
            files.refusal("tilt", str(i), "brain")
        files.tilt_clear("twin-dpad", 2.0)
        assert files.dropped == 6           # the oldest refusal made room
        real_start()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and len(_lines(d / "robot.jsonl")) < 2:
            time.sleep(0.02)
        assert [r.get("kind") for r in _lines(d / "robot.jsonl")] == [None, "tilt_clear"]
    finally:
        files.close()


def test_tilt_clears_are_unknown_once_the_recording_stopped(tmp_path):
    """Below the disk floor the robot server writes no rows either."""
    runner = _runner()
    rec, d = _recorded(runner, tmp_path, robot_rows=[])
    rec.stopped = "disk_floor"
    runner.stop()
    meta, _, _ = _close(rec, d)
    assert meta["interventions"] == {"tilt_clear": None, "dpad": 0, "stop": 0, "cancel": 1}


def test_a_row_is_timed_when_it_happened_not_when_it_was_written(tmp_path):
    """The card pairs a step with the robot server's refusal within 0.5 s; a
    writer held by a slow map read gave the step the wrong time."""
    now = [100.0]
    runner = FakeRunner()
    rec = MissionRecorder(LocalWalkStore(tmp_path), "t1", runner, wall=lambda: now[0]).open()
    now[0] = 101.0
    rec.note_step(_frame(), {"kind": "step", "tick": 1})
    rec.note("explore", event={"event": "escape"})
    now[0] = 109.0                          # the writer gets to them late
    rec.start()
    rec.stop()
    assert rec.finished.wait(5)
    assert [(r["kind"], r["t"]) for r in _lines(tmp_path / "t1" / "trace.jsonl")] == [
        ("start", 100.0), ("step", 101.0), ("explore", 101.0), ("end", 109.0)]


def test_i_live_run_is_pinned_with_its_failed_bar():
    """3.373.I (the desktop simulator, 2026-12-22, `f4c98b34f`): the fields
    are filled on every row; acceptance 3 (tick p90 at most 10% up) FAILED."""
    live = json.loads((EVAL / "i-live.json").read_text())
    on = [r for r in live["runs"] if r["record_on"]]
    assert len(on) == 3 and len(live["runs"]) == 6
    for r in on + [live["person"]]:
        assert r["whole"] and r["steps"] == r["with_pose"] == r["with_odometry"] > 0
        assert r["robot_rows"] == r["with_halted"] > 0
    assert live["person"]["interventions"] == {"tilt_clear": 0, "dpad": 1, "stop": 0, "cancel": 1}
    assert (live["person"]["via"], live["person"]["cancel_reason"]) == ("brain_stop", "test over")
    assert live["rise"] == pytest.approx(0.180, abs=0.001)      # the bar was 0.10: failed


def test_i_cost_against_its_base_is_pinned():
    """The same finds on the base `3d50aea5c` and the branch, six an arm:
    recording on, the branch's tick p90 is at most 10% over the base's."""
    cost = json.loads((EVAL / "i-cost.json").read_text())

    def mean(tree, on):
        p90 = [r["tick_time_s"]["p90"] for r in cost["runs"]
               if (r["tree"], r["record_on"]) == (tree, on)]
        assert len(p90) == 6
        return sum(p90) / 6
    assert all(r["outcome"] == "found" for r in cost["runs"])
    rise = mean("branch", True) / mean("base", True) - 1
    assert rise == pytest.approx(cost["branch_on_over_base_on"], abs=0.001) and rise <= 0.10


def _i_cost():
    import importlib.util
    import sys
    sys.path.insert(0, str(EVAL))
    try:
        spec = importlib.util.spec_from_file_location("i_cost", EVAL / "i_cost.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    finally:
        sys.path.remove(str(EVAL))
    return mod


def test_i_cost_paired_by_round_does_not_bound_the_cost():
    """Six rounds: the interval reaches past 10%, so they settle nothing."""
    got = _i_cost().paired(json.loads((EVAL / "i-cost.json").read_text())["runs"])
    primary = got["branch_on_over_base_on_pct"]
    assert primary["n"] == 6 and primary["mean"] == pytest.approx(5.5, abs=0.05)
    assert primary["ci95"][0] < 0 and primary["ci95"][1] > 10
    assert got["difference_of_differences_ms"]["mean"] == pytest.approx(7.3, abs=0.05)


def test_i_cost_twelve_rounds_bound_this_steps_cost():
    """The rule written before the run: the primary interval's upper end
    under 10% and its lower end not above 0 (the desktop simulator,
    2026-12-22, `a6677cd01`)."""
    cost = json.loads((EVAL / "i-cost-12.json").read_text())
    assert len(cost["runs"]) == 48 and all(r["outcome"] == "found" for r in cost["runs"])
    got = _i_cost().paired(cost["runs"])
    assert got == cost["paired"] and got["rounds"] == 12
    low, high = got["branch_on_over_base_on_pct"]["ci95"]
    assert low <= 0 and high < 10
    assert (low, high) == (-5.84, 5.44)
