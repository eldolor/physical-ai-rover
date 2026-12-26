# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.380 criteria 1-4 and 11, on the fleet layout (3.380.H): the board's
store-and-forward uploader (`tools/jetson/backup.py`) over HTTP against the
real walks app (`control/admin_server.py`: the rover token, the presign and
snapshot routes) on a fake S3 that, like S3, stores a PUT only when its
body matches the signed checksum and length, and only before the URL
expires."""

import base64
import gzip
import hashlib
import itertools
import json
import os
import random
import signal
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from control import backup_routes as br
from control import fleet_routes as fr
from control.walk_store import S3WalkStore
from tests.conftest import REPO_ROOT
from tests.ports import free_port
from tools.jetson import backup as bk

WALKS = "walks-s3cret-for-the-board-backup"
BLOBS = "fleet/jetson/blobs/"
KEEP_BYTES = 4 * 1024 * 1024         # a fake object keeps its bytes up to this size


class _NotFound(Exception):
    response = {"Error": {"Code": "NoSuchKey"}, "ResponseMetadata": {"HTTPStatusCode": 404}}


class _PreconditionFailed(Exception):
    response = {"Error": {"Code": "PreconditionFailed"}, "ResponseMetadata": {"HTTPStatusCode": 412}}


def _etag(o) -> str:
    """S3's ETag of a single-part object; derived for an object a test
    planted in `objects` by hand."""
    return o.get("etag") or '"%s"' % hashlib.md5(o.get("data") or b"").hexdigest()


class FakeS3:
    """The bucket. `objects[key]` is {sha, size, b64, data, etag}; presigned
    URLs point at the FakeCloud server, which stores a PUT the way S3 would.
    A GET answers the object's ETag and a put with `IfMatch` is refused, as
    S3 refuses it, when the key is gone (404) or holds another ETag (412)
    (3.380.M)."""

    def __init__(self):
        self.objects, self.signed, self.puts = {}, {}, Counter()
        self.put_bytes = 0
        self.lock = threading.Lock()
        self.ids = itertools.count()
        self.base = None

    def _store(self, key, data: bytes, if_match=None):
        d = hashlib.sha256(data)
        with self.lock:
            if if_match is not None:
                o = self.objects.get(key)
                if o is None:
                    raise _NotFound(key)
                if _etag(o) != if_match:
                    raise _PreconditionFailed(key)
            self.objects[key] = {"sha": d.hexdigest(), "size": len(data),
                                 "b64": base64.b64encode(d.digest()).decode(),
                                 "data": data if len(data) <= KEEP_BYTES else None,
                                 "etag": '"%s"' % hashlib.md5(data).hexdigest()}

    def head_object(self, Bucket, Key, ChecksumMode=None):
        o = self.objects.get(Key)
        if o is None:
            raise _NotFound(Key)
        return {"ContentLength": o["size"], "ChecksumSHA256": o["b64"]}

    def get_object(self, Bucket, Key):
        o = self.objects.get(Key)
        if o is None:
            raise _NotFound(Key)
        data = o["data"]

        class _Body:
            def read(self, n=-1):
                return data if n is None or n < 0 else data[:n]
        return {"Body": _Body(), "ETag": _etag(o)}

    def put_object(self, Bucket, Key, Body, IfMatch=None, **kw):
        self._store(Key, Body if isinstance(Body, bytes) else Body.encode("utf-8"), if_match=IfMatch)

    def delete_object(self, Bucket, Key):
        self.objects.pop(Key, None)

    def list_objects_v2(self, Bucket, Prefix, MaxKeys=1000, ContinuationToken=None):
        keys = sorted(k for k in list(self.objects) if k.startswith(Prefix))
        start = int(ContinuationToken or 0)
        page = keys[start:start + MaxKeys]
        out = {"Contents": [{"Key": k, "Size": self.objects[k]["size"]} for k in page],
               "IsTruncated": start + MaxKeys < len(keys)}
        if out["IsTruncated"]:
            out["NextContinuationToken"] = str(start + MaxKeys)
        return out

    def generate_presigned_url(self, op, Params, ExpiresIn):
        assert op == "put_object"
        n = next(self.ids)
        with self.lock:
            self.signed[n] = (Params["Key"], Params["ContentLength"], Params["ChecksumSHA256"],
                              time.monotonic() + ExpiresIn)
        return f"{self.base}/s3/{n}"


class FakeCloud:
    """The real walks app behind a local HTTP server, plus the bucket's PUT
    endpoint. `presigns` keeps every presign request body, refused ones too."""

    def __init__(self, monkeypatch):
        monkeypatch.setenv("APP_SHARED_SECRET", WALKS)
        self.s3 = FakeS3()
        monkeypatch.setattr(br, "signing_client", lambda: self.s3)
        from control.admin_server import create_app
        self.store = S3WalkStore("bk", client=self.s3)
        self.app = TestClient(create_app(store=self.store))
        self.token = fr.enrol(fr.registry_for(self.store), "jetson")
        self.presigns, self.snapshots = [], []
        self.app_lock = threading.Lock()
        cloud = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def _answer(self, code, body=b"", ctype="application/json"):
                self.send_response(code)
                self.send_header("content-type", ctype)
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("content-length") or 0))
                with cloud.app_lock:
                    if self.path.endswith("/presign"):
                        try:
                            cloud.presigns.append(json.loads(raw))
                        except ValueError:
                            cloud.presigns.append(raw)
                    r = cloud.app.post(self.path, content=raw, headers={
                        k: v for k, v in self.headers.items()
                        if k.lower() in ("content-type", "x-rover-token", "x-app-secret")})
                    if self.path.endswith("/snapshot"):
                        cloud.snapshots.append((r.status_code, r.json()))
                self._answer(r.status_code, r.content)

            def do_PUT(self):
                n = int(self.headers.get("content-length") or -1)
                if n < 0 or self.headers.get("transfer-encoding"):
                    return self._answer(411, b"length required", "text/plain")
                sig = cloud.s3.signed.get(int(self.path.rsplit("/", 1)[-1]))
                if sig is None or time.monotonic() > sig[3]:
                    self.rfile.read(n)
                    return self._answer(403, b"AccessDenied: Request has expired", "text/plain")
                key, size, b64, _ = sig
                if n != size or self.headers.get("x-amz-checksum-sha256") != b64:
                    self.rfile.read(n)
                    return self._answer(403, b"SignatureDoesNotMatch", "text/plain")
                h, got, chunks = hashlib.sha256(), 0, []
                while got < n:
                    block = self.rfile.read(min(65536, n - got))
                    if not block:
                        return                     # the client died mid-PUT: nothing stored
                    h.update(block)
                    if n <= KEEP_BYTES:
                        chunks.append(block)
                    got += len(block)
                if base64.b64encode(h.digest()).decode() != b64:
                    return self._answer(400, b"BadDigest", "text/plain")
                data = b"".join(chunks) if n <= KEEP_BYTES else None
                with cloud.s3.lock:
                    cloud.s3.objects[key] = {"sha": h.hexdigest(), "size": n, "b64": b64, "data": data}
                    cloud.s3.puts[key] += 1
                    cloud.s3.put_bytes += n
                self._answer(200, b"", "text/plain")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.server.daemon_threads = True
        base = f"http://127.0.0.1:{self.server.server_port}"
        self.s3.base = base
        self.url = f"{base}/metrics/board-backup"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    # ---- reading the bucket back ----

    def blobs(self) -> dict:
        return {k[len(BLOBS):]: o["sha"] for k, o in list(self.s3.objects.items()) if k.startswith(BLOBS)}

    def presigned_shas(self) -> list:
        return [b["sha256"] for body in self.presigns if isinstance(body, dict)
                for b in body.get("blobs", [])]

    def pointers(self) -> dict:
        p = "fleet/jetson/snapshots/"
        return {k[len(p):-len(".json")]: json.loads(o["data"])
                for k, o in list(self.s3.objects.items()) if k.startswith(p)}

    def manifest(self, date=None) -> tuple:
        """(header, {path: [sha, size, mtime_ns, mode]}) of a day's snapshot."""
        ptrs = self.pointers()
        ptr = ptrs[date or max(ptrs)]
        lines = gzip.decompress(self.s3.objects[BLOBS + ptr["manifest_sha256"]]["data"]).splitlines()
        header = json.loads(lines[0])
        return header, {e[0]: e[1:] for e in map(json.loads, lines[1:])}


@pytest.fixture
def cloud(monkeypatch):
    c = FakeCloud(monkeypatch)
    yield c
    c.close()


