#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""tools/retry_owners.py -- 3.396.B: the timing tests that keep needing a
retry, each with its owner, for the nightly's report.

    python tools/retry_owners.py <timing-retries.log> <repo root>

One line a test with MIN_RETRIES or more entries, the last within
RECENT_DAYS (a test fixed since stops being listed). An entry is a line that
starts with a date, a retry that passed or one that failed again; indented lines are detail (3.396.C). The owner is the
`*Owner: ...*` line (3.372) of the first plan section the test file's first
lines name, or "no owner" with the section, so nobody is guessed."""
import datetime
import glob
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import plan_section  # noqa: E402

MIN_RETRIES = 3
RECENT_DAYS = 30
ENTRY_RE = re.compile(r"^(\d{4}-\d\d-\d\d)T")
TEST_RE = re.compile(r"tests/[\w/.-]+\.py::\S+")
# Never the licence line's "AGPL-3.0-only".
SECTION_RE = re.compile(r"(?<![\w.-])3\.[1-9]\d*(?![\w-])")
HEAD_LINES = 20


def retries(text: str) -> dict:
    """{test id: (entries, last date)}."""
    out = {}
    for line in text.splitlines():
        m = ENTRY_RE.match(line)
        if m:
            for t in set(TEST_RE.findall(line)):
                n, last = out.get(t, (0, ""))
                out[t] = (n + 1, max(last, m.group(1)))
    return out


def owner(root: str, test: str) -> str:
    try:
        with open(os.path.join(root, test.split("::")[0]), encoding="utf-8") as f:
            m = SECTION_RE.search("".join(f.readlines()[:HEAD_LINES]))
    except OSError:
        return "test file gone"
    if not m:
        return "no owner, no section named"
    for path in glob.glob(os.path.join(root, "docs", "plans", "ros-alignment", f"{m.group(0)}-*.md")):
        with open(path, encoding="utf-8") as f:
            name = plan_section.parse_owner(f.read())[0]
        if name:
            return f"owner {name}, {m.group(0)}"
    return f"no owner, {m.group(0)}"


def report(text: str, root: str, today: str = "") -> list:
    since = str(datetime.date.fromisoformat(today or str(datetime.date.today()))
                - datetime.timedelta(days=RECENT_DAYS))
    rows = sorted(((n, last, t) for t, (n, last) in retries(text).items() if n >= MIN_RETRIES and last >= since),
                  key=lambda r: (-r[0], r[2]))
    return [f"flaky: {t} {n} retries, last {last} ({owner(root, t)})" for n, last, t in rows]


if __name__ == "__main__":
    try:
        with open(sys.argv[1], encoding="utf-8", errors="replace") as fh:
            log = fh.read()
    except OSError:
        log = ""
    for row in report(log, sys.argv[2]):
        print(row)
