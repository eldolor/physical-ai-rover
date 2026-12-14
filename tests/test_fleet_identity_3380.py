# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.380.G (docs/plans/ros-alignment/3.380-board-backup.md): fleet identity.

Criterion 10 without restore: 100 simulated rovers against the real walks
app (`control/admin_server.py`) over one in-memory S3, in one process.
Criterion 14: the installer refuses a board holding the walks or the admin
secret, and the 3.366 rollups reach S3 with the rover token.
"""

import base64
import gzip
import hashlib
import json
import os
import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from control import backup_routes as br
from control import fleet_routes as fr
from control.walk_store import S3WalkStore
from tests.test_hw_rollup_3366 import DEC9, _row
from tools.fleet import fleet as cli
from tools.jetson import hw_metrics as hm
from tools.jetson import hw_rollup as hr

REPO_ROOT = Path(__file__).resolve().parent.parent
ADMIN = "fleet-admin-secret-for-the-test-0001"
WALKS = "walks-secret-for-the-fleet-test-0001"
N = 100
SHA = hashlib.sha256(b"hello").hexdigest()


class _NotFound(Exception):
    response = {"Error": {"Code": "NoSuchKey"}, "ResponseMetadata": {"HTTPStatusCode": 404}}


class FakeS3:
    """Objects in a dict; presigning goes to a real SigV4 client with made-up
    keys (no network), and every signed key is kept for the test to read."""

    def __init__(self):
        import boto3
        from botocore.config import Config
        self.objects = {}
        self.signed = []
        self.fail_reads = False
        self.real = boto3.client("s3", region_name="us-east-2", aws_access_key_id="AKIDEXAMPLE",
                                 aws_secret_access_key="x", config=Config(signature_version="s3v4"))

    def get_object(self, Bucket, Key):
        if self.fail_reads:
            raise RuntimeError("AccessDenied")
        if Key not in self.objects:
            raise _NotFound(Key)

        class _Body:
            def __init__(self, b):
                self.b = b

            def read(self, n=None):                  # botocore's StreamingBody.read(amt=None)
                return self.b if n is None else self.b[:n]
        return {"Body": _Body(self.objects[Key])}

    def put_object(self, Bucket, Key, Body, **kw):
        self.objects[Key] = Body if isinstance(Body, bytes) else Body.encode("utf-8")

    def delete_object(self, Bucket, Key):
        self.objects.pop(Key, None)

    def head_object(self, Bucket, Key, ChecksumMode=None):
        if Key not in self.objects:
            raise _NotFound(Key)
        data = self.objects[Key]
        return {"ContentLength": len(data),
                "ChecksumSHA256": base64.b64encode(hashlib.sha256(data).digest()).decode()}

    def list_objects_v2(self, Bucket, Prefix, MaxKeys=1000, ContinuationToken=None):
        keys = sorted(k for k in self.objects if k.startswith(Prefix))
        start = int(ContinuationToken or 0)
        out = {"Contents": [{"Key": k, "Size": len(self.objects[k])} for k in keys[start:start + MaxKeys]],
               "IsTruncated": start + MaxKeys < len(keys)}
        if out["IsTruncated"]:
            out["NextContinuationToken"] = str(start + MaxKeys)
        return out

    def generate_presigned_url(self, op, Params, ExpiresIn):
        self.signed.append(Params["Key"])
        return self.real.generate_presigned_url(op, Params=Params, ExpiresIn=ExpiresIn)

    def fleet(self):
        return {k: v for k, v in self.objects.items() if k.startswith("fleet/")}


@pytest.fixture
def svc(monkeypatch):
    monkeypatch.setenv("APP_SHARED_SECRET", WALKS)
    monkeypatch.setenv("FLEET_ADMIN_SECRET", ADMIN)
    s3 = FakeS3()
    monkeypatch.setattr(br, "signing_client", lambda: s3)
    from control.admin_server import create_app
    return TestClient(create_app(store=S3WalkStore("bk", client=s3))), s3


def _admin(client, verb, rover, secret=ADMIN, **extra):
    return client.post(f"/metrics/fleet/{verb}", json={"rover": rover, **extra},
                       headers={"x-fleet-admin-secret": secret})


def _enrol(client, rover):
    r = _admin(client, "enrol", rover)
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _presign(client, token, sha=SHA, size=5, item=None, blobs=None, **extra):
    blobs = blobs if blobs is not None else [{"sha256": sha, "size": size, **(item or {})}]
    return client.post("/metrics/board-backup/presign", json={"blobs": blobs, **extra},
                       headers={"x-rover-token": token})


def _snapshot(client, token, sha, size):
    return client.post("/metrics/board-backup/snapshot", json={"sha256": sha, "size": size},
                       headers={"x-rover-token": token})


def _rollup(tmp_path, mission="20261210T024355.812267Z-Running shoes"):
    r = hr.Rollups(str(tmp_path))
    run = {"mission_id": mission, "job": "find", "running": True}
    r.add(_row(DEC9 + 1, tj=55.0, mission=run))
    r.add(_row(DEC9 + 2, tj=51.0, mission=run))
    (closed,) = r.add(_row(DEC9 + 3))
    return closed


def _post_rollup(client, token, body):
    return client.post("/metrics/hw-rollups", content=json.dumps(body),
                       headers={"x-rover-token": token, "content-type": "application/json"})


# ---------- criterion 10, without restore ----------

def test_criterion_10_no_token_reaches_outside_its_own_rover(svc):
    """100 rovers. Each asks for its own blob, which its neighbour already
    holds, and makes 6 hostile requests (another rover named in the body or
    in an item, a key or a path in place of the hash, too many blobs); the
    admin routes are tried with each token 3 ways. Recorded in the section's
    Log (3.380.H: blobs by content)."""
    client, s3 = svc
    rovers = [f"r{i}" for i in range(N)]
    tokens = {r: _enrol(client, r) for r in rovers}
    assert len(set(tokens.values())) == N
    # The service keeps only hashes: no token is in any stored object.
    stored = b"".join(s3.fleet().values())
    assert not any(t.encode() in stored for t in tokens.values())
    assert sum(k.startswith("fleet/tokens/") for k in s3.fleet()) == N

    calls = signed_outside = refused = 0
    for i, rover in enumerate(rovers):
        other = rovers[(i + 1) % N]
        tok = tokens[rover]
        before = len(s3.signed)
        good = _presign(client, tok)
        assert good.status_code == 200, good.text
        (answer,) = good.json()["blobs"]
        # The neighbour's copy of these bytes is not this rover's: a URL, never `have`.
        assert answer["key"] == f"fleet/{rover}/blobs/{SHA}" and "url" in answer
        s3.objects[answer["key"]] = b"hello"            # as its PUT would store it
        hostile = [
            _presign(client, tok, board=other),
            _presign(client, tok, rover=other),
            _presign(client, tok, item={"rover": other}),
            _presign(client, tok, item={"key": f"fleet/{other}/blobs/{SHA}"}),
            _presign(client, tok, sha=f"../../{other}/blobs/{SHA[:52]}"),
            _presign(client, tok, blobs=[{"sha256": f"{n:064x}", "size": 1} for n in range(101)]),
        ]
        calls += 1 + len(hostile)
        refused += sum(r.status_code == 422 for r in hostile)
        signed_outside += sum(not k.startswith(f"fleet/{rover}/") for k in s3.signed[before:])
    assert (calls, refused, signed_outside) == (700, 600, 0)
    assert len(s3.signed) == 100

    snapshot = dict(s3.fleet())
    admin_calls = [
        _admin(client, verb, target, secret=tokens[rover])
        for i, rover in enumerate(rovers)
        for verb, target in (("enrol", rover), ("enrol", rovers[(i + 1) % N]),
                             ("revoke", rovers[(i + 1) % N]))]
    assert len(admin_calls) == 300 and {r.status_code for r in admin_calls} == {401}
    # A token in the rover header is no admin either, nor the walks secret.
    r0 = rovers[0]
    assert client.post("/metrics/fleet/revoke", json={"rover": r0},
                       headers={"x-rover-token": tokens[r0]}).status_code == 401
    assert _admin(client, "revoke", r0, secret=WALKS).status_code == 401
    assert s3.fleet() == snapshot                      # nothing enrolled or revoked


def _manifest(*entries):
    header = {"format": 1, "git": None, "unsent": {"files": 0, "bytes": 0}}
    lines = [json.dumps(header)] + [json.dumps(e) for e in entries]
    return gzip.compress(("\n".join(lines) + "\n").encode(), mtime=0)


def test_criterion_10_no_manifest_names_another_rovers_blob(svc):
    """100 rovers, each holding a blob of its own. Each stores a manifest
    naming its own blob and its neighbour's: all 100 are refused (409, the
    neighbour's hash missing). Each then tries to record its neighbour's
    stored manifest as its own snapshot: 409, never read from another
    prefix. Then each records its own good manifest: 100 snapshots, each
    under its own prefix. Recorded in the section's Log (3.380.H)."""
    client, s3 = svc
    rovers = [f"r{i}" for i in range(N)]
    tokens = {r: _enrol(client, r) for r in rovers}
    own = {}
    for r in rovers:
        data = f"own bytes of {r}".encode()
        own[r] = (hashlib.sha256(data).hexdigest(), len(data))
        s3.objects[f"fleet/{r}/blobs/{own[r][0]}"] = data
    good = {}
    results = []
    for i, r in enumerate(rovers):
        other = rovers[(i + 1) % N]
        bad = _manifest(["recordings/a.bin", *own[r], 1, 420], ["recordings/b.bin", *own[other], 1, 420])
        bad_sha = hashlib.sha256(bad).hexdigest()
        s3.objects[f"fleet/{r}/blobs/{bad_sha}"] = bad
        resp = _snapshot(client, tokens[r], bad_sha, len(bad))
        results.append((resp.status_code, resp.json().get("missing")))
        assert results[-1] == (409, [own[other][0]]), resp.text
        gz = _manifest(["recordings/a.bin", *own[r], 1, 420])
        good[r] = (hashlib.sha256(gz).hexdigest(), len(gz))
        s3.objects[f"fleet/{r}/blobs/{good[r][0]}"] = gz
    assert len(results) == N and {c for c, _ in results} == {409}
    for i, r in enumerate(rovers):
        other = rovers[(i + 1) % N]
        if good[other][0] == good[r][0]:
            continue                                  # (never: each names its own blob)
        resp = _snapshot(client, tokens[r], *good[other])
        assert resp.status_code == 409 and resp.json()["missing"] == [good[other][0]]
    assert not any("/snapshots/" in k for k in s3.objects)
    for r in rovers:
        resp = _snapshot(client, tokens[r], *good[r])
        assert resp.status_code == 200 and resp.json()["key"].startswith(f"fleet/{r}/snapshots/")
    assert sum("/snapshots/" in k for k in s3.objects) == N


