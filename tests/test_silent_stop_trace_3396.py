# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.396.E: the ROS-silence test's trace in the gate's timing pass. Goes with
tools/silent_stop_trace.py, by 2027-01-31."""

import contextlib
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import desktop_lock  # noqa: E402
import plan_section as ps  # noqa: E402

# A stand-in with the real test's file, name and stack shape: five ticks of
# 0.05 s, one of them lost when `lose` says so, then the setup's distance.
FAKE = '''
import os, time, pytest

class Inner:
    x = 0.0
    def advance(self, dt):
        self.x += 0.3 * dt

class Client:
    def post(self, url, **kw):
        return url

class Stack:
    def __init__(self, monkeypatch):
        self.inner, self.client = Inner(), Client()
    def pose(self):
        return (self.inner.x, 0.0, 0.0)

@pytest.fixture
def stack(monkeypatch):
    return Stack(monkeypatch)

@pytest.mark.timing
def test_a_standing_ros_command_stops_at_ros_silence(stack):
    tries = len(os.listdir("tries")); open(f"tries/{{tries}}", "w").close()
    lose = tries < {fails}
    stack.pose()
    for i in range(5):
        time.sleep(0.05)
        if lose and i == 2:
            continue
        stack.client.post("/wheels")
        stack.inner.advance(0.05)
    moved = stack.pose()[0]
    assert moved >= 0.07, f"the command was not driving: {{moved:.3f}}"

@pytest.mark.timing
def test_another():
    assert {other}
'''


@pytest.fixture
def run(tmp_path, monkeypatch):
    """The real run_timing_pass on a scratch root, with its own lock and gate folder."""
    root, gate = tmp_path / "root", tmp_path / "gate"
    for d in (root / "tests", root / "tries", gate):
        d.mkdir(parents=True)
    os.symlink(os.path.join(ROOT, "tools"), root / "tools")
    (root / "pytest.ini").write_text("[pytest]\nmarkers = timing: t\n")

    @contextlib.contextmanager
    def held(mode, why="", wait=True, queue=True, **_):   # 3.403: priority, default
        yield mode
    monkeypatch.setattr(desktop_lock, "held", held)
    monkeypatch.setattr(ps, "gate_dir", lambda: str(gate))
    monkeypatch.setenv("PICAR_OWN_SCOPE", "0")

    def go(fails, other="True", plant=""):
        (root / "tests" / "test_ros_silent_stop.py").write_text(FAKE.format(fails=fails, other=other))
        (root / "conftest.py").write_text(plant)
        passed = ps.run_timing_pass(sys.executable, str(root))
        return passed, [json.loads(p.read_text()) for p in sorted(gate.glob("silent-stop-trace-*.json"))]
    go.gate, go.root = gate, root
    return go


def test_a_planted_setup_failure_and_lost_tick_are_both_in_the_file(run):
    passed, files = run(fails=1)
    assert passed and len(files) == 1                    # the retry passed, and left none
    f = files[0]
    assert "the command was not driving" in f["said"] and f["line"] and f["when"] == "call"
    assert len(f["lost"]) == 1 and f["lost"][0][1] == pytest.approx(0.05, abs=0.015)
    assert len(f["tick"]) == len(f["post"]) == 4 and len(f["pose"]) == 2
    assert f["try"] == "1st" and f["commit"] and len(f["load"]) == 3


def test_both_tries_are_kept_when_both_fail(run):
    passed, files = run(fails=2)
    assert not passed and [f["try"] for f in files] == ["1st", "2nd"]


def test_the_later_file_sorts_last_across_a_second(tmp_path, monkeypatch):
    # 3.396.H: a gate got ['2nd', '1st']. strftime() with no time reads a coarse
    # clock, still in the old second for up to 1.8 ms after time_ns() turned
    # (measured), so the second try's name took the old second and a small
    # fraction. Here the second write starts from 1 ms before the turn to 3 ms after.
    import time
    from types import SimpleNamespace

    import tools.silent_stop_trace as t
    s, lag = 1_798_000_000 * 10**9, 1_800_000

    class Clock:
        def time_ns(self):
            self.ns += 1000         # each reading takes 1 us
            return self.ns

        def localtime(self, secs=None):
            return time.localtime((self.time_ns() - lag) // 10**9 if secs is None else secs)

        def strftime(self, fmt, when=None):
            return time.strftime(fmt, when or self.localtime())
    clock = Clock()
    monkeypatch.setattr(t, "time", clock)
    monkeypatch.setenv(t.SHA, "abc")
    wrong = []
    for us in range(-1000, 3001, 200):
        folder = tmp_path / str(us)
        folder.mkdir()
        monkeypatch.setenv(t.DIR, str(folder))
        for which, at in (("1st", s + 400_000_000), ("2nd", s + 10**9 + us * 1000)):
            clock.ns = at
            monkeypatch.setenv(t.TRY, which)
            t._write(SimpleNamespace(longrepr="x", when="call"))
        files = sorted(folder.glob("*.json"))
        rows = [json.loads(p.read_text()) for p in files]
        said = [r["at"].replace("-", "").replace(":", "") in p.name for p, r in zip(files, rows)]
        if [r["try"] for r in rows] != ["1st", "2nd"] or said != [True, True]:
            wrong.append(us)
    assert wrong == []


def test_a_pass_and_another_tests_failure_leave_no_file(run):
    assert run(fails=0) == (True, [])
    passed, files = run(fails=0, other="False")
    assert not passed and files == []


@pytest.mark.parametrize("what", ["_install", "_attach", "_add", "_write", "_remove", "lost_ticks"])
@pytest.mark.parametrize("fails, verdict", [(0, True), (1, True), (2, False)])
def test_an_error_in_the_trace_changes_no_verdict(run, what, fails, verdict):
    passed, files = run(fails, plant=(
        "import tools.silent_stop_trace as t\n"
        "def boom(*a, **k):\n    raise RuntimeError('planted')\n"
        f"t.{what} = boom\n"))
    assert passed is verdict
    if what in ("_write", "lost_ticks"):
        assert files == []
    log = run.gate / ps.TIMING_LOG
    said = log.read_text() if log.exists() else ""
    assert ("test_a_standing" in said) is bool(fails) and "planted" not in said


def test_a_folder_that_cannot_be_written_changes_no_verdict(run, monkeypatch):
    # 3.404: the folder sits under a regular file, which no user can make a
    # folder of (ENOTDIR), root included; a chmod'd folder is writable to root.
    blocker = run.root / "a-file"
    blocker.write_text("x")
    folder = blocker / "gate"
    with pytest.raises(OSError):
        os.makedirs(folder)
    monkeypatch.setattr(ps, "gate_dir", lambda: str(folder))
    log = run.root / "elsewhere"
    log.mkdir()
    monkeypatch.setattr(ps, "TIMING_LOG", str(log / "log"))
    assert run(fails=1) == (True, [])
    assert "passed on its retry" in (log / "log").read_text()       # the run reached the trace
    assert blocker.read_text() == "x"
    assert not list(run.root.rglob("silent-stop-trace-*")) and not list(run.gate.iterdir())


def test_only_the_newest_twenty_are_kept(run):
    for i in range(25):
        (run.gate / f"silent-stop-trace-20260101T0000{i:02d}-0-x-1st.json").write_text("{}")
    (run.gate / "timing-retries.log").write_text("")
    run(fails=1)
    left = sorted(p.name for p in run.gate.glob("silent-stop-trace-*"))
    assert len(left) == 20 and "20260101T000006" in left[0] and "20260101" not in left[-1]
    assert (run.gate / "timing-retries.log").exists()


def test_the_traced_test_still_exists_under_its_name():
    import tools.silent_stop_trace as t
    path, name = t.TEST.split("::")
    with open(os.path.join(ROOT, path)) as f:
        assert f"def {name}(" in f.read()
