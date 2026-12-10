# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.366 criterion 6: the Board health card on Home at 390 px.

The brain's `/metrics` answer is built by the real rollups
(`tools/jetson/hw_rollup.py`) from a few rows shaped like the board's, so
the card is tested against what the logger writes, not a hand-made dict.

`UI_SHOTS=<dir>` keeps the phone-size screenshots.
"""

import json
import os
import time
from pathlib import Path

import pytest

pytest.importorskip("playwright")

from playwright import sync_api  # noqa: E402

from tests.test_hw_rollup_3366 import _row  # noqa: E402
from tests.test_ui import browser, open_twin, twin_server  # noqa: F401,E402
from tools.jetson import hw_rollup as hr  # noqa: E402

MID = "20261210T024355.812267Z-Running_shoes"


def _metrics(tmp_path, mission=True, job="find"):
    r = hr.Rollups(str(tmp_path))
    now = time.time()
    run = {"mission_id": MID, "job": job, "running": True, "elapsed_s": 40.0, "cloud_calls": 2}
    for i, tj in enumerate([50.1, 55.4, 52.6]):
        r.add(_row(now - 3 + i, tj=tj, mission=run if mission else None))
    with open(tmp_path / "latest.json") as f:
        latest = json.load(f)
    return {**latest, "configured": True, "stale": False, "age_s": 0.4}


def _status(running):
    return {"running": running, "outcome": "running" if running else None, "job": "find",
            "target_object": "running shoes", "step": 3, "mission_id": MID if running else None}


def _serve(page, metrics, status, metrics_code=200):
    def handler(route):
        path = route.request.url.split("/brain-stub", 1)[1].split("?")[0]
        if path == "/health":
            body = {"status": "ok", "mission_running": status["running"], "identity": {"git_revision": "t"}}
        elif path == "/mission/status":
            body = status
        elif path == "/metrics" and metrics_code == 200:
            body = metrics
        else:
            return route.fulfill(status=404, content_type="application/json", body='{"detail":"Not Found"}')
        route.fulfill(status=200, content_type="application/json", body=json.dumps(body))
    page.route("**/brain-stub/**", handler)


def _open(browser, twin_server, metrics, status, engineer=True, metrics_code=200):
    page, errors = open_twin(browser, twin_server, engineer=engineer, tab="home")
    _serve(page, metrics, status, metrics_code)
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
        page.wait_for_function("() => !document.querySelector('.toast')", timeout=15000)
        Path(d).mkdir(parents=True, exist_ok=True)
        page.locator("#board-health").scroll_into_view_if_needed()
        page.screenshot(path=str(Path(d) / f"twin-3.366-{name}.png"), full_page=True)


def test_engineer_sees_now_and_the_missions_span(browser, twin_server, tmp_path):
    page, errors = _open(browser, twin_server, _metrics(tmp_path), _status(True))
    card = page.locator("#board-health")
    sync_api.expect(card).to_be_visible(timeout=10000)
    sync_api.expect(page.locator("#board-health-title")).to_have_text("Board health")
    line = page.locator("#board-health-line")
    sync_api.expect(line).to_contain_text("tj 52.6 °C")
    sync_api.expect(line).to_contain_text("run high 55.4 °C")
    page.click("#board-health summary")
    tj = page.locator('tr[data-metric="temp.tj"]')
    sync_api.expect(tj).to_be_visible()
    sync_api.expect(tj.locator("td").nth(1)).to_have_text("52.6 °C")
    sync_api.expect(tj.locator("td").nth(2)).to_have_text("50.1–55.4 °C")      # the mission's
    sync_api.expect(tj.locator("td").nth(3)).to_have_text("50.1–55.4 °C")      # today's
    sync_api.expect(page.locator(".board-health-table th").nth(2)).to_have_text("Mission lo–hi")
    groups = page.locator(".board-health-group").evaluate_all("els => els.map(e => e.dataset.group)")
    assert groups[:3] == ["temps", "power", "compute"], groups
    sync_api.expect(page.locator('tr[data-metric="proc.robot.cpu"] td').nth(1)).to_have_text("12.5%")
    sync_api.expect(page.locator('tr[data-metric="power.VDD_IN"] td').nth(1)).to_have_text("5.00 W")
    sync_api.expect(page.locator('tr[data-metric="cpu.mhz_max"] td').nth(2)).to_have_text("1500–1500")
    _shot(page, "mission")
    width = page.evaluate("() => document.getElementById('board-health').scrollWidth")
    assert width <= 390, width
    assert not errors, errors


def test_idle_shows_today_only(browser, twin_server, tmp_path):
    page, errors = _open(browser, twin_server, _metrics(tmp_path, mission=False), _status(False))
    sync_api.expect(page.locator("#board-health")).to_be_visible(timeout=15000)
    page.click("#board-health summary")
    sync_api.expect(page.locator(".board-health-table th").first.locator("xpath=..").locator("th")).to_have_count(3)
    assert "run high" not in page.locator("#board-health-line").inner_text()
    _shot(page, "idle")
    assert not errors, errors


def test_stale_metrics_are_said(browser, twin_server, tmp_path):
    m = {**_metrics(tmp_path), "stale": True, "age_s": 42.0}
    page, errors = _open(browser, twin_server, m, _status(True))
    card = page.locator("#board-health")
    sync_api.expect(card).to_have_attribute("data-state", "stale", timeout=10000)
    sync_api.expect(page.locator("#board-health-line")).to_contain_text("STALE 42 s")
    assert not errors, errors


def test_operator_mode_has_no_card(browser, twin_server, tmp_path):
    page, errors = _open(browser, twin_server, _metrics(tmp_path), _status(True), engineer=False)
    page.wait_for_timeout(3000)
    sync_api.expect(page.locator("#board-health")).to_be_hidden()
    assert not errors, errors


def test_a_brain_without_the_route_shows_no_card(browser, twin_server, tmp_path):
    page, errors = _open(browser, twin_server, None, _status(True), metrics_code=404)
    page.wait_for_timeout(3000)
    sync_api.expect(page.locator("#board-health")).to_be_hidden()
    assert not errors, errors