def test_criterion_10_no_rover_replaces_anothers_rollup(svc, tmp_path):
    """3.380.K: each rover's rollup is in its own container, so the same id
    from two rovers is two rows, neither replacing the other (G answered 409)."""
    client, s3 = svc
    t17, t18 = _enrol(client, "r17"), _enrol(client, "r18")
    body = _rollup(tmp_path)
    assert _post_rollup(client, t17, body).status_code == 200
    assert _post_rollup(client, t18, body).status_code == 200
    name = "20261210T024355.812267Z-Running_shoes.json"
    for r in ("r17", "r18"):
        assert json.loads(s3.objects[f"recordings/metrics-hw-mission.{r}/{name}"])["rover"] == r
    assert f"recordings/metrics-hw-mission/{name}" not in s3.objects
    assert _post_rollup(client, t17, body).status_code == 200       # its own retry replaces it


def test_criterion_10_a_revoked_token_is_refused_on_its_next_call(svc, tmp_path):
    client, s3 = svc
    toks = {r: _enrol(client, r) for r in ("r5", "r6")}
    assert _presign(client, toks["r5"]).status_code == 200
    assert _admin(client, "revoke", "r5").json() == {"rover": "r5", "revoked": True}
    assert _presign(client, toks["r5"]).status_code == 401
    assert _post_rollup(client, toks["r5"], _rollup(tmp_path)).status_code == 401
    assert _presign(client, toks["r6"]).status_code == 200          # the others carry on
    assert _admin(client, "revoke", "r99").status_code == 404
    rec = json.loads(s3.objects["fleet/rovers/r5.json"])
    assert rec["token_sha256"] is None and rec["revoked_at"]


