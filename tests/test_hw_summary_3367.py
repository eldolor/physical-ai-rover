# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.367 criterion 3: on-demand written summaries of the board's metrics,
one paid call per new period, saved, with a fake Bedrock client."""

import json
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from control import hw_summary
from control.hw_rollup_routes import register_hw_rollup_routes
from control.walk_store import LocalWalkStore
from tests.test_hw_trends_3367 import _m, day, mission

MODEL = "us.anthropic.claude-opus-4-5-20251101-v1:0"     # config/models.json's judge


class FakeBedrock:
    def __init__(self, fail=False):
        self.calls, self.fail = [], fail

    def converse(self, **kw):
        self.calls.append(kw)
        if self.fail:
            raise RuntimeError("throttled")
        return {"output": {"message": {"content": [{"text": "tj peaked at 51.0 C."}]}},
                "usage": {"inputTokens": 1200, "outputTokens": 90}}


@pytest.fixture
def setup(tmp_path):
    store = LocalWalkStore(tmp_path / "walks")
    fake = FakeBedrock()
    app = FastAPI()
    register_hw_rollup_routes(app, store, lambda: None, summary_client=lambda: fake, model_id=MODEL)
    now = time.time()
    today = time.strftime("%Y%m%d", time.gmtime(now))
    yday = time.strftime("%Y%m%d", time.gmtime(now - 86400))
    store.write_json("metrics-hw-day", f"{yday}.json",
                     day(yday, now - 86400, **{"temp.tj": _m(40, 49, 45, 10, now - 86000, now - 85000)}))
    store.write_json("metrics-hw-day", f"{today}.json",
                     day(today, now - 60, **{"temp.tj": _m(41, 51, 46, 10, now - 50, now - 40),
                                             "mem.available": _m(450, 900, 700, 10, now - 30, 0, "MB")}))
    mid = time.strftime("%Y%m%dt%H%M%S.000000z-shoes", time.gmtime(now - 120))
    store.write_json("metrics-hw-mission", f"{mid}.json",
                     mission(mid, now - 120, **{"temp.tj": _m(44, 49, 46, 60, 1, 2)}))
    return TestClient(app), store, fake, today, yday, mid


def _post(c, **body):
    return c.post("/metrics/hw-summary", json=body)


def test_one_call_then_saved(setup):
    c, store, fake, today, yday, _ = setup
    r = _post(c, scope="day", id=today)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["saved"] is False and out["text"] == "tj peaked at 51.0 C."
    assert out["model_id"] == MODEL and out["tokens"] == {"input": 1200, "output": 90}
    assert out["cost_usd"] is not None and out["cost_usd"] > 0
    assert out["previous_id"] == yday and out["flags"] == 1       # memory under 500 MB
    assert len(fake.calls) == 1
    # Saved: a second POST and a GET make no call.
    assert _post(c, scope="day", id=today).json()["saved"] is True
    assert c.get("/metrics/hw-summary", params={"scope": "day", "id": today}).json()["text"]
    assert len(fake.calls) == 1
    # `again` on metrics that have not changed makes no call either.
    assert _post(c, scope="day", id=today, again=True).json()["saved"] is True
    assert len(fake.calls) == 1
    sent = fake.calls[0]["messages"][0]["content"][0]["text"].split("\n\n")[-1]
    assert out["input_bytes"] == len(sent.encode("utf-8"))         # bytes, not characters


def test_the_prompt_holds_only_numbers_and_flags(setup):
    c, _, fake, today, yday, _ = setup
    _post(c, scope="day", id=today)
    (call,) = fake.calls
    assert call["modelId"] == MODEL and call["inferenceConfig"] == {"maxTokens": hw_summary.MAX_TOKENS}
    (block,) = call["messages"][0]["content"]
    assert set(block) == {"text"}                                  # no image, no document
    data = json.loads(block["text"].split("\n\n")[-1])
    assert set(data) == {"scope", "previous", "flags"}
    assert data["scope"]["metrics"]["temp.tj"]["hi"] == 51 and data["previous"]["id"] == yday
    assert [f["flag"] for f in data["flags"]] == ["mem_low"]


def test_a_mission_and_a_week(setup):
    c, _, fake, today, _, mid = setup
    assert _post(c, scope="mission", id=mid).json()["previous_id"] is None
    from control import hw_trends
    assert _post(c, scope="week", id=hw_trends.iso_week(today)).status_code == 200
    assert len(fake.calls) == 2


def test_refusals_make_no_call(setup, monkeypatch):
    c, store, fake, today, _, _ = setup
    assert _post(c, scope="month", id=today).status_code == 422
    assert _post(c, scope="day", id="").status_code == 422
    assert _post(c, scope="day", id=today, extra=1).status_code == 422
    assert _post(c, scope="day", id="20200101").status_code == 404
    assert c.get("/metrics/hw-summary", params={"scope": "day", "id": today}).status_code == 404
    monkeypatch.setattr(hw_summary, "MAX_INPUT_BYTES", 50)
    assert _post(c, scope="day", id=today).status_code == 413
    assert fake.calls == []


def test_a_failed_call_saves_nothing(setup):
    c, store, fake, today, _, _ = setup
    fake.fail = True
    r = _post(c, scope="day", id=today)
    assert r.status_code == 502 and "RuntimeError" in r.text
    # The marker is cleared, not left to block: GET says none, a new POST calls.
    assert c.get("/metrics/hw-summary", params={"scope": "day", "id": today}).status_code == 404
    fake.fail = False
    assert _post(c, scope="day", id=today).json()["saved"] is False
    assert len(fake.calls) == 2


def test_not_configured_is_503_with_no_call(tmp_path):
    store = LocalWalkStore(tmp_path / "w")
    now = time.time()
    today = time.strftime("%Y%m%d", time.gmtime(now))
    store.write_json("metrics-hw-day", f"{today}.json", day(today, now - 60, **{"temp.tj": _m(1, 2, 1, 1, 0, 0)}))
    app = FastAPI()
    register_hw_rollup_routes(app, store, lambda: None)
    assert TestClient(app).post("/metrics/hw-summary", json={"scope": "day", "id": today}).status_code == 503


def test_the_secret_gates_both(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_SHARED_SECRET", "s" * 20)
    from control.admin_server import create_app
    c = TestClient(create_app(store=LocalWalkStore(tmp_path / "w")))
    assert c.post("/metrics/hw-summary", json={"scope": "day", "id": "x"}).status_code == 401
    assert c.get("/metrics/hw-summary", params={"scope": "day", "id": "x"}).status_code == 401


# ---------- the review of 3.367 ----------


def test_a_call_in_flight_is_202_not_a_second_call(setup):
    """Review: a 504 told the person to open Summary again; GET answered 404
    and the page offered a second paid call while the first still ran."""
    c, store, fake, today, _, _ = setup
    from control.hw_rollup_routes import SUMMARY_CONTAINER, summary_name
    store.write_json(SUMMARY_CONTAINER, summary_name("day", today),
                     {"pending": True, "started_at": time.time() - 5, "scope": "day", "id": today})
    assert c.get("/metrics/hw-summary", params={"scope": "day", "id": today}).status_code == 202
    assert _post(c, scope="day", id=today).status_code == 202
    assert fake.calls == []
    # A marker older than PENDING_S is a call that died: no longer blocks.
    store.write_json(SUMMARY_CONTAINER, summary_name("day", today),
                     {"pending": True, "started_at": time.time() - 600, "scope": "day", "id": today})
    assert _post(c, scope="day", id=today).json()["saved"] is False
    assert len(fake.calls) == 1


def test_a_summary_goes_stale_when_its_period_changes(setup):
    """Review: a week summarised on Wednesday was shown on Sunday as if whole."""
    c, store, fake, today, _, _ = setup
    _post(c, scope="day", id=today)
    q = {"scope": "day", "id": today}
    assert c.get("/metrics/hw-summary", params=q).json()["stale"] is False
    now = time.time()
    store.write_json("metrics-hw-day", f"{today}.json",
                     day(today, now - 60, **{"temp.tj": _m(41, 63, 50, 20, now - 50, now - 10)}))
    got = c.get("/metrics/hw-summary", params=q).json()
    assert got["stale"] is True and got["text"]
    assert _post(c, scope="day", id=today).json()["stale"] is True          # shown, not paid
    assert len(fake.calls) == 1
    assert _post(c, scope="day", id=today, again=True).json()["saved"] is False
    assert len(fake.calls) == 2


def test_two_ids_with_one_safe_name_do_not_share_a_summary(setup):
    from control.hw_rollup_routes import summary_name
    assert summary_name("mission", "a b") != summary_name("mission", "a_b")
    assert summary_name("mission", "x" * 150 + "1") != summary_name("mission", "x" * 150 + "2")


def test_a_store_failure_is_503(setup, monkeypatch):
    c, store, fake, today, _, _ = setup

    def boom(*a, **k):
        raise RuntimeError("SlowDown")          # botocore's ClientError is not an OSError
    monkeypatch.setattr(store, "list_names", boom)
    assert c.get("/metrics/hw-trends").status_code == 503
    assert _post(c, scope="day", id=today).status_code == 503
    assert fake.calls == []


def test_a_failed_save_after_a_paid_call_says_so(setup, monkeypatch):
    c, store, fake, today, _, _ = setup
    real = store.write_json

    def write(container, name, obj):
        if obj.get("text"):
            raise RuntimeError("AccessDenied")
        return real(container, name, obj)
    monkeypatch.setattr(store, "write_json", write)
    out = _post(c, scope="day", id=today).json()
    assert out["text"] and "not saved" in out["save_error"]
    assert len(fake.calls) == 1
    # The marker is cleared, so the page's "Summary will ask again" holds.
    assert c.get("/metrics/hw-summary", params={"scope": "day", "id": today}).status_code == 404


def test_the_model_is_told_a_period_was_rebuilt_and_how_it_ended():
    r = {"kind": "mission", "id": "m", "source": "reconstructed", "outcome": "cancelled", "metrics": {}}
    data = json.loads(hw_summary.build_input(r, None, []))
    assert data["scope"]["source"] == "reconstructed" and data["scope"]["outcome"] == "cancelled"


def test_a_closed_period_hashes_as_it_did_before_open_existed():
    """Review of G: an `open: null` key would have made every saved summary stale."""
    r = {"kind": "day", "id": "20261209", "metrics": {}}
    assert "open" not in json.loads(hw_summary.build_input(r, None, []))["scope"]
    assert json.loads(hw_summary.build_input({**r, "open": True}, None, []))["scope"]["open"] is True
