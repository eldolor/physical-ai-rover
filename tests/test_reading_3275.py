# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.275: what the robot read from the last frame it analysed
(docs/plans/ros-alignment/3.275-perception-readout.md, criteria 1-4)."""

import base64
import io
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from brain import reading as R
from brain.floor_eye import FloorEye
from brain.hazards import CAP, HazardList
from brain.perceive import Box, Candidate, Detection, Perception, DETECTED
from control import brain_server
from tests.conftest import fresh_mock_runner


def _jpeg_b64(colour):
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (640, 480), colour).save(buf, "JPEG")
    return base64.b64encode(buf.getvalue()).decode()


def _result(step=3, seq=7, cap=100.5, image=None, scene=None, action="FORWARD", executed=True):
    frame = {"captured_at": cap, "metadata": {"seq": seq}, "tilt_deg": -20.0,
             "image_base64": image or _jpeg_b64((200, 20, 20))}
    return SimpleNamespace(step=step, frame=frame, scene=scene or {}, action=action,
                           executed=executed, detail="ok")


def test_content_names_the_frame_the_candidates_the_tier_and_what_it_did():
    per = Perception(status=DETECTED)
    cand = Candidate(detection=Detection(Box(10, 20, 110, 220), "mug", 0.91),
                     similarity=0.3, best_distractor=0.1, scores=(0.3, 0.1))
    per.candidates = [cand]
    scene = {"_perception": {"status": "detected", "label": "mug", "match_probability": 0.8},
             "_tier": {"cloud_called": False, "local_called": "is this a mug?",
                       "local_landed": {"answer": "yes", "score": 0.9}, "trigger": "candidate"},
             "_navigate": {"reasoning": "a mug ahead"}}
    r = R.build(_result(scene=scene), perception=per, eye_read=None, hazard_list=None,
                step_now=1.0, mono_now=1.0)
    assert r["frame"]["seq"] == 7 and r["frame"]["captured_at"] == 100.5
    assert r["read_by"] == "local_vlm"
    c = r["perception"]["candidates"][0]
    assert c["label"] == "mug" and c["confidence"] == 0.91 and c["box"] == [10, 20, 110, 220]
    assert 0 < c["p"] <= 1
    assert r["did"] == {"action": "FORWARD", "executed": True, "detail": "ok"}
    assert r["says"] == "a mug ahead"


def _real_eye_read(frame):
    """What the real `FloorEye` keeps of `frame`: only its detector is faked."""
    class Backend:
        def detect_text(self, image, classes):
            return [Detection(Box(280, 360, 360, 440), "sock", 0.7)]
    eye = FloorEye(Backend(), height_m=0.21, ahead_m=0.04, mount_pitch_deg=15.0,
                   hfov_deg=60.0, max_range_m=2.0, classes=("sock",))
    try:
        assert eye.detections(frame)
        return eye.last_read
    finally:
        eye.close()


def test_hazard_boxes_only_of_the_same_frame_and_live_hazards_listed():
    result = _result()
    eye = _real_eye_read(result.frame)
    hl = HazardList()
    assert hl.add(1.0, 2.0, 0.0, "camera", "sock")
    r = R.build(result, perception=None, eye_read=eye, hazard_list=hl, step_now=1, mono_now=1)
    box, seen = r["hazard_boxes"][0], eye["detections"][0]
    assert box["label"] == "sock" and box["bearing_deg"] == round(seen["bearing_deg"], 1)
    assert box["range_m"] == round(seen["distance_m"], 2) and box["range_m"] > 0
    assert r["hazards"][0]["label"] == "sock" and r["hazards"][0]["source"] == "camera"
    other = dict(eye, captured_at=99.0)         # the eye's last frame is an earlier one
    r = R.build(result, perception=None, eye_read=other, hazard_list=None, step_now=1, mono_now=1)
    assert r["hazard_boxes"] == []


def test_every_live_hazard_is_listed_up_to_the_lists_own_cap():
    hl = HazardList()
    for i in range(CAP):
        assert hl.add(2.0 * i, 0.0, 0.0, "camera", f"thing-{i}")
    r = R.build(_result(), perception=None, eye_read=None, hazard_list=hl, step_now=1, mono_now=1)
    assert [h["label"] for h in r["hazards"]] == [f"thing-{i}" for i in range(CAP)]


def test_states_none_waiting_reading_ended_and_stale():
    h = R.ReadingHolder()
    assert h.view(running=False, ended=True, now_wall=0)["state"] == "none"
    assert h.view(running=True, ended=False, now_wall=0)["state"] == "waiting"
    r = R.build(_result(), perception=None, eye_read=None, hazard_list=None, step_now=100.0, mono_now=1)
    h.put(r, b"x")
    v = h.view(running=True, ended=False, now_wall=103.0)
    assert v["state"] == "reading" and v["stale"] is False and v["age_s"] == 3.0
    assert h.view(running=True, ended=False, now_wall=100.0 + R.STALE_S + 1)["stale"] is True
    assert h.view(running=False, ended=True, now_wall=103.0)["state"] == "ended"


def _read(step, **frame):
    return R.build(_result(step=step, **frame), perception=None, eye_read=None, hazard_list=None,
                   step_now=1.0)


def test_the_words_and_their_own_picture_travel_in_one_answer():
    """explore repeats a step number across its WAIT ticks, so a picture asked
    for by step could be another frame's: it rides in the reading's answer."""
    h = R.ReadingHolder()
    h.put(_read(3, seq=1, cap=1.0), b"one")
    a = h.view(running=True, ended=False, now_wall=1.0)
    h.put(_read(3, seq=2, cap=2.0), b"two")               # same step, a new frame
    b = h.view(running=True, ended=False, now_wall=1.0, have=a["picture_id"])
    assert base64.b64decode(a["image_jpeg_base64"]) == b"one"
    assert b["picture_id"] != a["picture_id"]
    assert base64.b64decode(b["image_jpeg_base64"]) == b"two"
    # A picture the page already holds is not sent again.
    c = h.view(running=True, ended=False, now_wall=1.0, have=b["picture_id"])
    assert c["picture_id"] == b["picture_id"] and "image_jpeg_base64" not in c


def test_frames_with_no_time_or_number_are_told_apart_by_their_pixels():
    h = R.ReadingHolder()
    ids = []
    for jpeg in (b"one", b"one", b"two"):
        h.put(_read(0, seq=None, cap=None), jpeg)
        ids.append(h.view(running=True, ended=False, now_wall=1.0)["picture_id"])
    assert ids[0] == ids[1] != ids[2]
    other = R.ReadingHolder()                             # the next mission's runner
    other.put(_read(0, seq=None, cap=None), b"one")
    assert other.view(running=True, ended=False, now_wall=1.0)["picture_id"] not in ids


def test_the_cloud_per_step_policy_is_read_by_the_cloud():
    nav = {"_navigate": {"reasoning": "open floor", "target_direction": "not_visible"}}
    r = R.build(_result(scene=nav), perception=None, eye_read=None, hazard_list=None, step_now=1.0)
    assert r["read_by"] == "cloud"
    note = {"_navigate": {"reasoning": "arrival refused"}}      # a local note, no cloud answer
    r = R.build(_result(scene=note), perception=None, eye_read=None, hazard_list=None, step_now=1.0)
    assert r["read_by"] == "none"


def test_every_step_of_a_sim_mission_files_the_frame_it_decided_on():
    """Criterion 2: reading.frame == the decided frame, JPEG shrunk from it."""
    runner = fresh_mock_runner(target_object="red backpack", max_steps=60)
    seen = []
    # The mock stamps no frame time or number; a real camera does.
    look, count = runner.agent.robot.get_camera_frame, [0]

    def stamped(*a, **k):
        frame = look(*a, **k)
        count[0] += 1
        frame["captured_at"] = 1000.0 + count[0]
        frame["metadata"] = dict(frame.get("metadata") or {}, seq=count[0])
        return frame
    runner.agent.robot.get_camera_frame = stamped
    real = runner.agent.step

    def spy():
        res = real()
        seen.append(res)
        return res
    runner.agent.step = spy
    runner.start()
    n = 0
    while runner.tick() and n < 60:
        n += 1
        res = seen[-1]
        reading, jpeg = runner.reading.snapshot()
        assert reading["step"] == res.step
        assert res.frame["captured_at"] is not None
        assert reading["frame"]["captured_at"] == R._num(res.frame["captured_at"], 3)
        assert reading["frame"]["seq"] == res.frame["metadata"]["seq"]
        assert reading["did"]["action"] == res.action
        assert jpeg == R.thumbnail(res.frame) and jpeg is not None
    assert n >= 5


def test_the_routes_serve_it_and_say_none_before_any_mission():
    app = brain_server.create_app()
    c = TestClient(app)
    got = c.get("/mission/reading").json()
    assert got == {"state": "none", "reading": None}


@pytest.mark.timing
def test_the_route_over_a_running_runner_is_small_and_read_only():
    runner = fresh_mock_runner(target_object="red backpack", max_steps=60)
    runner.start()
    for _ in range(3):
        runner.tick()
    h = runner.reading
    took = []
    for _ in range(200):
        t0 = time.perf_counter()
        h.view(running=True, ended=False, now_wall=time.time())
        took.append(time.perf_counter() - t0)
    assert "image_jpeg_base64" in h.view(running=True, ended=False, now_wall=time.time())
    assert sorted(took)[int(0.95 * len(took))] < 0.025           # p95, the written bar
    import json
    assert len(json.dumps(h.view(running=True, ended=False, now_wall=time.time()))) < 120_000


def test_the_same_frame_decided_again_keeps_its_first_age():
    """A frozen camera repeats one picture while the loop ticks: it must go stale."""
    h = R.ReadingHolder()
    first = R.build(_result(step=1), perception=None, eye_read=None, hazard_list=None,
                    step_now=100.0, mono_now=1)
    again = R.build(_result(step=2), perception=None, eye_read=None, hazard_list=None,
                    step_now=130.0, mono_now=1)          # same seq and captured_at
    h.put(first, b"a")
    h.put(again, b"a")
    v = h.view(running=True, ended=False, now_wall=131.0)
    assert v["age_s"] == 31.0 and v["stale"] is True
    fresh = R.build(_result(step=3, seq=8, cap=131.0), perception=None, eye_read=None,
                    hazard_list=None, step_now=131.0, mono_now=1)
    h.put(fresh, b"b")
    assert h.view(running=True, ended=False, now_wall=131.5)["stale"] is False
