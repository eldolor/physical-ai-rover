# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.380.M (docs/plans/ros-alignment/3.380-board-backup.md): the fixes
before E. Bar 1, the retention pass's pointer rewrite is a conditional put;
bar 2, every S3 client the walks service builds has explicit timeouts and a
bounded retry; bar 3, a pointer listing past one page; bar 4, the fetch
routes only sign."""

from __future__ import annotations

import json
import socket
import threading
import time

import pytest

from control import backup_routes as br
from control import fleet_retention as fret
from control import fleet_routes as fr
from control import walk_store as ws
from tests import test_board_backup_3380 as tbb
from tests import test_fleet_retention_3380 as tfr

BUCKET = tfr.BUCKET
ADMIN = tfr.ADMIN
PTRS = "fleet/jetson/snapshots/"


def _sha(b: bytes) -> str:
    return tfr._sha(b)


@pytest.fixture
def fleet(monkeypatch):
    return tfr.Fleet(monkeypatch)


# ---------- bar 1: the race, closed ----------

def _forgotten_pending(fleet):
    """A day-0 and a today snapshot naming recordings/walk-b/f.bin, then a
    forget of walk-b stored but cut before its pass rewrote anything."""
    fleet.enrol("jetson")
    fleet.snapshot("jetson", {"recordings/walk-b/f.bin": b"forget me", "recordings/keep.bin": b"keep"})
    fleet.step()
    fleet.snapshot("jetson", {"recordings/walk-b/f.bin": b"forget me", "recordings/keep.bin": b"keep"})
    out = fret.forget(fleet.s3, BUCKET, "jetson", ["recordings/walk-b"], deadline=time.monotonic() - 1)
    assert out["pending"] and out["rewritten"] == 0, out
    return (fret.path_sha("recordings/walk-b/f.bin"), _sha(b"forget me"))


def _pointer_puts(fleet, monkeypatch, before=None):
    """Wrap the fake's put_object: every put to a pointer is recorded as
    (key, IfMatch, the ETag the key held at that moment). `before(key, kw)`
    runs first, once, on the pass's first conditional pointer put."""
    seen, real, fired = [], fleet.s3.put_object, []

    def put(Bucket, Key, Body, **kw):
        if Key.startswith(PTRS):
            if before is not None and "IfMatch" in kw and not fired:
                fired.append(Key)
                before(Key, kw)
            o = fleet.s3.objects.get(Key)
            seen.append((Key, kw.get("IfMatch"), tbb._etag(o) if o is not None else None))
        return real(Bucket=Bucket, Key=Key, Body=Body, **kw)

    monkeypatch.setattr(fleet.s3, "put_object", put)
    return seen, fired


def _named_pairs(fleet) -> set:
    out = set()
    for ptr in fleet.pointers("jetson").values():
        out.update((fret.path_sha(e[0]), e[1]) for e in fleet.manifest("jetson", ptr))
    return out


def test_m1_every_pointer_rewrite_is_conditional_on_the_read_it_compared(fleet, monkeypatch):
    pair = _forgotten_pending(fleet)
    seen, _ = _pointer_puts(fleet, monkeypatch)
    rep = fret.pass_rover(fleet.s3, BUCKET, "jetson")
    assert rep["done"] and rep["error"] is None and rep["rewritten"] == 2, rep
    assert len(seen) == rep["rewritten"]                       # one put a rewrite, no other pointer put
    for key, if_match, held in seen:
        assert if_match is not None and if_match == held, (key, if_match, held)
    assert pair not in _named_pairs(fleet)


