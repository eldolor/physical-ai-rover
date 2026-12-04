# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
3.331.G: the tilt guard's record mode below a 2.0 cm hard limit, for the
attended edge runs (`docs/plans/ros-alignment/3.331-mujoco-rover-runbook.md`
section G; the user, 2026-12-04: "Record below 2 cm hard limit").

Criterion by criterion:
1. under the hard limit a would-be trip is counted and not acted on; at or
   over it the guard trips at the same read, with the same record, as on
   dev (unit, and every read of the pinned sweep rows);
2. set only at start (`record_at_start()`: its one-shot token is spent by
   the start, so a restart ends it), never in config nor by a route;
3. `/health`'s `tilt` carries `record` and `would_trips`;
4. a hard-limit trip still refuses every path, backs off and holds, through
   the real robot server; a quiet IMU is refused as on dev;
5. refused unless the IMU's axes are measured;
6. hardware mode only; with the key unset the sweep's answers are dev's to
   the bit (`evaluations/tilt-record-3331G/dev.json`, written by `pin.py` at
   `origin/dev` 046e6f129 before any of G's code); a would-be trip logs the
   trip's line with `record`.
"""

import importlib.util
import json
import logging
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from robot import attitude, server
from robot import tilt_guard as tg
from robot.interface import unusable_attitude
from robot.tilt_guard import BACKING, HARD_DROP_M, HOLDING, TRIP_DROP_M, WATCHING, TiltGuard
from tests.test_tilt_guard import Body, _dip_deg, _drive_then, _inner, _tip, tilt_server  # noqa: F401

EVAL = Path(__file__).resolve().parent.parent / "evaluations" / "tilt-record-3331G"
_spec = importlib.util.spec_from_file_location("tilt_record_pin_3331g", EVAL / "pin.py")
pin = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pin)


def _pair():
    """A guard as on dev and one recording, each on its own stand-in body."""
    b0, b1 = Body(), Body()
    return (b0, TiltGuard(b0, clock=b0.clock)), (b1, TiltGuard(b1, clock=b1.clock, record=True))


def _dip(b, end, drop_m):
    deg = _dip_deg(drop_m)
    b.att["pitch_deg"] = deg if end == "front" else -deg


# ---------------- 1: under the hard limit, a would-be trip ----------------

@pytest.mark.parametrize("end,direction", [("front", 1), ("rear", -1)])
def test_under_the_hard_limit_a_trip_is_counted_and_not_acted_on(end, direction):
    b, g = Body(), None
    g = TiltGuard(b, clock=b.clock, record=True)
    g.update(direction)
    _dip(b, end, 0.010)
    assert g.update(direction) == WATCHING and g.trips == 0 and g.would_trips == 1
    v = 0.3 * direction
    assert g.limit(v, 0.0) == (v, 0.0, None)                     # no refusal
    assert g.limit(0.0, 1.0) == (0.0, 1.0, None)                 # turns too
    assert g.refuses_verb() is None
    assert g.backoff_command(b.get_wheel_state()) is None        # no back-off
    w = g.last_would_trip
    assert w["record"] is True and w["end"] == end and w["drop_cm"] == pytest.approx(1.0, abs=0.01)
    assert w["would_trip"] == 1 and w["hard_limit_cm"] == 2.0
    for _ in range(5):                                           # one event, read on
        b.t += 0.05
        g.update(direction)
    assert g.would_trips == 1
    _dip(b, end, 0.0)                                            # back on the floor
    b.t += 0.05
    g.update(direction)
    _dip(b, end, 0.008)                                          # the next edge
    b.t += 0.05
    assert g.update(direction) == WATCHING and g.would_trips == 2


def test_both_ends_at_one_read_are_one_would_be_trip():
    b = Body()
    g = TiltGuard(b, clock=b.clock, record=True)
    g.update(0)
    b.att["roll_deg"] = 5.0                       # one side down: both ends' corners
    assert g.update(0) == WATCHING
    assert g.front_drop > TRIP_DROP_M and g.rear_drop > TRIP_DROP_M
    assert g.would_trips == 1 and g.last_would_trip["ends"] == ["front", "rear"]   # review


def test_a_dip_wobbling_about_the_trip_counts_once():
    """Review (both reviewers): shag or noise about 0.6 cm is one would-be
    trip; the end counts again only once its dip has fallen under half the
    trip."""
    b = Body()
    g = TiltGuard(b, clock=b.clock, record=True)
    g.update(1)
    for i, drop in enumerate((0.0062, 0.0055, 0.0064, 0.0058, 0.0063, 0.0040, 0.0061)):
        b.t = 0.05 * (i + 1)
        _dip(b, "front", drop)
        g.update(1)
    assert g.would_trips == 1
    for drop in (0.0028, 0.0065):                    # under half the trip, then the next edge
        b.t += 0.05
        _dip(b, "front", drop)
        g.update(1)
    assert g.would_trips == 2


@pytest.mark.parametrize("drop_m", [HARD_DROP_M + 0.0001, 0.025, 0.05])
@pytest.mark.parametrize("end,direction", [("front", 1), ("rear", -1)])
def test_at_or_over_the_hard_limit_it_trips_at_the_same_read_as_on_dev(drop_m, end, direction):
    (b0, dev), (b1, rec) = _pair()
    for b, g in ((b0, dev), (b1, rec)):
        g.update(direction)
        _dip(b, end, drop_m)
        b.t = 0.05
        assert g.update(direction) == BACKING
    assert rec.would_trips == 0 and rec.trips == dev.trips == 1
    assert {k: v for k, v in rec.last_trip.items() if k != "hard_limit_cm"} == dev.last_trip
    # Backing and holding as on dev, call for call.
    for pos in (0.0, -0.05 * direction, -0.20 * direction):
        b0.pos = b1.pos = pos
        for args in ((0.3, 0.0), (-0.3, 0.0), (0.0, 1.0), (-0.04 * direction, 0.0)):
            assert rec.limit(*args) == dev.limit(*args)
        assert rec.refuses_verb() == dev.refuses_verb()
        assert rec.backoff_command(b1.get_wheel_state()) == dev.backoff_command(b0.get_wheel_state())
        assert rec.state == dev.state
    assert rec.state == HOLDING
    assert rec.clear() == dev.clear()


def test_a_dip_rising_through_the_band_trips_on_the_read_it_reaches_the_limit():
    (b0, dev), (b1, rec) = _pair()
    dev.update(1)
    rec.update(1)
    for i, drop in enumerate((0.007, 0.012, 0.0199, 0.0201)):
        b1.t = 0.05 * (i + 1)
        _dip(b1, "front", drop)
        rec.update(1)
        assert rec.state == (BACKING if drop >= HARD_DROP_M else WATCHING), drop
    assert rec.would_trips == 1 and rec.trips == 1
    assert rec.last_trip["drop_cm"] == pytest.approx(2.01)


def test_a_braking_dip_dev_does_not_trip_is_no_would_be_trip():
    b = Body()
    g = TiltGuard(b, clock=b.clock, record=True)
    assert _drive_then(b, g, 0.3, 0.0, 1, "front", 0.0082) == WATCHING   # 3.276's allowance
    assert g.would_trips == 0
    b = Body()
    g = TiltGuard(b, clock=b.clock, record=True)                         # at a steady speed
    assert _drive_then(b, g, 0.3, 0.3, 1, "front", 0.0082) == WATCHING
    assert g.would_trips == 1 and g.trips == 0


def test_a_resume_under_the_limit_is_a_would_be_trip_and_over_it_trips():
    b = Body()
    g = TiltGuard(b, clock=b.clock, record=True)
    assert _drive_then(b, g, 0.3, 0.0, 1, "front", 0.0075) == WATCHING
    assert g.would_trips == 0 and g.front_allow > 0
    assert g.confirm(0.05) is None and g.state == WATCHING               # not refused
    assert g.would_trips == 1 and g.last_would_trip["resume"] is True
    assert g.last_would_trip["allow_withdrawn_cm"] > 0
    assert g.confirm(0.05) is None and g.would_trips == 1                 # the same event
    # Over the limit, confirm() trips exactly as on dev.
    (b0, dev), (b1, rec) = _pair()
    for b, g in ((b0, dev), (b1, rec)):
        _drive_then(b, g, 0.3, 0.0, 1, "front", 0.0)
        g.front_drop = 0.021                     # a reading over the limit, kept for confirm
        assert g.confirm(0.05) and g.state == BACKING
    assert {k: v for k, v in rec.last_trip.items() if k != "hard_limit_cm"} == dev.last_trip


# ---------------- 4: a quiet IMU as on dev ----------------

def test_a_quiet_imu_is_refused_as_on_dev_in_record_mode():
    (b0, dev), (b1, rec) = _pair()
    for b, g in ((b0, dev), (b1, rec)):
        g.update(1)
        b.att = unusable_attitude()
        b.t = 1.0
        g.update(1)
    for args in ((0.3, 0.5), (-0.3, 0.0), (0.0, 1.0)):
        assert rec.limit(*args) == dev.limit(*args)
    assert rec.limit(0.3, 0.5)[2].startswith("tilt_unusable")
    assert rec.unusable() and rec.confirm(0.3) is None and rec.would_trips == 0


# ---------------- 6: off is dev; the log line ----------------

def test_off_the_guard_carries_no_record_and_says_so():
    b = Body()
    g = TiltGuard(b, clock=b.clock)
    g.update(1)
    _dip(b, "front", 0.01)
    b.t = 0.05
    assert g.update(1) == BACKING
    assert "record" not in g.last_trip and "hard_limit_cm" not in g.last_trip
    st = g.status()
    assert st["record"] is False and st["would_trips"] == 0 and st["hard_drop_cm"] is None
    assert st["last_would_trip"] is None and st["record_refused"] is None


def test_a_would_be_trip_logs_the_trips_line_with_record(caplog):
    caplog.set_level(logging.WARNING, logger="robot.tilt_guard")
    (b0, dev), (b1, rec) = _pair()
    for b, g in ((b0, dev), (b1, rec)):
        g.update(1)
        _dip(b, "front", 0.01)
        b.t = 0.05
        g.update(1)
    lines = [r.getMessage() for r in caplog.records if r.name == "robot.tilt_guard"]
    assert len(lines) == 2 and all(line.startswith("tilt trip {") for line in lines)
    trip, would = (json.loads(line.split(" ", 2)[2]) for line in lines)
    assert trip == dev.last_trip and would == rec.last_would_trip
    assert set(trip) < set(would) and would["record"] is True and "record" not in trip
    assert {k: would[k] for k in trip} == trip                    # the same line, plus record


@pytest.mark.parametrize("record", [False, True])
def test_a_held_trip_logs_one_line_built_from_the_health_record(caplog, record):
    """The orchestrator's condition: one WARNING per trip event, not per
    20 Hz tick while backing off or holding; the line is the record
    `/health` serves (`status()["last_trip"]`). And one per would-be
    event over a held dip."""
    caplog.set_level(logging.WARNING, logger="robot.tilt_guard")
    b = Body()
    g = TiltGuard(b, clock=b.clock, record=record)
    g.update(1)
    _dip(b, "front", 0.025)                                      # over the hard limit
    for i in range(200):                                         # 10 s of 20 Hz ticks
        b.t = 0.05 * (i + 1)
        g.update(1)
        g.limit(0.3, 0.0)
        g.limit(-0.05, 0.0)
        g.refuses_verb()
        g.backoff_command(b.get_wheel_state())
        g.confirm(0.3)
        b.pos -= 0.002
    assert g.state == HOLDING and g.trips == 1
    lines = [r.getMessage() for r in caplog.records if r.name == "robot.tilt_guard"]
    assert len(lines) == 1, lines
    assert json.loads(lines[0].split(" ", 2)[2]) == {**g.status()["last_trip"], "held": None}
    if record:                                                   # a would-be dip held 10 s
        caplog.clear()
        g.clear()
        b.att["pitch_deg"] = 0.0
        g.update(1)
        _dip(b, "front", 0.012)
        for i in range(200):
            b.t += 0.05
            g.update(1)
            g.limit(0.3, 0.0)
        lines = [r.getMessage() for r in caplog.records if r.name == "robot.tilt_guard"]
        assert len(lines) == 1 and g.would_trips == 1
        assert json.loads(lines[0].split(" ", 2)[2]) == g.status()["last_would_trip"]


def test_the_trip_line_is_written_outside_the_guards_lock():
    """Review: a slow log write must not hold the lock the wheel loop and
    the verbs share."""
    held = []

    class Probe(logging.Handler):
        def emit(self, record):
            ok = g._lock.acquire(blocking=False)
            held.append(ok)
            if ok:
                g._lock.release()
    probe = Probe()
    log = logging.getLogger("robot.tilt_guard")
    log.addHandler(probe)
    try:
        for record in (False, True):
            b = Body()
            g = TiltGuard(b, clock=b.clock, record=record)
            g.update(1)
            _dip(b, "front", 0.01)
            b.t = 0.05
            g.update(1)
            b2 = Body()
            g = TiltGuard(b2, clock=b2.clock, record=record)
            _drive_then(b2, g, 0.3, 0.0, 1, "front", 0.0075)
            g.confirm(0.05)                                       # a resume's line
    finally:
        log.removeHandler(probe)
    assert held == [True] * 4, held


# ---------------- 2, 5, 6: set only at start ----------------

ARMED = {"ROBOT_DEPTH": "oakd"}           # the drop guard armed: its driver on, the block unset (on)


@pytest.fixture
def token(tmp_path):
    path = tmp_path / "token"
    path.write_text("abc123\n")
    return path


def test_unset_is_off_and_leaves_any_token_alone(token):
    assert tg.record_at_start("hardware", {}, str(token)) == (False, None)
    assert tg.record_at_start("hardware", {tg.RECORD_KEY: " "}, str(token)) == (False, None)
    assert token.exists()


def test_set_records_once_and_a_restart_ends_it(token, monkeypatch):
    monkeypatch.setattr(attitude, "IMU_AXES_MEASURED", True)
    env = {tg.RECORD_KEY: "abc123", **ARMED}
    assert tg.record_at_start("hardware", env, str(token)) == (True, None)
    assert not token.exists()                                     # spent by the start
    record, why = tg.record_at_start("hardware", env, str(token))  # the same drop-in, restarted
    assert record is False and "restart" in why


def test_a_token_that_does_not_match_is_refused(token, monkeypatch):
    monkeypatch.setattr(attitude, "IMU_AXES_MEASURED", True)
    record, why = tg.record_at_start("hardware", {tg.RECORD_KEY: "other", **ARMED}, str(token))
    assert record is False and "does not match" in why and not token.exists()
    token.write_text("caf\u00e9")                                 # review: never raises
    record, why = tg.record_at_start("hardware", {tg.RECORD_KEY: "abc123", **ARMED}, str(token))
    assert record is False and "does not match" in why


@pytest.mark.parametrize("depth,drop", [
    ("oakd", "off"), ("oakd", "OFF"), ("oakd", " Off "),          # as robot/factory.py reads it
    ("oakd", "evidence"), ("oakd", "Evidence"),                   # 3.249's weaker block
    ("", ""), ("", "on"), ("OAKD-x", "on"),                       # no depth driver: no drop guard
])
def test_refused_unless_the_drop_guard_is_armed(token, monkeypatch, depth, drop):
    """The user, 2026-12-04: "Require the drop guard" -- in the server too."""
    monkeypatch.setattr(attitude, "IMU_AXES_MEASURED", True)
    env = {tg.RECORD_KEY: "abc123", "ROBOT_DEPTH": depth, "ROBOT_DEPTH_DROP": drop}
    record, why = tg.record_at_start("hardware", env, str(token))
    assert record is False and "drop guard armed" in why and not token.exists()


@pytest.mark.parametrize("drop", [None, "", "on", "ON"])
def test_an_armed_drop_guard_is_on_or_unset(token, monkeypatch, drop):
    monkeypatch.setattr(attitude, "IMU_AXES_MEASURED", True)
    env = {tg.RECORD_KEY: "abc123", "ROBOT_DEPTH": "oakd",
           **({} if drop is None else {"ROBOT_DEPTH_DROP": drop})}
    assert tg.record_at_start("hardware", env, str(token)) == (True, None)


def test_the_process_environment_is_read_by_literal_name(token, monkeypatch):
    monkeypatch.setattr(attitude, "IMU_AXES_MEASURED", True)
    monkeypatch.setenv("ROBOT_TILT_RECORD", "abc123")
    monkeypatch.setenv("ROBOT_DEPTH", "oakd")
    monkeypatch.delenv("ROBOT_DEPTH_DROP", raising=False)
    assert tg.record_at_start("hardware", token_path=str(token)) == (True, None)


@pytest.mark.parametrize("mode", ["sim", "teleop", "replay"])
def test_only_in_hardware_mode(token, monkeypatch, mode):
    monkeypatch.setattr(attitude, "IMU_AXES_MEASURED", True)
    record, why = tg.record_at_start(mode, {tg.RECORD_KEY: "abc123", **ARMED}, str(token))
    assert record is False and "hardware only" in why and not token.exists()


def test_refused_unless_the_imu_axes_are_measured(token, monkeypatch):
    monkeypatch.setattr(attitude, "IMU_AXES_MEASURED", False)
    record, why = tg.record_at_start("hardware", {tg.RECORD_KEY: "abc123", **ARMED}, str(token))
    assert record is False and "axes are not measured" in why and not token.exists()


def test_never_in_config_and_never_by_a_route(tilt_server):
    root = Path(__file__).resolve().parent.parent
    for f in ("config/robot.yaml", "config/schema.py", "control/brain_config.py"):
        text = (root / f).read_text()
        assert tg.RECORD_KEY not in text and "tilt_record" not in text, f
    app, _ = tilt_server()
    tilt_routes = sorted(r.path for r in app.routes if "tilt" in getattr(r, "path", ""))
    assert tilt_routes == ["/safety/tilt/clear"]


def test_the_server_honours_the_key_in_hardware_mode_only(monkeypatch, tmp_path, tilt_server):
    """A sim server with the key and a good token: not recording, says why,
    and the token is spent all the same."""
    path = tmp_path / "token"
    path.write_text("abc123")
    monkeypatch.setattr(tg, "RECORD_TOKEN_PATH", str(path))
    monkeypatch.setattr(attitude, "IMU_AXES_MEASURED", True)
    monkeypatch.setenv(tg.RECORD_KEY, "abc123")
    app, _ = tilt_server()
    tilt = TestClient(app).get("/health").json()["tilt"]
    assert tilt["record"] is False and "hardware only" in tilt["record_refused"]
    assert not path.exists()


# ---------------- 3, 4: through the real robot server ----------------

@pytest.fixture
def recording_server(monkeypatch, tilt_server):
    """The robot server as `--tilt-record` starts it on the board: the start
    gate and the run-time drop-guard gate (tested above and below) answering
    yes -- the sim body has no OAK-D; everything else the real server."""
    monkeypatch.setattr(server, "tilt_record_at_start", lambda mode: (True, None))
    monkeypatch.setattr(server, "tilt_drop_armed", lambda robot: (True, None))
    monkeypatch.setattr(tg, "RECORD_RESUME_S", 0.0)      # armed from the first read
    return tilt_server


# ---------------- the run-time gate: the drop guard armed and fresh ----------------

class _Depth:
    def __init__(self, status):
        self.status = status

    def depth_status(self):
        if isinstance(self.status, Exception):
            raise self.status
        return self.status


@pytest.mark.parametrize("robot,why", [
    (object(), "no depth driver"),
    (_Depth(None), "no depth driver"),
    (_Depth(RuntimeError("usb")), "depth status failed"),
    (_Depth({"drop": "off", "fresh": True}), "drop guard 'off'"),
    (_Depth({"drop": "evidence", "fresh": True}), "drop guard 'evidence'"),
    (_Depth({"drop": "on", "fresh": False}), "depth stale"),
    (_Depth({"drop": "on"}), "depth stale"),
])
def test_the_drop_guard_gate_fails_closed(robot, why):
    assert tg.drop_guard_armed(robot) == (False, why)


def test_the_drop_guard_gate_passes_armed_and_fresh():
    assert tg.drop_guard_armed(_Depth({"drop": "on", "fresh": True, "frames": 9})) == (True, None)


def test_a_stale_drop_guard_suspends_record_mode_and_fresh_resumes_it(caplog):
    """The orchestrator's review: record mode only while the drop guard is
    armed and fresh, read on every update; suspended, the guard is dev's.
    Suspended at once, resumed after RECORD_RESUME_S of fresh."""
    caplog.set_level(logging.WARNING, logger="robot.tilt_guard")
    gate = {"now": (False, "depth stale")}
    b0, b1 = Body(), Body()
    dev = TiltGuard(b0, clock=b0.clock)
    rec = TiltGuard(b1, clock=b1.clock, record=True, record_gate=lambda: gate["now"])
    assert rec.status()["record_active"] is False                       # review: not yet checked
    assert rec.status()["record_suspended"] == "not checked yet"
    for b, g in ((b0, dev), (b1, rec)):
        g.update(1)
        _dip(b, "front", 0.008)                                 # in the band
        b.t = 0.05
        assert g.update(1) == BACKING                            # trips at 0.6 cm, as dev
    assert {k: v for k, v in rec.last_trip.items() if k != "record_suspended"} == dev.last_trip
    assert rec.last_trip["record_suspended"] == "depth stale"            # review: says why
    assert "hard_limit_cm" not in rec.last_trip
    st = rec.status()
    assert st["record"] is True and st["record_active"] is False
    assert st["record_suspended"] == "depth stale" and rec.would_trips == 0
    for g, b in ((dev, b0), (rec, b1)):                          # back off and hold as dev
        b.pos = -0.2
        for args in ((0.3, 0.0), (-0.04, 0.0)):
            g.limit(*args)
    assert rec.state == dev.state == HOLDING
    rec.clear()
    gate["now"] = (True, None)                                   # fresh again
    b1.t = 0.10
    rec.observe()
    b1.t = 0.10 + tg.RECORD_RESUME_S - 0.05                      # not yet resumed: dev's
    rec.observe()                                                # review: the gate read here
    assert rec.status()["record_active"] is False
    assert rec.status()["record_suspended"] == tg.RESUME_WAIT
    b1.t = 0.10 + tg.RECORD_RESUME_S
    assert rec.update(1) == WATCHING and rec.would_trips == 1   # the same dip: recorded
    assert rec.status()["record_active"] is True and rec.status()["record_suspended"] is None
    gate["now"] = (False, "depth stale")                         # stale mid-dip: dev again
    b1.t += 0.05
    assert rec.update(1) == BACKING
    lines = [r.getMessage() for r in caplog.records if "recording" in r.getMessage()]
    suspended = "tilt guard recording SUSPENDED (depth stale): it trips as always"
    assert lines == [suspended, "tilt guard recording active", suspended]   # the first one too


def test_a_flapping_drop_guard_never_resumes_record_mode():
    """Review: a camera flapping about its staleness suspends at once and
    resumes only after a full RECORD_RESUME_S of fresh."""
    states = iter([(True, None), (False, "depth stale")] * 20)
    b = Body()
    g = TiltGuard(b, clock=b.clock, record=True, record_gate=lambda: next(states))
    for i in range(40):
        b.t = 0.05 * i
        g.observe()
        assert g.status()["record_active"] is False


def test_an_older_gate_answer_never_overwrites_a_newer_one():
    """Review (both): two threads read the gate; the one that read "armed"
    first and wrote last must not turn record mode back on, nor be treated
    as recording itself."""
    b = Body()
    g = TiltGuard(b, clock=b.clock, record=True, record_gate=lambda: (True, None))
    b.t = 0.0
    g.observe()
    b.t = tg.RECORD_RESUME_S
    g.observe()
    assert g.record_active is True
    seq_old = next(g._gate_seq)                  # thread A has read "armed"...
    g._record_gate = lambda: (False, "depth stale")
    assert g._gate()[0] is False                  # ...thread B reads stale and writes
    g._record_gate = lambda: (True, None)
    with g._lock:                                 # thread A's write, replayed by hand
        assert seq_old < g._gate_seen
    g._gate_seq = iter([seq_old])                 # the next read carries A's older number
    assert g._gate()[0] is False and g.record_active is False
    # Review: an older NO still wins over a newer yes.
    g._gate_seq = iter([g._gate_seen - 1])
    g._record_gate = lambda: (False, "depth stale")
    g.record_active = True
    assert g._gate()[0] is False and g.record_active is False


def test_a_trip_while_suspended_names_the_callers_reason():
    """Review: the trip record carries the reason its own read decided on,
    not one another thread wrote since."""
    b = Body()
    g = TiltGuard(b, clock=b.clock, record=True, record_gate=lambda: (False, "depth stale"))
    g.update(1)
    g.record_suspended = None                     # another thread's write, in between
    _dip(b, "front", 0.008)
    b.t = 0.05
    real = g._gate
    g._gate = lambda: (real(), setattr(g, "record_suspended", None))[0]
    assert g.update(1) == BACKING
    assert g.last_trip["record_suspended"] == "depth stale" and "hard_limit_cm" not in g.last_trip


def test_a_drop_guard_never_armed_is_logged_once_and_each_new_reason(caplog):
    """Review: the first suspension is said, and a change of reason; the
    wait to resume and a repeated reason are not."""
    caplog.set_level(logging.WARNING, logger="robot.tilt_guard")
    answers = iter([(False, "depth stale")] * 5 + [(False, "drop guard 'off'")] * 3
                   + [(True, None), (False, "drop guard 'off'")] * 3)
    b = Body()
    g = TiltGuard(b, clock=b.clock, record=True, record_gate=lambda: next(answers))
    for i in range(14):
        b.t = 0.05 * i
        g.observe()
    lines = [r.getMessage() for r in caplog.records if "recording" in r.getMessage()]
    assert lines == ["tilt guard recording SUSPENDED (depth stale): it trips as always",
                     "tilt guard recording SUSPENDED (drop guard 'off'): it trips as always"]


def test_a_suspension_clears_the_would_be_latches():
    """Review (both): a latch set before a suspension must not swallow the
    first would-be trip after it."""
    gate = {"now": (True, None)}
    b = Body()
    g = TiltGuard(b, clock=b.clock, record=True, record_gate=lambda: gate["now"])
    g.update(1)
    b.t = tg.RECORD_RESUME_S
    g.update(1)
    _dip(b, "front", 0.009)
    b.t += 0.05
    assert g.update(1) == WATCHING and g.would_trips == 1      # latched
    gate["now"] = (False, "depth stale")
    b.t += 0.05
    g.observe()                                                # suspended: the latch goes
    gate["now"] = (True, None)
    b.t += 0.05
    g.observe()
    b.t += tg.RECORD_RESUME_S
    _dip(b, "front", 0.012)
    assert g.update(1) == WATCHING and g.would_trips == 2      # counted again


def test_a_failing_gate_suspends_record_mode():
    b = Body()

    def broken():
        raise RuntimeError("driver")
    g = TiltGuard(b, clock=b.clock, record=True, record_gate=broken)
    g.update(1)
    _dip(b, "front", 0.008)
    b.t = 0.05
    assert g.update(1) == BACKING and g.record_suspended == "record gate failed"


def test_a_resume_with_a_stale_drop_guard_is_judged_as_dev():
    gate = {"now": (False, "depth stale")}
    b = Body()
    g = TiltGuard(b, clock=b.clock, record=True, record_gate=lambda: gate["now"])
    assert _drive_then(b, g, 0.3, 0.0, 1, "front", 0.0075) == WATCHING     # the allowance
    assert "on a resume" in g.confirm(0.05) and g.state == BACKING and g.would_trips == 0


def test_the_server_suspends_record_mode_without_a_fresh_drop_guard(monkeypatch, tilt_server):
    """The real gate on the sim body (no OAK-D): suspended; a 1 cm dip trips."""
    monkeypatch.setattr(server, "tilt_record_at_start", lambda mode: (True, None))
    app, robot = tilt_server()
    c = TestClient(app)
    app.state.tilt_guard.observe()
    tilt = c.get("/health").json()["tilt"]
    assert tilt["record"] is True and tilt["record_active"] is False
    assert tilt["record_suspended"] == "no depth driver"
    assert "tilt=RECORDING SUSPENDED (no depth driver" in __import__(
        "tools.rover.test_day", fromlist=["health_line"]).health_line(json.dumps({"tilt": tilt}))
    _tip(_inner(robot), 0.010)
    w = 0.2 / 0.04
    r = c.post("/wheels", json={"left_rad_s": w, "right_rad_s": w},
               headers={"x-driver": "twin-dpad"}).json()
    assert r.get("reason") == "tilt" or "tilt" in (r.get("clamped") or ""), r
    tilt = c.get("/health").json()["tilt"]
    assert tilt["state"] in ("backing", "holding") and tilt["would_trips"] == 0
    c.post("/stop", headers={"x-driver": "twin-dpad"})


def test_health_says_recording_and_counts(recording_server):
    app, robot = recording_server()
    c = TestClient(app)
    app.state.tilt_guard.observe()
    tilt = c.get("/health").json()["tilt"]
    assert tilt["record"] is True and tilt["would_trips"] == 0 and tilt["hard_drop_cm"] == 2.0
    _tip(_inner(robot), 0.010)
    w = 0.2 / 0.04
    r = c.post("/wheels", json={"left_rad_s": w, "right_rad_s": w},
               headers={"x-driver": "twin-dpad"}).json()
    assert r["applied"]["left_rad_s"] > 0 and "tilt" not in (r.get("clamped") or ""), r
    tilt = c.get("/health").json()["tilt"]
    assert tilt["state"] == "watching" and tilt["would_trips"] == 1 and tilt["trips"] == 0
    assert tilt["last_would_trip"]["record"] is True
    c.post("/stop")


@pytest.mark.parametrize("record", [False, True])
def test_a_hard_limit_trip_refuses_every_path_as_on_dev(monkeypatch, tilt_server, record):
    """test_tilt_guard's five paths, dev's guard and the recording one, at a
    dip over the hard limit: the same answers."""
    if record:
        monkeypatch.setattr(server, "tilt_record_at_start", lambda mode: (True, None))
    w = 0.2 / 0.04
    outcomes = {}
    app, robot = tilt_server()
    c = TestClient(app)
    app.state.tilt_guard.observe()
    assert c.get("/health").json()["tilt"]["record"] is record
    _tip(_inner(robot), 0.025)
    r = c.post("/action", json={"action": "FORWARD"}, headers={"x-driver": "brain"}).json()
    outcomes["action-brain"] = r.get("reason") == "safety_distance" and "tilt" in r["detail"]
    tilt = c.get("/health").json()["tilt"]
    outcomes["tripped"] = tilt["state"] in ("backing", "holding") and tilt["trips"] == 1
    outcomes["no-would-be"] = tilt["would_trips"] == 0
    r = c.post("/wheels", json={"left_rad_s": w, "right_rad_s": w},
               headers={"x-driver": "twin-dpad"}).json()
    outcomes["wheels-dpad"] = r.get("reason") == "tilt" or (
        r.get("applied") == {"left_rad_s": 0.0, "right_rad_s": 0.0} and "tilt" in (r.get("clamped") or ""))
    r = c.post("/action", json={"action": "FORWARD"}, headers={"x-driver": "twin-dpad"}).json()
    outcomes["action-dpad"] = r.get("reason") == "safety_distance" and "tilt" in r["detail"]
    r = c.post("/action", json={"action": "LEFT"}, headers={"x-driver": "twin-dpad"}).json()
    outcomes["turn-dpad"] = r.get("reason") == "safety_distance" and "tilt" in r["detail"]
    app2, robot2 = tilt_server()
    c2 = TestClient(app2)
    app2.state.tilt_guard.observe()
    _tip(_inner(robot2), 0.025)
    r = c2.post("/wheels", json={"left_rad_s": w, "right_rad_s": w}, headers={"x-driver": "ros"}).json()
    outcomes["wheels-ros"] = (r.get("applied") == {"left_rad_s": 0.0, "right_rad_s": 0.0}
                              and "tilt" in (r.get("clamped") or ""))
    assert all(v is True for v in outcomes.values()), outcomes


def test_a_hard_limit_trip_backs_away_holds_and_clears_in_record_mode(recording_server):
    """The wheel loop on wall-clock time, recording: the trip at the hard
    limit, the server's own back-off, the hold refusing, the clear."""
    app, robot = recording_server()
    inner = _inner(robot)
    w = 0.1 / 0.04
    with TestClient(app) as c:
        c.post("/wheels", json={"left_rad_s": w, "right_rad_s": w}, headers={"x-driver": "twin-dpad"})
        time.sleep(0.3)
        pos0 = inner.get_wheel_state()["left"]["position_rad"]
        _tip(inner, 0.025)
        end = time.monotonic() + 8.0
        while time.monotonic() < end and c.get("/health").json()["tilt"]["state"] != "holding":
            c.post("/wheels", json={"left_rad_s": w, "right_rad_s": w},
                   headers={"x-driver": "twin-dpad"})
            time.sleep(0.1)
        tilt = c.get("/health").json()["tilt"]
        assert tilt["state"] == "holding" and tilt["record"] is True, tilt
        assert tilt["last_trip"]["hard_limit_cm"] == 2.0 and tilt["would_trips"] == 0
        backed = (pos0 - inner.get_wheel_state()["left"]["position_rad"]) * 0.04
        assert 0.10 <= backed <= 0.20, backed
        for driver in ("twin-dpad", "brain"):
            r = c.post("/wheels", json={"left_rad_s": w, "right_rad_s": w},
                       headers={"x-driver": driver}).json()
            assert r.get("applied") == {"left_rad_s": 0.0, "right_rad_s": 0.0} or \
                r.get("reason") in ("tilt", "preempted"), r
        r = c.post("/action", json={"action": "REVERSE"}, headers={"x-driver": "twin-dpad"}).json()
        assert r.get("reason") == "safety_distance" and "tilt" in r["detail"]
        assert c.post("/safety/tilt/clear", headers={"x-driver": "brain"}).status_code == 403
        inner.get_attitude = type(inner).get_attitude.__get__(inner)
        r = c.post("/safety/tilt/clear", headers={"x-driver": "twin-dpad"}).json()
        assert r["cleared"] and r["tilt"]["state"] == "watching" and r["tilt"]["record"] is True
        c.post("/stop")


# ---------------- 1, 6: the sweep rows ----------------

def _rows(kind):
    return [r for r in pin.ROWS if r[0] == kind]


@pytest.mark.parametrize("kind", ["run", "transition", "stair"])
def test_with_the_key_unset_every_sweep_answer_is_devs_to_the_bit(kind):
    dev = {json.dumps(d["row"]): d for d in json.loads((EVAL / "dev.json").read_text())}
    for row in _rows(kind):
        got = json.loads(json.dumps(pin.run_row(row, record=False)))
        want = dev[json.dumps(got["row"])]
        assert got == want, row


@pytest.mark.parametrize("kind", ["run", "transition", "stair"])
def test_record_mode_on_the_sweep_rows_trips_every_read_at_the_hard_limit(kind):
    """Every read with the leading end at or over 2.0 cm trips on that read
    (`missed_hard` empty); every trip is at or over it; a row with no
    would-be trip is dev's call for call; and the rows as recorded."""
    dev = {json.dumps(d["row"]): d for d in json.loads((EVAL / "dev.json").read_text())}
    recorded = {json.dumps(d["row"]): d for d in json.loads((EVAL / "record.json").read_text())}
    for row in _rows(kind):
        got = json.loads(json.dumps(pin.run_row(row, record=True)))
        key = json.dumps(got["row"])
        assert got["missed_hard"] == [], row
        if got["real_trips"]:
            assert got["trip_drop_cm"] >= 100 * HARD_DROP_M, row
        if got["would_trips"] == 0:
            assert got["trace"] == dev[key]["trace"], row
        assert got == recorded[key], row
