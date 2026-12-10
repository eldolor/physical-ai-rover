# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.367 criteria 1 and 2: the board's rollups read back as days, missions,
weeks, KPIs and flags, and GET /metrics/hw-trends."""

import calendar
import time

import pytest
from fastapi.testclient import TestClient

from control import hw_trends as ht
from control.walk_store import LocalWalkStore

SECRET = "walks-s3cret-for-the-trends-test"
DEC9 = float(calendar.timegm((2026, 12, 9, 0, 0, 0)))


def _m(lo, hi, mean, n, lo_at, hi_at, unit="C"):
    return {"unit": unit, "lo": lo, "lo_at": lo_at, "hi": hi, "hi_at": hi_at, "mean": mean, "n": n}


def day(day_id, start, **metrics):
    return {"schema": 1, "kind": "day", "id": day_id, "part": 1, "job": None,
            "start_wall": start, "end_wall": start + 86399, "rows": 100,
            "boot_ids": [], "revisions": [], "metrics": metrics}


def mission(mid, start, part=1, **metrics):
    return {"schema": 1, "kind": "mission", "id": mid, "part": part, "job": "find",
            "start_wall": start, "end_wall": start + 60, "rows": 60,
            "boot_ids": [], "revisions": [], "metrics": metrics}


def test_a_week_is_its_days_combined():
    d1 = day("20261207", DEC9 - 2 * 86400, **{"temp.tj": _m(40, 50, 45.0, 100, 1, 2)})
    d2 = day("20261208", DEC9 - 86400, **{"temp.tj": _m(38, 55, 50.0, 300, 3, 4)})
    w = ht.combine([d1, d2], "week", "2026-W50")
    tj = w["metrics"]["temp.tj"]
    assert (tj["lo"], tj["lo_at"], tj["hi"], tj["hi_at"]) == (38, 3, 55, 4)
    assert tj["mean"] == 48.75 and tj["n"] == 400              # (45*100 + 50*300) / 400
    assert w["rows"] == 200 and w["parts"] == 2
    assert ht.iso_week("20261207") == "2026-W50" and ht.iso_week("20261213") == "2026-W50"
    assert ht.iso_week("20261214") == "2026-W51"


def test_a_mission_in_parts_is_one_mission():
    a = mission("20261210t050211z-shoes", DEC9 + 100, 1, **{"temp.tj": _m(48, 60, 50, 10, 5, 6)})
    b = mission("20261210t050211z-shoes", DEC9 + 400, 2, **{"temp.tj": _m(45, 52, 48, 30, 7, 8)})
    t = ht.trends([b, a], DEC9 + 1000, 7)
    (m,) = t["missions"]
    assert m["parts"] == 2 and m["metrics"]["temp.tj"]["hi"] == 60
    assert m["metrics"]["temp.tj"]["lo"] == 45 and m["start_wall"] == DEC9 + 100


def test_kpis_and_the_window():
    old = day("20261120", DEC9 - 19 * 86400, **{"temp.tj": _m(40, 90, 50, 10, 1, 2)})
    d = day("20261209", DEC9, **{
        "temp.tj": _m(48, 61.5, 50, 100, DEC9 + 1, DEC9 + 2),
        "power.VDD_IN": _m(5000, 7200, 5600, 100, 0, DEC9 + 3, "mW"),
        "mem.available": _m(900, 2000, 1500, 100, DEC9 + 4, 0, "MB"),
        "robot.wheel.late_ticks": _m(3, 5, 4, 100, 0, 0, "count")})
    t = ht.trends([old, d], DEC9 + 3600, 14)
    k = {x["key"]: x for x in t["kpis"]}
    assert k["tj_hi"]["value"] == 61.5 and k["tj_hi"]["at"] == DEC9 + 2   # the old day is outside
    assert k["vdd_in_hi"]["value"] == 7200 and k["vdd_in_mean"]["value"] == 5600
    assert k["mem_available_lo"]["value"] == 900 and k["late_ticks_rise"]["value"] == 2
    assert k["brain_rss_hi"]["value"] is None and k["missions"]["value"] == 0
    assert [x["id"] for x in t["days"]] == ["20261209"]


def test_each_flag_fires_at_its_threshold_and_not_below():
    def one(**metrics):
        return {f["flag"] for f in ht.flags([day("20261209", DEC9, **metrics)], [])}
    assert one(**{"mem.available": _m(499.9, 900, 700, 10, 0, 0, "MB")}) == {"mem_low"}
    assert one(**{"mem.available": _m(500, 900, 700, 10, 0, 0, "MB")}) == set()
    assert one(**{"temp.tj": _m(40, 80, 50, 10, 0, 0)}) == {"tj_hot"}
    assert one(**{"temp.tj": _m(40, 79.9, 50, 10, 0, 0)}) == set()
    assert one(**{"throttle.max": _m(0, 1, 0.1, 10, 0, 0, "state")}) == {"throttled"}
    assert one(**{"throttle.max": _m(0, 0, 0, 10, 0, 0, "state")}) == set()
    assert one(**{"robot.wheel.late_ticks": _m(2, 3, 2, 10, 0, 0, "count")}) == {"late_ticks"}
    assert one(**{"robot.wheel.late_ticks": _m(2, 2, 2, 10, 0, 0, "count")}) == set()


def test_rss_growth_against_the_seven_days_before():
    days = [day(f"202612{d:02d}", DEC9 + (d - 9) * 86400,
                **{"proc.brain.rss": _m(900, rss, 950, 10, 0, d, "MB")})
            for d, rss in ((1, 1000), (5, 1200.0), (6, 1440.1), (14, 1800))]
    fired = [(f["id"], f["value"]) for f in ht.flags(days, []) if f["flag"] == "rss_growth"]
    # 5th: 1,000 * 1.2 = 1,200, not above. 6th: over 1,200 * 1.2. 14th: no
    # day in the 7 calendar days before it (the 6th is 8 days back).
    assert fired == [("20261206", 1440.1)]


def test_an_empty_window_is_empty_lists():
    t = ht.trends([], DEC9, 14)
    assert t["days"] == t["missions"] == t["weeks"] == t["flags"] == []
    assert all(k["value"] in (None, 0) for k in t["kpis"])


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_SHARED_SECRET", SECRET)
    from control.admin_server import create_app
    store = LocalWalkStore(tmp_path / "walks")
    return TestClient(create_app(store=store)), store


def _get(client, secret=SECRET, **q):
    return client.get("/metrics/hw-trends", params=q, headers={"x-app-secret": secret})


def test_the_route_reads_the_window(client):
    c, store = client
    today = time.strftime("%Y%m%d", time.gmtime())
    now = time.time()
    store.write_json("metrics-hw-day", f"{today}.json",
                     day(today, now - 60, **{"temp.tj": _m(40, 51, 45, 10, 1, 2)}))
    store.write_json("metrics-hw-day", "20200101.json",
                     day("20200101", 1577836800.0, **{"temp.tj": _m(40, 99, 45, 10, 1, 2)}))
    mid = time.strftime("%Y%m%dt%H%M%S.000000z-shoes", time.gmtime(now - 120))
    store.write_json("metrics-hw-mission", f"{mid}.json",
                     mission(mid, now - 120, **{"temp.tj": _m(44, 49, 46, 60, 1, 2)}))
    store.write_json("metrics-hw-mission", f"{mid}.p2.json",
                     mission(mid, now - 30, 2, **{"temp.tj": _m(43, 50, 46, 20, 1, 2)}))
    r = _get(c, days=7)
    assert r.status_code == 200, r.text
    t = r.json()
    assert [d["id"] for d in t["days"]] == [today]
    assert len(t["missions"]) == 1 and t["missions"][0]["parts"] == 2
    assert {k["key"]: k["value"] for k in t["kpis"]}["tj_hi"] == 51   # 2020's 99 is outside
    assert t["weeks"][0]["days"] == [today]


def test_the_route_refuses(client, monkeypatch):
    c, store = client
    assert _get(c, secret="wrong").status_code == 401
    assert _get(c, days=0).status_code == 422 and _get(c, days=91).status_code == 422
    assert _get(c).json()["days"] == []                       # no containers yet

    def boom(*a, **k):
        from control.walk_store import WalkStoreError
        raise WalkStoreError("bucket unreachable")
    monkeypatch.setattr(store, "list_names", boom)
    assert _get(c).status_code == 503


# ---------- the review of 3.367 ----------


def test_a_counter_that_went_back_is_not_counted_as_a_rise():
    """Review: a robot server restart (1,000 late ticks, then 0) read as a
    rise of 1,000 on a day with none."""
    ok = day("20261208", DEC9 - 86400, **{"robot.wheel.late_ticks": _m(2, 5, 3, 10, 10, 20, "count")})
    reset = day("20261209", DEC9, **{"robot.wheel.late_ticks": _m(0, 1000, 400, 10, 50, 20, "count")})
    t = ht.trends([ok, reset], DEC9 + 3600, 7)
    (k,) = [k for k in t["kpis"] if k["key"] == "late_ticks_rise"]
    assert k["value"] == 3 and k["resets"] == 1
    assert [(f["id"], f["value"]) for f in t["flags"] if f["flag"] == "late_ticks"] == [("20261208", 3)]


def test_a_day_with_a_bad_id_is_skipped_not_a_crash():
    bad = day("today", DEC9, **{"temp.tj": _m(40, 50, 45, 10, 0, 0)})
    good = day("20261209", DEC9, **{"temp.tj": _m(40, 50, 45, 10, 0, 0)})
    t = ht.trends([bad, good], DEC9 + 3600, 7)
    assert [d["id"] for d in t["days"]] == ["20261209"]


def test_the_first_day_of_a_window_gets_its_full_baseline():
    """Review: rss_growth on a window's first day depended on the window."""
    days = [day("20261201", DEC9 - 8 * 86400, **{"proc.brain.rss": _m(900, 1000, 950, 10, 0, 1, "MB")}),
            day("20261203", DEC9 - 6 * 86400, **{"proc.brain.rss": _m(900, 1300, 950, 10, 0, 1, "MB")})]
    for window in (7, 14):
        t = ht.trends(days, DEC9 + 3600, window)
        fired = [f["id"] for f in t["flags"] if f["flag"] == "rss_growth"]
        assert fired == ["20261203"], window
        assert ("20261201" in [d["id"] for d in t["days"]]) == (window == 14)


