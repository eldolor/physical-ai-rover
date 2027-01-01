# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.448.B: a person's Stop stays owed for schedules until a person's search has
begun, over a restart too (robot/stop_owed.py; docs/plans/ros-alignment/
3.448-stop-resend.md, "3.448.B: design"). In process: the simulated house, no
model, no network. The count over real processes is evaluations/stop-resend-3448/."""

import asyncio
import os
import signal
import sys
import threading
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from control.brain_config import DEFAULTS
from robot import server, stop_owed
from robot.stop_owed import NOTHING_OWED, StopOwed
from tests import test_schedule as ts
from tests.conftest import REPO_ROOT
from tests.test_person_stop import quiet_robot_client

BRAIN, DPAD = {"x-driver": "brain"}, {"x-driver": "twin-dpad"}


def wait(what, seconds=10.0):
    end = time.monotonic() + seconds
    while not what():
        assert time.monotonic() < end, "it never came"
        time.sleep(0.005)


@pytest.fixture
def path(tmp_path, monkeypatch):
    p = tmp_path / "robot" / "no_stop_owed.json"
    monkeypatch.setenv("ROBOT_STOP_FILE", str(p))
    monkeypatch.delenv("APP_SHARED_SECRET", raising=False)
    monkeypatch.setattr(stop_owed, "RETRY_S", 0.02)
    return p


@pytest.fixture
def clear(path):
    """A file that a server before this one left: nothing owed."""
    path.parent.mkdir()
    path.write_bytes(NOTHING_OWED)
    return path


def run():
    """A robot server with its lifespan, so the file's thread runs."""
    return TestClient(server.create_app())


def owed(c):
    return c.get("/health").json()["stop_owed"]


def stop(c, tap="tap-00000001"):
    return c.post("/stop", headers={**DPAD, "x-stop-tap": tap}).json()


def resume(c, **body):
    return c.post("/autonomy/resume", json=body, headers=BRAIN).json()


def person_start(c, **more):
    r = resume(c, mark=c.get("/health").json()["stop_mark"], **more)
    assert r["mission_id"] is not None and "refused" not in r, r
    return r


def command(c):
    return c.post("/action", json={"action": "LOOK_LEFT"}, headers=BRAIN).json()


def schedule_refused(c):
    r = resume(c, lift=False)
    assert (r["mission_id"] is None) == (r.get("refused") == "person_stop"), r
    return r.get("refused") == "person_stop"


# ---------- over a restart ----------

def test_a_stop_is_owed_after_a_restart_and_a_schedule_does_not_open(clear):
    with run() as c:
        assert owed(c) is False
        stop(c)
        assert owed(c) is True
        wait(lambda: not clear.exists())
    with run() as c:
        assert c.get("/health").json()["autonomy_latch"] is None and owed(c)
        r = resume(c, lift=False)
        assert r["refused"] == "person_stop" and r["mission_id"] is None
        assert r["stopped_by"] == server.EARLIER_STOP
        assert schedule_refused(c), "asked twice, it is still owed"


def test_a_search_that_drove_ends_it_and_the_next_server_knows(path):
    with run() as c:
        assert owed(c), "no file: the stopped side"
        person_start(c)
        assert owed(c), "a start alone is no search yet"
        assert command(c)["executed"]
        assert owed(c) is False
        wait(lambda: path.is_file() and path.read_bytes() == NOTHING_OWED)
        assert c.get("/health").json()["stop_file"] == "ok"
    with run() as c:
        assert owed(c) is False and not schedule_refused(c)


def test_a_goal_that_is_taken_ends_it_too(path):
    """`mission_moved()` is every accepted command's: a verb's, a wheel post's, a goal's."""
    with run() as c:
        person_start(c)
        r = c.post("/wheels", json={"left_rad_s": 0.5, "right_rad_s": 0.5}, headers=BRAIN)
        assert r.status_code == 200 and owed(c) is False


def test_nothing_owed_a_schedule_runs_after_a_restart(clear):
    for _ in range(2):
        with run() as c:
            assert not schedule_refused(c) and command(c)["executed"]
    assert clear.read_bytes() == NOTHING_OWED


