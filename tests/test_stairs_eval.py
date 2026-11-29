# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.244: the capture tool (`tools/rover/stairs_capture.py`) and the scorer
(`control/stairs_eval.py`, `perception_eval stairs`), on fakes."""

import base64
import json

import pytest

from brain.perceive import Box, Detection
from control import stairs_eval as se
from tests.test_rover_hazard_kit import _project
from tools.rover import stairs_capture as sc

GEOM = {"hazard_camera_height_m": 0.21, "hazard_camera_ahead_m": 0.04,
        "hazard_camera_mount_pitch_deg": 15.0, "hazard_camera_hfov_deg": 66.0,
        "hazard_camera_max_range_m": 1.8}


def _frame(i, tilt=-15.0):
    return {"image_base64": base64.b64encode(b"jpeg-%d" % i).decode(), "tilt_deg": tilt,
            "tilt_source": "commanded", "pan_deg": 0.0, "captured_at": 100.0 + i}


def _capture(root, meta, n, tilt=-15.0, t0=0.0, dt=0.5):
    frames = iter(_frame(i, tilt) for i in range(10_000))
    clock = iter(t0 + dt * k / 3 for k in range(100_000))      # 3 reads of the clock a frame
    return sc.capture(root, meta, frames=n, get_frame=lambda: next(frames),
                      clock=lambda: next(clock), sleep=lambda s: None)


def test_capture_writes_frames_lines_and_a_pin_that_catches_a_change(tmp_path):
    rows = _capture(tmp_path, {"session": "top-1m-+0deg-day-x", "kind": "top", "mode": "station",
                               "distance_m": 1.0, "angle_deg": 0.0, "light": "day"}, 5)
    assert len(rows) == 5 and all((tmp_path / r["file"]).exists() for r in rows)
    assert rows[0]["tilt_deg"] == -15.0 and rows[0]["kind"] == "top"
    body = sc.pin(tmp_path)
    assert len(body["frames"]) == 5 and len(body["manifest_sha256"]) == 64
    assert se.load_manifest(tmp_path)["manifest_sha256"] == body["manifest_sha256"]
    (tmp_path / rows[2]["file"]).write_bytes(b"edited")
    with pytest.raises(se.FrameSetError, match="does not match"):
        se.load_manifest(tmp_path)
    with pytest.raises(ValueError, match="changed"):
        sc.pin(tmp_path)


def test_a_frame_with_no_image_is_not_kept_and_no_manifest_is_refused(tmp_path):
    assert sc.save_frame(tmp_path, {"tilt_deg": 0.0}, {"session": "s"}, 0) is None
    with pytest.raises(se.FrameSetError, match="pin the frame set"):
        se.load_manifest(tmp_path)


def test_the_cli_parses_each_mode(tmp_path, monkeypatch):
    seen = {}

    def fake_capture(out, meta, **kw):
        seen.update(meta=meta, **kw)
        return [{}]
    monkeypatch.setattr(sc, "capture", fake_capture)
    assert sc.main(["station", "--out", str(tmp_path), "--kind", "top", "--distance-m", "0.6",
                    "--angle-deg", "-30", "--light", "night"]) == 0
    assert seen["meta"]["distance_m"] == 0.6 and seen["frames"] == 5
    assert seen["meta"]["session"].startswith("top-0.6m--30deg-night-")
    assert sc.main(["drive", "--out", str(tmp_path), "--scene", "rug", "--light", "day",
                    "--seconds", "60"]) == 0
    assert seen["meta"]["kind"] == "negative" and seen["seconds"] == 60.0


# ---------- the scorer ----------

class _Backend:
    """Answers per frame bytes: a stairs box whose bottom lands `fwd` m
    ahead of the lens, at `conf`."""

    def __init__(self, plan):
        self.plan, self.calls = plan, []

    def detect_text(self, image, classes):
        self.calls.append(tuple(classes))
        got = self.plan.get(image)
        if got is None:
            return []
        fwd, conf = got
        u, v = _project(fwd, 0.0, pitch=30.0)
        return [Detection(box=Box(u - 100, v - 80, u + 100, v), label="stairs", confidence=conf),
                Detection(box=Box(u - 10, v - 10, u + 10, v), label="shoe", confidence=0.9)]


def test_score_frame_keeps_stairs_boxes_with_their_range_and_time():
    u, v = _project(0.87, 0.0, pitch=30.0)
    got = se.score_frame(_Backend({b"x": (0.87, 0.6)}), b"x", -15.0, GEOM, ["stairs", "shoe"],
                         size_fn=lambda j: (640.0, 480.0))
    assert [b["label"] for b in got["boxes"]] == ["stairs"]
    assert got["boxes"][0]["distance_m"] == pytest.approx(0.91, abs=0.02)
    assert got["ms"] >= 0
    none = se.score_frame(_Backend({b"x": (0.87, 0.6)}), b"x", None, GEOM, ["stairs"],
                          size_fn=lambda j: (640.0, 480.0))
    assert none["boxes"][0]["distance_m"] is None


def _rec(kind, session, seq, conf=None, dist=None, mode="station", d=1.0, t=0.0, ms=50.0):
    boxes = [] if conf is None else [{"label": "stairs", "confidence": conf, "distance_m": dist}]
    return {"kind": kind, "session": session, "seq": seq, "mode": mode, "distance_m": d,
            "saved_at": t, "boxes": boxes, "ms": ms}


def test_the_report_judges_each_bar_and_says_pending_with_no_frames():
    recs = []
    for s in range(20):            # 20 top stations at 1.0 m: 19 fire on 2 of 3
        for q in range(3):
            fire = s < 19 and q < 2 or (s < 19 and q == 2)
            recs.append(_rec("top", f"top{s}", q, 0.6 if fire else 0.1, 1.13 if fire else None))
    rep = se.report({"records": recs, "house": True, "host": {"jetson": False}}, 0.35)
    assert rep["H1"]["stations"] == 20 and rep["H1"]["stations_fired"] == 19
    assert rep["bars"]["H1"] == "met"                  # 95 % and 95 % of frames
    assert rep["bars"]["H2"] == "pending" and rep["bars"]["H4"] == "pending"
    assert rep["bars"]["H3"] == "pending (not the Jetson)"
    assert rep["bars"]["H5"] == "met" and rep["H5"]["frames"] == 57
    # A 1.5 m station is not an H1 station.
    recs.append(_rec("top", "far", 0, 0.1, None, d=1.5))
    assert se.report({"records": recs}, 0.35)["H1"]["stations"] == 20
    # One more miss: 19 of 21 is under 95 %.
    recs += [_rec("top", "miss", q, 0.1) for q in range(3)]
    assert se.report({"records": recs}, 0.35)["bars"]["H1"] == "FAILED"


def test_false_stops_merge_within_five_seconds_and_rate_per_ten_minutes():
    rows = [_rec("negative", "neg", i, 0.5 if i in (10, 11, 12, 400) else 0.1, 1.0,
                 mode="drive", t=i * 0.5) for i in range(1200)]          # 10 minutes at 2 Hz
    assert se.stops(rows, 0.35) == 2
    rep = se.report({"records": rows}, 0.35)
    assert rep["H2"]["stops"] == 2 and rep["H2"]["per_10min"] == pytest.approx(2.0, abs=0.01)
    assert rep["bars"]["H2"] == "FAILED"
    assert se.report({"records": rows}, 0.6)["bars"]["H2"] == "met"
    # An unplaced box (no floor contact) is not a stop: the brain marks nothing on it.
    rows2 = [_rec("negative", "n2", i, 0.9, None, mode="drive", t=i) for i in range(10)]
    assert se.stops(rows2, 0.35) == 0


def test_latency_is_judged_on_the_jetson_only_and_the_pilot_is_labelled():
    recs = [_rec("top", "a", i, 0.6, 1.1, ms=100.0 + i) for i in range(100)]
    rep = se.report({"records": recs, "host": {"jetson": True}}, 0.35)
    assert rep["H3"]["p90_ms"] == 189.0 and rep["bars"]["H3"] == "FAILED"
    pilot = se.report({"records": recs, "house": False, "source": "public"}, 0.35)
    assert all("NOT THE HOUSE" in v for v in pilot["bars"].values())
    assert "NOT THE HOUSE" in se._format(pilot)


def test_run_reads_the_pinned_set_and_skips_untilted_frames(tmp_path):
    rows = _capture(tmp_path, {"session": "top-a", "kind": "top", "mode": "station",
                               "distance_m": 1.0, "angle_deg": 0, "light": "day"}, 3)
    _capture(tmp_path, {"session": "neg-a", "kind": "negative", "mode": "drive",
                        "scene": "rug", "light": "day"}, 2, tilt=None)
    sc.pin(tmp_path)
    plan = {(tmp_path / r["file"]).read_bytes(): (0.87, 0.6) for r in rows}
    saved = se.run(tmp_path, _Backend(plan), GEOM, size_fn=lambda j: (640.0, 480.0))
    assert len(saved["records"]) == 5 and saved["house"] is True
    assert sum(1 for r in saved["records"] if r.get("skipped")) == 2
    assert set(saved["classes"]) >= {"stairs", "shoe"}          # the brain's one call
    rep = se.report(json.loads(json.dumps(saved)), 0.35)
    assert rep["H1"]["stations_fired"] == 1


def test_perception_eval_hands_stairs_to_the_stairs_scorer(monkeypatch):
    from control import perception_eval
    got = {}
    monkeypatch.setattr(se, "main", lambda argv: got.setdefault("argv", argv) and 0)
    perception_eval.main(["stairs", "report", "x.json"])
    assert got["argv"] == ["report", "x.json"]


def test_a_run_with_errored_frames_is_invalid_not_a_miss():
    """Found on the pilot's first run: every frame raised in the text
    encoder and the report read 0 % recall and no false stops."""
    recs = [_rec("top", "a", i, 0.6, 1.1) for i in range(3)]
    recs.append({**_rec("negative", "n", 0, mode="drive"), "skipped": "error: text encoder failed"})
    rep = se.report({"records": recs}, 0.35)
    assert rep["errors"] == 1 and all(v.startswith("INVALID") for v in rep["bars"].values())
    assert se.report({"records": recs[:3]}, 0.35)["errors"] == 0


def test_station_capture_gives_up_when_no_frame_comes(tmp_path):
    import httpx

    def dead():
        raise httpx.ConnectError("refused")
    rows = sc.capture(tmp_path, {"session": "s"}, frames=5, get_frame=dead, sleep=lambda s: None)
    assert rows == []


def test_h5_counts_only_the_bar_distances():
    recs = [_rec("top", "a", 0, 0.6, 1.13), _rec("top", "b", 0, 0.6, 3.0, d=1.5)]
    assert se.report({"records": recs}, 0.35)["H5"] == {"frames": 1, "within": 1}


def test_a_frame_is_never_overwritten_and_the_rate_must_be_positive(tmp_path):
    sc.save_frame(tmp_path, _frame(0), {"session": "s"}, 0)
    with pytest.raises(FileExistsError):
        sc.save_frame(tmp_path, _frame(1), {"session": "s"}, 0)
    with pytest.raises(SystemExit):
        sc.main(["drive", "--out", str(tmp_path), "--scene", "rug", "--light", "day",
                 "--seconds", "1", "--rate-hz", "0"])


def test_a_collision_or_a_nan_rate_is_refused_cleanly(tmp_path, monkeypatch):
    def clash(*a, **k):
        raise FileExistsError("x.jpg exists")
    monkeypatch.setattr(sc, "capture", clash)
    assert sc.main(["drive", "--out", str(tmp_path), "--scene", "rug", "--light", "day",
                    "--seconds", "1"]) == 1
    with pytest.raises(SystemExit):
        sc.main(["drive", "--out", str(tmp_path), "--scene", "rug", "--light", "day",
                 "--seconds", "1", "--rate-hz", "nan"])
