# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.380.I, criteria 8, 9, 10's restore and 13: `tools/jetson/restore.py`
against the real walks app (`control/admin_server.py`: the rover token, the
admin secret, the restore routes in `control/fleet_routes.py`) on H's fake
S3 (tests/test_board_backup_3380.py), here also serving presigned GETs, with
the real uploader (`tools/jetson/backup.py`) making the snapshots. The bars
are in docs/plans/ros-alignment/3.380-board-backup.md (step I's bars)."""

import calendar
import hashlib
import json
import os
import random
import shutil
import signal
import socket
import sqlite3
import stat
import subprocess
import sys
import threading
import time
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from control import backup_routes as br
from control import fleet_routes as fr
from tests import test_board_backup_3380 as tbb
from tests.conftest import REPO_ROOT
from tools.jetson import backup as bk
from tools.jetson import restore as rs

ADMIN = "admin-secret-for-the-restore-3380"
GIT = "0123456789abcdef0123456789abcdef01234567"
DAY = 86400.0
D0 = calendar.timegm((2027, 1, 4, 12, 0, 0))       # the service's clock, noon UTC
MB = 1024 * 1024


class RestoreCloud(tbb.FakeCloud):
    """H's fake cloud, keeping every object's bytes, plus a second server
    for the restore: the walks app's GET and POST routes (any credential
    header) and the bucket's presigned GETs. `corrupt[sha]` serves a blob
    with one byte flipped ("flip") or cut short ("cut")."""

    def __init__(self, monkeypatch):
        monkeypatch.setattr(tbb, "KEEP_BYTES", 1 << 31)
        monkeypatch.setenv(fr.ADMIN_ENV, ADMIN)
        super().__init__(monkeypatch)
        self.signed_get, self.gets, self.corrupt = {}, Counter(), {}
        self.get_bps = 0                           # 0: as fast as the socket goes
        self.calls = []                            # (method, path, status)
        orig = self.s3.generate_presigned_url
        cloud = self

        def gen(op, Params, ExpiresIn):
            if op != "get_object":
                return orig(op, Params, ExpiresIn)
            n = next(cloud.s3.ids)
            with cloud.s3.lock:
                cloud.signed_get[n] = (Params["Key"], time.monotonic() + ExpiresIn)
            return f"{cloud.rbase}/s3get/{n}"

        self.s3.generate_presigned_url = gen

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

            def _app(self, method, raw=None):
                headers = {k: v for k, v in self.headers.items()
                           if k.lower() in ("content-type", "x-rover-token", "x-fleet-admin-secret")}
                with cloud.app_lock:
                    r = (cloud.app.get(self.path, headers=headers) if method == "GET"
                         else cloud.app.post(self.path, content=raw, headers=headers))
                    cloud.calls.append((method, self.path, r.status_code))
                self._answer(r.status_code, r.content)

            def do_POST(self):
                self._app("POST", self.rfile.read(int(self.headers.get("content-length") or 0)))

            def do_GET(self):
                if not self.path.startswith("/s3get/"):
                    return self._app("GET")
                sig = cloud.signed_get.get(int(self.path.rsplit("/", 1)[-1]))
                if sig is None or time.monotonic() > sig[1]:
                    return self._answer(403, b"AccessDenied", "text/plain")
                o = cloud.s3.objects.get(sig[0])
                if o is None:
                    return self._answer(404, b"NoSuchKey", "text/plain")
                data = o["data"]
                cloud.gets[sig[0]] += 1
                how = cloud.corrupt.get(o["sha"])
                if how == "flip" and data:
                    data = bytes([data[0] ^ 1]) + data[1:]
                self.send_response(200)
                self.send_header("content-type", "application/octet-stream")
                self.send_header("content-length", str(len(o["data"]) + (1 << 30 if how == "endless" else 0)))
                self.end_headers()
                if how == "cut":
                    self.wfile.write(data[:len(data) // 2])
                    self.close_connection = True
                    return
                if how == "endless":                       # the length a hostile server would claim
                    self.close_connection = True
                    block, cloud.endless_sent = b"\0" * 65536, 0
                    try:
                        while cloud.endless_sent < (1 << 30):
                            self.wfile.write(block)
                            cloud.endless_sent += len(block)
                    except OSError:
                        pass
                    return
                for i in range(0, len(data), 256 * 1024):
                    self.wfile.write(data[i:i + 256 * 1024])
                    if cloud.get_bps:
                        time.sleep(256 * 1024 / cloud.get_bps)

        class Quiet(ThreadingHTTPServer):
            def handle_error(self, request, client_address):
                pass                               # a client killed mid-GET (bar 6)

        self.rserver = Quiet(("127.0.0.1", 0), H)
        self.rserver.daemon_threads = True
        self.rbase = f"http://127.0.0.1:{self.rserver.server_port}"
        self.api = f"{self.rbase}/metrics/board-backup"
        threading.Thread(target=self.rserver.serve_forever, daemon=True).start()

    def close(self):
        super().close()
        self.rserver.shutdown()
        self.rserver.server_close()

    def pointers_of(self, rover) -> dict:
        p = f"fleet/{rover}/snapshots/"
        return {k[len(p):-5]: json.loads(o["data"]) for k, o in list(self.s3.objects.items())
                if k.startswith(p)}


@pytest.fixture
def cloud(monkeypatch):
    c = RestoreCloud(monkeypatch)
    yield c
    c.close()


# ---------- a simulated board ----------

SPECS = ("recordings={b}/recordings", "hw-metrics={b}/hw-metrics", "logs={b}/log-archive:dotfiles",
         "maps={b}/maps", "config={b}/systemd:only=picar-*,nosecrets", "frame-log={b}/frames",
         "evaluations={b}/evaluations")
MODES = (0o600, 0o640, 0o644, 0o755)


def specs(base):
    return [s.format(b=base) for s in SPECS]


def roots(base):
    return [bk.Root(s) for s in specs(base)]


def put(path, data: bytes, mtime_ns: int, mode: int = 0o644):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)
    os.chmod(path, mode)
    os.utime(path, ns=(mtime_ns, mtime_ns))


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def make_tree(base, n=2000, large=10, seed=8, now=None):
    """`n` files over the seven roots: `large` of 1-20 MB (one exactly 20 MB),
    the rest 1-64 KB; nested up to 5 deep; four modes; mtimes over 400 days;
    the config root as short text lines; dot-files in the logs root. Plus
    things the uploader skips (answered as `planted`)."""
    rng = random.Random(seed)
    now = now or time.time()
    dirs = {"recordings": "recordings", "hw-metrics": "hw-metrics", "logs": "log-archive",
            "maps": "maps", "frame-log": "frames", "evaluations": "evaluations"}
    files = []
    for i in range(n):
        mt = int((now - rng.uniform(3600, 400 * DAY)) * 1e9)
        mode = rng.choice(MODES)
        if i < 20:                                             # the config root: picar-* text
            unit = f"picar-u{i}.service"
            rel = (f"systemd/{unit}" if i % 2 else f"systemd/{unit}.d/part{i}.conf")
            data = ("[Service]\n" + "".join(f"Environment=PICAR_N{j}={rng.randrange(10**6)}\n"
                                            for j in range(rng.randrange(1, 40)))).encode()
            files.append((rel, data, mt, 0o644))
            continue
        if i < 20 + large:
            size = 20 * MB if i == 20 else rng.randrange(MB, 20 * MB)
        else:
            size = rng.randrange(1024, 64 * 1024 + 1)
        label = rng.choice(list(dirs))
        depth = rng.randrange(0, 5)
        sub = "/".join(f"d{rng.randrange(6)}" for _ in range(depth))
        name = f"f{i}.bin"
        if label == "logs" and rng.random() < 0.6:
            name = f".vision-picar-s{i % 5}.log-202612{i % 28 + 1:02d}-{i}.gz"   # logrotate's names
        rel = "/".join(x for x in (dirs[label], sub, name) if x)
        files.append((rel, rng.randbytes(size), mt, mode))
    for rel, data, mt, mode in files:
        put(os.path.join(base, rel), data, mt, mode)
    planted = ["recordings/my-secret.txt", "recordings/.hidden/f.bin", "hw-metrics/id_rsa",
               "log-archive/.env", "systemd/other.service", "recordings/link", "recordings/fifo"]
    old = int((now - DAY) * 1e9)
    for rel in planted[:5]:
        put(os.path.join(base, rel), b"never sent " + rel.encode(), old)
    os.symlink(os.path.join(base, "recordings", "d0"), os.path.join(base, "recordings", "link"))
    os.mkfifo(os.path.join(base, "recordings", "fifo"))
    return {rel: (sha(data), len(data), mt, mode) for rel, data, mt, mode in files}, planted


def state_of(base, skip=()) -> dict:
    """relative path -> (sha, size, mtime_ns, mode) of every regular file
    under the seven roots' directories; links and FIFOs as their kind."""
    out = {}
    for top in ("recordings", "hw-metrics", "log-archive", "maps", "systemd", "frames", "evaluations"):
        for dp, dns, fns in os.walk(os.path.join(base, top)):
            for name in fns + [d for d in dns if os.path.islink(os.path.join(dp, d))]:
                p = os.path.join(dp, name)
                rel = os.path.relpath(p, base)
                if any(rel == s or rel.startswith(s + "/") for s in skip):
                    continue
                st = os.lstat(p)
                if stat.S_ISREG(st.st_mode):
                    with open(p, "rb") as f:
                        out[rel] = (sha(f.read()), st.st_size, st.st_mtime_ns, stat.S_IMODE(st.st_mode))
                else:
                    out[rel] = ("link" if stat.S_ISLNK(st.st_mode) else "other",)
    return out


def tree_files(top) -> dict:
    """relative path -> sha of every regular file under `top`."""
    out = {}
    for dp, _, fns in os.walk(top):
        for n in fns:
            p = os.path.join(dp, n)
            if os.path.isfile(p) and not os.path.islink(p):
                with open(p, "rb") as f:
                    out[os.path.relpath(p, top)] = sha(f.read())
    return out


def backup(base, cloud, rover="jetson", token=None, clock=time.time, rs_=None):
    b = bk.Backup(rover, rs_ or roots(base), os.path.join(base, "state"), cloud.url, token or cloud.token,
                  rate_bps=0, git=lambda wt: GIT, clock=clock)
    b.run(once=True)
    return b


def wipe(base):
    for top in ("recordings", "hw-metrics", "log-archive", "maps", "systemd", "frames", "evaluations"):
        shutil.rmtree(os.path.join(base, top), ignore_errors=True)


EXTRAS = {"recordings/extra/x1.bin": b"local extra 1", "hw-metrics/hw-extra.jsonl": b"local extra 2",
          "log-archive/.vision-picar-extra.log-1.gz": b"local extra 3", "maps/m/extra.db": b"local extra 4",
          "systemd/picar-extra.conf": b"[Service]\nX=1\n"}


def write_extras(base):
    t = int((time.time() - 7200) * 1e9)
    for rel, data in EXTRAS.items():
        put(os.path.join(base, rel), data, t)


def token_file(where, token, name="token"):
    p = os.path.join(str(where), name)
    with open(p, "w") as f:
        f.write(f"ROVER_TOKEN={token}\n")
    os.chmod(p, 0o600)
    return p


def restore_cli(base, cloud, *extra, token=None, tmp=None):
    args = ["--api", cloud.api, "--state", os.path.join(base, "state"), "--no-service-check",
            "--unit", os.path.join(base, "no-such.service"), "--workers", "4"]
    for s in specs(base):
        args += ["--root", s]
    if token is not False:
        args += ["--rover-token", token_file(tmp or base, token or cloud.token, "restore-token")]
    return rs.main(args + list(extra))


def ledger_rows(base) -> list:
    db = sqlite3.connect(os.path.join(base, "state", "ledger.sqlite3"))
    try:
        return db.execute("SELECT * FROM files ORDER BY remote").fetchall() + \
            db.execute("SELECT * FROM meta ORDER BY key").fetchall()
    finally:
        db.close()


def aside_files(base) -> dict:
    state = os.path.join(base, "state")
    out = {}
    for n in os.listdir(state) if os.path.isdir(state) else []:
        if n.startswith(rs.ASIDE_PREFIX):
            for rel, h in tree_files(os.path.join(state, n)).items():
                if not rel.startswith("board-backup/"):          # the old ledger, moved aside
                    out[rel] = h
    return out


# ---------- bars 1 and 2: the round trip, and the rebuilt ledger ----------

def test_bar_1_and_2_a_2000_file_board_wiped_and_restored_is_identical_and_sends_nothing(
        tmp_path, cloud, capsys):
    base = str(tmp_path / "board")
    original, planted = make_tree(base)
    sizes = sorted(v[1] for v in original.values())
    assert len(original) == 2000 and sizes[-1] == 20 * MB and sizes[0] >= 1 and sum(
        1 for s in sizes if s >= MB) == 10
    backup(base, cloud)
    ptr = cloud.pointers_of("jetson")
    assert len(ptr) == 1 and next(iter(ptr.values()))["files"] == 2000
    # Nothing planted reached S3.
    stored = {o["sha"] for o in cloud.s3.objects.values()}
    for rel in planted[:5]:
        assert sha(b"never sent " + rel.encode()) not in stored
    wipe(base)
    for n in os.listdir(os.path.join(base, "state")):        # the board's ledger went with it
        if n.startswith("ledger.sqlite3"):
            os.remove(os.path.join(base, "state", n))
    write_extras(base)
    assert restore_cli(base, cloud) == rs.OK
    after = state_of(base)
    # Every snapshot path: bytes, size, mtime_ns, mode. Nothing else under any root.
    assert after == original
    # The extras: moved aside, byte-identical, none deleted.
    aside = aside_files(base)
    for rel, data in EXTRAS.items():
        label = {"recordings": "recordings", "hw-metrics": "hw-metrics", "log-archive": "logs",
                 "maps": "maps", "systemd": "config"}[rel.split("/")[0]]
        assert aside[label + "/" + rel.split("/", 1)[1]] == sha(data)
    # The logs root's dot-files came back as dot-files.
    dots = [r for r in original if r.startswith("log-archive/") and os.path.basename(r).startswith(".")]
    assert len(dots) > 50 and all(r in after for r in dots)
    out = capsys.readouterr().out
    with capsys.disabled():
        print(f"bar 1: {len(original)} files, {sum(v[1] for v in original.values())} bytes, "
              f"{len(dots)} dot-files, {len(EXTRAS)} extras aside")
    assert "1990 written" not in out and "2000 written" in out

    # Bar 2: the next pass presigns no restored file's PUT and sends no blob byte.
    presigns_before, put_bytes_before = len(cloud.presigns), cloud.s3.put_bytes
    puts_before = sum(cloud.s3.puts.values())
    old_manifest = next(iter(cloud.pointers_of("jetson").values()))["manifest_sha256"]
    b = backup(base, cloud)
    asked = {x["sha256"] for body in cloud.presigns[presigns_before:] for x in body.get("blobs", [])}
    file_shas = {v[0] for v in original.values()}
    assert not (asked & file_shas)
    assert sum(cloud.s3.puts.values()) == puts_before and cloud.s3.put_bytes == put_bytes_before
    hdr, man = cloud.manifest()
    assert cloud.pointers_of("jetson")[max(cloud.pointers_of("jetson"))]["manifest_sha256"] == old_manifest
    assert len(man) == 2000
    assert b.ledger.pending_count() == 0


# ---------- bar 3: --to ----------

def test_bar_3_to_an_empty_directory_matches_and_touches_no_root(tmp_path, cloud):
    base = str(tmp_path / "board")
    original, _ = make_tree(base, n=300, large=2, seed=3)
    backup(base, cloud).ledger.db.close()
    before = state_of(base)
    ledger_before = ledger_rows(base)
    to = str(tmp_path / "check")
    assert restore_cli(base, cloud, "--to", to) == rs.OK
    got = tree_files(to)
    label_dir = {"recordings": "recordings", "hw-metrics": "hw-metrics", "logs": "log-archive",
                 "maps": "maps", "config": "systemd", "frame-log": "frames", "evaluations": "evaluations"}
    want = {}
    for rel, v in original.items():
        top, rest = rel.split("/", 1)
        label = next(k for k, d in label_dir.items() if d == top)
        want[f"{label}/{rest}"] = v[0]
    assert got == want
    for rel, v in original.items():                    # mtimes and modes too
        top, rest = rel.split("/", 1)
        label = next(k for k, d in label_dir.items() if d == top)
        st = os.lstat(os.path.join(to, label, rest))
        assert (st.st_mtime_ns, stat.S_IMODE(st.st_mode)) == (v[2], v[3])
    assert state_of(base) == before
    assert ledger_rows(base) == ledger_before
    assert not aside_files(base)
    # A directory holding anything else is refused, and nothing is written there.
    other = tmp_path / "other"
    other.mkdir()
    (other / "mine.txt").write_bytes(b"x")
    assert restore_cli(base, cloud, "--to", str(other)) == rs.FAILED
    assert sorted(os.listdir(other)) == ["mine.txt"]


# ---------- bar 4: point in time ----------

class Board:
    """A board and a service whose clocks move a day at a time."""

    def __init__(self, monkeypatch, tmp_path, cloud, free=False):
        self.svc, self.board = [D0], [time.time()]
        monkeypatch.setattr(br, "utc_now", lambda: self.svc[0])
        self.base, self.cloud = str(tmp_path / "board"), cloud
        self.specs = [f"recordings={self.base}/recordings" + (":free" if free else ""),
                      f"maps={self.base}/maps"]
        self.day = 0

    def roots(self):
        return [bk.Root(s) for s in self.specs]

    def write(self, rel, data, mode=0o644):
        put(os.path.join(self.base, rel), data, int((self.board[0] - 3600) * 1e9), mode)

    def run(self):
        b = bk.Backup("jetson", self.roots(), os.path.join(self.base, "state"), self.cloud.url,
                      self.cloud.token, rate_bps=0, git=lambda wt: GIT, clock=lambda: self.board[0])
        b.run(once=True)
        b.ledger.db.close()

    def step(self, days=1):
        self.day += days
        self.svc[0] += DAY * days
        self.board[0] += DAY * days

    def date(self, day=None):
        return time.strftime("%Y-%m-%d", time.gmtime(D0 + DAY * (self.day if day is None else day)))

    def tree(self):
        return {r: v for r, v in state_of(self.base).items()}

    def restore(self, *extra, to=None):
        args = ["--api", self.cloud.api, "--state", os.path.join(self.base, "state"), "--no-service-check",
                "--unit", "/nonexistent.service", "--rover-token",
                token_file(os.path.dirname(self.base), self.cloud.token, "t")]
        for s in self.specs:
            args += ["--root", s]
        if to:
            args += ["--to", to]
        return rs.main(args + list(extra))


def test_bar_4_each_of_three_days_restores_exactly_that_days_tree_in_any_order(monkeypatch, tmp_path, cloud):
    d = Board(monkeypatch, tmp_path, cloud)
    rng = random.Random(4)
    live = {}
    for i in range(40):
        rel = f"recordings/m{i % 4}/f{i}.bin"
        live[rel] = rng.randbytes(rng.randrange(100, 5000))
        d.write(rel, live[rel], mode=rng.choice(MODES))
    d.run()
    days = {d.date(): d.tree()}
    n = 40
    for _ in range(2):
        d.step()
        names = sorted(live)
        for rel in names[:10]:                              # 10 changed
            live[rel] = rng.randbytes(rng.randrange(100, 5000))
            d.write(rel, live[rel])
        for rel in names[10:20]:                            # 10 deleted
            os.remove(os.path.join(d.base, rel))
            del live[rel]
        for _ in range(10):                                 # 10 added
            rel = f"maps/v{n}/g{n}.db"
            n += 1
            live[rel] = rng.randbytes(rng.randrange(100, 5000))
            d.write(rel, live[rel])
        d.run()
        days[d.date()] = d.tree()
    assert sorted(cloud.pointers_of("jetson")) == sorted(days)
    dates = sorted(days)
    for date in (dates[2], dates[0], dates[1], dates[2], dates[0], dates[1]):
        assert d.restore("--snapshot", date) == rs.OK
        assert d.tree() == days[date], date
        to = str(tmp_path / f"to-{date}-{random.random()}")
        assert d.restore("--snapshot", date, to=to) == rs.OK
        assert {"/".join(["recordings" if r.startswith("recordings") else "maps", r.split("/", 1)[1]]): v[0]
                for r, v in days[date].items()} == tree_files(to)


def test_bar_4_a_freed_file_comes_back_only_with_archived_and_is_kept_another_30_days(
        monkeypatch, tmp_path, cloud):
    d = Board(monkeypatch, tmp_path, cloud, free=True)
    data = {f"recordings/walk{i}/frame{i}.jpg": os.urandom(3000 + i) for i in range(12)}
    for rel, b in data.items():
        d.write(rel, b)
    d.run()
    gone_on = {}
    for day in range(1, 32):
        d.step()
        d.run()
        for rel in data:
            if rel not in gone_on and not os.path.exists(os.path.join(d.base, rel)):
                gone_on[rel] = d.day
    freed = sorted(gone_on)
    assert len(freed) == 12 and min(gone_on.values()) >= 30
    # Every freed file was named, at its bytes, by every snapshot recorded before its unlink.
    for rel in freed:
        for day in range(gone_on[rel]):
            assert cloud.manifest(d.date(day))[1][rel][0] == sha(data[rel]), (rel, day)
    hdr, man = cloud.manifest()
    assert all(len(man[rel]) == 5 and man[rel][4] == bk.ARCHIVED for rel in freed)
    # Without --archived: not written; a local file at one path is neither touched nor moved aside.
    keep = freed[0]
    d.write(keep, b"a new local file at a freed path")
    before = d.tree()
    assert d.restore() == rs.OK
    assert d.tree() == before
    assert not aside_files(d.base)
    # With --archived: written byte-identical (the local one at `keep` moved aside first).
    assert d.restore("--archived") == rs.OK
    for rel in freed:
        with open(os.path.join(d.base, rel), "rb") as f:
            assert f.read() == data[rel]
    assert sha(b"a new local file at a freed path") in aside_files(d.base).values()
    # The next passes neither send them nor free them before another 30 days.
    puts, asked_from = sum(cloud.s3.puts.values()), len(cloud.presigns)
    for day in range(29):
        d.step()
        d.run()
        assert all(os.path.exists(os.path.join(d.base, rel)) for rel in freed), day
    stored = {k for k in cloud.s3.objects if k.startswith("fleet/jetson/blobs/")}
    assert all(f"fleet/jetson/blobs/{sha(data[r])}" in stored for r in freed)
    asked = {x["sha256"] for body in cloud.presigns[asked_from:] for x in body.get("blobs", [])}
    assert not (asked & {sha(data[r]) for r in freed})
    assert sum(cloud.s3.puts.values()) - puts <= 29        # manifests only


# ---------- bar 5: criterion 10's restore, 100 rovers ----------

def test_bar_5_one_hundred_rovers_isolated_and_rover_17_restored_onto_a_new_board_by_the_admin(
        tmp_path, cloud, capsys):
    reg = fr.registry_for(cloud.store)
    tokens, bases, shas = {}, {}, {}
    for i in range(100):
        rover = f"r{i}"
        tokens[rover] = fr.enrol(reg, rover)
        base = str(tmp_path / rover)
        bases[rover] = base
        rec = os.path.join(base, "recordings", f"walk-{rover}")
        own = os.urandom(2000)
        put(os.path.join(rec, "a.bin"), own, int((time.time() - 3600) * 1e9), 0o640)
        put(os.path.join(rec, "sub", "b.bin"), f"{rover} b".encode(), int((time.time() - 7200) * 1e9))
        shas[rover] = sha(own)
        b = bk.Backup(rover, [bk.Root(f"recordings={base}/recordings")], os.path.join(base, "state"),
                      cloud.url, tokens[rover], rate_bps=0, git=lambda wt: GIT)
        b.run(once=True)
        b.ledger.db.close()
    assert all(len(cloud.pointers_of(f"r{i}")) == 1 for i in range(100))
    app = cloud.app
    signed, refused, hostile = [], 0, 0
    for i in range(100):
        me, other = f"r{i}", f"r{(i + 1) % 100}"
        h = {"x-rover-token": tokens[me]}
        oman = next(iter(cloud.pointers_of(other).values()))["manifest_sha256"]
        # The neighbour's list, by a query parameter: answered with its own only.
        r = app.get(f"/metrics/board-backup/snapshots?rover={other}", headers=h)
        hostile += 1
        assert r.status_code == 200 and r.json()["rover"] == me
        assert {s["manifest_sha256"] for s in r.json()["snapshots"]} == \
            {p["manifest_sha256"] for p in cloud.pointers_of(me).values()}
        # The neighbour's blobs: by a body field (422), by its key (422), by its hash (own prefix).
        for body in ({"blobs": [shas[other]], "rover": other},
                     {"blobs": [f"fleet/{other}/blobs/{shas[other]}"]},
                     {"blobs": [f"../{other}/blobs/{shas[other]}"]},
                     {"blobs": [shas[other], oman]}):
            r = app.post("/metrics/board-backup/fetch", json=body, headers=h)
            hostile += 1
            if r.status_code == 422:
                refused += 1
                continue
            assert r.status_code == 200
            signed += [b["key"] for b in r.json()["blobs"]]
        # The admin routes with a rover token.
        for call in (lambda: app.get(f"/metrics/fleet/snapshots?rover={other}", headers=h),
                     lambda: app.post("/metrics/fleet/fetch", json={"rover": other, "blobs": [oman]}, headers=h),
                     lambda: app.get(f"/metrics/fleet/snapshots?rover={me}", headers=h)):
            hostile += 1
            assert call().status_code == 401
            refused += 1
    assert hostile == 800 and refused == 600
    assert len(signed) == 200
    assert all(k.startswith(f"fleet/r{int(k.split('/')[1][1:])}/") for k in signed)
    # Each signed key is the caller's own prefix (the order above: r0..r99, two keys each).
    assert [k.split("/")[1] for k in signed] == [f"r{i}" for i in range(100) for _ in range(2)]
    # A GET for a neighbour's hash under one's own prefix finds nothing.
    url = app.post("/metrics/board-backup/fetch", json={"blobs": [shas["r1"]]},
                   headers={"x-rover-token": tokens["r0"]}).json()["blobs"][0]["url"]
    import urllib.request
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(url, timeout=10)
    assert e.value.code == 404
    # A revoked token: 401 on its next list and fetch.
    fr.revoke(reg, "r5")
    h5 = {"x-rover-token": tokens["r5"]}
    assert app.get("/metrics/board-backup/snapshots", headers=h5).status_code == 401
    assert app.post("/metrics/board-backup/fetch", json={"blobs": [shas["r5"]]}, headers=h5).status_code == 401

    # The admin secret restores rover 17 onto a new, empty board.
    new = str(tmp_path / "new-board")
    args = ["--api", cloud.api, "--admin", "--rover", "r17", "--state", os.path.join(new, "state"),
            "--root", f"recordings={new}/recordings", "--no-service-check", "--unit", "/nonexistent"]
    assert rs.main(args) == rs.OK
    assert tree_files(os.path.join(new, "recordings")) == tree_files(os.path.join(bases["r17"], "recordings"))
    # The owner enrols r17 afresh: the old token is refused on its next call.
    old = tokens["r17"]
    tokens["r17"] = fr.enrol(reg, "r17")
    assert app.get("/metrics/board-backup/snapshots", headers={"x-rover-token": old}).status_code == 401
    # The new board backs up as r17 on its new token: no blob bytes, a snapshot under fleet/r17/.
    before_ptrs = {r: cloud.pointers_of(r) for r in ("r16", "r17", "r18")}
    put_bytes, n_snaps = cloud.s3.put_bytes, len(cloud.snapshots)
    b = bk.Backup("r17", [bk.Root(f"recordings={new}/recordings")], os.path.join(new, "state"), cloud.url,
                  tokens["r17"], rate_bps=0, git=lambda wt: GIT)
    b.run(once=True)
    assert cloud.s3.put_bytes == put_bytes                   # the manifest is the same blob
    assert cloud.snapshots[n_snaps:] and all(c == 200 for c, _ in cloud.snapshots[n_snaps:])
    assert all(body["key"].startswith("fleet/r17/") for _, body in cloud.snapshots[n_snaps:])
    assert cloud.pointers_of("r16") == before_ptrs["r16"] and cloud.pointers_of("r18") == before_ptrs["r18"]
    assert b.ledger.pending_count() == 0


# ---------- bar 6: SIGKILL at 20 random points ----------

STALE = 5


def _before_state(base, original, rng):
    """The board before a restore: every root wiped, then 5 extras, 5
    snapshot paths holding other bytes, a directory and a link where two
    snapshot files go. Answers state_of() of it."""
    wipe(base)
    state = os.path.join(base, "state")
    if os.path.isdir(state):
        for n in os.listdir(state):
            p = os.path.join(state, n)
            if n.startswith(rs.ASIDE_PREFIX):
                shutil.rmtree(p)
            elif n.startswith("ledger.sqlite3"):
                os.remove(p)
    write_extras(base)
    paths = sorted(original)
    t = int((time.time() - 9000) * 1e9)
    for i, rel in enumerate(paths[100:100 + STALE]):
        put(os.path.join(base, rel), f"stale local {i}".encode() * 50, t, 0o600)
    d = os.path.join(base, paths[200])
    put(os.path.join(d, "inner.bin"), b"a directory where a file goes", t)
    os.makedirs(os.path.dirname(os.path.join(base, paths[300])), exist_ok=True)
    os.symlink("/etc/hostname", os.path.join(base, paths[300]))
    return state_of(base)


def _check_after_kill(base, original, before):
    """Each snapshot path holds nothing, its bytes from before, or the
    snapshot's in full; every file present before is at its path or aside."""
    now = state_of(base, skip=())
    now = {r: v for r, v in now.items() if "/.restore-parts/" not in f"/{r}"}
    for rel, v in now.items():
        assert v == original.get(rel) or v == before.get(rel), (rel, v)
    aside = set(aside_files(base).values())
    for rel, v in before.items():
        if v[0] in ("link", "other"):
            continue
        assert now.get(rel) == v or v[0] in aside, rel


def test_bar_6_sigkill_at_20_random_points_never_leaves_a_partial_file_or_loses_one(tmp_path, cloud):
    rng = random.Random(13)
    base = str(tmp_path / "board")
    original, _ = make_tree(base)
    backup(base, cloud).ledger.db.close()
    tok = token_file(tmp_path, cloud.token)
    cmd = [sys.executable, "-m", "tools.jetson.restore", "--api", cloud.api, "--state",
           os.path.join(base, "state"), "--no-service-check", "--unit", "/nonexistent", "--rover-token", tok]
    for s in specs(base):
        cmd += ["--root", s]
    env = dict(os.environ, PYTHONPATH=str(REPO_ROOT))
    log = str(tmp_path / "restore.log")

    def start():
        with open(log, "w") as f:
            return subprocess.Popen(cmd, cwd=REPO_ROOT, stdout=f, stderr=subprocess.STDOUT, env=env)

    def last_phase():
        with open(log) as f:
            ph = [ln.split()[-1] for ln in f if ln.startswith("restore: phase ")]
        return ph[-1] if ph else "start"

    # An unkilled run: its length is what the kill times are drawn over.
    before = _before_state(base, original, rng)
    t0 = time.monotonic()
    assert start().wait(timeout=600) == 0
    full = time.monotonic() - t0
    assert state_of(base) == original
    before = _before_state(base, original, rng)
    kills, resets, phases, rounds = 0, 0, Counter(), 0
    while kills < 20:
        rounds += 1
        assert rounds < 200
        p = start()
        try:
            p.wait(timeout=rng.uniform(0.0, full))
            assert p.returncode == 0                       # it finished first: reset, not counted
            assert state_of(base) == original
            resets += 1
            before = _before_state(base, original, rng)
            continue
        except subprocess.TimeoutExpired:
            p.send_signal(signal.SIGKILL)
            p.wait()
        kills += 1
        phases[last_phase()] += 1
        _check_after_kill(base, original, before)
    print(f"bar 6: {kills} kills over {rounds} runs ({resets} reset), an unkilled run {full:.1f} s, "
          f"kills by phase {dict(phases)}")
    # Beyond the bar: random times seldom land in the short aside and ledger
    # phases, so 10 more kills the moment a run says it reached them.
    aimed = Counter()
    for i in range(10):
        before = _before_state(base, original, rng)
        p = start()
        want = "phase aside" if i % 2 == 0 else "phase ledger"
        while p.poll() is None:
            with open(log) as f:
                if want in f.read():
                    break
            time.sleep(0.0005)
        if p.poll() is None:
            p.send_signal(signal.SIGKILL)
        p.wait()
        aimed[last_phase() if p.returncode == -signal.SIGKILL else "finished"] += 1
        _check_after_kill(base, original, before)
        assert start().wait(timeout=600) == 0              # the rerun completes
        assert state_of(base) == original
        db = sqlite3.connect(os.path.join(base, "state", "ledger.sqlite3"))
        assert db.execute("SELECT COUNT(*) FROM files WHERE state='sent'").fetchone()[0] == len(original)
        db.close()
    print(f"bar 6, aimed kills by phase: {dict(aimed)}")
    before = _before_state(base, original, rng)
    p = start()
    assert p.wait(timeout=600) == 0
    assert state_of(base) == original                     # bar 1 again
    aside = set(aside_files(base).values())
    for rel, v in before.items():
        if v[0] not in ("link", "other"):
            assert v[0] in aside, rel
    puts, put_bytes, asked_from = sum(cloud.s3.puts.values()), cloud.s3.put_bytes, len(cloud.presigns)
    backup(base, cloud).ledger.db.close()                  # bar 2 again
    asked = {x["sha256"] for body in cloud.presigns[asked_from:] for x in body.get("blobs", [])}
    assert not (asked & {v[0] for v in original.values()})
    assert cloud.s3.put_bytes == put_bytes and sum(cloud.s3.puts.values()) == puts
    assert kills == 20


# ---------- bar 7: a blob whose bytes miss ----------

def test_bar_7_a_blob_that_misses_its_hash_is_refused_and_its_target_left_as_it_was(tmp_path, cloud, capsys):
    base = str(tmp_path / "board")
    original, _ = make_tree(base, n=200, large=1, seed=7)
    backup(base, cloud).ledger.db.close()
    wipe(base)
    paths = sorted(r for r in original if not r.startswith("systemd/"))
    flipped, cut = paths[10], paths[20]
    t = int((time.time() - 5000) * 1e9)
    put(os.path.join(base, flipped), b"the old local bytes", t, 0o600)
    before = state_of(base)
    cloud.corrupt = {original[flipped][0]: "flip", original[cut][0]: "cut"}
    assert restore_cli(base, cloud) == rs.FAILED
    out = capsys.readouterr().out
    assert f"REFUSED {flipped.replace('systemd', 'config')}" in out or f"REFUSED " in out
    now = state_of(base)
    assert now[flipped] == before[flipped]                 # its old bytes, untouched
    assert cut not in now                                  # absent, as it was
    refused = [ln for ln in out.splitlines() if ln.startswith("restore: REFUSED")]
    assert len(refused) == 2
    for rel in paths:
        if rel not in (flipped, cut):
            assert now[rel] == original[rel], rel
    cloud.corrupt = {}
    assert restore_cli(base, cloud) == rs.OK
    assert state_of(base) == original
    assert sha(b"the old local bytes") in aside_files(base).values()


# ---------- bar 8: forgotten files ----------

@pytest.fixture
def vcloud(monkeypatch):
    """The restore's cloud on J's versioned fake bucket, which forget needs."""
    from tests.test_fleet_retention_3380 import VersionedS3
    monkeypatch.setattr(tbb, "FakeS3", VersionedS3)
    c = RestoreCloud(monkeypatch)
    yield c
    c.close()


def test_bar_8_a_rewritten_pointer_restores_without_the_forgotten_and_a_lost_manifest_writes_nothing(
        tmp_path, vcloud, capsys):
    cloud = vcloud
    base = str(tmp_path / "board")
    original, _ = make_tree(base, n=200, large=0, seed=9)
    backup(base, cloud).ledger.db.close()
    gone = "recordings/d1"
    assert any(r.startswith(gone + "/") for r in original)
    r = cloud.app.post("/metrics/fleet/forget", json={"rover": "jetson", "paths": [gone + "/"]},
                       headers={"x-fleet-admin-secret": ADMIN})
    assert r.status_code == 200, r.text
    ptr = next(iter(cloud.pointers_of("jetson").values()))
    assert ptr["forgotten"] > 0
    wipe(base)
    assert restore_cli(base, cloud) == rs.OK
    assert state_of(base) == {k: v for k, v in original.items() if not k.startswith(gone + "/")}
    assert f"{ptr['forgotten']} taken out by a forget" in capsys.readouterr().out
    # A pointer naming a manifest no longer held: nothing written, and said so.
    wipe(base)
    write_extras(base)
    before = state_of(base)
    cloud.s3.objects.pop(f"fleet/jetson/blobs/{ptr['manifest_sha256']}")
    assert restore_cli(base, cloud) == rs.FAILED
    assert state_of(base) == before and not aside_files(base)
    assert "manifest is not stored" in capsys.readouterr().out


# ---------- bar 9: the guards, the unit, the routes ----------

def _fake_bin(tmp_path, active=(), docker_names="", docker_rc=0, systemctl=True):
    d = tmp_path / "bin"
    d.mkdir(exist_ok=True)
    if systemctl:
        (d / "systemctl").write_text("#!/bin/sh\nfor u in " + " ".join(active or ["none"]) +
                                     "; do [ \"$3\" = \"$u\" ] && exit 0; done\nexit 3\n")
    (d / "docker").write_text(f"#!/bin/sh\nprintf '%s\\n' {docker_names!r}\nexit {docker_rc}\n")
    for f in d.iterdir():
        f.chmod(0o755)
    return str(d)


@pytest.mark.parametrize("active,names,rc,has_systemctl,why", [
    (("picar-stack",), "", 0, True, "picar-stack is running"),
    (("picar-backup",), "", 0, True, "picar-backup is running"),
    ((), "picar-ros", 0, True, "the ROS container is running"),
    ((), "picar-ros-3380", 0, True, "the ROS container is running"),
    ((), "", 1, True, "cannot tell whether the ROS container"),
    ((), "", 0, False, "cannot tell whether picar-stack"),
])
def test_bar_9_an_in_place_restore_refuses_while_a_service_runs_or_it_cannot_tell(
        tmp_path, cloud, monkeypatch, capsys, active, names, rc, has_systemctl, why):
    monkeypatch.setenv("PATH", _fake_bin(tmp_path, active, names, rc, has_systemctl))
    base = str(tmp_path / "board")
    args = ["--api", cloud.api, "--state", os.path.join(base, "state"), "--unit", "/nonexistent",
            "--rover-token", token_file(tmp_path, cloud.token), "--root", f"recordings={base}/recordings"]
    assert rs.main(args) == rs.FAILED
    assert why in capsys.readouterr().out
    assert not os.path.exists(base)
    # Every service stopped and no ROS container: it runs (and finds no snapshot).
    monkeypatch.setenv("PATH", _fake_bin(tmp_path / "ok" if (tmp_path / "ok").mkdir() is None else tmp_path,
                                         (), "picar-other", 0, True))
    assert rs.services_stopped() is None


def test_bar_9_a_state_directory_under_a_root_is_refused(tmp_path, cloud):
    api = rs.Api(cloud.api, token=cloud.token)
    with pytest.raises(rs.RestoreError, match="under the root"):
        rs.Restore(api, [bk.Root(f"recordings={tmp_path}/rec")], state_dir=str(tmp_path / "rec" / "state"))
    with pytest.raises(rs.RestoreError, match="under the root"):
        rs.Restore(api, [bk.Root(f"recordings={tmp_path}/rec")], to=str(tmp_path / "rec" / "x"))


def test_the_installed_unit_gives_the_roots_with_the_map_volume_translated(tmp_path):
    unit = tmp_path / "picar-backup.service"
    shutil.copy(os.path.join(REPO_ROOT, "tools", "jetson", "systemd", "picar-backup.service"), unit)
    (tmp_path / "picar-backup.service.d").mkdir()
    (tmp_path / "picar-backup.service.d" / "frame-log.conf").write_text(
        "[Service]\nEnvironment=BACKUP_ROOTS=frame-log=/home/picar/frames%%x\n")
    u = rs.unit_settings(str(unit))
    assert u["roots"] == ["recordings=/home/picar/vision-picar-service/recordings",
                          "hw-metrics=/home/picar/hw-metrics:skip=*.jsonl,skip=latest.json", "logs=/home/picar/log-archive:dotfiles",
                          "maps=/var/lib/docker/volumes/picar-maps/_data",
                          "config=/etc/systemd/system:only=picar-*,nosecrets",
                          "frame-log=/home/picar/frames%x"]
    assert u["state"] == "/home/picar/board-backup"
    assert u["api"].endswith("/metrics/board-backup")
    assert u["rover_token"] == "/home/picar/.vision-picar-rover-token"
    assert u["worktree"] == "/home/picar/vision-picar-service"
    assert u["user"] == "picar"
    assert rs.unit_settings(str(tmp_path / "none.service")) == {}


def test_a_dot_file_name_maps_back_only_where_the_uploader_could_have_sent_it():
    assert rs.local_name("_vision-picar-tunnel.log-1.gz", True) == ".vision-picar-tunnel.log-1.gz"
    assert rs.local_name("_x", False) == "_x"
    assert rs.local_name("plain.gz", True) == "plain.gz"
    assert rs.local_name("_.", True) is None                # never `..`
    assert rs.local_name("_", True) is None                 # never `.`
    for name in (".a", ".vision-picar-x.log", ".b-1.gz"):
        assert rs.local_name(bk.remote_name(name, True), True) == name


def test_the_restore_routes_refuse_what_they_should(cloud):
    app, h = cloud.app, {"x-rover-token": cloud.token}
    s = "a" * 64
    assert app.get("/metrics/board-backup/snapshots").status_code == 401
    assert app.post("/metrics/board-backup/fetch", json={"blobs": [s]}).status_code == 401
    for body in ({"blobs": []}, {"blobs": [s] * 2}, {"blobs": ["A" * 64]}, {"blobs": [f"{i:064x}" for i in range(101)]},
                 {"blobs": [s], "extra": 1}, {"blobs": "x"}):
        assert app.post("/metrics/board-backup/fetch", json=body, headers=h).status_code == 422, body
    r = app.post("/metrics/board-backup/fetch", json={"blobs": [s]}, headers=h)
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    b = r.json()["blobs"][0]
    assert b["key"] == f"fleet/jetson/blobs/{s}" and b["expires_in"] == 900
    a = {"x-fleet-admin-secret": ADMIN}
    assert app.get("/metrics/fleet/snapshots?rover=jetson", headers=a).json() == \
        {"rover": "jetson", "snapshots": [], "unreadable": []}
    assert app.get("/metrics/fleet/snapshots?rover=../x", headers=a).status_code == 422
    assert app.get("/metrics/fleet/snapshots", headers=a).status_code == 422
    assert app.post("/metrics/fleet/fetch", json={"rover": "tokens", "blobs": [s]}, headers=a).status_code == 422
    assert app.post("/metrics/fleet/fetch", json={"rover": "jetson", "blobs": [s]},
                    headers={"x-fleet-admin-secret": "x" * 40}).status_code == 401
    r = app.post("/metrics/fleet/fetch", json={"rover": "r9", "blobs": [s]}, headers=a)
    assert r.status_code == 200 and r.json()["blobs"][0]["key"] == f"fleet/r9/blobs/{s}"


def test_an_unreadable_pointer_is_listed_and_never_offered(tmp_path, cloud):
    base = str(tmp_path / "board")
    put(os.path.join(base, "recordings", "a.bin"), b"a", int((time.time() - 3600) * 1e9))
    backup(base, cloud).ledger.db.close()
    good = sorted(cloud.pointers_of("jetson"))
    cloud.s3.put_object(Bucket="bk", Key="fleet/jetson/snapshots/2026-01-01.json", Body=b"{not json")
    cloud.s3.put_object(Bucket="bk", Key="fleet/jetson/snapshots/2026-01-02.json",
                        Body=json.dumps({"date": "2026-01-02", "manifest_sha256": "zz"}).encode())
    real = json.loads(cloud.s3.objects[f"fleet/jetson/snapshots/{good[0]}.json"]["data"])
    cloud.s3.put_object(Bucket="bk", Key="fleet/jetson/snapshots/2026-01-03.json",
                        Body=json.dumps(dict(real, date="2026-01-04")).encode())
    out = cloud.app.get("/metrics/board-backup/snapshots", headers={"x-rover-token": cloud.token}).json()
    assert out["unreadable"] == ["2026-01-01", "2026-01-02", "2026-01-03"]
    assert [s["date"] for s in out["snapshots"]] == good


def test_latest_refuses_an_empty_snapshot_when_an_earlier_day_names_files(monkeypatch, tmp_path, cloud, capsys):
    d = Board(monkeypatch, tmp_path, cloud)
    d.write("recordings/a.bin", b"kept")
    d.run()
    first = d.date()
    d.step()
    os.remove(os.path.join(d.base, "recordings", "a.bin"))  # a board wiped while the uploader ran
    d.run()
    ptrs = cloud.pointers_of("jetson")
    assert ptrs[d.date()]["files"] == 0 and ptrs[first]["files"] == 1
    assert d.restore() == rs.FAILED
    assert f"while {first} names 1: pass --snapshot" in capsys.readouterr().out
    assert d.restore("--snapshot", first) == rs.OK
    with open(os.path.join(d.base, "recordings", "a.bin"), "rb") as f:
        assert f.read() == b"kept"


@pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() != 0, reason="chown needs root")
def test_as_root_files_and_the_ledger_belong_to_their_directorys_owner(tmp_path, cloud):
    base = str(tmp_path / "board")
    put(os.path.join(base, "recordings", "w", "a.bin"), b"a" * 100, int((time.time() - 3600) * 1e9))
    backup(base, cloud).ledger.db.close()
    wipe(base)
    shutil.rmtree(os.path.join(base, "state"))
    os.chown(base, 65534, 65534)                              # the picar user's home, say
    assert restore_cli(base, cloud, tmp=str(tmp_path)) == rs.OK
    for p in (os.path.join(base, "recordings"), os.path.join(base, "recordings", "w"),
              os.path.join(base, "recordings", "w", "a.bin"), os.path.join(base, "state"),
              os.path.join(base, "state", "ledger.sqlite3")):
        st = os.lstat(p)
        assert (st.st_uid, st.st_gid) == (65534, 65534), p


def test_a_local_file_of_the_same_size_with_other_bytes_is_replaced_and_moved_aside(tmp_path, cloud):
    base = str(tmp_path / "board")
    good = os.urandom(5000)
    put(os.path.join(base, "recordings", "a.bin"), good, int((time.time() - 3600) * 1e9))
    backup(base, cloud).ledger.db.close()
    bad = bytes([good[0] ^ 1]) + good[1:]
    put(os.path.join(base, "recordings", "a.bin"), bad, int((time.time() - 3600) * 1e9))
    assert restore_cli(base, cloud) == rs.OK
    with open(os.path.join(base, "recordings", "a.bin"), "rb") as f:
        assert f.read() == good
    assert sha(bad) in aside_files(base).values()


def test_a_symlinked_directory_inside_a_root_is_never_written_through(tmp_path, cloud):
    base = str(tmp_path / "board")
    put(os.path.join(base, "recordings", "d0", "f.bin"), b"mine", int((time.time() - 3600) * 1e9))
    backup(base, cloud).ledger.db.close()
    wipe(base)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    os.makedirs(os.path.join(base, "recordings"))
    os.symlink(str(elsewhere), os.path.join(base, "recordings", "d0"))
    assert restore_cli(base, cloud) == rs.OK
    assert list(elsewhere.iterdir()) == []
    assert not os.path.islink(os.path.join(base, "recordings", "d0"))
    with open(os.path.join(base, "recordings", "d0", "f.bin"), "rb") as f:
        assert f.read() == b"mine"


def test_archived_entries_and_files_with_no_root_stay_named_in_the_next_snapshot(monkeypatch, tmp_path, cloud):
    d = Board(monkeypatch, tmp_path, cloud, free=True)
    d.write("recordings/w/old.bin", b"freed after 30 days")
    d.write("maps/m/map.db", b"a map")
    d.run()
    for _ in range(31):
        d.step()
        d.run()
    assert not os.path.exists(os.path.join(d.base, "recordings/w/old.bin"))
    wipe(d.base)
    # Only the recordings root on this board: the map has no root here.
    d.specs = d.specs[:1]
    assert d.restore() == rs.PARTIAL
    assert not os.path.exists(os.path.join(d.base, "maps"))
    d.step()
    d.run()
    _, man = cloud.manifest(d.date())
    assert man["recordings/w/old.bin"][4] == bk.ARCHIVED
    assert man["maps/m/map.db"][0] == sha(b"a map") and man["maps/m/map.db"][4] == bk.ARCHIVED


def test_a_blob_longer_than_its_size_is_refused_after_its_size_not_read_to_the_end(tmp_path, cloud, capsys):
    base = str(tmp_path / "board")
    data = os.urandom(300 * 1024)
    put(os.path.join(base, "recordings", "a.bin"), data, int((time.time() - 3600) * 1e9))
    backup(base, cloud).ledger.db.close()
    wipe(base)
    cloud.corrupt = {sha(data): "endless"}
    assert restore_cli(base, cloud) == rs.FAILED
    assert "more than its" in capsys.readouterr().out
    assert cloud.endless_sent < len(data) + 32 * MB           # the socket's buffers, not the gigabyte
    assert not os.path.exists(os.path.join(base, "recordings", "a.bin"))


# ---------- review of I ----------

def test_a_bind_mounted_root_is_restored_at_its_host_path_and_ledgered_at_the_uploaders(tmp_path, cloud):
    """The unit binds the map volume to /srv/picar-maps; the uploader scans
    that path, the restore writes the volume's. Here a link stands in for
    the bind."""
    base = str(tmp_path / "board")
    vol = os.path.join(base, "volume")
    os.makedirs(vol)
    srv = os.path.join(base, "srv-maps")
    os.symlink(vol, srv)
    up_roots = [bk.Root(f"maps={srv}")]
    put(os.path.join(vol, "m", "map.db"), b"a map" * 100, int((time.time() - 3600) * 1e9))
    backup(base, cloud, rs_=up_roots).ledger.db.close()
    shutil.rmtree(vol)
    os.makedirs(vol)
    for n in os.listdir(os.path.join(base, "state")):
        os.remove(os.path.join(base, "state", n))
    unit = tmp_path / "picar-backup.service"
    unit.write_text(f"[Service]\nBindReadOnlyPaths=-{vol}:{srv}\nExecStart=/usr/bin/python3 -m tools.jetson.backup "
                    f"--state {base}/state --root maps={srv} --api {cloud.api} "
                    f"--rover-token {token_file(tmp_path, cloud.token)}\n")
    assert rs.main(["--unit", str(unit), "--no-service-check"]) == rs.OK
    with open(os.path.join(vol, "m", "map.db"), "rb") as f:
        assert f.read() == b"a map" * 100
    asked_from = len(cloud.presigns)
    b = backup(base, cloud, rs_=up_roots)
    asked = {x["sha256"] for body in cloud.presigns[asked_from:] for x in body.get("blobs", [])}
    assert sha(b"a map" * 100) not in asked and b.ledger.pending_count() == 0


def test_a_file_the_uploader_refuses_is_no_extra_and_stays(tmp_path, cloud):
    base = str(tmp_path / "board")
    t = int((time.time() - 3600) * 1e9)
    put(os.path.join(base, "systemd", "picar-a.service"), b"[Service]\nX=1\n", t)
    put(os.path.join(base, "systemd", "picar-ngrok.service.d", "token.conf"),
        b"[Service]\nEnvironment=NGROK_AUTHTOKEN=abc123\n", t)
    rts = [bk.Root(f"config={base}/systemd:only=picar-*,nosecrets")]
    backup(base, cloud, rs_=rts).ledger.db.close()
    _, man = cloud.manifest()
    assert list(man) == ["config/picar-a.service"]
    args = ["--api", cloud.api, "--state", os.path.join(base, "state"), "--no-service-check", "--unit", "/x",
            "--rover-token", token_file(tmp_path, cloud.token), "--root", f"config={base}/systemd:only=picar-*,nosecrets"]
    assert rs.main(args) == rs.OK
    with open(os.path.join(base, "systemd", "picar-ngrok.service.d", "token.conf"), "rb") as f:
        assert b"NGROK_AUTHTOKEN" in f.read()
    assert not aside_files(base)


def test_a_snapshot_naming_a_skipped_file_never_writes_over_the_live_one(tmp_path, cloud, capsys):
    """3.380.E: snapshots before `skip=` name hw_metrics' open day file. A
    restore in place leaves the board's live copy alone, and never moves it
    aside as an extra."""
    base = str(tmp_path / "board")
    t = int((time.time() - 3600) * 1e9)
    put(os.path.join(base, "hw", "hw-1.jsonl"), b"old day\n", t)
    put(os.path.join(base, "hw", "hw-0.jsonl.gz"), b"closed", t)
    backup(base, cloud, rs_=[bk.Root(f"hw-metrics={base}/hw")]).ledger.db.close()
    _, man = cloud.manifest()
    assert "hw-metrics/hw-1.jsonl" in man
    put(os.path.join(base, "hw", "hw-1.jsonl"), b"old day\nlive rows since\n", int(time.time() * 1e9))
    os.remove(os.path.join(base, "hw", "hw-0.jsonl.gz"))
    args = ["--api", cloud.api, "--state", os.path.join(base, "state"), "--no-service-check", "--unit", "/x",
            "--rover-token", token_file(tmp_path, cloud.token),
            "--root", f"hw-metrics={base}/hw:skip=*.jsonl,skip=latest.json"]
    assert rs.main(args) == rs.PARTIAL                       # done, the open file skipped by the rule
    assert "a name the root skips" in capsys.readouterr().out
    with open(os.path.join(base, "hw", "hw-1.jsonl"), "rb") as f:
        assert f.read() == b"old day\nlive rows since\n"
    with open(os.path.join(base, "hw", "hw-0.jsonl.gz"), "rb") as f:
        assert f.read() == b"closed"
    assert not aside_files(base)


def test_latest_never_falls_back_past_a_newer_pointer_it_could_not_read(monkeypatch, tmp_path, cloud, capsys):
    d = Board(monkeypatch, tmp_path, cloud)
    d.write("recordings/a.bin", b"day 0")
    d.run()
    first = d.date()
    d.step()
    d.write("recordings/a.bin", b"day 1 bytes")
    d.run()
    key = f"fleet/jetson/snapshots/{d.date()}.json"
    real = cloud.s3.get_object

    def flaky(Bucket, Key, **kw):
        if Key == key:
            raise RuntimeError("SlowDown")
        return real(Bucket=Bucket, Key=Key, **kw)

    monkeypatch.setattr(cloud.s3, "get_object", flaky)
    assert d.restore() == rs.FAILED
    assert f"the newest snapshot ({d.date()}) could not be read" in capsys.readouterr().out
    assert d.restore("--snapshot", first) == rs.OK


@pytest.mark.parametrize("fresh_s,ok", [(0.3, True), (1000.0, False)])
def test_a_url_older_than_its_freshness_is_asked_for_again(monkeypatch, tmp_path, cloud, fresh_s, ok):
    base = str(tmp_path / "board")
    for i in range(8):
        put(os.path.join(base, "recordings", f"f{i}.bin"), os.urandom(MB), int((time.time() - 3600) * 1e9))
    backup(base, cloud, rs_=[bk.Root(f"recordings={base}/recordings")]).ledger.db.close()
    wipe(base)
    monkeypatch.setattr(fr, "RESTORE_EXPIRES_S", 1)       # every URL dead after 1 s
    monkeypatch.setattr(rs, "URL_FRESH_S", fresh_s)
    cloud.get_bps = 2 * MB                                 # about 0.4 s a file, one at a time
    args = ["--api", cloud.api, "--state", os.path.join(base, "state"), "--no-service-check", "--unit", "/x",
            "--workers", "1", "--rover-token", token_file(tmp_path, cloud.token),
            "--root", f"recordings={base}/recordings"]
    assert (rs.main(args) == rs.OK) is ok


def test_a_tampered_manifest_cannot_plant_a_unit_a_secret_or_a_setuid_file(tmp_path, cloud, capsys):
    """Entries the uploader could never have sent, stored by hand: outside
    `only=`, a secret line in a `nosecrets` root, a setuid mode."""
    import gzip as gz
    t = int((time.time() - 3600) * 1e9)
    blobs = {"config/other.service": b"[Service]\nExecStart=/bin/sh\n",
             "config/picar-x.conf": b"[Service]\nEnvironment=MY_TOKEN=abc\n",
             "recordings/tool": b"#!/bin/sh\necho hi\n",
             "config/picar-ok.conf": b"[Service]\nX=1\n"}
    lines = [json.dumps({"format": 1, "git": None, "unsent": {"files": 0, "bytes": 0}})]
    for path, data in blobs.items():
        cloud.s3._store(f"fleet/jetson/blobs/{sha(data)}", data)
        lines.append(json.dumps([path, sha(data), len(data), t, 0o4755 if path == "recordings/tool" else 0o644]))
    man = gz.compress(("\n".join(lines) + "\n").encode(), mtime=0)
    cloud.s3._store(f"fleet/jetson/blobs/{sha(man)}", man)
    r = cloud.app.post("/metrics/board-backup/snapshot", json={"sha256": sha(man), "size": len(man)},
                       headers={"x-rover-token": cloud.token})
    assert r.status_code == 200, r.text
    base = str(tmp_path / "board")
    args = ["--api", cloud.api, "--state", os.path.join(base, "state"), "--no-service-check", "--unit", "/x",
            "--rover-token", token_file(tmp_path, cloud.token),
            "--root", f"config={base}/systemd:only=picar-*,nosecrets", "--root", f"recordings={base}/recordings"]
    assert rs.main(args) == rs.PARTIAL                       # done, with files skipped by the rules
    out = capsys.readouterr().out
    assert "outside the root's only=picar-*" in out and "SKIPPED config/picar-x.conf" in out
    assert not os.path.exists(os.path.join(base, "systemd", "other.service"))
    assert not os.path.exists(os.path.join(base, "systemd", "picar-x.conf"))
    assert stat.S_IMODE(os.lstat(os.path.join(base, "recordings", "tool")).st_mode) == 0o755
    assert os.path.exists(os.path.join(base, "systemd", "picar-ok.conf"))
    # Kept archived in the ledger, so a restore never loses their cloud copy; a rerun ends the same.
    rows = {r[0]: r for r in ledger_rows(base) if isinstance(r[0], str)}
    assert rows["config/picar-ok.conf"][5] == bk.SENT and rows["recordings/tool"][5] == bk.SENT
    assert rows["config/other.service"][5] == bk.ARCHIVED and rows["config/picar-x.conf"][5] == bk.ARCHIVED
    assert rs.main(args) == rs.PARTIAL


def test_a_parts_directory_planted_as_a_link_is_never_written_through(tmp_path, cloud):
    base = str(tmp_path / "board")
    put(os.path.join(base, "recordings", "a.bin"), b"a" * 999, int((time.time() - 3600) * 1e9))
    backup(base, cloud, rs_=[bk.Root(f"recordings={base}/recordings")]).ledger.db.close()
    wipe(base)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "part-keep").write_bytes(b"not ours")
    os.makedirs(os.path.join(base, "recordings"))
    os.symlink(str(elsewhere), os.path.join(base, "recordings", rs.PARTS))
    args = ["--api", cloud.api, "--state", os.path.join(base, "state"), "--no-service-check", "--unit", "/x",
            "--rover-token", token_file(tmp_path, cloud.token), "--root", f"recordings={base}/recordings"]
    assert rs.main(args) == rs.OK
    assert sorted(p.name for p in elsewhere.iterdir()) == ["part-keep"]
    with open(os.path.join(base, "recordings", "a.bin"), "rb") as f:
        assert f.read() == b"a" * 999
    # The link itself was moved aside before any part was written.
    assert not os.path.lexists(os.path.join(base, "recordings", rs.PARTS))
    aside = [os.path.join(dp, n) for dp, dns, fns in os.walk(os.path.join(base, "state")) for n in dns + fns]
    assert [p for p in aside if os.path.islink(p) and os.readlink(p) == str(elsewhere)]


