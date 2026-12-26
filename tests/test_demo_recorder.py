# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""PLAN-ros-alignment.md 3.335.B: the teleop demonstration recorder
(robot/demo_recorder.py) and its export (tools/demo_export.py).

The criteria's numbers come from tests/demo_record_sweep.py on the fake body
(SIM_MOTOR_BOARD=fake, SIM_LIDAR=fake); these tests pin the behaviour each
criterion rests on, in process.
"""

import base64
import io
import json
import threading
import time
from pathlib import Path

import pytest
import yaml
from fastapi import HTTPException
from fastapi.testclient import TestClient

from robot import demo_recorder as dr
from robot.server import create_app
from tools import demo_export

REPO = Path(__file__).resolve().parent.parent


def _jpeg(w=32, h=24, shade=128) -> str:
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (w, h), (shade, shade, shade)).save(buf, format="JPEG")
    return base64.b64encode(buf.getvalue()).decode()


def _wait(cond, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cond():
            return True
        time.sleep(0.02)
    return cond()


def _threads():
    return [t for t in threading.enumerate() if t.name == "demo-recorder" and t.is_alive()]


def _config(tmp_path, **demo) -> str:
    raw = yaml.safe_load((REPO / "config" / "robot.yaml").read_text())
    raw["demo"] = {**raw.get("demo", {}), **demo}
    p = tmp_path / "robot.yaml"
    p.write_text(yaml.safe_dump(raw))
    return str(p)


def _all_samples(root):
    out = []
    for ep in dr.episodes(root):
        out.extend(dr.read_episode(ep)["samples"])
    return out


# ---- criterion 1: off is off ------------------------------------------------
def test_c1_off_writes_nothing_and_samples_nothing(tmp_path, monkeypatch):
    demos = tmp_path / "demos"
    monkeypatch.setenv("DEMO_DIR", str(demos))
    monkeypatch.delenv("DEMO_RECORD", raising=False)
    with TestClient(create_app()) as c:
        for action in ("FORWARD", "LEFT", "RIGHT", "REVERSE", "STOP"):
            c.post("/action", json={"action": action}, headers={"x-driver": "twin-dpad"})
        assert _threads() == []
    assert not demos.exists()


def test_c1_on_samples_and_writes(tmp_path, monkeypatch):
    """The other half, red before the recorder existed: on, its thread runs
    and an episode lands under DEMO_DIR."""
    demos = tmp_path / "demos"
    monkeypatch.setenv("DEMO_DIR", str(demos))
    monkeypatch.setenv("DEMO_RECORD", "1")
    with TestClient(create_app(_config(tmp_path, pause_s=0.4, rate_hz=10.0))) as c:
        assert len(_threads()) == 1
        c.post("/action", json={"action": "LEFT"}, headers={"x-driver": "twin-dpad"})
        assert _wait(lambda: any(dr.episodes(demos)))
    assert _threads() == []


# ---- criterion 2: every command, once, with its fate -------------------------
def test_c2_every_person_command_once_with_the_answer(tmp_path, monkeypatch):
    demos = tmp_path / "demos"
    monkeypatch.setenv("DEMO_DIR", str(demos))
    monkeypatch.setenv("DEMO_RECORD", "1")
    sent = []
    with TestClient(create_app(_config(tmp_path, pause_s=0.5, rate_hz=10.0))) as c:
        for action in ["FORWARD", "LEFT", "FORWARD", "RIGHT", "REVERSE", "FORWARD",
                       "FORWARD", "FORWARD", "FORWARD", "STOP", "LEFT"]:
            r = c.post("/action", json={"action": action, "speed": 50, "duration": 0.5},
                       headers={"x-driver": "twin-dpad"})
            sent.append((action, r.json()))
        r = c.post("/stop", headers={"x-driver": "twin-dpad"})
        sent.append(("STOP", r.json()))
        r = c.post("/action", json={"action": "JUMP"}, headers={"x-driver": "twin-dpad"})
        assert r.status_code == 400           # the route refused it: noted as `error`
        sent.append(("JUMP", {"executed": None, "http_status": 400}))
        r = c.post("/action", json={"action": "LEFT", "speed": "fast"},
                   headers={"x-driver": "twin-dpad"})
        assert r.status_code == 422           # never reached the route: nothing to note
        assert _wait(lambda: any(dr.read_episode(e)["meta"].get("ended")
                                 for e in dr.episodes(demos)), timeout=10)
    samples = _all_samples(demos)
    cmds = [c for s in samples for c in s["commands"]]
    assert [c["action"] for c in cmds] == [a for a, _ in sent]
    assert len({c["seq"] for c in cmds}) == len(cmds)
    for c, (_, answer) in zip(cmds, sent):
        if "http_status" in answer:
            assert c["fate"] == "error" and c["outcome"]["http_status"] == 400
            continue
        assert c["outcome"]["executed"] == answer["executed"]
        assert c["outcome"].get("reason") == answer.get("reason")
        assert c["fate"] == dr.fate(answer)
    verbs = [c for c in cmds if c["kind"] == "verb" and c["action"] != "STOP" and c["outcome"].get("executed")]
    assert verbs and all(isinstance(c.get("verb_seq"), int) for c in verbs)


def test_c2_a_refused_move_is_kept_as_refused(tmp_path, monkeypatch):
    """A refused command is a label too: 'a person tried this here'."""
    demos = tmp_path / "demos"
    monkeypatch.setenv("DEMO_DIR", str(demos))
    monkeypatch.setenv("DEMO_RECORD", "1")
    with TestClient(create_app(_config(tmp_path, pause_s=0.4, rate_hz=10.0))) as c:
        answers = []
        for _ in range(40):          # into the wall ahead until the veto says no
            a = c.post("/action", json={"action": "FORWARD", "speed": 60, "duration": 1.0},
                       headers={"x-driver": "twin-dpad"}).json()
            answers.append(a)
            if not a["executed"]:
                break
        assert not answers[-1]["executed"]
    cmds = [c for s in _all_samples(demos) for c in s["commands"]]
    assert len(cmds) == len(answers)
    assert cmds[-1]["fate"] == "refused"
    assert cmds[-1]["outcome"]["reason"] == answers[-1]["reason"]


def test_shutdown_ends_the_open_episode(tmp_path, monkeypatch):
    demos = tmp_path / "demos"
    monkeypatch.setenv("DEMO_DIR", str(demos))
    monkeypatch.setenv("DEMO_RECORD", "1")
    with TestClient(create_app(_config(tmp_path, pause_s=60.0, rate_hz=10.0))) as c:
        c.post("/action", json={"action": "LEFT"}, headers={"x-driver": "twin-dpad"})
        assert _wait(lambda: any(dr.episodes(demos)))
    (ep,) = dr.episodes(demos)
    got = dr.read_episode(ep)
    assert got["meta"]["ended"] == "shutdown" and not got["unfinished"]
    # A sample can be taken before the route answers: the command is in force
    # from arrival and listed once, in the sample after the answer.
    assert got["samples"][0]["command"]["action"] == "LEFT"
    assert [c["action"] for x in got["samples"] for c in x["commands"]] == ["LEFT"]


def test_the_brain_alone_opens_no_episode(tmp_path, monkeypatch):
    demos = tmp_path / "demos"
    monkeypatch.setenv("DEMO_DIR", str(demos))
    monkeypatch.setenv("DEMO_RECORD", "1")
    with TestClient(create_app(_config(tmp_path, pause_s=0.3, rate_hz=10.0,
                                       lead_in_s=0.5))) as c:
        for _ in range(3):
            c.post("/action", json={"action": "LEFT"}, headers={"x-driver": "brain"})
        time.sleep(0.8)
    assert dr.episodes(demos) == []


# ---- the recorder alone, on fake streams ---------------------------------------
class Streams:
    def __init__(self):
        self.calls = 0
        self.frame_fails = set()

    def frame(self):
        self.calls += 1
        if self.calls in self.frame_fails:
            raise HTTPException(status_code=503, detail="camera stalled")
        return {"image_base64": _jpeg(shade=self.calls % 250), "media_type": "image/jpeg"}

    @staticmethod
    def scan():
        return {"usable": True, "angle_min_deg": -180.0, "angle_increment_deg": 1.0,
                "ranges_m": [1.0] * 359 + [None], "stamp_unix": time.time(),
                "stamp_source": "capture"}

    @staticmethod
    def depth():
        return {"rows": 1, "cols": 3, "zones": [50, 60, 70], "path": {"veto_cm": 55.0}}

    @staticmethod
    def odometry():
        return {"usable": True, "distance_m": 1.5, "heading_deg": 10.0}

    def table(self):
        return {"frame": self.frame, "scan": self.scan, "depth": self.depth,
                "odometry": self.odometry}


def _recorder(tmp_path, **cfg):
    settings = {**dr.DEFAULTS, "record": True, "dir": str(tmp_path / "demos"),
                "rate_hz": 20.0, "pause_s": 0.3, "lead_in_s": 1.0, "min_free_mb": 0, **cfg}
    return dr.DemoRecorder(settings, house="starter_house")


class Req:
    def __init__(self, **body):
        self.body = body

    def model_dump(self):
        return dict(self.body)


def _send(rec, driver, action="FORWARD", outcome=None):
    @rec.watch("verb")
    def route(req, x_driver=""):
        dr.annotate(verb_seq=7)
        return outcome if outcome is not None else {"executed": True, "driver": x_driver}
    return route(req=Req(action=action, speed=50), x_driver=driver)


def _closed(root):
    return [dr.read_episode(e) for e in dr.episodes(root)
            if "ended" in json.loads((e / dr.META).read_text())]


def test_c7_a_missing_stream_is_marked_never_filled(tmp_path):
    s = Streams()
    s.frame_fails = {2, 3}
    rec = _recorder(tmp_path)
    rec.start(s.table())
    try:
        _send(rec, "twin-dpad")
        assert _wait(lambda: _closed(tmp_path / "demos"))
    finally:
        rec.close()
    (ep,) = _closed(tmp_path / "demos")
    gaps = [x for x in ep["samples"] if "frame" in x["missing"]]
    assert gaps, "the stalled camera must show"
    for x in gaps:
        assert x["frame"]["missing"].startswith("error: camera stalled")
        assert "file" not in x["frame"]
    files = [x["frame"]["file"] for x in ep["samples"] if "file" in x["frame"]]
    assert len(files) == len(set(files)) == ep["meta"]["frames"]
    ok = ep["samples"][0]
    assert ok["scan"]["src"] == "capture" and ok["odometry"]["src"] == "read"
    assert set(ok["scan"]) >= {"mono", "wall", "a0", "da", "r", "usable"}    # 3.373's shape
    (cmd,) = [c for x in ep["samples"] for c in x["commands"]]
    assert cmd["verb_seq"] == 7 and cmd["fate"] == "executed"


def test_the_autonomous_lead_in_heads_a_takeover(tmp_path):
    """Step A1: the brain's approach and the person's correction, one
    episode, labelled by driver."""
    s = Streams()
    rec = _recorder(tmp_path, lead_in_s=2.0)
    rec.start(s.table())
    try:
        for _ in range(3):
            _send(rec, "brain")
            time.sleep(0.1)
        _send(rec, "twin-dpad", action="LEFT")
        assert _wait(lambda: _closed(tmp_path / "demos"))
    finally:
        rec.close()
    (ep,) = _closed(tmp_path / "demos")
    drivers = [c["driver"] for x in ep["samples"] for c in x["commands"]]
    assert drivers == ["brain", "brain", "brain", "twin-dpad"]
    assert ep["meta"]["drivers"] == {"brain": 3, "twin-dpad": 1}
    assert [x["seq"] for x in ep["samples"]] == list(range(len(ep["samples"])))


def test_c6_below_the_floor_no_episode_starts(tmp_path, monkeypatch):
    monkeypatch.setattr(dr, "free_mb", lambda path: 100.0)
    rec = _recorder(tmp_path, min_free_mb=2000)
    rec.start(Streams().table())
    try:
        _send(rec, "twin-dpad")
        assert _wait(lambda: rec.counts["refused_low_disk"] == 1)
    finally:
        rec.close()
    assert dr.episodes(tmp_path / "demos") == [] and rec.low_disk


def test_c6_an_episode_ends_cleanly_at_the_floor(tmp_path, monkeypatch):
    free = {"mb": 5000.0}
    monkeypatch.setattr(dr, "free_mb", lambda path: free["mb"])
    monkeypatch.setattr(dr, "FREE_CHECK_S", 0.05)
    rec = _recorder(tmp_path, min_free_mb=2000, pause_s=30.0)
    rec.start(Streams().table())
    try:
        _send(rec, "twin-dpad")
        assert _wait(lambda: any(dr.episodes(tmp_path / "demos")))
        time.sleep(0.2)
        free["mb"] = 1500.0
        assert _wait(lambda: _closed(tmp_path / "demos"))
    finally:
        rec.close()
    (ep,) = _closed(tmp_path / "demos")
    assert ep["meta"]["ended"] == "low_disk" and ep["samples"]


def test_watch_notes_the_outermost_call_once_and_errors_too(tmp_path):
    rec = _recorder(tmp_path)

    @rec.watch("stop")
    def stop(x_driver=""):
        return {"executed": True}

    @rec.watch("verb")
    def action(req, x_driver=""):
        if req.body["action"] == "STOP":
            return stop(x_driver)
        raise HTTPException(status_code=400, detail="bad")

    action(req=Req(action="STOP"), x_driver="twin-dpad")
    with pytest.raises(HTTPException):
        action(req=Req(action="SPIN"), x_driver="twin-dpad")
    stop(x_driver="")
    notes = rec._pending
    assert [(n["kind"], n["action"]) for n in notes] == [
        ("verb", "STOP"), ("verb", "SPIN"), ("stop", "STOP")]
    assert notes[1]["outcome"] == {"http_status": 400, "detail": "bad"}
    assert dr.fate(notes[1]["outcome"]) == "error"
    assert notes[2]["driver"] == "unknown"           # unnamed ranks as a person
    dr.annotate(verb_seq=1)                          # nothing watched: a no-op


@pytest.mark.parametrize("outcome, fate", [
    ({"executed": False, "reason": "safety_distance"}, "refused"),
    ({"executed": True, "result": {"done": 0.1, "ended": "clamped"}}, "clamped"),
    ({"executed": True, "clamped": "forward_clearance"}, "clamped"),
    ({"executed": True, "speed_cap": {"cap_m_s": 0.2}}, "clamped"),
    ({"executed": True, "result": {"ended": "complete"}}, "executed"),
    ({"executed": True, "clamped": None}, "executed"),
    (None, "error"),
])
def test_fate(outcome, fate):
    assert dr.fate(outcome) == fate


def test_c5_a_cut_last_line_is_skipped(tmp_path):
    ep = tmp_path / "ep"
    ep.mkdir()
    (ep / dr.META).write_text(json.dumps({"episode": "ep"}))
    (ep / dr.SAMPLES).write_text('{"seq": 0}\n{"seq": 1}\n{"seq": 2, "fra')
    got = dr.read_episode(ep)
    assert [s["seq"] for s in got["samples"]] == [0, 1]
    assert got["cut_last"] and got["bad_inner"] == 0 and got["unfinished"]
    (ep / dr.SAMPLES).write_text('{"seq": 0}\nnot json\n{"seq": 2}\n')
    assert dr.read_episode(ep)["bad_inner"] == 1


def test_settings(monkeypatch):
    monkeypatch.delenv("DEMO_RECORD", raising=False)
    monkeypatch.delenv("DEMO_DIR", raising=False)
    assert dr.settings({})["record"] is False
    assert dr.settings({"demo": {"record": True}})["record"] is True
    monkeypatch.setenv("DEMO_RECORD", "0")
    assert dr.settings({"demo": {"record": True}})["record"] is False
    monkeypatch.setenv("DEMO_RECORD", "yes")
    with pytest.raises(ValueError):
        dr.settings({})
    monkeypatch.setenv("DEMO_RECORD", "")
    monkeypatch.setenv("DEMO_DIR", "/x")
    assert dr.settings({})["dir"] == "/x"
    with pytest.raises(ValueError):
        dr.settings({"demo": {"rate_hz": 0}})


def test_the_schema_knows_the_demo_block():
    from config.schema import ConfigError, from_dict
    from_dict({"demo": {"record": True, "rate_hz": 5.0}})
    with pytest.raises(ConfigError):
        from_dict({"demo": {"recrd": True}})


# ---- criterion 8: the export ----------------------------------------------------
def _three_episodes(tmp_path):
    root = tmp_path / "demos"
    for n in range(3):
        rec = _recorder(tmp_path)
        rec.start(Streams().table())
        try:
            _send(rec, "brain") if n == 1 else None
            _send(rec, "twin-dpad", action=["FORWARD", "LEFT", "RIGHT"][n])
            assert _wait(lambda: len(_closed(root)) == n + 1)
        finally:
            rec.close()
        time.sleep(1.05)        # one name a second: no "-1" suffix needed, but none hurts
    return dr.episodes(root)


def test_c8_the_rows_the_export_builds(tmp_path):
    (ep,) = [_three_episodes(tmp_path)[0]]
    b = demo_export.build_episode(ep, 0, 0)
    assert b["length"] > 0 and b["image_shape"] == [24, 32, 3]
    r = b["rows"][0]
    assert r["action"][:5] == [1.0, 0.0, 0.0, 0.0, 0.0] and r["action.driver"] == 1
    assert len(r["observation.scan"]) == demo_export.SCAN_BINS
    assert r["observation.state"] == [1.5, 10.0, 55.0]
    ts = [x["timestamp"] for x in b["rows"]]
    assert ts == [round(i / 5.0, 6) for i in range(len(ts))]      # LeRobot's grid
    real = [x["observation.time_s"] for x in b["rows"]]
    assert real == sorted(real) and real[0] == 0.0


def test_c8_the_export_loads(tmp_path):
    pq = pytest.importorskip("pyarrow.parquet")
    eps = _three_episodes(tmp_path)
    out = tmp_path / "dataset"
    info = demo_export.export(eps, out)
    assert info["total_episodes"] == 3
    frames = 0
    for e in range(3):
        t = pq.read_table(out / "data" / "chunk-000" / f"episode_{e:06d}.parquet").to_pylist()
        frames += len(t)
        assert all(len(r["action"]) == len(demo_export.ACTION_NAMES) for r in t)
        assert all(len(r["observation.state"]) == len(demo_export.STATE_NAMES) for r in t)
        ts = [r["timestamp"] for r in t]
        assert all(b > a for a, b in zip(ts, ts[1:]))
        assert {r["episode_index"] for r in t} == {e}
        assert t[0]["observation.images.front"]["bytes"][:2] == b"\xff\xd8"   # a JPEG
    assert frames == info["total_frames"]
    lines = (out / "meta" / "episodes.jsonl").read_text().splitlines()
    assert sum(json.loads(x)["length"] for x in lines) == frames


# ---- review fixes (code-review, 2026-12-12) ----------------------------------------
def test_a_running_verb_is_the_command_in_force(tmp_path):
    """A sample taken while a verb runs shows that verb, `running`; it is
    listed in `commands` once, after it ended, with its answer."""
    rec = _recorder(tmp_path, rate_hz=20.0)
    rec.start(Streams().table())

    @rec.watch("verb")
    def slow(req, x_driver=""):
        time.sleep(0.4)
        return {"executed": True}

    try:
        slow(req=Req(action="FORWARD", speed=50), x_driver="twin-dpad")
        assert _wait(lambda: _closed(tmp_path / "demos"))
    finally:
        rec.close()
    (ep,) = _closed(tmp_path / "demos")
    running = [x for x in ep["samples"] if x["command"].get("running")]
    assert len(running) >= 4, "0.4 s of a verb at 20 Hz"
    assert all(x["command"]["action"] == "FORWARD" and not x["commands"] for x in running)
    listed = [c for x in ep["samples"] for c in x["commands"]]
    assert len(listed) == 1 and listed[0]["fate"] == "executed"
    assert listed[0]["ended_mono"] - listed[0]["mono"] >= 0.39


def test_a_move_noted_as_an_episode_closes_opens_the_next(tmp_path):
    rec = _recorder(tmp_path)
    rec._episode = object.__new__(dr.Episode)       # stands for an open episode
    rec._episode.close = lambda reason, wall: {"episode": "x"}
    rec._episode.name, rec._episode.samples = "x", 0
    rec._episode.commands = rec._episode.bytes = 0
    rec._pending.append({"kind": "verb", "action": "LEFT", "driver": "twin-dpad"})
    rec._close("pause")
    assert rec._open_wanted


def test_the_servers_own_stop_is_not_a_person(tmp_path):
    rec = _recorder(tmp_path)

    @rec.watch("stop")
    def stop(x_driver=""):
        return {"executed": True}

    stop(x_driver="server-shutdown")
    assert not dr.is_person("server-shutdown") and rec._last_person == float("-inf")
    assert rec._last_auto == float("-inf")


def test_a_battery_capped_speed_is_kept_as_clamped():
    row = dr._command_row({"seq": 1, "kind": "verb", "driver": "twin-dpad", "mono": 1.0,
                           "wall": 2.0, "ended_mono": 1.5, "action": "FORWARD",
                           "speed": 30, "asked_speed": 80, "outcome": {"executed": True}})
    assert row["fate"] == "clamped" and row["speed"] == 30 and row["asked_speed"] == 80


def test_a_failed_write_is_counted_once_and_backs_off(tmp_path, monkeypatch):
    """Thermos 1-2: a failed line is never queued again (its fsync may have
    landed it), and the recorder backs off instead of reopening at once."""
    monkeypatch.setattr(dr, "ERROR_BACKOFF_S", 0.3)
    rec = _recorder(tmp_path, pause_s=0.5)
    real = dr.Episode.append
    calls = {"n": 0}

    def flaky(self, sample):
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError("EIO")
        return real(self, sample)

    monkeypatch.setattr(dr.Episode, "append", flaky)
    rec.start(Streams().table())
    try:
        _send(rec, "twin-dpad")
        assert _wait(lambda: rec.counts["errors"] == 1)
        time.sleep(0.4)                      # past the back-off
        _send(rec, "twin-dpad", action="LEFT")
        assert _wait(lambda: len(_closed(tmp_path / "demos")) >= 2)
    finally:
        rec.close()
    cmds = [c["action"] for e in _closed(tmp_path / "demos") for x in e["samples"]
            for c in x["commands"]]
    assert "LEFT" in cmds and len(cmds) == len(set(cmds))
    assert len(cmds) + rec.counts["commands_unwritten"] == 2
    assert rec.counts["errors"] == 1 and len(dr.episodes(tmp_path / "demos")) == 2


def test_a_write_that_always_fails_does_not_spin(tmp_path, monkeypatch):
    monkeypatch.setattr(dr.Episode, "append", lambda self, sample: (_ for _ in ()).throw(
        OSError("read-only file system")))
    rec = _recorder(tmp_path)
    rec.start(Streams().table())
    try:
        for _ in range(10):
            _send(rec, "twin-dpad")
            time.sleep(0.05)
        time.sleep(0.5)
    finally:
        rec.close()
    assert rec.counts["errors"] == 1, "one failure, then the back-off"
    assert len(dr.episodes(tmp_path / "demos")) == 1


def test_a_non_finite_reading_is_written_as_null(tmp_path):
    s = Streams()
    s.odometry = lambda: {"usable": True, "distance_m": float("nan"), "heading_deg": float("inf")}
    rec = _recorder(tmp_path)
    rec.start({**s.table(), "odometry": s.odometry})
    try:
        _send(rec, "twin-dpad")
        assert _wait(lambda: _closed(tmp_path / "demos"))
    finally:
        rec.close()
    (ep,) = _closed(tmp_path / "demos")
    assert rec.counts["errors"] == 0
    assert ep["samples"][0]["odometry"]["distance_m"] is None


def test_only_moves_open_an_episode_or_keep_a_lead_in():
    def n(kind, driver, **kw):
        return {"kind": kind, "driver": driver, **kw}
    assert dr.opens_episode(n("verb", "twin-dpad", action="LEFT"))
    assert not dr.opens_episode(n("verb", "twin-dpad", action="LOOK_STEP"))
    assert not dr.opens_episode(n("verb", "twin-dpad", action="STOP"))
    assert not dr.opens_episode(n("wheels", "twin-dpad", left_rad_s=0.0, right_rad_s=0.0))
    assert not dr.is_move(n("wheels", "ros", left_rad_s=0.0, right_rad_s=0.0))
    from robot.server import BODY_MOVES
    assert dr.MOVES == BODY_MOVES


def test_idle_ros_twists_keep_no_lead_in(tmp_path):
    rec = _recorder(tmp_path)

    @rec.watch("wheels")
    def wheels(req, x_driver=""):
        return {"executed": True}

    wheels(req=Req(left_rad_s=0.0, right_rad_s=0.0), x_driver="ros")
    assert rec._last_auto == float("-inf")
    wheels(req=Req(left_rad_s=1.0, right_rad_s=1.0), x_driver="ros")
    assert rec._last_auto > 0


def test_the_export_refuses_a_file_and_dedupes(tmp_path):
    (ep,) = [_three_episodes(tmp_path)[0]]
    f = tmp_path / "a-file"
    f.write_text("x")
    with pytest.raises(SystemExit):
        demo_export.export([ep], f)
    b = demo_export.build_episode(ep, 0, 0)
    info_rows = b["length"]
    pytest.importorskip("pyarrow")
    info = demo_export.export([ep, ep], tmp_path / "ds")
    assert info["total_episodes"] == 1 and info["total_frames"] == info_rows


def test_a_hold_keeps_autonomys_commands_for_the_lead_in(tmp_path, monkeypatch):
    monkeypatch.setattr(dr, "free_mb", lambda path: 100.0)
    rec = _recorder(tmp_path, min_free_mb=2000, lead_in_s=5.0)
    rec.start(Streams().table())
    try:
        _send(rec, "twin-dpad")
        assert _wait(lambda: rec.counts["refused_low_disk"] == 1)
        _send(rec, "brain")
        _send(rec, "twin-dpad", action="STOP")      # counted when it ends, in the hold
        _send(rec, "twin-dpad", action="LEFT")
        assert rec.counts["commands_while_low_disk"] == 3
        assert _wait(lambda: any(c["driver"] == "brain"
                                 for x, _ in list(rec._lead) for c in x["commands"]))
        kept = [c["driver"] for x, _ in list(rec._lead) for c in x["commands"]]
    finally:
        rec.close()
    assert kept == ["brain"]
    assert rec.counts["lead_commands_trimmed"] >= 1          # counted at shutdown


def test_a_person_verb_running_when_the_hold_began_is_kept(tmp_path):
    rec = _recorder(tmp_path)

    @rec.watch("verb")
    def verb(req, x_driver=""):
        with rec._lock:
            rec._hold(rec.clock() + 0.01, "error")     # the hold starts mid-verb
        time.sleep(0.05)                               # and has ended when it returns
        return {"executed": True}

    verb(req=Req(action="FORWARD"), x_driver="twin-dpad")
    # It ended after the hold: queued as any command, never lost.
    assert rec.counts["commands_while_error"] == 0
    assert [n["action"] for n in rec._pending] == ["FORWARD"]


def test_a_person_verb_ending_inside_a_hold_is_counted(tmp_path):
    rec = _recorder(tmp_path)

    @rec.watch("verb")
    def verb(req, x_driver=""):
        with rec._lock:
            rec._hold(rec.clock() + 5.0, "error")
        return {"executed": True}

    verb(req=Req(action="FORWARD"), x_driver="twin-dpad")
    assert rec.counts["commands_while_error"] == 1 and rec._pending == []


def test_after_close_the_routes_pass_straight_through(tmp_path):
    rec = _recorder(tmp_path)
    rec.close()
    _send(rec, "twin-dpad")
    assert rec._pending == [] and rec._in_force is None


def test_a_failed_export_into_an_empty_directory_leaves_it_empty(tmp_path, monkeypatch):
    pytest.importorskip("pyarrow")
    eps = _three_episodes(tmp_path)
    out = tmp_path / "ds"
    out.mkdir()
    real = demo_export.build_episode
    calls = {"n": 0}

    def second_fails(*a, **k):
        calls["n"] += 1
        if calls["n"] == 2:
            raise SystemExit("frames differ")
        return real(*a, **k)

    monkeypatch.setattr(demo_export, "build_episode", second_fails)
    with pytest.raises(SystemExit):
        demo_export.export(eps, out)
    assert out.is_dir() and list(out.iterdir()) == []


def test_a_camera_step_never_hides_the_command_in_force(tmp_path):
    rec = _recorder(tmp_path)

    @rec.watch("wheels")
    def wheels(req, x_driver=""):
        return {"executed": True}

    @rec.watch("verb")
    def look(req, x_driver=""):
        return {"executed": True}

    wheels(req=Req(left_rad_s=2.0, right_rad_s=2.0), x_driver="twin-dpad")
    look(req=Req(action="LOOK_STEP", angle=10), x_driver="twin-dpad")
    assert rec._in_force["kind"] == "wheels"


def test_collapsed_counts_by_seq():
    s = {"command": {"seq": 5, "kind": "wheels", "left_rad_s": 1.0, "right_rad_s": 1.0,
                     "fate": "executed", "age_s": 0.1, "driver": "twin-dpad"},
         "commands": [{"seq": 5, "kind": "wheels", "driver": "twin-dpad"}]}
    chosen, source = demo_export.choose_action(s)
    assert source == 2 and chosen["seq"] == 5


def test_a_failed_start_closes_cleanly(tmp_path, monkeypatch):
    rec = _recorder(tmp_path)

    def refuse(self):
        raise RuntimeError("can't start new thread")

    monkeypatch.setattr(threading.Thread, "start", refuse)
    with pytest.raises(RuntimeError):
        rec.start(Streams().table())
    monkeypatch.undo()
    rec.close()                                  # never joins the unstarted thread
    _send(rec, "twin-dpad")
    assert rec._pending == [] and rec.counts["start_failed"] == 1
