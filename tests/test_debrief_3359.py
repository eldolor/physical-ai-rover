# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.359: the end-of-mission debrief (control/debrief.py) -- criteria D1-D8
and D10 of docs/plans/ros-alignment/3.359-mission-debrief.md."""

import base64
import time
import io
import json
import logging
import math
import statistics
import threading

import pytest

from brain.perceive import FrameReportedPipeline, Perception
from brain.tiered import TieredVision
from brain import what_i_saw as saw
from control import admin_prices
from control import debrief as db
from control.mission_runner import (
    BLOCKED, CANCELLED, FAILED, FOUND, OUT_OF_BUDGET, MissionRunner)
from sim.mock_robot import MockRobot
from tests.conftest import mock_world_for
from tests.test_bearing_turns import CLEAR_STARTS, GOAL, TARGET, _build, _quiet_cloud


@pytest.fixture(autouse=True)
def _quiet_logs():
    logging.disable(logging.WARNING)
    yield
    logging.disable(logging.NOTSET)


# ---------- scripted steps (D3, D4, D5, D8) ----------

class _Step:
    def __init__(self, action="FORWARD", executed=True, scene=None, frame=None):
        self.action, self.executed = action, executed
        self.scene, self.frame = scene or {}, frame or {}


def _jpeg(color=(200, 30, 30)) -> str:
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (64, 48), color).save(buf, "JPEG")
    return base64.b64encode(buf.getvalue()).decode()


def _step(p=None, status=None, synth=False, label=TARGET, cloud=None, local=None,
          seq=None, image=None, action="FORWARD", executed=True, models=None):
    # As `Perception.as_dict()` says it: a crop past the gate is `best`
    # (detected); one under it leaves `best` empty (absent) and its P only in
    # `best_probability` (3.359).
    passed = p is not None and p >= 0.8
    perception = {"status": status or ("detected" if passed else "absent"),
                  "match_probability": p if passed else None,
                  "label": label if passed else None,
                  "best_probability": p, "best_label": label if p is not None else None,
                  "synthesised": synth, "bearing_deg": 4.0 if passed else None,
                  "box_share": 0.1 if passed else None}
    tier = {"cloud_called": cloud is not None, "trigger": cloud,
            "models": models if models is not None else
            {"detector": "yoloe-11s-seg.pt", "scorer": "RN50"},
            "local_landed": {"answer": local} if local else None}
    frame = {"metadata": {"seq": seq}} if seq is not None else {}
    if image:
        frame["image_base64"] = image
    return _Step(action, executed, {"_perception": perception, "_tier": tier}, frame)


def _answer(trigger, visible, action="FORWARD", model="us.anthropic.claude-opus-4-5-20251101-v1:0",
            usage=None, asked_seq=None, reasoning="looks like it"):
    reply = {"target_visible": visible, "reasoning": reasoning, "model_id": model}
    if usage:
        reply["usage"] = usage
    return {"trigger": trigger, "asked_seq": asked_seq, "verdict": None,
            "action": action, "reply": reply}


def _feed(rec, steps, t0=0.0, dt=1.0):
    t = t0
    for s in steps:
        t += dt
        rec.step(s, t)
    return t


def test_d3_the_peak_and_the_near_misses_best_first_with_why_each_ended():
    rec = db.DebriefRecorder(target=TARGET, job="find", policy="tiered")
    img = _jpeg()
    steps = [
        _step(None),
        # episode 1: under the gate throughout -> below_gate
        _step(0.30, seq=1), _step(0.45, seq=2, image=img), _step(None),
        # episode 2: passes the gate, the local VLM says no -> local_no
        _step(0.85, seq=4, image=img), _step(0.90, seq=5, local="no", image=img), _step(None),
        # episode 3: passes the gate, the cloud asked and says no -> cloud_no
        _step(0.82, seq=7, cloud="candidate_sighting"), _step(0.88, seq=8, image=img), _step(None),
        # episode 4: passes the gate and leaves the view unasked -> lost
        _step(0.81, seq=10), _step(None),
        # episode 5: the find, at the mission's peak
        _step(0.70, seq=12), _step(0.97, seq=13, image=img), _step(0.95, seq=14),
    ]
    for i, s in enumerate(steps):
        rec.step(s, float(i + 1))
        if i == 7:   # the cloud's no lands on the frame after it was asked
            rec.cloud([_answer("candidate_sighting", False, asked_seq=7)])
    rec.found(15.0)
    d = rec.build(outcome=FOUND, end_reason="found", elapsed_s=15.0,
                  tier_stats={"cloud_calls": 1})
    f = d["funnel"]
    assert f["source"] == db.MODEL_SOURCE
    assert f["models"] == {"detector": "yoloe-11s-seg.pt", "scorer": "RN50"}
    assert f["peak"]["peak_p"] == 0.97 and f["peak"]["step"] == 14
    assert f["peak"]["ended"] == db.FOUND_HERE and f["peak"]["label"] == TARGET
    assert f["sightings"] == 5
    assert f["frames"] == len(steps) and f["with_candidate"] == 10
    assert f["passed_gate"] == 7
    misses = d["near_misses"]
    assert [m["peak_p"] for m in misses] == [0.9, 0.88, 0.81]
    assert [m["ended"] for m in misses] == [db.LOCAL_NO, db.CLOUD_NO, db.LOST]
    assert d["found"]["peak_p"] == 0.97
    # The frames cited are the kept episodes' peaks, at most four.
    names = [n for n, _ in rec.frames()]
    assert names and all(n.startswith("debrief/") for n in names) and len(names) <= 4
    assert misses[0]["frame"] in names


def test_d3_below_the_gate_only_is_said_so():
    rec = db.DebriefRecorder(target=TARGET)
    _feed(rec, [_step(0.2), _step(0.4), _step(None)])
    d = rec.build(outcome=OUT_OF_BUDGET, end_reason="x", elapsed_s=3)
    assert d["near_misses"][0]["ended"] == db.BELOW_GATE
    assert d["near_misses"][0]["peak_p"] == 0.4
    assert d["found"] is None


def test_d4_synthesised_perception_is_labelled_and_claims_no_score():
    rec = db.DebriefRecorder(target=TARGET)
    _feed(rec, [_step(1.0, synth=True), _step(1.0, synth=True), _step(None, synth=True)])
    d = rec.build(outcome=OUT_OF_BUDGET, end_reason="x", elapsed_s=3)
    f = d["funnel"]
    assert f["source"] == db.SIM_SOURCE
    assert "models" not in f and f["peak"] is None
    assert all("peak_p" not in m for m in d["near_misses"])


def test_d4_a_policy_with_no_perception_has_no_funnel():
    rec = db.DebriefRecorder(target=TARGET, policy="vision")
    _feed(rec, [_Step(), _Step()])
    d = rec.build(outcome=OUT_OF_BUDGET, end_reason="x", elapsed_s=2, vision_cloud_calls=2)
    assert d["funnel"] is None
    assert d["headline"]["cloud_calls"] == 2


def test_d5_cost_is_measured_where_the_reply_carried_tokens():
    rec = db.DebriefRecorder(target=TARGET)
    rec.step(_step(None, cloud="mission_start"), 1.0)
    rec.cloud([_answer("mission_start", False, usage={"input_tokens": 2000, "output_tokens": 100})])
    rec.step(_step(None, cloud="cold_search"), 2.0)
    rec.cloud([_answer("cold_search", False, usage=None)])
    rec.step(_step(None), 3.0)
    d = rec.build(outcome=OUT_OF_BUDGET, end_reason="x", elapsed_s=3,
                  tier_stats={"cloud_calls": 3})
    c = d["headline"]["cost"]
    assert c["measured_calls"] == 1 and c["estimated_calls"] == 2
    assert c["label"] == "estimate" and not c["model_assumed"]
    # Opus 4.5 at this account's rates (config/models.json): 5.5 / 27.5 per Mtok.
    measured = (2000 * 5.5 + 100 * 27.5) / 1e6
    # The defaults, not literals: 3.382 raised the output one to 130 (Opus 5.5's
    # median with its thinking).
    est = 2 * (admin_prices.DEFAULT_TOKENS_IN * 5.5 + admin_prices.DEFAULT_TOKENS_OUT * 27.5) / 1e6
    assert c["usd"] == pytest.approx(measured + est, abs=1e-4)


def test_d5_all_measured_reads_measured():
    rec = db.DebriefRecorder(target=TARGET)
    rec.step(_step(None, cloud="mission_start"), 1.0)
    rec.cloud([_answer("mission_start", False, usage={"input_tokens": 1000, "output_tokens": 50})])
    rec.step(_step(None), 2.0)
    c = rec.build(outcome=OUT_OF_BUDGET, end_reason="x", elapsed_s=2,
                  tier_stats={"cloud_calls": 1})["headline"]["cost"]
    assert c["label"] == "measured" and c["estimated_calls"] == 0


def test_d5_a_model_with_no_price_reads_price_unknown_never_a_guess():
    rec = db.DebriefRecorder(target=TARGET)
    rec.step(_step(None, cloud="mission_start"), 1.0)
    rec.cloud([_answer("mission_start", False, model="some.unpriced-model",
                       usage={"input_tokens": 1000, "output_tokens": 50})])
    rec.step(_step(None), 2.0)
    c = rec.build(outcome=OUT_OF_BUDGET, end_reason="x", elapsed_s=2,
                  tier_stats={"cloud_calls": 1})["headline"]["cost"]
    assert c["usd"] is None and c["label"] == "price unknown"


def test_the_ledger_pairs_each_answer_with_what_the_local_tier_saw_when_asked():
    rec = db.DebriefRecorder(target=TARGET)
    # Asked and answered on one frame: the runner hands the answer in just
    # before it notes the step.
    rec.cloud([_answer("candidate_sighting", True, action="LEFT")])
    rec.step(_step(0.86, cloud="candidate_sighting", action="LEFT"), 1.0)
    rec.step(_step(0.9, action="LEFT"), 2.0)
    rec.step(_step(None, cloud="cold_search"), 3.0)
    rec.cloud([_answer("cold_search", False, action="RIGHT")])
    rec.step(_step(None, action="FORWARD"), 4.0)
    d = rec.build(outcome=OUT_OF_BUDGET, end_reason="x", elapsed_s=4,
                  tier_stats={"cloud_calls": 2})
    rows = d["escalations"]["ledger"]
    assert [(r["step"], r["trigger"], r["local_status"], r["cloud_said"]) for r in rows] == [
        (1, "candidate_sighting", "detected", "visible"),
        (3, "cold_search", "absent", "not_visible")]
    assert rows[0]["local_p"] == 0.86
    assert [r["followed"] for r in rows] == [True, False]
    assert d["escalations"]["agreement"] == {"local_yes/cloud_yes": 1, "local_no/cloud_no": 1}
    assert d["escalations"]["answered"] == 2 and d["escalations"]["unanswered"] == 0


def test_d8_a_long_mission_stays_within_its_bounds():
    rec = db.DebriefRecorder(target=TARGET, job="survey", explores=True)
    img = _jpeg()
    long_reason = "x" * 2000
    t = 0.0
    for i in range(2000):
        t += 1.0
        p = (0.3 + (i % 7) / 10) if i % 3 else None
        trig = "cold_search" if i % 10 == 0 else None
        rec.step(_step(p, seq=i, cloud=trig, image=img if p else None), t)
        if trig:
            rec.cloud([_answer(trig, False, reasoning=long_reason,
                               usage={"input_tokens": 1800, "output_tokens": 90})])
        rec.coverage_sample(t, i * 0.01, i * 0.02)
        rec.spend(db.DRIVING, t)
    d = rec.build(outcome=OUT_OF_BUDGET, end_reason="x" * 5000, elapsed_s=t,
                  tier_stats={"cloud_calls": 200},
                  inventory=[{"label": f"thing{i}", "belief": 0.9, "looks": 3, "room": "r"}
                             for i in range(12)])
    assert db.size_of(d) <= db.DEBRIEF_MAX_BYTES
    assert len(rec.frames()) <= 4
    assert d["escalations"]["answered"] == 200
    assert d["headline"]["cost"]["measured_calls"] == 200     # past the row cap, still priced
    assert len(d["survey"]["coverage_curve"]) <= db.MAX_COVERAGE


def test_time_buckets_add_up_to_the_ticks():
    rec = db.DebriefRecorder()
    rec.start(0.0)
    rec.spend(db.DRIVING, 2.0)
    rec.spend(db.TURNING, 3.0)
    rec.spend(db.BLOCKED, 3.5)
    d = rec.build(outcome=OUT_OF_BUDGET, end_reason="x", elapsed_s=3.5)
    assert d["time"]["buckets_s"] == {"driving": 2.0, "turning": 1.0, "blocked": 0.5}
    assert d["time"]["buckets_sum_s"] == 3.5


@pytest.mark.parametrize("action,executed,explores,bucket", [
    ("FORWARD", True, False, db.DRIVING), ("REVERSE", True, False, db.DRIVING),
    ("LEFT", True, False, db.TURNING), ("FORWARD", False, False, db.BLOCKED),
    ("WAIT", True, False, db.WAITING), ("WAIT", True, True, db.NAVIGATING)])
def test_bucket_for(action, executed, explores, bucket):
    assert db.bucket_for(action, executed, explores) == bucket


# ---------- the report store (D1's saved half) ----------

def test_d1_the_store_keeps_a_debrief_beside_its_report_and_never_alone(tmp_path):
    store = saw.ReportStore(tmp_path)
    raw = base64.b64decode(_jpeg())
    # No report saved: a lone debrief would be a directory nothing lists.
    with pytest.raises(saw.ReportRefused):
        store.attach_debrief("m0", {"headline": {"outcome": "found"}})
    assert not (tmp_path / "m0").exists()
    store.save("m1", {"outcome": "found", "job": "find"})
    store.attach_debrief("m1", {"headline": {"outcome": "found"}}, [("debrief/0.jpg", raw)])
    got = store.get("m1")
    assert got["outcome"] == "found" and got["debrief"]["headline"]["outcome"] == "found"
    assert store.image("m1", "debrief/0.jpg")[:3] == b"\xff\xd8\xff"
    # A later save of the same id keeps it.
    store.save("m1", {"outcome": "found", "job": "find", "note": "again"})
    assert store.get("m1")["debrief"]["headline"]["outcome"] == "found"
    store.save("m2", {"outcome": "exhausted", "job": "survey"})
    assert store.get("m2")["debrief"] is None
    store.attach_debrief("m2", {"headline": {"outcome": "exhausted"}})
    assert store.get("m2")["debrief"]["headline"]["outcome"] == "exhausted"
    assert [r["mission_id"] for r in store.list()] == ["m2", "m1"]


def test_d8_the_store_refuses_an_oversized_debrief_and_odd_frame_names(tmp_path):
    store = saw.ReportStore(tmp_path)
    with pytest.raises(saw.ReportRefused):
        store.attach_debrief("m1", {"x": "y" * (saw.DEBRIEF_MAX_BYTES + 10)})
    raw = base64.b64decode(_jpeg())
    store.save("m1", {"outcome": "found", "job": "find"})
    store.attach_debrief("m1", {"ok": 1}, [("../evil.jpg", raw), ("debrief/9.jpg", raw)])
    assert not (tmp_path / "evil.jpg").exists()
    with pytest.raises(saw.ReportRefused):
        store.image("m1", "debrief/../report.json")


def test_d1_the_writer_writes_the_debrief_after_the_report(tmp_path):
    w = saw.ReportWriter(saw.ReportStore(tmp_path))
    assert w.submit("m1", {"outcome": "found"})
    assert w.submit_debrief("m1", {"headline": {"outcome": "found"}})
    assert w.flush()
    assert w.store.get("m1")["debrief"]["headline"]["outcome"] == "found"


def test_the_writer_makes_room_for_a_debrief_rather_than_dropping_it(tmp_path, monkeypatch):
    """Thermos 3: two items a mission share a two-slot queue; the debrief,
    on its own thread, waits behind a slow write instead of being lost."""
    gate = threading.Event()
    store = saw.ReportStore(tmp_path)
    real = store.save
    monkeypatch.setattr(store, "save", lambda *a: (gate.wait(5), real(*a)))
    w = saw.ReportWriter(store)
    assert w.submit("m1", {"outcome": "found"})
    end = time.monotonic() + 5
    while w._q.qsize() and time.monotonic() < end:     # the writer holds m1
        time.sleep(0.01)
    assert w.submit("m2", {"outcome": "found"}) and w.submit("m3", {"outcome": "found"})
    assert not w.submit("m4", {"outcome": "found"})     # full: a report is never waited for
    threading.Timer(0.3, gate.set).start()
    assert w.submit_debrief("m3", {"headline": {"outcome": "found"}})
    assert w.flush()
    assert w.store.get("m3")["debrief"]["headline"]["outcome"] == "found"


def test_write_debrief_waits_for_the_reports_hand(tmp_path):
    """Thermos 4: the report's hand-off thread runs first, so the debrief
    finds its directory."""
    from control import brain_server
    w = saw.ReportWriter(saw.ReportStore(tmp_path))
    hand = threading.Thread(target=lambda: (time.sleep(0.3), w.submit("m1", {"outcome": "found"})))
    hand.start()
    brain_server._write_debrief(lambda: w, {"hand": hand}, "m1", {"headline": {"outcome": "found"}}, [])
    assert w.flush()
    assert w.store.get("m1")["debrief"]["headline"]["outcome"] == "found" and w.failed == 0


def test_a_simulated_frame_never_puts_a_score_in_the_ledger():
    """Thermos 1: the sim's P is no model's; it stays out of `local_p`."""
    rec = db.DebriefRecorder(target=TARGET)
    rec.step(_step(1.0, synth=True, cloud="target_seen"), 1.0)
    rec.cloud([_answer("target_seen", False)])
    rec.step(_step(None, synth=True), 2.0)
    d = rec.build(outcome=OUT_OF_BUDGET, end_reason="x", elapsed_s=3)
    rows = d["escalations"]["ledger"]
    assert rows and all(r["local_p"] is None for r in rows)


def test_a_crop_under_the_sighting_floor_is_not_a_sighting():
    """Thermos 6: any object's crop is not the target."""
    rec = db.DebriefRecorder(target=TARGET)
    rec.step(_step(db.SIGHTING_FLOOR / 2), 1.0)
    rec.step(_step(None), 2.0)
    d = rec.build(outcome=OUT_OF_BUDGET, end_reason="x", elapsed_s=2)
    assert d["funnel"]["with_candidate"] == 0 and d["near_misses"] == []