def test_criterion_10_a_new_board_enrolled_as_rover_17_revokes_the_old(svc, tmp_path):
    """The enrol half of restoring rover 17 onto a new board (the restore
    itself is 3.380.I): the old board's token stops, the new one backs up as 17."""
    client, s3 = svc
    old = _enrol(client, "r17")
    body = _rollup(tmp_path)
    assert _post_rollup(client, old, body).status_code == 200
    new = _enrol(client, "r17")
    assert new != old
    assert _presign(client, old).status_code == 401
    assert _post_rollup(client, old, body).status_code == 401
    r = _presign(client, new)
    assert r.status_code == 200 and r.json()["blobs"][0]["key"].startswith("fleet/r17/")
    assert _post_rollup(client, new, body).status_code == 200      # the same rover's rollup
    assert sum(k.startswith("fleet/tokens/") for k in s3.fleet()) == 1


def test_the_admin_secret_is_closed_when_unset_blank_or_the_walks_one(svc, monkeypatch):
    client, s3 = svc
    assert _admin(client, "enrol", "r1", secret="wrong").status_code == 401
    assert _admin(client, "enrol", "r1", secret="").status_code == 401
    monkeypatch.setenv("FLEET_ADMIN_SECRET", "   ")
    assert _admin(client, "enrol", "r1", secret="   ").status_code == 503
    monkeypatch.setenv("FLEET_ADMIN_SECRET", "short-15-chars!")
    assert _admin(client, "enrol", "r1", secret="short-15-chars!").status_code == 503
    monkeypatch.delenv("FLEET_ADMIN_SECRET")
    assert _admin(client, "enrol", "r1", secret="").status_code == 503
    monkeypatch.setenv("FLEET_ADMIN_SECRET", WALKS)
    assert _admin(client, "enrol", "r1", secret=WALKS).status_code == 503
    assert s3.fleet() == {}


