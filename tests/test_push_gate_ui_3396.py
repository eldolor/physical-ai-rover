# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.396.A: a push that touches what the browser tests load runs them
(docs/plans/ros-alignment/3.396-push-gate-ui-nightly.md, criterion 3)."""

import contextlib
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import desktop_lock  # noqa: E402
import plan_section as ps  # noqa: E402


@pytest.mark.parametrize("path", [
    "web-twin/app.js", "web-twin/js/new.js", "web-shared/ui.css", "service/static/sync.sh",
    "config/robot.yaml", "robot/server.py", "robot/safety.py", "control/brain_server.py",
    "control/mission_runner.py", "control/recording_routes.py", "tests/conftest.py",
    "tests/test_frame_source.py", "tests/test_ui.py", "tests/test_ui_not_there_any_more.py",
    "tests/health_cases.py", "tests/twin_sources.py", "tests/room_cut_compare.py",
    "brain/reading.py", "control/inventory_store.py", "control/admin_server.py",
    "robot/body.py", "release.py", "evaluations/ux-3132/measure.py"])
def test_a_touched_trigger_runs_every_ui_file(path):
    ui = ps.ui_tests_for(ROOT, ["docs/x.md", path])
    assert ui == ps.ui_files(ROOT) and "tests/test_frame_source.py" in ui and len(ui) > 40


@pytest.mark.parametrize("path", [
    "brain/explore.py", "tools/plan_section.py", "tests/test_explore.py", "docs/web-twin/app.js",
    "robot/server.py.md", "config/models.json", "web-twin-old/app.js", "tests/sub/test_ui_x.py"])
def test_an_untouched_trigger_runs_none(path):
    assert ps.ui_tests_for(ROOT, [path]) == []


def test_nothing_touched_runs_none_and_an_unknown_range_runs_all():
    assert ps.ui_tests_for(ROOT, []) == [] and ps.ui_tests_for(ROOT, ()) == []
    assert ps.ui_tests_for(ROOT, None) == ps.ui_files(ROOT)


def test_the_helpers_are_read_from_the_files_in_every_form_an_import_takes(tmp_path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_ui_x.py").write_text(
        "from tests import (one,\n                   two as t)\n"
        "from tests.three import (a,\n    b)\nimport tests.four\n"
        "def f():\n    from brain import five\n"
        "    run('control.six:app')\n    load('evaluations/x-1/seven.py')\n"
        "    load(ROOT / 'evaluations' / 'y-2' / 'nine.py')\n"
        "    note('see robot/eight.py for why')\n")
    got = ps.ui_helpers(str(tmp_path))
    assert {"tests/one.py", "tests/two.py", "tests/three.py", "tests/four.py", "brain/five.py",
            "control/six.py", "evaluations/x-1/seven.py", "evaluations/y-2/nine.py"} <= got
    assert not any("eight" in p for p in got)                   # prose is not a load


def test_a_ui_file_that_does_not_parse_runs_them_all(tmp_path, capsys):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_ui_x.py").write_text("def broken(:\n")
    assert ps.ui_tests_for(str(tmp_path), ["docs/a.py"]) == ["tests/test_ui_x.py"]
    assert "running them all" in capsys.readouterr().out


def test_every_named_trigger_exists():
    for t in ps.UI_TRIGGERS:
        assert os.path.exists(os.path.join(ROOT, t)), t


def test_the_fast_tier_leaves_out_exactly_what_the_ui_step_runs():
    """A UI file named so that neither runs it would be tested nowhere."""
    ignored = [a.split("=", 1)[1] for a in ps.SLOW_TESTS if "test_ui" in a or "frame_source" in a]
    assert ignored == ["tests/test_ui*.py", "tests/test_frame_source.py"]


@pytest.fixture
def repo(tmp_path):
    """A repository of its own with one commit: web-twin/app.js and a doc."""
    env = {**ps.scrubbed_env(), "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}

    def git(*a):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=tmp_path,
                              env=env, check=True, capture_output=True, text=True).stdout.strip()
    git("init", "-q")
    for f in ("web-twin/app.js", "docs/a.md", "brain/b.py"):
        (tmp_path / f).parent.mkdir(exist_ok=True)
        (tmp_path / f).write_text("one line\n" * 20)
    git("add", "."), git("commit", "-qm", "base")

    def change(*a):
        base = git("rev-parse", "HEAD")
        git(*a), git("commit", "-qm", "change")
        return ps.range_files(str(tmp_path), base, "HEAD")
    return change


def test_a_file_renamed_out_of_the_twin_and_one_into_it_are_both_seen(repo, tmp_path):
    (tmp_path / "old").mkdir()
    out = repo("mv", "web-twin/app.js", "old/app.js")
    assert ps.ui_tests_for(ROOT, out)
    (tmp_path / "web-twin").mkdir(exist_ok=True)
    assert ps.ui_tests_for(ROOT, repo("mv", "brain/b.py", "web-twin/b.py"))


def test_a_deleted_twin_file_is_seen_and_a_docs_change_is_not(repo):
    assert ps.ui_tests_for(ROOT, repo("rm", "-q", "docs/a.md")) == []
    assert ps.ui_tests_for(ROOT, repo("rm", "-q", "web-twin/app.js"))


@pytest.fixture
def gate(monkeypatch, tmp_path):
    """run_tests with pytest and the lock faked: what ran, in order, and under which hold."""
    ran, holding = [], []
    fail = set()

    @contextlib.contextmanager
    def held(mode, why="", wait=True, queue=True, **_):   # 3.403: priority, default
        holding.append(mode)
        yield mode
        holding.pop()

    @contextlib.contextmanager
    def slot(why="", out=None, poll_s=1.0):
        holding.append("slot")
        yield "slot-token"
        holding.pop()

    def fake(py, root, args, seen, extra_env=None, capped=False):
        kind = ("full" if args == ["tests/"] else "ui" if "tests/test_ui.py" in args else "sweep" if ps.SWEEP_PINS[0] in args
                else "timing" if args[args.index("-m") + 1] == ps.TIMING_MARK else "fast")
        ran.append((kind, list(args), list(holding), capped, dict(extra_env or {})))
        return int(kind in fail)

    monkeypatch.setattr(desktop_lock, "held", held)
    monkeypatch.setattr(desktop_lock, "suite_slot", slot)
    monkeypatch.setenv("PICAR_DESKTOP_LOCK_DIR", str(tmp_path))
    monkeypatch.delenv(desktop_lock.ENV, raising=False)
    monkeypatch.delenv("PICAR_HEAVY_LOCK", raising=False)
    monkeypatch.setattr(ps, "_pytest", fake)
    monkeypatch.setattr(ps, "parallel_args", lambda py, root: ["-n", "6", "--dist", "loadfile"])
    return type("G", (), {"ran": ran, "fail": fail, "kinds": lambda self: [r[0] for r in ran]})()


def test_the_ui_step_runs_after_the_fast_tier_in_its_slot_and_cap(gate):
    assert ps.run_tests(ROOT, full=False, files=["web-twin/app.js"])
    assert gate.kinds() == ["fast", "ui", "timing"]
    fast, ui = gate.ran[0], gate.ran[1]
    assert ui[2] == ["slot", "shared"] and ui[3] is True
    assert ui[4] == {desktop_lock.SLOT_ENV: "slot-token"}
    assert ui[1][-4:] == ["-n", "4", "--dist", "loadfile"]
    assert fast[1][-3:] == ["6", "--dist", "loadfile"]          # the fast tier's own count
    assert "-m" not in ui[1]                                    # the timed ones too: nowhere else runs them


def test_the_fast_tiers_command_is_the_same_with_and_without_it(gate):
    ps.run_tests(ROOT, full=False, files=["web-twin/app.js"])
    ps.run_tests(ROOT, full=False, files=["brain/agent.py"])
    assert gate.kinds() == ["fast", "ui", "timing", "fast", "timing"]
    assert gate.ran[0][1] == gate.ran[3][1]


def test_an_unknown_range_runs_them_and_the_full_suite_does_not_twice(gate):
    assert ps.run_tests(ROOT, full=False, files=None)
    assert gate.kinds() == ["fast", "ui", "timing"]
    gate.ran.clear()
    assert ps.run_tests(ROOT, full=True, files=["web-twin/app.js"]) and len(gate.ran) == 1


def test_a_ui_failure_stops_the_push_before_the_timing_pass(gate):
    gate.fail.add("ui")
    assert not ps.run_tests(ROOT, full=False, files=["web-twin/app.js"])
    assert gate.kinds() == ["fast", "ui"]


def test_fewer_workers_asked_for_are_kept_and_serial_stays_serial(gate, monkeypatch):
    monkeypatch.setattr(ps, "parallel_args", lambda py, root: ["-n", "2", "--dist", "loadfile"])
    ps.run_tests(ROOT, full=False, files=["web-twin/app.js"])
    assert gate.ran[1][1][-4:] == ["-n", "2", "--dist", "loadfile"]
    gate.ran.clear()
    monkeypatch.setattr(ps, "parallel_args", lambda py, root: [])
    ps.run_tests(ROOT, full=False, files=["web-twin/app.js"])
    assert "-n" not in gate.ran[1][1]


def test_without_playwright_the_gate_refuses_instead_of_skipping_them_all(gate, monkeypatch, capsys):
    real = subprocess.run
    monkeypatch.setattr(ps.subprocess, "run", lambda cmd, *a, **kw: real(
        [cmd[0], "-c", "raise SystemExit(1)"] if "import playwright" in cmd else cmd, *a, **kw))
    assert not ps.run_tests(ROOT, full=False, files=["web-twin/app.js"])
    assert gate.kinds() == ["fast"] and "playwright is not installed" in capsys.readouterr().out
