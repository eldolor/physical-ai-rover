# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.396.G: the gate keeps its whole output in a file, and a failure names
its tests and that file
(docs/plans/ros-alignment/3.396-push-gate-ui-nightly.md, criteria 1-5).
Each test runs a small planted pytest through `plan_section._pytest`, as the
gate runs the fast tier, with the gate's directory moved into tmp_path."""

import os
import sys
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import plan_section as ps  # noqa: E402

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="the gate's desktop")

PLANTED = '''
import pytest

def test_pass():
    print("planted output")

def test_fail():
    assert 1 == 2, "planted failure"
'''


@pytest.fixture
def gate(tmp_path, monkeypatch):
    """A planted project, and the gate's directory in tmp_path."""
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "pytest.ini").write_text("[pytest]\n")
    (proj / "test_planted.py").write_text(PLANTED)
    gd = tmp_path / "plan-gate"
    gd.mkdir()
    monkeypatch.setattr(ps, "gate_dir", lambda: str(gd))
    monkeypatch.setenv("PICAR_OWN_SCOPE", "0")
    for k in list(os.environ):
        if k.startswith("PYTEST_"):
            monkeypatch.delenv(k)
    return proj, gd


def _run(proj, *args):
    return ps._pytest(sys.executable, str(proj), ["-c", str(proj / "pytest.ini"), "-s",
                                                  *(args or ["test_planted.py"])], None)


def _logs(gd):
    d = gd / ps.GATE_LOGS
    return sorted(d.iterdir()) if d.is_dir() else []


def test_the_log_holds_every_line_the_run_printed_and_the_exit_code_is_kept(gate, capfd):
    proj, gd = gate
    plain = _run(proj)
    capfd.readouterr()
    with ps.gate_log(str(proj)) as log:
        rc = _run(proj)
    out = capfd.readouterr().out
    assert rc == plain == 1
    (path,) = _logs(gd)
    assert str(path) == log.path
    text = path.read_text()
    body = "".join(x for x in text.splitlines(keepends=True) if not x.startswith("=== "))
    assert "planted output" in body and "1 failed, 1 passed" in body, text
    assert body in out                                   # the same bytes, in order
    assert text.splitlines()[0].startswith("=== ") and text.splitlines()[-1] == "=== exit 1"


def test_a_failure_prints_the_logs_path_and_its_failed_lines(gate, capfd):
    proj, gd = gate
    with ps.gate_log(str(proj)) as log:
        _run(proj)
    out = capfd.readouterr().out
    assert f"gate log: {log.path}\n" in out, out
    assert "  FAILED test_planted.py::test_fail - AssertionError: planted failure" in out, out


def test_a_passing_run_prints_neither(gate, capfd):
    proj, gd = gate
    with ps.gate_log(str(proj)):
        assert _run(proj, "test_planted.py::test_pass") == 0
    out = capfd.readouterr().out
    assert "gate log" not in out and "planted output" in out, out
    assert len(_logs(gd)) == 1


def test_past_twenty_failures_it_says_how_many_more(gate, capfd):
    proj, gd = gate
    (proj / "test_many.py").write_text(
        "import pytest\n@pytest.mark.parametrize('i', range(23))\n"
        "def test_x(i):\n    assert False\n")
    with ps.gate_log(str(proj)):
        _run(proj, "test_many.py")
    out = capfd.readouterr().out
    shown = [x for x in out.splitlines() if x.startswith("  FAILED test_many.py")]
    assert len(shown) == ps.GATE_LOG_NAMES and "  and 3 more" in out, out


def test_a_log_that_cannot_be_opened_says_so_once_and_changes_no_verdict(gate, capfd):
    proj, gd = gate
    (gd / ps.GATE_LOGS).write_text("a file where the directory goes")
    with ps.gate_log(str(proj)):
        rc = _run(proj)
        rc2 = _run(proj)
    out = capfd.readouterr().out
    assert rc == rc2 == 1 and "planted output" in out
    assert out.count("gate log: off (cannot open it") == 1, out
    assert "gate log: none (cannot open it" in out


@pytest.mark.skipif(not os.path.exists("/dev/full"), reason="needs /dev/full")
def test_a_log_whose_write_fails_says_so_once_and_changes_no_verdict(gate, capfd):
    proj, gd = gate
    with ps.gate_log(str(proj)) as log:
        log.f.close()
        log.f = open("/dev/full", "ab", buffering=0)
        rc = _run(proj)
        assert _run(proj, "test_planted.py::test_pass") == 0
    out = capfd.readouterr().out
    assert rc == 1 and "1 failed, 1 passed" in out
    assert out.count("gate log: off (write failed") == 1, out


