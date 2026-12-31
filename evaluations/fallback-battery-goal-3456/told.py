# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.456: 3.454's `arrivals:app` (the real robot server, each request timed) with the moment each battery
level latches, or a check at rest begins, told as well. It only watches: `BatteryLadder._fire()` and `observe()` are
the ladder's own, called through. A first line, `watching`, says that it is in place.
Times are `time.monotonic()`, one clock for every process on the host."""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "stop-outlives-3454"))

from robot.battery_ladder import CHECK, BatteryLadder  # noqa: E402

real, observe = BatteryLadder._fire, BatteryLadder.observe


def told(self, level, now, how):
    got = real(self, level, now, how)
    say(self.level, how)
    return got


def say(what, how):
    sys.stdout.write(json.dumps({"latched": what, "at": time.monotonic(), "how": how}) + "\n")
    sys.stdout.flush()


def observed(self, *a, **kw):
    event = observe(self, *a, **kw)
    if event == CHECK:
        say(CHECK, "the wheels turn")
    return event


BatteryLadder._fire, BatteryLadder.observe = told, observed
print("watching", flush=True)
from arrivals import app  # noqa: E402,F401
