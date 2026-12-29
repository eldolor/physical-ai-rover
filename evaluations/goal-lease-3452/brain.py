# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.452's brain: a real MissionRunner with the `explore` policy, over HTTP, in a process of
its own on the code of TREE. `count.py` drives it by lines on stdin and reads JSON events.

    python brain.py TREE URL

mission       a new mission, ticked until its first goal is accepted, then left standing
mission-on    the same, and ticked on; one tick waits 5 s
extra X Y     one more goal through that mission's own gate
stop          the operator's Stop of the newest mission
home          the search's end: the trip home starts
"""
import json
import sys
import threading
import time

sys.path.insert(0, sys.argv[1])
from control.mission_runner import OUT_OF_BUDGET, MissionRunner  # noqa: E402
from control.remote_navigator import RemoteNavigator  # noqa: E402
from control.remote_robot import RemoteRobot  # noqa: E402
from sim.maps import build_world  # noqa: E402
from sim.mock_world import MockWorld  # noqa: E402

URL, runners, out = sys.argv[2], [], threading.Lock()


def say(event, **more):
    with out:
        print(json.dumps({"event": event, "at": time.monotonic(), **more}), flush=True)


def mission(on):
    grid = build_world("scaled_house")
    nav = RemoteNavigator(URL, timeout=10.0)
    runner = MissionRunner(RemoteRobot(URL), target_object="red backpack", policy="explore", navigator=nav,
                           world=MockWorld(grid), max_steps=4000, clock=time.monotonic, idle=time.sleep,
                           return_to_dock=on)
    runners.append(runner)
    runner.start()
    say("started", lease=nav.headers["x-lease-id"], mission=len(runners))
    waited = False
    while runner.tick():
        if runner._navigator._own is not None:
            if not waited:
                say("goal", place=runner._navigator._own, mission=len(runners))
            if not on:
                return
            if not waited:
                waited = True
                time.sleep(5.0)
        time.sleep(0.05)
    say("over", outcome=runner.status().get("outcome"), why=runner.status().get("end_reason"))


def stop():
    runner = runners[-1]
    runner.stop()
    say("ended", at_end=runner._ended_mono)


def extra(x, y):
    try:
        got = runners[-1]._navigator.set_goal(x, y)
    except Exception as e:  # noqa: BLE001 -- a lost answer is the case
        got = type(e).__name__
    say("extra", got=got)


def home():
    runners[-1]._finish(OUT_OF_BUDGET, "the harness ends the search")
    say("home", state=(runners[-1].status().get("return") or {}).get("state"))


def guarded(fn, *args):
    try:
        fn(*args)
    except Exception as e:  # noqa: BLE001
        say("error", what=f"{type(e).__name__}: {e}")


say("ready")
for line in sys.stdin:
    word, *args = line.split()
    fn = {"mission": lambda: mission(False), "mission-on": lambda: mission(True), "stop": stop, "home": home,
          "extra": lambda: extra(*map(float, args))}[word]
    threading.Thread(target=guarded, args=(fn,), daemon=True).start()