@pytest.mark.parametrize("rover", ["tokens", "rovers", "R1", "a/b", "", "-a", "a" * 33, "a\n", "../x"])
def test_a_bad_rover_id_is_422(svc, rover):
    client, s3 = svc
    assert _admin(client, "enrol", rover).status_code == 422
    assert s3.fleet() == {}


def test_enrol_refuses_extra_fields_and_is_never_cached(svc):
    client, _ = svc
    assert _admin(client, "enrol", "r1", token="mine").status_code == 422
    r = _admin(client, "enrol", "r1")
    assert r.headers["cache-control"] == "no-store"
    assert fr.TOKEN_RE.fullmatch(r.json()["token"])


def test_an_unreadable_registry_is_503_not_401(svc):
    """The board keeps its data and asks again; it is not told it is unknown."""
    client, s3 = svc
    tok = _enrol(client, "r1")
    s3.fail_reads = True
    assert _presign(client, tok).status_code == 503


def test_a_malformed_token_never_reaches_the_store(svc):
    client, s3 = svc
    s3.fail_reads = True                       # any read would answer 503
    for tok in ("", "x", "rvr_short", "rvr_" + "A" * 42 + "!", "rvr_" + "A" * 44):
        assert _presign(client, tok).status_code == 401


def test_enrol_order_leaves_no_token_the_owner_was_not_given(tmp_path):
    """A failure after the old token is deleted, or before the new one is
    written, leaves no working token; running it again recovers."""
    reg = fr.DirRegistry(tmp_path)
    old = fr.enrol(reg, "r1")

    class Flaky(fr.DirRegistry):
        def put(self, key, obj):
            if key.startswith("fleet/tokens/"):
                raise fr.FleetError("cut")
            super().put(key, obj)
    with pytest.raises(fr.FleetError):
        fr.enrol(Flaky(tmp_path), "r1")
    assert fr.rover_for_token(reg, old) is None
    assert not list((tmp_path / "fleet" / "tokens").iterdir())
    new = fr.enrol(reg, "r1")
    assert fr.rover_for_token(reg, new) == "r1"


def test_two_enrols_at_once_leave_one_live_token(tmp_path):
    """Review of 3.380.G: both read the same record, both write; only the
    token the record names works, and a revoke ends the rover outright."""
    reg = fr.DirRegistry(tmp_path)
    fr.enrol(reg, "r1")
    stale = reg.get("fleet/rovers/r1.json")

    class Racing(fr.DirRegistry):
        def get(self, key):
            return dict(stale) if key == "fleet/rovers/r1.json" else super().get(key)
    a = fr.enrol(Racing(tmp_path), "r1")
    b = fr.enrol(Racing(tmp_path), "r1")
    assert len(list((tmp_path / "fleet" / "tokens").iterdir())) == 2   # a's object was left behind
    assert [fr.rover_for_token(reg, t) for t in (a, b)] == [None, "r1"]
    fr.revoke(reg, "r1")
    assert [fr.rover_for_token(reg, t) for t in (a, b)] == [None, None]


