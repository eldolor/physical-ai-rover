# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
3.373.C: the collector (`tools/rover/mission_collect.py`, its board half
`mission_board.py`): a record whole in the store with one command, a cut one
marked unfinished and never lost, a running one left alone, a run after a cut
at any point, nothing replaced by less, and the 7-day retention. Made-up
records in tmp_path, an in-memory S3, no network and no board.
"""

import gzip
import hashlib
import io
import json
import os
import subprocess
import sys
import tarfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from robot.identity import TEXT_FORMAT
from tools.rover import mission_board as mb
from tools.rover import mission_collect as mc

MID = "20261224T120000.000001Z-red_backpack"
CUT = "20261224T130000.000001Z-sofa"
DAY = 86400.0


class FakeS3:
    """What the collector asks of S3, one page a listing of two keys."""

    def __init__(self, etag=True):
        self.objects, self.puts, self.fail_after, self.etag = {}, [], None, etag

    def put_object(self, Bucket, Key, Body, ContentMD5):
        import base64
        if self.fail_after is not None and len(self.puts) >= self.fail_after:
            raise ConnectionError("the network went")
        assert base64.b64decode(ContentMD5) == hashlib.md5(Body).digest()
        self.puts.append(Key)
        self.objects[Key] = (bytes(Body), datetime.now(timezone.utc))

    def get_object(self, Bucket, Key):
        if Key not in self.objects:
            e = Exception("no")
            e.response = {"Error": {"Code": "NoSuchKey"}}
            raise e
        return {"Body": io.BytesIO(self.objects[Key][0])}

    def list_objects_v2(self, Bucket, Prefix, ContinuationToken=None):
        keys = sorted(k for k in self.objects if k.startswith(Prefix))
        at = int(ContinuationToken or 0)
        page = {"Contents": [{"Key": k, "Size": len(self.objects[k][0]),
                              "LastModified": self.objects[k][1],
                              "ETag": f'"{hashlib.md5(self.objects[k][0]).hexdigest()}"' if self.etag
                              else '"abc-2"'} for k in keys[at:at + 2]],
                "IsTruncated": at + 2 < len(keys)}
        return {**page, "NextContinuationToken": str(at + 2)} if page["IsTruncated"] else page

    def age(self, days):
        self.objects = {k: (b, t - timedelta(days=days)) for k, (b, t) in self.objects.items()}


def make_record(root, name, end=True, closed=True, body="sim:scaled_house", frames=3, ago=2000.0, **meta):
    d = root / name
    (d / "sensors").mkdir(parents=True)
    t0 = time.time() - ago - 60
    for i in range(frames):
        (d / f"frame-{i:04d}.jpg").write_bytes(b"\xff\xd8" + bytes([i]) * (50 + i))
    (d / "walk.jsonl").write_text("".join(json.dumps({"seq": i}) + "\n" for i in range(frames)))
    rows = [{"kind": "start", "t": t0, "mission_id": name, "job": "find", "body": body}]
    rows += [{"kind": "step", "t": t0 + 1 + i} for i in range(frames)]
    rows += [{"kind": "end", "t": t0 + 30, "outcome": "found"}] if end else []
    (d / "trace.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    (d / "sensors" / "scan.jsonl").write_text('{"usable": true}\n')
    (d / "meta.json").write_text(json.dumps(
        {"kind": "find", "mission_id": name, "report_id": slug(name), "body": body, "started_at": t0,
         "unfinished": not closed, **meta}))
    age(d, ago)
    return d


def slug(name):
    from control.inventory_store import _slug       # the brain's report_id
    return _slug(name)


def age(d, seconds):
    at = time.time() - seconds
    for p in d.rglob("*"):
        if p.is_file():
            os.utime(p, (at, at))


def log_line(t, logger, mission, message):
    return TEXT_FORMAT % {"created": t, "levelname": "INFO", "name": logger,
                          "mission_id": mission, "message": message} + "\n"


@pytest.fixture
def board(tmp_path, monkeypatch):
    """A made-up source: one whole record, one cut one, a log, a report."""
    root = tmp_path / "recordings" / "missions"
    whole = make_record(root, MID)
    make_record(root, CUT, end=False, closed=False)
    t = json.loads((whole / "meta.json").read_text())["started_at"]
    log = tmp_path / "stack.log"
    log.write_text(log_line(t + 1, "robot.server", MID, "a refusal")
                   + log_line(t + 2, "control.mission_runner", MID, "boom")
                   + "Traceback (most recent call last):\n  File \"x.py\", line 1\nValueError: no\n"
                   + "  robot  http://127.0.0.1:8000\n".lstrip()
                   + log_line(t + 3, "control.mission_runner", CUT, "another mission's")
                   + "Traceback (most recent call last):\n"
                   + log_line(t + 4, "robot.server", "-", "no mission's"))
    saw = tmp_path / "recordings" / "what-i-saw" / slug(MID)
    (saw / "thumbs").mkdir(parents=True)
    (saw / "report.json").write_text("{}")
    (saw / "thumbs" / "1.jpg").write_bytes(b"\xff\xd8t")
    age(saw, 1900)
    # No brain of another session on this machine reaches these tests.
    monkeypatch.setattr(mc.Source, "command", fake_command)
    return type("B", (), {"root": root, "log": log, "saw": saw, "t": t, "tmp": tmp_path,
                          "source": mc.Source(root, logs=[str(log)], archive=str(tmp_path / "archive"))})


def fake_command(self, verb, **more):
    """The real board half as its own process, with no live brain to find."""
    ask = json.dumps({**self.ask, **more, "verb": verb})
    live = json.dumps(self.ask.get("live", []))
    return [sys.executable, "-c", Path(mb.__file__).read_text().replace(
        'if __name__ == "__main__":', f"brains = lambda *a, **k: {live}\nif __name__ == '__main__':"), ask]


def s3():
    fake = FakeS3()
    return fake, mc.S3Records("a-bucket", client=fake)


def run(board, store, ids=None):
    with mc.staging_dir(board.tmp / "staging") as staging:
        return mc.collect(board.source, store, staging, ids, say=lambda *_: None)


def tree(d):
    return {p.relative_to(d).as_posix(): p.read_bytes() for p in Path(d).rglob("*") if p.is_file()}


def held(fake, name):
    return {k.split("/", 2)[2]: b for k, (b, _) in fake.objects.items() if k.startswith(f"missions/{name}/")}


@pytest.mark.parametrize("kind", ["bucket", "directory"])
def test_a_whole_record_arrives_whole_with_its_sidecars(board, kind):
    fake, store = s3()
    if kind == "directory":
        store = mc.DirRecords(board.tmp / "store")
    got = run(board, store, [MID])[MID]
    there = held(fake, MID) if kind == "bucket" else tree(board.tmp / "store" / MID)
    manifest = json.loads(there.pop("collected.json"))
    raw = tree(board.root / MID)
    assert {k: v for k, v in there.items() if not k.startswith(mc.EXTRA)} == raw
    assert (got["files"], got["bytes"]) == (len(there), sum(map(len, there.values())))
    assert (manifest["files"], manifest["bytes"]) == (got["files"], got["bytes"])
    assert manifest["state"] == "finished" and manifest["unfinished"] is False
    assert there["what-i-saw/thumbs/1.jpg"] == b"\xff\xd8t"
    log = there["logs/process.log"].decode()
    assert log.splitlines() == board.log.read_text().splitlines()[:5]       # both servers', the traceback
    assert manifest["notes"]["motor_log"] == "a simulated body"
    assert not list((board.tmp / "staging").glob("*.part"))                 # no frame left on the desktop


def test_a_record_cut_by_a_restart_is_marked_and_kept(board):
    fake, store = s3()
    got = run(board, store)
    m = json.loads(held(fake, CUT)["collected.json"])
    assert got[CUT]["unfinished"] is True and m["unfinished"] is True
    assert (m["state"], m["why"]) == ("cut", "no end row")
    assert mc.is_whole(store, CUT) and (board.root / CUT / "meta.json").is_file()
    assert got[MID]["unfinished"] is False


def test_a_meta_the_kill_cut_is_still_taken_with_its_log(board):
    (board.root / CUT / "meta.json").write_text('{"kind": "fi')
    age(board.root / CUT, 600)
    report = board.tmp / "recordings" / "what-i-saw" / slug(CUT)
    report.mkdir()
    (report / "report.json").write_text("{}")
    fake, store = s3()
    run(board, store, [CUT])
    assert "what-i-saw/report.json" in held(fake, CUT)              # found with no report_id to read
    m = json.loads(held(fake, CUT)["collected.json"])
    assert (m["state"], m["unfinished"], m["started_at"]) == ("cut", True, pytest.approx(board.t, abs=5))
    assert b"another mission's" in held(fake, CUT)["logs/process.log"]


# ---------- running or cut ----------

@pytest.mark.parametrize("live, quiet, state", [
    ("before", 600, "running"),         # its own brain, held or silent
    ("after", 600, "cut"),              # the brain the restart started
    ("none", 600, "cut"),
    ("none", 20, "running"),            # written just now by something
    ("after", 20, "running"),           # a clock that stepped: the start time lies
], ids=["owner-alive", "restarted", "no-brain", "written-now", "clock-stepped"])
def test_a_running_mission_is_told_from_a_cut_one(tmp_path, live, quiet, state):
    d = make_record(tmp_path, CUT, end=False, closed=False, ago=600)
    age(d, quiet)
    started = json.loads((d / "meta.json").read_text())["started_at"]
    starts = {"before": [started - 100], "after": [started + 60], "none": []}[live]
    assert mb.state_of(d, mb.files_of(d)[0], starts)["state"] == state


def test_a_running_record_is_not_touched(board):
    fake, store = s3()
    before = tree(board.root / CUT)
    board.source.ask["live"] = [0.0]
    got = run(board, store, [CUT])
    assert "running, left alone" in got[CUT]["error"]
    with pytest.raises(mc.CollectError, match="left alone"):       # and not by the pull itself
        (board.tmp / "x").mkdir()
        board.source.pull(CUT, board.tmp / "x")
    assert not fake.objects and tree(board.root / CUT) == before
    assert "left" in run(board, store)[CUT]                         # under --all it is no failure


def test_a_finished_record_settles_first(board):
    age(board.root / MID, 5)
    fake, store = s3()
    assert "settling" in run(board, store, [MID])[MID]["error"] and not fake.objects


@pytest.mark.parametrize("end, closed, meta, state, unfinished", [
    (True, True, {}, "finished", False),
    (False, True, {}, "finished", True),
    (True, False, {}, "cut", True),
    (False, True, {"start_failed": "no"}, "start_failed", True),
], ids=["whole", "closed-without-end", "end-without-close", "start-failed"])
def test_no_end_row_or_no_close_reads_unfinished(tmp_path, end, closed, meta, state, unfinished):
    d = make_record(tmp_path, MID, end=end, closed=closed, **meta)
    got = mb.state_of(d, mb.files_of(d)[0], [])
    assert (got["state"], got["unfinished"]) == (state, unfinished)


def fake_proc(tmp_path, cwd, env=b"", argv=b"python\0-m\0uvicorn\0control.brain_server:app\0"):
    proc = tmp_path / "proc"
    (proc / "77").mkdir(parents=True)
    (proc / "uptime").write_text("1000.0 1.0")
    (proc / "77" / "cmdline").write_bytes(argv)
    ticks = 400 * os.sysconf("SC_CLK_TCK")
    (proc / "77" / "stat").write_text("77 (py (x) y) " + " ".join(["0"] * 19) + f" {ticks} 0")
    (proc / "77" / "environ").write_bytes(env)
    (proc / "77" / "cwd").symlink_to(cwd)
    return str(proc)


def test_a_brain_is_found_with_its_start_and_its_records(tmp_path):
    cwd = tmp_path / "checkout"
    (cwd / "config").mkdir(parents=True)
    (cwd / "config" / "robot.yaml").write_text("brain:\n  mission_record_dir: recordings/missions\n")
    proc = fake_proc(tmp_path, cwd)
    assert mb.brains(str(cwd / "recordings/missions"), proc, now=5000.0) == [pytest.approx(4400.0)]
    assert mb.brains(str(tmp_path / "elsewhere"), proc, now=5000.0) == []
    (Path(proc) / "77" / "environ").write_bytes(b"A=1\0MISSION_RECORD_DIR=/data/m\0")
    assert len(mb.brains("/data/m", proc)) == 1
    (Path(proc) / "77" / "cwd").unlink()                    # unreadable: it counts
    assert len(mb.brains(str(tmp_path / "elsewhere"), proc)) == 1
    assert mb.brains("/x", str(tmp_path / "nothing")) == [0.0]


# ---------- again, after a cut at any point ----------

def test_a_second_run_sends_nothing(board):
    fake, store = s3()
    run(board, store)
    puts, before = len(fake.puts), dict(fake.objects)
    got = run(board, store)
    assert len(fake.puts) == puts and fake.objects == before
    assert all(r["sent"] == 0 and r["already"] for r in got.values())


def test_a_cut_after_any_put_is_not_whole_and_the_next_run_finishes(board):
    fake, store = s3()
    run(board, store, [MID])
    total, want = len(fake.puts), held(fake, MID)
    want.pop("collected.json")
    for n in range(total):
        fake, store = s3()
        fake.fail_after = n
        assert "error" in run(board, store, [MID])[MID]
        assert not mc.is_whole(store, MID), n
        assert "collected.json" not in held(fake, MID), n
        fake.fail_after = None
        got = run(board, store, [MID])[MID]
        assert mc.is_whole(store, MID)
        assert got["sent"] == total - 1 - n and len(fake.puts) == total     # no file sent twice
        assert {k: v for k, v in held(fake, MID).items() if k != "collected.json"} == want


def test_a_pull_cut_at_any_block_is_thrown_away(board, monkeypatch):
    out = subprocess.run(board.source.command("pull", name=MID), capture_output=True).stdout
    with tarfile.open(fileobj=io.BytesIO(out)) as tar:
        last = tar.getmember("manifest.json")
    whole_from = last.offset_data + last.size
    for cut in [*range(0, whole_from, 512 * 3), whole_from - 1]:
        (board.tmp / "cut.tar").write_bytes(out[:cut])
        for code in (0, 255):
            monkeypatch.setattr(mc.Source, "command", lambda self, verb, **m: [
                sys.executable, "-c",
                f"import sys;sys.stdout.buffer.write(open({str(board.tmp / 'cut.tar')!r},'rb').read());sys.exit({code})"])
            into = board.tmp / f"p{cut}-{code}"
            into.mkdir()
            with pytest.raises(mc.CollectError):
                board.source.pull(MID, into)


def test_a_file_that_arrives_changed_is_refused(board, monkeypatch):
    out = subprocess.run(board.source.command("pull", name=MID), capture_output=True).stdout
    frame = (board.root / MID / "frame-0001.jpg").read_bytes()
    assert out.count(frame) == 1
    (board.tmp / "bad.tar").write_bytes(out.replace(frame, frame[:-1] + b"X"))
    monkeypatch.setattr(mc.Source, "command", lambda self, verb, **m: ["cat", str(board.tmp / "bad.tar")])
    (board.tmp / "p").mkdir()
    with pytest.raises(mc.CollectError, match="files arrived"):
        board.source.pull(MID, board.tmp / "p")


@pytest.mark.parametrize("name", ["record/../../x", "/etc/x", "record/.hidden", "other/x", "record//x"])
def test_an_entry_that_would_land_elsewhere_is_refused(board, monkeypatch, name):
    buf = io.BytesIO()
    body = json.dumps({"record": {name.removeprefix("record/"): [1, hashlib.sha256(b"x").hexdigest()]},
                       "extra": {}, "changed": False}).encode()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        for entry, data in ((name, b"x"), ("manifest.json", body)):
            info = tarfile.TarInfo(entry)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    (board.tmp / "evil.tar").write_bytes(buf.getvalue())
    monkeypatch.setattr(mc.Source, "command", lambda self, verb, **m: ["cat", str(board.tmp / "evil.tar")])
    into = board.tmp / "p"
    into.mkdir()
    before = sorted(board.tmp.rglob("*"))
    with pytest.raises(mc.CollectError, match="a file name no record has"):
        board.source.pull(MID, into)
    assert sorted(p for p in board.tmp.rglob("*") if p.name != ".stderr") == before
    assert [p.name for p in into.rglob("*") if p.is_file()] == [".stderr"]


def test_a_record_that_changes_while_it_is_read_is_not_taken(board, monkeypatch):
    real = mb.files_of
    calls = []

    def files_of(d, reserved=()):
        calls.append(d)
        if len(calls) == 2:
            with open(os.path.join(str(board.root / MID), "trace.jsonl"), "a") as f:
                f.write("{}\n")
        return real(d, reserved)
    monkeypatch.setattr(mb, "files_of", files_of)
    monkeypatch.setattr(mb, "brains", lambda *a, **k: [])
    out = io.BytesIO()
    mb.cmd_pull(mb.places({"root": str(board.root), "saw": str(board.tmp / "none")}), {"name": MID}, out)
    with tarfile.open(fileobj=io.BytesIO(out.getvalue())) as tar:
        assert json.load(tar.extractfile("manifest.json"))["changed"] is True
    (board.tmp / "changed.tar").write_bytes(out.getvalue())
    monkeypatch.setattr(mc.Source, "command", lambda self, verb, **m: ["cat", str(board.tmp / "changed.tar")])
    (board.tmp / "p").mkdir()
    with pytest.raises(mc.CollectError, match="changed while it was read"):
        board.source.pull(MID, board.tmp / "p")


# ---------- nothing replaced by less ----------

@pytest.mark.parametrize("less", ["a frame gone", "a file shorter"])
def test_a_source_that_holds_less_sends_nothing(board, less):
    fake, store = s3()
    run(board, store, [MID])
    before, puts = dict(fake.objects), len(fake.puts)
    if less == "a frame gone":
        (board.root / MID / "frame-0002.jpg").unlink()
    else:
        p = board.root / MID / "trace.jsonl"
        p.write_bytes(p.read_bytes()[:-20])
        (board.root / MID / "frame-0009.jpg").write_bytes(b"new")       # more files, more bytes
    age(board.root / MID, 1500)
    got = run(board, store, [MID])[MID]
    assert "holds more than the source" in got["error"]
    assert fake.objects == before and len(fake.puts) == puts


def test_a_half_sent_record_is_not_finished_from_less(board):
    fake, store = s3()
    fake.fail_after = 4
    run(board, store, [MID])
    fake.fail_after = None
    gone = next(k for k in held(fake, MID) if not k.startswith(mc.EXTRA))
    (board.root / MID / gone).unlink()
    age(board.root / MID, 1500)
    assert "holds more" in run(board, store, [MID])[MID]["error"]
    assert "collected.json" not in held(fake, MID)


def test_a_record_that_grew_is_sent_again_and_the_retention_starts_over(board):
    fake, store = s3()
    run(board, store, [MID])
    first = mc.manifest_of(store, MID)["verified_at"]
    with open(board.root / MID / "robot.jsonl", "a") as f:
        f.write('{"reason": "late"}\n')
    age(board.root / MID, 1500)
    time.sleep(0.01)
    got = run(board, store, [MID])[MID]
    assert got["sent"] == 1 and mc.manifest_of(store, MID)["verified_at"] > first
    assert "robot.jsonl" in held(fake, MID)


def test_a_touched_record_is_checked_and_keeps_its_date(board):
    fake, store = s3()
    run(board, store, [MID])
    first = mc.manifest_of(store, MID)["verified_at"]
    age(board.root / MID, 1500)
    assert run(board, store, [MID])[MID]["sent"] == 0
    assert mc.manifest_of(store, MID)["verified_at"] == first
    assert run(board, store, [MID])[MID]["already"]


def test_a_log_rotated_away_does_not_shrink_the_stores(board):
    fake, store = s3()
    run(board, store, [MID])
    log = held(fake, MID)["logs/process.log"]
    with open(board.root / MID / "robot.jsonl", "a") as f:
        f.write("{}\n")
    age(board.root / MID, 1500)
    board.log.write_text("")
    for p in sorted(board.saw.rglob("*"), reverse=True):
        p.unlink() if p.is_file() else p.rmdir()
    got = run(board, store, [MID])[MID]
    assert got["kept"] == 3 and held(fake, MID)["logs/process.log"] == log
    assert mc.is_whole(store, MID) and "what-i-saw/report.json" in mc.manifest_of(store, MID)["extra"]


def test_the_labs_later_files_are_left_alone(board):
    fake, store = s3()
    run(board, store, [MID])
    store.put(MID, "eval.json", b"{}")
    store.put(MID, "replay-tiered.json", b"{}")
    assert run(board, store, [MID])[MID]["already"]
    assert "eval.json" not in mc.manifest_of(store, MID)["record"]


@pytest.mark.parametrize("name", ["eval.json", "replay-tiered.json", "judge-some-model.json"])
def test_the_labs_results_beside_the_source_never_replace_the_stores(board, name):
    fake, store = s3()
    run(board, store, [MID])
    store.put(MID, name, b'{"score": 71}')
    (board.root / MID / name).write_text("{}")
    age(board.root / MID, 1500)
    run(board, store, [MID])
    assert held(fake, MID)[name] == b'{"score": 71}' and mc.manifest_of(store, MID)["skipped"] == [name]
    # Its only copy may be this one, so the record stays.
    fake.age(8)
    assert "files the bucket does not" in mc.prune(board.source, store, say=lambda *_: None)[MID]


def test_a_store_that_lost_a_file_is_not_whole_and_is_mended(board):
    fake, store = s3()
    run(board, store, [MID])
    del fake.objects[f"missions/{MID}/frame-0001.jpg"]
    assert not mc.is_whole(store, MID)
    assert run(board, store, [MID])[MID]["sent"] == 1 and mc.is_whole(store, MID)


def test_a_store_that_drops_a_put_is_caught(board, monkeypatch):
    fake, store = s3()
    real = fake.put_object
    monkeypatch.setattr(fake, "put_object", lambda **k: None if k["Key"].endswith("walk.jsonl") else real(**k))
    assert "not whole" in run(board, store, [MID])[MID]["error"]
    assert mc.manifest_of(store, MID) is None


def test_a_listing_without_md5s_sends_again_rather_than_trust(board):
    fake, store = s3()
    fake.etag = False
    fake.fail_after = 3
    run(board, store, [MID])
    fake.fail_after = None
    got = run(board, store, [MID])[MID]
    assert got["sent"] == got["files"] and mc.is_whole(store, MID)


# ---------- the parts beside the record ----------

def test_a_part_that_lands_late_is_sent_by_the_next_run(board):
    """Both reviewers' first finding: only the record's own files were compared."""
    fake, store = s3()
    run(board, store, [MID])
    (board.saw / "debrief.json").write_text("{}")
    got = run(board, store, [MID])[MID]
    assert got["sent"] == 1 and "what-i-saw/debrief.json" in held(fake, MID)
    assert run(board, store, [MID])[MID]["already"]


def test_a_first_run_told_of_no_log_is_mended_by_the_next(board):
    fake, store = s3()
    logs = board.source.ask.pop("logs")
    run(board, store, [MID])
    assert "logs/process.log" not in held(fake, MID)
    board.source.ask["logs"] = logs
    assert run(board, store, [MID])[MID]["sent"] == 1 and "logs/process.log" in held(fake, MID)


def test_a_line_logged_after_an_early_collect_is_not_lost(board):
    age(board.root / MID, 100)
    end = time.time() - 100
    trace = board.root / MID / "trace.jsonl"
    rows = [json.loads(x) for x in trace.read_text().splitlines()]
    rows[-1]["t"] = end
    trace.write_text("".join(json.dumps(x) + "\n" for x in rows))
    age(board.root / MID, 100)
    fake, store = s3()
    run(board, store, [MID])
    puts = len(fake.puts)
    with open(board.log, "a") as f:
        f.write(log_line(end + 90, "control.mission_runner", MID, "a late confirmation"))
    assert run(board, store, [MID])[MID]["sent"] == 1
    assert b"a late confirmation" in held(fake, MID)["logs/process.log"]
    puts = len(fake.puts)
    assert run(board, store, [MID])[MID]["sent"] == 0 and len(fake.puts) == puts    # nor rewritten for nothing


def test_a_log_segment_a_power_cut_left_half_does_not_block_a_record(board):
    arch = board.tmp / "archive"
    arch.mkdir()
    whole = gzip.compress((log_line(board.t + 1, "robot.server", MID, "kept") * 5000).encode())
    (arch / "stack.log-20261224-1.gz").write_bytes(whole[:len(whole) // 2])
    (arch / "stack.log-20261224-2.gz").write_bytes(b"not gzip")
    fake, store = s3()
    assert "error" not in run(board, store, [MID])[MID]
    assert mc.manifest_of(store, MID)["notes"]["log_segments_cut"] == [
        "stack.log-20261224-1.gz", "stack.log-20261224-2.gz"]
    assert b"a refusal" in held(fake, MID)["logs/process.log"]       # the live log is still read


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads everything")
def test_a_log_that_cannot_be_opened_is_not_taken_as_none(board):
    fake, store = s3()
    board.log.chmod(0)
    try:
        assert "PermissionError" in run(board, store, [MID])[MID]["error"] and not fake.objects
    finally:
        board.log.chmod(0o644)
    assert run(board, store, [MID])[MID]["sent"] and "logs/process.log" in held(fake, MID)


@pytest.mark.parametrize("target", ["red backpack", "red, backpack"], ids=["two-words", "comma"])
def test_a_report_is_found_by_the_name_the_brain_gives_it(tmp_path, target):
    """The brain slugs the id as typed; the record holds it cleaned."""
    from robot.identity import clean_mission_id
    raw = "20261224T120000.000001Z-" + target
    (tmp_path / slug(raw)).mkdir()
    state = {"mission_id": clean_mission_id(raw), "report_id": None}
    assert mb.report_dir({"saw": str(tmp_path)}, "x", state) == str(tmp_path / slug(raw))


def test_a_cut_records_motor_rows_go_on_past_its_last_step(board):
    m = json.loads((board.root / CUT / "meta.json").read_text())
    (board.root / CUT / "meta.json").write_text(json.dumps({**m, "body": "hardware"}))
    age(board.root / CUT, 1000)                  # the robot server's last scan, long after the last step
    flog = board.tmp / "frames"
    flog.mkdir()
    late = time.time() - 1200
    (flog / "frames-1.jsonl").write_text(json.dumps({"seq": 1, "wall": late}) + "\n")
    board.source.ask["frame_log"] = str(flog)
    fake, store = s3()
    run(board, store, [CUT])
    assert b'"seq": 1' in held(fake, CUT)["logs/motor.jsonl"]


def test_the_log_is_read_through_its_rotated_segments(tmp_path):
    arch = tmp_path / "log-archive"
    arch.mkdir()
    live = tmp_path / ".vision-picar-tunnel.log"
    now = time.time()
    for i, (t, mid) in enumerate([(now - 9 * DAY, "old"), (now - 700, "m"), (now - 500, "m")]):
        p = arch / f".vision-picar-tunnel.log-2026122{i}-1{i}.gz"
        with gzip.open(p, "wt") as f:
            f.write(log_line(t, "robot.server", mid, f"segment {i}"))
        os.utime(p, (t, t))
    live.write_text(log_line(now - 100, "control.brain_server", "m", "live")
                    + json.dumps({"t": now, "logger": "robot.server", "msg": "json", "mission_id": "m"}) + "\n")
    paths = mb.log_files({"logs": [str(live)], "archive": str(arch)}, now - 800)
    assert [os.path.basename(p)[-2:] for p in paths] == ["gz", "gz", "og"]
    text = "".join(mb.log_lines(paths, "m", now))
    assert [w in text for w in ("segment 0", "segment 1", "segment 2", "live", "json")] == \
        [False, True, True, True, True]


def test_the_motor_log_is_cut_to_the_mission_on_a_rover_only(board):
    d = board.root / "20261224T140000.000001Z-bed"
    make_record(board.root, d.name, body="hardware")
    m = json.loads((d / "meta.json").read_text())
    flog = board.tmp / "frames"
    flog.mkdir()
    walls = [m["started_at"] - 1, m["started_at"], m["started_at"] + 30, m["started_at"] + 31]
    (flog / "frames-20261224T000000Z-9.jsonl").write_text(
        "".join(json.dumps({"seq": i, "wall": w}) + "\n" for i, w in enumerate(walls)) + '{"wall": 1')
    board.source.ask["frame_log"] = str(flog)
    fake, store = s3()
    run(board, store)
    rows = [json.loads(x) for x in held(fake, d.name)["logs/motor.jsonl"].splitlines()]
    assert [r["seq"] for r in rows] == [1, 2]
    assert "logs/motor.jsonl" not in held(fake, MID)


def test_links_and_odd_names_are_named_and_never_followed(board):
    (board.root / MID / "sensors" / "x.json").symlink_to("/etc/hostname")
    (board.root / MID / ".tmp").write_text("x")
    (board.root / "linked").symlink_to(board.root / MID)
    fake, store = s3()
    got = run(board, store)
    assert "linked" not in got or "error" in got["linked"]
    assert mc.manifest_of(store, MID)["skipped"] == [".tmp", "sensors/x.json"]
    assert not any("x.json" in k or ".tmp" in k for k in fake.objects)


def test_the_boards_places_come_from_the_unit(monkeypatch):
    shown = ("WorkingDirectory=/home/picar/vision-picar-service\n"
             'Environment=LOCAL_VLM_URL=http://x "BATTERY_POWEROFF_CMD=systemctl poweroff" ROBOT_FRAME_LOG=/f\n')
    monkeypatch.setattr(mb.subprocess, "run", lambda *a, **k: type("R", (), {"stdout": shown}))
    got = mb.places({"stack": True})
    assert got["root"] == "/home/picar/vision-picar-service/recordings/missions"
    assert got["saw"] == "/home/picar/vision-picar-service/recordings/what-i-saw"
    assert got["frame_log"] == "/f" and got["logs"][0].endswith("/.vision-picar-tunnel.log")


def test_both_servers_start_from_one_directory_on_the_board():
    """3.373.B's open point: the relative default is one directory for both."""
    top = Path(__file__).resolve().parents[1]
    unit = (top / "tools/jetson/systemd/picar-stack.service").read_text()
    script = (top / "service/tunnel/run.sh").read_text()
    assert "WorkingDirectory=/home/picar/vision-picar-service" in unit
    assert "MISSION_RECORD_DIR" not in unit + script
    body = script[script.index('cd "$ROOT"') + 10:]
    assert "robot.server:app" in body and "control.brain_server:app" in body
    assert not [x for x in body.splitlines() if x.strip().startswith(("cd ", "pushd "))]


