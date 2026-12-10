# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.366 criterion 5: `GET /brain/metrics`, the board metrics for the twin."""

import json
import time

import pytest
from fastapi.testclient import TestClient

SECRET = "s3cret-for-the-metrics-test"


@pytest.fixture
def brain(robot_over_asgi, monkeypatch):
    monkeypatch.setenv("ROUTE_PREFIX", "/brain")
    from control.brain_server import create_app
    app = create_app(robot_factory=lambda: robot_over_asgi)
    with TestClient(app) as client:
        yield client


def _latest(tmp_path, wall, **extra):
    p = tmp_path / "latest.json"
    p.write_text(json.dumps({"schema": 1, "wall": wall, "now": {"temp.tj": 52.6},
                             "units": {"temp.tj": "C"}, "mission": None,
                             "day": {"id": "20261210", "metrics": {
                                 "temp.tj": {"lo": 50.0, "hi": 55.0}}}, **extra}))
    return str(p)


def test_unconfigured_says_so(brain, monkeypatch):
    monkeypatch.delenv("HW_METRICS_LATEST", raising=False)
    r = brain.get("/brain/metrics")
    assert r.status_code == 200
    assert r.json() == {"configured": False, "stale": True, "age_s": None}
    monkeypatch.setenv("HW_METRICS_LATEST", "  ")                 # "" is unset
    assert brain.get("/brain/metrics").json()["configured"] is False


def test_fresh_file_is_served(brain, monkeypatch, tmp_path):
    monkeypatch.setenv("HW_METRICS_LATEST", _latest(tmp_path, time.time() - 1.0))
    body = brain.get("/brain/metrics").json()
    assert body["configured"] is True and body["stale"] is False
    assert 0.0 <= body["age_s"] <= 3.0
    assert body["now"] == {"temp.tj": 52.6}
    assert body["day"]["metrics"]["temp.tj"] == {"lo": 50.0, "hi": 55.0}


@pytest.mark.parametrize("age", [10.0, -30.0])
def test_old_or_future_file_is_stale(brain, monkeypatch, tmp_path, age):
    monkeypatch.setenv("HW_METRICS_LATEST", _latest(tmp_path, time.time() - age))
    body = brain.get("/brain/metrics").json()
    assert body["stale"] is True and body["now"] == {"temp.tj": 52.6}


def test_missing_bad_and_odd_files(brain, monkeypatch, tmp_path):
    monkeypatch.setenv("HW_METRICS_LATEST", str(tmp_path / "none.json"))
    body = brain.get("/brain/metrics").json()
    assert body == {"configured": True, "stale": True, "age_s": None,
                    "error": "no metrics file yet"}
    (tmp_path / "bad.json").write_text("{cut")
    monkeypatch.setenv("HW_METRICS_LATEST", str(tmp_path / "bad.json"))
    assert brain.get("/brain/metrics").json()["error"].startswith("unreadable metrics file")
    (tmp_path / "list.json").write_text("[1]")
    monkeypatch.setenv("HW_METRICS_LATEST", str(tmp_path / "list.json"))
    assert brain.get("/brain/metrics").json()["error"] == "metrics file is not an object"
    # The file cannot claim to be fresh: the route's own keys win.
    monkeypatch.setenv("HW_METRICS_LATEST",
                       _latest(tmp_path, time.time() - 60, stale=False, configured=False))
    body = brain.get("/brain/metrics").json()
    assert body["stale"] is True and body["configured"] is True
    # A non-number wall is stale, not an error.
    monkeypatch.setenv("HW_METRICS_LATEST", _latest(tmp_path, "soon"))
    assert brain.get("/brain/metrics").json()["stale"] is True


def test_the_secret_gates_it(brain, monkeypatch, tmp_path):
    monkeypatch.setenv("HW_METRICS_LATEST", _latest(tmp_path, time.time()))
    monkeypatch.setenv("APP_SHARED_SECRET", SECRET)
    assert brain.get("/brain/metrics").status_code == 401
    assert brain.get("/brain/metrics", headers={"x-app-secret": "wrong"}).status_code == 401
    r = brain.get("/brain/metrics", headers={"x-app-secret": SECRET})
    assert r.status_code == 200 and r.json()["stale"] is False
