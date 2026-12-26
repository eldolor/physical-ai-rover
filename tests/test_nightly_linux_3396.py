# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_nightly_linux_3396.py

3.396.B: the nightly on Linux. The systemd units, the wait for memory, the
memory scope, the retry owners under the verdict, and the plan board's line.
Runs the real script on 3.76 J's scratch origin (its `nightly` fixture). No
unit is ever installed or enabled here.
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

sys.path.insert(0, TOOLS)
import plan_claims  # noqa: E402
import retry_owners  # noqa: E402

A = "tests/test_a.py::test_flaky"
B = "tests/test_b.py::test_twice"


def test_a_low_memory_night_is_skipped_and_says_so(nightly):  # noqa: F811
    run, push, p = nightly
    r, latest, ran = run(PICAR_SUITE_MIN_FREE_MB="99999999", NIGHTLY_MEM_WAIT_S="1",
                         NIGHTLY_EMAIL="me@example.com")
    assert r.returncode == 0 and ran == "", (latest, ran)
    assert re.search(r" SKIPPED  nightly: low memory for 1 s: \d+ MB of room, "
                     r"the suite starts at 99999999 MB", latest.splitlines()[0]), latest
    assert not p["mails"].exists()


def test_the_lock_is_let_go_after_a_low_memory_night(nightly):  # noqa: F811
    run, push, p = nightly
    run(PICAR_SUITE_MIN_FREE_MB="99999999", NIGHTLY_MEM_WAIT_S="1")
    r, latest, ran = run(NIGHTLY_LOCK_WAIT_S="1")
    assert " PASS " in latest.splitlines()[0] and ran, latest


@pytest.mark.parametrize("now,runs", [
    ("00:59", False), ("01:00", True), ("03:00", True), ("03:01", False), ("12:40", False)])
def test_the_unit_starts_the_suite_only_in_its_window(nightly, tmp_path, now, runs):  # noqa: F811
    """A missed night is caught up when the desktop next starts, maybe at noon."""
    run, push, p = nightly
    (tmp_path / "clock").write_text(now)
    r, latest, ran = run(NIGHTLY_WINDOW="01:00-03:00", NIGHTLY_CLOCK=str(tmp_path / "clock"),
                         NIGHTLY_EMAIL="me@example.com")
    assert r.returncode == 0 and bool(ran) is runs, (latest, ran)
    if runs:
        assert " PASS " in latest.splitlines()[0]
    else:
        assert latest.splitlines()[0].endswith(
            f" SKIPPED  nightly: outside the start window 01:00-03:00: it is {now}, "
            "the suite was not started"), latest
    assert not p["mails"].exists()


def test_a_lock_wait_that_outlasts_the_window_starts_nothing(nightly, tmp_path):  # noqa: F811
    run, push, p = nightly
    clock, desk = tmp_path / "clock", tmp_path / "desklock"
    clock.write_text("01:00")
    go = tmp_path / "go"
    held = sp.Popen([sys.executable, "-c",
                     "import sys, time, os; sys.path.insert(0, sys.argv[1]); import desktop_lock as d\n"
                     "h = d.acquire('exclusive', 'a test', until=time.monotonic() + 20)\n"
                     "print('held', flush=True)\n"
                     "while not os.path.exists(sys.argv[2]): time.sleep(0.05)\n"
                     "h.release()", TOOLS, str(go)],
                    env={**{k: v for k, v in os.environ.items() if k != "PICAR_DESKTOP_LOCK"},
                         "PICAR_DESKTOP_LOCK_DIR": str(desk)}, stdout=sp.PIPE, text=True)
    try:
        assert held.stdout.readline() == "held\n"
        env = dict(NIGHTLY_WINDOW="01:00-03:00", NIGHTLY_CLOCK=str(clock), NIGHTLY_LOCK_WAIT_S="40")
        night = p["start"](**env)
        log = p["latest"].parent / f"nightly-{time.strftime('%Y-%m-%d')}.log"
        end = time.monotonic() + 20
        while not (log.is_file() and "01:00 is inside" in log.read_text()):
            assert time.monotonic() < end and night.poll() is None
            time.sleep(0.05)
        clock.write_text("03:01")
        go.write_text("")
        night.communicate(timeout=40)
    finally:
        go.write_text("")
        held.wait(timeout=20)
    assert "outside the start window 01:00-03:00: it is 03:01" in p["latest"].read_text()
    assert night.returncode == 0 and not p["out"].exists()
    clock.write_text("02:59")                    # and the lock was let go
    r, latest, ran = run(**{**env, "NIGHTLY_LOCK_WAIT_S": "1"})
    assert " PASS " in latest.splitlines()[0] and ran, latest


