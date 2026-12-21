# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""Which tests leave a thread or a gc freeze behind them. A pytest plugin
(`-p leakprobe`, with this folder on PYTHONPATH): after each test's teardown it
lists the threads that test added and that are still alive, and any change in
`gc.get_freeze_count()`. At the end it says which are alive still. It changes
nothing. One JSON line per finding, in $LEAK_OUT/<worker>.jsonl."""
import gc
import json
import os
import threading

import pytest

left = {}


def write(**row):
    who = os.environ.get("PYTEST_XDIST_WORKER", "main")
    with open(os.path.join(os.environ["LEAK_OUT"], f"{who}.jsonl"), "a") as f:
        f.write(json.dumps(row) + "\n")


@pytest.hookimpl(hookwrapper=True, tryfirst=True)
def pytest_runtest_protocol(item, nextitem):
    before, frozen = set(threading.enumerate()), gc.get_freeze_count()
    yield
    new = [t for t in threading.enumerate() if t not in before and t.is_alive()]
    now = gc.get_freeze_count()
    if new or now != frozen:
        for t in new:
            left[t] = item.nodeid
        write(test=item.nodeid, threads=[t.name for t in new], total=threading.active_count(),
              frozen_before=frozen, frozen_after=now)


def pytest_sessionfinish(session):
    write(end=True, total=threading.active_count(), frozen=gc.get_freeze_count(),
          alive=[[left[t], t.name] for t in left if t.is_alive()])
