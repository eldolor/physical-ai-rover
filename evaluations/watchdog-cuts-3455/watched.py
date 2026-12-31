# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.455: 3.454's `arrivals:app` (the real robot server, each request timed) with the watchdog's
own polls told as well.

It only watches. `watchdog_should_stop()` is the server's own function, called through; each time it
says "stop" for a new silence, one line gives the poll's time, the stamp it judged and that
stamp's age, beside the poll before it. The ROS plugin's posts are the harness's own and logged there.
Times are `time.monotonic()`, one clock for every process on the host."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "stop-outlives-3454"))

import robot.server as server  # noqa: E402
from arrivals import app  # noqa: E402,F401

real, last = server.watchdog_should_stop, {"poll": [None, None], "fired": False}


def told(last_command_at, now, timeout_s):
    fire = real(last_command_at, now, timeout_s)
    if fire and (not last["fired"] or last["poll"][1] != last_command_at):
        sys.stdout.write(json.dumps({"watchdog": now, "stamp": last_command_at, "before": last["poll"]}) + "\n")
        sys.stdout.flush()
    last.update(poll=[now, last_command_at], fired=fire)
    return fire


server.watchdog_should_stop = told