def test_a_nan_in_the_policys_counters_never_costs_the_debrief():
    rec = db.DebriefRecorder(target=TARGET)
    rec.step(_step(None), 1.0)
    d = rec.build(outcome=OUT_OF_BUDGET, end_reason="x", elapsed_s=1,
                  tier_stats={"cloud_ms": float("nan"), "frames_per_call": float("inf")})
    assert d["escalations"]["cloud_ms"] is None
    assert db.size_of(d) <= db.DEBRIEF_MAX_BYTES


# ---------- real missions through MissionRunner (D1, D2, D6, D7) ----------

def _disagreeing_cloud(frame):
    scene = _quiet_cloud(frame)
    scene["_navigate"] = {**scene.get("_navigate", {}), "target_visible": False}
    return scene


def _mission(start, cloud=_quiet_cloud, max_steps=60, pipeline=None, stop_after=None,
             vision_fn=None):
    x, y, off = start
    grid = _build()
    grid.x, grid.y = x, y
    grid.theta = math.atan2(GOAL[1] - y, GOAL[0] - x) + math.radians(off)
    robot = MockRobot(grid, render=False)
    tier = vision_fn or TieredVision(pipeline or FrameReportedPipeline(TARGET), cloud,
                                     steer_on_sight=True, hold_goal=True)
    runner = MissionRunner(robot, target_object=TARGET, max_steps=max_steps,
                           policy="tiered", vision_fn=tier, world=mock_world_for(robot))
    saved = []
    runner.debrief_sink = lambda d, frames: saved.append((d, frames))
    runner.start()
    n = 0
    while runner.tick():
        n += 1
        if stop_after is not None and n >= stop_after:
            runner.stop("stopped by operator")
    assert runner.debrief_done.wait(5)
    return runner, tier, saved


