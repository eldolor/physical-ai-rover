# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.380.F, criterion 9's freeing half: the board deletes a stored file 30
days after it was sent, only once the latest recorded snapshot names it,
and keeps it in every later manifest marked `archived`. The bars are in
docs/plans/ros-alignment/3.380-board-backup.md (step F's bars). Run against
the real walks app on H's fake S3 (tests/test_board_backup_3380.py), with a
fake board clock and a fake service clock (`backup_routes.utc_now`)."""

import calendar
import os
import random
import signal
import sqlite3
import subprocess
import sys
import time

import pytest

from control import backup_routes as br
from tests.conftest import REPO_ROOT
from tests.test_board_backup_3380 import FakeCloud, _sha, _token_file
from tools.jetson import backup as bk

DAY = 86400.0
D0 = calendar.timegm((2027, 1, 4, 12, 0, 0))       # the service's clock, noon UTC


@pytest.fixture
def cloud(monkeypatch):
    c = FakeCloud(monkeypatch)
    yield c
    c.close()


class Days:
    """A board and a service whose clocks move a day a pass."""

    def __init__(self, monkeypatch, tmp_path, cloud, roots=None, **kw):
        self.svc = [D0]
        monkeypatch.setattr(br, "utc_now", lambda: self.svc[0])
        self.board = [time.time()]
        self.tmp, self.cloud = tmp_path, cloud
        self.roots = roots or [bk.Root(f"recordings={tmp_path / 'recordings'}:free"),
                               bk.Root(f"maps={tmp_path / 'maps'}")]
        kw.setdefault("rate_bps", 0)
        kw.setdefault("git", lambda wt: None)
        self.b = bk.Backup("jetson", self.roots, str(tmp_path / "state"), cloud.url, cloud.token,
                           clock=lambda: self.board[0], **kw)
        self.day = 0

    def write(self, rel, data: bytes, mode=0o644):
        p = self.tmp / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        os.chmod(p, mode)
        t = self.board[0] - 3600                   # settled by the board's clock
        os.utime(p, (t, t))
        return p

    def date(self, day=None) -> str:
        return time.strftime("%Y-%m-%d", time.gmtime(D0 + DAY * (self.day if day is None else day)))

    def step(self, days=1, board_days=None):
        """`days` later by the service; `board_days` (default the same) by the board."""
        self.day += days
        self.svc[0] += DAY * days
        self.board[0] += DAY * (days if board_days is None else board_days)

    def run(self):
        self.b.run(once=True)

    def rows(self) -> dict:
        db = sqlite3.connect(self.tmp / "state" / "ledger.sqlite3")
        try:
            return {r[0]: r[1:] for r in db.execute("SELECT remote, state, sha256, sent_sha FROM files")}
        finally:
            db.close()


def _present(days, rels):
    return {r for r in rels if (days.tmp / r).exists()}


# ---------- bar 1: not early ----------

def test_bar_1_forty_files_are_freed_on_day_30_and_not_before(monkeypatch, tmp_path, cloud):
    d = Days(monkeypatch, tmp_path, cloud)
    rng = random.Random(3801)
    rels = [f"recordings/walk-{i // 10}/f{i}.bin" for i in range(40)]
    for r in rels:
        d.write(r, rng.randbytes(rng.randint(1, 64 * 1024)))
    d.run()                                        # day 0: sent and named
    assert all(s == bk.SENT for s, *_ in d.rows().values())
    freed_on = {}
    for _ in range(40):
        d.step()
        d.run()
        for r in rels:
            if r not in freed_on and not (tmp_path / r).exists():
                freed_on[r] = d.day
    assert min(freed_on.values()) == 30, freed_on
    assert set(freed_on) == set(rels) and max(freed_on.values()) <= 31
    print(f"\nbar 1: 40 files sent day 0; freed on days {sorted(set(freed_on.values()))}")


def test_bar_1_a_board_clock_jumped_60_days_frees_nothing_until_the_service_moves_30(
        monkeypatch, tmp_path, cloud):
    d = Days(monkeypatch, tmp_path, cloud)
    rels = [f"recordings/f{i}.bin" for i in range(5)]
    for r in rels:
        d.write(r, r.encode())
    d.run()
    d.step(1, board_days=61)                       # no RTC, then a wrong time source
    d.run()
    assert _present(d, rels) == set(rels)
    while d.day < 29:
        d.step()
        d.run()
        assert _present(d, rels) == set(rels), d.day
    d.step()                                       # the service's day 30
    d.run()
    assert _present(d, rels) == set()


# ---------- bar 2: only once named ----------

def test_bar_2_nothing_is_freed_while_every_snapshot_fails(monkeypatch, tmp_path, cloud):
    failing = {"mode": None}

    def post(url, token, body):
        if url.endswith("/snapshot") and failing["mode"] == "outage":
            raise bk.Transport("snapshot: 503")
        if url.endswith("/snapshot") and failing["mode"] == "refused":
            raise bk.Refused("422 manifest: refused for the test")
        return bk.http_post(url, token, body)
    d = Days(monkeypatch, tmp_path, cloud, post=post)
    rels = [f"recordings/f{i}.bin" for i in range(10)]
    for r in rels:
        d.write(r, r.encode() * 50)
    d.run()
    while d.day < 24:
        d.step()
        d.run()
    for day in range(25, 36):
        failing["mode"] = "outage" if day < 30 else "refused"
        d.step()
        d.run()
        assert _present(d, rels) == set(rels), day
    assert d.b.ledger.meta("snapshot_date") == d.date(24)
    failing["mode"] = None
    d.step()
    d.run()                                        # day 36: recorded, then freed
    assert _present(d, rels) == set()
    assert d.b.ledger.meta("snapshot_date") == d.date(36)


def test_bar_2_a_changed_file_waits_30_days_from_its_new_version(monkeypatch, tmp_path, cloud):
    d = Days(monkeypatch, tmp_path, cloud)
    d.write("recordings/same.bin", b"same")
    p = d.write("recordings/changed.bin", b"v1")
    d.run()
    for _ in range(9):
        d.step()
        d.run()
    d.step()
    d.write("recordings/changed.bin", b"version two")
    d.run()                                        # day 10: stored and named
    assert d.rows()["recordings/changed.bin"][2] == _sha(b"version two")
    while d.day < 39:
        d.step()
        d.run()
        if d.day >= 30:
            assert not (tmp_path / "recordings/same.bin").exists()
        assert p.exists(), d.day
    d.step()                                       # day 40
    d.run()
    assert not p.exists()
    d.step()
    d.run()                                        # the next manifest marks it
    _, files = cloud.manifest()
    assert files["recordings/changed.bin"] == [_sha(b"version two"), 11, files["recordings/changed.bin"][2],
                                               0o644, "archived"]


def test_bar_2_other_bytes_behind_the_stored_size_and_mtime_are_kept_and_sent_again(
        monkeypatch, tmp_path, cloud):
    d = Days(monkeypatch, tmp_path, cloud)
    p = d.write("recordings/swapped.bin", b"AAAA")
    d.run()
    st = os.stat(p)
    for _ in range(20):
        d.step()
        d.run()
    p.write_bytes(b"BBBB")                         # the same size, the mtime put back
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns))
    while d.day < 30:
        d.step()
        d.run()
    assert p.exists() and p.read_bytes() == b"BBBB"
    state, sha, _sent = d.rows()["recordings/swapped.bin"]
    assert (state, sha) in ((bk.PENDING, None), (bk.SENT, _sha(b"BBBB")))
    d.step()
    d.run()                                        # day 31: the new bytes are stored
    assert _sha(b"BBBB") in cloud.blobs().values()
    assert d.rows()["recordings/swapped.bin"][:2] == (bk.SENT, _sha(b"BBBB"))
    assert p.exists()


# ---------- bar 3: archived ----------

def test_bar_3_a_freed_file_is_archived_in_every_later_manifest_and_never_gone(
        monkeypatch, tmp_path, cloud):
    d = Days(monkeypatch, tmp_path, cloud)
    rng = random.Random(3803)
    want = {}
    for i in range(12):
        data = rng.randbytes(rng.randint(1, 4096))
        p = d.write(f"recordings/w/f{i}.bin", data, mode=0o640 if i % 2 else 0o644)
        st = os.stat(p)
        want[f"recordings/w/f{i}.bin"] = [_sha(data), len(data), st.st_mtime_ns, 0o640 if i % 2 else 0o644]
    d.run()
    while d.day < 30:
        d.step()
        d.run()
    assert _present(d, want) == set()
    for _ in range(10):
        d.step()
        d.run()
        assert all(r[0] == bk.ARCHIVED for k, r in d.rows().items() if k in want)
    later = [d.date(day) for day in range(31, 41)]
    pointers = cloud.pointers()
    assert set(later) <= set(pointers)
    blobs = set(cloud.blobs().values())
    for date in later:
        _, files = cloud.manifest(date)
        assert {k: v for k, v in files.items() if k in want} == {k: v + ["archived"] for k, v in want.items()}
        assert pointers[date]["archived"] == len(want)
    assert {v[0] for v in want.values()} <= blobs
    print(f"\nbar 3: {len(want)} freed files archived in {len(later)} later manifests, blobs held")


def test_bar_3_recreated_with_the_same_bytes_it_is_sent_and_kept_another_30_days(
        monkeypatch, tmp_path, cloud):
    d = Days(monkeypatch, tmp_path, cloud)
    p = d.write("recordings/back.bin", b"back again")
    st = os.stat(p)
    d.run()
    while d.day < 30:
        d.step()
        d.run()
    assert not p.exists()
    d.step()
    p.write_bytes(b"back again")                   # a restore with --archived
    os.chmod(p, 0o644)
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns))
    d.run()
    assert d.rows()["recordings/back.bin"][0] == bk.SENT
    assert "archived" not in cloud.manifest()[1]["recordings/back.bin"]
    while d.day < 60:
        d.step()
        d.run()
        assert p.exists(), d.day
    d.step()
    d.run()
    assert not p.exists()


def test_bar_3_recreated_with_other_bytes_the_manifest_keeps_the_stored_version(
        monkeypatch, tmp_path, cloud):
    hold = {"on": False}

    def put(url, headers, path, rate):
        if hold["on"] and path.endswith("back.bin"):
            raise bk.Transport("put 503")
        return bk.http_put(url, headers, path, rate)
    d = Days(monkeypatch, tmp_path, cloud, put=put)
    p = d.write("recordings/back.bin", b"first")
    d.run()
    while d.day < 30:
        d.step()
        d.run()
    assert not p.exists()
    hold["on"] = True
    d.step()
    d.write("recordings/back.bin", b"second, longer")
    d.run()
    assert d.rows()["recordings/back.bin"][0] == bk.PENDING
    assert cloud.manifest()[1]["recordings/back.bin"][0] == _sha(b"first")
    assert cloud.manifest()[1]["recordings/back.bin"][-1] == "archived"   # still freed (review of F)
    hold["on"] = False
    d.step()
    d.run()
    assert cloud.manifest()[1]["recordings/back.bin"][:2] == [_sha(b"second, longer"), 14]
    assert p.exists()


def test_a_freed_file_whose_blob_the_service_lost_leaves_the_manifest_as_gone(
        monkeypatch, tmp_path, cloud):
    """Forget (3.380.J) frees the blob; the next manifest must not name it,
    or every later snapshot is a 409."""
    d = Days(monkeypatch, tmp_path, cloud)
    d.write("recordings/forgot.bin", b"forget me")
    d.write("recordings/kept.bin", b"keep me")
    d.run()
    while d.day < 30:
        d.step()
        d.run()
    del cloud.s3.objects[bk_key(_sha(b"forget me"))]
    for _ in range(br.FULL_CHECK_DAYS + 1):        # the weekly listing finds it lost
        d.step()
        d.run()
    _, files = cloud.manifest()
    assert "recordings/forgot.bin" not in files
    assert files["recordings/kept.bin"][-1] == "archived"
    assert d.rows()["recordings/forgot.bin"][0] == bk.GONE


def bk_key(sha):
    return f"fleet/jetson/blobs/{sha}"


def test_a_freed_file_keeps_its_place_when_a_copy_of_its_bytes_sends_the_lost_blob_again(
        monkeypatch, tmp_path, cloud):
    """Review of F: two files with the same bytes, one freed. The service
    loses the blob; the copy still on the board sends it again, and the
    freed one stays archived in the manifest."""
    d = Days(monkeypatch, tmp_path, cloud, roots=[bk.Root(f"recordings={tmp_path / 'recordings'}:free=old"),
                                                  bk.Root(f"maps={tmp_path / 'maps'}")])
    d.write("recordings/old/a.bin", b"same bytes")
    d.write("recordings/keep/b.bin", b"same bytes")
    d.run()
    while d.day < 30:
        d.step()
        d.run()
    assert d.rows()["recordings/old/a.bin"][0] == bk.ARCHIVED
    del cloud.s3.objects[bk_key(_sha(b"same bytes"))]
    for _ in range(br.FULL_CHECK_DAYS + 2):
        d.step()
        d.run()
    assert _sha(b"same bytes") in cloud.blobs().values()
    _, files = cloud.manifest()
    assert files["recordings/old/a.bin"] == [_sha(b"same bytes"), 10, files["recordings/old/a.bin"][2],
                                             0o644, "archived"]
    assert d.rows()["recordings/old/a.bin"][0] == bk.ARCHIVED


def test_a_lost_blob_with_no_copy_left_never_brings_the_path_back(monkeypatch, tmp_path, cloud):
    """Review of F: a freed row lost with no copy of its bytes on the board
    (its owner forgot it) stays gone, even when an identical file is stored
    soon after."""
    d = Days(monkeypatch, tmp_path, cloud, roots=[bk.Root(f"recordings={tmp_path / 'recordings'}:free")])
    d.write("recordings/a.bin", b"forgotten bytes")
    d.run()
    while d.day < 30:
        d.step()
        d.run()
    del cloud.s3.objects[bk_key(_sha(b"forgotten bytes"))]
    for _ in range(br.FULL_CHECK_DAYS + 1):
        d.step()
        d.run()
        if d.rows()["recordings/a.bin"][0] == bk.GONE:
            break
    assert d.rows()["recordings/a.bin"][0] == bk.GONE
    d.board[0] += 600
    d.write("recordings/new/copy.bin", b"forgotten bytes")
    d.run()
    assert d.rows()["recordings/new/copy.bin"][0] == bk.SENT
    assert d.rows()["recordings/a.bin"][0] == bk.GONE


def test_every_copy_resend_sets_pending_is_hashed_again_and_still_counts_as_a_copy(
        monkeypatch, tmp_path, cloud):
    """Reviews of F: each file of a lost blob is hashed again before it goes
    up, duplicates included; and a second resend before the copy is stored
    still sees that copy, so the freed row stays archived."""
    d = Days(monkeypatch, tmp_path, cloud)
    led = d.b.ledger
    for name in ("recordings/rot.bin", "recordings/dup.bin", "recordings/old.bin"):
        p = d.write(name, b"AAAA")
        st = os.stat(p)
        led.seen(name, str(p), 4, st.st_mtime_ns)
        led.mark(name, bk.SENT, sha256=_sha(b"AAAA"))
    led.db.execute("UPDATE files SET state=?, archived_at=1 WHERE remote='recordings/old.bin'", (bk.ARCHIVED,))
    led.resend([_sha(b"AAAA")])
    led.resend([_sha(b"AAAA")])                    # again, before the copies are stored
    rows = d.rows()
    assert rows["recordings/old.bin"][0] == bk.ARCHIVED
    for name in ("recordings/rot.bin", "recordings/dup.bin"):
        assert rows[name][0] == bk.PENDING
    hashed = []
    real = bk.sha256_of
    monkeypatch.setattr(bk, "sha256_of", lambda path, **kw: hashed.append(path) or real(path, **kw))
    d.b.send_batch()
    assert {os.path.basename(h) for h in hashed} == {"rot.bin", "dup.bin"}


def test_a_freed_row_kept_for_a_pending_copy_holds_the_snapshot(tmp_path):
    """Review of F: the snapshot waits for the copy rather than taking the
    same 409 every 15 min."""
    led = bk.Ledger(str(tmp_path / "ledger.sqlite3"))
    led.seen("recordings/old.bin", "/x/old.bin", 4, 1)
    led.mark("recordings/old.bin", bk.SENT, sha256=_sha(b"AAAA"))
    led.db.execute("UPDATE files SET state=?, archived_at=1 WHERE remote='recordings/old.bin'", (bk.ARCHIVED,))
    led.seen("recordings/copy.bin", "/x/copy.bin", 4, 2)
    led.set_sha("recordings/copy.bin", _sha(b"AAAA"))   # pending, hashed, not yet stored
    assert led.resend([_sha(b"AAAA")]) == (0, 1)
    assert led.get("recordings/old.bin")[4] == bk.ARCHIVED


def test_a_freed_version_behind_a_newer_file_stays_when_a_copy_sends_its_blob(tmp_path):
    led = bk.Ledger(str(tmp_path / "ledger.sqlite3"))
    led.seen("recordings/old.bin", "/x/old.bin", 4, 1)
    led.mark("recordings/old.bin", bk.SENT, sha256=_sha(b"AAAA"))
    led.db.execute("UPDATE files SET state=?, archived_at=1 WHERE remote='recordings/old.bin'", (bk.ARCHIVED,))
    led.seen("recordings/old.bin", "/x/old.bin", 9, 5)       # a newer file there, not yet sent
    led.seen("recordings/copy.bin", "/x/copy.bin", 4, 2)
    led.mark("recordings/copy.bin", bk.SENT, sha256=_sha(b"AAAA"))
    led.seen("recordings/rej.bin", "/x/rej.bin", 4, 3)
    led.mark("recordings/rej.bin", bk.SENT, sha256=_sha(b"AAAA"))
    led.db.execute("UPDATE files SET state=?, archived_at=1 WHERE remote='recordings/rej.bin'", (bk.REJECTED,))
    # copy.bin set pending (1), old.bin's and rej.bin's freed versions kept (2)
    assert led.resend([_sha(b"AAAA")]) == (1, 3)
    rows = {r[0]: r for r in led.sent_rows()}
    assert rows["recordings/rej.bin"][5] == 1
    assert rows["recordings/old.bin"][1] == _sha(b"AAAA") and rows["recordings/old.bin"][5] == 1


def test_the_snapshot_holds_for_a_pending_copy_of_a_freed_files_lost_blob(monkeypatch, tmp_path, cloud):
    d = Days(monkeypatch, tmp_path, cloud)
    led = d.b.ledger
    led.seen("recordings/old.bin", "/x/old.bin", 4, 1)
    led.mark("recordings/old.bin", bk.SENT, sha256=_sha(b"AAAA"))
    led.db.execute("UPDATE files SET state=?, archived_at=1 WHERE remote='recordings/old.bin'", (bk.ARCHIVED,))
    led.seen("recordings/copy.bin", "/x/copy.bin", 4, 2)
    led.set_sha("recordings/copy.bin", _sha(b"AAAA"))
    led.commit()
    real = d.b.post

    def post(url, token, body):
        if url.endswith("/snapshot"):
            raise bk.Missing([_sha(b"AAAA")])
        return real(url, token, body)
    d.b.post = post
    monkeypatch.setattr(d.b, "put", lambda *a, **kw: None)
    monkeypatch.setattr(d.b, "_presign", lambda blobs: {s: {"have": True} for s, _ in blobs})
    assert d.b.snapshot() is None
    assert led.meta("snapshot_wait_drain") is not None and led.meta("snapshot_retry_at") is None


def test_a_freed_file_whose_only_copy_is_rejected_when_its_blob_is_lost_is_gone_for_good(tmp_path):
    """The trade-off of review round 5: no revival, so a forgotten path
    never comes back; recorded in ENGINEERING's Known gaps."""
    led = bk.Ledger(str(tmp_path / "ledger.sqlite3"))
    led.seen("recordings/old.bin", "/x/old.bin", 4, 1)
    led.mark("recordings/old.bin", bk.SENT, sha256=_sha(b"AAAA"))
    led.db.execute("UPDATE files SET state=?, archived_at=1 WHERE remote='recordings/old.bin'", (bk.ARCHIVED,))
    led.seen("recordings/copy.bin", "/x/copy.bin", 4, 2)
    led.mark("recordings/copy.bin", bk.REJECTED, "S3 refused 5 PUTs", sha256=_sha(b"AAAA"))
    led.resend([_sha(b"AAAA")])
    assert led.get("recordings/old.bin")[4] == bk.GONE
    led.requeue_rejected()
    led.mark("recordings/copy.bin", bk.SENT, sha256=_sha(b"AAAA"))
    assert led.get("recordings/old.bin")[4] == bk.GONE
    assert "recordings/old.bin" not in [r[0] for r in led.sent_rows()]


def test_a_lost_freed_file_back_on_the_board_is_hashed_again(tmp_path):
    led = bk.Ledger(str(tmp_path / "ledger.sqlite3"))
    led.seen("recordings/old.bin", "/x/old.bin", 4, 1)
    led.mark("recordings/old.bin", bk.SENT, sha256=_sha(b"AAAA"))
    led.db.execute("UPDATE files SET state=?, archived_at=1 WHERE remote='recordings/old.bin'", (bk.ARCHIVED,))
    led.resend([_sha(b"AAAA")])
    assert led.get("recordings/old.bin")[4] == bk.GONE
    assert led.seen("recordings/old.bin", "/x/old.bin", 4, 1)
    assert led.pending(10)[0][5] is None                  # no hash: hashed before it goes up
    led.mark_gone(["recordings/old.bin"], "no longer on the board")   # away again, before a hash
    assert led.seen("recordings/old.bin", "/x/old.bin", 4, 1)
    assert led.pending(10)[0][5] is None
    assert list(led.sent_rows()) == []


def test_a_fresh_hash_ends_the_resent_mark(monkeypatch, tmp_path, cloud):
    """Review of F: hashed once after a resend; an outage after that costs
    no second hash."""
    d = Days(monkeypatch, tmp_path, cloud)
    led = d.b.ledger
    p = d.write("recordings/big.bin", b"AAAA")
    led.seen("recordings/big.bin", str(p), 4, os.stat(p).st_mtime_ns)
    led.mark("recordings/big.bin", bk.SENT, sha256=_sha(b"AAAA"))
    led.resend([_sha(b"AAAA")])
    hashed, real = [], bk.sha256_of
    monkeypatch.setattr(bk, "sha256_of", lambda path, **kw: hashed.append(path) or real(path, **kw))
    monkeypatch.setattr(d.b, "_presign", lambda blobs: (_ for _ in ()).throw(bk.Transport("down")))
    for _ in range(2):
        with pytest.raises(bk.Transport):
            d.b.send_batch()
    assert len(hashed) == 1


def test_a_lost_blob_found_by_the_free_pass_is_hashed_again_before_it_is_sent(monkeypatch, tmp_path, cloud):
    """Review of F: bytes changed under the same size and mtime, and the
    blob lost: the new bytes go up under their own hash, not refused."""
    d = Days(monkeypatch, tmp_path, cloud)
    p = d.write("recordings/rot.bin", b"AAAA")
    d.run()
    st = os.stat(p)
    while d.day < 29:
        d.step()
        d.run()
    p.write_bytes(b"BBBB")
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns))
    del cloud.s3.objects[bk_key(_sha(b"AAAA"))]
    d.step()
    d.run()
    d.board[0] += 600
    d.run()
    assert _sha(b"BBBB") in cloud.blobs().values()
    assert d.rows()["recordings/rot.bin"][:2] == (bk.SENT, _sha(b"BBBB")) and p.exists()


