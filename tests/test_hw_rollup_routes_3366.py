# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.366 criterion 7: the walks API's rollup backup route, and the board's
sender that posts to it."""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from fastapi.testclient import TestClient

from control.walk_store import LocalWalkStore
from tests.test_hw_rollup_3366 import DEC9, _row
from tools.jetson import hw_metrics as hm
from tools.jetson import hw_rollup as hr

SECRET = "walks-s3cret-for-the-rollup-test"
TOKEN = {}          # 3.380.G: the rover's token, enrolled per test


def _enrol(store, rover="jetson"):
    from control import fleet_routes as fr
    TOKEN["t"] = fr.enrol(fr.registry_for(store), rover)
    return TOKEN["t"]


@pytest.fixture
def admin(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_SHARED_SECRET", SECRET)
    from control.admin_server import create_app
    store = LocalWalkStore(tmp_path / "walks")
    _enrol(store)
    return TestClient(create_app(store=store)), store


def _closed(tmp_path, job="find"):
    """A mission rollup exactly as the board closes it."""
    r = hr.Rollups(str(tmp_path / "board"))
    run = {"mission_id": "20261210T024355.812267Z-Running shoes", "job": job, "running": True}
    r.add(_row(DEC9 + 1, tj=55.0, mission=run))
    r.add(_row(DEC9 + 2, tj=51.0, mission=run))
    (closed,) = r.add(_row(DEC9 + 3))
    return closed


def _post(client, body, token=None, raw=None):
    return client.post("/metrics/hw-rollups", content=raw if raw is not None else json.dumps(body),
                       headers={"x-rover-token": token or TOKEN["t"], "content-type": "application/json"})


def test_a_boards_rollup_is_stored_beside_the_mission_metrics(admin, tmp_path):
    client, store = admin
    closed = _closed(tmp_path)
    r = _post(client, closed)
    assert r.status_code == 200, r.text
    name = "20261210T024355.812267Z-Running_shoes.json"
    # 3.380.K: a rover-token post goes to the rover's own container.
    assert r.json() == {"stored": f"metrics-hw-mission.jetson/{name}"}
    kept = store.read_json("metrics-hw-mission.jetson", name)
    assert kept["metrics"]["temp.tj"]["hi"] == 55.0 and kept["metrics"]["temp.tj"]["lo"] == 51.0
    assert kept["schema"] == 1 and kept["job"] == "find" and kept["stored_at"] > 0
    # A retry replaces it; it is never listed as a walk.
    assert _post(client, closed).status_code == 200
    walks = [w["name"] if isinstance(w, dict) else w for w in store.list_walks()]
    assert "metrics-hw-mission" not in walks and "metrics-hw-mission.jetson" not in walks


def test_a_day_rollup_goes_to_its_own_container(admin, tmp_path):
    client, store = admin
    r = hr.Rollups(str(tmp_path / "board"))
    r.add(_row(DEC9 + 86399))
    (day,) = r.add(_row(DEC9 + 86400))
    assert _post(client, day).json() == {"stored": "metrics-hw-day.jetson/20261209.json"}


def test_odd_ids_get_the_boards_own_safe_name(admin, tmp_path):
    """Review: the route and the board name an id the same way, within the
    store's 128 characters, so a long or odd id is stored, never refused."""
    client, store = admin
    closed = _closed(tmp_path)
    for rid, want in (("...", "x__.json"), ("", "x.json"), ("_a", "x_a.json"),
                      ("a" * 300, "a" * 112 + ".json")):
        r = _post(client, {**closed, "id": rid})
        assert r.json() == {"stored": f"metrics-hw-mission.jetson/{want}"}, (rid, r.text)
        assert hr.safe_name(rid) + ".json" == want
    assert _post(client, {**closed, "part": 2}).json() == {
        "stored": "metrics-hw-mission.jetson/20261210T024355.812267Z-Running_shoes.p2.json"}


def test_a_store_failure_is_retried_not_rejected(tmp_path, monkeypatch):
    """Review: a store that fails answers 503, which the board retries."""
    from control.walk_store import WalkStoreError
    monkeypatch.setenv("APP_SHARED_SECRET", SECRET)
    from control.admin_server import create_app
    store = LocalWalkStore(tmp_path / "walks")

    def boom(*a, **k):
        raise WalkStoreError("bucket unreachable")
    monkeypatch.setattr(store, "write_json", boom)
    _enrol(store)
    client = TestClient(create_app(store=store))
    assert _post(client, _closed(tmp_path)).status_code == 503


def test_the_rover_token_gates_it(admin, tmp_path):
    """3.380.G: the post takes the rover token, and a made-up one is refused.
    Until 3.380.E the walks secret is taken too, stored with no rover, so a
    walks deploy before the live board is enrolled keeps its rollups."""
    client, store = admin
    body = json.dumps(_closed(tmp_path))

    def walks(secret):
        return client.post("/metrics/hw-rollups", content=body,
                           headers={"x-app-secret": secret, "content-type": "application/json"})
    assert _post(client, json.loads(body), token="rvr_" + "A" * 43).status_code == 401
    assert _post(client, json.loads(body), token="wrong").status_code == 401
    assert walks("wrong").status_code == 401
    assert store.list_names("metrics-hw-mission") == []
    assert walks(SECRET).status_code == 200
    name = "20261210T024355.812267Z-Running_shoes.json"
    assert store.read_json("metrics-hw-mission", name)["rover"] is None
    assert _post(client, json.loads(body)).status_code == 200
    # 3.380.K: the rover's copy is in its own container; the pre-fleet one stays.
    assert store.read_json("metrics-hw-mission.jetson", name)["rover"] == "jetson"
    assert store.read_json("metrics-hw-mission", name)["rover"] is None
    # A row a rover stored in the pre-fleet container (3.380.G, before K) is
    # never replaced by the owner's post.
    store.write_json("metrics-hw-mission", name, {**json.loads(body), "rover": "jetson"})
    assert walks(SECRET).status_code == 409


