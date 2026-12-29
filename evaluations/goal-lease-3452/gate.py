# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.452.B's small brain: the real navigator gate over the real RemoteNavigator, with no mission
runner, for the cells in which a person's goal is live as the brain's first goal is posted.

    python gate.py TREE URL      (lines on stdin: `goal X Y`, `end`; JSON events on stdout)
"""
import json
import sys
import threading
import time

sys.path.insert(0, sys.argv[1])
from control.mission_runner import _GatedNavigator  # noqa: E402
from control.remote_navigator import RemoteNavigator  # noqa: E402

running, out = [True], threading.Lock()
nav = RemoteNavigator(sys.argv[2], timeout=10.0)
gate = _GatedNavigator(nav, lambda: running[0])


def say(event, **more):
    with out:
        print(json.dumps({"event": event, "at": time.monotonic(), **more}), flush=True)


def goal(x, y):
    try:
        got = gate.set_goal(float(x), float(y))
    except Exception as e:  # noqa: BLE001 -- a lost answer is a case
        got = {"raised": type(e).__name__}
    say("answered", got=got)


def end():
    running[0] = False
    at = time.monotonic()
    threading.Thread(target=gate.end, daemon=True).start()
    say("ended", at_end=at)


say("ready", lease=nav.headers["x-lease-id"])
for line in sys.stdin:
    word, *args = line.split()
    threading.Thread(target={"goal": goal, "end": end}[word], args=args, daemon=True).start()