def test_a_failed_blob_check_reads_no_file_and_waits(monkeypatch, tmp_path, cloud):
    """Review of F: the check comes before any hashing, and an outage waits
    SNAPSHOT_RETRY_S rather than trying every pass."""
    d = Days(monkeypatch, tmp_path, cloud)
    p = d.write("recordings/f.bin", b"f")
    d.run()
    while d.day < 29:
        d.step()
        d.run()
    d.step()
    calls = []
    real, real_sha = d.b._presign, bk.sha256_of

    def presign(blobs):
        if (_sha(b"f"), 1) in blobs:
            calls.append(1)
            raise bk.Transport("presign 503")
        return real(blobs)

    def sha256_of(path, **kw):
        assert path != str(p), "hashed before the check"
        return real_sha(path, **kw)
    monkeypatch.setattr(d.b, "_presign", presign)
    monkeypatch.setattr(bk, "sha256_of", sha256_of)
    d.run()
    d.board[0] += 60
    d.run()
    assert calls == [1] and p.exists()
    monkeypatch.setattr(d.b, "_presign", real)
    monkeypatch.setattr(bk, "sha256_of", real_sha)
    d.board[0] += bk.SNAPSHOT_RETRY_S
    d.run()
    assert not p.exists()


def test_a_newer_file_that_goes_before_it_is_sent_leaves_the_freed_one_archived(
        monkeypatch, tmp_path, cloud):
    """Review of F: a temp file briefly at a freed file's path must not
    take the freed recording out of later manifests."""
    hold = {"on": False}

    def put(url, headers, path, rate):
        if hold["on"] and path.endswith("frames.bin"):
            raise bk.Transport("put 503")
        return bk.http_put(url, headers, path, rate)
    d = Days(monkeypatch, tmp_path, cloud, put=put)
    p = d.write("recordings/frames.bin", b"the recording")
    d.run()
    while d.day < 30:
        d.step()
        d.run()
    assert not p.exists()
    hold["on"] = True
    d.step()
    d.write("recordings/frames.bin", b"a temp file")
    d.run()
    assert d.rows()["recordings/frames.bin"][0] == bk.PENDING
    p.unlink()
    d.step()
    d.run()
    assert d.rows()["recordings/frames.bin"][:2] == (bk.ARCHIVED, _sha(b"the recording"))
    _, files = cloud.manifest()
    assert files["recordings/frames.bin"][0] == _sha(b"the recording") and files["recordings/frames.bin"][-1] == "archived"