def test_m1_a_snapshot_recorded_at_the_rewrite_survives_and_the_next_pass_finishes(fleet, monkeypatch):
    pair = _forgotten_pending(fleet)
    today_key = f"{PTRS}{fleet.today()}.json"
    won = {}

    def snapshot_now(key, kw):
        # The board records today's second snapshot between the pass's
        # fresh read of the pointer and its rewrite.
        if key != today_key:
            return
        fleet.snapshot("jetson", {"recordings/walk-b/f.bin": b"forget me", "recordings/keep.bin": b"keep",
                                  "recordings/new.bin": b"recorded mid-pass"})
        won["bytes"] = fleet.s3.objects[today_key]["data"]

    # The pass rewrites oldest first; make today's pointer the first rewrite.
    fleet.s3.delete_object(Bucket=BUCKET, Key=f"{PTRS}{fret.today_of(fleet.svc[0] - tfr.DAY)}.json")
    seen, fired = _pointer_puts(fleet, monkeypatch, before=snapshot_now)
    rep = fret.pass_rover(fleet.s3, BUCKET, "jetson")
    assert fired == [today_key] and won, fired
    assert fleet.s3.objects[today_key]["data"] == won["bytes"]   # the newer write stands, byte for byte
    assert not rep["done"] and rep["error"] == "the snapshots or the forgets changed during the pass", rep
    assert rep["erased"] == 0 and rep["freed"] == 0, rep
    new = _sha(b"recorded mid-pass")
    assert new in {e[1] for e in fleet.manifest("jetson", fleet.pointers("jetson")[fleet.today()])}
    assert fleet.s3.held(br.blob_key("jetson", new))

    rep2 = fret.pass_rover(fleet.s3, BUCKET, "jetson")
    assert rep2["done"] and rep2["error"] is None, rep2
    assert pair not in _named_pairs(fleet)                       # 15.1's state
    want = {"recordings/keep.bin": b"keep", "recordings/new.bin": b"recorded mid-pass"}
    rows = {e[0]: e for e in fleet.manifest("jetson", fleet.pointers("jetson")[fleet.today()])}
    assert set(rows) == set(want), rows
    for path, data in want.items():
        assert fleet.s3.objects[br.blob_key("jetson", rows[path][1])]["data"] == data
    assert not fleet.s3.any_version(br.blob_key("jetson", pair[1]))


def test_m1_a_pointer_deleted_at_the_rewrite_is_not_written_back(fleet, monkeypatch):
    _forgotten_pending(fleet)
    gone = []

    def delete_now(key, kw):
        fleet.s3.delete_object(Bucket=BUCKET, Key=key)
        gone.append(key)

    _pointer_puts(fleet, monkeypatch, before=delete_now)
    rep = fret.pass_rover(fleet.s3, BUCKET, "jetson")
    assert gone and gone[0] not in fleet.s3.objects               # not recreated
    assert not rep["done"] and rep["error"] == "the snapshots or the forgets changed during the pass", rep
    assert rep["erased"] == 0 and rep["freed"] == 0


def test_m1_a_read_without_an_etag_rewrites_nothing(fleet, monkeypatch):
    _forgotten_pending(fleet)
    before = {k: o["data"] for k, o in fleet.s3.objects.items() if k.startswith(PTRS)}
    real = fleet.s3.get_object

    def no_tag(Bucket, Key, VersionId=None):
        out = dict(real(Bucket=Bucket, Key=Key, VersionId=VersionId))
        out.pop("ETag", None)
        return out

    monkeypatch.setattr(fleet.s3, "get_object", no_tag)
    rep = fret.pass_rover(fleet.s3, BUCKET, "jetson")
    assert not rep["done"] and "without an ETag" in rep["error"], rep
    assert {k: o["data"] for k, o in fleet.s3.objects.items() if k.startswith(PTRS)} == before


