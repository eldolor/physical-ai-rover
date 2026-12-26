# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.396.D: a pytest plugin that changes no test: each run's outcome, and for a
failure the test frame's own variables; for tests/test_contact_runs_3331.py
also every run record `run_block` returned and every poll its driver logged.
One JSON line a run goes to PICAR_TRACE_OUT."""
import json
import os

import pytest

_blocks = []


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_setup(item):
    cr = getattr(item.module, "cr", None)
    if cr is None or hasattr(cr.run_block, "_traced"):
        return
    real = cr.run_block

    def run_block(drv, *a, **kw):
        out = real(drv, *a, **kw)
        try:
            with open(drv.log.path) as f:
                rows = [json.loads(x) for x in f if x.strip()]
        except Exception as e:  # noqa: BLE001
            rows = [f"unread: {e!r}"]
        _blocks.append({"out": out, "log": rows})
        return out
    run_block._traced = True
    cr.run_block = run_block


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    report = (yield).get_result()
    if report.when != "call" and not report.failed:
        return
    row = {"when": report.when, "outcome": report.outcome, "load": os.getloadavg()[0],
           "duration": round(report.duration, 3), "blocks": _blocks}
    if call.excinfo is not None:
        frame = next((t.frame for t in call.excinfo.traceback
                      if t.frame.code.name == item.originalname), None)
        crash = getattr(report.longrepr, "reprcrash", None)
        row["line"], row["said"] = getattr(crash, "lineno", None), getattr(crash, "message", "")[:500]
        row["locals"] = {k: repr(v)[:500] for k, v in frame.f_locals.items()} if frame else None
    with open(os.environ["PICAR_TRACE_OUT"], "a") as f:
        f.write(json.dumps(row, default=repr) + "\n")