def _sweep_starts():
    extra = [(x, y, off) for (x, y) in ((12.5, 4.5), (13.5, 4.5)) for off in (-45, 0, 15, 45)]
    starts = list(CLEAR_STARTS) + extra
    assert len(starts) == 20
    return starts


SWEEP = _sweep_starts()


@pytest.fixture(scope="module")
def sweep():
    out = []
    for i, start in enumerate(SWEEP):
        cloud = _disagreeing_cloud if i % 5 == 4 else _quiet_cloud
        runner, tier, saved = _mission(start, cloud=cloud)
        out.append((start, runner, tier, saved))
    return out


def test_d2_the_counts_agree_with_the_counters_on_every_mission(sweep):
    outcomes = set()
    for start, runner, tier, saved in sweep:
        st = runner.status()
        d = st["debrief"]
        outcomes.add(st["outcome"])
        stats = tier.stats.as_dict()
        perceived = sum(1 for s in runner.agent.history
                        if isinstance(getattr(s, "scene", None), dict) and s.scene.get("_perception"))
        f, e = d["funnel"], d["escalations"]
        assert d["headline"]["steps"] == len(runner.agent.history), start
        assert f["frames"] == perceived, start
        assert f["cloud_asked"] == stats["cloud_calls"], start
        assert e["answered"] + e["unanswered"] == stats["cloud_calls"], start
        assert e["unanswered"] == 0, (start, e)
        assert e["local_to_cloud"]["arrival"] == stats["escalations"], start
        assert saved and saved[0][0] is d
    assert FOUND in outcomes and outcomes - {FOUND}, outcomes