def _dead_url():
    # 3.426: a port closed after bind 0 could be taken and answer; this one
    # is held in TIME_WAIT, so a connect to it is refused.
    return f"http://127.0.0.1:{free_port()}/metrics/board-backup"


def _write(path, data: bytes, age_s: float = 3600.0):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)
    t = time.time() - age_s
    os.utime(path, (t, t))


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _roots(tmp_path):
    return [bk.Root(f"recordings={tmp_path / 'recordings'}"),
            bk.Root(f"hw-metrics={tmp_path / 'hw-metrics'}"),
            bk.Root(f"logs={tmp_path / 'log-archive'}:dotfiles")]


def _backup(tmp_path, url, token, roots=None, **kw):
    kw.setdefault("rate_bps", 0)
    kw.setdefault("git", lambda wt: "0123456789abcdef0123456789abcdef01234567")
    return bk.Backup("jetson", roots or _roots(tmp_path), str(tmp_path / "state"), url, token, **kw)


def _ledger(tmp_path):
    db = sqlite3.connect(tmp_path / "state" / "ledger.sqlite3")
    try:
        return {r[0]: r[1:] for r in db.execute("SELECT remote, state, sha256 FROM files")}
    finally:
        db.close()


# ---------- criterion 1: offline, then online ----------

def test_files_written_while_offline_all_arrive_once_and_identical(tmp_path, cloud):
    rng = random.Random(3380)
    want = {}
    now = [time.time()]
    b = _backup(tmp_path, _dead_url(), cloud.token, clock=lambda: now[0])
    roots = {"recordings": tmp_path / "recordings", "hw-metrics": tmp_path / "hw-metrics"}
    sizes = [1024] * 120 + [rng.randint(1024, 256 * 1024) for _ in range(70)] + \
            [rng.randint(1, 20) * 1024 * 1024 for _ in range(9)] + [20 * 1024 * 1024]
    for i, size in enumerate(sizes):
        label = "recordings" if i % 3 else "hw-metrics"
        rel = f"d{i % 7}/f{i:03d}.bin"
        data = rng.randbytes(size)
        _write(str(roots[label] / rel), data)
        want[f"{label}/{rel}"] = _sha(data)
        if i % 40 == 0:
            b.run(once=True)                       # offline: every pass fails
            assert b.last_error and "presign" in b.last_error
    assert len(want) == 200 and len(set(want.values())) == 200
    assert cloud.s3.objects.keys() == {k for k in cloud.s3.objects if k.startswith("fleet/")}
    assert cloud.blobs() == {}
    assert all(s == bk.PENDING for s, _ in _ledger(tmp_path).values())
    b.api_url = cloud.url                          # back online
    now[0] += bk.SNAPSHOT_RETRY_S                  # the snapshot's own wait after the outage
    b.run(once=True)
    assert b.last_error is None
    blobs = cloud.blobs()
    assert set(want.values()) <= set(blobs)        # every file stored
    assert all(blobs[s] == s for s in want.values())   # byte-identical: S3's own hash is the key
    assert all(cloud.s3.puts[BLOBS + s] == 1 for s in want.values())   # each sent once
    assert sum(cloud.s3.puts[BLOBS + s] for s in want.values()) == 200
    header, files = cloud.manifest()               # and the day's snapshot names them all
    assert {p: e[0] for p, e in files.items()} == want
    assert header["unsent"] == {"files": 0, "bytes": 0}
    assert all(s == bk.SENT for s, _ in _ledger(tmp_path).values())
    status = json.loads((tmp_path / "state" / "status.json").read_text())
    assert status["counts"]["sent"]["files"] == 200 and status["counts"]["pending"]["files"] == 0
    puts = sum(cloud.s3.puts.values())
    b.run(once=True)                               # nothing new: nothing sent
    assert sum(cloud.s3.puts.values()) == puts


def test_a_changed_file_is_sent_again_and_a_wiped_ledger_resends_nothing(tmp_path, cloud):
    p = tmp_path / "recordings" / "inventory" / "a.json"
    _write(str(p), b"one")
    b = _backup(tmp_path, cloud.url, cloud.token)
    b.run(once=True)
    _write(str(p), b"two, longer", age_s=1800)
    b.run(once=True)
    assert {_sha(b"one"), _sha(b"two, longer")} <= set(cloud.blobs())
    assert _ledger(tmp_path)["recordings/inventory/a.json"] == (bk.SENT, _sha(b"two, longer"))
    b.ledger.db.close()
    os.remove(tmp_path / "state" / "ledger.sqlite3")
    before = dict(cloud.s3.puts)
    _backup(tmp_path, cloud.url, cloud.token).run(once=True)   # a new ledger: S3 has the bytes
    assert all(cloud.s3.puts[BLOBS + s] == before[BLOBS + s] for s in (_sha(b"one"), _sha(b"two, longer")))


def test_a_refused_batch_is_rejected_and_tried_again_after_requeue_s_and_at_start(tmp_path, cloud):
    now = [time.time()]
    _write(str(tmp_path / "recordings" / "x.bin"), b"x")
    calls = []

    def post(url, token, body):
        calls.append(url)
        if url.endswith("/presign") and body["blobs"][0]["size"] == 1:
            raise bk.Refused("422 each sha256 once a call")
        return bk.http_post(url, token, body)
    b = _backup(tmp_path, cloud.url, cloud.token, post=post, clock=lambda: now[0])
    b.run(once=True)
    b.run(once=True)
    assert _ledger(tmp_path)["recordings/x.bin"][0] == bk.REJECTED
    assert sum(u.endswith("/presign") and True for u in calls) == 2   # the file once, the manifest once
    now[0] += bk.REQUEUE_S
    b.run(once=True)
    assert _ledger(tmp_path)["recordings/x.bin"][0] == bk.REJECTED
    assert sum(u.endswith("/presign") for u in calls) == 3
    _backup(tmp_path, cloud.url, cloud.token).run(once=True)   # a restart, the route accepting
    assert _ledger(tmp_path)["recordings/x.bin"][0] == bk.SENT


def test_a_file_deleted_before_it_is_sent_is_gone_not_retried(tmp_path, cloud):
    p = tmp_path / "recordings" / "z.bin"
    _write(str(p), b"z")
    b = _backup(tmp_path, _dead_url(), cloud.token)
    b.run(once=True)
    os.remove(p)
    b.api_url = cloud.url
    b.run(once=True)
    assert _ledger(tmp_path)["recordings/z.bin"][0] == bk.GONE
    assert _sha(b"z") not in cloud.presigned_shas()


def test_s3_refusing_one_file_rejects_it_after_the_cap(tmp_path, cloud):
    _write(str(tmp_path / "recordings" / "bad.bin"), b"bad")
    calls = []

    def put(url, headers, path, rate):
        if path.endswith("bad.bin"):
            calls.append(path)
            raise bk.PutRefused("put 403 SignatureDoesNotMatch")
        return bk.http_put(url, headers, path, rate)
    b = _backup(tmp_path, cloud.url, cloud.token, put=put)
    for _ in range(bk.MAX_TRIES):
        b.run(once=True)
    assert len(calls) == bk.MAX_TRIES
    assert _ledger(tmp_path)["recordings/bad.bin"][0] == bk.REJECTED


def test_without_a_token_nothing_is_sent_and_files_stay_pending(tmp_path, cloud):
    _write(str(tmp_path / "recordings" / "a.bin"), b"a")
    b = _backup(tmp_path, cloud.url, None)
    b.run(once=True)
    assert "no ROVER_TOKEN" in b.last_error
    assert _ledger(tmp_path)["recordings/a.bin"][0] == bk.PENDING
    assert cloud.presigns == []


def test_a_revoked_token_keeps_every_file_pending(tmp_path, cloud):
    _write(str(tmp_path / "recordings" / "a.bin"), b"a")
    fr.revoke(fr.registry_for(cloud.store), "jetson")
    b = _backup(tmp_path, cloud.url, cloud.token)
    b.run(once=True)
    assert "401" in b.last_error
    assert _ledger(tmp_path)["recordings/a.bin"][0] == bk.PENDING


# ---------- criterion 2: crash safety ----------

def _token_file(tmp_path, token):
    p = tmp_path / "rover-token"
    p.write_text(f"ROVER_TOKEN={token}\n")
    os.chmod(p, 0o600)
    return p


