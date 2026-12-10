# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.367 criterion 4: the Lab console's Board health tab in a real browser,
at a 390 px phone width and at desktop width. The walks API is stubbed with
the answer `control/hw_trends.py` gives for fixed rollups, so nothing here
makes a paid call."""

import calendar
import json
import os

import pytest

from control import hw_trends
from tests.test_hw_trends_3367 import _m, day, mission
from tests.test_ui_admin import DESKTOP, PHONE, admin_server, browser, confirm  # noqa: F401

sync_api = pytest.importorskip("playwright.sync_api")

SHOTS = os.environ.get("PICAR_SHOTS_DIR")
NOW = float(calendar.timegm((2026, 12, 10, 12, 0, 0)))


def _rollups():
    out = []
    for i, (d, tj, mem) in enumerate((("20261206", 49.0, 1800), ("20261207", 50.5, 1700),
                                      ("20261208", 52.0, 1650), ("20261209", 55.4, 480),
                                      ("20261210", 51.1, 1500))):
        start = NOW - (4 - i) * 86400 - 43200
        out.append(day(d, start, **{
            "temp.tj": _m(tj - 3, tj, tj - 1.5, 3600, start + 10, start + 20),
            "power.VDD_IN": _m(5000, 5300 + 100 * i, 5150, 3600, start, start + 30, "mW"),
            "mem.available": _m(mem, mem + 500, mem + 250, 3600, start + 40, start, "MB"),
            "proc.brain.rss": _m(990, 1020 + i, 1000, 3600, start, start, "MB"),
            "robot.wheel.late_ticks": _m(0, 0, 0, 3600, start, start, "count")}))
    out[-1]["open"] = True              # 3.367.G: today, still being written
    m = "20261210t050211.219164z-running-shoes"
    out.append({**mission(m, NOW - 25000, **{"temp.tj": _m(48.7, 49.4, 49.0, 120, NOW - 24990, NOW - 24960)}),
                "outcome": "found"})
    # 3.367.E/F: a mission rebuilt from the frame log, and a rebuilt part of the 9th.
    r = "20261210t020635.298338z-running-shoes"
    out.append({**mission(r, NOW - 35000, **{
        "robot.link.cmd_rtt": _m(5, 118.1, 27.6, 3493, NOW - 34990, NOW - 34950, "ms"),
        "robot.link.stale_stops": _m(0, 0, 0, 1, NOW - 34940, NOW - 34940, "count")}),
        "outcome": "cancelled", "source": "reconstructed"})
    start = NOW - 86400 - 43200
    out.append({**day("20261209", start + 3600, **{"temp.tj": _m(48.3, 51.6, 50.0, 6461, start + 4000, start + 5000)}),
                "part": 900, "source": "reconstructed"})
    return out


TRENDS = hw_trends.trends(_rollups(), NOW, 14)
SAVED = {"text": "tj peaked at 55.4 C on 12-09.\nMemory available fell to 480 MB.",
         "model_id": "us.anthropic.claude-opus-4-5-20251101-v1:0",
         "tokens": {"input": 1800, "output": 120}, "cost_usd": 0.018, "written_at": NOW}


def _json(route, body, status=200):
    route.fulfill(status=status, content_type="application/json", body=json.dumps(body))


def _open(browser, admin_server, viewport=PHONE, summary=None, post=None, get_status=None):
    context = browser.new_context(viewport=viewport)
    context.add_init_script('(() => { localStorage.setItem("vp_admin_secret", "test"); })();')
    page = context.new_page()
    requests = []
    page.on("request", lambda r: requests.append(r.method + " " + r.url))
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.route("**/recording/**", lambda r: _json(r, {"walks": [], "models": [], "rows": []}))
    page.route("**/stats", lambda r: _json(r, {"walks": 0, "frames": 0, "bytes": 0}))
    page.route("**/metrics/hw-trends*", lambda r: _json(r, TRENDS))

    def hw_summary(route):
        if route.request.method == "GET":
            if get_status:
                return _json(route, *get_status)
            return _json(route, summary) if summary else _json(route, {"detail": "none"}, 404)
        return _json(route, *post) if post else _json(route, {**SAVED, "saved": False})
    page.route("**/metrics/hw-summary*", hw_summary)
    page.goto(admin_server + "/lab#board", wait_until="load")
    page.wait_for_selector("#bh-kpis .card", timeout=10_000)
    return page, requests, errors


def _pick(page, metrics):
    """3.367.H: choose exactly these metrics in the chart's picker."""
    page.click(".bh-picker summary")
    for box in page.locator("#bh-pick input").all():
        if box.is_checked() != (box.get_attribute("value") in metrics):
            box.click()
    page.click(".bh-picker summary")