def test_d6_the_time_buckets_add_up_to_the_elapsed_time(sweep):
    for start, runner, tier, saved in sweep:
        t = runner.status()["debrief"]["time"]
        assert t["elapsed_s"] > 0, start
        assert abs(t["buckets_sum_s"] - t["elapsed_s"]) <= 0.05 * t["elapsed_s"] + 0.1, (start, t)


@pytest.mark.timing      # 3.421: a micro-benchmark (3.255 class B); in ready's serial pass
def test_d7_the_recorder_costs_the_tick_nothing_it_can_feel(sweep):
    samples = [runner.status()["debrief"]["recorder_ms"] for _, runner, _, _ in sweep]
    p50 = statistics.median(s["p50"] for s in samples)
    p99 = max(s["p99"] for s in samples)
    assert p50 <= 1.0 and p99 <= 5.0, (p50, p99)


def test_d7_a_recorder_that_raises_changes_nothing(monkeypatch):
    base, _, _ = _mission(CLEAR_STARTS[0])
    want = base.status()

    def boom(*a, **k):
        raise RuntimeError("debrief broken")
    for name in ("step", "cloud", "spend", "vision_wall", "odometry", "coverage_sample",
                 "found", "build"):
        monkeypatch.setattr(db.DebriefRecorder, name, boom)
    broken, _, saved = _mission(CLEAR_STARTS[0])
    got = broken.status()
    assert got["outcome"] == want["outcome"]
    assert got["step"] == want["step"]
    assert got["debrief"] is None and not saved