def test_sigkill_during_puts_never_marks_an_unstored_file_sent(tmp_path, cloud):
    rng = random.Random(80)
    want = set()
    for i in range(10):
        data = rng.randbytes(1024 * 1024)
        _write(str(tmp_path / "recordings" / f"w{i}.bin"), data)
        want.add(_sha(data))
    cmd = [sys.executable, "-m", "tools.jetson.backup", "--board", "jetson",
           "--root", f"recordings={tmp_path / 'recordings'}", "--state", str(tmp_path / "state"),
           "--api", cloud.url, "--rover-token", str(_token_file(tmp_path, cloud.token)),
           "--settle", "0", "--rate-mbps", "16", "--once"]
    kills = 0
    while kills < 20:
        p = subprocess.Popen(cmd, cwd=REPO_ROOT, stderr=subprocess.DEVNULL)
        time.sleep(rng.uniform(0.15, 0.9))
        if p.poll() is not None:
            break                                  # it finished first
        p.send_signal(signal.SIGKILL)
        p.wait()
        kills += 1
        blobs = cloud.blobs()
        for remote, (state, sha) in _ledger(tmp_path).items():
            if state == bk.SENT:
                assert blobs.get(sha) == sha, remote
    assert kills >= 5, "the uploader finished before it could be killed enough times"
    subprocess.run(cmd, cwd=REPO_ROOT, check=True, timeout=120, stderr=subprocess.DEVNULL)
    assert want <= set(cloud.blobs())
    assert all(s == bk.SENT for s, _ in _ledger(tmp_path).values())
    _, files = cloud.manifest()
    assert {e[0] for e in files.values()} == want


# ---------- criterion 3: never sent ----------

def test_secrets_links_dot_dirs_sockets_and_live_logs_are_never_presigned(tmp_path, cloud):
    rec, logs, home = tmp_path / "recordings", tmp_path / "log-archive", tmp_path / "home"
    planted = []

    def plant(path, data):
        _write(str(path), data)
        planted.append(data)
    plant(home / ".vision-picar-local-secrets", b"LOCAL_SECRET=x")
    plant(home / ".vision-picar-tunnel.log", b"live log")                # not a root
    for name in (".vision-picar-serverless-secrets", "secrets.json", "x.pem", "tls.key", ".env",
                 "id_rsa", ".hidden"):
        plant(rec / name, f"secret in {name}".encode())
    plant(rec / ".staging-1" / "map.pgm", b"half a map")
    plant(rec / ".w1.deleting.9.9" / "frame.jpg", b"half deleted")
    plant(rec / "my-secrets" / "a.json", b"in a secret directory")
    plant(logs / "secret.log-20261212.gz", b"a secret-named log")
    os.symlink(home / ".vision-picar-local-secrets", rec / "link.txt")
    os.symlink(home, rec / "linkdir")
    os.mkfifo(rec / "fifo")
    sock = socket.socket(socket.AF_UNIX)
    sock.bind(str(rec / "s.sock"))
    _write(str(logs / ".vision-picar-tunnel.log-20261212.gz"), b"rotated")
    _write(str(rec / "walks" / "w1" / "frame_0001.jpg"), b"jpg")
    try:
        # No settle time: every planted thing is old enough to send, so only
        # the skip rules can keep it out (a fresh symlink once hid behind it).
        _backup(tmp_path, cloud.url, cloud.token, settle_s=0).run(once=True)
    finally:
        sock.close()
    planted_shas = {_sha(d) for d in planted}
    assert not planted_shas & set(cloud.presigned_shas())   # absent from the presign requests
    assert not planted_shas & set(cloud.blobs())             # and from S3
    _, files = cloud.manifest()
    assert sorted(files) == ["logs/_vision-picar-tunnel.log-20261212.gz",
                             "recordings/walks/w1/frame_0001.jpg"]


def test_the_config_root_takes_only_picar_units_and_never_one_holding_a_secret(tmp_path, cloud):
    etc = tmp_path / "etc-systemd"
    _write(str(etc / "picar-stack.service"), b"[Service]\nExecStart=/bin/true\n")
    _write(str(etc / "picar-backup.service.d" / "frame-log.conf"),
           b"[Service]\nEnvironment=BACKUP_ROOTS=frame-log=/x\n")
    _write(str(etc / "picar-ngrok.service.d" / "auth.conf"), b"[Service]\nEnvironment=NGROK_AUTHTOKEN=abc\n")
    _write(str(etc / "picar-stack.service.d" / "local.conf"), b'[Service]\nEnvironment="LOCAL_SECRET=x"\n')
    _write(str(etc / "picar-stack.service.d" / "pre.conf"),
           b"[Service]\nExecStartPre=/bin/sh -c 'cd /x; export LOCAL_SECRET=abc'\n")
    _write(str(etc / "picar-ngrok.service.d" / "flag.conf"), b"[Service]\nExecStart=/usr/bin/ngrok --authtoken abc\n")
    _write(str(etc / "picar-stack.service.d" / "file.conf"),
           b"[Service]\n# no SECRET= here, a comment\nEnvironmentFile=/home/picar/.vision-picar-rover-token\n")
    _write(str(etc / "sshd.service"), b"[Service]\n")
    _write(str(etc / "multi-user.target.wants" / "picar-stack.service"), b"a copy")
    root = bk.Root(f"config={etc}:only=picar-*,nosecrets")
    b = _backup(tmp_path, cloud.url, cloud.token, roots=[root])
    b.run(once=True)
    _, files = cloud.manifest()
    assert sorted(files) == ["config/picar-backup.service.d/frame-log.conf",
                             "config/picar-stack.service",
                             "config/picar-stack.service.d/file.conf"]
    led = _ledger(tmp_path)
    assert led["config/picar-ngrok.service.d/auth.conf"][0] == bk.REJECTED
    assert led["config/picar-stack.service.d/local.conf"][0] == bk.REJECTED
    assert led["config/picar-stack.service.d/pre.conf"][0] == bk.REJECTED
    assert led["config/picar-ngrok.service.d/flag.conf"][0] == bk.REJECTED
    assert _sha(b"[Service]\nEnvironment=NGROK_AUTHTOKEN=abc\n") not in cloud.presigned_shas()


def test_a_skipped_name_is_never_sent_and_a_sent_one_drops_out(tmp_path, cloud):
    """3.380.E: hw_metrics appends its open day all day, and each 30 s pause
    sent the whole file again (9.2 GB in a day for a 724 MB snapshot). The
    root's `skip=` leaves it out; the closed, gzipped day still goes, and
    `skip=` acts on top-level names only."""
    hw = tmp_path / "hw-metrics"
    _write(str(hw / "hw-20261215.jsonl"), b'{"t": 1}\n' * 100)
    _write(str(hw / "latest.json"), b'{"t": 1}')
    _write(str(hw / "hw-20261214.jsonl.gz"), gzip.compress(b'{"t": 0}\n'))
    _write(str(hw / "rollups" / "day.jsonl"), b"{}")
    b = _backup(tmp_path, cloud.url, cloud.token, roots=[bk.Root(f"hw-metrics={hw}")])
    b.run(once=True)
    _, files = cloud.manifest()
    assert "hw-metrics/hw-20261215.jsonl" in files               # before the option: sent
    b.ledger.db.close()
    b = _backup(tmp_path, cloud.url, cloud.token,
                roots=[bk.Root(f"hw-metrics={hw}:skip=*.jsonl,skip=latest.json")])
    _write(str(hw / "hw-20261215.jsonl"), b'{"t": 2}\n' * 200)  # grown since
    b.run(once=True)
    b.snapshot()
    _, files = cloud.manifest()
    assert sorted(files) == ["hw-metrics/hw-20261214.jsonl.gz", "hw-metrics/rollups/day.jsonl"]
    assert _sha(b'{"t": 2}\n' * 200) not in cloud.presigned_shas()
    assert _ledger(tmp_path)["hw-metrics/hw-20261215.jsonl"][0] == bk.GONE   # the old copy left the ledger's sent set
    for bad in ("skip=", "skip=*", "skip=**"):
        with pytest.raises(ValueError):
            bk.Root(f"hw-metrics={hw}:{bad}")


def test_the_secret_text_rule_sees_a_line_split_across_reads(tmp_path, monkeypatch):
    monkeypatch.setattr(bk, "CHUNK", 16)
    p = tmp_path / "x.conf"
    p.write_bytes(b"[Service]\nEnvironment=SOME_LONG_PREFIX_TOKEN=abc\n")
    with pytest.raises(ValueError):
        bk.sha256_of(str(p), refuse_secrets=True)
    assert bk.sha256_of(str(p)) == _sha(p.read_bytes())


# ---------- criterion 4: a file still being written ----------