def test_bad_bodies_are_refused(admin, tmp_path):
    client, store = admin
    closed = _closed(tmp_path)
    assert _post(client, None, raw=b"{cut").status_code == 400
    assert _post(client, None, raw=b"[1, 2]").status_code == 400
    assert _post(client, {**closed, "extra": 1}).status_code == 422
    assert _post(client, {**closed, "kind": "week"}).status_code == 422
    assert _post(client, {**closed, "schema": 2}).status_code == 422
    bad_mark = json.loads(json.dumps(closed))
    bad_mark["metrics"]["temp.tj"]["hi"] = "hot"
    assert _post(client, bad_mark).status_code == 422
    assert _post(client, {**closed, "part": 0}).status_code == 422
    nan = json.loads(json.dumps(closed))
    nan["metrics"]["temp.tj"]["hi"] = float("nan")
    assert _post(client, None, raw=json.dumps(nan).encode()).status_code == 422
    big = {**closed, "revisions": ["x" * 70000]}
    assert _post(client, big).status_code == 413
    assert store.list_names("metrics-hw-mission") == []


class _Sink(BaseHTTPRequestHandler):
    """Answers with the status the test sets; keeps what it got."""
    status = 200
    got = []

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        type(self).got.append((self.path, self.headers.get("x-rover-token"),
                               self.headers.get("x-app-secret"), json.loads(body)))
        self.send_response(type(self).status)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"{}")

    def log_message(self, *a):
        pass


@pytest.fixture
def sink():
    _Sink.got, _Sink.status = [], 200
    srv = HTTPServer(("127.0.0.1", 0), _Sink)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}/metrics/hw-rollups"
    srv.shutdown()


def test_the_sender_posts_with_the_rover_token_only(sink):
    hm.rollup_sender(sink, "w" * 20)("day-20261209.json", {"kind": "day"})
    assert _Sink.got == [("/metrics/hw-rollups", "w" * 20, None, {"kind": "day"})]


@pytest.mark.parametrize("code", [400, 409, 413, 422])
def test_a_refused_rollup_is_rejected_not_retried(sink, code, tmp_path):
    _Sink.status = code
    with pytest.raises(hr.Rejected):
        hm.rollup_sender(sink, "w" * 20)("x.json", {})
    (tmp_path / "outbox").mkdir()
    (tmp_path / "outbox" / "x.json").write_text("{}")
    ob = hr.Outbox(str(tmp_path), hm.rollup_sender(sink, "w" * 20))
    assert ob.tick() == 0
    assert sorted(p.name for p in (tmp_path / "outbox").iterdir()) == ["x.json.rejected"]
    assert ob.last_error.startswith("rejected: HTTP")


@pytest.mark.parametrize("code", [401, 404, 500, 503])
def test_a_failed_send_is_kept_for_later(sink, code, tmp_path):
    _Sink.status = code
    (tmp_path / "outbox").mkdir()
    (tmp_path / "outbox" / "x.json").write_text("{}")
    ob = hr.Outbox(str(tmp_path), hm.rollup_sender(sink, "w" * 20))
    assert ob.tick() == 0
    assert [p.name for p in (tmp_path / "outbox").iterdir()] == ["x.json"]


def test_the_rover_token_is_read_by_name(tmp_path):
    p = tmp_path / "s"
    p.write_text("VISION_SECRET=vvvvvvvvvvvvvvvv\nROVER_TOKEN=wwwwwwwwwwwwwwww\n")
    p.chmod(0o600)
    assert hm.read_secret(str(p), "ROVER_TOKEN") == "w" * 16
    assert hm.read_secret(str(p)) is None                       # no LOCAL_SECRET there


def test_the_board_to_the_route_end_to_end(admin, tmp_path):
    """What the board closes, its outbox sends and the route accepts."""
    client, store = admin
    _closed(tmp_path)

    def send(name, body):
        r = _post(client, body)
        if r.status_code in (400, 413, 422):
            raise hr.Rejected(str(r.status_code))
        r.raise_for_status()

    ob = hr.Outbox(str(tmp_path / "board"), send)
    assert ob.tick() == 1 and ob.pending() == []
    assert store.list_names("metrics-hw-mission.jetson") == ["20261210T024355.812267Z-Running_shoes.json"]


def test_an_open_rollup_is_stored_apart_from_the_closed_one(admin, tmp_path):
    """3.367.G, review: an open copy has its own name, so no order of
    requests can put it over the closed copy."""
    client, store = admin
    closed = _closed(tmp_path)
    name = "20261210T024355.812267Z-Running_shoes"
    assert _post(client, closed).json() == {"stored": f"metrics-hw-mission.jetson/{name}.json"}
    late = _post(client, {**closed, "open": True, "rows": 1})
    assert late.json() == {"stored": f"metrics-hw-mission.jetson/{name}.open.json"}
    kept = store.read_json("metrics-hw-mission.jetson", name + ".json")
    assert "open" not in kept and kept["rows"] == closed["rows"]
    assert store.read_json("metrics-hw-mission.jetson", name + ".open.json")["open"] is True