def _bars(page, metric):
    return page.locator(f'#bh-chart .bh-strip[data-metric="{metric}"] .bh-bar')


def _posts(requests):
    return [r for r in requests if r.startswith("POST ") and "hw-summary" in r]


def test_the_tab_shows_tiles_chart_flags_and_days(browser, admin_server):
    page, requests, errors = _open(browser, admin_server)
    assert page.locator("#bh-kpis .card").count() == len(TRENDS["kpis"])
    sync_api.expect(page.locator("#bh-kpis")).to_contain_text("55.4 °C")         # hottest tj
    assert _bars(page, "temp.tj").count() == 5                                     # one per day
    sync_api.expect(page.locator("#bh-flags")).to_contain_text("Memory available low")
    sync_api.expect(page.locator("#bh-flags")).to_contain_text("day 2026-12-09")
    # Drawn at its own width, so 11 px text is 11 px (a fixed 640-wide frame
    # scaled it to 6 px on a phone).
    vb, shown = page.evaluate("""(() => { const s = document.querySelector('.bh-svg');
        return [s.viewBox.baseVal.width, s.getBoundingClientRect().width]; })()""")
    assert abs(vb - shown) <= 2, (vb, shown)
    assert page.locator("#bh-table tbody tr").count() == 5
    sync_api.expect(page.locator("#bh-table tbody tr").first).to_contain_text("2026-12-10")
    assert _posts(requests) == [] and errors == []
    # The page fits the phone: nothing wider than the viewport but the table's own scroller.
    assert page.evaluate("document.documentElement.scrollWidth") <= PHONE["width"]
    if SHOTS:
        page.screenshot(path=os.path.join(SHOTS, "lab-board-health-390.png"), full_page=True)
    page.context.close()


def test_per_mission_and_its_marks(browser, admin_server):
    page, requests, errors = _open(browser, admin_server, viewport=DESKTOP)
    page.select_option("#bh-group", "mission")
    assert page.locator("#bh-table tbody tr").count() == 2
    assert _bars(page, "temp.tj").count() == 1                            # only one has tj
    page.click("#bh-table .bh-marks")
    sync_api.expect(page.locator(".bh-marks-table")).to_contain_text("temp.tj")
    sync_api.expect(page.locator(".bh-marks-table")).to_contain_text("49.4 °C")
    page.select_option("#bh-group", "week")
    assert page.locator("#bh-table tbody tr").count() == len(TRENDS["weeks"])
    page.select_option("#bh-group", "day")
    assert _bars(page, "mem.available").count() == 5
    if SHOTS:
        page.screenshot(path=os.path.join(SHOTS, "lab-board-health-desktop.png"), full_page=True)
    assert _posts(requests) == [] and errors == []
    page.context.close()


def test_a_saved_summary_is_read_with_no_post(browser, admin_server):
    page, requests, errors = _open(browser, admin_server, summary=SAVED)
    page.locator("#bh-table .bh-sum").first.click()
    sync_api.expect(page.locator(".bh-summary-text")).to_contain_text("tj peaked at 55.4 C")
    sync_api.expect(page.locator(".bh-sum-row")).to_contain_text("$0.0180")
    assert not page.locator("#confirm").is_visible()
    assert _posts(requests) == [] and errors == []
    page.context.close()


def test_a_new_summary_asks_first_and_posts_once(browser, admin_server):
    page, requests, errors = _open(browser, admin_server)
    page.locator("#bh-table .bh-sum").first.click()
    sync_api.expect(page.locator("#confirm-body")).to_contain_text("One paid call")
    page.click("#confirm-cancel")
    page.wait_for_timeout(300)
    assert _posts(requests) == []
    page.locator("#bh-table .bh-sum").first.click()
    confirm(page)
    sync_api.expect(page.locator(".bh-summary-text")).to_contain_text("Memory available fell to 480 MB")
    posts = _posts(requests)
    assert len(posts) == 1 and errors == []
    page.context.close()


def test_a_gateway_timeout_says_it_is_still_writing(browser, admin_server):
    page, requests, errors = _open(browser, admin_server, post=({"message": "timeout"}, 504))
    page.locator("#bh-table .bh-sum").first.click()
    confirm(page)
    sync_api.expect(page.locator(".bh-sum-row")).to_contain_text("Still writing")
    assert len(_posts(requests)) == 1 and errors == []
    page.context.close()


# ---------- the review of 3.367 ----------