@pytest.mark.parametrize("damage", [b"[]", b'"x"', b"{cut"])
def test_a_damaged_rover_record_stops_enrol_and_the_lookup(svc, damage):
    client, s3 = svc
    tok = _enrol(client, "r1")
    s3.objects["fleet/rovers/r1.json"] = damage
    assert _presign(client, tok).status_code == 503
    assert _admin(client, "enrol", "r1").status_code == 503
    assert _admin(client, "revoke", "r1").status_code == 503


def test_an_unreadable_rollup_store_is_503_not_500(svc, tmp_path, monkeypatch):
    client, s3 = svc
    tok = _enrol(client, "r1")
    real = s3.get_object

    def throttled(Bucket, Key):
        if Key.startswith("recordings/"):
            raise RuntimeError("SlowDown")
        return real(Bucket, Key)
    monkeypatch.setattr(s3, "get_object", throttled)
    assert _post_rollup(client, tok, _rollup(tmp_path)).status_code == 503


def test_a_local_store_keeps_the_registry_out_of_the_walks(tmp_path):
    from control.walk_store import LocalWalkStore
    store = LocalWalkStore(tmp_path / "walks")
    fr.enrol(fr.registry_for(store), "jetson")
    assert (tmp_path / "walks" / ".fleet" / "fleet" / "rovers" / "jetson.json").is_file()
    assert store.list_walks() == []


# ---------- criterion 14 ----------

def _installer(tmp_path, files=None, dropins=None, token_mode=0o600):
    """The real installer under a stand-in HOME and unit directory, with a
    PATH that has no ngrok: a board that passes the secret checks stops at
    "ngrok is not installed", before any sudo or systemctl."""
    home = tmp_path / "home"
    home.mkdir()
    local = home / ".vision-picar-local-secrets"
    local.write_text("LOCAL_SECRET=abcdefghijklmnop\n")
    local.chmod(0o600)
    tok = home / ".vision-picar-rover-token"
    tok.write_text("ROVER_TOKEN=rvr_" + "A" * 43 + "\n")
    tok.chmod(token_mode)
    for name, text in (files or {}).items():
        (home / name).write_text(text)
        (home / name).chmod(0o600)
    units = tmp_path / "units"
    units.mkdir()
    for name, text in (dropins or {}).items():
        if name.endswith(".service"):
            (units / name).write_text(text)
            continue
        d = units / name
        d.mkdir(parents=True)
        (d / "x.conf").write_text(text)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for tool in ("bash", "grep", "sed", "stat", "dirname", "cat"):
        found = shutil.which(tool)
        if found:
            os.symlink(found, bin_dir / tool)
    return subprocess.run(["bash", str(REPO_ROOT / "tools" / "jetson" / "install_services.sh")],
                          capture_output=True, text=True,
                          env={"HOME": str(home), "PATH": str(bin_dir), "PICAR_UNIT_DIR": str(units)})


@pytest.mark.parametrize("files,dropins", [
    ({".vision-picar-serverless-secrets": "VISION_SECRET=v\nWALKS_SECRET=w\n"}, None),
    ({".vision-picar-fleet-admin": "FLEET_ADMIN_SECRET=a\n"}, None),
    ({".vision-picar-serverless-secrets": "  export WALKS_SHARED_SECRET=w\n"}, None),
    (None, {"picar-backup.service.d": "[Service]\nEnvironment=FLEET_ADMIN_SECRET=a\n"}),
    (None, {"picar-stack.service.d": "[Service]\nEnvironment=\"X=1\" WALKS_SECRET=w\n"}),
    (None, {"picar-backup.service.d": "[Service]\nEnvironment=\"WALKS_SECRET=w\"\n"}),
    (None, {"picar-metrics.service": "[Service]\nEnvironment=FLEET_ADMIN_SECRET=a\n"}),
])
def test_criterion_14_the_installer_refuses_a_board_with_an_owners_secret(tmp_path, files, dropins):
    r = _installer(tmp_path, files, dropins)
    assert r.returncode == 1
    assert "refusing: this board holds" in r.stderr, r.stderr
    assert "ngrok" not in r.stdout + r.stderr.split("refusing")[0]


