# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_nightly_guards_3396.py

3.396.I: the nightly refuses an argument it does not know, a second run on one
date keeps the first one's files and verdict, and a failure's text is kept when
it happens. Runs the real script on 3.76 J's scratch origin (its `nightly`
fixture); no unit is installed and the machine's own nightly is never touched.
"""

import os
import re
import shutil
import subprocess as sp
import sys
import time

import pytest

from tests.test_plan_claims import TOOLS, _git
from tests.test_review_376j_nightly import nightly  # noqa: F401

sys.path.insert(0, os.path.dirname(TOOLS))
from tools import nightly_failures  # noqa: E402


@pytest.fixture(autouse=True)
def _one_day():
    """The files are named by date: never start a test seconds before midnight."""
    left = 86400 - (time.time() - time.timezone + 3600 * time.localtime().tm_isdst) % 86400
    if left < 60:
        time.sleep(left + 1)


def _night(p, name=""):
    return p["latest"].parent / f"nightly-{time.strftime('%Y-%m-%d')}{name}"


def _env(p, tmp_path, **extra):
    """The script's environment for a direct call: a scratch HOME, a stub
    systemctl that records."""
    ctl = tmp_path / "bin" / "systemctl"
    ctl.write_text(f'#!/bin/sh\necho "$*" >> {tmp_path}/ctl\n')
    ctl.chmod(0o755)
    keep = {k: v for k, v in os.environ.items()
            if not k.startswith("NIGHTLY_") and k != "PICAR_DESKTOP_LOCK"}
    return {**keep, "HOME": str(p["latest"].parents[3]), "NIGHTLY_EMAIL": "",
            "PICAR_DESKTOP_LOCK_DIR": str(tmp_path / "desklock"), "PICAR_OWN_SCOPE": "0",
            "PICAR_SUITE_MIN_FREE_MB": "0", "FAKE_OUT": str(p["out"]), "REAL_PY": sys.executable,
            "PATH": f"{tmp_path}/bin:{os.environ['PATH']}", **extra}


@pytest.mark.parametrize("args", [
    ["--write-units", "UNITS"], ["now"], [""], ["-h"], ["--units"], ["--units", ""],
    ["--units", "UNITS", "x"], ["--units", "--install"], ["--install", "x"], ["--uninstall", ""]])
def test_an_unknown_argument_is_refused_and_nothing_happens(nightly, tmp_path, args):  # noqa: F811
    run, push, p = nightly
    units = tmp_path / "units"
    args = [str(units) if a == "UNITS" else a for a in args]
    r = sp.run(["sh", str(p["main"] / "tools" / "nightly_suite.sh"), *args], timeout=30,
               env=_env(p, tmp_path), capture_output=True, text=True, cwd=tmp_path)
    assert r.returncode == 2 and r.stderr.startswith("nightly: ") and r.stdout == "", r
    assert not p["out"].exists() and not p["latest"].parents[3].exists()
    assert not (tmp_path / "ctl").exists() and not units.exists()
    assert not (p["main"] / ".git" / "nightly.lock").exists() and not p["wt"].exists()
    assert not list((tmp_path / "desklock").iterdir())


def test_the_units_own_command_still_runs_the_suite(nightly, tmp_path):  # noqa: F811
    run, push, p = nightly
    script, env = p["main"] / "tools" / "nightly_suite.sh", _env(p, tmp_path)
    sp.run(["sh", str(script), "--units", str(tmp_path / "units")], check=True, env=env,
           capture_output=True, timeout=30)
    line = next(x for x in (tmp_path / "units" / "picar-nightly.service").read_text().splitlines()
                if x.startswith("ExecStart="))
    m = re.fullmatch(r"ExecStart=/bin/sh -c '(.*)' \"(.*)\"", line)
    r = sp.run(["/bin/sh", "-c", m.group(1).replace("$$", "$"), m.group(2)], timeout=60,
               env={**env, "NIGHTLY_FETCH_TRIES": "0"}, capture_output=True, text=True)
    assert r.returncode == 0 and " PASS " in p["latest"].read_text(), r
    assert p["out"].exists()


def test_a_second_run_on_a_date_keeps_the_first_ones_files(nightly):  # noqa: F811
    run, push, p = nightly
    run()
    first = {_night(p, x): f"the night's own {x}\n" for x in (".log", "-probe.jsonl", "-failures.txt")}
    assert _night(p, ".log").is_file()
    for f, text in first.items():
        f.write_text(text)
    run(FAKE_SUBTESTS="1")
    second = _night(p, "-2.log").read_text()
    assert "3 failed" in second
    run()
    assert _night(p, "-2.log").read_text() == second
    assert "1 passed" in _night(p, "-3.log").read_text()
    assert {f: f.read_text() for f in first} == first


@pytest.mark.parametrize("left", [".log", "-probe.jsonl", "-failures.txt"])
def test_one_file_left_behind_moves_the_run_to_the_next_number(nightly, left):  # noqa: F811
    run, push, p = nightly
    p["latest"].parent.mkdir(parents=True)
    _night(p, left).write_text("kept\n")
    r, latest, ran = run()
    assert " PASS " in latest.splitlines()[0] and ran
    assert _night(p, left).read_text() == "kept\n" and _night(p, "-2.log").is_file()


def test_the_email_names_the_runs_own_log(nightly):  # noqa: F811
    run, push, p = nightly
    run()
    run(FAKE_SUBTESTS="1", NIGHTLY_EMAIL="me@example.com")
    assert f"Full log: {_night(p, '-2.log')}" in p["mails"].read_text()


def test_the_replaced_verdict_is_kept_under_the_new_one(nightly):  # noqa: F811
    run, push, p = nightly
    _, one, _ = run(FAKE_SUBTESTS="1")
    fail = one.splitlines()[0]
    assert " FAIL " in fail and "earlier" not in one
    _, two, _ = run()
    assert " PASS " in two.splitlines()[0]
    assert two.splitlines()[1:] == [f"earlier: {fail}"]
    _, three, _ = run(FAKE_SUBTESTS="1")
    assert " FAIL " in three.splitlines()[0]
    assert three.splitlines()[1:] == [f"earlier: {two.splitlines()[0]}", f"earlier: {fail}"]


def test_another_days_verdict_is_not_kept(nightly):  # noqa: F811
    run, push, p = nightly
    p["latest"].parent.mkdir(parents=True)
    p["latest"].write_text("2026-01-01 abc FAIL  1 failed in 1s\nearlier: 2026-01-01 - RUNNING\n")
    _, latest, _ = run()
    assert len(latest.splitlines()) == 1 and " PASS " in latest, latest


def test_a_refused_runs_line_is_kept_once_and_is_no_verdict(nightly):  # noqa: F811
    run, push, p = nightly
    p["latest"].parent.mkdir(parents=True)
    line = f"{time.strftime('%Y-%m-%d')} - SKIPPED  another nightly run holds a lock"
    p["latest"].write_text(line + "\n")
    _, latest, _ = run()
    assert " PASS " in latest.splitlines()[0] and latest.splitlines()[1:] == [line], latest


FAILS_THEN_DIES = """
import os, signal
def value():
    return 0.573