def test_past_thirty_logs_the_oldest_go_and_other_files_stay(gate):
    proj, gd = gate
    d = gd / ps.GATE_LOGS
    d.mkdir()
    old = [f"202612{day:02d}-010000-abcdef123-{day}.log" for day in range(1, 36)]
    for name in old:
        (d / name).write_text("x")
    for other in ("notes.txt", "20261201-010000-abcdef123-1.log.bak", "timing-retries.log"):
        (d / other).write_text("keep")
    with ps.gate_log(str(proj)) as log:
        pass
    names = sorted(p.name for p in d.iterdir())
    own = [n for n in names if ps._GATE_LOG_RE.match(n)]
    assert len(own) == ps.GATE_LOG_KEEP and os.path.basename(log.path) in own
    assert set(old[-(ps.GATE_LOG_KEEP - 1):]) <= set(own) and old[0] not in own
    assert {"notes.txt", "20261201-010000-abcdef123-1.log.bak", "timing-retries.log"} <= set(names)


def test_a_process_a_test_left_holding_the_pipe_cannot_hold_the_gate(gate, capfd):
    proj, gd = gate
    (proj / "test_leak.py").write_text(
        "import subprocess, sys\n"
        "def test_leak():\n"
        "    subprocess.Popen(['sleep', '30'], start_new_session=True)\n")
    t = time.monotonic()
    with ps.gate_log(str(proj)):
        assert _run(proj, "test_leak.py") == 0
    assert time.monotonic() - t < 15


def test_one_gate_run_is_one_log(gate):
    proj, gd = gate
    with ps.gate_log(str(proj)) as a:
        with ps.gate_log(str(proj)) as b:
            _run(proj, "test_planted.py::test_pass")
        _run(proj, "test_planted.py::test_pass")
    assert a is b and len(_logs(gd)) == 1
    assert (gd / ps.GATE_LOGS / os.path.basename(a.path)).read_text().count("=== exit 0") == 2


def test_only_the_short_summary_names_failures_not_logged_errors(gate, capfd):
    proj, gd = gate
    (proj / "test_logs.py").write_text(
        "import logging\n"
        "def test_noisy():\n"
        "    for i in range(25):\n"
        "        logging.getLogger('srv').error('boom %d', i)\n"
        "    print('FAILED to start, as printed by a test')\n"
        "    assert False\n")
    with ps.gate_log(str(proj)):
        ps._pytest(sys.executable, str(proj), ["-c", str(proj / "pytest.ini"), "test_logs.py"], None)
    out = capfd.readouterr().out
    assert "ERROR    srv:" in out                                 # it was printed, in the log section
    named = [x for x in out.splitlines() if x.startswith("  FAILED ") or x.startswith("  ERROR ")]
    assert named == ["  FAILED test_logs.py::test_noisy - assert False"], out


def test_a_terminal_that_goes_away_keeps_the_log_and_the_verdict(gate, monkeypatch, capfd):
    proj, gd = gate

    class Gone:
        def write(self, b):
            raise BrokenPipeError(32, "Broken pipe")

        def flush(self):
            pass

    class Out:
        buffer = Gone()

        def write(self, s):
            return len(s)

        def flush(self):
            pass

    with ps.gate_log(str(proj)) as log:
        monkeypatch.setattr(sys, "stdout", Out())
        rc = _run(proj)
        monkeypatch.undo()
    assert rc == 1
    assert "1 failed, 1 passed" in open(log.path).read()


def test_a_process_left_writing_to_the_pipe_cannot_hold_the_gate(gate):
    proj, gd = gate
    (proj / "test_chatty.py").write_text(
        "import subprocess, sys\n"
        "def test_chatty():\n"
        "    subprocess.Popen([sys.executable, '-c', 'import time\\nwhile True:\\n"
        "    print(\"tick\", flush=True); time.sleep(0.05)'], start_new_session=True)\n")
    t = time.monotonic()
    with ps.gate_log(str(proj)):
        assert _run(proj, "test_chatty.py") == 0
    assert time.monotonic() - t < 15