@pytest.mark.parametrize("kind", ["found", "out_of_budget", "cancelled", "blocked", "failed"])
def test_d1_every_end_has_a_debrief(kind):
    start = CLEAR_STARTS[0]
    if kind == "found":
        runner, _, _ = _mission(start)
        want = FOUND
    elif kind == "out_of_budget":
        runner, _, _ = _mission(start, max_steps=3)
        want = OUT_OF_BUDGET
    elif kind == "cancelled":
        runner, _, _ = _mission(start, stop_after=3)
        want = CANCELLED
    elif kind == "blocked":
        runner, _, _ = _mission(start, cloud=_disagreeing_cloud)
        want = BLOCKED
    else:
        def broken(frame):
            raise ValueError("no vision")
        runner, _, _ = _mission(start, vision_fn=broken)
        want = FAILED
    st = runner.status()
    assert st["outcome"] == want, (st["outcome"], st["end_reason"])
    d = st["debrief"]
    assert d is not None and d["headline"]["outcome"] == want
    assert d["headline"]["steps"] == len(runner.agent.history)


# ---------- D10: a real camera's frames get the real funnel ----------

class _RealLookingPipeline:
    """The simulator's geometry, relabelled as a model's output: what a
    mission on a recorded walk's frames (a real camera, the real models)
    hands the debrief -- `synthesised` False, scores below 1, a detector."""

    def __init__(self):
        self.inner = FrameReportedPipeline(TARGET)
        self.detector = self.inner.detector
        self.n = 0

    def perceive(self, frame):
        got = self.inner.perceive(frame)
        self.n += 1
        got.synthesised = False
        if got.best is not None:
            # A score that climbs as the robot closes in, as CLIP's does.
            got.best.scores = ()
            object.__setattr__(got.best, "similarity", 0.3)
        return got