def test_a():
    assert value() < 0.5, "past its line"
def test_b():
    os.kill(os.getpid(), signal.SIGKILL)
"""


def _real_pytest(p, body, plugin=True):
    """dev gets `body` as its suite, and the plugin; the venv's python is real."""
    main = p["main"]
    stub = main / ".venv" / "bin" / "python"
    stub.write_text('#!/bin/sh\nexec "$REAL_PY" "$@"\n')
    if plugin:
        shutil.copy(os.path.join(TOOLS, "nightly_failures.py"), main / "tools")
    (main / "tests" / "test_x.py").write_text(body)
    _git(main, "add", "-A")
    _git(main, "commit", "-q", "-m", "a suite")
    _git(main, "push", "-q", "origin", "dev")


def test_a_killed_run_keeps_its_failures_text(nightly):  # noqa: F811
    run, push, p = nightly
    _real_pytest(p, FAILS_THEN_DIES)
    r, latest, _ = run(NIGHTLY_EMAIL="me@example.com", PYTEST_XDIST_WORKER="")    # this suite may be a worker
    assert "pytest killed by signal 9" in latest.splitlines()[0], latest
    assert "past its line" not in _night(p, ".log").read_text()      # pytest never said it
    kept = _night(p, "-failures.txt").read_text()
    assert re.match(r"FAILED tests/test_x\.py::test_a \(call, \d\d:\d\d:\d\d\)\n", kept), kept
    for want in ('>       assert value() < 0.5, "past its line"', "AssertionError: past its line",
                 "assert 0.573 < 0.5", "test_x.py:6: AssertionError"):
        assert want in kept, kept
    mail = p["mails"].read_text()
    assert "FAILED tests/test_x.py::test_a (call" in mail and "-failures.txt" in mail, mail


