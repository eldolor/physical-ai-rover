# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.456: is a post of the plugin that fails as a run ends in that run's own row?

    python evaluations/fallback-battery-goal-3456/plugin_check.py

1. A post hangs at a socket that never answers and times out while `posts()` waits for it. The record is
   made slow to write, so that a reader who gets in between is caught each time.
2. One real run of `b-none-wheels` (uncounted), where a post fails while the run waits for the robot's rest."""
import socket
import sys
import threading
import time
from types import SimpleNamespace

import bars
import counted
import httpx


class Slow(list):
    def append(self, x):
        time.sleep(0.2)
        super().append(x)


def hangs():
    was, bars.ANSWER_MS = bars.ANSWER_MS, 1000.0
    with socket.create_server(("127.0.0.1", 0)) as deaf:
        s = object.__new__(counted.Stack)
        s.url, s.done, s.nav2_side = f"http://127.0.0.1:{deaf.getsockname()[1]}", threading.Event(), 0
        s.bridge = SimpleNamespace(twist=(0.0, 0.0, 0.0), goal=None)
        s.plugin, s.posting = {"n": 0, "status": {}, "failed": Slow(), "slowest_ms": 0}, threading.Lock()
        threading.Thread(target=s._actuator, args=(0.04, 0.2), daemon=True).start()
        time.sleep(0.3)             # the post is out
        got = s.posts()
        s.done.set()
    bars.ANSWER_MS = was
    return got


def fails_at_rest():
    resting, failed = threading.Event(), threading.Event()

    class Client(httpx.Client):
        def post(self, url, **kw):
            if url == "/wheels" and resting.is_set() and not failed.is_set():
                failed.set()
                raise httpx.ReadTimeout("planted")
            return super().post(url, **kw)

    class Stack(counted.Stack):
        ran = 0

        def rested(self):
            self.ran += 1
            if self.ran == 2:       # the first is before the run
                resting.set()
                assert failed.wait(5), "the plugin never posted during the rest"
            return super().rested()
    was = counted.Stack, counted.httpx.Client
    counted.Stack, counted.httpx.Client = Stack, Client
    try:
        (row,) = counted.job("branch", "b-none-wheels", [0], counted.gaps.show.REPO, {0: 0})
    finally:
        counted.Stack, counted.httpx.Client = was
    return row.get("plugin") or row


if __name__ == "__main__":
    wrong = 0
    for name, got in (("it times out as the run ends", hangs()), ("it fails during the rest", fails_at_rest())):
        ok = got.get("failed") == ["ReadTimeout"]
        wrong += not ok
        print("ok   " if ok else "WRONG", name, got)
    sys.exit(wrong)