# ---------- whose stops ----------

def test_a_stop_nobody_tapped_and_the_servers_own_are_not_owed(clear):
    with run() as c:
        stop(c, "none")
        c.post("/stop", headers=BRAIN)
        assert owed(c) is False
    assert clear.exists(), "nor by the lifespan's own stop"
    with run() as c:
        c.post("/stop", headers=DPAD)           # no ID, as a script: a person's
        assert owed(c) is True


def test_the_shutdown_signals_stop_is_not_owed(clear):
    """3.268's `signal_stop()`, through the handler the server installs."""
    heard, before = [], {}
    for sig in server.SHUTDOWN_SIGNALS:
        before[sig] = signal.signal(sig, lambda *_: heard.append(1))
    app = server.create_app()

    async def go():                             # on this, the main, thread
        async with app.router.lifespan_context(app):
            signal.raise_signal(signal.SIGTERM)
            await asyncio.sleep(0.2)
    try:
        asyncio.run(go())
    finally:
        for sig, fn in before.items():
            signal.signal(sig, fn)
    assert heard and clear.read_bytes() == NOTHING_OWED


def test_a_persons_shut_down_is_counted_and_not_owed(clear, monkeypatch):
    monkeypatch.setenv("APP_SHARED_SECRET", "s" * 20)
    monkeypatch.setenv("BATTERY_POWEROFF_CMD", "true")
    key = {"x-app-secret": "s" * 20}
    with run() as c:
        before = c.get("/health", headers=key).json()["stop_mark"]["count"]
        assert c.post("/power/shutdown", headers={**DPAD, **key}).status_code == 200
        h = c.get("/health", headers=key).json()
        assert h["stop_mark"]["count"] == before + 1 and h["autonomy_latch"]["by"] == "twin-dpad"
        assert h["stop_owed"] is False
        c.post("/stop", headers={**DPAD, **key})
        assert owed(c), "a person's own Stop after it is"


# ---------- a start that never became a search ----------

@pytest.mark.parametrize("undo", ["dead", "void", "relatch"])
def test_a_start_whose_brain_died_or_was_undone_leaves_it_owed(clear, undo):
    with run() as c:
        stop(c)
        person_start(c, start_id="start-0001")
        assert c.get("/health").json()["autonomy_latch"] is None, "lifted"
        if undo != "dead":
            c.post(f"/autonomy/{undo}", json={"start_id": "start-0001", "by": "twin-dpad"}, headers=BRAIN)
        assert schedule_refused(c)
        if undo != "dead":
            command(c)                              # no mission is open: it clears nothing
        assert owed(c)
    assert not clear.exists()


def test_a_schedules_refusal_changes_nothing_for_the_person_who_starts(clear):
    """A second brain's schedule while a person's search is being built."""
    with run() as c:
        stop(c)
        person_start(c)
        assert schedule_refused(c)
        assert command(c)["executed"] and owed(c) is False


def test_a_stop_after_the_start_is_owed_again(clear):
    with run() as c:
        stop(c)
        person_start(c)
        command(c)
        stop(c, "tap-00000002")
        command(c)                                  # refused, and it clears nothing
        assert owed(c)


# ---------- a person's start is never asked ----------

def test_a_persons_start_after_a_restart_is_answered_as_before(path):
    for body in ({}, {"start_id": "start-0001"}):       # no mark: still accepted ("Not covered")
        with run() as c:
            assert owed(c)
            r = resume(c, **body)
            assert r["mission_id"] is not None and "refused" not in r
    with run() as c:
        assert resume(c, mark={"run": "another", "count": 0})["refused"] == "restarted"
        person_start(c)


# ---------- the file ----------

def bad(path, how):
    path.parent.mkdir(exist_ok=True)
    if how == "folder":
        path.mkdir()
    elif how == "temporary":
        path.with_name(path.name + ".tmp").write_bytes(NOTHING_OWED)
    elif how == "pipe":
        os.mkfifo(path)
    elif how != "missing":
        path.write_bytes({"empty": b"", "cut": NOTHING_OWED[:-1], "more": NOTHING_OWED + b" ",
                          "other": b'{"stop_owed": true}\n', "bytes": b"\xff\x00" * 40}[how])