def test_one_being_written_is_shown_as_writing_with_no_ask(browser, admin_server):
    """Review: after a 504, Summary asked to pay again while the first call ran."""
    page, requests, errors = _open(browser, admin_server, get_status=({"pending": True}, 202))
    page.locator("#bh-table .bh-sum").first.click()
    sync_api.expect(page.locator(".bh-sum-row")).to_contain_text("Still writing")
    assert not page.locator("#confirm").is_visible()
    assert _posts(requests) == [] and errors == []
    page.context.close()


def test_a_stale_summary_offers_to_write_it_again(browser, admin_server):
    page, requests, errors = _open(browser, admin_server, summary={**SAVED, "stale": True})
    page.locator("#bh-table .bh-sum").first.click()
    sync_api.expect(page.locator(".bh-sum-row")).to_contain_text("have changed since this was written")
    assert _posts(requests) == []
    page.click(".bh-again")
    confirm(page)
    sync_api.expect(page.locator(".bh-summary-text")).to_contain_text("tj peaked")
    assert len(_posts(requests)) == 1 and errors == []
    page.context.close()


def test_an_error_says_the_service_reason(browser, admin_server):
    page, requests, errors = _open(browser, admin_server,
                                   post=({"detail": "that period's metrics are too large to summarise"}, 413))
    page.locator("#bh-table .bh-sum").first.click()
    confirm(page)
    sync_api.expect(page.locator(".bh-sum-row")).to_contain_text("too large to summarise")
    assert errors == []
    page.context.close()



# ---------- 3.367.F ----------


def test_missions_show_outcome_and_which_were_rebuilt(browser, admin_server):
    page, requests, errors = _open(browser, admin_server, viewport=DESKTOP)
    page.select_option("#bh-group", "mission")
    rows = page.locator("#bh-table tbody tr")
    sync_api.expect(page.locator("#bh-table thead")).to_contain_text("Outcome")
    sync_api.expect(rows.nth(0)).to_contain_text("found")
    sync_api.expect(rows.nth(0).locator(".bh-src")).to_have_count(0)
    sync_api.expect(rows.nth(1)).to_contain_text("cancelled")
    sync_api.expect(rows.nth(1).locator(".bh-src")).to_have_text("rebuilt")
    _pick(page, ["robot.link.cmd_rtt"])
    assert _bars(page, "robot.link.cmd_rtt").count() == 1
    sync_api.expect(_bars(page, "robot.link.cmd_rtt").locator("title")).to_contain_text("118 ms")
    page.select_option("#bh-group", "day")
    day9 = page.locator("#bh-table tbody tr", has_text="2026-12-09")
    sync_api.expect(day9.locator(".bh-src")).to_have_text("part rebuilt")
    assert page.locator("#bh-table tbody tr").count() == 5                  # its two parts are one day
    if SHOTS:
        page.select_option("#bh-group", "mission")
        page.screenshot(path=os.path.join(SHOTS, "lab-board-health-missions-desktop.png"), full_page=True)
    assert errors == []
    page.context.close()


def test_the_time_zone_moves_clock_times_not_days_and_is_kept(browser, admin_server):
    page, requests, errors = _open(browser, admin_server)
    tile = page.locator("#bh-kpis .card", has_text="Hottest tj").locator(".foot")
    sync_api.expect(tile).to_contain_text("UTC")
    utc = tile.inner_text()
    page.select_option("#bh-tz", "America/Chicago")
    sync_api.expect(tile).to_contain_text("CST")
    assert tile.inner_text() != utc
    # Days stay UTC days.
    sync_api.expect(page.locator("#bh-table tbody tr").first).to_contain_text("2026-12-10")
    page.reload(wait_until="load")
    page.wait_for_selector("#bh-kpis .card")
    assert page.locator("#bh-tz").input_value() == "America/Chicago"
    sync_api.expect(page.locator("#bh-kpis .card", has_text="Hottest tj").locator(".foot")).to_contain_text("CST")
    if SHOTS:
        page.screenshot(path=os.path.join(SHOTS, "lab-board-health-tz-390.png"), full_page=True)
    assert errors == []
    page.context.close()


def test_a_zone_change_keeps_an_open_summary_and_moves_mission_starts(browser, admin_server):
    page, requests, errors = _open(browser, admin_server, viewport=DESKTOP, summary=SAVED)
    page.select_option("#bh-group", "mission")
    start = page.locator("#bh-table tbody tr").first.locator(".bh-start")
    sync_api.expect(start).to_contain_text("05:03 UTC")                  # the fixture start, NOW - 25000
    page.locator("#bh-table .bh-sum").first.click()
    sync_api.expect(page.locator(".bh-summary-text")).to_be_visible()
    page.select_option("#bh-tz", "America/Chicago")
    sync_api.expect(start).to_contain_text("23:03 CST")
    sync_api.expect(page.locator(".bh-summary-text")).to_be_visible()   # not closed
    assert errors == []
    page.context.close()


