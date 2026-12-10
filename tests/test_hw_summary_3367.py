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
    # `again` asks once more.
    assert _post(c, scope="day", id=today, again=True).json()["saved"] is False
    assert len(fake.calls) == 2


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
    assert store.list_names("metrics-hw-summary") == []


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