def test_d10_a_real_cameras_frames_get_the_models_funnel():
    pipe = _RealLookingPipeline()
    runner, tier, saved = _mission(CLEAR_STARTS[0], pipeline=pipe)
    d = runner.status()["debrief"]
    f = d["funnel"]
    assert f["source"] == db.MODEL_SOURCE
    assert f["peak"] is not None and "peak_p" in f["peak"]
    assert isinstance(f["models"], dict)


def test_d5_a_surveys_room_labels_are_cloud_calls_too():
    rec = db.DebriefRecorder(job="survey", explores=True)
    rec.step(_Step("WAIT"), 1.0)
    d = rec.build(outcome="exhausted", end_reason="x", elapsed_s=1, room_label_calls=6)
    c = d["headline"]["cost"]
    assert d["headline"]["cloud_calls"] == 6
    assert c["room_label_calls"] == 6 and c["estimated_calls"] == 6
    assert c["label"] == "estimate" and c["usd"] > 0


# ---------- review round 1 (code-review) ----------

def test_review_a_real_absent_frame_with_crops_is_a_below_gate_sighting():
    from brain.perceive import ABSENT, Box, Candidate, Detection
    crop = Candidate(detection=Detection(label="slipper", confidence=0.5, box=Box(0, 0, 10, 10)),
                     similarity=0.30, best_distractor=0.29)
    d = Perception(status=ABSENT, candidates=[crop]).as_dict()
    assert d["match_probability"] is None and 0 < d["best_probability"] < 0.8
    assert d["best_label"] == "slipper"
    rec = db.DebriefRecorder(target="slippers")
    rec.step(_Step(scene={"_perception": {**d, "synthesised": False}, "_tier": {}}), 1.0)
    rec.step(_step(None), 2.0)
    got = rec.build(outcome=OUT_OF_BUDGET, end_reason="x", elapsed_s=2)
    assert got["funnel"]["with_candidate"] == 1 and got["funnel"]["passed_gate"] == 0
    assert got["near_misses"][0]["ended"] == db.BELOW_GATE
    assert got["near_misses"][0]["label"] == "slipper"