def test_m1_lost_race_reads_the_answers_s3_gives():
    class E(Exception):
        def __init__(self, code, status):
            self.response = {"Error": {"Code": code}, "ResponseMetadata": {"HTTPStatusCode": status}}

    assert fret._lost_race(E("PreconditionFailed", 412))
    assert fret._lost_race(E("ConditionalRequestConflict", 409))
    assert fret._lost_race(E("NoSuchKey", 404))
    assert not fret._lost_race(E("NoSuchBucket", 404))
    assert not fret._lost_race(E("NoSuchAccessPoint", 404))
    assert not fret._lost_race(E("", 404))                      # no code: an error, not a race
    assert not fret._lost_race(E("404", 404))                   # a bare 404 names no key
    assert not fret._lost_race(E("OperationAborted", 409))
    assert not fret._lost_race(E("InvalidBucketState", 409))
    assert not fret._lost_race(E("SlowDown", 503))
    assert not fret._lost_race(E("AccessDenied", 403))
    assert not fret._lost_race(RuntimeError("no response"))

    class Odd(Exception):
        response = {"Error": None, "ResponseMetadata": "x"}
    assert not fret._lost_race(Odd())
    assert fret._s3_answer(Odd()) == ("", None)


def test_m1_a_put_s3_refuses_otherwise_is_unreadable_and_frees_nothing(fleet, monkeypatch):
    _forgotten_pending(fleet)

    class _Denied(Exception):
        response = {"Error": {"Code": "AccessDenied"}, "ResponseMetadata": {"HTTPStatusCode": 403}}

    def deny(key, kw):
        raise _Denied(key)

    _pointer_puts(fleet, monkeypatch, before=deny)
    rep = fret.pass_rover(fleet.s3, BUCKET, "jetson")
    assert not rep["done"] and "unreadable" in rep["error"] and "_Denied" in rep["error"], rep
    assert rep["erased"] == 0 and rep["freed"] == 0


def test_m1_a_retry_after_a_stored_rewrite_whose_answer_was_lost_counts_as_written(fleet, monkeypatch):
    # botocore re-sends after a timeout; the first try landed, so the
    # retry's IfMatch is stale and S3 answers 412 (review of M).
    pair = _forgotten_pending(fleet)
    real = fleet.s3.put_object

    def landed_then_412(Bucket, Key, Body, **kw):
        out = real(Bucket=Bucket, Key=Key, Body=Body, **kw)
        if Key.startswith(PTRS) and "IfMatch" in kw:
            raise tbb._PreconditionFailed(Key)
        return out

    monkeypatch.setattr(fleet.s3, "put_object", landed_then_412)
    rep = fret.pass_rover(fleet.s3, BUCKET, "jetson")
    assert rep["done"] and rep["error"] is None and rep["rewritten"] == 2, rep
    assert pair not in _named_pairs(fleet)


class _NoSuchBucket(Exception):
    response = {"Error": {"Code": "NoSuchBucket"}, "ResponseMetadata": {"HTTPStatusCode": 404}}


def test_m1_a_missing_bucket_at_the_read_back_is_an_error_not_a_race(fleet, monkeypatch):
    # The put is refused (412), then the read-back finds no bucket: that is
    # reported as unreadable, never as a pointer deleted (review of M).
    _forgotten_pending(fleet)
    real_put, real_get = fleet.s3.put_object, fleet.s3.get_object
    refused = []

    def put(Bucket, Key, Body, **kw):
        if Key.startswith(PTRS) and "IfMatch" in kw:
            refused.append(Key)
            raise tbb._PreconditionFailed(Key)
        return real_put(Bucket=Bucket, Key=Key, Body=Body, **kw)

    def get(Bucket, Key, VersionId=None):
        if refused and Key == refused[0]:
            raise _NoSuchBucket(Key)
        return real_get(Bucket=Bucket, Key=Key, VersionId=VersionId)

    monkeypatch.setattr(fleet.s3, "put_object", put)
    monkeypatch.setattr(fleet.s3, "get_object", get)
    rep = fret.pass_rover(fleet.s3, BUCKET, "jetson")
    assert refused and not rep["done"], rep
    assert "unreadable" in rep["error"] and "Unreadable" in rep["error"], rep
    assert rep["erased"] == 0 and rep["freed"] == 0


