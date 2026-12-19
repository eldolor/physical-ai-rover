# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.387 criterion 4: the Board health tab's Now button in a real browser, at
a 390 px phone width and at desktop width. The walks API is stubbed; the
snapshot's values are one real row read from the Jetson on 2026-12-19
(hardware fields only), and its checks are `hw_trends.now_checks`' own."""

import json
import os

import pytest

from control import hw_trends
from tests.test_ui_admin import DESKTOP, PHONE, admin_server, browser  # noqa: F401
from tests.test_ui_board_health_lab_3367 import TRENDS, _json

sync_api = pytest.importorskip("playwright.sync_api")

SHOTS = os.environ.get("PICAR_SHOTS_DIR")
WALL = 1797694860.32

METRICS = {
    "temp.tj": [47.81, "C"], "temp.cpu": [46.12, "C"], "temp.gpu": [47.81, "C"],
    "temp.soc0": [45.75, "C"], "temp.soc1": [46.78, "C"], "temp.soc2": [46.41, "C"],
    "power.VDD_IN": [5254.7, "mW"], "power.VDD_CPU_GPU_CV": [995.2, "mW"], "power.VDD_SOC": [1512.7, "mW"],
    "cpu.busy_avg": [40.3, "%"], "cpu.busy_max": [53.8, "%"], "cpu.mhz_max": [1498.0, "MHz"],
    "gpu.load": [0.0, "%"], "mem.available": [5985.0, "MB"], "mem.swap_used": [0.0, "MB"],
    "fan.rpm": [1224.0, "rpm"], "throttle.max": [0.0, "state"], "load.1m": [2.69, ""],
    "proc.robot.rss": [76.5, "MB"], "proc.brain.rss": [88.6, "MB"], "proc.ros.rss": [451.8, "MB"],
    "proc.robot.cpu": [35.0, "%"], "proc.metrics.rss": [19.3, "MB"],
}


def _snap(age=12.0, **over):
    m = {**METRICS, **over}
    return {"schema": 1, "wall": WALL, "uptime_s": 135743.6, "boot_id": "b", "mission_id": None,
            "metrics": m, "rover": "jetson", "stored_at": WALL + 1, "age_s": age,
            "checks": hw_trends.now_checks(m)}


def _open(browser, admin_server, now, viewport=PHONE):
    """`now` is a list of (status, body) answers, one per GET, in order."""
    context = browser.new_context(viewport=viewport)
    context.add_init_script('(() => { localStorage.setItem("vp_admin_secret", "test"); })();')
    page = context.new_page()
    gets, errors = [], []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.route("**/recording/**", lambda r: _json(r, {"walks": [], "models": [], "rows": []}))
    page.route("**/stats", lambda r: _json(r, {"walks": 0, "frames": 0, "bytes": 0}))
    page.route("**/metrics/hw-trends*", lambda r: _json(r, TRENDS))
    page.route("**/metrics/hw-summary*", lambda r: _json(r, {"detail": "none"}, 404))

    def hw_now(route):
        gets.append(route.request.method)
        status, body = now[min(len(gets), len(now)) - 1]
        _json(route, body, status)
    page.route("**/metrics/hw-now*", hw_now)
    page.goto(admin_server + "/lab#board", wait_until="load")
    page.wait_for_selector("#bh-kpis .card", timeout=10_000)
    return page, gets, errors


def _click(page):
    page.click("#bh-now-btn")
    page.wait_for_function("!document.getElementById('bh-now-btn').disabled")


def _shot(page, name):
    if SHOTS:
        page.locator("#bh-now-panel").screenshot(path=os.path.join(SHOTS, name))


@pytest.mark.parametrize("viewport", [PHONE, DESKTOP], ids=["phone", "desktop"])
def test_now_shows_the_values_and_their_age_after_one_click(browser, admin_server, viewport):
    page, gets, errors = _open(browser, admin_server, [(200, _snap())], viewport)
    page.wait_for_timeout(300)
    assert gets == []                                   # nothing read before a click
    _click(page)
    assert gets == ["GET"]
    sync_api.expect(page.locator('#bh-now .card[data-metric="temp.tj"]')).to_contain_text("47.8 °C")
    sync_api.expect(page.locator('#bh-now .card[data-metric="power.VDD_IN"]')).to_contain_text("5,255 mW")
    sync_api.expect(page.locator('#bh-now .card[data-metric="mem.available"]')).to_contain_text("5,985 MB")
    sync_api.expect(page.locator("#bh-now-age")).to_have_text("12 s ago")
    sync_api.expect(page.locator("#bh-now-more")).to_contain_text("VDD_SOC power")
    sync_api.expect(page.locator("#bh-now-more")).to_contain_text("no mission running")
    sync_api.expect(page.locator(".bh-now-checks")).to_contain_text("tj stays under 80 C: passes")
    assert page.locator(".bh-now-bad").count() == 0
    page.wait_for_timeout(500)
    assert gets == ["GET"] and errors == []            # no refresh of its own
    if viewport is PHONE:
        assert page.evaluate("document.documentElement.scrollWidth") <= PHONE["width"]
    _shot(page, f"3387-now-{'phone' if viewport is PHONE else 'desktop'}.png")


