# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.380 criterion 5: the walks service's presign route for the board's
store-and-forward backup (`control/backup_routes.py`)."""

import base64
import hashlib
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi import FastAPI, Header, HTTPException
from fastapi.testclient import TestClient

from control import backup_routes as br
from control.walk_store import LocalWalkStore

SECRET = "walks-s3cret-for-the-backup-test"
SHA = hashlib.sha256(b"hello").hexdigest()
B64 = base64.b64encode(hashlib.sha256(b"hello").digest()).decode()


def _require(x_app_secret: str = Header(default="")):
    if x_app_secret != SECRET:
        raise HTTPException(401, "no")


class FakeS3:
    """head_object answers from `objects`; presigning goes to a real SigV4
    client with made-up keys (no network), so the signed headers are real."""

    def __init__(self, objects=None):
        import boto3
        from botocore.config import Config
        self.objects = objects or {}
        self.real = boto3.client("s3", region_name="us-east-2", aws_access_key_id="AKIDEXAMPLE",
                                 aws_secret_access_key="x", config=Config(signature_version="s3v4"))
        self.signed = []

    def head_object(self, Bucket, Key, ChecksumMode=None):
        if (Bucket, Key) not in self.objects:
            raise RuntimeError("404")
        return self.objects[(Bucket, Key)]

    def generate_presigned_url(self, op, Params, ExpiresIn):
        self.signed.append((op, Params, ExpiresIn))
        return self.real.generate_presigned_url(op, Params=Params, ExpiresIn=ExpiresIn)


@pytest.fixture
def api():
    s3 = FakeS3()
    app = FastAPI()
    br.register_backup_routes(app, None, _require, client=s3, bucket="bk")
    return TestClient(app), s3


def _post(client, body=None, secret=SECRET, **over):
    body = body or {"board": "jetson", "path": "recordings/walks/w1/frame_0001.jpg",
                    "size": 5, "sha256": SHA}
    body.update(over)
    return client.post("/metrics/board-backup/presign", json=body, headers={"x-app-secret": secret})


def test_a_good_request_is_signed_for_exactly_its_key(api):
    client, s3 = api
    r = _post(client)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["key"] == "board-backup/jetson/recordings/walks/w1/frame_0001.jpg"
    assert out["expires_in"] == 900
    assert out["headers"] == {"x-amz-checksum-sha256": B64, "Content-Length": "5"}
    url = urlparse(out["url"])
    assert url.path.endswith("/board-backup/jetson/recordings/walks/w1/frame_0001.jpg")
    q = parse_qs(url.query)
    assert q["X-Amz-Expires"] == ["900"]
    signed = q["X-Amz-SignedHeaders"][0].split(";")
    assert "x-amz-checksum-sha256" in signed and "content-length" in signed
    assert "x-amz-checksum-sha256" not in q          # a header, never left in the query


def test_without_the_secret_it_is_401(api):
    client, s3 = api
    assert _post(client, secret="wrong").status_code == 401
    assert s3.signed == []


@pytest.mark.parametrize("path", [
    "/etc/passwd", "recordings/../x", "recordings/..", "recordings/./x", "recordings//x",
    "recordings\\x", "recordings/x\x00y", "recordings/.hidden", "onlyroot", "",
    "recordings/" + "a" * 600, "recordings/my secret file", "logs/.vision-picar-local-secrets",
    "home/.env", "home/x.pem", "home/x.key", "home/id_rsa", "recordings/a b",
])
def test_a_bad_path_is_422_and_never_signed(api, path):
    client, s3 = api
    assert _post(client, path=path).status_code == 422
    assert s3.signed == []


@pytest.mark.parametrize("over", [
    {"size": -1}, {"size": 5 * 1024 ** 3 + 1}, {"sha256": "ABC"}, {"sha256": SHA.upper()},
    {"board": "../x"}, {"board": ""}, {"board": "a/b"}, {"board": "x" * 65}, {"extra": 1},
])
def test_bad_fields_are_422(api, over):
    client, s3 = api
    assert _post(client, **over).status_code == 422
    assert s3.signed == []


def test_an_object_already_stored_with_the_same_bytes_is_not_signed_again(api):
    client, s3 = api
    key = "board-backup/jetson/recordings/walks/w1/frame_0001.jpg"
    s3.objects[("bk", key)] = {"ContentLength": 5, "ChecksumSHA256": B64}
    r = _post(client)
    assert r.json() == {"have": True, "key": key}
    assert s3.signed == []
    s3.objects[("bk", key)] = {"ContentLength": 5, "ChecksumSHA256": "other"}
    assert "url" in _post(client).json()             # different bytes: send again


def test_names_the_board_writes_are_taken(api):
    client, _ = api
    for path in ("logs/picar-tunnel.log-20261213.gz", "maps/home/v3/map.pgm",
                 "hw-metrics/rows/20261210.jsonl.gz", "recordings/what-i-saw/m1/found.jpg",
                 "recordings/inventory/20261210T024355.812267Z-Running_shoes.json"):
        assert _post(client, path=path).status_code == 200, path


def test_a_signing_failure_is_503():
    class Broken(FakeS3):
        def generate_presigned_url(self, *a, **k):
            raise ValueError("no creds")
    app = FastAPI()
    br.register_backup_routes(app, None, _require, client=Broken(), bucket="bk")
    assert _post(TestClient(app)).status_code == 503


def test_the_walks_service_mounts_it(tmp_path, monkeypatch):
    """Mounted on the walks app behind its secret; a local store has no
    bucket to sign for, so 503 rather than a URL to nowhere."""
    monkeypatch.setenv("APP_SHARED_SECRET", SECRET)
    from control.admin_server import create_app
    client = TestClient(create_app(store=LocalWalkStore(tmp_path / "walks")))
    body = {"board": "jetson", "path": "recordings/x.json", "size": 5, "sha256": SHA}
    assert client.post("/metrics/board-backup/presign", json=body).status_code == 401
    r = client.post("/metrics/board-backup/presign", json=body, headers={"x-app-secret": SECRET})
    assert r.status_code == 503


@pytest.mark.parametrize("over", [{"path": "recordings/a\n"}, {"board": "jetson\n"},
                                  {"sha256": SHA + "\n"}])
def test_a_trailing_newline_is_422(api, over):
    client, s3 = api
    assert _post(client, **over).status_code == 422
    assert s3.signed == []