def test_m1_a_put_refused_with_a_bare_404_is_an_error_and_the_pointer_stays(fleet, monkeypatch):
    _forgotten_pending(fleet)
    before = {k: o["data"] for k, o in fleet.s3.objects.items() if k.startswith(PTRS)}

    class _Bare404(Exception):
        response = {"Error": {"Code": "404"}, "ResponseMetadata": {"HTTPStatusCode": 404}}

    def bare(key, kw):
        raise _Bare404(key)

    _pointer_puts(fleet, monkeypatch, before=bare)
    rep = fret.pass_rover(fleet.s3, BUCKET, "jetson")
    assert not rep["done"] and "unreadable" in rep["error"] and "_Bare404" in rep["error"], rep
    assert rep["erased"] == 0 and rep["freed"] == 0
    assert {k: o["data"] for k, o in fleet.s3.objects.items() if k.startswith(PTRS)} == before


# ---------- bar 2: timeouts and retries ----------

def _check_bounded(client, signature=None):
    cfg = client.meta.config
    assert cfg.connect_timeout == ws.S3_CONNECT_TIMEOUT_S == 3.0
    assert cfg.read_timeout == ws.S3_READ_TIMEOUT_S == 10.0
    assert cfg.retries == {"mode": "standard", "total_max_attempts": 3}
    if signature:
        assert cfg.signature_version == signature


@pytest.fixture
def aws_env(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "AKIAEXAMPLEDUMMY0000")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "dummy-not-a-real-secret")


def test_m2_walk_stores_client_is_bounded(aws_env):
    _check_bounded(ws.S3WalkStore("bk").client)


def test_m2_the_signing_client_is_bounded_and_sigv4(aws_env):
    _check_bounded(br.signing_client(), signature="s3v4")


def test_m2_the_scheduled_retention_run_builds_a_bounded_client(aws_env, monkeypatch):
    got = []
    monkeypatch.setattr(fret, "run", lambda client, bucket: got.append(client) or {"errors": {}})
    fret.run_scheduled("bk")
    _check_bounded(got[0])


class _Silent:
    """A TCP server that accepts every connection and never answers."""

    def __init__(self):
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(16)
        self.port = self.sock.getsockname()[1]
        self.conns, self.stop = [], False
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while not self.stop:
            try:
                c, _ = self.sock.accept()
            except OSError:
                return
            self.conns.append(c)

    def close(self):
        self.stop = True
        for c in self.conns:
            c.close()
        self.sock.close()


@pytest.mark.timing
def test_m2_a_read_that_never_answers_ends_after_three_tries(aws_env):
    from botocore.exceptions import ReadTimeoutError

    srv = _Silent()
    try:
        c = ws.make_s3_client({"read_timeout": 0.5, "connect_timeout": 0.5},
                              endpoint_url=f"http://127.0.0.1:{srv.port}")
        assert c.meta.config.retries == {"mode": "standard", "total_max_attempts": 3}
        t0 = time.monotonic()
        with pytest.raises(ReadTimeoutError):
            c.get_object(Bucket="bk", Key="k")
        took = time.monotonic() - t0
        until = time.monotonic() + 3.0                         # the accept thread may lag a loaded box
        while len(srv.conns) < 3 and time.monotonic() < until:
            time.sleep(0.01)
    finally:
        srv.close()
    assert len(srv.conns) == 3, len(srv.conns)
    assert took < 10.0, took
    print(f"\nM2: a silent S3 endpoint, read timeout 0.5 s: {len(srv.conns)} tries, ended in {took:.1f} s")


# ---------- bar 3: a pointer listing past one page ----------

class PagedS3(tfr.VersionedS3):
    """S3 may answer fewer keys than MaxKeys; this bucket answers 2."""

    def __init__(self):
        super().__init__()
        self.truncated = 0

    def list_objects_v2(self, Bucket, Prefix, MaxKeys=1000, ContinuationToken=None):
        out = super().list_objects_v2(Bucket, Prefix, min(MaxKeys, 2), ContinuationToken)
        self.truncated += bool(out["IsTruncated"])
        return out


