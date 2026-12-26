# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.387 criteria 2 and 3: the walks API's live board snapshot
(`POST/GET /metrics/hw-now`) and the bucket rule that expires its old
versions."""

import json

import pytest
from fastapi.testclient import TestClient

from control import hw_rollup_routes as hrr
from control.walk_store import LocalWalkStore
from tests.test_fleet_retention_3380 import _template

SECRET = "walks-s3cret-for-the-now-test"
WALL = 1_766_100_000.0


@pytest.fixture
def admin(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_SHARED_SECRET", SECRET)
    from control import fleet_routes as fr
    from control.admin_server import create_app
    store = LocalWalkStore(tmp_path / "walks")
    tokens = {r: fr.enrol(fr.registry_for(store), r) for r in ("jetson", "rover2")}
    return TestClient(create_app(store=store)), store, tokens


def _snap(**over):
    body = {"schema": 1, "wall": WALL, "uptime_s": 3600.0, "boot_id": "b1",
            "mission_id": None,
            "metrics": {"temp.tj": [55.2, "C"], "power.VDD_IN": [7012.0, "mW"],
                        "mem.available": [2301.0, "MB"], "proc.brain.rss": [980.5, "MB"]}}
    body.update(over)
    return body


def _stored(store):
    try:
        return store.read_json("metrics-hw-now.jetson", "latest.json")
    except FileNotFoundError:
        return None


def _post(client, token, body=None, raw=None):
    return client.post("/metrics/hw-now", content=raw if raw is not None else json.dumps(body),
                       headers={"x-rover-token": token, "content-type": "application/json"})


def _get(client, rover=None, headers=None):
    q = f"?rover={rover}" if rover else ""
    return client.get("/metrics/hw-now" + q,
                      headers={"x-app-secret": SECRET} if headers is None else headers)


def test_post_needs_a_rover_token(admin):
    client, _, _ = admin
    assert _post(client, "not-a-token", _snap()).status_code == 401
    r = client.post("/metrics/hw-now", content=json.dumps(_snap()),
                    headers={"x-app-secret": SECRET, "content-type": "application/json"})
    assert r.status_code == 401


def test_a_snapshot_is_stored_over_the_last_one(admin, monkeypatch):
    client, store, tok = admin
    r = _post(client, tok["jetson"], _snap())
    assert r.status_code == 200, r.text
    assert r.json() == {"stored": "metrics-hw-now.jetson/latest.json"}
    assert _post(client, tok["jetson"], _snap(wall=WALL + 30,
                                              metrics={"temp.tj": [56.0, "C"]})).status_code == 200
    kept = store.read_json("metrics-hw-now.jetson", "latest.json")
    assert kept["wall"] == WALL + 30 and kept["metrics"] == {"temp.tj": [56.0, "C"]}
    assert kept["rover"] == "jetson" and kept["stored_at"] > 0
    assert store.list_names("metrics-hw-now.jetson") == ["latest.json"]
    # Never listed as a walk.
    walks = [w["name"] if isinstance(w, dict) else w for w in store.list_walks()]
    assert not [w for w in walks if w.startswith("metrics-")]


def test_over_4_kb_is_413_and_bad_bodies_are_refused(admin):
    client, store, tok = admin
    big = _snap(metrics={f"temp.z{i}": [1.0, "C"] for i in range(110)}, pad="x" * 4000)
    assert _post(client, tok["jetson"], big).status_code == 413
    r = client.post("/metrics/hw-now", content=b"{}", headers={
        "x-rover-token": tok["jetson"], "content-type": "application/json", "content-length": "999999"})
    assert r.status_code == 413
    assert _post(client, tok["jetson"], raw=b"{not json").status_code == 400
    assert _post(client, tok["jetson"], [1, 2]).status_code == 400
    assert _post(client, tok["jetson"], _snap(wall="soon")).status_code == 422
    assert _post(client, tok["jetson"], _snap(schema=2)).status_code == 422
    assert _post(client, tok["jetson"], raw=b'{"schema":1,"wall":NaN,"metrics":{}}').status_code in (400, 422)
    assert _stored(store) is None                 # nothing refused was written


def test_unlisted_fields_and_families_are_dropped(admin):
    client, store, tok = admin
    body = _snap(robot={"whole": "health"}, secret="x")
    body["metrics"].update({"robot.battery": [12.1, "V"], "mission.cloud_calls": [3.0, "count"],
                            "temp.bad name": [1.0, "C"], "temp.tj\n": [1.0, "C"]})
    assert _post(client, tok["jetson"], body).status_code == 200
    kept = store.read_json("metrics-hw-now.jetson", "latest.json")
    assert "robot" not in kept and "secret" not in kept
    assert set(kept["metrics"]) == {"temp.tj", "power.VDD_IN", "mem.available", "proc.brain.rss"}


def test_get_needs_the_walks_secret_and_a_rover_token_does_not_read(admin):
    client, _, tok = admin
    _post(client, tok["jetson"], _snap())
    assert _get(client, headers={}).status_code == 401
    assert _get(client, headers={"x-rover-token": tok["rover2"]}).status_code == 401


def test_get_is_404_with_none_and_says_the_age(admin, monkeypatch):
    client, _, tok = admin
    assert _get(client).status_code == 404
    monkeypatch.setattr(hrr.time, "time", lambda: WALL + 100.0)
    _post(client, tok["jetson"], _snap(wall=WALL + 5000.0))    # a board clock 80 min ahead
    monkeypatch.setattr(hrr.time, "time", lambda: WALL + 112.34)
    r = _get(client)
    assert r.status_code == 200
    out = r.json()
    assert out["age_s"] == 12.3 and out["metrics"]["temp.tj"] == [55.2, "C"]
    assert _get(client, rover="jetson").json()["age_s"] == 12.3


def test_each_rover_writes_and_is_read_as_its_own(admin):
    client, store, tok = admin
    _post(client, tok["jetson"], _snap(metrics={"temp.tj": [40.0, "C"]}))
    _post(client, tok["rover2"], _snap(metrics={"temp.tj": [70.0, "C"]}))
    assert _get(client).json()["metrics"]["temp.tj"] == [40.0, "C"]           # no rover: jetson
    assert _get(client, rover="rover2").json()["metrics"]["temp.tj"] == [70.0, "C"]
    assert _get(client, rover="rover2").json()["rover"] == "rover2"
    assert _get(client, rover="bad..id").status_code in (400, 422)


def test_a_store_failure_is_503(admin, monkeypatch):
    client, store, tok = admin

    def boom(*a, **k):
        raise OSError("disk")
    monkeypatch.setattr(store, "write_json", boom)
    assert _post(client, tok["jetson"], _snap()).status_code == 503
    monkeypatch.setattr(store, "read_json", boom)
    assert _get(client).status_code == 503


def test_3_the_bucket_expires_the_snapshots_old_versions_after_a_day():
    pr = _template("recordings-s3.yaml")["Resources"]["RecordingsBucket"]["Properties"]
    rules = {r["Id"]: r for r in pr["LifecycleConfiguration"]["Rules"]}
    r = rules["expire-hw-now-old-versions"]
    assert r == {"Id": "expire-hw-now-old-versions", "Status": "Enabled",
                 "Prefix": "recordings/metrics-hw-now", "NoncurrentVersionExpirationInDays": 1}
    # The prefix is where the walks store puts the container.
    env = _template("serverless.yaml")["Resources"]["WalksFunction"]["Properties"]["Environment"]["Variables"]
    assert r["Prefix"] == env["RECORDING_PREFIX"] + "/" + hrr.NOW_CONTAINER
    # The bucket-wide 90 days is unchanged for everything else.
    assert rules["expire-noncurrent-versions"]["NoncurrentVersionExpirationInDays"] == 90


def test_c_get_carries_each_rule_on_the_snapshot(admin):
    """3.387.C: the Now card's marks come from hw_trends.FLAGS, not a copy."""
    client, _, tok = admin
    _post(client, tok["jetson"], _snap(metrics={"temp.tj": [80.0, "C"], "mem.available": [500.0, "MB"]}))
    checks = {c["key"]: c for c in _get(client).json()["checks"]}
    assert set(checks) == {"mem_low", "throttled", "tj_hot"}          # late ticks is a rise: not here
    assert checks["tj_hot"]["status"] == "fail" and checks["tj_hot"]["value"] == 80.0   # >= 80 fails
    assert checks["mem_low"]["status"] == "pass"                     # < 500 fails; 500 passes
    assert checks["throttled"]["status"] == "no_data"
    assert checks["tj_hot"]["label"] == "tj stays under 80 C"


def test_c_now_checks_at_each_threshold():
    from control import hw_trends as ht
    def status(metric, v):
        return {c["metric"]: c["status"] for c in ht.now_checks({metric: [v, ""]})}[metric]
    assert status("mem.available", 499.9) == "fail" and status("mem.available", 500.0) == "pass"
    assert status("temp.tj", 79.9) == "pass" and status("temp.tj", 80.0) == "fail"
    assert status("throttle.max", 0.0) == "pass" and status("throttle.max", 1.0) == "fail"
    assert all(c["status"] == "no_data" for c in ht.now_checks({}))