def test_a_week_cut_by_the_window_is_marked_partial():
    days = [day(f"202612{d:02d}", DEC9 + (d - 9) * 86400, **{"temp.tj": _m(40, 50, 45, 10, 0, 0)})
            for d in (7, 8, 9)]
    t = ht.trends(days, DEC9 + 3600, 2)                       # the 8th and 9th: Tue, Wed of W50
    assert [(w["id"], w["partial"]) for w in t["weeks"]] == [("2026-W50", True)]
    t = ht.trends(days, DEC9 + 3600, 7)                       # from the 3rd: W50 (Mon the 7th) whole
    assert [(w["id"], w["partial"]) for w in t["weeks"]] == [("2026-W50", False)]


# ---------- 3.367.F ----------


def test_a_day_in_parts_is_one_day_and_says_its_source():
    """A rebuilt stretch (part 900) and the logger's own part of one UTC day
    are one day; before F they were two rows with one id."""
    logger = day("20261209", DEC9, **{"temp.tj": _m(45, 50, 47, 100, DEC9 + 10, DEC9 + 20)})
    rebuilt = {**day("20261209", DEC9 + 3600, **{"temp.tj": _m(44, 52, 48, 300, DEC9 + 3700, DEC9 + 3800)}),
               "part": 900, "source": "reconstructed"}
    t = ht.trends([logger, rebuilt], DEC9 + 7200, 7)
    (d,) = t["days"]
    assert d["parts"] == 2 and d["source"] == "mixed"
    assert (d["metrics"]["temp.tj"]["lo"], d["metrics"]["temp.tj"]["hi"]) == (44, 52)
    assert d["metrics"]["temp.tj"]["n"] == 400 and d["rows"] == 200
    (w,) = t["weeks"]
    assert w["source"] == "mixed" and w["days"] == ["20261209"]
    only = ht.trends([rebuilt], DEC9 + 7200, 7)
    assert only["days"][0]["source"] == "reconstructed"
    assert ht.trends([logger], DEC9 + 7200, 7)["days"][0]["source"] == "logger"


