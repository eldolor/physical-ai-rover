# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tools/timing_failed_ids.py

3.255: a pytest plugin for the gate's timing pass. Loaded with
`-p tools.timing_failed_ids` from the repository root; writes the node id of every
test that failed or errored, one per line, to the file named by
PICAR_TIMING_FAILED_OUT, so `plan_section.run_tests` can retry exactly those
once. The run's suite cache is off (`-p no:cacheprovider`), so `--lf` cannot.
"""

import os

ENV = "PICAR_TIMING_FAILED_OUT"
_failed = []


def pytest_runtest_logreport(report):
    # A failure in setup or teardown (a fixture's wait) counts as the test's.
    if report.failed and report.nodeid not in _failed:
        _failed.append(report.nodeid)


def pytest_collectreport(report):
    # A file that cannot even be collected: retrying a node id would not help,
    # so name the file; a rerun of it fails the same way and fails the gate.
    if report.failed and report.nodeid not in _failed:
        _failed.append(report.nodeid)


def pytest_sessionfinish(session, exitstatus):
    path = os.environ.get(ENV)
    if path:
        with open(path, "w") as f:
            f.writelines(n + "\n" for n in _failed)
