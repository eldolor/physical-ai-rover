# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.R bar 10 and M94's 30 runs: a set of tests run 30 times, `--side` at a
time, with a looping copy of its page module beside them the whole time.

    count.py <dir for logs> <result file> --expect N [--what new|stuck] [--runs 30] [--side 3] [--try]

`new`: the two new modules, whole and in their order. `stuck`: the one test of
test_ui_twin_stuck_3399.py whose robot `/stop` is held too. `--try`: one run, no
copy, to see that it runs the tests.

Every run's own JUnit file says what ran. The end line names each test's passes,
and says NOT WHOLE if any collected test did not pass in every run, a skip
included, or if there were not `--expect` tests to collect: an earlier copy of
this script ran no test at all and looked clean, and a test gone missing would
not show either.
A round waits (at most 60 min in all) for no `ready` or fast tier; past that it
runs one at a time, without a copy, and says so."""
import argparse
import collections
import json
import os
import re
import signal
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
PAGE = "tests/test_ui_stop_mark_3399.py"
STUCK = "tests/test_ui_twin_stuck_3399.py"
WHAT = {"new": ([PAGE, "tests/test_stop_mark_3399.py"], PAGE),
        "stuck": ([STUCK + "::test_a_late_stop_answer_after_away_and_back_leaves_the_button_true"], STUCK)}
RUN_LIMIT_S = 3600


def pytest_cmd(why, *args):
    return [sys.executable, "tools/desktop_lock.py", "shared", "--priority", "normal", "--why", why, "--",
            "timeout", "-k", "10", str(RUN_LIMIT_S), sys.executable, "-m", "pytest", "-q", "--tb=short",
            "-p", "no:cacheprovider", *args]


def spawn(log, cmd):
    return subprocess.Popen(cmd, cwd=ROOT, stdout=open(log, "w"), stderr=subprocess.STDOUT, start_new_session=True)


def busy():
    out = subprocess.run([sys.executable, "tools/desktop_lock.py", "status"], cwd=ROOT, capture_output=True, text=True)
    return bool(re.search(r"fast tier|ready|EXCLUSIVE", out.stdout))


def collected(tests):
    out = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider", *tests],
                         cwd=ROOT, capture_output=True, text=True, check=True).stdout
    return {line.split("/")[-1].replace(".py::", "::") for line in out.splitlines() if "::" in line}


def passed(xml):
    """The tests one run passed, by name; empty if it left no file."""
    if not xml.is_file():
        return set()
    return {f"{c.get('classname').split('.')[-1]}::{c.get('name')}" for c in ET.parse(xml).iter("testcase")
            if not any(c.find(k) is not None for k in ("failure", "error", "skipped"))}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("logs", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--expect", type=int, required=True, help="how many tests there must be")
    ap.add_argument("--what", choices=WHAT, default="new")
    ap.add_argument("--runs", type=int, default=30)
    ap.add_argument("--side", type=int, default=3)
    ap.add_argument("--try", dest="once", action="store_true")
    a = ap.parse_args()
    if a.once:
        a.runs = a.side = 1
    logs = a.logs.resolve()
    logs.mkdir(parents=True, exist_ok=True)
    tests, page = WHAT[a.what]

    def say(line):
        line = time.strftime("%H:%M:%S ") + line
        print(line, flush=True)
        with a.out.open("a") as f:
            f.write(line + "\n")

    def copy():
        return spawn(logs / f"copy-{int(time.time() * 1000)}.log", pytest_cmd("3.399.R copy", page))

    git = lambda *x: subprocess.run(["git", *x], cwd=ROOT, capture_output=True, text=True).stdout.strip()  # noqa: E731
    want = collected(tests)
    if len(want) != a.expect:
        say(f"NOT WHOLE: {len(want)} tests collected, {a.expect} expected; nothing was run")
        return 1
    say(f"{a.what}: sha {git('rev-parse', 'HEAD')}{' EDITED' if git('status', '--porcelain') else ''}, "
        f"{len(want)} tests, {a.runs} runs, {a.side} at a time, {os.cpu_count()} cores")
    tally, waited, beside, n, rnd = collections.Counter(), 0, None, 0, 0
    try:
        while n < a.runs:
            rnd += 1
            while busy() and waited < 3600:
                time.sleep(20)
                waited += 20
            alone = a.once or busy()
            if alone and beside is not None:
                beside.wait()
            if not alone and (beside is None or beside.poll() is not None):
                beside = copy()
                time.sleep(8)
            names = [f"r{i + 1:02d}" for i in range(n, min(n + a.side, a.runs))]
            n += len(names)
            load, live = os.getloadavg()[0], bool(beside and beside.poll() is None)
            peak = load
            procs, restarts, t0 = [], 0, time.monotonic()
            for name in names:
                xml = logs / f"{name}.xml"
                xml.unlink(missing_ok=True)
                procs.append(spawn(logs / f"{name}.log", pytest_cmd("3.399.R count", f"--junitxml={xml}", *tests)))
                if alone:
                    procs[-1].wait()
            while any(p.poll() is None for p in procs):
                if not alone and beside.poll() is not None:
                    beside = copy()
                    restarts += 1
                peak = max(peak, os.getloadavg()[0])
                time.sleep(1)
            for name in names:
                ok = passed(logs / f"{name}.xml") & want
                tally.update(ok)
                if want - ok:
                    say(f"{name} DID NOT PASS: {sorted(want - ok)}")
            say(f"round {rnd} {'one at a time, no copy' if alone else f'{len(names)} side by side'}; copy alive start "
                f"{live} end {bool(beside and beside.poll() is None)}, restarted {restarts}; 1-min load {load:.1f}, "
                f"most {peak:.1f}; {time.monotonic() - t0:.0f} s; exits {[p.returncode for p in procs]}")
    finally:
        if beside is not None and beside.poll() is None:
            os.killpg(beside.pid, signal.SIGTERM)
    short = {t: tally[t] for t in sorted(want) if tally[t] != a.runs}
    say(f"{'NOT WHOLE ' + json.dumps(short) if short else 'whole'}: {len(want) - len(short)} of {len(want)} tests "
        f"passed {a.runs} of {a.runs}")
    return 1 if short else 0


if __name__ == "__main__":
    sys.exit(main())