def test_a_commit_without_the_plugin_runs_as_before(nightly):  # noqa: F811
    run, push, p = nightly
    _real_pytest(p, "import os\ndef test_a():\n    assert 'NIGHTLY_FAILURES_LOG' not in os.environ\n",
                 plugin=False)
    r, latest, _ = run()
    assert " PASS " in latest.splitlines()[0], latest
    assert not _night(p, "-failures.txt").exists()


def _pytest(tmp_path, body, log, **env):
    (tmp_path / "test_in.py").write_text(body)
    (tmp_path / "pytest.ini").write_text("[pytest]\n")
    keep = {k: v for k, v in os.environ.items() if not k.startswith(("PYTEST_", "NIGHTLY_"))}
    return sp.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                   "-p", "tools.nightly_failures", "-c", str(tmp_path / "pytest.ini"),
                   str(tmp_path / "test_in.py")], cwd=os.path.dirname(TOOLS), timeout=60,
                  env={**keep, "NIGHTLY_FAILURES_LOG": str(log), **env},
                  capture_output=True, text=True)


KINDS = """
import os, pytest
@pytest.fixture
def bad():
    raise RuntimeError("no board")
@pytest.fixture
def late():
    yield
    raise RuntimeError("still running")
def test_setup(bad): pass
def test_teardown(late): pass
def test_chained():
    try:
        {}["k"]
    except KeyError as e:
        raise ValueError("no key") from e
def test_cause():
    raise ValueError("outer") from KeyError("never raised")
@pytest.mark.xfail(strict=True)
def test_strict(): pass
@pytest.mark.xfail
def test_expected(): assert 0
def test_skipped(): pytest.skip("x")
def test_env(): assert "NIGHTLY_FAILURES_LOG" not in os.environ
"""


def test_each_kind_of_failure_is_kept_and_nothing_else(tmp_path):
    log = tmp_path / "f.txt"
    r = _pytest(tmp_path, KINDS, log)
    kept = log.read_text()
    heads = [re.sub(r"\S*::(\w+) \((\w+), .*", r"\1 \2", x) for x in kept.splitlines()
             if x.startswith(("FAILED", "ERROR"))]
    assert heads == ["ERROR test_setup setup", "ERROR test_teardown teardown",
                     "FAILED test_chained call", "FAILED test_cause call",
                     "FAILED test_strict call"], kept
    for want in ("no board", "still running", "KeyError: 'k'", "ValueError: no key", "never raised",
                 "XPASS(strict)"):
        assert want in kept, kept
    assert nightly_failures.LOST_LINE not in r.stdout


def test_a_collection_error_is_kept(tmp_path):
    log = tmp_path / "f.txt"
    _pytest(tmp_path, "import no_such_module_3396\n", log)
    assert "(collection, " in log.read_text() and "no_such_module_3396" in log.read_text()


def test_no_failure_leaves_the_file_empty(tmp_path):
    log = tmp_path / "f.txt"
    assert _pytest(tmp_path, "def test_a(): pass\n", log).returncode == 0
    assert log.read_text() == ""


def test_inert_under_an_xdist_worker(tmp_path):
    log = tmp_path / "f.txt"
    _pytest(tmp_path, "def test_a(): assert 0\n", log, PYTEST_XDIST_WORKER="gw0")
    assert not log.exists()


def test_a_file_that_cannot_be_written_fails_no_test_and_is_said(tmp_path):
    body = "def test_a(): assert 0\ndef test_b(): pass\n"
    r = _pytest(tmp_path, body, tmp_path / "none" / "f.txt")
    assert r.returncode == 1 and "1 failed, 1 passed" in r.stdout, r.stdout
    assert f"{nightly_failures.LOST_LINE}: FileNotFoundError" in r.stdout


def test_a_report_with_no_readable_text_still_names_its_test(tmp_path):
    class Bad:
        def __str__(self):
            raise RuntimeError("no text")
    log = tmp_path / "f.txt"
    f = nightly_failures.Failures(str(log))
    f.keep("FAILED", "t.py::test_a", "call", Bad())
    assert log.read_text().startswith("FAILED t.py::test_a (call, ") and "RuntimeError" in log.read_text()