def test_review_the_find_is_kept_and_cited_even_below_four_better_sightings():
    rec = db.DebriefRecorder(target=TARGET)
    img = _jpeg()
    steps = []
    for p in (0.92, 0.93, 0.94, 0.95):
        steps += [_step(p, image=img), _step(None)]
    steps += [_step(0.85, image=img)]
    _feed(rec, steps)
    rec.found(20.0)
    d = rec.build(outcome=FOUND, end_reason="x", elapsed_s=20)
    assert d["found"] is not None and d["found"]["peak_p"] == 0.85
    assert d["found"]["frame"] is not None
    assert len(d["near_misses"]) == 3 and all(m["ended"] != db.FOUND_HERE for m in d["near_misses"])


def test_review_an_old_sighting_is_not_called_the_find():
    rec = db.DebriefRecorder(target=TARGET)
    _feed(rec, [_step(0.9), _step(None)] + [_step(None)] * 10)
    rec.found(12.0)
    d = rec.build(outcome=FOUND, end_reason="x", elapsed_s=12)
    assert d["found"] is None and d["near_misses"][0]["ended"] != db.FOUND_HERE


def test_review_counts_past_the_ledger_cap_stay_whole():
    rec = db.DebriefRecorder(target=TARGET)
    for i in range(150):
        rec.step(_step(None, cloud="cold_search"), float(i))
        rec.cloud([_answer("cold_search", i >= 100)])
    rec.step(_step(None), 151.0)
    d = rec.build(outcome=OUT_OF_BUDGET, end_reason="x", elapsed_s=151, tier_stats={"cloud_calls": 150})
    assert d["funnel"]["cloud_said_visible"] == 50
    assert d["escalations"]["by_trigger"] == {"cold_search": 150}
    assert sum(d["escalations"]["agreement"].values()) == 150


