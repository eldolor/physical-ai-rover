# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.380 criterion 5, on the fleet layout (3.380.H): the walks service's
presign and snapshot routes for the board's store-and-forward backup
(`control/backup_routes.py`). The route takes the rover's token, the key is
the token's rover's, and files are stored by content."""

import base64
import calendar
import gzip
import hashlib
import json
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from control import backup_routes as br
from control import fleet_routes as fr
from control.walk_store import LocalWalkStore

SECRET = "walks-s3cret-for-the-backup-test"
SHA = hashlib.sha256(b"hello").hexdigest()
B64 = base64.b64encode(hashlib.sha256(b"hello").digest()).decode()
KEY = f"fleet/jetson/blobs/{SHA}"


class _NotFound(Exception):
    response = {"Error": {"Code": "NoSuchKey"}, "ResponseMetadata": {"HTTPStatusCode": 404}}


class FakeS3:
    """head, get, list and put answer from `objects` (key -> bytes);
    presigning goes to a real SigV4 client with made-up keys (no network),
    so the signed headers are real."""

    def __init__(self):
        import boto3
        from botocore.config import Config
        self.objects = {}
        self.real = boto3.client("s3", region_name="us-east-2", aws_access_key_id="AKIDEXAMPLE",
                                 aws_secret_access_key="x", config=Config(signature_version="s3v4"))
        self.signed, self.lists, self.heads, self.forget_lists = [], 0, 0, 0

    def head_object(self, Bucket, Key, ChecksumMode=None):
        self.heads += 1
        if Key not in self.objects:
            raise _NotFound(Key)
        data = self.objects[Key]
        return {"ContentLength": len(data),
                "ChecksumSHA256": base64.b64encode(hashlib.sha256(data).digest()).decode()}

    def get_object(self, Bucket, Key):
        if Key not in self.objects:
            raise _NotFound(Key)
        data = self.objects[Key]

        class _Body:
            def read(self, n=-1):
                return data if n < 0 else data[:n]
        return {"Body": _Body()}

    def put_object(self, Bucket, Key, Body, **kw):
        self.objects[Key] = Body

    def list_objects_v2(self, Bucket, Prefix, MaxKeys=1000, ContinuationToken=None):
        if Prefix.endswith("/forget/"):                # 3.380.J: the forgets, one list a snapshot
            self.forget_lists += 1
        else:
            self.lists += 1
        keys = sorted(k for k in self.objects if k.startswith(Prefix))
        start = int(ContinuationToken or 0)
        out = {"Contents": [{"Key": k, "Size": len(self.objects[k])} for k in keys[start:start + MaxKeys]],
               "IsTruncated": start + MaxKeys < len(keys)}
        if out["IsTruncated"]:
            out["NextContinuationToken"] = str(start + MaxKeys)
        return out

    def generate_presigned_url(self, op, Params, ExpiresIn):
        self.signed.append((op, Params, ExpiresIn))
        return self.real.generate_presigned_url(op, Params=Params, ExpiresIn=ExpiresIn)

    def blob(self, data: bytes, rover="jetson") -> str:
        sha = hashlib.sha256(data).hexdigest()
        self.objects[f"fleet/{rover}/blobs/{sha}"] = data
        return sha


@pytest.fixture
def api(tmp_path):
    s3 = FakeS3()
    reg = fr.DirRegistry(tmp_path / "fleet")
    token = fr.enrol(reg, "jetson")
    app = FastAPI()
    br.register_backup_routes(app, None, fr.make_require_rover(lambda: reg), client=s3, bucket="bk")
    client = TestClient(app)
    client.headers.update({"x-rover-token": token})
    return client, s3


def _presign(client, blobs=None, **over):
    body = {"blobs": blobs if blobs is not None else [{"sha256": SHA, "size": 5}]}
    body.update(over)
    return client.post("/metrics/board-backup/presign", json=body)


def _manifest(lines, header=None, raw=False) -> bytes:
    header = header if header is not None else {"format": 1, "git": "abcdef0", "unsent": {"files": 0, "bytes": 0}}
    text = (json.dumps(header) + "\n" + "".join(json.dumps(x) + "\n" for x in lines)).encode()
    return text if raw else gzip.compress(text, mtime=0)


def _snapshot(client, s3, gz, owner="jetson", **over):
    sha = s3.blob(gz, owner)
    body = {"sha256": sha, "size": len(gz)}
    body.update(over)
    return client.post("/metrics/board-backup/snapshot", json=body)


# ---------- presign ----------

def test_a_good_request_is_signed_for_exactly_its_blob(api):
    client, s3 = api
    r = _presign(client)
    assert r.status_code == 200, r.text
    (out,) = r.json()["blobs"]
    assert out["sha256"] == SHA and out["key"] == KEY
    assert out["expires_in"] == 900
    assert out["headers"] == {"x-amz-checksum-sha256": B64, "Content-Length": "5"}
    url = urlparse(out["url"])
    assert url.path.endswith(f"/{KEY}")
    q = parse_qs(url.query)
    assert q["X-Amz-Expires"] == ["900"]
    signed = q["X-Amz-SignedHeaders"][0].split(";")
    assert "x-amz-checksum-sha256" in signed and "content-length" in signed
    assert "x-amz-checksum-sha256" not in q          # a header, never left in the query
    assert [p["Key"] for _, p, _ in s3.signed] == [KEY]


def test_a_batch_of_100_is_one_call_and_101_is_refused(api):
    client, s3 = api
    blobs = [{"sha256": hashlib.sha256(b"%d" % i).hexdigest(), "size": len(b"%d" % i)} for i in range(101)]
    s3.blob(b"7")                                    # one already held
    r = _presign(client, blobs[:100])
    assert r.status_code == 200
    out = r.json()["blobs"]
    assert [o["sha256"] for o in out] == [b["sha256"] for b in blobs[:100]]
    assert sum(o.get("have") is True for o in out) == 1 and out[7]["have"] is True
    assert len(s3.signed) == 99
    assert _presign(client, blobs).status_code == 422
    assert _presign(client, []).status_code == 422
    assert len(s3.signed) == 99


def test_without_a_rover_token_it_is_401(api):
    client, s3 = api
    for headers in ({"x-rover-token": "wrong"}, {"x-rover-token": "rvr_" + "A" * 43},
                    {"x-rover-token": "", "x-app-secret": SECRET}):
        r = client.post("/metrics/board-backup/presign", headers=headers,
                        json={"blobs": [{"sha256": SHA, "size": 5}]})
        assert r.status_code == 401
        r = client.post("/metrics/board-backup/snapshot", headers=headers, json={"sha256": SHA, "size": 5})
        assert r.status_code == 401
    assert s3.signed == []


@pytest.mark.parametrize("blob", [
    {"sha256": SHA, "size": -1}, {"sha256": SHA, "size": 5 * 1024 ** 3 + 1}, {"sha256": "ABC", "size": 5},
    {"sha256": SHA.upper(), "size": 5}, {"sha256": SHA + "\n", "size": 5}, {"sha256": SHA, "size": "5"},
    {"sha256": SHA, "size": True}, {"sha256": SHA, "size": 5, "path": "recordings/x"},
    {"sha256": f"../../r2/blobs/{SHA[:56]}", "size": 5}, {"sha256": SHA}, {"size": 5},
])
def test_a_bad_blob_is_422_and_never_signed(api, blob):
    client, s3 = api
    assert _presign(client, [blob]).status_code == 422
    assert s3.signed == []


@pytest.mark.parametrize("over", [{"board": "jetson"}, {"rover": "jetson"}, {"board": "../x"}, {"extra": 1}])
def test_extra_fields_are_422(api, over):
    client, s3 = api
    assert _presign(client, **over).status_code == 422
    assert s3.signed == []


def test_a_hash_twice_in_one_call_is_422(api):
    client, s3 = api
    assert _presign(client, [{"sha256": SHA, "size": 5}] * 2).status_code == 422
    assert s3.signed == []


def test_a_blob_already_stored_with_the_same_bytes_is_not_signed_again(api):
    client, s3 = api
    s3.objects[KEY] = b"hello"
    assert _presign(client).json() == {"blobs": [{"sha256": SHA, "key": KEY, "have": True}]}
    assert s3.signed == []
    assert "url" in _presign(client, [{"sha256": SHA, "size": 6}]).json()["blobs"][0]   # another length
    s3.objects[KEY] = b"other"                       # another checksum: send again
    assert "url" in _presign(client).json()["blobs"][0]


def test_a_signing_failure_is_503(tmp_path):
    class Broken(FakeS3):
        def generate_presigned_url(self, *a, **k):
            raise ValueError("no creds")
    reg = fr.DirRegistry(tmp_path / "fleet")
    token = fr.enrol(reg, "jetson")
    app = FastAPI()
    br.register_backup_routes(app, None, fr.make_require_rover(lambda: reg), client=Broken(), bucket="bk")
    r = TestClient(app).post("/metrics/board-backup/presign", headers={"x-rover-token": token},
                             json={"blobs": [{"sha256": SHA, "size": 5}]})
    assert r.status_code == 503


def test_the_walks_service_mounts_both(tmp_path, monkeypatch):
    """Mounted on the walks app behind the rover token; a local store has no
    bucket to sign for, so 503 rather than a URL to nowhere."""
    monkeypatch.setenv("APP_SHARED_SECRET", SECRET)
    from control.admin_server import create_app
    store = LocalWalkStore(tmp_path / "walks")
    token = fr.enrol(fr.registry_for(store), "jetson")
    client = TestClient(create_app(store=store))
    for route, body in (("presign", {"blobs": [{"sha256": SHA, "size": 5}]}),
                        ("snapshot", {"sha256": SHA, "size": 5})):
        url = f"/metrics/board-backup/{route}"
        assert client.post(url, json=body).status_code == 401
        assert client.post(url, json=body, headers={"x-app-secret": SECRET}).status_code == 401
        assert client.post(url, json=body, headers={"x-rover-token": token}).status_code == 503


# ---------- snapshot ----------

def test_a_good_manifest_is_that_days_snapshot_by_the_services_clock(api, monkeypatch):
    client, s3 = api
    monkeypatch.setattr(br, "utc_now", lambda: calendar.timegm((2026, 12, 13, 23, 59, 0)))
    a, b = s3.blob(b"aaa"), s3.blob(b"bbbb")
    gz = _manifest([["recordings/a.bin", a, 3, 1, 0o644], ["config/picar-stack.service", b, 4, -5, 0o600],
                    ["recordings/copy.bin", a, 3, 2, 0o644]])
    r = _snapshot(client, s3, gz)
    assert r.status_code == 200, r.text
    assert r.json() == {"date": "2026-12-13", "key": "fleet/jetson/snapshots/2026-12-13.json",
                        "files": 3, "bytes": 10}
    ptr = json.loads(s3.objects["fleet/jetson/snapshots/2026-12-13.json"])
    assert ptr["manifest_sha256"] == hashlib.sha256(gz).hexdigest() and ptr["manifest_size"] == len(gz)
    assert ptr["git"] == "abcdef0" and ptr["unsent"] == {"files": 0, "bytes": 0}
    gz2 = _manifest([["recordings/a.bin", a, 3, 1, 0o644]])
    assert _snapshot(client, s3, gz2).status_code == 200           # the same day: replaced
    ptr = json.loads(s3.objects["fleet/jetson/snapshots/2026-12-13.json"])
    assert ptr["files"] == 1


def test_a_manifest_naming_a_blob_not_held_is_409_with_the_hashes(api):
    client, s3 = api
    a = s3.blob(b"aaa")
    lost = hashlib.sha256(b"lost").hexdigest()
    other = s3.blob(b"another rover's", rover="r2")
    r = _snapshot(client, s3, _manifest([["recordings/a.bin", a, 3, 1, 0o644],
                                         ["recordings/l.bin", lost, 4, 1, 0o644],
                                         ["recordings/o.bin", other, 15, 1, 0o644]]))
    assert r.status_code == 409
    assert r.json()["missing"] == sorted([lost, other]) and r.json()["count"] == 2
    r = _snapshot(client, s3, _manifest([["recordings/a.bin", a, 4, 1, 0o644]]))   # held, another size
    assert r.status_code == 409 and r.json()["missing"] == [a]
    assert not any(k.startswith("fleet/jetson/snapshots/") for k in s3.objects)


def test_a_manifest_not_stored_is_409_and_one_not_these_bytes_is_422(api):
    client, s3 = api
    gz = _manifest([])
    sha = hashlib.sha256(gz).hexdigest()
    r = client.post("/metrics/board-backup/snapshot", json={"sha256": sha, "size": len(gz)})
    assert r.status_code == 409 and r.json()["missing"] == [sha]
    s3.objects[f"fleet/jetson/blobs/{sha}"] = gz + b"x"
    r = client.post("/metrics/board-backup/snapshot", json={"sha256": sha, "size": len(gz)})
    assert r.status_code == 422


def _ok_line(s3):
    return ["recordings/a.bin", s3.blob(b"aaa"), 3, 1, 0o644]


@pytest.mark.parametrize("make", [
    lambda s3: _manifest([["/etc/passwd", *_ok_line(s3)[1:]]]),
    lambda s3: _manifest([["recordings/../x", *_ok_line(s3)[1:]]]),
    lambda s3: _manifest([["recordings/.hidden", *_ok_line(s3)[1:]]]),
    lambda s3: _manifest([["onlyroot", *_ok_line(s3)[1:]]]),
    lambda s3: _manifest([["recordings//x", *_ok_line(s3)[1:]]]),
    lambda s3: _manifest([["recordings\\x", *_ok_line(s3)[1:]]]),
    lambda s3: _manifest([["recordings/a\n", *_ok_line(s3)[1:]]]),
    lambda s3: _manifest([["logs/.vision-picar-local-secrets", *_ok_line(s3)[1:]]]),
    lambda s3: _manifest([["recordings/my secret file", *_ok_line(s3)[1:]]]),
    lambda s3: _manifest([["home/x.pem", *_ok_line(s3)[1:]]]),
    lambda s3: _manifest([["home/id_rsa", *_ok_line(s3)[1:]]]),
    lambda s3: _manifest([["recordings/" + "a" * 600, *_ok_line(s3)[1:]]]),
    lambda s3: _manifest([["recordings/a.bin", "ABC", 3, 1, 0o644]]),
    lambda s3: _manifest([[*_ok_line(s3)[:2], -1, 1, 0o644]]),
    lambda s3: _manifest([[*_ok_line(s3)[:2], "3", 1, 0o644]]),
    lambda s3: _manifest([[*_ok_line(s3)[:2], True, 1, 0o644]]),
    lambda s3: _manifest([[*_ok_line(s3)[:3], 1.5, 0o644]]),
    lambda s3: _manifest([[*_ok_line(s3)[:4], 0o10000]]),
    lambda s3: _manifest([_ok_line(s3) + ["extra"]]),
    lambda s3: _manifest([_ok_line(s3) + [True]]),                            # 3.380.F: only "archived"
    lambda s3: _manifest([_ok_line(s3) + ["ARCHIVED"]]),
    lambda s3: _manifest([_ok_line(s3) + ["archived", "archived"]]),
    lambda s3: _manifest([_ok_line(s3)[:4] + ["archived"]]),
    lambda s3: _manifest([{"path": "recordings/a.bin"}]),
    lambda s3: _manifest([_ok_line(s3), _ok_line(s3)]),                       # a path twice
    lambda s3: _manifest([_ok_line(s3), ["recordings/b.bin", s3.blob(b"aaa"), 4, 1, 0o644]]),
    lambda s3: _manifest([], header={"format": 2, "git": None, "unsent": {"files": 0, "bytes": 0}}),
    lambda s3: _manifest([], header={"format": 1, "git": "XYZ", "unsent": {"files": 0, "bytes": 0}}),
    lambda s3: _manifest([], header={"format": 1, "git": None, "unsent": {"files": -1, "bytes": 0}}),
    lambda s3: _manifest([], header={"format": 1, "git": None, "unsent": {}, "rover": "r2"}),
    lambda s3: _manifest([], header={"format": True, "git": None, "unsent": {"files": 0, "bytes": 0}}),
    lambda s3: _manifest([], raw=True),                                       # not gzip
    lambda s3: _manifest([_ok_line(s3)])[:-6],                                # cut short
    lambda s3: gzip.compress(b"not json\n"),
    lambda s3: gzip.compress(b""),                                            # no header
    lambda s3: gzip.compress(b"x" * (br.MAX_LINE + 10)),                      # one long line
])
def test_a_bad_manifest_is_422_and_no_snapshot_is_written(api, make):
    client, s3 = api
    r = _snapshot(client, s3, make(s3))
    assert r.status_code == 422, r.text
    assert not any(k.startswith("fleet/jetson/snapshots/") for k in s3.objects)


def test_a_gzip_bomb_is_refused_without_reading_it_all(api, monkeypatch):
    client, s3 = api
    monkeypatch.setattr(br, "MAX_MANIFEST_RAW", 10_000)
    header = json.dumps({"format": 1, "git": None, "unsent": {"files": 0, "bytes": 0}}).encode()
    gz = gzip.compress(header + b"\n" + b"\n" * 1_000_000)
    r = _snapshot(client, s3, gz)
    assert r.status_code == 422 and "unpacked" in r.text


@pytest.mark.parametrize("over", [{"size": 0}, {"size": br.MAX_MANIFEST_GZ + 1}, {"sha256": "abc"},
                                  {"rover": "jetson"}, {"size": "5"}])
def test_a_bad_snapshot_request_is_422(api, over):
    client, s3 = api
    assert _snapshot(client, s3, _manifest([]), **over).status_code == 422


def test_the_held_check_pages_through_every_blob(api):
    client, s3 = api
    lines = [[f"recordings/f{i}.bin", s3.blob(b"%d" % i), len(b"%d" % i), 1, 0o644] for i in range(2_500)]
    r = _snapshot(client, s3, _manifest(lines))
    assert r.status_code == 200 and r.json()["files"] == 2_500
    assert s3.lists == 1 + 3                       # the snapshots, then 2,500 blobs by 1,000


def test_a_later_snapshot_heads_only_the_blobs_the_last_one_did_not_name(api):
    client, s3 = api
    lines = [[f"recordings/f{i}.bin", s3.blob(b"%d" % i), len(b"%d" % i), 1, 0o644] for i in range(2_500)]
    assert _snapshot(client, s3, _manifest(lines)).status_code == 200
    s3.lists = s3.heads = 0
    new = [[f"recordings/n{i}.bin", s3.blob(b"new %d" % i), len(b"new %d" % i), 1, 0o644] for i in range(3)]
    lost = hashlib.sha256(b"lost").hexdigest()
    r = _snapshot(client, s3, _manifest(lines + new + [["recordings/l.bin", lost, 4, 1, 0o644]]))
    assert r.status_code == 409 and r.json()["missing"] == [lost]
    assert (s3.lists, s3.heads) == (1, 4)          # one list of the snapshots; 3 new and the lost
    r = _snapshot(client, s3, _manifest(lines + new))
    assert r.status_code == 200 and r.json()["files"] == 2_503


def test_an_unreadable_store_is_503(api):
    client, s3 = api
    gz = _manifest([["recordings/a.bin", s3.blob(b"aaa"), 3, 1, 0o644]])
    sha = s3.blob(gz)

    def boom(**kw):
        raise RuntimeError("AccessDenied")
    s3.list_objects_v2 = boom
    s3.head_object = boom
    assert client.post("/metrics/board-backup/snapshot", json={"sha256": sha, "size": len(gz)}).status_code == 503
    s3.get_object = boom
    assert client.post("/metrics/board-backup/snapshot", json={"sha256": sha, "size": len(gz)}).status_code == 503


def test_an_archived_file_passes_and_the_pointer_counts_it(api, monkeypatch):
    """3.380.F: a sixth element, exactly "archived", marks a file the board
    freed; its blob is still checked and still counted."""
    client, s3 = api
    monkeypatch.setattr(br, "utc_now", lambda: calendar.timegm((2027, 1, 4, 12, 0, 0)))
    a, b = s3.blob(b"aaa"), s3.blob(b"bbbb")
    gz = _manifest([["recordings/a.bin", a, 3, 1, 0o644, "archived"], ["recordings/b.bin", b, 4, 2, 0o640]])
    r = _snapshot(client, s3, gz)
    assert r.status_code == 200, r.text
    assert r.json()["files"] == 2 and r.json()["bytes"] == 7
    ptr = json.loads(s3.objects["fleet/jetson/snapshots/2027-01-04.json"])
    assert ptr["archived"] == 1
    lost = _manifest([["recordings/c.bin", hashlib.sha256(b"lost").hexdigest(), 4, 1, 0o644, "archived"]])
    r = _snapshot(client, s3, lost)
    assert r.status_code == 409 and r.json()["count"] == 1


def test_a_five_element_manifest_parses_as_before_f(api):
    """The orchestrator, 2026-12-13: a manifest with no archived row parses
    exactly as it did before 3.380.F, with archived 0."""
    _, s3 = api
    a = s3.blob(b"aaa")
    m = br.parse_manifest(_manifest([["recordings/a.bin", a, 3, 1, 0o644], ["recordings/b.bin", a, 3, 2, 0o600]]))
    assert m == {"header": {"format": 1, "git": "abcdef0", "unsent": {"files": 0, "bytes": 0}},
                 "names": {a: 3}, "files": 2, "bytes": 6, "archived": 0}


def test_the_board_writes_manifests_the_route_takes(api, tmp_path):
    """The uploader's own manifest, every root's kind of name, passes."""
    from tools.jetson import backup as bk
    client, s3 = api
    names = ["logs/picar-tunnel.log-20261213.gz", "maps/home/v3/map.pgm", "hw-metrics/rows/20261210.jsonl.gz",
             "recordings/what-i-saw/m1/found.jpg", "config/picar-backup.service.d/frame-log.conf",
             "recordings/inventory/20261210T024355.812267Z-Running_shoes.json", "logs/_vision-picar-x.log-1.gz"]
    b = bk.Backup("jetson", [], str(tmp_path / "state"), "http://x", None, git=lambda wt: None)
    for i, name in enumerate(names):
        sha = s3.blob(name.encode())
        b.ledger.seen(name, "/x", len(name), i, 0o640)
        b.ledger.mark(name, bk.SENT, sha256=sha)
    b.ledger.db.execute("UPDATE files SET state=?, archived_at=1 WHERE remote=?", (bk.ARCHIVED, names[3]))  # 3.380.F
    assert b.write_manifest(str(tmp_path / "m.gz"))["files"] == len(names)
    r = _snapshot(client, s3, (tmp_path / "m.gz").read_bytes())
    assert r.status_code == 200, r.text
    assert r.json()["files"] == len(names)
    assert json.loads(s3.objects[r.json()["key"]])["archived"] == 1


def test_every_hash_is_checked_against_a_listing_at_least_weekly(api, monkeypatch):
    client, s3 = api
    day = [calendar.timegm((2026, 12, 1, 12, 0, 0))]
    monkeypatch.setattr(br, "utc_now", lambda: day[0])
    a = s3.blob(b"aaa")
    gz = _manifest([["recordings/a.bin", a, 3, 1, 0o644]])
    assert _snapshot(client, s3, gz).status_code == 200
    ptr = json.loads(s3.objects["fleet/jetson/snapshots/2026-12-01.json"])
    assert ptr["full_check"] == "2026-12-01"
    del s3.objects[f"fleet/jetson/blobs/{a}"]      # lost some other way
    for d in range(1, br.FULL_CHECK_DAYS):         # trusted for the week
        day[0] += 86400
        s3.lists = 0
        assert _snapshot(client, s3, gz).status_code == 200
        assert s3.lists == 1                       # only the snapshots
    day[0] += 86400                                # a week on: every hash listed
    r = _snapshot(client, s3, gz)
    assert r.status_code == 409 and r.json()["missing"] == [a]


def test_a_full_check_dated_ahead_is_stale_and_a_slow_one_gives_way(api, monkeypatch):
    client, s3 = api
    day = [calendar.timegm((2026, 12, 1, 12, 0, 0))]
    monkeypatch.setattr(br, "utc_now", lambda: day[0])
    a = s3.blob(b"aaa")
    gz = _manifest([["recordings/a.bin", a, 3, 1, 0o644]])
    assert _snapshot(client, s3, gz).status_code == 200
    key = "fleet/jetson/snapshots/2026-12-01.json"
    ptr = json.loads(s3.objects[key])
    ptr["full_check"] = "2027-06-01"               # written under a wrong clock
    s3.objects[key] = json.dumps(ptr).encode()
    del s3.objects[f"fleet/jetson/blobs/{a}"]
    day[0] += 86400
    r = _snapshot(client, s3, gz)
    assert r.status_code == 409 and r.json()["missing"] == [a]
    s3.blob(b"aaa")
    day[0] += 86400 * br.FULL_CHECK_DAYS           # due a full check, but the listing is too slow
    monkeypatch.setattr(br, "FULL_CHECK_BUDGET_S", -1.0)
    s3.lists = 0
    r = _snapshot(client, s3, gz)
    assert r.status_code == 200 and s3.lists == 1  # only the snapshots: it gave way to the HEADs
    assert json.loads(s3.objects[r.json()["key"]])["full_check"] != r.json()["date"]