def test_a_start_by_hand_has_no_window(nightly, tmp_path):  # noqa: F811
    run, push, p = nightly
    (tmp_path / "clock").write_text("12:40")
    r, latest, ran = run(NIGHTLY_CLOCK=str(tmp_path / "clock"))
    assert " PASS " in latest.splitlines()[0] and ran, latest


def test_the_suite_runs_in_a_capped_scope(nightly, tmp_path):  # noqa: F811
    """A stub `systemd-run` records its arguments and runs the command."""
    run, push, p = nightly
    seen = tmp_path / "scopes"
    stub = tmp_path / "bin" / "systemd-run"
    stub.write_text(f'#!/bin/sh\necho "$*" >> {seen}\n'
                    'while [ "$1" != "--" ]; do shift; done; shift; exec "$@"\n')
    stub.chmod(0o755)
    r, latest, ran = run(PICAR_OWN_SCOPE="", NIGHTLY_TIMEOUT_S="50")
    assert " PASS " in latest.splitlines()[0] and ran, latest
    line = next(x for x in seen.read_text().splitlines() if "pytest tests/" in x)
    for want in ("MemoryMax=8G", "OOMPolicy=stop", "RuntimeMaxSec=170", "--unit picar-nightly-suite-"):
        assert want in line, line


def _with_retries(p):
    """The scratch dev with the owners tool and two test files, and a log in
    which A was retried three times and B twice."""
    main = p["main"]
    for f in ("retry_owners.py", "plan_section.py"):
        shutil.copy(os.path.join(TOOLS, f), main / "tools" / f)
    (main / "tests" / "test_a.py").write_text('# AGPL-3.0-only\n"""3.900.A: a."""\n')
    (main / "tests" / "test_b.py").write_text('"""3.900: b."""\n')
    d = main / "docs" / "plans" / "ros-alignment"
    d.mkdir(parents=True)
    (d / "3.900-x.md").write_text("# 3.900 x\n\n*Owner: desktop.*\n")
    _git(main, "add", "-A")
    _git(main, "commit", "-q", "-m", "retries")
    _git(main, "push", "-q", "origin", "dev")
    gate = main / ".git" / "plan-gate"
    gate.mkdir()
    day = time.strftime("%Y-%m-%d")
    (gate / "timing-retries.log").write_text(
        "".join(f"{day}T0{i}:00:00 abc passed on its retry; load 1 1 1 then 1 1 1: {A}"
                f"{' ' + B if i < 3 else ''}\n    {B}: assert 1 == 2\n" for i in (1, 2, 3)))


def test_three_retries_are_named_with_their_owner_and_two_are_not(nightly):  # noqa: F811
    run, push, p = nightly
    _with_retries(p)
    r, latest, ran = run()
    first, *rest = latest.splitlines()
    assert " PASS " in first, latest
    assert rest == [f"flaky: {A} 3 retries, last {time.strftime('%Y-%m-%d')} (owner desktop, 3.900)"]


def test_the_failure_email_names_them_too(nightly):  # noqa: F811
    run, push, p = nightly
    _with_retries(p)
    r, latest, ran = run(FAKE_SUBTESTS="1", NIGHTLY_EMAIL="me@example.com")
    assert " FAIL " in latest.splitlines()[0]
    assert "3 retries" in p["mails"].read_text() and B not in p["mails"].read_text()