@pytest.mark.parametrize("viewport", [PHONE, DESKTOP], ids=["phone", "desktop"])
def test_a_value_past_a_rule_is_marked(browser, admin_server, viewport):
    snap = _snap(**{"temp.tj": [81.2, "C"], "mem.available": [205.0, "MB"]})
    page, gets, errors = _open(browser, admin_server, [(200, snap)], viewport)
    _click(page)
    tj = page.locator('#bh-now .card[data-metric="temp.tj"]')
    sync_api.expect(tj).to_have_class("card bh-now-bad")
    sync_api.expect(tj).to_contain_text("fails: tj stays under 80 C")
    sync_api.expect(page.locator('#bh-now .card[data-metric="mem.available"]')).to_have_class("card bh-now-bad")
    sync_api.expect(page.locator('#bh-now .card[data-metric="power.VDD_IN"]')).to_have_class("card")
    sync_api.expect(page.locator(".bh-now-checks")).to_contain_text("Memory available stays at or above 500 MB: fails")
    assert errors == []
    _shot(page, f"3387-now-marked-{'phone' if viewport is PHONE else 'desktop'}.png")


def test_stale_past_90_s_and_not_before(browser, admin_server):
    page, gets, errors = _open(browser, admin_server, [(200, _snap(age=89.0)), (200, _snap(age=91.0))])
    _click(page)
    sync_api.expect(page.locator("#bh-now-age")).to_have_text("89 s ago")
    sync_api.expect(page.locator("#bh-now-age")).not_to_have_class("bh-now-stale")
    _click(page)
    sync_api.expect(page.locator("#bh-now-age")).to_have_text("stale: 91 s ago")
    sync_api.expect(page.locator("#bh-now-age")).to_have_class("foot bh-now-stale")
    assert gets == ["GET", "GET"] and errors == []
    _shot(page, "3387-now-stale-phone.png")


def test_no_snapshot_and_errors_say_so(browser, admin_server):
    page, gets, errors = _open(browser, admin_server, [(404, {"detail": "no snapshot from that rover"}),
                                                       (503, {"detail": "x"}), (200, _snap()),
                                                       (404, {"detail": "Not Found"})])
    _click(page)
    sync_api.expect(page.locator("#bh-now-age")).to_have_text("No snapshot: the board has not posted one.")
    assert page.locator("#bh-now .card").count() == 0
    _click(page)
    sync_api.expect(page.locator("#bh-now-error")).to_contain_text("Could not read the board's snapshot: HTTP 503")
    _click(page)                                        # a good read clears the error
    sync_api.expect(page.locator("#bh-now-error")).to_be_hidden()
    sync_api.expect(page.locator('#bh-now .card[data-metric="temp.tj"]')).to_be_visible()
    _click(page)                                        # a 404 that is not the service's "none stored"
    sync_api.expect(page.locator("#bh-now-error")).to_contain_text("has no snapshot route")
    assert gets == ["GET"] * 4 and errors == []


def test_the_payload_is_small_and_the_families_agree():
    """Criterion 1's size bar on this real row's metrics, and the two
    family lists (route and board) kept equal."""
    from control import hw_rollup_routes as hrr
    body = {"schema": 1, "wall": WALL, "uptime_s": 135743.6, "boot_id": "b" * 36,
            "mission_id": "20261219t160000.000000z-running-shoes", "metrics": METRICS}
    assert len(json.dumps(body, separators=(",", ":"))) <= 2048
    assert all(k.startswith(hrr.NOW_FAMILIES) for k in METRICS)


def test_stale_words_and_color_agree_at_90_point_4(browser, admin_server):
    """Review of C: 90.4 s reads "90 s ago" and is not red."""
    page, gets, errors = _open(browser, admin_server, [(200, _snap(age=90.4))])
    _click(page)
    sync_api.expect(page.locator("#bh-now-age")).to_have_text("90 s ago")
    sync_api.expect(page.locator("#bh-now-age")).not_to_have_class("foot bh-now-stale")


def test_a_reconnect_mid_read_leaves_the_button_usable(browser, admin_server):
    """Review of C: a Connect while a read is in flight dropped the answer
    and kept the button disabled until a reload."""
    page, gets, errors = _open(browser, admin_server, [(200, _snap())])
    page.unroute("**/metrics/hw-now*")
    held = []
    page.route("**/metrics/hw-now*", lambda r: held.append(r))
    page.click("#bh-now-btn")
    page.wait_for_function("document.getElementById('bh-now-btn').disabled")
    page.click("#btn-connect")                          # Lab.onConnect fires: nowSeq moves on
    sync_api.expect(page.locator("#conn-status")).to_contain_text("Connected")
    assert held, "the read never went out"
    _json(held[0], _snap())
    page.wait_for_function("!document.getElementById('bh-now-btn').disabled", timeout=5000)
    assert errors == []


def test_stored_strings_are_escaped(browser, admin_server):
    evil = "<img src=x onerror=window.__pwned=1>"
    snap = _snap(**{"temp." + "x<b>y": [1.0, "C"]})
    snap["mission_id"] = evil
    page, gets, errors = _open(browser, admin_server, [(200, snap)])
    _click(page)
    sync_api.expect(page.locator("#bh-now-more")).to_contain_text(evil)
    assert page.evaluate("window.__pwned === undefined")
    assert page.locator("#bh-now-more img, #bh-now-more b").count() == 0