def test_a_restored_file_starts_both_clocks_again(monkeypatch, tmp_path, cloud):
    """Review of F: back from --archived, a board clock jumped ahead alone
    does not free it again."""
    d = Days(monkeypatch, tmp_path, cloud)
    p = d.write("recordings/back.bin", b"back")
    st = os.stat(p)
    d.run()
    while d.day < 30:
        d.step()
        d.run()
    d.step()
    p.write_bytes(b"back")
    os.chmod(p, 0o644)
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns))
    d.run()
    d.step(1, board_days=40)
    d.run()
    d.step()
    d.run()
    assert p.exists()


def test_with_no_root_that_frees_the_pass_reads_no_rows(monkeypatch, tmp_path, cloud):
    d = Days(monkeypatch, tmp_path, cloud, roots=[bk.Root(f"recordings={tmp_path / 'recordings'}")])
    d.write("recordings/f.bin", b"f")
    d.run()
    monkeypatch.setattr(d.b.ledger, "freeable", lambda *a: pytest.fail("rows read with no root that frees"))
    while d.day < 31:
        d.step()
        d.run()
    assert (tmp_path / "recordings/f.bin").exists()


def test_a_blob_lost_between_full_checks_is_never_freed_on_a_snapshots_word(monkeypatch, tmp_path, cloud):
    """Thermos pass on F: the snapshot route trusts the names of the last
    snapshot for up to a week, so the free pass asks the presign route,
    which HEADs each blob, before it frees. A lost blob keeps its file,
    which is sent again at once."""
    d = Days(monkeypatch, tmp_path, cloud)
    p = d.write("recordings/lost.bin", b"lost blob")
    d.write("recordings/held.bin", b"held blob")
    d.run()
    while d.day < 29:
        d.step()
        d.run()
    del cloud.s3.objects[bk_key(_sha(b"lost blob"))]
    d.step()
    d.run()                                        # day 30: the snapshot trusts its names
    assert cloud.snapshots[-1][0] == 200
    assert p.exists() and not (tmp_path / "recordings/held.bin").exists()
    assert d.rows()["recordings/lost.bin"][0] == bk.PENDING
    d.step()
    d.run()
    assert _sha(b"lost blob") in cloud.blobs().values()
    assert p.exists() and d.rows()["recordings/lost.bin"][0] == bk.SENT