def test_an_owner_is_never_guessed(tmp_path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_a.py").write_text("# AGPL-3.0-only\n# Python 3.12 only-ish\n")
    text = "".join(f"2026-12-0{i}T0 x: {A} {B}\n" for i in (1, 2, 3))
    assert retry_owners.report(text, str(tmp_path), "2027-01-03") == []     # quiet for 31 days
    assert retry_owners.report(text, str(tmp_path), "2027-01-02") == [
        f"flaky: {A} 3 retries, last 2026-12-03 (no owner, 3.12)",
        f"flaky: {B} 3 retries, last 2026-12-03 (test file gone)"]


def test_units_are_written_and_nothing_is_enabled(nightly, tmp_path):  # noqa: F811
    run, push, p = nightly
    ctl = tmp_path / "bin" / "systemctl"
    ctl.write_text(f'#!/bin/sh\necho "$*" >> {tmp_path}/ctl\n')
    ctl.chmod(0o755)
    out = tmp_path / "units"
    home = p["latest"].parents[3]
    env = {**os.environ, "HOME": str(home), "PATH": f"{tmp_path}/bin:{os.environ['PATH']}",
           "NIGHTLY_TIMEOUT_S": "100", "NIGHTLY_LOCK_WAIT_S": "10", "NIGHTLY_MEM_WAIT_S": "5"}
    r = sp.run(["sh", str(p["main"] / "tools" / "nightly_suite.sh"), "--units", str(out)],
               env=env, capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    assert not (tmp_path / "ctl").exists() and not (home / ".config").exists()
    service, timer = ((out / f"picar-nightly.{k}").read_text() for k in ("service", "timer"))
    assert "TimeoutStartSec=1915\n" in service and "OOMPolicy=continue" in service
    assert "OnCalendar=*-*-* 01:00:00\nPersistent=true" in timer
    assert "Environment=NIGHTLY_WINDOW=01:00-03:00\n" in service
    if shutil.which("systemd-analyze"):
        v = sp.run(["systemd-analyze", "--user", "verify", str(out / "picar-nightly.service")],
                   capture_output=True, text=True, timeout=60)
        assert "picar-nightly" not in v.stderr, v.stderr


def test_the_units_command_runs_devs_script_not_the_checkouts(nightly, tmp_path):  # noqa: F811
    """The main checkout is left behind by months: the unit takes the script
    from origin/dev."""
    run, push, p = nightly
    out = tmp_path / "units"
    main = p["main"]
    sp.run(["sh", str(main / "tools" / "nightly_suite.sh"), "--units", str(out)], check=True,
           capture_output=True, timeout=30)
    exec_line = next(x for x in (out / "picar-nightly.service").read_text().splitlines()
                     if x.startswith("ExecStart="))
    m = re.fullmatch(r"ExecStart=/bin/sh -c '(.*)' \"(.*)\"", exec_line)
    script, root = m.group(1).replace("$$", "$"), m.group(2)
    assert root == str(main)
    devs = main / "tools" / "nightly_suite.sh"
    devs.write_text("echo from-dev\n")
    _git(main, "commit", "-q", "-am", "dev's script")
    _git(main, "push", "-q", "origin", "dev")
    _git(main, "reset", "-q", "--hard", "HEAD~1")
    for _ in range(2):                  # again with origin gone: last night's copy
        r = sp.run(["/bin/sh", "-c", script, root], capture_output=True, text=True, timeout=30,
                   env={**os.environ, "NIGHTLY_FETCH_TRIES": "0"})
        assert r.stdout == "from-dev\n", (r.stdout, r.stderr)
        _git(main, "update-ref", "-d", "refs/remotes/origin/dev")
        _git(main, "remote", "set-url", "origin", "/nonexistent")


@pytest.mark.parametrize("line,age_h,want", [
    ("2026-12-20 abc PASS  5 passed in 1s", 5, ""),
    ("2026-12-20 - RUNNING  started 03:00", 1, ""),
    ("2026-12-20 abc FAIL  1 failed in 1s", 5, "NIGHTLY: 2026-12-20 abc FAIL"),
    ("2026-12-20 abc SKIPPED  nightly: desktop busy", 5, "NIGHTLY: 2026-12-20 abc SKIPPED"),
    ("2026-12-20 abc PASS  5 passed in 1s", 49, "NIGHTLY: nothing reported for 49 h"),
    ("", 1, "NIGHTLY: "),
    (None, 0, "NIGHTLY: enabled, no night has reported yet")])
def test_the_board_shows_a_night_a_person_should_look_at(tmp_path, line, age_h, want):
    latest = tmp_path / ".local" / "state" / "vision-picar" / "nightly-latest.txt"
    latest.parent.mkdir(parents=True)
    if line is not None:
        latest.write_text(line + "\n")
        os.utime(latest, (1e9, 1e9))
    now = 1e9 + age_h * 3600
    assert plan_claims.nightly_note(str(tmp_path), now) == ""      # not installed: silent
    timer = tmp_path / ".config" / "systemd" / "user" / "timers.target.wants" / "picar-nightly.timer"
    timer.parent.mkdir(parents=True)
    timer.write_text("")
    note = plan_claims.nightly_note(str(tmp_path), now)
    assert note.startswith(want) and bool(note) == bool(want), note


def test_the_boards_rows_do_not_depend_on_the_nightly(monkeypatch, capsys):
    """The note goes to stderr: past a filter on the rows, never into them."""
    monkeypatch.setattr(plan_claims, "nightly_note", lambda: "NIGHTLY: x FAIL")
    monkeypatch.setattr(plan_claims, "cmd_board", lambda **kw: "no open steps")
    plan_claims.main(["board"])
    out = capsys.readouterr()
    assert out.out == "no open steps\n" and out.err == "NIGHTLY: x FAIL\n"


def _scope_stub(tmp_path, say=""):
    """A stub `systemd-run` that records its arguments and the probe's file,
    prints `say` as the suite would, and runs the command."""
    seen = tmp_path / "scopes"
    stub = tmp_path / "bin" / "systemd-run"
    stub.write_text(f'#!/bin/sh\necho "$* probe=${{NIGHTLY_PROBE_LOG:-none}}" >> {seen}\n'
                    + (f'echo "{say}"\n' if say else "")
                    + 'while [ "$1" != "--" ]; do shift; done; shift; exec "$@"\n')
    stub.chmod(0o755)
    return seen


def test_the_probe_is_loaded_only_from_a_commit_that_has_it(nightly, tmp_path):  # noqa: F811
    """3.396.F: no `-p tools.nightly_probe` and no file named on a commit
    without the probe; both, with the night's own file, on one with it."""
    run, push, p = nightly
    seen = _scope_stub(tmp_path)
    r, latest, ran = run(PICAR_OWN_SCOPE="", NIGHTLY_TIMEOUT_S="50")
    line = next(x for x in seen.read_text().splitlines() if "pytest tests/" in x)
    assert " PASS " in latest.splitlines()[0] and "nightly_probe" not in line, line
    assert line.endswith("probe=none"), line
    main = p["main"]
    shutil.copy(os.path.join(TOOLS, "nightly_probe.py"), main / "tools" / "nightly_probe.py")
    _git(main, "add", "-A")
    _git(main, "commit", "-q", "-m", "probe")
    _git(main, "push", "-q", "origin", "dev")
    seen.unlink()
    r, latest, ran = run(PICAR_OWN_SCOPE="", NIGHTLY_TIMEOUT_S="50")
    line = next(x for x in seen.read_text().splitlines() if "pytest tests/" in x)
    day = time.strftime("%Y-%m-%d")
    assert " PASS " in latest.splitlines()[0] and "-p tools.nightly_probe" in line, line
    assert line.endswith(f"/nightly-{day}-2-probe.jsonl"), line      # the date's second run (3.396.I)
    assert "probe off" not in latest, latest


def test_a_probe_that_turned_itself_off_is_on_the_report_line(nightly, tmp_path):  # noqa: F811
    run, push, p = nightly
    _scope_stub(tmp_path, say="nightly probe: off: write failed (OSError: full) at test 3")
    r, latest, ran = run(PICAR_OWN_SCOPE="", NIGHTLY_TIMEOUT_S="50")
    first = latest.splitlines()[0]
    assert " PASS " in first, latest
    assert first.endswith("(probe off: write failed (OSError: full) at test 3)"), first
