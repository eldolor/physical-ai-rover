# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.285, Y19 follow-up: the three remaining local `require_secret`s compare in constant time (item 2)."""

import hmac

import pytest
from fastapi import HTTPException

SECRET = "s3cret-for-the-gate-test"

# ---------- item 2: constant-time compares ----------

def _gates():
    import service.local_vlm.server as vlm
    import sim.body_server as body
    import sim.sensor_server as sensor
    return [("local_vlm", vlm.require_secret), ("body", body.require_secret),
            ("sensor", sensor.require_secret)]


@pytest.fixture
def compare_spy(monkeypatch):
    calls = []
    real = hmac.compare_digest
    monkeypatch.setattr(hmac, "compare_digest", lambda a, b: (calls.append((a, b)), real(a, b))[1])
    return calls


@pytest.mark.parametrize("which", ["local_vlm", "body", "sensor"])
def test_item2_a_wrong_secret_goes_through_compare_digest(which, monkeypatch, compare_spy):
    monkeypatch.setenv("APP_SHARED_SECRET", SECRET)
    gate = dict(_gates())[which]
    with pytest.raises(HTTPException) as e:
        gate("not-the-secret")
    assert e.value.status_code == 401
    assert compare_spy, f"{which}'s require_secret did not use hmac.compare_digest"


@pytest.mark.parametrize("which", ["local_vlm", "body", "sensor"])
def test_item2_right_passes_wrong_missing_and_non_ascii_are_401(which, monkeypatch):
    monkeypatch.setenv("APP_SHARED_SECRET", SECRET)
    gate = dict(_gates())[which]
    gate(SECRET)
    for bad in ["", "wrong", SECRET + "x", "sécret-ünïcode"]:
        with pytest.raises(HTTPException) as e:
            gate(bad)
        assert e.value.status_code == 401


@pytest.mark.parametrize("which", ["local_vlm", "body", "sensor"])
def test_item2_no_secret_configured_stays_open(which, monkeypatch):
    monkeypatch.delenv("APP_SHARED_SECRET", raising=False)
    dict(_gates())[which]("anything")