# ---------- 3.367.H ----------


def test_refresh_says_it_is_refreshing_and_when_it_last_updated(browser, admin_server):
    page, requests, errors = _open(browser, admin_server, viewport=DESKTOP)
    sync_api.expect(page.locator("#bh-updated")).to_contain_text("Updated")
    page.evaluate("""(() => { window.__seen = []; const b = document.getElementById('bh-reload');
        new MutationObserver(() => window.__seen.push(b.textContent + '|' + b.disabled))
          .observe(b, { childList: true, characterData: true, subtree: true, attributes: true }); })()""")
    before = len([r for r in requests if "hw-trends" in r])
    page.click("#bh-reload")
    sync_api.expect(page.locator("#bh-reload")).to_have_text("Refresh")
    assert len([r for r in requests if "hw-trends" in r]) == before + 1
    assert "Refreshing…|true" in page.evaluate("window.__seen")       # it said so while it ran
    sync_api.expect(page.locator("#bh-reload")).to_be_enabled()
    assert errors == []
    page.context.close()


def test_several_metrics_line_up_and_counts_are_plain_bars(browser, admin_server):
    page, requests, errors = _open(browser, admin_server, viewport=DESKTOP)
    assert page.locator("#bh-chart .bh-strip").count() == 3                # the default three
    _pick(page, ["temp.tj", "mem.available", "robot.wheel.late_ticks"])
    assert page.locator("#bh-chart .bh-strip").count() == 3
    sync_api.expect(page.locator("#bh-pick-count")).to_have_text("3 chosen")

    def x_of(metric, rid):
        return page.locator(f'#bh-chart .bh-strip[data-metric="{metric}"] .bh-bar[data-id="{rid}"] rect').evaluate(
            "r => r.x.baseVal.value + r.width.baseVal.value / 2")
    assert x_of("temp.tj", "20261209") == x_of("mem.available", "20261209")   # same slot, same day
    assert _bars(page, "robot.wheel.late_ticks").first.get_attribute("class") == "bh-bar bh-count"
    sync_api.expect(page.locator('.bh-strip[data-metric="robot.wheel.late_ticks"] .bh-strip-head')).to_contain_text("count per day")
    page.reload()
    page.wait_for_selector("#bh-kpis .card")
    sync_api.expect(page.locator("#bh-pick-count")).to_have_text("3 chosen")   # kept in the browser
    assert page.locator('#bh-chart .bh-strip[data-metric="robot.wheel.late_ticks"]').count() == 1
    _pick(page, [])                                                       # none: a message, kept
    sync_api.expect(page.locator("#bh-chart")).to_contain_text("Choose a metric")
    page.reload()
    page.wait_for_selector("#bh-kpis .card")
    sync_api.expect(page.locator("#bh-pick-count")).to_have_text("0 chosen")
    if SHOTS:
        page.screenshot(path=os.path.join(SHOTS, "lab-board-health-H-desktop.png"), full_page=True)
    assert errors == []
    page.context.close()


def test_every_check_shows_its_result_on_a_phone(browser, admin_server):
    page, requests, errors = _open(browser, admin_server)
    rows = page.locator("#bh-checks tbody tr")
    assert rows.count() == 5
    sync_api.expect(page.locator("#bh-checks tr.bh-check-fail")).to_contain_text("Memory available stays at or above 500 MB")
    sync_api.expect(page.locator("#bh-checks tr.bh-check-fail")).to_contain_text("480 MB")
    sync_api.expect(page.locator("#bh-checks tr.bh-check-fail")).to_contain_text("Failed (1 day)")
    sync_api.expect(page.locator("#bh-checks tr", has_text="tj stays under 80 C")).to_contain_text("Passed")
    sync_api.expect(page.locator("#bh-checks tr", has_text="No throttling")).to_contain_text("No data")
    sync_api.expect(page.locator("#bh-flags")).to_contain_text("Where a check failed")
    sync_api.expect(page.locator("#bh-table tbody tr", has_text="2026-12-10").locator(".bh-open")).to_have_text("so far")
    assert page.evaluate("document.documentElement.scrollWidth") <= PHONE["width"]
    if SHOTS:
        page.locator("#bh-flags").scroll_into_view_if_needed()
        page.screenshot(path=os.path.join(SHOTS, "lab-board-health-H-390.png"), full_page=True)
    assert errors == []
    page.context.close()
