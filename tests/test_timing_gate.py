# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.255: the `timing` tests run apart from the parallel fast tier -- the
marker, the inventory, and the gate's serial timing pass with its one
recorded retry (docs/plans/ros-alignment/3.255-timing-tests-gate.md)."""

import contextlib
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOLS = os.path.join(ROOT, "tools")
sys.path.insert(0, TOOLS)
import desktop_lock  # noqa: E402
import plan_section as ps  # noqa: E402

from tests.timing_tests import TIMING_TESTS, is_listed  # noqa: E402


def _collect(*args):
    r = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q",
                        "-p", "no:cacheprovider", *args], cwd=ROOT, capture_output=True,
                       text=True, env=ps.scrubbed_env())
    assert r.returncode in (0, 5), r.stdout[-2000:] + r.stderr[-2000:]
    return [l for l in r.stdout.splitlines() if "::" in l]


# ---- criterion 5: the inventory is collected and marked ----------------------

def test_every_listed_timing_test_is_collected_and_marked():
    """A rename would drop a listed test back into the parallel fast tier
    without a word: every entry must match a collected test, and exactly
    the listed ones (plus any marked inline) carry the marker."""
    files = sorted({e.split("::")[0] for e in TIMING_TESTS})
    assert files, "the inventory is empty"
    collected = _collect(*files)
    for entry in TIMING_TESTS:
        assert any(is_listed(n) and (n == entry or n.startswith(entry + "[")
                                     or n.startswith(entry + "::")) for n in collected), \
            f"{entry} matches no collected test: renamed? update tests/timing_tests.py"
    marked = set(_collect(*files, "-m", "timing"))
    assert {n for n in collected if is_listed(n)} <= marked


def test_the_subprocess_body_copies_are_timing_and_the_other_backends_are_not():
    """3.296.B: only the `hardware_remote_body` copies of the contract tests move
    to the serial pass; the same tests on every other backend stay in the fast tier."""
    collected = _collect("tests/test_robot_contract.py")
    body = [n for n in collected if "[hardware_remote_body]" in n]
    others = [n for n in collected if "[hardware_remote_body]" not in n]
    assert body and others
    assert all(is_listed(n) for n in body)
    assert not any(is_listed(n) for n in others)
    marked = set(_collect("tests/test_robot_contract.py", "-m", "timing"))
    assert marked == set(body)


def test_no_listed_test_is_one_the_fast_tier_never_runs():
    """SLOW_FILES, the UI and the live tests run only in the nightly's
    serial run; listing one here would add it to every push."""
    slow = set(ps.SLOW_FILES) | {"test_frame_source.py"}
    for entry in TIMING_TESTS:
        name = entry.split("::")[0].rsplit("/", 1)[-1]
        assert name not in slow and not name.startswith("test_ui") \
            and not name.endswith("_live.py"), entry
    assert len(TIMING_TESTS) == len(set(TIMING_TESTS)), "a duplicate entry"


def test_the_marker_is_registered():
    r = subprocess.run([sys.executable, "-m", "pytest", "--markers", "-p", "no:cacheprovider"],
                       cwd=ROOT, capture_output=True, text=True, env=ps.scrubbed_env())
    assert "@pytest.mark.timing:" in r.stdout


def test_is_listed_reads_ids_params_classes_and_files(monkeypatch):
    import tests.timing_tests as tt
    monkeypatch.setattr(tt, "_IDS", {"tests/a.py::test_x", "tests/a.py::K::test_y"})
    monkeypatch.setattr(tt, "_FILES", {"tests/b.py"})
    assert tt.is_listed("tests/a.py::test_x")
    assert tt.is_listed("tests/a.py::test_x[straight]")
    assert tt.is_listed("tests/a.py::K::test_y[1-2]")
    assert tt.is_listed("tests/b.py::anything")
    assert not tt.is_listed("tests/a.py::test_x2")
    assert not tt.is_listed("tests/a.py::test_y")
    assert not tt.is_listed("tests/c.py::test_x")


# ---- the plugin that names the failures -------------------------------------

def test_the_plugin_names_failed_tests_and_failed_fixtures(tmp_path):
    (tmp_path / "test_some.py").write_text(
        "import pytest\n"
        "@pytest.fixture\n"
        "def broken():\n    raise RuntimeError('setup')\n"
        "def test_ok():\n    pass\n"
        "def test_bad():\n    assert False\n"
        "@pytest.mark.parametrize('k', [1, 2])\n"
        "def test_p(k):\n    assert k == 1\n"
        "def test_setup(broken):\n    pass\n")
    out = tmp_path / "failed.txt"
    env = {**ps.scrubbed_env(), "PICAR_TIMING_FAILED_OUT": str(out), "PYTHONPATH": ROOT}
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                        "-p", "tools.timing_failed_ids", "test_some.py"], cwd=tmp_path, env=env,
                       capture_output=True, text=True)
    assert r.returncode == 1, r.stdout
    assert out.read_text().split() == ["test_some.py::test_bad", "test_some.py::test_p[2]",
                                       "test_some.py::test_setup"]


def test_the_plugin_says_what_failed_and_on_which_line_of_the_test(tmp_path):
    """3.396.C, criterion 8: the test's own line and the value, one line a failure,
    also when a helper raised it or a fixture did."""
    (tmp_path / "helper.py").write_text("def check(v):\n    assert v > 0.1, f'moved {v} m'\n")
    (tmp_path / "test_some.py").write_text(
        "import pytest\nfrom helper import check\n"
        "def test_ok():\n    pass\n"
        "def test_short():\n    moved = 0.0896\n    assert moved > 0.1, f'only {moved}\\nm'\n"
        "def test_help():\n    check(0.05)\n"
        "@pytest.fixture\ndef broken():\n    raise RuntimeError('no server')\n"
        "def test_setup(broken):\n    pass\n"
        "def test_missing(nosuch):\n    pass\n"
        "def test_long():\n    assert False, 'x' * 5000\n")
    out = tmp_path / "failed.txt"
    env = {**ps.scrubbed_env(), "PICAR_TIMING_FAILED_OUT": str(out),
           "PYTHONPATH": f"{ROOT}{os.pathsep}{tmp_path}"}
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                        "-p", "tools.timing_failed_ids", "test_some.py"], cwd=tmp_path, env=env,
                       capture_output=True, text=True)
    assert r.returncode == 1, r.stdout + r.stderr
    said = dict(l.split("\t") for l in (tmp_path / "failed.txt.why").read_text().splitlines())
    assert set(said) == set(out.read_text().split()) and len(said) == 5
    short = said["test_some.py::test_short"]
    assert short.startswith("call test_some.py:7: ") and "only 0.0896 m" in short
    helped = said["test_some.py::test_help"]
    assert helped.startswith("call test_some.py:9: ") and "moved 0.05 m" in helped
    assert "raised at helper.py:2" in helped
    assert said["test_some.py::test_setup"].startswith("setup ") \
        and "no server" in said["test_some.py::test_setup"]
    assert "nosuch" in said["test_some.py::test_missing"]
    assert len(said["test_some.py::test_long"]) < 500


# ---- the timing pass: serial, exclusive, one recorded retry -----------------

@pytest.fixture
def gate(tmp_path, monkeypatch):
    """run_tests with pytest and the lock faked: `script` is the exit code of
    each pytest run in order, and the ids each failing one names."""
    held, runs, script, capped = [], [], [], []

    @contextlib.contextmanager
    def fake(mode, why="", wait=True, queue=True, **_):   # 3.403: priority, default
        held.append(mode if queue else f"{mode}, unqueued")
        yield mode

    def fake_pytest(py, root, args, seen, extra_env=None, **kw):
        rc, ids, *why = script.pop(0)
        runs.append((list(args), seen))
        capped.append(kw.get("capped", False))
        if extra_env and ids:
            with open(extra_env["PICAR_TIMING_FAILED_OUT"], "w") as f:
                f.writelines(i + "\n" for i in ids)
        if extra_env and why:
            with open(extra_env["PICAR_TIMING_FAILED_OUT"] + ".why", "w") as f:
                f.writelines(w + "\n" for w in why)
        return rc

    monkeypatch.setattr(desktop_lock, "held", fake)

    @contextlib.contextmanager
    def slot(why="", out=None, poll_s=1.0):     # 3.326: no real slot or memory wait
        yield None
    monkeypatch.setattr(desktop_lock, "suite_slot", slot)
    # The suite itself may run under `ready`'s shared hold: its own lock
    # file, so the up-front exclusive check sees no parent's hold.
    monkeypatch.setenv("PICAR_DESKTOP_LOCK_DIR", str(tmp_path))
    monkeypatch.delenv(desktop_lock.ENV, raising=False)
    monkeypatch.delenv("PICAR_HEAVY_LOCK", raising=False)
    monkeypatch.setattr(ps, "_pytest", fake_pytest)
    monkeypatch.setattr(ps, "parallel_args", lambda py, root: ["-n", "2", "--dist", "loadfile"])
    monkeypatch.setattr(ps, "gate_dir", lambda: str(tmp_path))
    return type("G", (), {"held": held, "runs": runs, "script": script, "capped": capped,
                          "log": tmp_path / ps.TIMING_LOG})


def test_the_timing_tests_leave_the_fast_tier_and_run_serially_after_it(gate):
    gate.script += [(0, []), (0, [])]
    assert ps.run_tests(ROOT, full=False)
    (fast, fseen), (timing, tseen) = gate.runs
    assert gate.held == ["shared, unqueued", "exclusive"]
    assert (fseen, tseen) == ("shared", "exclusive")
    assert gate.capped == [True, False]       # 3.391: the memory cap on the fast tier only
    assert fast[fast.index("-m"):][:2] == ["-m", "not timing"] and "-n" in fast
    assert timing[timing.index("-m"):][:2] == ["-m", "timing"] and "-n" not in timing
    # The same files as the fast tier: the slow, UI and live ones stay out.
    assert [a for a in timing if a.startswith("--ignore")] == \
           [a for a in fast if a.startswith("--ignore")]
    assert not gate.log.exists()


def test_a_failed_fast_tier_never_takes_the_exclusive_lock(gate):
    gate.script += [(1, [])]
    assert not ps.run_tests(ROOT, full=False)
    assert gate.held == ["shared, unqueued"] and len(gate.runs) == 1


def test_a_failure_is_retried_once_and_a_pass_then_is_recorded(gate, capsys):
    gate.script += [(0, []), (1, ["tests/t.py::test_a[x]", "tests/t.py::test_b"]), (0, [])]
    assert ps.run_tests(ROOT, full=False)
    retry, seen = gate.runs[2]
    assert retry[:2] == ["tests/t.py::test_a[x]", "tests/t.py::test_b"] and seen == "exclusive"
    assert gate.held == ["shared, unqueued", "exclusive"]     # the retry: the same hold
    assert "RETRIED" in capsys.readouterr().out
    line = gate.log.read_text()
    assert "passed on its retry" in line and "tests/t.py::test_b" in line and "load" in line


def test_a_second_failure_fails_the_gate_and_is_recorded(gate, capsys):
    gate.script += [(0, []), (1, ["tests/t.py::test_a"]), (1, ["tests/t.py::test_a"])]
    assert not ps.run_tests(ROOT, full=False)
    assert len(gate.runs) == 3                              # never a third try
    assert "FAILED twice" in gate.log.read_text()
    assert "RETRIED" not in capsys.readouterr().out


def test_the_log_keeps_what_each_failure_said(gate, tmp_path, monkeypatch):
    """3.396.C, criterion 8: under the entry, indented, so an entry is still
    one line that starts with a date."""
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    t = "tests/t.py::test_a"
    gate.script += [(0, []), (1, [t], f"{t}\tcall tests/t.py:85: assert 0.0896 > 0.1"), (0, []),
                    (0, []), (1, [t], f"{t}\tcall tests/t.py:85: assert 0.09 > 0.1"),
                    (1, [t], f"{t}\tcall tests/t.py:91: assert 0.7 < 0.5")]
    assert ps.run_tests(ROOT, full=False)
    assert not ps.run_tests(ROOT, full=False)
    one, a, two, b, c = gate.log.read_text().splitlines()
    assert "passed on its retry" in one and "FAILED twice" in two
    assert a == f"    1st {t}\tcall tests/t.py:85: assert 0.0896 > 0.1"
    assert b.startswith("    1st ") and ":85: assert 0.09" in b
    assert c.startswith("    2nd ") and ":91: assert 0.7" in c
    assert not list(tmp_path.glob("timing-failed-*")), "a scratch file was left behind"


def test_a_retry_that_dies_early_does_not_repeat_the_first_failure(gate):
    t = "tests/t.py::test_a"
    gate.script += [(0, []), (1, [t], f"{t}\tcall tests/t.py:85: assert 0"), (4, [])]
    assert not ps.run_tests(ROOT, full=False)
    assert gate.log.read_text().count("assert 0") == 1


@pytest.mark.parametrize("rc", [2, 3, 4])
def test_a_broken_or_interrupted_pass_is_not_retried(gate, rc):
    """Thermos: a run killed after one failure names that failure but left
    the rest unrun; retrying the one would pass a gate most tests never saw."""
    gate.script += [(0, []), (rc, ["tests/t.py::test_a"])]
    assert not ps.run_tests(ROOT, full=False)
    assert len(gate.runs) == 2 and not gate.log.exists()


def test_no_timing_test_collected_passes(gate):
    gate.script += [(0, []), (5, [])]
    assert ps.run_tests(ROOT, full=False)


def test_the_full_suite_is_unchanged(gate):
    gate.script += [(0, [])]
    assert ps.run_tests(ROOT, full=True)
    (args, seen), = gate.runs
    assert args == ["tests/"] and seen == "exclusive" and gate.held == ["exclusive"]
    assert gate.capped == [False]


def test_under_a_shared_hold_the_timing_pass_refuses(tmp_path, monkeypatch):
    """A session that wrapped its push in `desktop_lock.py shared` cannot
    take the exclusive lock beneath it: the gate says so and records no
    pass, rather than time the tests beside load."""
    monkeypatch.setenv("PICAR_DESKTOP_LOCK_DIR", str(tmp_path))
    monkeypatch.delenv("PICAR_HEAVY_LOCK", raising=False)
    ran = []
    monkeypatch.setattr(ps, "_pytest", lambda py, root, args, seen, extra_env=None, **kw:
                        ran.append(args) or 0)
    h = desktop_lock.acquire("shared", "test parent")
    try:
        monkeypatch.setenv(desktop_lock.ENV, desktop_lock.token("shared"))
        with pytest.raises(SystemExit, match="desktop lock"):
            ps.run_tests(ROOT, full=False)
        assert ran == [], "refused only after the fast tier had run"
    finally:
        h.release()