def test_a_stray_key_under_snapshots_never_blocks_latest(tmp_path, cloud):
    base = str(tmp_path / "board")
    put(os.path.join(base, "recordings", "a.bin"), b"a", int((time.time() - 3600) * 1e9))
    backup(base, cloud, rs_=[bk.Root(f"recordings={base}/recordings")]).ledger.db.close()
    cloud.s3.put_object(Bucket="bk", Key="fleet/jetson/snapshots/notes.json", Body=b"{}")
    wipe(base)
    args = ["--api", cloud.api, "--state", os.path.join(base, "state"), "--no-service-check", "--unit", "/x",
            "--rover-token", token_file(tmp_path, cloud.token), "--root", f"recordings={base}/recordings"]
    assert rs.main(args) == rs.OK


def test_a_file_at_the_parts_path_is_moved_aside_not_a_crash(tmp_path, cloud):
    base = str(tmp_path / "board")
    put(os.path.join(base, "recordings", "a.bin"), b"a" * 99, int((time.time() - 3600) * 1e9))
    backup(base, cloud, rs_=[bk.Root(f"recordings={base}/recordings")]).ledger.db.close()
    wipe(base)
    put(os.path.join(base, "recordings", rs.PARTS), b"a file where the parts go", int(time.time() * 1e9))
    args = ["--api", cloud.api, "--state", os.path.join(base, "state"), "--no-service-check", "--unit", "/x",
            "--rover-token", token_file(tmp_path, cloud.token), "--root", f"recordings={base}/recordings"]
    assert rs.main(args) == rs.OK
    assert sha(b"a file where the parts go") in aside_files(base).values()


@pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() != 0, reason="needs root to own files as another user")
def test_a_file_only_root_can_read_is_no_extra_for_the_picar_uploader(tmp_path, cloud):
    base = str(tmp_path / "board")
    put(os.path.join(base, "maps", "m.db"), b"map", int((time.time() - 3600) * 1e9))
    backup(base, cloud, rs_=[bk.Root(f"maps={base}/maps")]).ledger.db.close()
    os.chown(os.path.join(base, "state"), 65534, 65534)      # the uploader is not root
    secret_map = os.path.join(base, "maps", "root-only.db")
    put(secret_map, b"written by the ROS container as root", int((time.time() - 60) * 1e9), 0o600)
    put(os.path.join(base, "maps", "readable.db"), b"an extra", int((time.time() - 60) * 1e9), 0o644)
    args = ["--api", cloud.api, "--state", os.path.join(base, "state"), "--no-service-check", "--unit", "/x",
            "--rover-token", token_file(tmp_path, cloud.token), "--root", f"maps={base}/maps"]
    assert rs.main(args) == rs.OK
    assert os.path.exists(secret_map)
    assert not os.path.exists(os.path.join(base, "maps", "readable.db"))
    assert sha(b"an extra") in aside_files(base).values()


def test_root_options_keep_the_bind_mounts_scan_path(tmp_path):
    u = {"roots": ["maps=/var/lib/docker/volumes/picar-maps/_data", "recordings=/home/picar/r"],
         "scan": {"maps": "/srv/picar-maps", "recordings": "/home/picar/r"}}
    roots = [bk.Root("maps=/var/lib/docker/volumes/picar-maps/_data"), bk.Root("recordings=/elsewhere")]
    assert rs.scan_for(roots, u) == {"maps": "/srv/picar-maps"}


@pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() != 0, reason="needs root to own files as another user")
def test_a_file_in_a_directory_the_uploader_cannot_enter_is_no_extra(tmp_path, cloud):
    base = str(tmp_path / "board")
    put(os.path.join(base, "maps", "m.db"), b"map", int((time.time() - 3600) * 1e9))
    backup(base, cloud, rs_=[bk.Root(f"maps={base}/maps")]).ledger.db.close()
    os.chown(os.path.join(base, "state"), 65534, 65534)
    hidden = os.path.join(base, "maps", "session", "m.db")
    put(hidden, b"in a root-only directory", int((time.time() - 60) * 1e9), 0o644)
    os.chmod(os.path.dirname(hidden), 0o700)
    args = ["--api", cloud.api, "--state", os.path.join(base, "state"), "--no-service-check", "--unit", "/x",
            "--rover-token", token_file(tmp_path, cloud.token), "--root", f"maps={base}/maps"]
    assert rs.main(args) == rs.OK
    assert os.path.exists(hidden)


def test_one_failed_refetch_fails_the_batch_once_not_each_file():
    calls = []

    class Api:
        def fetch(self, shas):
            calls.append(list(shas))
            if len(calls) > 1:
                raise rs.RestoreError("fetch: 503")
            return {s: f"u-{s}" for s in shas}

    u = rs.Urls(Api(), ["a", "b", "c"])
    assert u.get("a") == "u-a"
    u.at -= rs.URL_LIFE_S                                  # the old URLs are dead too
    for s in "abc":
        with pytest.raises(rs.RestoreError):
            u.get(s)
    assert len(calls) == 2


