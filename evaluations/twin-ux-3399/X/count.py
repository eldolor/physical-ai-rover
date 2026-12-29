# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.X bar 7: every new test N times, four processes at a time, no run
repeated or left out. Lists the tests first; prints each run's exit and the text of
each failure, then the results of each listed test. Exits 1 unless every run
passed and every listed test passed N times.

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
PYTEST = [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-k", NEW, *TESTS]
n, seen, bad = int(sys.argv[1]), collections.defaultdict(collections.Counter), 0


def run(*args):
    return subprocess.run([*PYTEST, *args], cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)


listed = run("--collect-only", "-q")
names = set(re.findall(r"^(tests/\S+::.*\S)", listed.stdout, re.M))
sha = subprocess.run(["git", "describe", "--always", "--dirty", "--abbrev=9", "--exclude=*"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
print(f"{len(names)} tests listed at {sha}", flush=True)
if n < 1 or listed.returncode or not all(any(t.startswith(f) for t in names) for f in TESTS):   # a file skipped whole
    sys.exit(listed.stdout)
for i in range(n):
    r = run("-n", "4", "-vv", "--tb=short")
    out = r.stdout
    for what, test in re.findall(r"^\[gw\d+\].*?(PASSED|FAILED|ERROR|SKIPPED|XFAIL|XPASS) (tests/.*\S)", out, re.M):
        seen[test][what] += 1
    print(f"run {i + 1}: exit {r.returncode}: {out.strip().splitlines()[-1]}", flush=True)
    if r.returncode:            # from the first failure or error on; all of it if there is no such part
        bad += 1
        at = re.search(r"^=+ (FAILURES|ERRORS) =+$", out, re.M)
        print(out[at.start():] if at else out, flush=True)
for test in sorted(names | set(seen)):
    c = seen[test]
    others = {k: v for k, v in c.items() if k != "PASSED"}
    print(f"{c['PASSED']} passed of {n}  {test}" + (f"  {others}" if others else ""))
short = [t for t in names | set(seen) if t not in names or seen[t]["PASSED"] != n or sum(seen[t].values()) != n]
print(f"{len(names)} tests listed, {len(names) - len(short)} passed {n} of {n}; runs that failed: {bad}; not {n} of {n}: {short}")
sys.exit(bool(short or bad))
