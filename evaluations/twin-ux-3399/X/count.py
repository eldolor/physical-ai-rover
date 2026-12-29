# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.X bar 7: every new test N times, four processes at a time, no run
repeated or left out. Prints each run's exit and the text of each failure, then
passes and failures per test, and names a test that has not N results.

    python evaluations/twin-ux-3399/X/count.py N [checkout]

With a checkout (a worktree of `dev` with this branch's tests copied in), its
page and runner are the ones tested."""
import collections
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(sys.argv[2] if len(sys.argv) > 2 else Path(__file__).resolve().parents[3])
TESTS = ["tests/test_ui_shutdown_words_3399.py", "tests/test_broken_pages_3399.py",
         "tests/test_dock_return.py", "tests/test_restart_mid_mission_3434.py"]
NEW = ("shutdown_words or broken_pages or says_whether_a_person or "
       "refusal_that_ends_the_trip_home or own_stop_refuses_no_step")
n, seen = int(sys.argv[1]), collections.defaultdict(collections.Counter)
for i in range(n):
    r = subprocess.run([sys.executable, "-m", "pytest", "-n", "4", "-vv", "--tb=short", "-p", "no:cacheprovider",
                          "-k", NEW, *[t for t in TESTS if (ROOT / t).exists()]],
                         cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    out = r.stdout
    for what, test in re.findall(r"^\[gw\d+\].*?(PASSED|FAILED|ERROR) (tests/.*\S)", out, re.M):
        seen[test][what] += 1
    print(f"run {i + 1}: exit {r.returncode}: {out.strip().splitlines()[-1]}", flush=True)
    if r.returncode:            # from the first failure or error on; all of it if there is no such part
        at = re.search(r"^=+ (FAILURES|ERRORS) =+$", out, re.M)
        print(out[at.start():] if at else out, flush=True)
for test, c in sorted(seen.items()):
    print(f"{c['PASSED']} passed, {c['FAILED'] + c['ERROR']} failed of {n}  {test}")
short = [t for t, c in seen.items() if sum(c.values()) != n]
print(f"{len(seen)} tests" + (f"; NOT {n} results: {short}" if short else f", {n} results each"))
