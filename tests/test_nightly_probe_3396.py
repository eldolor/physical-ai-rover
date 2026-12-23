# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_nightly_probe_3396.py

3.396.F criterion 2: the nightly's per-test probe (`tools/nightly_probe.py`).
Each test runs a small pytest of its own in a child process with the probe
loaded, as the nightly loads it, and reads the lines it wrote.
"""

import json
import os
import subprocess as sp
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from tools import nightly_probe  # noqa: E402

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads /proc")

INNER = '''
import gc, os, threading, time
import pytest

KEEP = []

def test_pass():
    pass

def test_fail():
    time.sleep(0.01)
    assert False

@pytest.mark.skip(reason="skipped")
def test_skip():
    pass

def test_gc():
    for _ in range(2000):
        a = []; a.append(a)
    gc.collect(2)

def test_thread():
    t = threading.Thread(target=time.sleep, args=(3,), daemon=True)
    t.start()
    KEEP.append(t)

def test_fd():
    KEEP.append(open(os.devnull))

def test_after_fail():
    with open(os.environ["PROBE_FILE_FOR_TEST"]) as f:      # a failed test's line is flushed at once
        assert '::test_fail"' in f.read()
'''


def _run(tmp_path, body=INNER, log="probe.jsonl", files=None, **env_extra):
    """A child pytest on `body` with the probe loaded: (result, lines), the
    header line apart (`_header_of`)."""
    (tmp_path / "pytest.ini").write_text("[pytest]\n")
    for name, text in (files or {}).items():
        (tmp_path / name).write_text(text)
    (tmp_path / "test_inner.py").write_text(body)
    path = log if os.path.isabs(str(log)) else str(tmp_path / log)
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("PYTEST_", "NIGHTLY_")) and k != "PICAR_DESKTOP_LOCK"}
    env.update({"PYTHONPATH": ROOT, "NIGHTLY_PROBE_LOG": path, "PROBE_FILE_FOR_TEST": path,
                **env_extra})
    r = sp.run([sys.executable, "-m", "pytest", str(tmp_path / "test_inner.py"), "-q",
                "-p", "no:cacheprovider", "-p", "tools.nightly_probe", "-c", str(tmp_path / "pytest.ini"),
                "--rootdir", str(tmp_path)], cwd=str(tmp_path), env=env, capture_output=True,
               text=True, timeout=120)
    lines = []
    if os.path.isfile(path):
        with open(path) as f:
            lines = [json.loads(x) for x in f if x.strip()]
    _HEADS[str(tmp_path)] = [x for x in lines if x.get("kind") == "header"]
    return r, [x for x in lines if "pos" in x]


_HEADS = {}


def _header_of(tmp_path):
    return _HEADS[str(tmp_path)]


def test_one_line_per_test_in_run_order_with_its_outcome(tmp_path):
    r, lines = _run(tmp_path)
    assert r.returncode == 1, r.stdout                         # test_fail, and nothing else
    assert [x["pos"] for x in lines] == [1, 2, 3, 4, 5, 6, 7]
    by = {x["id"].rpartition("::")[2]: x for x in lines}
    assert {k: v["outcome"] for k, v in by.items()} == {
        "test_pass": "passed", "test_fail": "failed", "test_skip": "skipped",
        "test_gc": "passed", "test_thread": "passed", "test_fd": "passed",
        "test_after_fail": "passed"}
    for x in lines:
        for k in ("start", "window_s", "dur", "majflt", "utime_s", "stime_s", "vcs", "ncs",
                  "threads", "clock_step_ms", "gc", "gc_max_ms", "gc_ms", "rss_kb", "swap_kb",
                  "pswpin", "temp_c", "slow_age_s", "fds", "cpu", "mhz", "load", "probe_ms",
                  "freeze", "freeze_age_s"):
            assert k in x, (k, x)
    assert "call" in by["test_pass"]["dur"] and "teardown" in by["test_pass"]["dur"]
    assert by["test_fail"]["slow_age_s"] == 0                  # a failed test reads its levels fresh


def test_each_window_holds_only_its_own_test(tmp_path):
    r, lines = _run(tmp_path)
    by = {x["id"].rpartition("::")[2]: x for x in lines}
    gcl = by["test_gc"]
    assert gcl["gc"][2] >= 1 and gcl["gc_max_ms"] > 0 and gcl["gc_ms"] >= gcl["gc_max_ms"], gcl
    for name in ("test_pass", "test_fail", "test_skip", "test_thread", "test_fd"):
        assert by[name]["gc"][2] == 0, by[name]
    assert all(x["window_s"] > 0 for x in lines)
    th = by["test_thread"]["threads"]
    assert th[1] == th[0] + 1, th
    assert by["test_fd"]["fds"] == by["test_thread"]["fds"] + 1


def test_inert_without_its_file_and_under_an_xdist_worker(tmp_path):
    body = "import gc\ndef test_a():\n    assert not any('Probe' in repr(c) for c in gc.callbacks)\n"
    r, lines = _run(tmp_path, body, NIGHTLY_PROBE_LOG="")
    assert r.returncode == 0 and lines == [], r.stdout
    r, lines = _run(tmp_path, body, log="w.jsonl", PYTEST_XDIST_WORKER="gw0")
    assert r.returncode == 0 and lines == [] and not (tmp_path / "w.jsonl").exists(), r.stdout


def test_its_file_is_not_handed_to_a_child_and_gc_is_untouched(tmp_path):
    want = sp.run([sys.executable, "-c", "import gc; print(gc.get_threshold())"],
                  capture_output=True, text=True).stdout.strip()
    body = ("import gc, os\n"
            "def test_a():\n"
            "    assert 'NIGHTLY_PROBE_LOG' not in os.environ\n"
            f"    assert str(gc.get_threshold()) == {want!r}\n"
            "    assert gc.isenabled() and gc.get_freeze_count() == 0\n")
    r, lines = _run(tmp_path, body)
    assert r.returncode == 0, r.stdout
    assert len(lines) == 1


def test_a_file_that_cannot_be_opened_turns_it_off_and_fails_no_test(tmp_path):
    (tmp_path / "adir").mkdir()
    r, lines = _run(tmp_path, "def test_a():\n    pass\n", log=str(tmp_path / "adir"))
    assert r.returncode == 0, r.stdout
    assert f"{nightly_probe.OFF_LINE}: open failed" in r.stdout, r.stdout


@pytest.mark.skipif(not os.path.exists("/dev/full"), reason="needs /dev/full")
def test_a_write_that_fails_mid_run_turns_it_off_and_fails_no_test(tmp_path):
    body = "import pytest\n@pytest.mark.parametrize('i', range(600))\ndef test_a(i):\n    pass\n"
    r, lines = _run(tmp_path, body, log="/dev/full")
    assert r.returncode == 0 and "600 passed" in r.stdout, r.stdout
    off = [x for x in r.stdout.splitlines() if x.startswith(nightly_probe.OFF_LINE)]
    assert len(off) == 1 and "write failed" in off[0], r.stdout
    n = int(off[0].rpartition("at test ")[2])
    assert 0 < n < 600, off                                  # its buffer filled before the end


@pytest.mark.skipif(not os.path.exists("/dev/full"), reason="needs /dev/full")
def test_a_write_that_fails_at_the_end_is_still_said(tmp_path):
    r, lines = _run(tmp_path, "def test_a():\n    pass\n", log="/dev/full")
    assert r.returncode == 0, r.stdout
    assert f"{nightly_probe.OFF_LINE}: write failed" in r.stdout, r.stdout


def _rows(tmp_path, n, late_ms, outliers=0):
    """n rows, in thirds: each test's longest gc pause 1 ms, except the last
    third's at `late_ms`, and `outliers` single tests of 50 ms at the very
    end; row 50 failed; one cut line and two stray ones."""
    rows = []
    for i in range(n):
        ms = 1.0 if i < 2 * n // 3 else late_ms
        if i >= n - outliers:
            ms = 50.0
        rows.append({"pos": i + 1, "id": f"t::{i}", "outcome": "failed" if i == 49 else "passed",
                     "gc_max_ms": ms, "majflt": 0, "rss_kb": 1000 + i, "threads": [1, 1],
                     "fds": 10, "probe_ms": 0.1})
    p = tmp_path / "s.jsonl"
    p.write_text("{}\n0\n" + "".join(json.dumps(r) + "\n" for r in rows) + '{"pos": 91, "id"')
    return str(p)


def test_the_summary_compares_the_thirds_p99_of_each_tests_longest_pause(tmp_path):
    s = nightly_probe.summarize(_rows(tmp_path, 3000, 3.0))
    assert s["tests"] == 3000 and [t["tests"] for t in s["thirds"]] == [1000, 1000, 1000]
    assert s["gc_late_ratio"] == 3.0
    assert [f["pos"] for f in s["failed"]] == [50]
    assert s["thirds"][2]["rss_kb_end"] == 3999
    # one percent of outliers is not the p99; one more is
    assert nightly_probe.summarize(_rows(tmp_path, 3000, 1.0, outliers=10))["gc_late_ratio"] == 1.0
    assert nightly_probe.summarize(_rows(tmp_path, 3000, 1.0, outliers=11))["gc_late_ratio"] == 50.0
    assert nightly_probe.summarize(_rows(tmp_path, 2997, 3.0))["gc_late_ratio"] is None   # 999 a third


def test_a_level_that_cannot_be_read_is_none_and_the_probe_stays_on(monkeypatch):
    def boom():
        raise OSError(24, "Too many open files")
    monkeypatch.setattr(nightly_probe, "_fds", boom)
    monkeypatch.setattr(nightly_probe, "_pswpin", boom)
    lv = nightly_probe.Probe(os.devnull)._levels(fresh=True)
    assert lv["fds"] is None and lv["pswpin"] is None


def test_the_first_line_is_the_header_with_the_governor(tmp_path):
    r, lines = _run(tmp_path)
    with open(tmp_path / "probe.jsonl") as f:
        first = json.loads(f.readline())
    assert first["kind"] == "header" and "pos" not in first, first
    assert _header_of(tmp_path) == [first]
    gov = first["cpufreq"]["scaling_governor"]
    if os.path.isdir("/sys/devices/system/cpu/cpu0/cpufreq"):
        assert first["cpufreq_cpus"] >= 1 and gov and gov[0]["value"] and gov[0]["cpus"], first
    for k in ("energy_performance_preference", "scaling_driver", "scaling_min_freq",
              "scaling_max_freq"):
        assert k in first["cpufreq"], k
    assert set(first["intel_pstate"]) == {"status", "no_turbo", "min_perf_pct", "max_perf_pct"}
    s = nightly_probe.summarize(str(tmp_path / "probe.jsonl"))
    assert s["header"] == first and s["tests"] == 7


def test_a_header_that_cannot_be_read_still_leaves_every_test_line(tmp_path):
    conftest = ("import tools.nightly_probe as n\n"
                "def boom():\n    raise PermissionError(13, 'denied')\n"
                "n._header = boom\n")
    r, lines = _run(tmp_path, "def test_a():\n    pass\ndef test_b():\n    pass\n",
                    files={"conftest.py": conftest})
    assert r.returncode == 0 and nightly_probe.OFF_LINE not in r.stdout, r.stdout
    assert [x["pos"] for x in lines] == [1, 2]
    (head,) = _header_of(tmp_path)
    assert "PermissionError" in head["error"], head


FREEZE_BODY = ("import gc\n"
               "def test_freeze():\n    gc.freeze()\n"
               "def test_frozen():\n    pass\n"
               "def test_unfreeze():\n    gc.unfreeze()\n"
               "def test_fail():\n    assert False\n")


def test_freeze_is_read_every_freeze_every_s_and_fresh_for_a_failed_test(tmp_path):
    r, lines = _run(tmp_path, FREEZE_BODY)
    f = [x["freeze"] for x in lines]
    age = [x["freeze_age_s"] for x in lines]
    assert f[0] > 0 and age[0] == 0, lines[0]             # the first window reads it
    assert f[1] == f[0] == f[2] and age[1] > 0 and age[2] > age[1], (f, age)   # then it holds
    assert f[3] == 0 and age[3] == 0, lines[3]            # a failed test reads it fresh
    s = nightly_probe.summarize(str(tmp_path / "probe.jsonl"))
    assert s["failed"][0]["freeze"] == 0 and s["failed"][0]["freeze_age_s"] == 0


def test_freeze_is_read_at_the_windows_end_when_due(tmp_path):
    conftest = "import tools.nightly_probe as n\nn.FREEZE_EVERY_S = 0.0\n"
    r, lines = _run(tmp_path, FREEZE_BODY, files={"conftest.py": conftest})
    f = [x["freeze"] for x in lines]
    assert f[0] > 0 and f[1] > 0 and f[2] == 0, f        # refcount frees may shrink it
    s = nightly_probe.summarize(str(tmp_path / "probe.jsonl"))
    assert s["thirds"][0]["freeze_max"] == f[0] and s["thirds"][2]["freeze_end"] == 0


def test_a_night_written_before_freeze_has_no_freeze_in_its_summary(tmp_path):
    p = tmp_path / "old.jsonl"
    p.write_text("".join(json.dumps({"pos": i + 1, "id": f"t::{i}", "outcome": "passed"}) + "\n"
                         for i in range(3)))
    s = nightly_probe.summarize(str(p))
    assert s["header"] is None
    assert all(t["freeze_max"] is None and t["freeze_end"] is None for t in s["thirds"])


def test_the_header_groups_each_cpu_under_the_value_it_holds(tmp_path):
    base = tmp_path / "cpu"
    vals = {0: ("powersave", "balance_performance"), 1: ("powersave", "power"),
            2: ("performance", "performance"), 10: ("powersave", "power")}
    for n, (gov, epp) in vals.items():
        d = base / f"cpu{n}" / "cpufreq"
        d.mkdir(parents=True)
        (d / "scaling_governor").write_text(gov + "\n")
        (d / "energy_performance_preference").write_text(epp + "\n")
        (d / "scaling_driver").write_text("intel_pstate\n")
        (d / "scaling_max_freq").write_text(f"{4300000 if n != 10 else 3000000}\n")
    (base / "cpu3").mkdir()                                  # no cpufreq: not counted
    (base / "intel_pstate").mkdir()
    (base / "intel_pstate" / "status").write_text("active\n")
    (base / "intel_pstate" / "no_turbo").write_text("0\n")
    h = nightly_probe._header(str(base))
    c = h["cpufreq"]
    assert h["cpufreq_cpus"] == 4
    assert c["scaling_governor"] == [{"value": "powersave", "cpus": [0, 1, 10]},
                                     {"value": "performance", "cpus": [2]}]
    assert c["energy_performance_preference"] == [
        {"value": "balance_performance", "cpus": [0]}, {"value": "power", "cpus": [1, 10]},
        {"value": "performance", "cpus": [2]}]
    assert c["scaling_driver"] == [{"value": "intel_pstate", "cpus": [0, 1, 2, 10]}]
    assert c["scaling_min_freq"] == [{"value": None, "cpus": [0, 1, 2, 10]}]
    assert c["scaling_max_freq"] == [{"value": "4300000", "cpus": [0, 1, 2]},
                                     {"value": "3000000", "cpus": [10]}]
    assert h["intel_pstate"] == {"status": "active", "no_turbo": "0", "min_perf_pct": None,
                                 "max_perf_pct": None}