def test_a_failed_refetch_uses_the_old_urls_while_they_still_live():
    calls = []

    class Api:
        def fetch(self, shas):
            calls.append(1)
            if len(calls) > 1:
                raise rs.RestoreError("fetch: 503")
            return {s: f"u-{s}" for s in shas}

    u = rs.Urls(Api(), ["a"])
    u.at -= rs.URL_FRESH_S + 1                             # 601 s old: stale, still alive
    for _ in range(5):
        assert u.get("a") == "u-a" and u.error is None
    assert len(calls) == 2                                 # one failed refetch, then the backoff
    u.retry_at = 0.0
    assert u.get("a") == "u-a" and len(calls) == 3         # past the backoff, asked once more
    u.at -= rs.URL_LIFE_S                                  # the old URLs dead: one error for the batch
    with pytest.raises(rs.RestoreError):
        u.get("a")
    with pytest.raises(rs.RestoreError):
        u.get("a")
    assert len(calls) == 4


def test_the_restore_and_the_route_agree_on_a_urls_life_and_a_batch():
    assert rs.URL_LIFE_S == fr.RESTORE_EXPIRES_S and rs.BATCH == fr.RESTORE_BATCH


def test_an_empty_or_numeric_user_is_read_as_systemd_reads_it(tmp_path):
    assert rs.uploader_ids(str(tmp_path), "")[0] == 0
    assert rs.uploader_ids(str(tmp_path), "65534")[0] == 65534
    assert rs.uploader_ids(str(tmp_path), "4000123")[0] == 4000123      # no passwd entry: the bare uid
    assert rs.uploader_ids(str(tmp_path), "\u00b2")[0] == rs.owner_of(str(tmp_path))[0]   # not a number


