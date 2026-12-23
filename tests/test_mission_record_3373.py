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