def test_the_maps_config_and_nosecrets_roots_refuse_free(tmp_path):
    for spec in ("maps=/srv/picar-maps:free", "config=/etc/systemd/system:only=picar-*,nosecrets,free",
                 "units=/etc/x:nosecrets,free=picar-*", "maps=/m:free=v*"):
        with pytest.raises(ValueError, match="never freed"):
            bk.Root(spec)
    with pytest.raises(SystemExit):
        bk.main(["--root", "maps=/srv/picar-maps:free", "--api", "http://x", "--once"])


def test_state_the_board_reads_back_is_never_freed_by_a_whole_root_free(monkeypatch, tmp_path, cloud, capsys):
    """The orchestrator, 2026-12-13: a 31-day-old stairs or no-go record
    survives `recordings:free`, and the pass says so."""
    d = Days(monkeypatch, tmp_path, cloud)
    kept = [f"recordings/{n}/r.json" for n in ("stairs", "nogo", "inventory", "room-names", "schedules")]
    kept.append("recordings/room-prior.json")
    for r in kept + ["recordings/walk-1/f.bin"]:
        d.write(r, r.encode())
    d.run()
    while d.day < 31:
        d.step()
        d.run()
    assert _present(d, kept) == set(kept)
    assert not (tmp_path / "recordings/walk-1/f.bin").exists()
    err = capsys.readouterr().err
    assert "kept, never freed" in err and "recordings/stairs" in err and "recordings/nogo" in err