def test_a_file_appended_every_5_s_waits_30_s_after_its_last_write(tmp_path, cloud):
    now = [time.time()]
    p = tmp_path / "recordings" / "growing.jsonl"
    b = _backup(tmp_path, cloud.url, cloud.token, clock=lambda: now[0], settle_s=30.0)
    data, versions = b"", []
    for i in range(12):                            # a minute of appends, a pass after each
        data += b'{"row": %d}\n' % i
        versions.append(_sha(data))
        _write(str(p), data, age_s=0)
        os.utime(p, (now[0], now[0]))
        b.run(once=True)
        assert not set(versions) & set(cloud.presigned_shas()), i
        now[0] += 5
    last_write = now[0] - 5
    for _ in range(5):                             # 25 s quiet: still too soon
        now[0] += 5 if _ else 0
        b.run(once=True)
    assert not set(versions) & set(cloud.presigned_shas())
    now[0] += 6                                    # 31 s after the last write
    b.run(once=True)
    b.run(once=True)
    assert [s for s in cloud.presigned_shas() if s in versions] == [versions[-1]]
    assert now[0] - last_write == 31
    assert cloud.s3.puts[BLOBS + versions[-1]] == 1


def test_throttled_reads_hold_the_rate():
    import io
    slept, t = [], [0.0]
    f = bk.Throttled(io.BytesIO(b"x" * 1_000_000), rate=500_000, clock=lambda: t[0],
                     sleep=lambda s: (slept.append(s), t.__setitem__(0, t[0] + s)))
    while f.read(65536):
        pass
    assert abs(t[0] - 2.0) < 0.01                  # 1 MB at 0.5 MB/s


# ---------- criterion 11: batches and dedup ----------

def test_criterion_11_ten_thousand_files_in_batches_once_by_content(tmp_path, cloud):
    rec = tmp_path / "recordings"
    t = time.time() - 3600
    for d in range(50):
        os.makedirs(rec / f"d{d}")
    for i in range(9_998):
        p = rec / f"d{i % 50}" / f"f{i:05d}.txt"
        p.write_bytes(b"file %d\n" % i)
        os.utime(p, (t, t))
    _write(str(rec / "a" / "same.bin"), b"the same bytes")      # two paths, one content
    _write(str(rec / "b" / "copy.bin"), b"the same bytes")
    now = [time.time()]
    b = _backup(tmp_path, cloud.url, cloud.token, roots=[bk.Root(f"recordings={rec}")],
                clock=lambda: now[0])
    b.run(scan_every_s=600, once=True)
    assert b.last_error is None
    first = len(cloud.presigns)
    assert first == 101                            # 9,999 hashes by 100, and the manifest
    assert all(len(body["blobs"]) <= 100 for body in cloud.presigns)
    assert cloud.s3.puts[BLOBS + _sha(b"the same bytes")] == 1   # stored once
    _, files = cloud.manifest()
    assert len(files) == 10_000
    assert files["recordings/a/same.bin"][0] == files["recordings/b/copy.bin"][0]

    now[0] += 86400                                # a day on, nothing changed
    bytes_before, calls_before = cloud.s3.put_bytes, len(cloud.presigns)
    b.run(scan_every_s=600, once=True)
    assert len(cloud.snapshots) == 2 and cloud.snapshots[-1][0] == 200
    assert cloud.s3.put_bytes == bytes_before      # 0 bytes: the same manifest is the same blob
    assert len(cloud.presigns) - calls_before <= 100
    assert len(cloud.presigns) - calls_before == 1

    b.ledger.db.close()                            # a wiped ledger, rebuilt by a scan
    os.remove(tmp_path / "state" / "ledger.sqlite3")
    calls_before = len(cloud.presigns)
    b2 = _backup(tmp_path, cloud.url, cloud.token, roots=[bk.Root(f"recordings={rec}")],
                 clock=lambda: now[0])
    b2.run(scan_every_s=600, once=True)
    assert cloud.s3.put_bytes == bytes_before      # 0 bytes
    assert len(cloud.presigns) - calls_before == 101
    assert all(s == bk.SENT for s, _ in _ledger(tmp_path).values())


# ---------- snapshots (3.380.H) ----------

def test_the_snapshot_is_named_by_the_services_date_not_the_boards(tmp_path, cloud, monkeypatch):
    _write(str(tmp_path / "recordings" / "a.bin"), b"a")
    import calendar
    noon = calendar.timegm((2026, 12, 12, 12, 0, 0))
    monkeypatch.setattr(br, "utc_now", lambda: noon)                  # 2026-12-12 UTC
    board_clock = [1_500_000_000.0]                                   # 2017: no RTC
    b = _backup(tmp_path, cloud.url, cloud.token, clock=lambda: board_clock[0])
    b.run(once=True)
    assert list(cloud.pointers()) == ["2026-12-12"]
    ptr = cloud.pointers()["2026-12-12"]
    assert ptr["files"] == 1 and ptr["git"] == "0123456789abcdef0123456789abcdef01234567"
    assert json.loads((tmp_path / "state" / "status.json").read_text())["snapshot"]["date"] == "2026-12-12"
    b.run(once=True)                               # not due again the same day
    assert len(cloud.snapshots) == 1
    _write(str(tmp_path / "recordings" / "b.bin"), b"b")
    board_clock[0] += 86400
    b.run(once=True)                               # a day by the board, the same day by the service
    assert list(cloud.pointers()) == ["2026-12-12"]
    assert cloud.pointers()["2026-12-12"]["files"] == 2   # that day's, replaced
    board_clock[0] -= 10 * 86400                   # the clock set back: due now, not in ten days
    assert b.snapshot_due()


def test_a_snapshot_is_taken_with_a_backlog_and_counts_it(tmp_path, cloud):
    _write(str(tmp_path / "recordings" / "ok.bin"), b"ok", age_s=7200)
    _write(str(tmp_path / "recordings" / "held.bin"), b"held up")

    def put(url, headers, path, rate):
        if path.endswith("held.bin"):
            raise bk.Transport("put 503")
        return bk.http_put(url, headers, path, rate)
    b = _backup(tmp_path, cloud.url, cloud.token, put=put)
    b.run(once=True)
    header, files = cloud.manifest()
    assert list(files) == ["recordings/ok.bin"]
    assert header["unsent"] == {"files": 1, "bytes": len(b"held up")}


def test_a_deleted_file_drops_out_of_the_next_manifest_and_an_absent_root_does_not(tmp_path, cloud):
    now = [time.time()]
    _write(str(tmp_path / "recordings" / "keep.bin"), b"k")
    _write(str(tmp_path / "recordings" / "del.bin"), b"d")
    _write(str(tmp_path / "hw-metrics" / "row.jsonl"), b"r")
    b = _backup(tmp_path, cloud.url, cloud.token, clock=lambda: now[0])
    b.run(once=True)
    assert sorted(cloud.manifest()[1]) == ["hw-metrics/row.jsonl", "recordings/del.bin",
                                           "recordings/keep.bin"]
    os.remove(tmp_path / "recordings" / "del.bin")
    os.rename(tmp_path / "hw-metrics", tmp_path / "hw-metrics-unmounted")
    now[0] += 86400
    b.run(once=True)
    files = cloud.manifest()[1]
    assert sorted(files) == ["hw-metrics/row.jsonl", "recordings/keep.bin"]
    assert _ledger(tmp_path)["recordings/del.bin"][0] == bk.GONE


def test_the_manifest_carries_each_files_mode_and_mtime(tmp_path, cloud):
    p = tmp_path / "recordings" / "m.bin"
    _write(str(p), b"m")
    os.chmod(p, 0o640)
    _backup(tmp_path, cloud.url, cloud.token).run(once=True)
    sha, size, mtime_ns, mode = cloud.manifest()[1]["recordings/m.bin"]
    assert (sha, size, mtime_ns, mode) == (_sha(b"m"), 1, os.stat(p).st_mtime_ns, 0o640)


