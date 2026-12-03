# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.275: the readout's review findings on the real paths -- the real explore
loop, plain explore's real sight over a real pipeline, and the `vision`
policy's real vision_fn (only the models and the network are faked)."""

import base64
import io

import httpx
from PIL import Image

from brain import reading as R
from brain.explore_sight import PerceptionSight
from brain.navigate import vision_fn_for
from brain.perceive import DETECTED, UNAVAILABLE, PerceptionPipeline
from tests.conftest import fresh_mock_runner
from tests.test_explore_sight import _sweep
from tests.test_perceive import FakeDetector, FakeScorer, det, frame


def _picture(n):
    out = io.BytesIO()
    Image.new("RGB", (64, 48), ((n * 37) % 256, (n * 91) % 256, 40)).save(out, "JPEG")
    return base64.b64encode(out.getvalue()).decode()


def test_real_explore_repeats_a_step_across_wait_ticks_and_the_picture_stays_with_its_words():
    """The case a picture named by step number got wrong: explore's WAIT ticks
    share a step while the frames differ."""
    from control.mission_runner import MissionRunner
    from sim.maps import build_world
    from sim.mock_world import MockWorld
    from tests.test_explore import FakeNav

    sweep = _sweep()
    grid = build_world("procthor:val:5")
    robot, vision_fn = sweep.build("R", grid)
    runner = MissionRunner(robot, target_object=sweep.TARGET, policy="explore",
                           vision_fn=vision_fn, navigator=FakeNav(robot),
                           world=MockWorld(grid), mission_time_limit_s=1200,
                           clock=lambda: grid.sim_time, idle=robot.pass_time)
    # The sweep strips pixels (a real camera's frame has them, no detections):
    # give each frame its own picture and time, as a camera does.
    look, count = runner.agent.robot.get_camera_frame, [0]

    def camera(*a, **k):
        f = look(*a, **k)
        count[0] += 1
        f["image_base64"] = _picture(count[0])
        f["captured_at"] = 1000.0 + count[0]
        return f
    runner.agent.robot.get_camera_frame = camera
    seen = []
    real = runner.agent.step

    def spy():
        res = real()
        seen.append(res)
        return res
    runner.agent.step = spy
    runner.start()
    ticks = []
    for _ in range(40):
        if not runner.tick():
            break
        answer = runner.reading.view(running=True, ended=False, now_wall=R.now_wall())
        res = seen[-1]
        ticks.append((answer["reading"]["step"], R.thumbnail(res.frame), answer))
    shared = [(a, b) for a, b in zip(ticks, ticks[1:]) if a[0] == b[0] and a[1] != b[1]]
    assert shared, "explore no longer repeats a step across different frames"
    for step, jpeg, answer in ticks:
        assert base64.b64decode(answer["image_jpeg_base64"]) == jpeg
    for a, b in shared:
        assert a[2]["picture_id"] != b[2]["picture_id"]
    runner.stop()


def _read(vision_fn, f):
    from types import SimpleNamespace
    result = SimpleNamespace(step=0, frame=f, scene=vision_fn(f), action="WAIT",
                             executed=True, detail="")
    return R.build(result, perception=None, eye_read=None, hazard_list=None, step_now=1.0)


def sight_reading(detector, scorer=None):
    """A reading as plain explore on a real camera files it."""
    sight = PerceptionSight(PerceptionPipeline(detector, scorer or FakeScorer(), "red backpack"))
    sight.bind_base(lambda f: {"free_space": "clear", "important_objects": []})
    return _read(sight, frame())


def test_plain_explores_real_sight_reports_detected_and_unavailable_with_no_crops():
    """What the panel has to word: a verdict and no candidate list."""
    bad = sight_reading(FakeDetector(fail=RuntimeError("cuda gone")))
    assert bad["read_by"] == "detector" and bad["perception"]["status"] == UNAVAILABLE
    assert "detector failed" in bad["perception"]["reason"]
    good = sight_reading(FakeDetector([det("backpack")]), FakeScorer({"_default": (0.9, 0.01)}))
    assert good["perception"]["status"] == DETECTED
    assert good["perception"]["candidates"] == [] and good["perception"]["match_probability"] > 0.5


def test_the_vision_policys_real_vision_fn_reads_as_the_cloud():
    def answer(request):
        return httpx.Response(200, json={"action": "FORWARD", "target_visible": False,
                                         "reasoning": "open floor"})
    client = httpx.Client(transport=httpx.MockTransport(answer))
    fn = vision_fn_for("red backpack", vision_url="http://vision.test", client=client)
    runner = fresh_mock_runner(target_object="red backpack", policy="vision", vision_fn=fn,
                               max_steps=3)
    runner.start()
    runner.tick()
    reading, _ = runner.reading.snapshot()
    assert reading["read_by"] == "cloud" and reading["says"] == "open floor"
    runner.stop()