def test_review_an_unmatched_answer_keeps_no_step_and_no_agreement_and_pending_is_bounded():
    rec = db.DebriefRecorder(target=TARGET)
    rec.step(_step(None, cloud="mission_start"), 1.0)          # its answer is never seen
    for i in range(2, 60):
        rec.step(_step(None), float(i))
    assert len(rec._pending) == 0                                 # dropped past PENDING_STEPS
    rec.cloud([_answer("candidate_sighting", True)])              # no dispatch of its trigger
    rec.step(_step(None), 61.0)
    d = rec.build(outcome=OUT_OF_BUDGET, end_reason="x", elapsed_s=61, tier_stats={"cloud_calls": 2})
    row = d["escalations"]["ledger"][0]
    assert row["step"] is None and d["escalations"]["agreement"] == {}


def test_review_a_non_finite_usage_never_fails_the_navigation_answer():
    from brain.navigate import to_scene
    scene = to_scene({"action": "FORWARD", "target_visible": False,
                      "usage": {"input_tokens": float("inf"), "output_tokens": 90}}, TARGET)
    assert scene["_navigate"]["usage"] == {"output_tokens": 90}
    scene = to_scene({"action": "FORWARD", "usage": {"input_tokens": float("nan")}}, TARGET)
    assert "usage" not in scene["_navigate"]


def test_review_a_clock_that_fails_at_the_end_still_stops_the_robot():
    x, y, off = CLEAR_STARTS[0]
    grid = _build()
    grid.x, grid.y = x, y
    robot = MockRobot(grid, render=False)
    calls = {"n": 0, "fail": False}

    def clock():
        if calls["fail"]:
            raise RuntimeError("clock gone")
        calls["n"] += 1
        return calls["n"] * 0.1
    runner = MissionRunner(robot, target_object=TARGET, max_steps=50, policy="tiered",
                           vision_fn=TieredVision(FrameReportedPipeline(TARGET), _quiet_cloud),
                           world=mock_world_for(robot), clock=clock)
    stops = []
    real_stop = runner._safe_stop
    runner._safe_stop = lambda *a: (stops.append(1), real_stop(*a))
    runner.start()
    runner.tick()
    calls["fail"] = True
    runner.stop("stopped by operator")
    assert stops, "the end skipped the stop"
    assert runner.debrief_done.wait(5)