def test_a_blob_the_service_lost_is_sent_again_before_the_snapshot_is_kept(tmp_path, cloud):
    """A blob answered `have` (or stored) but freed before a snapshot named
    it: the 409 queues its files again, and the day's snapshot waits until
    they are stored, so it never leaves them out (review of H)."""
    now = [time.time()]
    _write(str(tmp_path / "recordings" / "a.bin"), b"a")
    b = _backup(tmp_path, cloud.url, cloud.token, clock=lambda: now[0])
    b.run(once=True)                               # day 1: a
    _write(str(tmp_path / "recordings" / "c.bin"), b"c")
    _write(str(tmp_path / "recordings" / "d.bin"), b"d")
    b.scan()
    b.drain(60)                                    # c and d stored, no snapshot names them yet
    del cloud.s3.objects[BLOBS + _sha(b"c")]       # freed under the board's feet
    now[0] += 86400
    put = b.put

    def held(url, headers, path, rate):            # the re-send of c held up
        if path.endswith("c.bin"):
            raise bk.Transport("put 503")
        return put(url, headers, path, rate)
    b.put = held
    b.run(once=True)
    assert cloud.snapshots[-1][0] == 409 and cloud.snapshots[-1][1]["missing"] == [_sha(b"c")]
    assert _ledger(tmp_path)["recordings/c.bin"][0] == bk.PENDING
    n = len(cloud.snapshots)
    b.run(once=True)
    assert len(cloud.snapshots) == n               # no snapshot while c waits
    b.put = put
    b.run(once=True)                               # c sent again, then the snapshot at once
    assert cloud.snapshots[-1][0] == 200
    assert cloud.s3.puts[BLOBS + _sha(b"c")] == 2
    assert sorted(cloud.manifest()[1]) == ["recordings/a.bin", "recordings/c.bin", "recordings/d.bin"]


def test_a_refused_snapshot_waits_requeue_s(tmp_path, cloud):
    now = [time.time()]
    _write(str(tmp_path / "recordings" / "a.bin"), b"a")
    calls = []

    def post(url, token, body):
        if url.endswith("/snapshot"):
            calls.append(body)
            raise bk.Refused("422 manifest: a line is not JSON")
        return bk.http_post(url, token, body)
    b = _backup(tmp_path, cloud.url, cloud.token, post=post, clock=lambda: now[0])
    b.run(once=True)
    b.run(once=True)
    assert len(calls) == 1 and "refused" in b.status()["snapshot"]["error"]
    now[0] += bk.REQUEUE_S
    b.run(once=True)
    assert len(calls) == 2


def test_a_file_over_5_gb_is_rejected_with_its_reason(tmp_path, cloud, monkeypatch):
    monkeypatch.setattr(bk, "MAX_SIZE", 3)
    _write(str(tmp_path / "recordings" / "big.bin"), b"four")
    _write(str(tmp_path / "recordings" / "ok.bin"), b"ok")
    _backup(tmp_path, cloud.url, cloud.token).run(once=True)
    db = sqlite3.connect(tmp_path / "state" / "ledger.sqlite3")
    assert db.execute("SELECT state, reason FROM files WHERE remote='recordings/big.bin'").fetchone() == \
        (bk.REJECTED, "over 5 GB, one PUT's limit")
    assert _ledger(tmp_path)["recordings/ok.bin"][0] == bk.SENT


def test_no_put_starts_after_its_url_is_stale(tmp_path, cloud, monkeypatch):
    monkeypatch.setattr(bk, "URL_MARGIN_S", 900.0)       # every URL stale at once...
    monkeypatch.setattr(bk, "MIN_FRESH_S", 0.05)         # ...after 50 ms
    for i in range(3):
        _write(str(tmp_path / "recordings" / f"f{i}.bin"), b"f%d" % i, age_s=3600 - i)

    def put(url, headers, path, rate):
        time.sleep(0.1)
        return bk.http_put(url, headers, path, rate)
    b = _backup(tmp_path, cloud.url, cloud.token, put=put)
    b.scan()
    b.send_batch()
    assert [s for s, _ in _ledger(tmp_path).values()].count(bk.SENT) == 1
    b.run(once=True)
    assert all(s == bk.SENT for s, _ in _ledger(tmp_path).values())
    assert len(cloud.presigns) >= 3


def test_a_hash_survives_an_outage(tmp_path, cloud, monkeypatch):
    _write(str(tmp_path / "recordings" / "a.bin"), b"a")
    b = _backup(tmp_path, _dead_url(), cloud.token)
    b.run(once=True)
    hashed = []
    real = bk.sha256_of
    monkeypatch.setattr(bk, "sha256_of", lambda p, **k: hashed.append(p) or real(p, **k))
    b.api_url = cloud.url
    b.run(once=True)
    assert not any(p.endswith("a.bin") for p in hashed)
    assert _ledger(tmp_path)["recordings/a.bin"][0] == bk.SENT


def test_a_ledger_from_before_h_opens_and_gains_its_mode(tmp_path, cloud):
    os.makedirs(tmp_path / "state")
    db = sqlite3.connect(tmp_path / "state" / "ledger.sqlite3")
    db.execute("""CREATE TABLE files (remote TEXT PRIMARY KEY, local TEXT NOT NULL, size INTEGER NOT NULL,
        mtime_ns INTEGER NOT NULL, sha256 TEXT, state TEXT NOT NULL, reason TEXT,
        tries INTEGER NOT NULL DEFAULT 0, sent_at REAL)""")
    db.commit()
    db.close()
    _write(str(tmp_path / "recordings" / "a.bin"), b"a")
    os.chmod(tmp_path / "recordings" / "a.bin", 0o640)   # set, not the umask (a desktop runs 002); not the 0o644 fallback
    _backup(tmp_path, cloud.url, cloud.token).run(once=True)
    assert cloud.manifest()[1]["recordings/a.bin"][3] == 0o640


# ---------- step D and H: the unit, the installer and log rotation agree ----------

def test_every_service_log_is_rotated_and_the_unit_matches_the_routes():
    import re
    from fastapi import FastAPI
    jetson = REPO_ROOT / "tools" / "jetson"
    rotated = set(re.findall(r"^(/home/picar/\S+\.log)$", (jetson / "logrotate" / "picar").read_text(), re.M))
    logs = set()
    for unit in (jetson / "systemd").glob("*.service"):
        logs |= set(re.findall(r"append:(\S+)", unit.read_text()))
    assert logs and logs == rotated                # a new unit's log is a log nobody backs up
    unit = (jetson / "systemd" / "picar-backup.service").read_text()
    metrics = (jetson / "systemd" / "picar-metrics.service").read_text()
    host = re.search(r"--rollup-url (https://[^/]+)/", metrics).group(1)
    assert f"--api {host}/metrics/board-backup " in unit
    router = br.register_backup_routes(FastAPI(), None, lambda: None, client=object(), bucket="b")
    assert {r.path for r in router.routes} == {"/metrics/board-backup/presign",
                                               "/metrics/board-backup/snapshot"}
    for root in ("recordings=", "hw-metrics=", "logs=/home/picar/log-archive:dotfiles", "maps=",
                 "config=/etc/systemd/system:only=picar-*,nosecrets"):
        assert f"--root {root}" in unit
    assert "--rover-token /home/picar/.vision-picar-rover-token" in unit
    exec_lines = [ln for ln in (unit + metrics).splitlines() if ln.startswith("ExecStart=")]
    assert not any("serverless-secrets" in ln for ln in exec_lines)   # no walks secret read
    assert "/usr/bin/python3 -m tools.jetson.backup " in exec_lines[0]
    installer = (jetson / "install_services.sh").read_text()
    assert "picar-backup" in installer and "/etc/logrotate.d/picar" in installer


SECRET_LINES = {        # line -> refused by the `nosecrets` rule
    "Environment=NGROK_AUTHTOKEN=abc": True,
    'Environment="LOCAL_SECRET=x"': True,
    "Environment=MY_API_KEY = y": True,
    "SECRET=x": True,
    "ExecStartPre=/bin/sh -c 'cd /x; export LOCAL_SECRET=abc'": True,     # review of H: `;` mid-line
    "ExecStartPre=/bin/sh -c 'a # b; TOKEN=abc run'": True,
    "ExecStart=/usr/bin/ngrok start --authtoken abc picar": True,         # a flag, a value
    "ExecStart=/x --api-key=abc": True,
    "Environment=AWS_ACCESS_KEY_ID=x": True,
    "Environment=DB_PASSPHRASE=x": True,
    "Environment=TLS_PRIVATE_KEY=x": True,
    "Environment=X_TOKEN_FILE=/path": True,                               # safe side
    "EnvironmentFile=/home/p/.vision-picar-rover-token": False,
    "# LOCAL_SECRET=x": False,
    "  ; LOCAL_SECRET=x": False,
    "ExecStart=/x --rover-token /home/p/t": False,                        # a flag naming a file
    "ExecStart=/x --rover-token=~/t": True,                               # safe side: an assignment
    "ExecStart=/x --secrets /home/p/s --root c=/e:only=picar-*,nosecrets": False,
    "Environment=ROBOT_FRAME_LOG=/z": False,
    "Environment=TOKENIZERS_PARALLELISM=false": True,                     # safe side, by name
    "Environment=GH_TOKEN2=ghp_abc": True,                                # review of H, round 3
    "Environment=DB_PASSWORD1=pw": True,
    "Environment=SECRETKEY=xyz": True,
    "Environment=SECRET_" + "A" * 70 + "=v": True,
    "ExecStart=/x --rover-token %h/.tok": False,                          # a systemd specifier and a /
    "ExecStart=/x --api-key %2Bab12": True,                               # a % that is no path
    "ExecStart=/x --token %h": True,
    "ExecStart=/x --token %": True,
    "ExecStart=/x --max-tokens 512": True,                                # safe side, by name
}


