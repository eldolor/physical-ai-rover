# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.396.E criterion 4: the bare probe both arms carry. The poses the test
reads, and the wheel loop's own counters from /health when the stack closes.
Loaded before tools.silent_stop_trace, so the trace wraps it. One JSON line a
run goes to PICAR_PROBE_OUT."""
import json
import os
import time

import tests.test_ros_fallback as rf

_init, _close = rf.Stack.__init__, rf.Stack.close


def init(self, monkeypatch):
    _init(self, monkeypatch)
    pose, self._probe = self.pose, []

    def read():
        p = pose()
        self._probe.append((time.monotonic(), *p[:2]))
        return p
    self.pose = read


def close(self):
    loop = self.client.get("/health").json()["wheel_loop"]
    _close(self)
    with open(os.environ["PICAR_PROBE_OUT"], "a") as f:
        f.write(json.dumps({"arm": os.environ["PICAR_PROBE_ARM"], "loop": loop, "pose": self._probe}) + "\n")


rf.Stack.__init__, rf.Stack.close = init, close