# ---------- bar 4: scope ----------

def test_bar_4_only_roots_that_free_and_only_their_globs_lose_files(monkeypatch, tmp_path, cloud):
    roots = [bk.Root(f"recordings={tmp_path / 'recordings'}:free=walk-*,free=demos"),
             bk.Root(f"maps={tmp_path / 'maps'}"),
             bk.Root(f"logs={tmp_path / 'log-archive'}:dotfiles,free"),
             bk.Root(f"config={tmp_path / 'etc'}:only=picar-*,nosecrets")]
    d = Days(monkeypatch, tmp_path, cloud, roots=roots)
    freed = ["recordings/walk-1/a.bin", "recordings/demos/b.bin", "log-archive/x.log.1.gz",
             "log-archive/.hidden.gz"]
    kept = ["recordings/stairs/s.json", "recordings/nogo/n.json", "recordings/room-prior.json",
            "recordings/walk.json", "maps/house.posegraph", "etc/picar-stack.service"]
    for r in freed + kept:
        d.write(r, r.encode())
    d.run()
    while d.day < 31:
        d.step()
        d.run()
    assert _present(d, freed) == set()
    assert _present(d, kept) == set(kept)
    assert {k for k, r in d.rows().items() if r[0] == bk.ARCHIVED} == {
        "recordings/walk-1/a.bin", "recordings/demos/b.bin", "logs/x.log.1.gz", "logs/_hidden.gz"}


