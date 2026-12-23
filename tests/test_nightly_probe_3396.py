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
'''


def _run(tmp_path, body=INNER, log="probe.jsonl", **env_extra):
    """A child pytest on `body` with the probe loaded: (result, lines)."""
    (tmp_path / "pytest.ini").write_text("[pytest]\n")
    (tmp_path / "test_inner.py").write_text(body)
    path = log if os.path.isabs(str(log)) else str(tmp_path / log)
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("PYTEST_", "NIGHTLY_")) and k != "PICAR_DESKTOP_LOCK"}
    env.update({"PYTHONPATH": ROOT, "NIGHTLY_PROBE_LOG": path, **env_extra})
    r = sp.run([sys.executable, "-m", "pytest", str(tmp_path / "test_inner.py"), "-q",
                "-p", "no:cacheprovider", "-p", "tools.nightly_probe", "-c", str(tmp_path / "pytest.ini"),
                "--rootdir", str(tmp_path)], cwd=str(tmp_path), env=env, capture_output=True,
               text=True, timeout=120)
    lines = []
    if os.path.isfile(path):
        with open(path) as f:
            lines = [json.loads(x) for x in f if x.strip()]
    return r, lines


def test_one_line_per_test_in_run_order_with_its_outcome(tmp_path):
    r, lines = _run(tmp_path)
    assert r.returncode == 1, r.stdout                         # test_fail, and nothing else
    assert [x["pos"] for x in lines] == [1, 2, 3, 4, 5, 6]
    by = {x["id"].rpartition("::")[2]: x for x in lines}
    assert {k: v["outcome"] for k, v in by.items()} == {
        "test_pass": "passed", "test_fail": "failed", "test_skip": "skipped",
        "test_gc": "passed", "test_thread": "passed", "test_fd": "passed"}
    for x in lines:
        for k in ("start", "window_s", "dur", "majflt", "utime_s", "stime_s", "vcs", "ncs",
                  "threads", "clock_step_ms", "gc", "gc_max_ms", "gc2_ms", "rss_kb", "swap_kb",
                  "pswpin", "temp_c", "slow_age_s", "fds", "cpu", "mhz", "load", "probe_ms"):
            assert k in x, (k, x)
    assert "call" in by["test_pass"]["dur"] and "teardown" in by["test_pass"]["dur"]
    assert by["test_fail"]["slow_age_s"] == 0                  # a failed test reads its levels fresh


def test_each_window_holds_only_its_own_test(tmp_path):
    r, lines = _run(tmp_path)
    by = {x["id"].rpartition("::")[2]: x for x in lines}
    gcl = by["test_gc"]
    assert gcl["gc"][2] >= 1 and len(gcl["gc2_ms"]) >= 1 and gcl["gc_max_ms"] > 0, gcl
    for name in ("test_pass", "test_fail", "test_skip", "test_thread", "test_fd"):
        assert by[name]["gc"][2] == 0 and by[name]["gc2_ms"] == [], by[name]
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


def _rows(tmp_path, first, last, n=90):
    """n rows; the first third's tests carry `first` gen-2 pauses of 1 ms, the
    last third's `last` of 3 ms; row 50 failed; one cut line at the end."""
    rows = []
    for i in range(n):
        g2 = []
        if i < n // 3 and i < first:
            g2 = [1.0]
        if i >= 2 * n // 3 and i - 2 * n // 3 < last:
            g2 = [3.0]
        rows.append({"pos": i + 1, "id": f"t::{i}", "outcome": "failed" if i == 49 else "passed",
                     "gc2_ms": g2, "gc_max_ms": max(g2, default=0.0), "majflt": 0,
                     "rss_kb": 1000 + i, "threads": [1, 1], "fds": 10, "probe_ms": 0.1})
    p = tmp_path / "s.jsonl"
    p.write_text("".join(json.dumps(r) + "\n" for r in rows) + '{"pos": 91, "id"')
    return str(p)


def test_the_summary_compares_the_thirds_only_with_30_gen2_pauses_in_each(tmp_path):
    s = nightly_probe.summarize(_rows(tmp_path, 30, 30))
    assert s["tests"] == 90 and [t["tests"] for t in s["thirds"]] == [30, 30, 30]
    assert s["gen2_late_ratio"] == 3.0
    assert [f["pos"] for f in s["failed"]] == [50]
    assert s["thirds"][2]["rss_kb_end"] == 1089
    assert nightly_probe.summarize(_rows(tmp_path, 29, 30))["gen2_late_ratio"] is None
    assert nightly_probe.summarize(_rows(tmp_path, 30, 29))["gen2_late_ratio"] is None
