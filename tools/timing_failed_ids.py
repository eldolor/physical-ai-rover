# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tools/timing_failed_ids.py

3.255: a pytest plugin for the gate's timing pass. Loaded with
`-p tools.timing_failed_ids` from the repository root; writes the node id of every
test that failed or errored, one per line, to the file named by
PICAR_TIMING_FAILED_OUT, so `plan_section.run_tests` can retry exactly those
once. The run's suite cache is off (`-p no:cacheprovider`), so `--lf` cannot.

3.396.C: beside it, in the same name + `.why`, one line per failure: the node
id, a tab, the phase, the test's own line and what the assertion said. The
gate copies those into timing-retries.log, which kept the names only, so an
old entry could not be told from a different failure of the same test.
"""

import os

ENV = "PICAR_TIMING_FAILED_OUT"
WHY = ".why"
WHY_CHARS = 400
_failed = []
_why = []


def why(report) -> str:
    """`call tests/t.py:85: assert 0.09 > 0.1`, on one line. Never raises:
    a report it cannot read must not cost the gate its verdict."""
    try:
        rep = report.longrepr
        crash = getattr(rep, "reprcrash", None)
        if crash is None:                # a fixture lookup or collect error
            at, said = "", str(rep)
        else:
            # The first entry is the test's own frame; the crash may be in a helper.
            loc = getattr(rep.reprtraceback.reprentries[0], "reprfileloc", None) or crash
            at, said = f"{os.path.relpath(loc.path)}:{loc.lineno}: ", crash.message
            if (os.path.abspath(loc.path), loc.lineno) != (os.path.abspath(crash.path), crash.lineno):
                said = f"{said} (raised at {os.path.relpath(crash.path)}:{crash.lineno})"
        said = " ".join(said.split())
        if len(said) > WHY_CHARS:
            said = said[:WHY_CHARS] + "..."
        return f"{getattr(report, 'when', None) or 'collect'} {at}{said}"
    except Exception as e:  # noqa: BLE001
        return f"(unreadable failure: {type(e).__name__})"


def _note(report):
    if report.nodeid not in _failed:
        _failed.append(report.nodeid)
    _why.append(f"{report.nodeid}\t{why(report)}")


def pytest_runtest_logreport(report):
    # A failure in setup or teardown (a fixture's wait) counts as the test's.
    if report.failed:
        _note(report)


def pytest_collectreport(report):
    # A file that cannot even be collected: retrying a node id would not help,
    # so name the file; a rerun of it fails the same way and fails the gate.
    if report.failed:
        _note(report)


def pytest_sessionfinish(session, exitstatus):
    path = os.environ.get(ENV)
    if path:
        with open(path, "w") as f:
            f.writelines(n + "\n" for n in _failed)
        try:
            with open(path + WHY, "w", encoding="utf-8", errors="replace") as f:
                f.writelines(w + "\n" for w in _why)
        except (OSError, UnicodeError):
            pass                         # the ids above are what the gate needs