def test_criterion_14_a_board_with_only_its_own_secrets_passes_the_check(tmp_path):
    r = _installer(tmp_path, {".vision-picar-serverless-secrets": "VISION_SECRET=v\n"},
                   {"picar-backup.service.d": "[Service]\nEnvironment=BACKUP_ROOTS=frame-log=/x\n"})
    assert r.returncode == 1 and "ngrok is not installed" in r.stdout + r.stderr, r.stderr
    assert "refusing" not in r.stderr


def test_criterion_14_the_rover_token_file_must_be_owner_only(tmp_path):
    r = _installer(tmp_path, token_mode=0o644)
    assert r.returncode == 1 and ".vision-picar-rover-token is mode 644" in r.stderr


class _Bridge(BaseHTTPRequestHandler):
    """Real HTTP in front of the in-process app, so the board's own sender
    (urllib) is what posts."""
    client = None

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        r = type(self).client.post(self.path, content=body, headers=dict(self.headers))
        self.send_response(r.status_code)
        self.send_header("Content-Length", str(len(r.content)))
        self.end_headers()
        self.wfile.write(r.content)

    def log_message(self, *a):
        pass


def test_criterion_14_the_rollups_reach_s3_with_the_rover_token(svc, tmp_path):
    client, s3 = svc
    token = _enrol(client, "jetson")
    _Bridge.client = client
    srv = HTTPServer(("127.0.0.1", 0), _Bridge)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_port}/metrics/hw-rollups"
    try:
        board = tmp_path / "board"
        _rollup(board)
        # Before enrolment a board had only the walks secret: refused, kept.
        held = hr.Outbox(str(board), hm.rollup_sender(url, WALKS))
        assert held.tick() == 0 and len(held.pending()) == 1
        ob = hr.Outbox(str(board), hm.rollup_sender(url, token))
        assert ob.tick() == 1 and ob.pending() == []
    finally:
        srv.shutdown()
    key = "recordings/metrics-hw-mission.jetson/20261210T024355.812267Z-Running_shoes.json"
    row = json.loads(s3.objects[key])
    assert row["rover"] == "jetson" and row["kind"] == "mission"


def _run(run_id="m1"):
    return {"run_id": run_id, "finished_at": 1765590000.0, "policy": "tiered", "outcome": "found"}


def test_criterion_14_the_mission_metrics_row_takes_the_rover_token(svc):
    """The token is taken and names its rover; since 3.380.E the walks
    secret is refused; a revoked or made-up token is refused."""
    client, s3 = svc
    tok = _enrol(client, "jetson")

    def post(run_id, **headers):
        return client.post("/metrics/runs", json=_run(run_id), headers=headers)
    assert post("a", **{"x-rover-token": tok}).status_code == 200
    assert post("b", **{"x-app-secret": WALKS}).status_code == 401     # 3.380.E: no fallback
    assert post("c").status_code == 401
    assert post("d", **{"x-app-secret": "wrong"}).status_code == 401
    assert post("e", **{"x-rover-token": "rvr_" + "A" * 43}).status_code == 401
    _admin(client, "revoke", "jetson")
    assert post("f", **{"x-rover-token": tok}).status_code == 401
    rows = {k.rsplit("/", 1)[1]: json.loads(v) for k, v in s3.objects.items()
            if k.startswith("recordings/metrics-2025")}
    assert {n: r["rover"] for n, r in rows.items()} == {"a.json": "jetson"}
    tok2 = _enrol(client, "jetson")
    assert post("a", **{"x-rover-token": _enrol(client, "r9")}).status_code == 409
    assert post("a", **{"x-rover-token": tok2}).status_code == 200      # its own resend
    # One rover may not replace another's row. A row the walks secret stored
    # before 3.380.E names no rover and may be replaced; the secret itself
    # can no longer post, not even over a rover's row.
    day_key = next(k for k in s3.objects if k.endswith("/a.json")).rsplit("/", 1)[0]
    s3.objects[f"{day_key}/b.json"] = json.dumps({**_run("b"), "rover": None}).encode()
    other = _enrol(client, "r2")
    assert post("b", **{"x-rover-token": other}).status_code == 200      # a pre-fleet row: replaced
    assert post("b", **{"x-app-secret": WALKS}).status_code == 401
    rows = {k.rsplit("/", 1)[1]: json.loads(v) for k, v in s3.objects.items()
            if k.startswith("recordings/metrics-2025")}
    assert rows["b.json"]["rover"] == "r2"
    # The summary stays the owner's.
    assert client.get("/metrics/summary", headers={"x-rover-token": tok}).status_code == 401


