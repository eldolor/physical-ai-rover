# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.380.K (docs/plans/ros-alignment/3.380-board-backup.md): the board's
status posts, the owner's fleet list, and the 3.366 rollups per rover.

K's bars 1-5 (the section's Log), in the simulator's terms: the real walks
app (`control/admin_server.py`) on one fake S3 in process, H's fake cloud
for the board's own uploader over HTTP, 100 rovers.
"""

import gzip
import hashlib
import json
import time

import pytest
from fastapi.testclient import TestClient

from control import fleet_retention as fret
from control import fleet_routes as fr
from control.walk_store import S3WalkStore
from tests.test_board_backup_3380 import FakeCloud, _backup, _dead_url, _write
from tests.test_fleet_identity_3380 import ADMIN, WALKS, FakeS3, _admin, _enrol
from tests.test_hw_trends_3367 import _m, day, mission
from tools.jetson import backup as bk

N = 100
STATES = ("pending", "sent", "rejected", "gone", "archived")


@pytest.fixture
def cloud(monkeypatch):
    c = FakeCloud(monkeypatch)
    yield c
    c.close()


@pytest.fixture
def svc(monkeypatch):
    monkeypatch.setenv("APP_SHARED_SECRET", WALKS)
    monkeypatch.setenv("FLEET_ADMIN_SECRET", ADMIN)
    s3 = FakeS3()
    from control import backup_routes as br
    monkeypatch.setattr(br, "signing_client", lambda: s3)
    from control.admin_server import create_app
    return TestClient(create_app(store=S3WalkStore("bk", client=s3))), s3


def _status(i=0, **over):
    """A status as `Backup.status()` makes it, with counts that tell rovers apart."""
    st = {"board": "jetson", "at": 1796774400.0 + i,
          "counts": {s: {"files": 0, "bytes": 0} for s in STATES},
          "last_ok": 1796774000.0 + i, "last_error": None,
          "snapshot": {"at": 1796770000.0 + i, "date": "2026-12-09", "error": None}}
    st["counts"]["pending"] = {"files": i, "bytes": i * 1000}
    st["counts"]["rejected"] = {"files": i % 3, "bytes": (i % 3) * 7}
    st["counts"]["archived"] = {"files": i % 7, "bytes": (i % 7) * 11}
    st["counts"]["sent"] = {"files": 10 + i, "bytes": 99 * i}
    st.update(over)
    return st


def _post_status(client, token, body, raw=None):
    return client.post("/metrics/board-backup/status", content=raw if raw is not None else json.dumps(body),
                       headers={"x-rover-token": token, "content-type": "application/json"})


def _rovers(client, secret=ADMIN, **headers):
    h = {"x-fleet-admin-secret": secret} if secret is not None else {}
    return client.get("/metrics/fleet/rovers", headers={**h, **headers})


def _manifest(*entries):
    header = {"format": 1, "git": None, "unsent": {"files": 0, "bytes": 0}}
    lines = [json.dumps(header)] + [json.dumps(e) for e in entries]
    return gzip.compress(("\n".join(lines) + "\n").encode(), mtime=0)


def _snapshot_for(client, s3, rover, token, i):
    """A snapshot recorded by the real route: one live file, and `i % 4`
    archived ones (3.380.F's sixth element)."""
    entries = []
    for j in range(1 + i % 4):
        data = f"{rover} file {j}".encode()
        sha = hashlib.sha256(data).hexdigest()
        s3.objects[f"fleet/{rover}/blobs/{sha}"] = data
        row = [f"recordings/f{j}.bin", sha, len(data), 1, 420]
        if j:
            row.append("archived")
        entries.append(row)
    gz = _manifest(*entries)
    sha = hashlib.sha256(gz).hexdigest()
    s3.objects[f"fleet/{rover}/blobs/{sha}"] = gz
    r = client.post("/metrics/board-backup/snapshot", json={"sha256": sha, "size": len(gz)},
                    headers={"x-rover-token": token})
    assert r.status_code == 200, r.text
    return r.json()


# ---------- bar 1: the board's status posts ----------

class _Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


def _counting(b):
    calls = []
    real = b.post

    def post(url, token, body, *a, **k):
        if url.endswith("/status"):
            calls.append(body)
        return real(url, token, body, *a, **k)
    b.post = post
    return calls


def test_bar_1_the_board_posts_its_status_after_a_pass(tmp_path, cloud):
    for n in range(3):
        _write(str(tmp_path / "recordings" / f"m{n}.bin"), f"bytes {n}".encode() * 50)
    clock = _Clock(time.time())
    b = _backup(tmp_path, cloud.url, cloud.token, clock=clock)
    posts = _counting(b)
    b.run(once=True)
    assert len(posts) == 1
    held = json.loads(cloud.s3.objects["fleet/jetson/status.json"]["data"])
    local = json.loads((tmp_path / "state" / "status.json").read_text())
    assert held["rover"] == "jetson" and held["received_at"] > 0
    assert held["status"]["counts"]["sent"] == {"files": 3, "bytes": local["counts"]["sent"]["bytes"]}
    assert set(held["status"]["counts"]) == set(STATES)
    mine = {k: v for k, v in local.items() if k not in ("at", "post", "roots")}
    assert {k: v for k, v in held["status"].items() if k != "at"} == mine
    assert "roots" in local and "roots" not in held["status"]      # local paths stay on the board
    assert local["post"] == {"at": clock.t, "error": None}
    assert held["status"]["snapshot"]["date"] and isinstance(held["status"]["snapshot"]["at"], float)
    # Unchanged: again only after STATUS_EVERY_S.
    clock.t += 60
    b.run(once=True)
    assert len(posts) == 1
    clock.t += bk.STATUS_EVERY_S - 59
    b.run(once=True)
    assert len(posts) == 2
    # Changed (a new file sent): at once.
    clock.t += 60
    _write(str(tmp_path / "recordings" / "m9.bin"), b"new" * 99)
    b.run(once=True)
    assert len(posts) == 3 and posts[-1]["counts"]["sent"]["files"] == 4


@pytest.mark.parametrize("fault", ["outage", "refused", "revoked"])
def test_bar_1_a_failed_status_post_never_stops_a_pass(tmp_path, cloud, fault):
    _write(str(tmp_path / "recordings" / "a.bin"), b"a" * 100)
    clock = _Clock(time.time())
    b = _backup(tmp_path, cloud.url, cloud.token, clock=clock)
    real = b.post

    def post(url, token, body, *a, **k):
        if url.endswith("/status"):
            if fault == "outage":
                raise bk.Transport("status URLError: down")
            if fault == "refused":
                raise bk.Refused("422 not a status")
        return real(url, token, body, *a, **k)
    b.post = post
    if fault == "revoked":
        b.run(once=True)                           # the files go up first
        fr.revoke(fr.registry_for(cloud.store), "jetson")
        clock.t += 1
        _write(str(tmp_path / "recordings" / "b.bin"), b"b" * 100)
        before = cloud.s3.objects["fleet/jetson/status.json"]["data"]
        b.run(once=True)                           # 401 on the presign and on the status
        assert cloud.s3.objects["fleet/jetson/status.json"]["data"] == before
        assert "401" in b.status_error
        local = json.loads((tmp_path / "state" / "status.json").read_text())
        assert local["post"]["error"] == b.status_error
        return
    b.run(once=True)
    assert "fleet/jetson/status.json" not in cloud.s3.objects
    assert b.ledger.counts()["sent"]["files"] == 1          # the pass did its work
    assert b.status_error
    local = json.loads((tmp_path / "state" / "status.json").read_text())
    assert local["post"] == {"at": None, "error": b.status_error}
    b.post = real                                   # the next pass posts, though nothing changed
    clock.t += 1
    b.run(once=True)
    assert "fleet/jetson/status.json" in cloud.s3.objects and b.status_error is None


def test_bar_1_in_an_outage_a_status_post_waits_status_every_s(tmp_path):
    """Review of K: a dead link does not add a timeout to every pass."""
    _write(str(tmp_path / "recordings" / "a.bin"), b"a" * 100)
    clock = _Clock(time.time())
    b = _backup(tmp_path, _dead_url(), "rvr_" + "A" * 43, clock=clock)
    tried = []
    real = b.post

    def post(url, token, body, *a, **k):
        if url.endswith("/status"):
            tried.append(clock.t)
        return real(url, token, body, *a, **k)
    b.post = post
    for _ in range(12):                            # 11 min of passes a minute apart
        b.run(once=True)
        clock.t += 60
    assert len(tried) == 2 and tried[1] - tried[0] >= bk.STATUS_EVERY_S
    assert b.last_error and b.status_error


def test_bar_1_a_long_board_label_is_cut_to_the_routes_limit(tmp_path, cloud):
    _write(str(tmp_path / "recordings" / "a.bin"), b"a" * 100)
    b = bk.Backup("b" * 70, [bk.Root(f"recordings={tmp_path / 'recordings'}")], str(tmp_path / "state"),
                  cloud.url, cloud.token, rate_bps=0, git=lambda wt: None)
    b.run(once=True)
    held = json.loads(cloud.s3.objects["fleet/jetson/status.json"]["data"])
    assert held["status"]["board"] == "b" * 64 and b.status_error is None


def test_bar_1_no_token_posts_nothing(tmp_path, cloud):
    b = _backup(tmp_path, cloud.url, None)
    posts = _counting(b)
    b.run(once=True)
    assert posts == [] and "fleet/jetson/status.json" not in cloud.s3.objects


# ---------- bar 2: the fleet list ----------

def test_bar_2_the_fleet_list_over_100_rovers(svc):
    client, s3 = svc
    rovers = [f"r{i}" for i in range(N)]
    tokens = {r: _enrol(client, r) for r in rovers}
    snaps = {}
    for i, r in enumerate(rovers):
        err = f"put 503 slow down {i}" if i % 10 == 0 else None
        assert _post_status(client, tokens[r], _status(i, last_error=err)).status_code == 200
        snaps[r] = _snapshot_for(client, s3, r, tokens[r], i)
        if i % 2 == 0:                             # J's own writer
            rep = {"rover": r, "date": "2026-12-13", "snapshots": 3, "kept": 3, "deleted": 0,
                   "rewritten": 0, "forgotten": 0, "freed": i, "erased": 0, "done": True, "error": None}
            fret._save_state(s3, "bk", r, rep, 1796774400.0 + i)
    calls = {"get": 0, "list": 0}
    get, lst = s3.get_object, s3.list_objects_v2

    def counted_get(**kw):
        calls["get"] += 1
        return get(**kw)

    def counted_list(**kw):
        calls["list"] += 1
        return lst(**kw)
    s3.get_object, s3.list_objects_v2 = counted_get, counted_list
    r = _rovers(client)
    s3.get_object, s3.list_objects_v2 = get, lst
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    out = r.json()
    assert out["count"] == N and out["unread"] == 0 and not out["truncated"]
    assert calls["get"] + calls["list"] <= 5 * N + 1, calls
    rows = {row["rover"]: row for row in out["rovers"]}
    assert sorted(rows) == sorted(rovers)
    for i, rv in enumerate(rovers):
        row, st = rows[rv], _status(i)
        assert row["active"] is True and row["revoked_at"] is None and row["errors"] == {}
        assert row["pending"] == st["counts"]["pending"]
        assert row["rejected"] == st["counts"]["rejected"]
        assert row["archived"] == {**st["counts"]["archived"], "in_snapshot": i % 4}
        assert row["status"]["counts"] == st["counts"]
        assert row["last_error"] == (f"put 503 slow down {i}" if i % 10 == 0 else None)
        assert row["last_backup"]["sent_at"] == st["last_ok"]
        assert row["last_backup"]["snapshot_date"] == snaps[rv]["date"]
        assert row["snapshot"]["files"] == 1 + i % 4 and row["snapshot"]["archived"] == i % 4
        assert row["last_backup"]["snapshot_at"] == row["snapshot"]["received_at"] > 0
        if i % 2 == 0:
            assert row["retention"]["done"] is True and row["retention"]["freed"] == i
            assert row["retention"]["date"] == "2026-12-13" and row["retention"]["at"] == 1796774400.0 + i
        else:
            assert row["retention"] is None


def test_bar_2_a_rover_that_never_posted_and_damaged_objects(svc):
    client, s3 = svc
    toks = {r: _enrol(client, r) for r in ("quiet", "bad-status", "no-counts", "bad-retention", "bad-pointer")}
    for r in ("bad-status", "no-counts", "bad-retention", "bad-pointer"):
        assert _post_status(client, toks[r], _status(3)).status_code == 200
        _snapshot_for(client, s3, r, toks[r], 1)
    s3.objects["fleet/bad-status/status.json"] = b"{cut"
    s3.objects["fleet/no-counts/status.json"] = json.dumps({"rover": "no-counts", "status": {"counts": 5}}).encode()
    s3.objects["fleet/bad-retention/retention.json"] = b"[1, 2]"
    (ptr,) = [k for k in s3.objects if k.startswith("fleet/bad-pointer/snapshots/")]
    s3.objects[ptr] = b"not json"
    r = _rovers(client)
    assert r.status_code == 200, r.text
    rows = {row["rover"]: row for row in r.json()["rovers"]}
    q = rows["quiet"]
    assert q["status"] is None and q["snapshot"] is None and q["retention"] is None and q["errors"] == {}
    assert q["pending"] == {"files": 0, "bytes": 0} and q["last_backup"]["snapshot_date"] is None
    assert set(rows["bad-status"]["errors"]) == {"status"} and rows["bad-status"]["status"] is None
    assert rows["bad-status"]["snapshot"]["files"] == 2          # the rest still lists
    assert rows["no-counts"]["errors"] == {"status": "damaged: no counts"}
    assert rows["no-counts"]["status"] is None and rows["no-counts"]["snapshot"]["files"] == 2
    assert set(rows["bad-retention"]["errors"]) == {"retention"}
    assert rows["bad-retention"]["status"]["counts"]["pending"]["files"] == 3
    bp = rows["bad-pointer"]
    assert set(bp["errors"]) == {"snapshot"} and bp["snapshot"] is None
    assert bp["last_backup"]["snapshot_date"] is not None      # the listing still says which day


def test_bar_2_a_nan_or_infinity_in_a_stored_object_lists_as_null(svc):
    """Review of K: `json.loads` reads NaN, which the answer cannot carry."""
    client, s3 = svc
    tok = _enrol(client, "r1")
    assert _post_status(client, tok, _status(4)).status_code == 200
    _snapshot_for(client, s3, "r1", tok, 1)
    s3.objects["fleet/r1/retention.json"] = b'{"date": "2026-12-13", "freed": NaN, "at": Infinity, "done": true}'
    (ptr,) = [k for k in s3.objects if k.startswith("fleet/r1/snapshots/")]
    s3.objects[ptr] = s3.objects[ptr].replace(b'"files": 2', b'"files": -Infinity')
    held = json.loads(s3.objects["fleet/r1/status.json"])
    held["status"]["counts"]["pending"] = {"files": float("inf"), "bytes": float("nan")}
    s3.objects["fleet/r1/status.json"] = json.dumps(held).encode()
    r = _rovers(client)
    assert r.status_code == 200, r.text
    (row,) = r.json()["rovers"]
    assert row["retention"]["freed"] is None and row["retention"]["at"] is None
    assert row["snapshot"]["files"] is None and row["pending"] == {"files": 0, "bytes": 0}


def test_bar_2_past_the_budget_the_rest_list_as_unread(svc, monkeypatch):
    client, s3 = svc
    for i in range(20):
        _enrol(client, f"r{i}")
    monkeypatch.setattr(fr, "LIST_BUDGET_S", 0.0)
    r = _rovers(client)
    assert r.status_code == 200
    out = r.json()
    assert out["count"] == 20 and out["unread"] == 20
    assert all(row == {"rover": row["rover"], "unread": True} for row in out["rovers"])


@pytest.mark.timing
def test_bar_2_a_hung_read_lists_its_rover_unread_and_the_rest_answer(svc, monkeypatch):
    """Review of K: a read running when the budget ends is not waited for."""
    client, s3 = svc
    toks = {f"r{i}": _enrol(client, f"r{i}") for i in range(5)}
    for i, (r, t) in enumerate(toks.items()):
        assert _post_status(client, t, _status(i)).status_code == 200
    real = s3.get_object

    def slow(**kw):
        if kw["Key"] == "fleet/r3/status.json":
            time.sleep(3.0)
        return real(**kw)
    s3.get_object = slow
    monkeypatch.setattr(fr, "LIST_BUDGET_S", 0.5)
    monkeypatch.setattr(fr, "LIST_GRACE_S", 0.2)
    t0 = time.monotonic()
    r = _rovers(client)
    took = time.monotonic() - t0
    assert r.status_code == 200 and took < 2.0, took
    rows = {row["rover"]: row for row in r.json()["rovers"]}
    assert rows["r3"] == {"rover": "r3", "unread": True}
    assert all(rows[f"r{i}"]["pending"]["files"] == i for i in (0, 1, 2, 4))
    hung = [t for t in __import__("threading").enumerate() if t.name == "fleet-list" and t.is_alive()]
    assert hung and all(t.daemon for t in hung)              # left to finish, never holding exit


def test_bar_2_a_row_cut_by_the_budget_keeps_what_it_read(svc, monkeypatch):
    client, s3 = svc
    tok = _enrol(client, "r1")
    assert _post_status(client, tok, _status(6)).status_code == 200
    reg = fr.registry_for(S3WalkStore("bk", client=s3))
    clock = iter([0.0, 0.0, 100.0])                        # record and status read, then late
    monkeypatch.setattr(fr, "_now", lambda: next(clock, 100.0))
    row = fr.fleet_row(reg, "r1", deadline=50.0)
    assert row["unread"] is True and row["errors"] == {
        "budget": "the list's time ran out before retention, snapshot list, latest snapshot"}
    assert row["active"] is True and row["pending"]["files"] == 6 and row["retention"] is None
    clock = iter([0.0, 100.0])                             # the record only
    monkeypatch.setattr(fr, "_now", lambda: next(clock, 100.0))
    row = fr.fleet_row(reg, "r1", deadline=50.0)
    assert row["active"] is True and row["pending"] is None and row["rejected"] is None
    assert row["archived"] == {"files": None, "bytes": None, "in_snapshot": None}
    clock = iter([100.0])                                  # nothing read: a bare row
    monkeypatch.setattr(fr, "_now", lambda: next(clock, 100.0))
    assert fr.fleet_row(reg, "r1", deadline=50.0) == {"rover": "r1", "unread": True}


@pytest.mark.timing
def test_bar_2_one_calls_hung_reads_never_starve_the_next(svc, monkeypatch):
    """Review of K: a shared pool full of one call's hung reads 503'd the next."""
    client, s3 = svc
    toks = {f"r{i}": _enrol(client, f"r{i}") for i in range(20)}
    for i, (r, t) in enumerate(toks.items()):
        assert _post_status(client, t, _status(i)).status_code == 200
    real = s3.get_object
    hang = {"on": True}

    def slow(**kw):
        if hang["on"] and kw["Key"].endswith("/status.json"):
            time.sleep(2.0)
        return real(**kw)
    s3.get_object = slow
    monkeypatch.setattr(fr, "LIST_BUDGET_S", 0.3)
    monkeypatch.setattr(fr, "LIST_GRACE_S", 0.1)
    first = _rovers(client)
    assert first.status_code == 200 and first.json()["unread"] == 20
    hang["on"] = False                                     # the store is well again; 16 threads still hung
    monkeypatch.setattr(fr, "LIST_BUDGET_S", 5.0)          # only starvation under test
    second = _rovers(client)
    assert second.status_code == 200 and second.json()["unread"] == 0


def test_bar_2_a_cut_at_the_pointer_keeps_the_date_and_names_the_read(svc, monkeypatch):
    client, s3 = svc
    tok = _enrol(client, "r1")
    snap = _snapshot_for(client, s3, "r1", tok, 0)
    clock = iter([0.0, 0.0, 0.0, 0.0, 100.0])              # record, status, retention, listing; late
    monkeypatch.setattr(fr, "_now", lambda: next(clock, 100.0))
    row = fr.fleet_row(fr.registry_for(S3WalkStore("bk", client=s3)), "r1", deadline=50.0)
    assert row["last_backup"]["snapshot_date"] == snap["date"] and row["snapshot"] is None
    assert row["errors"]["budget"] == "the list's time ran out before latest snapshot"


def test_bar_2_a_listing_that_fails_says_so(svc, monkeypatch):
    client, s3 = svc
    _enrol(client, "r1")

    def broken(prefix, limit=0):
        raise ValueError("odd")
    reg = fr.registry_for(S3WalkStore("bk", client=s3))
    monkeypatch.setattr(reg, "keys", broken)
    with pytest.raises(fr.FleetError, match="failed: ValueError"):
        fr.fleet_list(reg)


def test_bar_2_threads_alive_across_calls_are_capped(svc, monkeypatch):
    client, s3 = svc
    _enrol(client, "r1")
    monkeypatch.setattr(fr, "_LIVE", __import__("threading").BoundedSemaphore(0))
    r = _rovers(client)                                    # every thread slot held by hung reads
    assert r.status_code == 503 and "still hung" in r.json()["detail"]
    monkeypatch.setattr(fr, "_LIVE", __import__("threading").BoundedSemaphore(2))
    for _ in range(5):                                     # a finished thread gives its slot back
        r = _rovers(client)
        assert r.status_code == 200 and r.json()["unread"] == 0


@pytest.mark.timing
def test_bar_2_a_hung_rover_listing_is_503(svc, monkeypatch):
    client, s3 = svc
    _enrol(client, "r1")
    real = s3.list_objects_v2

    def slow(**kw):
        if kw["Prefix"] == "fleet/rovers/":
            time.sleep(1.0)
        return real(**kw)
    s3.list_objects_v2 = slow
    monkeypatch.setattr(fr, "LIST_BUDGET_S", 0.1)
    monkeypatch.setattr(fr, "LIST_GRACE_S", 0.1)
    assert _rovers(client).status_code == 503


def test_bar_2_an_unreadable_registry_is_503(svc):
    client, s3 = svc
    _enrol(client, "r1")

    def boom(**kw):
        raise RuntimeError("SlowDown")
    s3.list_objects_v2 = boom
    assert _rovers(client).status_code == 503


# ---------- bar 3: criterion 10's status half ----------

def test_bar_3_no_rover_writes_or_reads_another_rovers_status(svc):
    client, s3 = svc
    rovers = [f"r{i}" for i in range(N)]
    tokens = {r: _enrol(client, r) for r in rovers}
    hostile = [_post_status(client, tokens[r], {**_status(i), "rover": rovers[(i + 1) % N]})
               for i, r in enumerate(rovers)]
    assert [h.status_code for h in hostile] == [422] * N
    assert not any(k.endswith("/status.json") for k in s3.objects)
    for i, r in enumerate(rovers):
        # The board label is a label: r17 calling itself "r18" still lands under r17.
        body = _status(i, board=rovers[(i + 1) % N])
        resp = _post_status(client, tokens[r], body)
        assert resp.json() == {"stored": f"fleet/{r}/status.json"}
    held = {k for k in s3.objects if k.endswith("/status.json")}
    assert held == {f"fleet/{r}/status.json" for r in rovers}
    for i, r in enumerate(rovers):
        obj = json.loads(s3.objects[f"fleet/{r}/status.json"])
        assert obj["rover"] == r and obj["status"]["counts"]["pending"]["files"] == i
    calls = []
    for r in rovers:
        t = tokens[r]
        calls += [_rovers(client, secret=None, **{"x-rover-token": t}),
                  _rovers(client, secret=t),
                  _rovers(client, secret=None, **{"x-app-secret": t})]
    assert len(calls) == 3 * N and {c.status_code for c in calls} == {401}
    assert _rovers(client, secret=WALKS).status_code == 401
    assert _rovers(client, secret=None).status_code == 401
    assert _rovers(client, secret=None, **{"x-app-secret": WALKS}).status_code == 401


def test_bar_3_the_admin_secret_unset_is_503(svc, monkeypatch):
    client, s3 = svc
    monkeypatch.delenv("FLEET_ADMIN_SECRET")
    assert _rovers(client).status_code == 503


def test_bar_3_no_get_route_under_the_fleet_takes_a_rover_token(svc):
    """The route set pinned: a new GET under these prefixes must be added
    here, deliberately, with its own isolation test."""
    client, s3 = svc
    from tests.test_serverless_routes import app_routes
    gets = sorted(p for m, p in app_routes(client.app)
                  if m == "GET" and p.startswith(("/metrics/fleet", "/metrics/board-backup")))
    # 3.380.I added the restore's two reads: the rover token's own snapshot
    # list, and the admin's for any rover. Their isolation test is
    # tests/test_board_restore_3380.py's bar 5 (a `rover` query parameter
    # answers the token's own rover only).
    # 3.380.L added the admin's day contents (GET /metrics/fleet/snapshot-files,
    # admin secret only); its isolation test is tests/test_admin_console_3380.py's
    # bar 3 (a rover token, a neighbour's id by a rover token, the walks secret
    # and no credential 401).
    # 3.386 added the admin's usage and day summary (GET /metrics/fleet/usage,
    # GET /metrics/fleet/snapshot-summary, admin secret only; amendment 1 of
    # docs/plans/ros-alignment/3.386-backups-tab-usage.md); their isolation
    # test is tests/test_backups_usage_3386.py's bar 5.
    assert gets == ["/metrics/board-backup/snapshots", "/metrics/fleet/rovers", "/metrics/fleet/snapshot-files",
                    "/metrics/fleet/snapshot-summary", "/metrics/fleet/snapshots", "/metrics/fleet/usage"]
    assert sum(p.startswith(("/metrics/fleet", "/metrics/board-backup"))
               for _, p in app_routes(client.app)) == 14  # enrol, revoke, forget, rovers, presign, snapshot,
    #                                                       status; 3.380.I: two snapshot lists, two fetches;
    #                                                       3.380.L: the day contents; 3.386: usage, summary


def test_bar_3_revoked_and_reenrolled_rovers(svc):
    client, s3 = svc
    rovers = [f"r{i}" for i in range(N)]
    tokens = {r: _enrol(client, r) for r in rovers}
    for i, r in enumerate(rovers):
        assert _post_status(client, tokens[r], _status(i)).status_code == 200
    kept = s3.objects["fleet/r5/status.json"]
    assert _admin(client, "revoke", "r5").status_code == 200
    assert _post_status(client, tokens["r5"], _status(55)).status_code == 401
    assert s3.objects["fleet/r5/status.json"] == kept
    old = tokens["r17"]
    tokens["r17"] = _enrol(client, "r17")
    assert _post_status(client, old, _status(1700)).status_code == 401
    assert _post_status(client, tokens["r17"], _status(1717)).status_code == 200
    assert json.loads(s3.objects["fleet/r17/status.json"])["status"]["counts"]["pending"]["files"] == 1717
    for i, r in enumerate(rovers):
        if r not in ("r5", "r17"):
            assert _post_status(client, tokens[r], _status(i)).status_code == 200
    rows = {row["rover"]: row for row in _rovers(client).json()["rovers"]}
    assert rows["r5"]["active"] is False and rows["r5"]["revoked_at"]
    assert rows["r5"]["pending"]["files"] == 5                 # its last status is kept
    assert rows["r17"]["active"] is True and rows["r17"]["pending"]["files"] == 1717
    assert sum(row["active"] for row in rows.values()) == N - 1


@pytest.mark.parametrize("bad", [
    {"counts": {"pending": {"files": -1, "bytes": 0}}},
    {"counts": {"lost": {"files": 1, "bytes": 0}}},
    {"counts": {"pending": {"files": "1", "bytes": 0}}},
    {"counts": {"pending": {"files": 1, "bytes": 0, "x": 1}}},
    {"last_error": "x" * 401},
    {"board": "b" * 65},
    {"snapshot": {"at": None, "date": "2026-12-9", "error": None}},
    {"snapshot": {"at": None, "date": None, "error": None, "rover": "r2"}},
    {"roots": {"recordings": "/home/picar/recordings"}},
    {"at": None},
])
def test_bar_3_a_malformed_status_is_422_and_stores_nothing(svc, bad):
    client, s3 = svc
    tok = _enrol(client, "r1")
    assert _post_status(client, tok, _status(1, **bad)).status_code == 422
    assert "fleet/r1/status.json" not in s3.objects


def test_bar_3_a_status_over_16_kb_or_not_json_is_refused(svc):
    client, s3 = svc
    tok = _enrol(client, "r1")
    big = json.dumps(_status(1))[:-1] + ', "pad": "' + "x" * 17000 + '"}'
    assert _post_status(client, tok, None, raw=big.encode()).status_code == 413
    assert _post_status(client, tok, None, raw=b"{cut").status_code == 400
    assert _post_status(client, "", _status(1)).status_code == 401
    assert "fleet/r1/status.json" not in s3.objects


# ---------- bar 4: the 3.366 rollups, per rover ----------

def _post_rollup(client, token, body):
    return client.post("/metrics/hw-rollups", content=json.dumps(body),
                       headers={"x-rover-token": token, "content-type": "application/json"})


def _trends(client, **q):
    r = client.get("/metrics/hw-trends", params=q, headers={"x-app-secret": WALKS})
    assert r.status_code == 200, r.text
    return r.json()


def test_bar_4_100_rovers_each_keep_their_own_rollups(svc):
    client, s3 = svc
    today = time.strftime("%Y%m%d", time.gmtime())
    now = time.time()
    mid = time.strftime("%Y%m%dt%H%M%S.000000z-shoes", time.gmtime(now - 120))
    rovers = [f"r{i}" for i in range(N)]
    tokens = {r: _enrol(client, r) for r in rovers}
    codes = []
    for i, r in enumerate(rovers):
        codes.append(_post_rollup(client, tokens[r], day(today, now - 3600,
                                                         **{"temp.tj": _m(30, 40 + i, 35, 10, 1, 2)})).status_code)
        codes.append(_post_rollup(client, tokens[r], mission(mid, now - 120,
                                                             **{"temp.tj": _m(30, 41 + i, 35, 10, 1, 2)})).status_code)
    assert codes == [200] * (2 * N)
    for r in rovers:
        d = json.loads(s3.objects[f"recordings/metrics-hw-day.{r}/{today}.json"])
        m = json.loads(s3.objects[f"recordings/metrics-hw-mission.{r}/{mid}.json"])
        assert d["rover"] == m["rover"] == r
    hw = [k for k in s3.objects if k.startswith("recordings/metrics-hw-")]
    assert len(hw) == 2 * N and not any(k.startswith(("recordings/metrics-hw-day/",
                                                       "recordings/metrics-hw-mission/")) for k in hw)
    t = _trends(client, rover="r17", days=7)
    assert [d["id"] for d in t["days"]] == [today]
    assert t["days"][0]["metrics"]["temp.tj"]["hi"] == 57
    assert len(t["missions"]) == 1 and t["missions"][0]["metrics"]["temp.tj"]["hi"] == 58
    assert _trends(client, days=7)["days"] == []            # no rover: the pre-fleet containers only
    bad = client.get("/metrics/hw-trends", params={"rover": "R17"}, headers={"x-app-secret": WALKS})
    assert bad.status_code == 422


def test_bar_4_pre_fleet_rollups_read_as_before_and_merge_for_their_rover(svc):
    client, s3 = svc
    today = time.strftime("%Y%m%d", time.gmtime())
    yday = time.strftime("%Y%m%d", time.gmtime(time.time() - 86400))
    now = time.time()

    def walks_post(body):
        return client.post("/metrics/hw-rollups", content=json.dumps(body),
                           headers={"x-app-secret": WALKS, "content-type": "application/json"})
    # Before the board was enrolled the walks secret stored these in the
    # pre-fleet containers, naming no rover. Since 3.380.E it is refused.
    for d, at, hi in ((yday, now - 86400 - 60, 61), (today, now - 7200, 62)):
        row = {**day(d, at, **{"temp.tj": _m(30, hi, 35, 10, 1, 2)}), "rover": None, "stored_at": now}
        s3.objects[f"recordings/metrics-hw-day/{d}.json"] = json.dumps(row).encode()
    assert walks_post(day(today, now - 60, **{"temp.tj": _m(30, 99, 35, 10, 1, 2)})).status_code == 401
    before = _trends(client, days=7)
    assert sorted(d["id"] for d in before["days"]) == sorted([yday, today])
    # Enrolled as jetson: today's rollup again, under the rover's own name.
    tok = _enrol(client, "jetson")
    assert _post_rollup(client, tok, day(today, now - 3600, **{"temp.tj": _m(30, 63, 35, 10, 1, 2)})).json() == {
        "stored": f"metrics-hw-day.jetson/{today}.json"}
    only = _trends(client, rover="jetson", days=7)
    assert [d["id"] for d in only["days"]] == [today]       # rows naming no rover stay out
    both = _trends(client, rover="jetson", legacy="true", days=7)
    hi = {d["id"]: d["metrics"]["temp.tj"]["hi"] for d in both["days"]}
    assert hi == {today: 63, yday: 61}                      # the rover's copy wins its name
    assert all(d.get("parts", 1) == 1 for d in both["days"])
    # Review of K: no rover is the Jetson's with the pre-fleet rows, so the
    # Board health tab and the summaries keep showing it across the enrol.
    assert _trends(client, days=7) == both
    other = _trends(client, rover="r2", legacy="true", days=7)
    assert sorted(d["id"] for d in other["days"]) == sorted([yday, today])   # legacy=true is the owner's word


def test_bar_4_a_pre_fleet_row_a_rover_stored_reads_as_its_own(svc):
    """3.380.G stored a token's rollup in the pre-fleet container with its
    rover. It reads under that rover, never under another."""
    client, s3 = svc
    today = time.strftime("%Y%m%d", time.gmtime())
    now = time.time()
    row = {**day(today, now - 3600, **{"temp.tj": _m(30, 70, 35, 10, 1, 2)}), "rover": "r9", "stored_at": now}
    s3.objects[f"recordings/metrics-hw-day/{today}.json"] = json.dumps(row).encode()
    assert [d["id"] for d in _trends(client, rover="r9", days=7)["days"]] == [today]
    assert _trends(client, rover="r8", days=7)["days"] == []
    assert _trends(client, rover="r8", legacy="true", days=7)["days"] == []
    assert _trends(client, days=7)["days"] == []            # not the Jetson's either


# ---------- the orchestrator's conditions on the layout (2026-12-13) ----------

@pytest.mark.parametrize("rover", ["a.b", ".", "r1.", "jetson.x", "a..b"])
def test_a_rover_id_never_holds_a_dot_so_a_container_names_one_rover(svc, rover):
    """`metrics-hw-<kind>.<rover>` parses only because no id holds a `.`."""
    from control import hw_rollup_routes as hrr
    client, s3 = svc
    assert _admin(client, "enrol", rover).status_code == 422
    assert not fr.ROVER_RE.fullmatch(rover)
    with pytest.raises(Exception):
        hrr.container_for("day", rover)
    assert fr.ROVER_RE.pattern == r"[a-z0-9][a-z0-9-]{0,31}"   # a change here must re-read this test


def _read_window_before_k(store, now, days):
    """`read_window` as it was on dev before 3.380.K (b3f6f7c7a), frozen."""
    import re
    from control import hw_rollup_routes as hrr
    first = hrr._first_day(now, days)
    out = []
    for kind in ("day", "mission"):
        container = hrr.CONTAINER + kind
        try:
            names = store.list_names(container, suffix=".json")
        except FileNotFoundError:
            continue
        for name in names:
            m = re.match(r"^(\d{8})", name)
            if m and m.group(1) < first:
                continue
            try:
                row = store.read_json(container, name)
            except (FileNotFoundError, ValueError):
                continue
            if isinstance(row, dict):
                out.append(row)
    return out


def test_until_jetson_posts_with_its_token_every_no_rover_read_is_byte_identical(svc, monkeypatch):
    """The orchestrator's condition: the Board health tab's reads (and the
    summaries') answer exactly as before K until a rover named jetson posts
    with its token; other rovers' posts change nothing there."""
    import types
    from fastapi.responses import JSONResponse
    from control import hw_rollup_routes as hrr
    from control import hw_trends
    client, s3 = svc
    store = S3WalkStore("bk", client=s3)
    now = 1796774400.0 + 12 * 86400 + 3600                 # 2026-12-21 01:00 UTC
    monkeypatch.setattr(hrr, "time", types.SimpleNamespace(time=lambda: now))
    for d in range(30):                                    # in the window, the baseline and before
        t = now - (d + 1) * 86400
        did = time.strftime("%Y%m%d", time.gmtime(t))
        row = day(did, t, **{"temp.tj": _m(30, 40 + d, 35, 10, t, t + 1)})
        row["rover"] = "jetson" if d % 5 == 0 else None     # 3.380.G's token posts name it
        store.write_json("metrics-hw-day", f"{did}.json", row)
    mid = time.strftime("%Y%m%dt%H%M%S.000000z-shoes", time.gmtime(now - 7200))
    store.write_json("metrics-hw-mission", f"{mid}.json", mission(mid, now - 7200, **{"temp.tj": _m(1, 2, 1, 5, 1, 2)}))
    store.write_json("metrics-hw-mission", f"{mid}.p2.json", mission(mid, now - 3600, 2, **{"temp.tj": _m(1, 3, 2, 5, 1, 2)}))
    store.write_json("metrics-hw-mission", f"{mid}.open.json",
                     {**mission(mid, now - 600, 3, **{"temp.tj": _m(1, 4, 2, 5, 1, 2)}), "open": True})

    def expect(days):
        rows = _read_window_before_k(store, now, days + hw_trends.BASELINE_DAYS)
        return JSONResponse(hw_trends.trends(rows, now, days)).body

    def check():
        for days in (1, 7, 14, 90):
            r = client.get("/metrics/hw-trends", params={"days": days}, headers={"x-app-secret": WALKS})
            assert r.status_code == 200 and r.content == expect(days), days
        d = hrr.SUMMARY_DAYS + hw_trends.BASELINE_DAYS     # what a summary reads
        assert hrr.read_window(store, now, d) == _read_window_before_k(store, now, d)
    check()
    others = {r: _enrol(client, r) for r in ("r1", "r2", "jetson-2")}
    for r, tok in others.items():                          # other rovers post the same names
        did = time.strftime("%Y%m%d", time.gmtime(now - 86400))
        assert _post_rollup(client, tok, day(did, now - 86400, **{"temp.tj": _m(0, 99, 50, 1, 1, 2)})).status_code == 200
    check()
    tok = _enrol(client, "jetson")                         # enrolled, not yet posted
    check()
    did = time.strftime("%Y%m%d", time.gmtime(now - 86400))
    assert _post_rollup(client, tok, day(did, now - 86400, **{"temp.tj": _m(0, 77, 50, 1, 1, 2)})).status_code == 200
    r = client.get("/metrics/hw-trends", params={"days": 7}, headers={"x-app-secret": WALKS})
    assert r.content != expect(7)                          # from here the Jetson's own copy counts
    hi = {x["id"]: x["metrics"]["temp.tj"]["hi"] for x in r.json()["days"]}
    before = {x["id"]: x["metrics"]["temp.tj"]["hi"] for x in json.loads(expect(7))["days"]}
    assert hi == {**before, did: 77}                       # its copy wins its name; the pre-fleet days stay
