# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tools/nightly_failures.py

3.396.I: a pytest plugin the nightly alone loads (`-p tools.nightly_failures`).
It writes each failure when it is reported: the test's id, the assertion and a
short traceback. pytest prints them only at its end, which a run that is
killed never reaches (December 26, 2026).

Inert unless `NIGHTLY_FAILURES_LOG` names a file, and under an xdist worker.
The file is made empty at the start, so an empty one means no failure. It is
opened, written and closed at each failure, never fsynced. A write that fails
is said in pytest's summary; it never fails a test or stops the run.
"""

from __future__ import annotations

import os
import time

ENV = "NIGHTLY_FAILURES_LOG"
LOST_LINE = "nightly failures: not kept"
MAX_CHARS = 20_000                 # of one failure's text, its end kept


def short(longrepr) -> str:
    """The failing line, pytest's `E` lines and the place, for each frame of
    each exception in the chain; pytest's whole text where a trace has no `E`
    line (a cause that was never raised) or the report has another shape."""
    chain = getattr(longrepr, "chain", None)
    traces = [c[0] for c in chain] if chain else [getattr(longrepr, "reprtraceback", None)]
    out = []
    for trace in traces:
        lines = []
        for entry in getattr(trace, "reprentries", None) or []:
            lines += [x for x in getattr(entry, "lines", []) if x.startswith((">", "E"))]
            loc = getattr(entry, "reprfileloc", None)
            if loc is not None:
                lines.append(f"{loc.path}:{loc.lineno}: {loc.message}")
        if not any(x.startswith("E") for x in lines):
            lines = [str(longrepr if trace is None else trace)]
        out += lines
    return "\n".join(out)


class Failures:
    def __init__(self, path: str):
        self.path, self.lost = path, None

    def write(self, text: str, mode: str = "a"):
        try:
            with open(self.path, mode, encoding="utf-8", errors="backslashreplace") as f:
                f.write(text)
        except Exception as e:                   # never fail a test
            self.lost = self.lost or f"{e.__class__.__name__}: {e}"

    def keep(self, kind: str, nodeid: str, when: str, longrepr):
        try:
            text = short(longrepr)
        except Exception as e:                   # never fail a test
            text = f"(no text: {e.__class__.__name__}: {e})"
        # Indented, so a line that starts with FAILED or ERROR is a test's own.
        body = "\n".join("  " + x for x in text[-MAX_CHARS:].splitlines())
        self.write(f"{kind} {nodeid} ({when}, {time.strftime('%H:%M:%S')})\n{body}\n\n")

    def pytest_runtest_logreport(self, report):
        if report.failed:
            self.keep("FAILED" if report.when == "call" else "ERROR", report.nodeid,
                      report.when, report.longrepr)

    def pytest_collectreport(self, report):
        if report.failed:
            self.keep("ERROR", report.nodeid, "collection", report.longrepr)

    def pytest_terminal_summary(self, terminalreporter):
        if self.lost is not None:
            terminalreporter.write_line(f"{LOST_LINE}: {self.lost}")


def pytest_configure(config):
    path = os.environ.pop(ENV, "")               # not into a child a test starts
    if not path or os.environ.get("PYTEST_XDIST_WORKER"):
        return
    kept = Failures(path)
    kept.write("", "w")
    config.pluginmanager.register(kept, "nightly_failures_instance")