@pytest.mark.parametrize("how", ["missing", "empty", "cut", "more", "other", "bytes", "folder", "temporary", "pipe"])
def test_a_file_that_does_not_say_so_is_a_stop_owed_and_a_search_mends_it(path, how):
    bad(path, how)
    with run() as c:
        assert schedule_refused(c)
        person_start(c)
        command(c)
        if how == "folder":
            wait(lambda: c.get("/health").json()["stop_file"] == "failed")
        else:
            wait(lambda: path.is_file() and path.read_bytes() == NOTHING_OWED)
    with run() as c:
        assert schedule_refused(c) is (how == "folder")


def test_an_unreadable_file_is_a_stop_owed(clear, monkeypatch):
    def no(*_a, **_k):
        raise PermissionError("no")
    with monkeypatch.context() as m:
        m.setattr("builtins.open", no)
        k = StopOwed(clear)
    assert k.owed is True and clear.exists()
    k.start()                       # the disk is well again, and the old file is not left to be believed
    wait(lambda: not clear.exists())
    k.close()


def kept(path):
    k = StopOwed(path)
    k.start()
    return k


def test_a_stop_between_the_look_and_the_rename_leaves_no_file(path, monkeypatch):
    """M188, condition 1: the Stop lands after the thread's last read of the flag.
    The file is taken away at once, before the rename is even made safe on the disk."""
    k, real, sync, seen = kept(path), os.replace, StopOwed._sync_folder, []

    def late(a, b):
        k.set()
        real(a, b)
        seen.append(path.exists())

    def synced(self):
        seen.append(path.exists())
        sync(self)
    monkeypatch.setattr(stop_owed.os, "replace", late)
    monkeypatch.setattr(StopOwed, "_sync_folder", synced)
    k.clear()
    wait(lambda: len(seen) >= 2)
    k.close()
    assert seen == [True, False] and k.owed and not path.exists()
    assert StopOwed(path).owed


def test_a_stop_while_the_file_is_written_means_it_never_appears(path, monkeypatch):
    k, real, renamed = kept(path), os.fsync, []
    monkeypatch.setattr(stop_owed.os, "replace", lambda *a: renamed.append(a))
    monkeypatch.setattr(stop_owed.os, "fsync", lambda fd: (k.set(), real(fd)))
    k.clear()
    wait(lambda: k.owed)
    k.close()
    assert not renamed and not path.exists()


def test_a_start_while_the_file_is_removed_writes_it_again(clear, monkeypatch):
    k, real = kept(clear), os.unlink

    def late(p):
        real(p)
        k.clear()
    monkeypatch.setattr(stop_owed.os, "unlink", late)
    k.set()
    wait(lambda: not k.owed)
    wait(clear.is_file)             # before the end, which would look again
    k.close()
    assert clear.read_bytes() == NOTHING_OWED


def test_a_file_that_cannot_be_removed_is_emptied(clear, monkeypatch):
    def no(_p):
        raise PermissionError("no")
    monkeypatch.setattr(stop_owed.os, "unlink", no)
    k = kept(clear)
    k.set()
    wait(lambda: clear.read_bytes() == b"")
    k.close()
    assert StopOwed(clear).owed


def test_a_removal_that_fails_is_said_and_tried_until_it_works(clear, monkeypatch):
    k, real, broken = kept(clear), StopOwed._remove, [True]

    def remove(self):
        if broken[0]:
            raise OSError("the disk is away")
        real(self)
    monkeypatch.setattr(StopOwed, "_remove", remove)
    k.set()
    wait(lambda: k.status() == {"stop_owed": True, "stop_file": "failed"})
    assert clear.exists()
    broken[0] = False
    wait(lambda: not clear.exists())
    wait(lambda: k.status()["stop_file"] == "ok")
    k.close()


