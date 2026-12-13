# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.380 criteria 1-4: the board's store-and-forward uploader
(`tools/jetson/backup.py`) against a fake walks route and a fake S3 that,
like S3, stores a PUT only when its body matches the signed checksum and
length."""

import base64
import hashlib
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
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from tests.conftest import REPO_ROOT
from tools.jetson import backup as bk

SECRET = "walks-s3cret-for-the-board-backup"


class FakeCloud:
    """The presign route and the bucket on one local server. `objects` maps
    a key to the SHA-256 (hex) of the bytes S3 accepted."""

    def __init__(self):
        self.objects, self.presigned, self.puts = {}, [], 0
        self.lock = threading.Lock()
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
                if self.headers.get("x-app-secret") != SECRET:
                    return self._answer(401, b'{"detail":"no"}')
                req = json.loads(raw)
                path = req["path"]
                with cloud.lock:
                    cloud.presigned.append(path)  # every request, refused ones too
                if path.startswith("refuse/"):
                    return self._answer(422, b'{"detail":"path has an unsafe segment"}')
                key = f"board-backup/{req['board']}/{path}"
                with cloud.lock:
                    have = cloud.objects.get(key) == req["sha256"]
                if have:
                    return self._answer(200, json.dumps({"have": True, "key": key}).encode())
                b64 = base64.b64encode(bytes.fromhex(req["sha256"])).decode()
                url = f"http://127.0.0.1:{self.server.server_port}/s3/{key}"
                self._answer(200, json.dumps({"url": url, "key": key, "expires_in": 900, "headers": {
                    "x-amz-checksum-sha256": b64, "Content-Length": str(req["size"])}}).encode())

            def do_PUT(self):
                n = int(self.headers.get("content-length") or -1)
                if n < 0 or self.headers.get("transfer-encoding"):
                    return self._answer(411, b"length required", "text/plain")
                h, got = hashlib.sha256(), 0
                while got < n:
                    block = self.rfile.read(min(65536, n - got))
                    if not block:
                        return                     # the client died mid-PUT: nothing stored
                    h.update(block)
                    got += len(block)
                if base64.b64encode(h.digest()).decode() != self.headers.get("x-amz-checksum-sha256"):
                    return self._answer(400, b"BadDigest", "text/plain")
                with cloud.lock:
                    cloud.objects[self.path[len("/s3/"):]] = h.hexdigest()
                    cloud.puts += 1
                self._answer(200, b"", "text/plain")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_port}/metrics/board-backup/presign"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def cloud():
    c = FakeCloud()
    yield c
    c.close()


def _dead_url():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()                                      # nothing listens there now
    return f"http://127.0.0.1:{port}/metrics/board-backup/presign"


def _write(path, data: bytes, age_s: float = 3600.0):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)
    t = time.time() - age_s
    os.utime(path, (t, t))


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _backup(tmp_path, url, roots=None, **kw):
    roots = roots or [bk.Root(f"recordings={tmp_path / 'recordings'}"),
                      bk.Root(f"hw-metrics={tmp_path / 'hw-metrics'}"),
                      bk.Root(f"logs={tmp_path / 'log-archive'}:dotfiles")]
    kw.setdefault("rate_bps", 0)
    return bk.Backup("jetson", roots, str(tmp_path / "state"), url, SECRET, **kw)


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
    b = _backup(tmp_path, _dead_url())
    roots = {"recordings": tmp_path / "recordings", "hw-metrics": tmp_path / "hw-metrics"}
    sizes = [1024] * 120 + [rng.randint(1024, 256 * 1024) for _ in range(70)] + \
            [rng.randint(1, 20) * 1024 * 1024 for _ in range(9)] + [20 * 1024 * 1024]
    for i, size in enumerate(sizes):
        label = "recordings" if i % 3 else "hw-metrics"
        rel = f"d{i % 7}/f{i:03d}.bin"
        data = rng.randbytes(size)
        _write(str(roots[label] / rel), data)
        want[f"board-backup/jetson/{label}/{rel}"] = _sha(data)
        if i % 40 == 0:
            b.run(once=True)                       # offline: every pass fails
            assert b.last_error and "presign" in b.last_error
    assert len(want) == 200
    assert cloud.objects == {}
    assert all(s == bk.PENDING for s, _ in _ledger(tmp_path).values())
    b.presign_url = cloud.url                      # back online
    b.run(once=True)
    assert b.last_error is None
    assert cloud.objects == want                   # every file, byte-identical
    assert cloud.puts == 200                       # each sent once
    assert all(s == bk.SENT for s, _ in _ledger(tmp_path).values())
    status = json.loads((tmp_path / "state" / "status.json").read_text())
    assert status["counts"]["sent"]["files"] == 200 and status["counts"]["pending"]["files"] == 0
    b.run(once=True)                               # nothing new: nothing sent
    assert cloud.puts == 200


def test_a_changed_file_is_sent_again_and_a_wiped_ledger_resends_nothing(tmp_path, cloud):
    p = tmp_path / "recordings" / "inventory" / "a.json"
    _write(str(p), b"one")
    b = _backup(tmp_path, cloud.url)
    b.run(once=True)
    _write(str(p), b"two, longer", age_s=1800)
    b.run(once=True)
    assert cloud.objects["board-backup/jetson/recordings/inventory/a.json"] == _sha(b"two, longer")
    assert cloud.puts == 2
    b.ledger.db.close()
    os.remove(tmp_path / "state" / "ledger.sqlite3")
    _backup(tmp_path, cloud.url).run(once=True)    # a new ledger: S3 already has the bytes
    assert cloud.puts == 2


def test_a_refused_file_is_rejected_and_does_not_block_the_rest(tmp_path, cloud):
    _write(str(tmp_path / "refuse" / "x.bin"), b"no", age_s=7200)
    _write(str(tmp_path / "recordings" / "y.bin"), b"yes")
    b = _backup(tmp_path, cloud.url, roots=[bk.Root(f"refuse={tmp_path / 'refuse'}"),
                                            bk.Root(f"recordings={tmp_path / 'recordings'}")])
    b.run(once=True)
    led = _ledger(tmp_path)
    assert led["refuse/x.bin"][0] == bk.REJECTED
    assert led["recordings/y.bin"][0] == bk.SENT


def test_a_file_deleted_before_it_is_sent_is_gone_not_retried(tmp_path, cloud):
    p = tmp_path / "recordings" / "z.bin"
    _write(str(p), b"z")
    b = _backup(tmp_path, _dead_url())
    b.run(once=True)
    os.remove(p)
    b.presign_url = cloud.url
    b.run(once=True)
    assert _ledger(tmp_path)["recordings/z.bin"][0] == bk.GONE
    assert cloud.presigned == []


def test_s3_refusing_one_file_rejects_it_after_the_cap(tmp_path, cloud):
    _write(str(tmp_path / "recordings" / "bad.bin"), b"bad")
    calls = []

    def put(url, headers, path, rate):
        calls.append(path)
        raise bk.PutRefused("put 403 SignatureDoesNotMatch")
    b = _backup(tmp_path, cloud.url, put=put)
    for _ in range(bk.MAX_TRIES):
        b.run(once=True)
    assert len(calls) == bk.MAX_TRIES
    assert _ledger(tmp_path)["recordings/bad.bin"][0] == bk.REJECTED


def test_without_a_secret_nothing_is_sent_and_files_stay_pending(tmp_path, cloud):
    _write(str(tmp_path / "recordings" / "a.bin"), b"a")
    b = _backup(tmp_path, cloud.url)
    b.secret = None
    b.run(once=True)
    assert b.last_error == "no WALKS_SECRET"
    assert _ledger(tmp_path)["recordings/a.bin"][0] == bk.PENDING


# ---------- criterion 2: crash safety ----------

def test_sigkill_during_puts_never_marks_an_unstored_file_sent(tmp_path, cloud):
    rng = random.Random(80)
    want = {}
    for i in range(10):
        data = rng.randbytes(1024 * 1024)
        _write(str(tmp_path / "recordings" / f"w{i}.bin"), data)
        want[f"board-backup/jetson/recordings/w{i}.bin"] = _sha(data)
    secrets = tmp_path / "secrets"
    secrets.write_text(f"WALKS_SECRET={SECRET}\n")
    os.chmod(secrets, 0o600)
    cmd = [sys.executable, "-m", "tools.jetson.backup", "--board", "jetson",
           "--root", f"recordings={tmp_path / 'recordings'}", "--state", str(tmp_path / "state"),
           "--presign-url", cloud.url, "--secrets", str(secrets), "--settle", "0",
           "--rate-mbps", "16", "--once"]
    kills = 0
    while kills < 20:
        p = subprocess.Popen(cmd, cwd=REPO_ROOT, stderr=subprocess.DEVNULL)
        time.sleep(rng.uniform(0.15, 0.9))
        if p.poll() is not None:
            break                                  # it finished first
        p.send_signal(signal.SIGKILL)
        p.wait()
        kills += 1
        for remote, (state, sha) in _ledger(tmp_path).items():
            if state == bk.SENT:
                assert cloud.objects.get(f"board-backup/jetson/{remote}") == sha, remote
    assert kills >= 5, "the uploader finished before it could be killed enough times"
    subprocess.run(cmd, cwd=REPO_ROOT, check=True, timeout=120, stderr=subprocess.DEVNULL)
    assert cloud.objects == want
    assert all(s == bk.SENT for s, _ in _ledger(tmp_path).values())


# ---------- criterion 3: never sent ----------

def test_secrets_links_dot_dirs_sockets_and_live_logs_are_never_presigned(tmp_path, cloud):
    rec, logs, home = tmp_path / "recordings", tmp_path / "log-archive", tmp_path / "home"
    _write(str(home / ".vision-picar-local-secrets"), b"LOCAL_SECRET=x")
    _write(str(home / ".vision-picar-tunnel.log"), b"live log")         # not a root
    for name in (".vision-picar-serverless-secrets", "secrets.json", "x.pem", "tls.key", ".env",
                 "id_rsa", ".hidden"):
        _write(str(rec / name), b"s")
    _write(str(rec / ".staging-1" / "map.pgm"), b"half a map")
    _write(str(rec / ".w1.deleting.9.9" / "frame.jpg"), b"half deleted")
    _write(str(rec / "my-secrets" / "a.json"), b"s")
    os.symlink(home / ".vision-picar-local-secrets", rec / "link.txt")
    os.symlink(home, rec / "linkdir")
    os.mkfifo(rec / "fifo")
    sock = socket.socket(socket.AF_UNIX)
    sock.bind(str(rec / "s.sock"))
    _write(str(logs / ".vision-picar-tunnel.log-20261212.gz"), b"rotated")
    _write(str(logs / "secret.log-20261212.gz"), b"s")
    _write(str(rec / "walks" / "w1" / "frame_0001.jpg"), b"jpg")
    try:
        # No settle time: every planted thing is old enough to send, so only
        # the skip rules can keep it out (a fresh symlink once hid behind it).
        _backup(tmp_path, cloud.url, settle_s=0).run(once=True)
    finally:
        sock.close()
    assert sorted(cloud.presigned) == ["logs/_vision-picar-tunnel.log-20261212.gz",
                                       "recordings/walks/w1/frame_0001.jpg"]


# ---------- criterion 4: a file still being written ----------

def test_a_file_appended_every_5_s_waits_30_s_after_its_last_write(tmp_path, cloud):
    now = [time.time()]
    p = tmp_path / "recordings" / "growing.jsonl"
    b = _backup(tmp_path, cloud.url, clock=lambda: now[0], settle_s=30.0)
    data = b""
    for i in range(12):                            # a minute of appends, a pass after each
        data += b'{"row": %d}\n' % i
        _write(str(p), data, age_s=0)
        os.utime(p, (now[0], now[0]))
        b.run(once=True)
        assert cloud.presigned == [], i
        now[0] += 5
    for _ in range(5):                             # 25 s quiet: still too soon
        now[0] += 5 if _ else 0
        b.run(once=True)
    assert cloud.presigned == []
    now[0] += 6                                    # 31 s after the last write
    b.run(once=True)
    b.run(once=True)
    assert cloud.presigned == ["recordings/growing.jsonl"]
    assert cloud.objects["board-backup/jetson/recordings/growing.jsonl"] == _sha(data)


def test_throttled_reads_hold_the_rate():
    import io
    slept, t = [], [0.0]
    f = bk.Throttled(io.BytesIO(b"x" * 1_000_000), rate=500_000, clock=lambda: t[0],
                     sleep=lambda s: (slept.append(s), t.__setitem__(0, t[0] + s)))
    while f.read(65536):
        pass
    assert abs(t[0] - 2.0) < 0.01                  # 1 MB at 0.5 MB/s


# ---------- step D: the unit, the installer and log rotation agree ----------

def test_every_service_log_is_rotated_and_the_unit_matches_the_route():
    import re
    from control import backup_routes
    jetson = REPO_ROOT / "tools" / "jetson"
    rotated = set(re.findall(r"^(/home/picar/\S+\.log)$", (jetson / "logrotate" / "picar").read_text(), re.M))
    logs = set()
    for unit in (jetson / "systemd").glob("*.service"):
        logs |= set(re.findall(r"append:(\S+)", unit.read_text()))
    assert logs and logs == rotated                # a new unit's log is a log nobody backs up
    unit = (jetson / "systemd" / "picar-backup.service").read_text()
    metrics = (jetson / "systemd" / "picar-metrics.service").read_text()
    host = re.search(r"--rollup-url (https://[^/]+)/", metrics).group(1)
    assert f"--presign-url {host}/metrics/board-backup/presign" in unit
    from fastapi import FastAPI
    router = backup_routes.register_backup_routes(FastAPI(), None, lambda: None, client=object(), bucket="b")
    assert {r.path for r in router.routes} == {"/metrics/board-backup/presign"}
    for root in ("recordings=", "hw-metrics=", "logs=/home/picar/log-archive:dotfiles", "maps="):
        assert f"--root {root}" in unit
    installer = (jetson / "install_services.sh").read_text()
    assert "picar-backup" in installer and "/etc/logrotate.d/picar" in installer



# ---------- review of B-D (code-review and the Thermos bug pass, 2026-12-13) ----------

def test_a_rejection_is_tried_again_after_requeue_s_and_at_start(tmp_path, cloud):
    now = [time.time()]
    _write(str(tmp_path / "refuse" / "x.bin"), b"no", age_s=7200)
    roots = [bk.Root(f"refuse={tmp_path / 'refuse'}")]
    b = _backup(tmp_path, cloud.url, roots=roots, clock=lambda: now[0])
    b.run(once=True)
    b.run(once=True)
    assert cloud.presigned == ["refuse/x.bin"]     # rejected: not asked again
    now[0] += bk.REQUEUE_S
    b.run(once=True)
    assert cloud.presigned == ["refuse/x.bin"] * 2
    _backup(tmp_path, cloud.url, roots=roots).run(once=True)   # a restart
    assert len(cloud.presigned) == 3


def test_a_gateway_400_is_an_outage_not_a_rejection(tmp_path):
    _write(str(tmp_path / "recordings" / "a.bin"), b"a")

    def presign(url, secret, body):
        raise bk.Transport("presign 400 Bad Request")
    b = _backup(tmp_path, "http://x", presign=presign)
    b.run(once=True)
    assert _ledger(tmp_path)["recordings/a.bin"][0] == bk.PENDING


def test_an_unreadable_file_is_rejected_with_its_reason_not_called_gone(tmp_path, cloud):
    if os.geteuid() == 0:
        pytest.skip("root reads a mode-000 file")
    p = tmp_path / "recordings" / "root-owned.pgm"
    _write(str(p), b"map")
    os.chmod(p, 0)
    try:
        b = _backup(tmp_path, cloud.url)
        b.run(once=True)
        b.run(once=True)
    finally:
        os.chmod(p, 0o644)
    db = sqlite3.connect(tmp_path / "state" / "ledger.sqlite3")
    state, reason, tries = db.execute("SELECT state, reason, tries FROM files").fetchone()
    assert state == bk.REJECTED and reason.startswith("unreadable") and tries == 0


def test_an_unreadable_file_as_root_is_still_rejected(tmp_path, cloud, monkeypatch):
    _write(str(tmp_path / "recordings" / "m.pgm"), b"map")

    def denied(path):
        raise PermissionError(13, "Permission denied", path)
    monkeypatch.setattr(bk, "open_regular", denied)
    _backup(tmp_path, cloud.url).run(once=True)
    assert _ledger(tmp_path)["recordings/m.pgm"][0] == bk.REJECTED
    assert cloud.presigned == []


def test_a_future_mtime_counts_as_settled(tmp_path, cloud):
    _write(str(tmp_path / "recordings" / "f.bin"), b"f", age_s=-86400)    # a day ahead
    _backup(tmp_path, cloud.url).run(once=True)
    assert cloud.presigned == ["recordings/f.bin"]


def test_a_presign_answer_that_is_not_an_object_is_an_outage(tmp_path):
    _write(str(tmp_path / "recordings" / "a.bin"), b"a")
    b = _backup(tmp_path, "http://x", presign=lambda *a: ["not", "a", "dict"])
    b.run(once=True)
    assert b.last_error and "object" in b.last_error
    assert _ledger(tmp_path)["recordings/a.bin"][0] == bk.PENDING


def test_a_truncated_reply_is_an_outage_not_a_crash(tmp_path):
    import http.client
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
        bk.http_presign(f"http://127.0.0.1:{srv.getsockname()[1]}/p", SECRET,
                        {"board": "b", "path": "r/a", "size": 1, "sha256": "0" * 64}, timeout=5)
    srv.close()


def test_a_trailing_newline_is_never_a_name():
    assert bk.remote_name("a.txt\n", False) is None
    with pytest.raises(ValueError):
        bk.Root("logs\n=/tmp")