def test_bar_4_nothing_outside_a_roots_current_path_is_ever_freed(tmp_path):
    r = bk.Root(f"recordings={tmp_path / 'rec'}:free")
    assert r.frees(str(tmp_path / "rec" / "a" / "b.bin"))
    for outside in (tmp_path / "other" / "b.bin", tmp_path / "rec", tmp_path / "rec-old" / "b.bin",
                    tmp_path / "rec" / ".." / "b.bin"):
        assert not r.frees(str(outside)), outside
    g = bk.Root(f"recordings={tmp_path / 'rec'}:free=walk-*")
    assert g.frees(str(tmp_path / "rec" / "walk-3" / "f.bin"))
    assert not g.frees(str(tmp_path / "rec" / "stairs" / "walk-3"))
    assert not bk.Root(f"maps={tmp_path / 'maps'}").frees(str(tmp_path / "maps" / "m"))
    with pytest.raises(ValueError):
        bk.Root(f"recordings={tmp_path}:free=")


def test_a_directory_that_refuses_the_unlink_keeps_its_files_sent(monkeypatch, tmp_path, cloud):
    if os.geteuid() == 0:
        monkeypatch.setattr(os, "access", lambda path, mode: not str(path).endswith("locked"))
    d = Days(monkeypatch, tmp_path, cloud)
    p = d.write("recordings/locked/f.bin", b"f")
    d.run()
    os.chmod(p.parent, 0o555)
    try:
        while d.day < 31:
            d.step()
            d.run()
        assert p.exists()
        assert d.rows()["recordings/locked/f.bin"][0] == bk.SENT
    finally:
        os.chmod(p.parent, 0o755)