def test_m3_seven_snapshots_list_whole_through_both_routes_on_a_two_key_page(monkeypatch):
    monkeypatch.setattr(tfr, "VersionedS3", PagedS3)
    fleet = tfr.Fleet(monkeypatch)
    assert isinstance(fleet.s3, PagedS3)
    fleet.enrol("jetson")
    dates = []
    for i in range(7):
        fleet.snapshot("jetson", {f"recordings/f{i}.bin": f"day {i}".encode()})
        dates.append(fleet.today())
        fleet.step()
    fleet.s3.truncated = 0
    own = fleet.app.get("/metrics/board-backup/snapshots", headers={"x-rover-token": fleet.tokens["jetson"]})
    adm = fleet.app.get("/metrics/fleet/snapshots", params={"rover": "jetson"},
                        headers={fr.ADMIN_HEADER: ADMIN})
    assert own.status_code == 200 and adm.status_code == 200, (own.text, adm.text)
    for r in (own, adm):
        body = r.json()
        assert [s["date"] for s in body["snapshots"]] == dates, body
        assert body["unreadable"] == []
    assert fleet.s3.truncated >= 6                             # 7 keys at 2 a page, twice


def _forty_days(fleet):
    fleet.enrol("jetson")
    for i in range(40):
        fleet.snapshot("jetson", {"recordings/keep.bin": b"keep", f"recordings/d{i % 5}.bin": f"{i}".encode()})
        fret.run(fleet.s3, BUCKET)
        fleet.step()
    return {d: p["manifest_sha256"] for d, p in fleet.pointers("jetson").items()}, \
        sorted(k for k in fleet.s3.objects if k.startswith("fleet/jetson/blobs/"))


def test_m3_a_retention_pass_on_a_two_key_page_keeps_what_it_keeps_on_a_full_page(monkeypatch):
    full = _forty_days(tfr.Fleet(monkeypatch))
    monkeypatch.setattr(tfr, "VersionedS3", PagedS3)
    paged_fleet = tfr.Fleet(monkeypatch)
    paged = _forty_days(paged_fleet)
    assert paged_fleet.s3.truncated > 0
    assert paged == full
    assert len(full[0]) < 40                                    # retention did collect


# ---------- bar 4: the fetch routes only sign ----------

class SignOnly:
    """A signer that answers presigned URLs and fails on any other call."""

    def __init__(self):
        self.signed, self.other = 0, []

    def generate_presigned_url(self, op, Params, ExpiresIn):
        assert op == "get_object"
        self.signed += 1
        return f"https://bk.example/{Params['Key']}?sig"

    def __getattr__(self, name):
        self.other.append(name)
        raise AssertionError(f"the fetch route called {name} on its signer")


def test_m4_both_fetch_routes_sign_a_hundred_urls_and_make_no_other_call(fleet, monkeypatch):
    fleet.enrol("jetson")
    fleet.snapshot("jetson", {"recordings/a.bin": b"a"})       # the snapshot route keeps its own client
    signer = SignOnly()
    monkeypatch.setattr(br, "signing_client", lambda: signer)
    shas = [_sha(str(i).encode()) for i in range(100)]
    own = fleet.app.post("/metrics/board-backup/fetch", json={"blobs": shas},
                         headers={"x-rover-token": fleet.tokens["jetson"]})
    adm = fleet.app.post("/metrics/fleet/fetch", json={"rover": "jetson", "blobs": shas},
                         headers={fr.ADMIN_HEADER: ADMIN})
    for r in (own, adm):
        assert r.status_code == 200, r.text
        assert [b["sha256"] for b in r.json()["blobs"]] == shas
    assert signer.signed == 200 and signer.other == []
