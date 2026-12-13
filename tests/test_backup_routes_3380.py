# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.380 criterion 5: the walks service's presign route for the board's
store-and-forward backup (`control/backup_routes.py`). Since 3.380.G the
route takes the rover's token and the key is the token's rover's."""

import base64
import hashlib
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


TOKEN = {}


def _rover_app(tmp_path, client):
    reg = fr.DirRegistry(tmp_path / "fleet")
    TOKEN["t"] = fr.enrol(reg, "jetson")
    app = FastAPI()
    br.register_backup_routes(app, None, fr.make_require_rover(lambda: reg), client=client, bucket="bk")
    return app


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
def api(tmp_path):
    s3 = FakeS3()
    return TestClient(_rover_app(tmp_path, s3)), s3


def _post(client, body=None, token=None, **over):
    body = body or {"path": "recordings/walks/w1/frame_0001.jpg", "size": 5, "sha256": SHA}
    body.update(over)
    return client.post("/metrics/board-backup/presign", json=body,
                       headers={"x-rover-token": token or TOKEN["t"]})


def test_a_good_request_is_signed_for_exactly_its_key(api):
    client, s3 = api
    r = _post(client)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["key"] == "fleet/jetson/files/recordings/walks/w1/frame_0001.jpg"
    assert out["expires_in"] == 900
    assert out["headers"] == {"x-amz-checksum-sha256": B64, "Content-Length": "5"}
    url = urlparse(out["url"])
    assert url.path.endswith("/fleet/jetson/files/recordings/walks/w1/frame_0001.jpg")
    q = parse_qs(url.query)
    assert q["X-Amz-Expires"] == ["900"]
    signed = q["X-Amz-SignedHeaders"][0].split(";")
    assert "x-amz-checksum-sha256" in signed and "content-length" in signed
    assert "x-amz-checksum-sha256" not in q          # a header, never left in the query


def test_without_a_rover_token_it_is_401(api):
    client, s3 = api
    assert _post(client, token="wrong").status_code == 401
    assert _post(client, token="rvr_" + "A" * 43).status_code == 401
    r = client.post("/metrics/board-backup/presign", headers={"x-app-secret": SECRET},
                    json={"path": "recordings/x.json", "size": 5, "sha256": SHA})
    assert r.status_code == 401                      # the walks secret is no rover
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
    {"board": "jetson"}, {"rover": "jetson"}, {"board": "../x"}, {"extra": 1},
])
def test_bad_fields_are_422(api, over):
    client, s3 = api
    assert _post(client, **over).status_code == 422
    assert s3.signed == []


def test_an_object_already_stored_with_the_same_bytes_is_not_signed_again(api):
    client, s3 = api
    key = "fleet/jetson/files/recordings/walks/w1/frame_0001.jpg"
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


def test_a_signing_failure_is_503(tmp_path):
    class Broken(FakeS3):
        def generate_presigned_url(self, *a, **k):
            raise ValueError("no creds")
    assert _post(TestClient(_rover_app(tmp_path, Broken()))).status_code == 503


def test_the_walks_service_mounts_it(tmp_path, monkeypatch):
    """Mounted on the walks app behind the rover token; a local store has no
    bucket to sign for, so 503 rather than a URL to nowhere."""
    monkeypatch.setenv("APP_SHARED_SECRET", SECRET)
    from control.admin_server import create_app
    store = LocalWalkStore(tmp_path / "walks")
    token = fr.enrol(fr.registry_for(store), "jetson")
    client = TestClient(create_app(store=store))
    body = {"path": "recordings/x.json", "size": 5, "sha256": SHA}
    assert client.post("/metrics/board-backup/presign", json=body).status_code == 401
    r = client.post("/metrics/board-backup/presign", json=body, headers={"x-app-secret": SECRET})
    assert r.status_code == 401
    r = client.post("/metrics/board-backup/presign", json=body, headers={"x-rover-token": token})
    assert r.status_code == 503


@pytest.mark.parametrize("over", [{"path": "recordings/a\n"}, {"sha256": SHA + "\n"}])
def test_a_trailing_newline_is_422(api, over):
    client, s3 = api
    assert _post(client, **over).status_code == 422
    assert s3.signed == []
