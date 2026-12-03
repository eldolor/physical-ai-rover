"""Y18 (3.309) criterion b: the vision service logs the brain's mission ID.

`x-mission-id` is what the brain sends on every call (`robot/identity.py`'s
MISSION_HEADER); this service keeps a hand mirror of its cleaning rule
(its directory is its own build context). Each request logs one line that
carries the ID; a model failure's line carries it too; a request with no
header logs `-`; and the browser's preflight allows the header.
"""

import base64
import logging

import pytest
from fastapi.testclient import TestClient

import app as app_module

IMAGE_B64 = base64.b64encode(b"bytes").decode()
MID = "20261202T221500.123456Z-red_backpack"


@pytest.fixture
def client():
    return TestClient(app_module.app)


def _reply(*_a, **_k):
    return {"target_visible": False, "target_direction": "none", "target_reached": False,
            "obstacle_ahead": False, "room_guess": "kitchen", "action": "LEFT",
            "reasoning": "x"}


def _lines(caplog):
    return [r.getMessage() for r in caplog.records if r.name == "vision_analyze"]


def test_a_navigate_call_logs_its_mission_id(client, monkeypatch, caplog):
    monkeypatch.setattr(app_module, "describe_image_bytes_navigate", _reply)
    with caplog.at_level(logging.INFO, logger="vision_analyze"):
        r = client.post("/navigate", headers={"x-mission-id": MID},
                        json={"image_base64": IMAGE_B64, "target_object": "red backpack"})
    assert r.status_code == 200
    lines = _lines(caplog)
    assert any(line.startswith("POST /navigate -> 200 in ") and line.endswith(f"mission={MID}")
               for line in lines), lines


def test_every_route_logs_it_even_a_refused_one(client, caplog):
    with caplog.at_level(logging.INFO, logger="vision_analyze"):
        r = client.post("/navigate", headers={"x-mission-id": MID}, json={"image_base64": IMAGE_B64})
    assert r.status_code == 400
    assert any(line.startswith("POST /navigate -> 400") and line.endswith(f"mission={MID}")
               for line in _lines(caplog))


def test_a_model_failure_line_carries_it(client, monkeypatch, caplog):
    def boom(*_a, **_k):
        raise RuntimeError("bedrock down")
    monkeypatch.setattr(app_module, "describe_image_bytes_navigate", boom)
    with caplog.at_level(logging.INFO, logger="vision_analyze"):
        r = client.post("/navigate", headers={"x-mission-id": MID},
                        json={"image_base64": IMAGE_B64, "target_object": "red backpack"})
    assert r.status_code == 502
    assert f"Vision API call failed mission={MID}" in _lines(caplog)


def test_no_header_logs_a_dash_and_a_bad_one_is_cleaned(client, monkeypatch, caplog):
    monkeypatch.setattr(app_module, "describe_image_bytes_navigate", _reply)
    body = {"image_base64": IMAGE_B64, "target_object": "red backpack"}
    with caplog.at_level(logging.INFO, logger="vision_analyze"):
        client.post("/navigate", json=body)
        client.post("/navigate", headers={"x-mission-id": "a b\tc" + "x" * 400}, json=body)
    lines = [x for x in _lines(caplog) if x.startswith("POST /navigate")]
    assert lines[0].endswith("mission=-")
    tail = lines[1].split("mission=", 1)[1]
    assert tail.startswith("a_b_c") and len(tail) == app_module.MISSION_ID_MAX and " " not in tail


def test_the_mirror_cleans_as_the_brain_does():
    """The hand-kept mirror of robot/identity.py's rule (no repo import
    here, so the cases are written out, the same ones test_trace_header.py
    pins on the brain's side)."""
    cases = {"20261202T221500.1Z-red backpack": "20261202T221500.1Z-red_backpack",
             "café": "caf", "  ": None, None: None, "a\nb": "a_b",
             "box {lid}": "box__lid", 'a="b"': "a__b", "ok-1.2:3": "ok-1.2:3"}
    for raw, want in cases.items():
        assert app_module.clean_mission_id(raw) == want, raw


def test_the_preflight_allows_the_header():
    origin = app_module._allowed_origins()[0]
    r = TestClient(app_module.app).options(
        "/navigate", headers={"Origin": origin, "Access-Control-Request-Method": "POST",
                              "Access-Control-Request-Headers": "x-mission-id"})
    assert r.status_code == 200
    assert "x-mission-id" in r.headers.get("access-control-allow-headers", "").lower()