def test_a_mission_carries_its_outcome():
    m = {**mission("20261209t000100.000000z-shoes", DEC9 + 60), "outcome": "cancelled", "source": "reconstructed"}
    (r,) = ht.trends([m], DEC9 + 3600, 7)["missions"]
    assert r["outcome"] == "cancelled" and r["source"] == "reconstructed"


def test_a_week_keeps_each_day_s_rise_across_its_parts():
    """Review of F: part 1 rose 100 -> 200, a restart, part 900 rose 0 -> 50.
    The day's rise is 150; the week and the window must say 150, not 0."""
    p1 = day("20261209", DEC9, **{"robot.wheel.late_ticks": _m(100, 200, 150, 10, DEC9 + 10, DEC9 + 20, "count")})
    p2 = {**day("20261209", DEC9 + 100, **{"robot.wheel.late_ticks": _m(0, 50, 25, 10, DEC9 + 30, DEC9 + 40, "count")}),
          "part": 900}
    t = ht.trends([p1, p2], DEC9 + 3600, 7)
    assert t["days"][0]["metrics"]["robot.wheel.late_ticks"]["rise"] == 150
    assert t["weeks"][0]["metrics"]["robot.wheel.late_ticks"]["rise"] == 150
    (k,) = [k for k in t["kpis"] if k["key"] == "late_ticks_rise"]
    assert k["value"] == 150 and k["resets"] == 0