def test_the_installer_and_the_uploader_agree_on_what_a_secret_looks_like(tmp_path):
    """The installer names the drop-ins the `config` root refuses, by the same rule."""
    installer = (REPO_ROOT / "tools" / "jetson" / "install_services.sh").read_text()
    defs = "\n".join(ln for ln in installer.splitlines()
                     if ln.startswith(("SECRET_NAMES=", "SECRET_FLAGS=", "SECRET_ASSIGN_RE=")))
    shell_re = subprocess.run(["bash", "-c", defs + '\nprintf %s "$SECRET_ASSIGN_RE"'],
                              capture_output=True, text=True, check=True).stdout
    assert shell_re
    for text, refused in SECRET_LINES.items():
        f = tmp_path / "t.conf"
        f.write_text("[Service]\n" + text + "\n")
        shell = subprocess.run(["grep", "-qiE", shell_re, str(f)]).returncode == 0
        py = bool(bk.SECRET_TEXT_RE.search(f.read_bytes()))
        assert (shell, py) == (refused, refused), text
    for unit in (REPO_ROOT / "tools" / "jetson" / "systemd").iterdir():   # the repo's own pass
        assert not bk.SECRET_TEXT_RE.search(unit.read_bytes()), unit.name


# ---------- review of B-D (code-review and the Thermos bug pass, 2026-12-13) ----------

def test_a_gateway_400_is_an_outage_not_a_rejection(tmp_path):
    _write(str(tmp_path / "recordings" / "a.bin"), b"a")

    def post(url, token, body):
        raise bk.Transport("presign 400 Bad Request")
    b = _backup(tmp_path, "http://x", "t", post=post)
    b.run(once=True)
    assert _ledger(tmp_path)["recordings/a.bin"][0] == bk.PENDING


def test_an_unreadable_file_is_rejected_with_its_reason_not_called_gone(tmp_path, cloud):
    if os.geteuid() == 0:
        pytest.skip("root reads a mode-000 file")
    p = tmp_path / "recordings" / "root-owned.pgm"
    _write(str(p), b"map")
    os.chmod(p, 0)
    try:
        b = _backup(tmp_path, cloud.url, cloud.token)
        b.run(once=True)
        b.run(once=True)
    finally:
        os.chmod(p, 0o644)
    db = sqlite3.connect(tmp_path / "state" / "ledger.sqlite3")
    state, reason, tries = db.execute("SELECT state, reason, tries FROM files").fetchone()
    assert state == bk.REJECTED and reason.startswith("unreadable") and tries == 0


def test_an_unreadable_file_as_root_is_still_rejected(tmp_path, cloud, monkeypatch):
    _write(str(tmp_path / "recordings" / "m.pgm"), b"map")

    real = bk.open_regular

    def denied(path, **kw):
        if path.endswith("m.pgm"):
            raise PermissionError(13, "Permission denied", path)
        return real(path)
    monkeypatch.setattr(bk, "open_regular", denied)
    _backup(tmp_path, cloud.url, cloud.token).run(once=True)
    assert _ledger(tmp_path)["recordings/m.pgm"][0] == bk.REJECTED
    assert _sha(b"map") not in cloud.presigned_shas()


def test_a_future_mtime_counts_as_settled(tmp_path, cloud):
    _write(str(tmp_path / "recordings" / "f.bin"), b"f", age_s=-86400)    # a day ahead
    _backup(tmp_path, cloud.url, cloud.token).run(once=True)
    assert _sha(b"f") in cloud.presigned_shas()


@pytest.mark.parametrize("answer", [["not", "a", "dict"], {"blobs": "x"}, {"blobs": []},
                                    {"blobs": [{"sha256": "0" * 64, "have": True}]}])
def test_a_presign_answer_that_does_not_answer_every_blob_is_an_outage(tmp_path, answer):
    _write(str(tmp_path / "recordings" / "a.bin"), b"a")
    b = _backup(tmp_path, "http://x", "t", post=lambda *a: answer)
    b.run(once=True)
    assert b.last_error and "presign" in b.last_error
    assert _ledger(tmp_path)["recordings/a.bin"][0] == bk.PENDING


def test_a_truncated_reply_is_an_outage_not_a_crash(tmp_path):
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)

    def serve():
        c, _ = srv.accept()
        c.recv(65536)
        c.sendall(b"HTTP/1.1 200 OK\r\ncontent-length: 100\r\n\r\n{\"have\"")
        c.close()
    threading.Thread(target=serve, daemon=True).start()
    with pytest.raises(bk.Transport):
        bk.http_post(f"http://127.0.0.1:{srv.getsockname()[1]}/presign", "t",
                     {"blobs": [{"sha256": "0" * 64, "size": 1}]}, timeout=5)
    srv.close()


def test_a_trailing_newline_is_never_a_name():
    assert bk.remote_name("a.txt\n", False) is None
    with pytest.raises(ValueError):
        bk.Root("logs\n=/tmp")
    with pytest.raises(ValueError):
        bk.Root("logs=/tmp:dotfile")               # a typo in an option is refused, not ignored


def test_a_token_file_holding_no_token_sends_nothing(tmp_path):
    p = tmp_path / "t"
    for text in ("ROVER_TOKEN=rvr_short\n", "ROVER_TOKEN=walks-secret-value\n", ""):
        p.write_text(text)
        os.chmod(p, 0o600)
        assert bk.read_token(str(p)) is None, text
    good = "rvr_" + "A" * 43
    p.write_text(f"ROVER_TOKEN={good}\n")
    assert bk.read_token(str(p)) == good
    os.chmod(p, 0o644)
    assert bk.read_token(str(p)) is None           # others can read it


# ---------- review of H (code-review and the Thermos bug pass, 2026-12-13) ----------

def test_a_directory_the_route_would_refuse_never_stops_the_snapshot(tmp_path, cloud):
    _write(str(tmp_path / "recordings" / "run..2" / "x.json"), b"x")
    _write(str(tmp_path / "recordings" / "ok" / "y.json"), b"y")
    _backup(tmp_path, cloud.url, cloud.token).run(once=True)
    assert cloud.snapshots[-1][0] == 200
    assert sorted(cloud.manifest()[1]) == ["recordings/ok/y.json"]
    assert _sha(b"x") not in cloud.presigned_shas()
    for label in ("my-secrets", "a..b"):
        with pytest.raises(ValueError):
            bk.Root(f"{label}=/tmp")


def test_an_unreadable_directory_is_not_taken_for_deleted(tmp_path, cloud, monkeypatch):
    now = [time.time()]
    _write(str(tmp_path / "recordings" / "walks" / "w1" / "f.jpg"), b"f")
    _write(str(tmp_path / "recordings" / "k.bin"), b"k")
    b = _backup(tmp_path, cloud.url, cloud.token, clock=lambda: now[0])
    b.run(once=True)
    real = os.scandir
    walks = str(tmp_path / "recordings" / "walks")

    def scandir(path):
        if str(path) == walks:
            raise PermissionError(13, "Permission denied", path)
        return real(path)
    monkeypatch.setattr(bk.os, "scandir", scandir)
    now[0] += 86400
    b.run(once=True)
    assert _ledger(tmp_path)["recordings/walks/w1/f.jpg"][0] == bk.SENT
    assert sorted(cloud.manifest()[1]) == ["recordings/k.bin", "recordings/walks/w1/f.jpg"]


def test_a_changed_file_stays_in_the_manifest_as_last_stored(tmp_path, cloud):
    now = [time.time()]
    p = tmp_path / "recordings" / "a.json"
    _write(str(p), b"first")
    b = _backup(tmp_path, cloud.url, cloud.token, clock=lambda: now[0])
    b.run(once=True)
    _write(str(p), b"second, not yet stored", age_s=600)

    def held(url, headers, path, rate):
        if path.endswith("a.json"):
            raise bk.Transport("put 503")
        return bk.http_put(url, headers, path, rate)
    b.put = held
    now[0] += 86400
    b.run(once=True)
    header, files = cloud.manifest()
    assert files["recordings/a.json"][:2] == [_sha(b"first"), len(b"first")]
    assert header["unsent"]["files"] == 1
    os.remove(p)                                   # deleted: out of the next manifest
    b.put = bk.http_put
    now[0] += 86400
    b.run(once=True)
    assert cloud.manifest()[1] == {}