# ---------- a source that is not as expected ----------

def test_no_missions_directory_is_an_error_never_none(tmp_path, capsys):
    for argv in (["list"], ["collect", "--all", "--staging", str(tmp_path / "s")], ["prune"]):
        to = [] if argv == ["list"] else ["--to", str(tmp_path / "t")]
        assert mc.main([*argv, "--source", str(tmp_path / "typo"), *to]) == 1
        assert "no missions directory" in capsys.readouterr().err


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads everything")
def test_a_record_that_cannot_be_read_is_said(board):
    fake, store = s3()
    (board.root / MID / "sensors").chmod(0)
    try:
        got = run(board, store)
        assert "cannot be read" in got[MID]["error"] and "error" not in got[CUT]
        assert mc.prune(board.source, store, say=lambda *_: None)[MID] == "stays: unreadable"
    finally:
        (board.root / MID / "sensors").chmod(0o755)


def test_an_empty_record_fails_no_run(board):
    (board.root / "20261224T150000.000001Z-bed").mkdir()
    fake, store = s3()
    got = run(board, store)["20261224T150000.000001Z-bed"]
    assert "empty, left alone" in got["left"]


def test_a_relative_path_is_from_where_it_was_typed(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    ask = mc.Source("missions", saw="saw", frame_log="frames").ask
    assert (ask["saw"], ask["frame_log"]) == (str(tmp_path / "saw"), str(tmp_path / "frames"))


def test_the_board_answers_only_under_the_lock(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("PICAR_BOARD_LOCK_DIR", str(tmp_path))
    owner = tmp_path / ".picar-board.owner"
    ask = {"stack": True, "root": str(tmp_path), "verb": "hashes", "name": MID, "token": "abc"}
    soon, past = (datetime.now(timezone.utc) + timedelta(minutes=m) for m in (5, -5))
    for line in ("", f"x, until {soon.isoformat()}, token other", f"x, until {past.isoformat()}, token abc"):
        owner.write_text(line + "\n")
        assert mb.main([json.dumps(ask)]) == mb.REFUSED
        assert "lock is not held" in capsys.readouterr().err
    owner.write_text(f"x, until {soon.isoformat()}, token abc\n")
    assert mb.main([json.dumps(ask)]) == mb.REFUSED
    assert "no such record" in capsys.readouterr().err


# ---------- the retention ----------

def test_prune_deletes_only_after_seven_days_and_only_when_asked(board):
    fake, store = s3()
    run(board, store)
    now = time.time()
    say = lambda *_: None       # noqa: E731
    early = mc.prune(board.source, store, delete=True, now=now + 6.9 * DAY, say=say)
    assert early == {MID: "stays: verified 6.9 days ago, kept for 7", CUT: "stays: unfinished, never deleted"}
    dry = mc.prune(board.source, store, now=now + 7.1 * DAY, say=say)
    assert dry[MID] == "may go" and (board.root / MID).is_dir()
    done = mc.prune(board.source, store, delete=True, now=now + 7.1 * DAY, say=say)
    assert done == {MID: "deleted", CUT: early[CUT]}
    assert [p.name for p in board.root.iterdir()] == [CUT]
    assert mc.is_whole(store, MID) and mc.is_whole(store, CUT)
    assert board.saw.is_dir()                                       # the twin's copy is not the record's


@pytest.mark.parametrize("what", ["never collected", "bucket lost a file", "board file changed",
                                  "a file the bucket lacks", "running", "bucket's date is newer",
                                  "a report that landed late"])
def test_prune_keeps_what_is_not_certain(board, what):
    fake, store = s3()
    now = time.time() + 30 * DAY
    if what != "never collected":
        run(board, store, [MID])
    d = board.root / MID
    if what == "bucket lost a file":
        del fake.objects[f"missions/{MID}/frame-0001.jpg"]
    elif what == "board file changed":
        st = (d / "frame-0001.jpg").stat()
        (d / "frame-0001.jpg").write_bytes(b"Z" * st.st_size)
        os.utime(d / "frame-0001.jpg", ns=(st.st_atime_ns, st.st_mtime_ns))
    elif what == "a file the bucket lacks":
        (d / ".odd").write_text("x")
    elif what == "running":
        meta = json.dumps({"unfinished": True}).encode()
        (d / "meta.json").write_bytes(meta)
    elif what == "bucket's date is newer":
        fake.age(-29)
    elif what == "a report that landed late":
        (board.saw / "debrief.json").write_text("{}")
    board.source.ask["live"] = [0.0] if what == "running" else []
    before = tree(d)
    got = mc.prune(board.source, store, delete=True, now=now, say=lambda *_: None)
    assert got[MID].startswith("stays: ") and tree(d) == before
    says = {"never collected": "not in the store", "bucket lost a file": "not whole",
            "board file changed": "not the ones", "a file the bucket lacks": "holds files",
            "running": "running", "bucket's date is newer": "kept for 7",
            "a report that landed late": "collect it again"}
    assert says[what] in got[MID]


def test_a_second_look_at_the_same_files_does_not_start_the_seven_days_over(board):
    fake, store = s3()
    run(board, store, [MID])
    fake.age(8)
    m = mc.manifest_of(store, MID)
    # As a first collect inside the 900 s left it, 8 days ago.
    early = {**m, "verified_at": m["verified_at"] - 8 * DAY, "pulled_at": int(m["ended_at"] + 100)}
    store.put(MID, mc.MANIFEST, json.dumps(early).encode())
    say = lambda *_: None       # noqa: E731
    assert "collect it again" in mc.prune(board.source, store, say=say)[MID]
    assert run(board, store, [MID])[MID]["sent"] == 0
    assert mc.prune(board.source, store, say=say)[MID] == "may go"


def test_an_unfinished_record_is_refused_by_the_board_too(board):
    got = board.source.call("hashes", name=CUT)
    with pytest.raises(mc.CollectError, match="never deleted"):
        board.source.call("delete", name=CUT, digest=mb.digest(got["record"]))
    assert (board.root / CUT / "meta.json").is_file()


def test_the_board_checks_again_before_it_deletes(board):
    with pytest.raises(mc.CollectError, match="not the ones the bucket holds"):
        board.source.call("delete", name=MID, digest="0" * 64)
    assert (board.root / MID / "meta.json").is_file()


def test_a_delete_cut_half_way_leaves_no_half_record(board):
    left = board.root / (".deleting-" + CUT)
    (board.root / CUT).rename(left)
    assert [r["name"] for r in board.source.call("list")["records"]] == [MID]
    got = board.source.call("hashes", name=MID)
    board.source.call("delete", name=MID, digest=mb.digest(got["record"]))
    assert list(board.root.iterdir()) == []


def test_a_directory_store_never_frees_the_source(board):
    store = mc.DirRecords(board.tmp / "store")
    run(board, store)
    with pytest.raises(mc.CollectError, match="needs the bucket"):
        mc.prune(board.source, store, delete=True, now=time.time() + 30 * DAY)


# ---------- C3 ----------

@pytest.mark.parametrize("part, mets, wholes, cuts, lines", [
    ("desktop", [False, True, True], ((91, 787637), (99, 852036)), ((20, 121672), (21, 130661)),
     {"robot": 87, "brain": 173}),
    ("board", [True], ((92, 851146), (100, 914061)), ((25, 177449), (26, 188707)),
     {"robot": 4, "brain": 187})], ids=["desktop", "board"])
def test_c3_is_pinned(part, mets, wholes, cuts, lines):
    """The desktop's run 1 failed on two faults of the harness and stays
    recorded; its runs 2 and 3 and the Jetson's run 1 met every check."""
    runs = json.loads((Path(__file__).resolve().parents[1]
                       / "evaluations/mission-record-3373/c3.json").read_text())[part]
    assert [r["met"] for r in runs] == mets
    whole, cut, live, again = (runs[-1][k] for k in ("1_whole", "2_cut", "3_running", "4_again"))
    for r, (record, stored) in ((whole, wholes), (cut, cuts)):
        assert (r["source_files"], r["source_bytes"]) == record == (
            r["store_record_files"], r["store_record_bytes"])
        assert (r["store_files"], r["store_bytes"]) == stored == (r["manifest_files"], r["manifest_bytes"])
        assert r["exit"] == 0 and r["equal"]
    assert whole["unfinished"] is False and whole["log_lines"] == lines
    assert cut["unfinished"] is True and cut["end_rows"] == 0 and cut["source_kept"]
    assert live["was_running"] and live["still_running"] and live["sent"] == 0
    assert again["said_0_sent"] == 2 and again["store_same"]
    if part == "desktop":
        assert runs[-1]["6_judge"] == {"beside_the_source": True, "sent": False, "named": True,
                                       "the_stores_own_kept": True}
    if part == "board":
        run = runs[-1]
        assert run["put_back"] and run["before"] == run["after"] and run["lock_held"] and run["killed"] == 2
        assert run["5_others_same"] and run["other_records"] == 0       # there were none
        assert whole["robot_rows_beside_the_brains"]


# ---------- C3 on the board: the lock and the put-back ----------

# A board in a directory: `systemctl`, `sudo` and `curl` as the harness calls
# them, a brain that is a real process with a real environment, the real
# board_lock.py over `sh -c`. FAIL names one thing that goes wrong.
FAKE_BIN = {
    "sudo": 'if [ "$1" = -n ]; then shift; [ "$FAIL" != sudo ] || exit 1; fi; exec "$@"',
    "systemctl": """
case "$1" in
  is-active) shift; for u in "$@"; do
      if [ "$u" = "$(cat $B/down 2>/dev/null)" ]; then echo inactive; else echo active; fi; done; exit 3;;
  show) echo /stack;;
  daemon-reload) ;;
  restart)
    echo restart >> $B/log
    n=$(wc -l < $B/log)
    if [ $n -ge 2 ] && [ "$FAIL" = ssh ]; then exit 255; fi
    kill -9 $(cat $B/cg/stack/cgroup.procs) 2>/dev/null
    url=https://cloud.example; mode=sim
    if [ -e $B/run/c3.conf ]; then url=http://127.0.0.1:9; fi
    if [ $n = 1 ] && [ "$FAIL" = alive ]; then url=https://cloud.example; fi
    if [ $n = 1 ] && [ "$FAIL" = body ]; then mode=hardware; fi
    if [ $n -ge 2 ] && [ "$FAIL" = address ]; then url=https://other.example; fi
    if [ $n -ge 2 ] && [ "$FAIL" = mode ]; then mode=hardware; fi
    if [ $n -ge 2 ] && [ "$FAIL" = ngrok ]; then echo picar-ngrok > $B/down; fi
    echo $mode > $B/mode
    VISION_URL=$url sh -c 'sleep 120; :' control.brain_server:app >/dev/null 2>&1 &
    echo $! > $B/cg/stack/cgroup.procs;;
esac""",
    "curl": """
case "$*" in *POST*) echo "$*" >> $B/posts; exit 7;; esac
for a in "$@"; do case "$a" in http*) url=$a;; '\\n%{http_code}') code=1;; esac; done
s=200; if [ "$FAIL" = health ]; then s=503; fi
printf '{"mode": "%s", "sim_map": "starter_house", "mission_running": %s, "identity": {"git_revision": "%s"}}' \\
  "$(cat $B/mode)" "$(cat $B/mission)" "$(cat $B/built)"
if [ -n "$code" ]; then printf '\\n%s' $s; fi""",
    "git": "echo abcdef0123456789",
}


@pytest.fixture
def jetson(tmp_path, monkeypatch):
    import importlib.util
    import signal as sg
    spec = importlib.util.spec_from_file_location(
        "c3_3373", Path(__file__).resolve().parents[1] / "evaluations/mission-record-3373/c3.py")
    c3 = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(c3)
    b = tmp_path / "board"
    for d in ("bin", "cg/stack", "lock", "home/vision-picar-service/recordings/missions/old"):
        (b / d).mkdir(parents=True)
    (b / "home/vision-picar-service/recordings/missions/old/meta.json").write_text("{}")
    (b / "home/.vision-picar-local-secrets").write_text("LOCAL_SECRET=made-up\n")
    for name, text in FAKE_BIN.items():
        (b / "bin" / name).write_text("#!/bin/bash\n" + text.strip() + "\n")
        (b / "bin" / name).chmod(0o755)
    for name, text in (("mode", "sim"), ("mission", "false"), ("built", "abcdef0"), ("log", "")):
        (b / name).write_text(text)
    for k, v in {"PATH": f"{b / 'bin'}:{os.environ['PATH']}", "B": str(b), "HOME": str(b / "home"), "FAIL": "",
                 "PICAR_BOARD_SSH": "sh -c", "PICAR_BOARD_LOCK_DIR": str(b / "lock"),
                 "PICAR_BOARD_STATE": str(b / "hold.json"), "PICAR_BOARD_TOKEN": "",
                 "RECORDING_BUCKET": "made-up"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(c3, "DROPIN", str(b / "run/c3.conf"))
    monkeypatch.setattr(c3, "CGROUP", str(b / "cg"))
    c3.real_missions = c3.missions
    monkeypatch.setattr(c3, "missions", lambda j, bucket, out, mine: None)
    brain = subprocess.Popen(["sh", "-c", "sleep 120; :", "control.brain_server:app"],
                             env={**os.environ, "VISION_URL": "https://cloud.example"})
    (b / "cg/stack/cgroup.procs").write_text(f"{brain.pid}\n")
    old = {s: sg.getsignal(s) for s in (sg.SIGTERM, sg.SIGHUP, sg.SIGINT)}
    c3.dir = b
    c3.go = lambda: c3.board(type("A", (), {"wait": 0.0})())
    c3.restarts = lambda: (b / "log").read_text().count("restart")
    c3.held = lambda: c3.lock("status").stdout.startswith("HELD")
    yield c3
    for s, h in old.items():
        sg.signal(s, h)
    c3.lock("release")
    subprocess.run(["kill", "-9", *(b / "cg/stack/cgroup.procs").read_text().split()], capture_output=True)
    brain.kill()
    brain.wait()


def test_c3_puts_the_board_back_and_then_lets_the_lock_go(jetson, capfd):
    seen = {}

    def missions(j, bucket, out, mine):
        seen.update(held=jetson.held(), dropin=Path(jetson.DROPIN).read_text(), address=j.address())
        out["1_whole"] = {"robot_rows_beside_the_brains": True}
    jetson.missions, jetson.met = missions, lambda out: True
    out = jetson.go()
    assert seen["held"] and "ROBOT_MODE=sim" in seen["dropin"]
    assert seen["address"] == hashlib.sha256(b"http://127.0.0.1:9").hexdigest()
    assert out["met"] and out["touched"] and out["put_back"] and out["differs"] == [] and out["before"] == out["after"]
    assert out["lock_held"] and out["lock_released"] and not jetson.held()
    assert jetson.restarts() == 2 and not Path(jetson.DROPIN).exists()
    said = json.dumps(out) + "".join(capfd.readouterr())
    for secret in ("cloud.example", hashlib.sha256(b"https://cloud.example").hexdigest(), "made-up"):
        assert secret not in said


@pytest.mark.parametrize("fail, says", [
    ("ssh", "the put-back command"), ("address", "cloud address"), ("mode", "mode: sim before, hardware after"),
    ("ngrok", "picar-ngrok is inactive"), ("records", "other records")],
    ids=["ssh", "address", "mode", "ngrok", "records"])
def test_c3_keeps_the_lock_on_a_board_not_as_found(jetson, monkeypatch, fail, says):
    monkeypatch.setenv("FAIL", fail)
    if fail == "records":
        extra = jetson.dir / "home/vision-picar-service/recordings/missions/old/more.json"
        jetson.missions = lambda *_: extra.write_text("{}")
    out = jetson.go()
    assert out["put_back"] is False and any(says in d for d in out["differs"]), out["differs"]
    assert not out["met"] and not out["lock_released"] and jetson.held()
    assert jetson.restarts() == 2               # one put-back, no second try
    with pytest.raises(SystemExit, match="already holds"):
        jetson.go()
    assert jetson.restarts() == 2 and jetson.held()


@pytest.mark.parametrize("name, text, says", [
    ("down", "picar-stack", "picar-stack is inactive"), ("down", "picar-ngrok", "picar-ngrok is inactive"),
    ("built", "1234567", "not the installed one"), ("mission", "true", "a mission is running"),
    ("health", "", "robot_health is 503"), ("sudo", "", "no sudo"), ("run/c3.conf", "", "the drop-in is there")],
    ids=["stack", "ngrok", "build", "mission", "health", "sudo", "dropin"])
def test_c3_starts_nothing_on_a_board_that_is_not_healthy(jetson, monkeypatch, name, text, says):
    if name in ("health", "sudo"):
        monkeypatch.setenv("FAIL", name)
    else:
        (jetson.dir / name).parent.mkdir(exist_ok=True)
        (jetson.dir / name).write_text(text)
    out = jetson.go()
    assert not out["touched"] and any(says in x for x in out["unhealthy_before"]), out["unhealthy_before"]
    assert jetson.restarts() == 0 and not jetson.held() and not out["met"]


@pytest.mark.parametrize("how", ["error", "signal"])
def test_c3_puts_the_board_back_when_it_is_stopped_midway(jetson, how):
    import signal as sg

    def missions(*_):
        if how == "error":
            raise RuntimeError("the first mission did not end")
        try:
            os.kill(os.getpid(), sg.SIGHUP)
            time.sleep(5)
        finally:                    # the second lands while the first unwinds
            os.kill(os.getpid(), sg.SIGTERM)
    jetson.missions = missions
    out = jetson.go()
    assert out["stopped"] == ("RuntimeError" if how == "error" else "SystemExit")
    assert out["put_back"] and out["lock_released"] and not out["met"] and not jetson.held()


@pytest.mark.parametrize("fail, says", [("alive", "not the dead one"), ("body", "not simulated"), ("", "")],
                         ids=["cloud-alive", "real-body", "both-right"])
def test_c3_starts_no_mission_with_a_live_cloud_or_a_real_body(jetson, monkeypatch, capfd, fail, says):
    monkeypatch.setenv("FAIL", fail)
    jetson.missions = jetson.real_missions
    out = jetson.go()
    assert says in capfd.readouterr().out and out["put_back"] and not out["met"]
    assert (jetson.dir / "posts").exists() == (not fail)        # the made-up brain refuses the start


def test_c3_with_a_lost_lock_takes_it_again_to_put_the_board_back_and_is_not_met(jetson):
    def missions(j, bucket, out, mine):
        out["1_whole"] = {"robot_rows_beside_the_brains": True}
        jetson.lock("release")
    jetson.missions, jetson.met = missions, lambda out: True
    out = jetson.go()
    assert out["lock_lost"] and out["put_back"] and out["lock_released"] and not out["met"]
    assert jetson.restarts() == 2 and not jetson.held()


def test_c3_does_not_put_back_under_another_sessions_hold(jetson, capfd):
    env = {**os.environ, "PICAR_BOARD_STATE": str(jetson.dir / "other.json")}
    other = [sys.executable, jetson.BOARD_LOCK]

    def missions(*_):
        jetson.lock("release")
        subprocess.run([*other, "hold", "--priority", "normal", "--why", "other"], env=env, check=True)
    jetson.missions = missions
    try:
        out = jetson.go()
        said = capfd.readouterr().out
        assert jetson.restarts() == 1 and not out["put_back"] and not out["lock_held"]
        assert "was LOST" in said and "stays held" not in said
    finally:
        subprocess.run([*other, "release"], env=env, check=True)


def test_c3_kills_the_stacks_two_servers_and_nothing_else(jetson):
    names = ("robot.server:app", "control.brain_server:app", "service.tunnel.proxy:app")
    three = [subprocess.Popen(["sh", "-c", "sleep 60; :", n]) for n in names]
    try:
        (jetson.dir / "cg/stack/cgroup.procs").write_text("".join(f"{p.pid}\n" for p in three))
        assert jetson.Jetson().kill_servers() == 2
        assert [p.wait(5) for p in three[:2]] == [-9, -9] and three[2].poll() is None
    finally:
        for p in three:
            p.kill()
            p.wait()


def test_c3_does_nothing_while_another_session_holds_the_board(jetson, monkeypatch):
    other = str(jetson.dir / "other.json")
    env = {**os.environ, "PICAR_BOARD_STATE": other}
    lock = [sys.executable, jetson.BOARD_LOCK]
    subprocess.run([*lock, "hold", "--priority", "normal", "--why", "other"], env=env, check=True)
    try:
        out = jetson.go()
        assert not out.get("touched") and out["stopped"] == "RuntimeError" and jetson.restarts() == 0
        assert jetson.held()
    finally:
        subprocess.run([*lock, "release"], env=env, check=True)


# ---------- the command ----------

def test_one_collector_at_a_time_and_a_killed_ones_frames_are_cleared(tmp_path):
    with mc.staging_dir(tmp_path / "s") as d:
        assert (d.stat().st_mode & 0o777) == 0o700
        (d / "x.part").mkdir()
        with pytest.raises(mc.CollectError, match="another collector"):
            with mc.staging_dir(tmp_path / "s"):
                pass
    with mc.staging_dir(tmp_path / "s") as d:
        assert not (d / "x.part").exists()


def test_an_aws_error_never_names_the_bucket_or_the_account():
    e = Exception("arn:aws:iam::123456789012:user/x on the-bucket")
    e.response, e.operation_name = {"Error": {"Code": "AccessDenied"}}, "PutObject"
    assert mc.plain(e) == "AWS answered AccessDenied to PutObject"


def test_the_board_is_reached_under_its_lock(monkeypatch):
    seen = []
    monkeypatch.delenv("PICAR_BOARD_TOKEN", raising=False)
    monkeypatch.setattr(mc.board_lock, "main", lambda argv: seen.append(argv) or 0)
    monkeypatch.setattr(mc.Source, "call", lambda *a, **k: pytest.fail("reached the board with no lock"))
    assert mc.main(["collect", "--id", MID, "--priority", "normal"]) == 0
    assert seen[0][:3] == ["run", "--priority", "normal"] and seen[0][-5:] == [
        "collect", "--id", MID, "--priority", "normal"]


def test_collect_needs_to_be_told_which(capsys):
    with pytest.raises(SystemExit):
        mc.main(["collect"])


def test_the_command_from_end_to_end(board, capsys):
    argv = ["--source", str(board.root), "--log", str(board.log), "--to", str(board.tmp / "store")]
    more = ["--staging", str(board.tmp / "staging")]
    assert mc.main(["collect", "--all", *argv, *more]) == 0
    out = capsys.readouterr().out
    assert "2 whole in the store" in out and "cut, UNFINISHED" in out
    assert mc.main(["collect", "--id", "nope", *argv, *more]) == 1
    assert mc.main(["prune", *argv]) == 0
    assert "0 deleted, 0 may go" in capsys.readouterr().out
    assert mc.main(["list", "--source", str(board.root)]) == 0