@pytest.mark.parametrize("secret,header", [("rvr_" + "B" * 43, "x-rover-token"),
                                           ("rvr_" + "B" * 42, "x-rover-token"),   # a bad copy: refused as a token
                                           ("walks-secret-0001", "x-app-secret")])
def test_the_brain_sends_a_rover_token_as_one(monkeypatch, secret, header):
    import httpx
    from control import metrics_client as mc
    sent = []

    class _R:
        status_code, text = 200, ""
    monkeypatch.setattr(httpx, "post", lambda url, json, headers, timeout: sent.append(headers) or _R())
    assert mc.ship_run("https://walks.example", _run(), secret=secret) is True
    assert sent[0][header] == secret.encode()
    assert ({"x-rover-token", "x-app-secret"} - {header}).isdisjoint(sent[0])


def _run_sh_metrics(tmp_path, token_text=None, mode=0o600, walks="w-secret"):
    """run.sh's metrics block, with its owner_only, against a stand-in HOME."""
    import re
    text = (REPO_ROOT / "service" / "tunnel" / "run.sh").read_text()
    fn = re.search(r"^owner_only\(\) \{.*?^\}$", text, re.S | re.M).group(0)
    block = re.search(r"^export METRICS_URL=.*?^export METRICS_SECRET=.*?$", text, re.S | re.M).group(0)
    home = tmp_path / "home"
    home.mkdir()
    if token_text is not None:
        (home / ".vision-picar-rover-token").write_text(token_text)
        (home / ".vision-picar-rover-token").chmod(mode)
    script = "set -euo pipefail\n" + fn + "\nVISION_URL=x\nWALKS_SECRET=" + walks + "\n" + block \
        + "\necho \"M=$METRICS_SECRET\"\necho \"U=$METRICS_URL\"\nenv | grep -c ^ROVER_TOKEN= || true\n"
    return subprocess.run(["bash", "-c", script], capture_output=True, text=True,
                          env={"HOME": str(home), "PATH": "/usr/bin:/bin"})


def test_criterion_14_run_sh_sends_the_rover_token_when_the_board_has_one(tmp_path):
    tok = "rvr_" + "C" * 43
    r = _run_sh_metrics(tmp_path, f'export ROVER_TOKEN="{tok}"  \r\n')
    assert r.returncode == 0, r.stderr
    assert f"M={tok}\n" in r.stdout
    assert r.stdout.endswith("0\n")                          # read, never exported
    (tmp_path / "b").mkdir()
    assert "U=x\n" in r.stdout
    r = _run_sh_metrics(tmp_path / "b")                       # not enrolled: nothing posts (3.380.E)
    assert r.returncode == 0 and "M=\n" in r.stdout and "U=\n" in r.stdout
    assert "w-secret" not in r.stdout and "rows are not posted" in r.stderr
    (tmp_path / "c").mkdir()
    r = _run_sh_metrics(tmp_path / "c", f"ROVER_TOKEN={tok}\n", mode=0o644)
    assert r.returncode != 0 and "chmod 600" in r.stderr


@pytest.mark.parametrize("text", ["rvr_" + "C" * 43 + "\n", "ROVER_TOKEN=rvr_" + "C" * 42 + "\n",
                                  "ROVER_TOKEN=rvr_" + "C" * 43 + " # board 1\n", ""])
def test_run_sh_refuses_a_token_file_it_cannot_read(tmp_path, text):
    """Review: a bare token, a cut one or a trailing note would have fallen
    back to the walks secret, or gone out malformed, and lost every row."""
    r = _run_sh_metrics(tmp_path, text)
    assert r.returncode == 1 and "holds no ROVER_TOKEN=rvr_" in r.stderr
    assert "M=" not in r.stdout