def test_a_refetch_that_takes_its_timeout_judges_the_old_urls_after_it(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(rs.time, "monotonic", lambda: clock[0])

    class Api:
        n = 0

        def fetch(self, shas):
            Api.n += 1
            if Api.n > 1:
                clock[0] += 60.0                           # the refetch hangs to its timeout
                raise rs.RestoreError("fetch: timed out")
            return {s: "u" for s in shas}

    u = rs.Urls(Api(), ["a"])
    clock[0] += 770.0                                      # alive before the call, not after it
    with pytest.raises(rs.RestoreError):
        u.get("a")


def test_the_admin_secret_is_never_written_and_the_default_path_needs_only_the_rover_token(
        tmp_path, cloud, monkeypatch, capsys):
    """The orchestrator, under the user's approval (2026-12-03): restore.py
    takes the admin secret only from FLEET_ADMIN_SECRET or a prompt, never a
    file, never written, never logged; the runbook's path is the rover token."""
    base = str(tmp_path / "board")
    put(os.path.join(base, "recordings", "w", "a.bin"), b"a" * 300, int((time.time() - 3600) * 1e9))
    backup(base, cloud, rs_=[bk.Root(f"recordings={base}/recordings")]).ledger.db.close()
    # The default path: the rover token alone, no admin secret anywhere in the restore's environment.
    new = str(tmp_path / "new")
    with monkeypatch.context() as m:
        m.delenv(fr.ADMIN_ENV, raising=False)
        assert rs.main(["--api", cloud.api, "--state", os.path.join(new, "state"), "--no-service-check",
                        "--unit", "/x", "--rover-token", token_file(tmp_path, cloud.token),
                        "--root", f"recordings={new}/recordings"]) == rs.OK
    assert tree_files(os.path.join(new, "recordings")) == tree_files(os.path.join(base, "recordings"))
    # The admin path, the secret from the environment: on no disk, in no output.
    other = str(tmp_path / "other")
    assert rs.main(["--api", cloud.api, "--admin", "--rover", "jetson", "--state", os.path.join(other, "state"),
                    "--no-service-check", "--unit", "/x", "--root", f"recordings={other}/recordings"]) == rs.OK
    for top in (new, other):
        for dp, _, fns in os.walk(top):
            for n in fns:
                with open(os.path.join(dp, n), "rb") as f:
                    assert ADMIN.encode() not in f.read(), os.path.join(dp, n)
    assert ADMIN not in capsys.readouterr().out
    # With no environment variable and no terminal, --admin refuses rather than look for a file.
    monkeypatch.delenv(fr.ADMIN_ENV)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    with pytest.raises(SystemExit):
        rs.main(["--api", cloud.api, "--admin", "--rover", "jetson", "--to", str(tmp_path / "x")])