def test_a_put_refused_is_charged_only_to_the_copy_sent(tmp_path, cloud):
    _write(str(tmp_path / "recordings" / "a.bin"), b"same", age_s=7200)
    _write(str(tmp_path / "recordings" / "b.bin"), b"same", age_s=3600)

    def put(url, headers, path, rate):
        raise bk.PutRefused("put 400 BadDigest")
    b = _backup(tmp_path, cloud.url, cloud.token, put=put)
    b.run(once=True)
    db = sqlite3.connect(tmp_path / "state" / "ledger.sqlite3")
    tries = dict(db.execute("SELECT remote, tries FROM files"))
    assert tries == {"recordings/a.bin": 1, "recordings/b.bin": 0}


def test_a_409_on_a_presign_is_an_outage_not_a_crash(tmp_path):
    _write(str(tmp_path / "recordings" / "a.bin"), b"a")

    def post(url, token, body):
        raise bk.Missing(["0" * 64])
    b = _backup(tmp_path, "http://x", "t", post=post)
    b.run(once=True)
    assert _ledger(tmp_path)["recordings/a.bin"][0] == bk.PENDING


def test_a_snapshot_outage_waits_snapshot_retry_s_not_every_pass(tmp_path, cloud):
    now = [time.time()]
    _write(str(tmp_path / "recordings" / "a.bin"), b"a")
    calls = []

    def post(url, token, body):
        if url.endswith("/snapshot"):
            calls.append(now[0])
            raise bk.Transport("snapshot timed out")
        return bk.http_post(url, token, body)
    b = _backup(tmp_path, cloud.url, cloud.token, post=post, clock=lambda: now[0])
    b.run(once=True)
    now[0] += 60
    b.run(once=True)
    assert len(calls) == 1 and "timed out" in b.status()["snapshot"]["error"]
    now[0] += bk.SNAPSHOT_RETRY_S
    b.run(once=True)
    assert len(calls) == 2