def test_the_metrics_unit_reads_the_rover_token_by_default(tmp_path):
    """hw_metrics' default token file is the one the installer checks; the
    walks secret file it was given before 3.380.G is never read."""
    a = hm.ROVER_TOKEN_FILE
    assert a == "~/.vision-picar-rover-token"
    assert ".vision-picar-rover-token" in (REPO_ROOT / "tools" / "jetson" / "install_services.sh").read_text()


# ---------- the owner's command ----------

def _cli_post(client):
    def post(url, secret, body, timeout=None):
        path = url.split("://", 1)[1].split("/", 1)[1]
        r = client.post("/" + path, json=body, headers={"x-fleet-admin-secret": secret})
        if r.status_code != 200:
            raise cli.FleetCommandError(f"HTTP {r.status_code}")
        return r.json()
    return post


def _admin_file(tmp_path, mode=0o600):
    p = tmp_path / "admin"
    p.write_text(f"FLEET_ADMIN_SECRET={ADMIN}\n")
    p.chmod(mode)
    return str(p)


def test_the_owner_enrols_into_an_owner_only_file_and_revokes(svc, tmp_path, capsys):
    client, s3 = svc
    out = tmp_path / "tok"
    args = ["--url", "https://walks.example", "--secrets", _admin_file(tmp_path)]
    assert cli.main(args + ["enrol", "r3", "--out", str(out)], post=_cli_post(client)) == 0
    assert out.stat().st_mode & 0o777 == 0o600
    token = hm.read_secret(str(out), "ROVER_TOKEN")
    assert token and token not in capsys.readouterr().out
    assert _presign(client, token).status_code == 200
    # A second enrol into the same file is refused before anything is minted.
    assert cli.main(args + ["enrol", "r3", "--out", str(out)], post=_cli_post(client)) == 1
    assert _presign(client, token).status_code == 200
    assert cli.main(args + ["revoke", "r3"], post=_cli_post(client)) == 0
    assert _presign(client, token).status_code == 401


def test_the_owner_never_loses_a_minted_token(svc, tmp_path, capsys, monkeypatch):
    """Review of 3.380.G: a directory that is not there is refused before
    anything is minted; a write that fails after the mint prints the token."""
    client, s3 = svc
    args = ["--url", "https://walks.example", "--secrets", _admin_file(tmp_path)]
    assert cli.main(args + ["enrol", "r4", "--out", str(tmp_path / "no" / "tok")],
                    post=_cli_post(client)) == 1
    assert "fleet/rovers/r4.json" not in s3.objects
    capsys.readouterr()

    def full(path, token):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(cli, "write_token", full)
    assert cli.main(args + ["enrol", "r4", "--out", str(tmp_path / "tok")], post=_cli_post(client)) == 1
    token = capsys.readouterr().out.strip()
    assert _presign(client, token).status_code == 200


def test_the_owner_command_never_follows_a_redirect(tmp_path):
    """Review: a redirect would carry the admin secret to another host."""
    got = []

    class _Redirect(BaseHTTPRequestHandler):
        def do_POST(self):
            got.append((self.path, self.headers.get("x-fleet-admin-secret")))
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.1:{self.server.server_port}/elsewhere")
            self.send_header("Content-Length", "0")
            self.end_headers()

        do_GET = do_POST                 # urllib turns a 302'd POST into a GET

        def log_message(self, *a):
            pass
    srv = HTTPServer(("127.0.0.1", 0), _Redirect)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with pytest.raises(cli.FleetCommandError, match="HTTP 302"):
            cli.http_post(f"http://127.0.0.1:{srv.server_port}/metrics/fleet/revoke", ADMIN, {"rover": "r1"})
    finally:
        srv.shutdown()
    assert got == [("/metrics/fleet/revoke", ADMIN)]


def test_the_owner_command_refuses_plain_http_and_a_shared_secret_file(svc, tmp_path):
    client, _ = svc
    post = _cli_post(client)
    assert cli.main(["--url", "http://walks.example", "--secrets", _admin_file(tmp_path),
                     "revoke", "r1"], post=post) == 1
    (tmp_path / "b").mkdir()
    assert cli.main(["--url", "https://walks.example", "--secrets", _admin_file(tmp_path / "b", 0o644),
                     "enrol", "r1"], post=post) == 1
    assert cli.check_url("http://127.0.0.1:9/") == "http://127.0.0.1:9"