def test_an_open_rollup_is_marked_open_in_its_period():
    """3.367.G: today's day, still being written, reads as open; a week holding it too."""
    closed = day("20261209", DEC9, **{"temp.tj": _m(40, 50, 45, 10, DEC9 + 1, DEC9 + 2, "C")})
    today = {**day("20261210", DEC9 + 86400, **{"temp.tj": _m(41, 52, 46, 10, DEC9 + 86401, DEC9 + 86402, "C")}),
             "open": True, "end_wall": DEC9 + 86400 + 3000}
    t = ht.trends([closed, today], DEC9 + 86400 + 3600, 7)
    by = {d["id"]: d["open"] for d in t["days"]}
    assert by == {"20261209": False, "20261210": True}
    assert t["weeks"][-1]["open"] is True


def test_a_closed_copy_wins_and_an_old_open_copy_is_no_longer_open():
    closed = day("20261209", DEC9, **{"temp.tj": _m(40, 50, 45, 10, DEC9 + 1, DEC9 + 2, "C")})
    early = {**day("20261209", DEC9, **{"temp.tj": _m(40, 44, 42, 3, DEC9 + 1, DEC9 + 2, "C")}), "open": True}
    t = ht.trends([early, closed], DEC9 + 86400, 7)
    (d,) = t["days"]
    assert d["open"] is False and d["parts"] == 1 and d["metrics"]["temp.tj"]["hi"] == 50
    stopped = {**early, "end_wall": DEC9 + 100}         # the logger stopped; nothing closed it
    t = ht.trends([stopped], DEC9 + 100 + ht.OPEN_STALE_S + 1, 7)
    assert t["days"][0]["open"] is False


def test_every_check_shows_passed_failed_or_no_data():
    """3.367.H: an empty flag list no longer reads as blank."""
    hot = day("20261209", DEC9, **{"temp.tj": _m(40, 85, 50, 10, DEC9 + 1, DEC9 + 2, "C"),
                                   "mem.available": _m(900, 2000, 1500, 10, DEC9 + 3, DEC9 + 4, "MB")})
    t = ht.trends([hot], DEC9 + 86400, 7)
    by = {c["key"]: c for c in t["checks"]}
    assert [c["key"] for c in t["checks"]] == ["mem_low", "late_ticks", "throttled", "tj_hot", "rss_growth"]
    assert by["tj_hot"]["status"] == "fail" and by["tj_hot"]["worst"] == {"value": 85, "scope": "day", "id": "20261209"}
    assert by["mem_low"]["status"] == "pass" and by["mem_low"]["worst"]["value"] == 900   # the lowest
    assert by["throttled"]["status"] == "no_data" and by["throttled"]["worst"] is None
    assert by["rss_growth"]["status"] == "no_data"
    assert by["tj_hot"]["failed"] == {"mission": 0, "day": 1}
    assert by["tj_hot"]["label"] == "tj stays under 80 C"


def test_rss_growth_passes_only_where_it_could_compare():
    """Review of H: a lone day was "Passed" though nothing came before it."""
    rss = lambda hi, t: {"proc.robot.rss": _m(hi - 10, hi, hi - 5, 10, t, t, "MB")}
    one = day("20261209", DEC9, **rss(300, DEC9))
    t = ht.trends([one], DEC9 + 86400, 7)
    assert {c["key"]: c["status"] for c in t["checks"]}["rss_growth"] == "no_data"
    two = [day("20261208", DEC9 - 86400, **rss(300, DEC9 - 86400)), one]
    t = ht.trends(two, DEC9 + 86400, 7)
    c = {c["key"]: c for c in t["checks"]}["rss_growth"]
    assert c["status"] == "pass" and c["checked"] == 1
    tiny = [day("20261208", DEC9 - 86400, **rss(0.03, DEC9 - 86400)), day("20261209", DEC9, **rss(5, DEC9))]
    t = ht.trends(tiny, DEC9 + 86400, 7)                 # a 0.0 threshold once divided by zero
    assert {c["key"]: c["status"] for c in t["checks"]}["rss_growth"] == "fail"
