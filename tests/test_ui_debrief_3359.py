# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.359.B: the end-of-mission debrief on Home at 390 px (D4, D9 of
docs/plans/ros-alignment/3.359-mission-debrief.md).

Each debrief is built by the real recorder (`control/debrief.py`): one from
an in-process simulated tiered find (sim ground truth), one from a scripted
run whose perception is a model's (the peak and the near misses), and one
survey. The brain's routes are answered from a real report store holding
the debrief's frames (the simulator's own render).

`UI_SHOTS=<dir>` keeps the phone-size screenshots.
"""

import base64
import io
import json
import os
from pathlib import Path

import httpx
import pytest

pytest.importorskip("playwright")

from PIL import Image  # noqa: E402
from playwright import sync_api  # noqa: E402

from brain import what_i_saw as wis  # noqa: E402
from control import debrief as db  # noqa: E402
from tests.test_debrief_3359 import CLEAR_STARTS, _answer, _mission, _step  # noqa: E402
from tests.test_ui import browser, open_twin, twin_server  # noqa: F401,E402

MID = "m-3359"


def _sim_b64(twin_server) -> str:
    b64 = httpx.get(twin_server + "/frame", timeout=10).json()["image_base64"]
    img = Image.open(io.BytesIO(base64.b64decode(b64))).convert("RGB")
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=85)
    return base64.b64encode(buf.getvalue()).decode()


def _models_debrief(img: str) -> tuple:
    """A find whose perception is a model's: three sightings that did not
    become the find, then the find; four cloud calls."""
    rec = db.DebriefRecorder(target="red backpack", job="find", policy="tiered")
    rec.start(0.0)
    usage = {"input_tokens": 1750, "output_tokens": 95}
    plan = [
        (_step(None, cloud="mission_start"), _answer("mission_start", False, action="RIGHT", usage=usage)),
        (_step(None, action="RIGHT"), None),
        (_step(0.42, seq=3, image=img), None), (_step(None), None),
        (_step(0.86, seq=5, image=img), None), (_step(0.91, seq=6, local="no", image=img), None),
        (_step(None), None),
        (_step(0.83, seq=8, cloud="candidate_sighting", image=img),
         _answer("candidate_sighting", False, action="LEFT", usage=usage,
                 reasoning="a red bag, but it is a cushion on the sofa")),
        (_step(None, action="LEFT"), None),
        (_step(0.74, seq=10), None),
        (_step(0.97, seq=11, cloud="candidate_sighting", image=img),
         _answer("candidate_sighting", True, usage=usage, reasoning="the red backpack by the table")),
        (_step(0.95, seq=12), None),
    ]
    t = 0.0
    for step, answer in plan:
        t += 7.0
        if answer:
            rec.cloud([answer])
        rec.step(step, t)
        rec.spend(db.bucket_for(step.action, step.executed, False), t)
        rec.odometry({"usable": True, "distance_m": t * 0.05})
    rec.found(t)
    d = rec.build(outcome="found", end_reason="Found.", elapsed_s=t,
                  tier_stats={"cloud_calls": 4, "triggers": {"mission_start": 1, "candidate_sighting": 2,
                                                             "arrival_confirmation": 1}},
                  arrival_verdicts=[{"tier": "cloud", "confirmed": True, "cloud_called": True,
                                     "verdict_s": 3.1}],
                  report={"rooms_entered": ["hallway", "kitchen"]})
    d["mission_id"] = MID
    return d, rec.frames()


def _survey_debrief() -> dict:
    rec = db.DebriefRecorder(job="survey", policy="explore", explores=True)
    rec.start(0.0)
    for i in range(60):
        t = 5.0 * (i + 1)
        rec.step(db_step_wait(), t)
        rec.spend(db.NAVIGATING if i % 4 else db.TURNING, t)
        rec.coverage_sample(t, 40 * (1 - 0.95 ** i), 30 * (1 - 0.95 ** i))
    d = rec.build(outcome="exhausted", end_reason="no reachable frontier left", elapsed_s=300.0,
                  report={"coverage": 0.86, "mapped_free_m2": 31.2, "rooms_entered": ["kitchen"]},
                  survey={"rooms_named": ["kitchen", "living room", "hallway"]},
                  explore={"goals_sent": 14, "goals_failed": 2}, room_label_calls=6,
                  inventory=[{"label": "sofa", "belief": 0.9, "looks": 4, "room": "living room"},
                             {"label": "chair", "belief": 0.8, "looks": 3, "room": "kitchen"}])
    d["mission_id"] = "m-survey"
    return d


def db_step_wait():
    class S:
        action, executed, scene, frame = "WAIT", True, {}, {}
    return S()


def _status(debrief, outcome="found", job="find", running=False):
    return {"running": running, "outcome": outcome, "end_state": outcome, "job": job,
            "target_object": "red backpack" if job == "find" else None, "step": 12,
            "end_reason": "Found.", "rooms_searched": ["kitchen"], "mission_id": debrief.get("mission_id"),
            "debrief": debrief}


def _serve(page, store, status):
    def handler(route):
        req = route.request
        path = req.url.split("/brain-stub", 1)[1].split("?")[0]
        if path == "/health":
            body = {"status": "ok", "mission_running": False, "identity": {"git_revision": "t"}}
        elif path == "/mission/status":
            body = status
        elif path == "/mission/reports":
            body = {"reports": store.list()}
        elif path.startswith("/mission/reports/"):
            mid, _, name = path[len("/mission/reports/"):].partition("/")
            try:
                if name:
                    return route.fulfill(status=200, content_type="image/jpeg", body=store.image(mid, name))
                body = store.get(mid)
            except wis.ReportRefused:
                return route.fulfill(status=404, content_type="application/json", body='{"detail":"no"}')
        else:
            return route.fulfill(status=404, content_type="application/json", body='{"detail":"x"}')
        route.fulfill(status=200, content_type="application/json", body=json.dumps(body))
    page.route("**/brain-stub/**", handler)


def _open(browser, twin_server, store, status, engineer=False):
    page, errors = open_twin(browser, twin_server, engineer=engineer, tab="home")
    _serve(page, store, status)
    page.click("#btn-settings")
    page.fill("#cfg-server-url", twin_server)
    page.click("#btn-connect")
    page.fill("#cfg-brain-url", twin_server + "/brain-stub")
    page.click("#btn-brain-connect")
    page.click('.tab-btn[data-tab="home"]')
    return page, errors


def _shot(page, name):
    d = os.environ.get("UI_SHOTS")
    if d:
        page.wait_for_function("() => document.getAnimations().every(a => a.playState !== 'running')",
                               timeout=8000)
        # The connect toasts gone, so the card is not drawn under them.
        page.wait_for_function("() => !document.querySelector('.toast')", timeout=15000)
        Path(d).mkdir(parents=True, exist_ok=True)
        page.locator("#debrief").scroll_into_view_if_needed()
        page.screenshot(path=str(Path(d) / f"twin-3.359-{name}.png"), full_page=True)


@pytest.fixture
def store(tmp_path):
    return wis.ReportStore(tmp_path)


def test_d9_a_find_shows_its_peak_score_cloud_checks_and_closest_calls(browser, twin_server, store):
    debrief, frames = _models_debrief(_sim_b64(twin_server))
    store.save(MID, {"outcome": "found", "job": "find", "target": "red backpack"})
    store.attach_debrief(MID, debrief, [(n, base64.b64decode(b)) for n, b in frames])
    page, errors = _open(browser, twin_server, store, _status(debrief))
    card = page.locator("#debrief")
    sync_api.expect(card).to_be_visible(timeout=8000)
    sync_api.expect(page.locator("#debrief-title")).to_have_text("How the search went")
    sync_api.expect(page.locator(".debrief-tile")).to_have_count(4)
    lines = page.locator("#debrief-lines")
    sync_api.expect(lines).to_contain_text("Best match on its own camera: 0.97")
    sync_api.expect(lines).to_contain_text("Asked the cloud 4 times")
    sync_api.expect(page.locator("#debrief-more")).to_be_hidden()
    _shot(page, "find")
    page.click("#debrief-toggle")
    more = page.locator("#debrief-more")
    sync_api.expect(more).to_be_visible()
    sync_api.expect(more).to_contain_text("Closest calls")
    sync_api.expect(more).to_contain_text("the robot's second look said no")
    sync_api.expect(more).to_contain_text("the cloud said no")
    sync_api.expect(page.locator(".debrief-calls tbody tr")).to_have_count(4)
    sync_api.expect(page.locator(".debrief-bar span").first).to_be_visible()
    # The frames the debrief cites come from the report store.
    sync_api.expect(page.locator(".debrief-miss img:not([hidden])").first).to_be_visible(timeout=8000)
    _shot(page, "find-details")
    page.click("#debrief-toggle")
    sync_api.expect(more).to_be_hidden()
    # The card is the page's: nothing it drew may overflow the phone.
    width = page.evaluate("() => document.getElementById('debrief').scrollWidth")
    assert width <= 390, width
    assert not errors, errors


def test_d4_a_sim_find_says_so_and_claims_no_score(browser, twin_server, store):
    runner, _, _ = _mission(CLEAR_STARTS[0])
    debrief = runner.status()["debrief"]
    debrief["mission_id"] = MID
    page, errors = _open(browser, twin_server, store, _status(debrief))
    lines = page.locator("#debrief-lines")
    sync_api.expect(lines).to_contain_text("Simulator: it was told what was in view", timeout=8000)
    assert "Best match" not in lines.inner_text()
    _shot(page, "sim")
    assert not errors, errors


def test_d9_a_survey_shows_rooms_coverage_and_its_curve(browser, twin_server, store):
    debrief = _survey_debrief()
    page, errors = _open(browser, twin_server, store, _status(debrief, outcome="exhausted", job="survey"))
    sync_api.expect(page.locator("#debrief-title")).to_have_text("How the survey went", timeout=8000)
    sync_api.expect(page.locator("#debrief-lines")).to_contain_text("Named 3 rooms")
    sync_api.expect(page.locator(".debrief-tile").nth(2)).to_contain_text("86%")
    sync_api.expect(page.locator(".debrief-tile").nth(3)).to_contain_text("6 · ~$")   # room labels are paid
    sync_api.expect(page.locator("#debrief-lines")).to_contain_text("6 more to name rooms")
    page.click("#debrief-toggle")
    sync_api.expect(page.locator(".debrief-curve")).to_be_visible()
    _shot(page, "survey")
    assert not errors, errors


def test_d9_no_debrief_while_a_mission_runs(browser, twin_server, store):
    debrief, _ = _models_debrief(_sim_b64(twin_server))
    page, errors = _open(browser, twin_server, store, _status(debrief, outcome="running", running=True))
    sync_api.expect(page.locator("#mission-card")).to_be_visible(timeout=8000)
    sync_api.expect(page.locator("#debrief")).to_be_hidden()
    assert not errors, errors


def test_engineer_mode_adds_the_numbers(browser, twin_server, store):
    debrief, _ = _models_debrief(_sim_b64(twin_server))
    page, errors = _open(browser, twin_server, store, _status(debrief), engineer=True)
    sync_api.expect(page.locator("#debrief-title")).to_have_text("Mission debrief", timeout=8000)
    sync_api.expect(page.locator("#debrief-lines")).to_contain_text("Peak local P 0.97")
    page.click("#debrief-toggle")
    sync_api.expect(page.locator("#debrief-more")).to_contain_text("priced as")
    assert not errors, errors