def test_a_stop_after_a_write_that_failed_ends_the_failure(path, monkeypatch):
    """No file, and none could be written: with the Stop, no file is right again."""
    def no(_self):
        raise OSError("the disk is full")
    monkeypatch.setattr(StopOwed, "_write", no)
    k = kept(path)
    k.clear()
    wait(lambda: k.status()["stop_file"] == "failed")
    k.set()
    wait(lambda: k.status() == {"stop_owed": True, "stop_file": "ok"})
    k.close()


def test_a_stop_does_not_wait_for_the_next_try(path, monkeypatch):
    """The rename was made and its fsync failed: the file is there, and a Stop comes."""
    monkeypatch.setattr(stop_owed, "RETRY_S", 30)
    k, sync, broken = kept(path), StopOwed._sync_folder, [True]

    def fails(self):
        if broken[0]:
            raise OSError("the disk is away")
        sync(self)
    monkeypatch.setattr(StopOwed, "_sync_folder", fails)
    k.clear()
    wait(lambda: k.status()["stop_file"] == "failed" and path.exists())
    broken[0] = False
    k.set()
    wait(lambda: not path.exists(), 5)
    k.close()


@pytest.mark.parametrize("closing", [False, True])
def test_a_stop_as_the_mending_ends_takes_the_file_away(path, monkeypatch, closing):
    """The first write fails, the second works, and a Stop lands in its last fsync."""
    monkeypatch.setattr(stop_owed, "RETRY_S", 0.02)
    k, sync, tries = kept(path), StopOwed._sync_folder, []

    def folder(self):
        tries.append(1)
        if len(tries) == 1:
            raise OSError("the disk is away")
        sync(self)
        if len(tries) == 2:
            monkeypatch.setattr(stop_owed, "RETRY_S", 30)
            k.set()
            if closing:
                k._closing.set()
    monkeypatch.setattr(StopOwed, "_sync_folder", folder)
    k.clear()
    wait(lambda: len(tries) >= 2)
    wait(lambda: not path.exists(), 5)
    wait(lambda: k.status()["stop_file"] == "ok")
    k.close()


@pytest.mark.parametrize("end", ["start", "stop"])
def test_a_change_that_was_not_made_safe_is_made_again(clear, monkeypatch, end):
    """The folder's fsync fails after the rename or the removal. A start that comes
    before the next try finds a file that is gone, and writes it."""
    k, sync, broken = kept(clear), StopOwed._sync_folder, [True]

    def fails(self):
        if broken[0]:
            raise OSError("the disk is away")
        sync(self)
    monkeypatch.setattr(StopOwed, "_sync_folder", fails)
    k.set()
    wait(lambda: k.status()["stop_file"] == "failed")
    if end == "start":
        k.clear()
    broken[0] = False
    wait(lambda: k.status()["stop_file"] == "ok")
    k.close()
    assert clear.exists() is (end == "start")
    broken[0] = True
    k = kept(clear)
    k.set() if end == "start" else k.clear()
    wait(lambda: k.status()["stop_file"] == "failed")
    broken[0] = False
    wait(lambda: k.status()["stop_file"] == "ok")
    k.close()
    assert clear.exists() is (end == "stop")


def test_a_stop_does_not_wait_for_a_stuck_disk(clear, monkeypatch):
    stuck, met = threading.Event(), threading.Event()

    def hang(self):
        met.set()
        stuck.wait(8)
    monkeypatch.setattr(StopOwed, "_remove", hang)
    monkeypatch.setattr(stop_owed, "CLOSE_WAIT_S", 0.05)
    with run() as c:
        asked = time.monotonic()
        assert stop(c)["executed"]
        assert met.wait(5)
        for i in range(3):
            assert stop(c, f"tap-1000000{i}")["executed"]
        assert time.monotonic() - asked < 6, "a Stop waited for the thread"
        assert c.get("/health").json()["stop_owed"] is True
        stuck.set()


def test_the_end_of_the_server_waits_for_the_file(clear, monkeypatch):
    real = StopOwed._remove
    monkeypatch.setattr(StopOwed, "_remove", lambda self: (time.sleep(0.2), real(self)))
    with run() as c:
        stop(c)
    assert not clear.exists()


# ---------- where it is, and off ----------