def test_a_retried_run_need_not_name_its_failures(gate, capfd):
    proj, gd = gate
    with ps.gate_log(str(proj)), ps._unnamed_failures():
        rc = ps._pytest(sys.executable, str(proj), ["-c", str(proj / "pytest.ini"),
                                                    "test_planted.py"], None)
    out = capfd.readouterr().out
    assert rc == 1 and "1 failed" in out and "gate log:" not in out, out


def test_the_suites_own_runs_of_the_gate_write_no_log(gate, monkeypatch):
    proj, gd = gate
    monkeypatch.setattr(ps, "_run_tests", lambda root, full, files: bool(ps._GATE_LOG) or "none")
    assert ps.run_tests(str(proj), full=False) == "none"          # PYTEST_CURRENT_TEST is set
    assert _logs(gd) == []


def test_the_real_run_tests_opens_a_gate_log_outside_a_test(gate, monkeypatch):
    proj, gd = gate
    seen = []
    monkeypatch.setattr(ps, "_run_tests", lambda root, full, files: seen.append(
        ps._GATE_LOG[-1].path if ps._GATE_LOG else None) or True)
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.delenv("PICAR_GATE_LOG", raising=False)
    assert ps.run_tests(str(proj), full=False)
    (path,) = _logs(gd)
    assert seen == [str(path)] and not ps._GATE_LOG
    monkeypatch.setenv("PICAR_GATE_LOG", "0")
    assert ps.run_tests(str(proj), full=False) and seen[-1] is None


def test_a_childs_prints_keep_their_order_through_the_pipe(gate):
    proj, gd = gate
    (proj / "test_order.py").write_text(
        "import sys\n"
        "def test_order():\n"
        "    print('first, on stdout')\n"
        "    sys.stderr.write('second, on stderr\\n')\n")
    with ps.gate_log(str(proj)) as log:
        assert _run(proj, "test_order.py") == 0
    text = open(log.path).read()
    assert text.index("first, on stdout") < text.index("second, on stderr"), text


TIMED = '''
import os, pytest

@pytest.mark.timing
def test_flaky():
    mark = os.path.join(os.path.dirname(__file__), "tried")
    if not os.path.exists(mark):
        open(mark, "w").close()
        assert False, "late on the first try"

@pytest.mark.timing
def test_late():
    assert False, "late every time"

@pytest.mark.timing
def test_on_time():
    pass
'''


@pytest.fixture
def timing(gate, monkeypatch):
    """run_timing_pass on a planted project: its lock faked, its plugins real."""
    import contextlib

    import desktop_lock
    proj, gd = gate
    (proj / "pytest.ini").write_text("[pytest]\nmarkers =\n    timing: wall clock\n")
    (proj / "tests").mkdir()

    @contextlib.contextmanager
    def held(mode, why="", wait=True, queue=True, **_):
        yield None

    monkeypatch.setattr(desktop_lock, "held", held)
    monkeypatch.setattr(ps, "SLOW_TESTS", [])
    monkeypatch.setattr(ps, "venv_python", lambda root: sys.executable)
    monkeypatch.setenv("PYTHONPATH", ROOT)                      # -p tools.timing_failed_ids
    return proj, gd


def test_the_timing_pass_first_try_is_quiet_and_its_retry_names_what_still_fails(timing, capfd):
    proj, gd = timing
    (proj / "tests" / "test_timed.py").write_text(TIMED)
    with ps.gate_log(str(proj)) as log:
        assert not ps.run_timing_pass(sys.executable, str(proj))
    out = capfd.readouterr().out
    assert out.count("gate log: ") == 1, out                     # the retry's, not the first try's
    named = [x for x in out.splitlines() if x.startswith("  FAILED ")]
    assert named == ["  FAILED tests/test_timed.py::test_late - AssertionError: late every time"], out
    assert out.index("running them once more") < out.index(f"gate log: {log.path}")
    text = open(log.path).read()
    assert text.count("=== exit 1") == 2 and "late on the first try" in text


def test_a_timing_pass_that_is_not_retried_names_its_log(timing, capfd):
    proj, gd = timing
    (proj / "tests" / "test_broken.py").write_text("def test_x(:\n")
    with ps.gate_log(str(proj)) as log:
        assert not ps.run_timing_pass(sys.executable, str(proj))
    out = capfd.readouterr().out
    assert f"not retried (gate log: {log.path})" in out, out