def test_a_unit_from_before_h_still_runs(tmp_path, cloud):
    _write(str(tmp_path / "recordings" / "a.bin"), b"a")
    tok = _token_file(tmp_path, cloud.token)
    r = subprocess.run([sys.executable, "-m", "tools.jetson.backup", "--board", "jetson",
                        "--root", f"recordings={tmp_path / 'recordings'}", "--state", str(tmp_path / "state"),
                        "--presign-url", cloud.url + "/presign", "--secrets", str(tmp_path / "nothing"),
                        "--rover-token", str(tok), "--once"],
                       cwd=REPO_ROOT, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    assert "re-run install_services.sh" in r.stderr
    assert _ledger(tmp_path)["recordings/a.bin"][0] == bk.SENT


# ---------- review of H's fixes (code-review and the Thermos bug pass, 2026-12-13) ----------

def _held_snapshot(tmp_path, cloud, now):
    """A board whose day-2 snapshot met a 409: c queued again, held up."""
    _write(str(tmp_path / "recordings" / "a.bin"), b"a")
    b = _backup(tmp_path, cloud.url, cloud.token, clock=lambda: now[0])
    b.run(once=True)
    _write(str(tmp_path / "recordings" / "c.bin"), b"c")
    b.scan()
    b.drain(60)
    del cloud.s3.objects[BLOBS + _sha(b"c")]
    now[0] += 86400
    put = b.put

    def held(url, headers, path, rate):
        if path.endswith("c.bin"):
            raise bk.Transport("put 503")
        return put(url, headers, path, rate)
    b.put = held
    b.run(once=True)
    assert cloud.snapshots[-1][0] == 409
    return b, put


def test_an_outage_after_a_409_keeps_waiting_for_the_queued_files(tmp_path, cloud):
    now = [time.time()]
    b, put = _held_snapshot(tmp_path, cloud, now)
    n = len(cloud.snapshots)
    for _ in range(3):                             # 45 min, c still held up
        now[0] += bk.SNAPSHOT_RETRY_S
        b.run(once=True)
    assert len(cloud.snapshots) == n               # never a snapshot without c
    b.put = put
    b.run(once=True)
    assert cloud.snapshots[-1][0] == 200 and "recordings/c.bin" in cloud.manifest()[1]


def test_a_refusal_after_a_409_waits_requeue_s(tmp_path, cloud):
    now = [time.time()]
    b, put = _held_snapshot(tmp_path, cloud, now)
    b.put = put
    calls = []
    real = b.post

    def post(url, token, body):
        if url.endswith("/snapshot"):
            calls.append(now[0])
            raise bk.Refused("422 manifest: a line is not JSON")
        return real(url, token, body)
    b.post = post
    b.run(once=True)                               # c stored, the snapshot refused
    for _ in range(5):
        now[0] += 60
        b.run(once=True)
    assert len(calls) == 1


def test_a_409_naming_only_the_manifest_waits_snapshot_retry_s(tmp_path, cloud):
    now = [time.time()]
    _write(str(tmp_path / "recordings" / "a.bin"), b"a")
    calls = []

    def post(url, token, body):
        if url.endswith("/snapshot"):
            calls.append(now[0])
            raise bk.Missing([body["sha256"]])
        return bk.http_post(url, token, body)
    b = _backup(tmp_path, cloud.url, cloud.token, post=post, clock=lambda: now[0])
    b.run(once=True)
    now[0] += 60
    b.run(once=True)
    assert len(calls) == 1
    now[0] += bk.SNAPSHOT_RETRY_S
    b.run(once=True)
    assert len(calls) == 2


def test_resend_touches_only_files_that_were_sent(tmp_path):
    led = bk.Ledger(str(tmp_path / "l.sqlite3"))
    for r in ("s", "r", "g"):
        led.seen(r, "/x", 1, 1)
        led.mark(r, bk.SENT, sha256="a" * 64)
    led.mark("r", bk.REJECTED, "over 5 GB, one PUT's limit")
    led.mark("g", bk.GONE, "no longer on the board")
    assert led.resend(["a" * 64]) == (3, 1)         # all three out of the manifest, one waited for
    rows = {r[0]: r[1:] for r in led.db.execute("SELECT remote, state, reason, sent_sha FROM files")}
    assert rows == {"s": (bk.PENDING, "the service did not hold its blob", None),
                    "r": (bk.REJECTED, "over 5 GB, one PUT's limit", None),
                    "g": (bk.GONE, "no longer on the board", None)}


def test_the_last_stored_version_keeps_its_own_mode(tmp_path, cloud):
    now = [time.time()]
    p = tmp_path / "recordings" / "run.sh"
    _write(str(p), b"v1")
    os.chmod(p, 0o644)
    b = _backup(tmp_path, cloud.url, cloud.token, clock=lambda: now[0])
    b.run(once=True)
    _write(str(p), b"v2, waiting", age_s=600)
    os.chmod(p, 0o755)

    def held(url, headers, path, rate):
        if path.endswith("run.sh"):
            raise bk.Transport("put 503")
        return bk.http_put(url, headers, path, rate)
    b.put = held
    now[0] += 86400
    b.run(once=True)
    sha, _, _, mode = cloud.manifest()[1]["recordings/run.sh"]
    assert (sha, mode) == (_sha(b"v1"), 0o644)


def test_a_file_that_cannot_be_statted_is_not_taken_for_deleted(tmp_path, cloud, monkeypatch):
    now = [time.time()]
    _write(str(tmp_path / "recordings" / "a.bin"), b"a")
    b = _backup(tmp_path, cloud.url, cloud.token, clock=lambda: now[0])
    b.run(once=True)
    real = os.scandir

    class Entry:
        def __init__(self, e):
            self.e, self.name, self.path = e, e.name, e.path

        def stat(self, follow_symlinks=True):
            raise OSError(5, "Input/output error", self.path)

    def scandir(path):
        entries = list(real(path))
        return [Entry(e) if e.name == "a.bin" else e for e in entries]
    monkeypatch.setattr(bk.os, "scandir", scandir)
    b.scan()
    assert _ledger(tmp_path)["recordings/a.bin"][0] == bk.SENT


def test_a_long_line_in_a_nosecrets_root_is_refused_quickly(tmp_path):
    p = tmp_path / "x.conf"
    p.write_bytes(b"--TOKEN" * 100_000)
    t = time.monotonic()
    with pytest.raises(ValueError, match="over 4096"):
        bk.sha256_of(str(p), refuse_secrets=True)
    assert time.monotonic() - t < 2
    for line in (b"--TOKEN" * 585, b"TOKEN" * 819, b"SECRET_" * 585):
        t = time.monotonic()
        bk.SECRET_TEXT_RE.search(line)
        assert time.monotonic() - t < 0.5, line[:20]


def test_a_ledger_part_way_migrated_is_finished(tmp_path, cloud):
    os.makedirs(tmp_path / "state")
    db = sqlite3.connect(tmp_path / "state" / "ledger.sqlite3")
    db.execute("""CREATE TABLE files (remote TEXT PRIMARY KEY, local TEXT NOT NULL, size INTEGER NOT NULL,
        mtime_ns INTEGER NOT NULL, sha256 TEXT, state TEXT NOT NULL, reason TEXT,
        tries INTEGER NOT NULL DEFAULT 0, sent_at REAL, mode INTEGER, sent_sha TEXT)""")
    db.commit()
    db.close()
    _write(str(tmp_path / "recordings" / "a.bin"), b"a")
    _backup(tmp_path, cloud.url, cloud.token).run(once=True)
    assert "recordings/a.bin" in cloud.manifest()[1]


# ---------- review of H, round 3 (2026-12-13) ----------

def test_a_409_on_a_version_waiting_behind_a_change_holds_the_snapshot(tmp_path, cloud):
    now = [time.time()]
    p = tmp_path / "recordings" / "run.sh"
    _write(str(p), b"v1")
    b = _backup(tmp_path, cloud.url, cloud.token, clock=lambda: now[0])
    b.run(once=True)
    _write(str(p), b"v2, held up", age_s=600)
    del cloud.s3.objects[BLOBS + _sha(b"v1")]
    now[0] += bk.SNAPSHOT_RETRY_S                  # past the trust: the next listing finds it
    calls = []

    def held(url, headers, path, rate):
        if path.endswith("run.sh"):
            raise bk.Transport("put 503")
        return bk.http_put(url, headers, path, rate)
    b.put = held
    real = b.post

    def post(url, token, body):
        if url.endswith("/snapshot"):
            calls.append(now[0])
            if len(calls) == 1:
                raise bk.Missing([_sha(b"v1")])
        return real(url, token, body)
    b.post = post
    now[0] += 86400
    b.run(once=True)
    assert len(calls) == 1
    for _ in range(3):
        now[0] += bk.SNAPSHOT_RETRY_S
        b.run(once=True)
    assert len(calls) == 1                         # held while v2 waits, never a manifest without run.sh


def test_a_ledger_cut_short_mid_migration_names_its_sent_files(tmp_path, cloud):
    os.makedirs(tmp_path / "state")
    _write(str(tmp_path / "recordings" / "a.bin"), b"a")
    st = os.stat(tmp_path / "recordings" / "a.bin")
    db = sqlite3.connect(tmp_path / "state" / "ledger.sqlite3")
    db.execute("""CREATE TABLE files (remote TEXT PRIMARY KEY, local TEXT NOT NULL, size INTEGER NOT NULL,
        mtime_ns INTEGER NOT NULL, sha256 TEXT, state TEXT NOT NULL, reason TEXT,
        tries INTEGER NOT NULL DEFAULT 0, sent_at REAL, mode INTEGER, sent_sha TEXT)""")
    db.execute("INSERT INTO files VALUES (?,?,?,?,?,?,NULL,0,0,?,NULL)",
               ("recordings/a.bin", str(tmp_path / "recordings" / "a.bin"), 1, st.st_mtime_ns,
                _sha(b"a"), bk.SENT, stat_mode(st)))
    db.commit()
    db.close()
    cloud.s3._store(BLOBS + _sha(b"a"), b"a")
    _backup(tmp_path, cloud.url, cloud.token).run(once=True)
    assert cloud.manifest()[1]["recordings/a.bin"][0] == _sha(b"a")


def stat_mode(st):
    import stat as _stat
    return _stat.S_IMODE(st.st_mode)


def test_a_dot_file_that_cannot_be_statted_is_not_taken_for_deleted(tmp_path, cloud, monkeypatch):
    _write(str(tmp_path / "log-archive" / ".hist.gz"), b"h")
    b = _backup(tmp_path, cloud.url, cloud.token)
    b.run(once=True)
    real = os.scandir

    class Entry:
        def __init__(self, e):
            self.e, self.name, self.path = e, e.name, e.path

        def stat(self, follow_symlinks=True):
            raise OSError(5, "Input/output error", self.path)
    monkeypatch.setattr(bk.os, "scandir",
                        lambda path: [Entry(e) if e.name == ".hist.gz" else e for e in real(path)])
    b.scan()
    assert _ledger(tmp_path)["logs/_hist.gz"][0] == bk.SENT


def test_a_409_on_a_rejected_files_blob_does_not_hold_the_snapshot(tmp_path, cloud):
    """Review of H, round 4: only files that will be sent again hold it."""
    now = [time.time()]
    _write(str(tmp_path / "recordings" / "big.bin"), b"v1")
    _write(str(tmp_path / "recordings" / "backlog.bin"), b"held up")
    b = _backup(tmp_path, cloud.url, cloud.token, clock=lambda: now[0],
                put=lambda u, h, p, r: (bk.http_put(u, h, p, r) if not p.endswith("backlog.bin")
                                        else (_ for _ in ()).throw(bk.Transport("put 503"))))
    b.run(once=True)
    calls = []
    real = b.post

    def post(url, token, body):
        if url.endswith("/snapshot"):
            calls.append(now[0])
            if len(calls) == 1:
                raise bk.Missing([_sha(b"v1")])
        return real(url, token, body)
    b.post = post
    now[0] += 86400
    b.requeued_at = now[0]                         # no 6-hourly requeue in this window
    b.ledger.mark("recordings/big.bin", bk.REJECTED, "over 5 GB, one PUT's limit")
    b.run(once=True)
    now[0] += bk.SNAPSHOT_RETRY_S
    b.run(once=True)
    assert len(calls) == 2                         # 15 min, not held behind the backlog


def test_an_open_on_a_migrated_ledger_waits_on_no_write_lock(tmp_path):
    bk.Ledger(str(tmp_path / "l.sqlite3")).db.close()
    holder = sqlite3.connect(tmp_path / "l.sqlite3")
    holder.execute("BEGIN IMMEDIATE")              # another process mid-write
    try:
        t = time.monotonic()
        bk.Ledger(str(tmp_path / "l.sqlite3"))
        assert time.monotonic() - t < 1.0          # sqlite would wait 5 s on the lock
    finally:
        holder.rollback()


def test_a_row_no_backfill_can_fill_never_keeps_the_lock_due(tmp_path):
    """Review of H, round 5: an old row with no mode whose file changed since."""
    led = bk.Ledger(str(tmp_path / "l.sqlite3"))
    led.db.execute("INSERT INTO files (remote, local, size, mtime_ns, sha256, state, sent_sha, mode) "
                   "VALUES ('a', '/x', 1, 1, ?, ?, ?, NULL)", ("b" * 64, bk.PENDING, "a" * 64))
    led.db.commit()
    led.db.close()
    led = bk.Ledger(str(tmp_path / "l.sqlite3"))
    assert led._migration_due() is False


def test_resend_counts_a_changed_file_as_out_of_the_manifest(tmp_path):
    led = bk.Ledger(str(tmp_path / "l.sqlite3"))
    led.seen("p", "/x", 1, 1)
    led.mark("p", bk.SENT, sha256="a" * 64)
    led.seen("p", "/x", 2, 2)                      # changed, waiting
    assert led.resend(["a" * 64]) == (1, 1)


def test_a_409_with_nothing_to_wait_for_ends_an_older_hold(tmp_path, cloud):
    _write(str(tmp_path / "recordings" / "a.bin"), b"a")
    b = _backup(tmp_path, cloud.url, cloud.token)
    b.ledger.set_meta("snapshot_wait_drain", b.clock() + bk.REQUEUE_S)
    real = b.post

    def post(url, token, body):
        if url.endswith("/snapshot"):
            raise bk.Missing([body["sha256"]])
        return real(url, token, body)
    b.post = post
    b.run(once=True)
    assert b.ledger.meta("snapshot_wait_drain") is None and b.ledger.meta("snapshot_retry_at")