@pytest.mark.parametrize("value", [None, "", "  "])
def test_the_file_is_beside_the_schedules_unless_it_is_named(monkeypatch, value):
    """M188, condition 4: a release that keeps the schedules keeps it."""
    monkeypatch.delenv("ROBOT_STOP_FILE", raising=False)
    if value is not None:
        monkeypatch.setenv("ROBOT_STOP_FILE", value)
    folder = REPO_ROOT / DEFAULTS["schedule_dir"]
    assert stop_owed.default_file() == folder.parent / "robot" / "no_stop_owed.json"


def test_off_is_said_and_still_keeps_a_stop_while_the_server_lives(monkeypatch):
    monkeypatch.setenv("ROBOT_STOP_FILE", "off")
    monkeypatch.delenv("APP_SHARED_SECRET", raising=False)
    with run() as c:
        h = c.get("/health").json()
        assert h["stop_file"] == "off" and h["stop_owed"] is False and h["status"] == "ok"
        stop(c)
        person_start(c)
        assert schedule_refused(c)


# ---------- the brain of today, unchanged ----------

def test_a_due_schedule_ends_skipped_with_nothing_latched(path, tmp_path):
    with quiet_robot_client(server.create_app()) as robot:
        brain = ts.Brain(tmp_path, robot)
        try:
            brain.set(ts.FIND)
            brain.tick(ts.MON_9)
            end = ts.last(brain)
            assert (end["outcome"], end["reason"]) == ("skipped", "person_stop_latched"), end
            assert brain.status().get("running") is False
        finally:
            brain.close()


# ---------- 3.448.C: a script's own robot server keeps no stop file ----------


class _Started(Exception):
    """Stands in for the process a script was about to start."""


def _robot_env(monkeypatch, start):
    """Run `start` until it would start a robot server; the env it gave that
    server. Nothing is started."""
    import subprocess

    seen = []

    def popen(args, *a, **kw):
        if "robot.server:app" in args:
            seen.append(kw.get("env", os.environ))
            raise _Started
        return SimpleNamespace(poll=lambda: 0, terminate=lambda: None, kill=lambda: None,
                               wait=lambda *a, **k: 0, pid=0, args=args)

    # conftest sets it for the suite, which would hide a script that does not.
    monkeypatch.delenv("ROBOT_STOP_FILE", raising=False)
    monkeypatch.setattr(subprocess, "Popen", popen)
    with pytest.raises(_Started):
        start()
    return dict(seen[0])


def test_demo_brain_over_http_keeps_no_stop_file(monkeypatch):
    from tests import demo_brain_over_http as demo

    env = _robot_env(monkeypatch, lambda: demo.start_robot_server(port=1))
    assert env.get("ROBOT_STOP_FILE") == "off"


def test_demo_local_tier_keeps_no_stop_file(monkeypatch, tmp_path):
    from tests import demo_local_tier as demo

    monkeypatch.setenv("TMPDIR", str(tmp_path))
    monkeypatch.setattr(sys, "argv", ["demo_local_tier"])
    # The services before the robot server are stand-ins that have exited.
    env = _robot_env(monkeypatch, demo.main)
    assert env.get("ROBOT_STOP_FILE") == "off"


def test_demo_ros_silent_stop_keeps_no_stop_file(monkeypatch, tmp_path):
    from tests import demo_ros_silent_stop as demo

    monkeypatch.setattr(demo, "LOGDIR", str(tmp_path))
    env = _robot_env(monkeypatch, lambda: demo.one_run(0))
    assert env.get("ROBOT_STOP_FILE") == "off"


def test_manual_contact_runs_keeps_no_stop_file(monkeypatch, tmp_path):
    from tests import manual_contact_runs_3331 as runs

    # The body, the sensors and the lidar go first; none is waited for.
    monkeypatch.setattr(runs.FakeStack, "_up", lambda self, url: None)
    monkeypatch.setattr(runs, "time", SimpleNamespace(monotonic=iter(range(0, 10 ** 6, 60)).__next__,
                                                      sleep=lambda s: None))
    env = _robot_env(monkeypatch, lambda: runs.FakeStack(run_dir=str(tmp_path)))
    assert env.get("ROBOT_STOP_FILE") == "off"