def test_a_row_the_latest_snapshot_does_not_name_is_never_freed(monkeypatch, tmp_path, cloud):
    """Defence in depth: every send resets sent_at, so the age rules alone
    already hold back a version no snapshot has named. The predicate still
    asks that the latest snapshot named that version."""
    d = Days(monkeypatch, tmp_path, cloud)
    d.write("recordings/named.bin", b"n")
    d.write("recordings/unnamed.bin", b"u")
    d.run()
    while d.day < 29:
        d.step()
        d.run()
    d.step()
    monkeypatch.setattr(d.b.ledger, "named", lambda date: (
        bk.Ledger.named(d.b.ledger, date),
        d.b.ledger.db.execute("UPDATE files SET named_sha=NULL WHERE remote='recordings/unnamed.bin'"),
        d.b.ledger.commit()))
    d.run()
    assert not (tmp_path / "recordings/named.bin").exists()
    assert (tmp_path / "recordings/unnamed.bin").exists()


def test_a_free_pass_out_of_budget_carries_on_at_the_next_pass(monkeypatch, tmp_path, cloud):
    d = Days(monkeypatch, tmp_path, cloud)
    rels = [f"recordings/f{i}.bin" for i in range(5)]
    for r in rels:
        d.write(r, r.encode())
    d.run()
    while d.day < 29:
        d.step()
        d.run()
    d.step()
    monkeypatch.setattr(bk, "FREE_BUDGET_S", 0.0)
    d.run()                                        # the snapshot is recorded; no time to free
    assert _present(d, rels) == set(rels) and d.b.ledger.meta("free_due") == "1"
    monkeypatch.setattr(bk, "FREE_BUDGET_S", 60.0)
    d.board[0] += 600                              # ten minutes on, the same snapshot
    d.run()
    assert _present(d, rels) == set() and d.b.ledger.meta("free_due") is None


def test_a_snapshot_older_than_the_window_frees_nothing(monkeypatch, tmp_path, cloud):
    d = Days(monkeypatch, tmp_path, cloud)
    d.write("recordings/f.bin", b"f")
    d.run()
    while d.day < 29:
        d.step()
        d.run()
    d.step()
    monkeypatch.setattr(bk, "FREE_BUDGET_S", 0.0)
    d.run()
    monkeypatch.setattr(bk, "FREE_BUDGET_S", 60.0)
    d.board[0] += bk.FREE_WINDOW_S + 1
    monkeypatch.setattr(d.b, "snapshot_due", lambda: False)   # the next snapshot not taken yet
    d.run()
    assert (tmp_path / "recordings/f.bin").exists()
    assert d.b.ledger.meta("free_due") is None


def test_status_counts_archived(monkeypatch, tmp_path, cloud):
    d = Days(monkeypatch, tmp_path, cloud)
    d.write("recordings/f.bin", b"12345")
    d.run()
    while d.day < 30:
        d.step()
        d.run()
    assert d.b.status()["counts"][bk.ARCHIVED] == {"files": 1, "bytes": 5}


def test_a_ledger_from_h_gains_the_named_columns(tmp_path):
    db = sqlite3.connect(tmp_path / "ledger.sqlite3")
    db.execute("""CREATE TABLE files (remote TEXT PRIMARY KEY, local TEXT NOT NULL, size INTEGER NOT NULL,
        mtime_ns INTEGER NOT NULL, sha256 TEXT, state TEXT NOT NULL, reason TEXT,
        tries INTEGER NOT NULL DEFAULT 0, sent_at REAL, mode INTEGER, sent_sha TEXT, sent_size INTEGER,
        sent_mtime_ns INTEGER, sent_mode INTEGER)""")
    db.execute("INSERT INTO files VALUES ('recordings/a', '/x/a', 1, 1, 'ab', 'sent', NULL, 0, 1.0, 420, "
               "'ab', 1, 1, 420)")
    db.commit()
    db.close()
    led = bk.Ledger(str(tmp_path / "ledger.sqlite3"))
    cols = {r[1] for r in led.db.execute("PRAGMA table_info(files)")}
    assert {"named_sha", "named_first", "archived_at"} <= cols
    led.db.execute("UPDATE files SET state='archived'")   # an archived row with no archived_at
    led.db.commit()
    led.db.close()
    led = bk.Ledger(str(tmp_path / "ledger.sqlite3"))
    assert list(led.sent_rows()) == [("recordings/a", "ab", 1, 1, 420, 1)]
    led.db.execute("UPDATE files SET state='sent', archived_at=NULL")
    led.db.commit()
    assert list(led.sent_rows()) == [("recordings/a", "ab", 1, 1, 420, 0)]


# ---------- bar 5: crash safety ----------

def test_a_crash_between_the_ledger_commit_and_the_unlink_leaves_files_sent(monkeypatch, tmp_path, cloud):
    """The window bar 5's kills rarely hit: rows archived and committed,
    files still on the board. The next scan calls them sent again, and the
    manifest names every one; none is gone."""
    d = Days(monkeypatch, tmp_path, cloud)
    rels = [f"recordings/f{i}.bin" for i in range(5)]
    for r in rels:
        d.write(r, r.encode())
    d.run()
    while d.day < 29:
        d.step()
        d.run()
    d.step()

    class Crash(BaseException):
        pass

    real_unlink, crash = os.unlink, [True]

    def unlink(path):
        if crash[0]:
            raise Crash()
        real_unlink(path)
    monkeypatch.setattr(os, "unlink", unlink)
    with pytest.raises(Crash):
        d.run()
    crash[0] = False
    assert _present(d, rels) == set(rels)
    assert {r[0] for r in d.rows().values()} == {bk.ARCHIVED}
    d.b.ledger.db.close()                          # the restart
    d.b = bk.Backup("jetson", d.roots, str(tmp_path / "state"), cloud.url, cloud.token, rate_bps=0,
                    git=lambda wt: None, clock=lambda: d.board[0])
    snapshots = len(cloud.snapshots)
    d.step()
    d.run()
    assert {r[0] for r in d.rows().values()} == {bk.SENT}
    assert len(cloud.snapshots) == snapshots + 1 and cloud.snapshots[-1][0] == 200
    _, files = cloud.manifest(d.date())
    assert set(files) == set(rels) and all(len(v) == 4 for v in files.values())


def test_bar_5_sigkill_during_free_passes_never_loses_a_file(monkeypatch, tmp_path, cloud):
    """Each round plants files the in-process uploader sends and names under
    a board clock 31 days back (service day 0); then the real uploader runs
    as a process on the real clock, records service day 31 and frees, and
    is killed at a random point once that snapshot is answered (its free
    pass follows at once). After every run: each planted file is on
    the board, or archived with its blob held; none is gone."""
    svc = [D0]
    monkeypatch.setattr(br, "utc_now", lambda: svc[0])
    rec = tmp_path / "recordings"
    roots = [bk.Root(f"recordings={rec}:free")]
    token_file = str(_token_file(tmp_path, cloud.token))
    cmd = [sys.executable, "-m", "tools.jetson.backup", "--board", "jetson",
           "--root", f"recordings={rec}:free", "--state", str(tmp_path / "state"),
           "--api", cloud.url, "--rover-token", token_file, "--settle", "0", "--rate-mbps", "0", "--once"]
    rng = random.Random(3805)
    planted: dict = {}
    kills = rounds = 0
    mid = []                # kills inside a free pass: (files of the round freed by then)

    def check():
        blobs = set(cloud.blobs().values())
        db = sqlite3.connect(tmp_path / "state" / "ledger.sqlite3")
        try:
            rows = {r[0]: r[1:] for r in db.execute("SELECT remote, state, sent_sha FROM files")}
        finally:
            db.close()
        for remote, sha in planted.items():
            state, sent_sha = rows[remote]
            assert state != bk.GONE, remote
            if not (rec / remote.split("/", 1)[1]).exists():
                assert state == bk.ARCHIVED and sent_sha == sha and sha in blobs, remote
        return rows

    while len(mid) < 20 and rounds < 150:
        rounds += 1
        back = time.time() - 31 * DAY
        for i in range(150):
            data = rng.randbytes(rng.randint(32 * 1024, 512 * 1024))
            name = f"r{rounds}/f{i}.bin"
            p = rec / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
            os.utime(p, (back - 3600, back - 3600))
            planted["recordings/" + name] = _sha(data)
        svc[0] = D0
        b = bk.Backup("jetson", roots, str(tmp_path / "state"), cloud.url, cloud.token, rate_bps=0,
                      git=lambda wt: None, clock=lambda: back)
        b.run(once=True)                           # sent and named on service day 0
        b.ledger.set_meta("free_due", None)
        b.ledger.db.close()
        svc[0] = D0 + 31 * DAY
        answered = len(cloud.snapshots)
        p = subprocess.Popen(cmd, cwd=REPO_ROOT, stderr=subprocess.DEVNULL)
        give_up = time.monotonic() + 60
        while len(cloud.snapshots) == answered and p.poll() is None and time.monotonic() < give_up:
            time.sleep(0.002)
        time.sleep(rng.uniform(0.0, 0.15))
        if p.poll() is None:
            p.send_signal(signal.SIGKILL)
            kills += 1
            p.wait()
            gone = sum(not (rec / f"r{rounds}" / f"f{i}.bin").exists() for i in range(150))
            db = sqlite3.connect(tmp_path / "state" / "ledger.sqlite3")
            try:
                meta = dict(db.execute("SELECT key, value FROM meta"))
            finally:
                db.close()
            # The day-31 snapshot recorded and its free pass not finished.
            if meta.get("free_due") == "1" and meta.get("snapshot_date") == "2027-02-04":
                mid.append(gone)
        p.wait()
        check()
    assert len(mid) == 20, f"only {len(mid)} of {kills} kills inside a free pass in {rounds} rounds"
    # To the end: the free pass finishes, then a snapshot names what it freed.
    subprocess.run(cmd, cwd=REPO_ROOT, check=True, timeout=120, stderr=subprocess.DEVNULL)
    led = bk.Ledger(str(tmp_path / "state" / "ledger.sqlite3"))
    led.set_meta("snapshot_at", time.time() - 2 * DAY)
    led.db.close()
    svc[0] = D0 + 32 * DAY
    subprocess.run(cmd, cwd=REPO_ROOT, check=True, timeout=120, stderr=subprocess.DEVNULL)
    rows = check()
    _, files = cloud.manifest(time.strftime("%Y-%m-%d", time.gmtime(svc[0])))
    assert set(files) == set(planted)
    archived = {k for k in planted if rows[k][0] == bk.ARCHIVED}
    assert {k for k, v in files.items() if v[-1] == "archived"} == archived
    assert all(files[k][0] == planted[k] for k in planted)
    print(f"\nbar 5: {kills} SIGKILLs in {rounds} rounds, {len(mid)} inside a free pass "
          f"(round files freed by then: {sorted(mid)}); {len(planted)} files, {len(archived)} freed, "
          f"{len(planted) - len(archived)} on the board, none lost from the manifest")
