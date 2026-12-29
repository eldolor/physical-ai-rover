# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""The autopilot, on its way back to the dock or charging on it when a test
says so: a test's helper only.

`tests/test_ui_shutdown_words_3399.py` serves this app. Without ROS the simulator
has no nav2, so no search here goes home by itself. `POST /test/phase?to=` ends
the running search as a search with nothing left does (`returning`), or as a low
battery does and the trip as docked (`charging`), over a nav2 goal that never
arrives. `to=goal_ended` ends that goal, as the robot server's own Stop does, so
the trip sends its next move; asked before the trip has a goal, it waits for one,
or `set_goal()` would undo it. `to=late_goal`, before `returning`, makes that so:
the trip's first goal waits until `goal_ended` is asked. The trip, the charge,
every refusal and every end are the autopilot's own. `to=hold` keeps each status
read until the mission has ended, and `status-held` in the working directory says
that one is waiting."""
import asyncio
import pathlib
import threading

from fastapi import HTTPException

from control.brain_server import app

WAIT_S = 8.0        # under the 10 s a test gives the request


class _StillNav:
    """nav2's side of the gate the runner sends goals through."""

    def __init__(self):
        self.state, self.done = "active", threading.Event()
        self.has_goal, self.end_asked = threading.Event(), threading.Event()
        self.late, self.not_late = _state["late"], False

    def set_goal(self, x_m, y_m):
        if self.late:
            self.late = False
            self.not_late = not self.end_asked.wait(WAIT_S)
        self.state = "active"
        self.has_goal.set()
        return {"accepted": True, "goal_id": "still"}

    def get_goal(self):
        return {"goal": {"state": self.state}}

    def cancel_goal(self):
        return {"cancelled": True}

    def cancel_own(self):
        return None

    def own_goal_live(self):
        return False

    def end(self):
        self.done.set()


_state = {"nav": None, "hold": False, "late": False}


@app.post("/test/phase")
def phase(to: str):
    runner = app.state.brain_state["runner"]
    if to == "goal_ended":
        nav = _state["nav"]
        nav.end_asked.set()
        if not nav.has_goal.wait(WAIT_S):
            raise HTTPException(500, "the trip has sent no goal")
        if nav.not_late:
            raise HTTPException(500, "the late goal went out before its end was asked")
        nav.has_goal.clear()
        nav.state = "canceled"
    elif to == "late_goal":
        _state["late"] = True
    elif to == "hold":
        _state["hold"] = True
    else:
        _state["nav"] = runner._navigator = _StillNav()
        runner.return_to_dock, runner._charge_wanted = True, to == "charging"
        if runner._dock is None:
            runner._dock = {**runner.world.get_pose(), "source": "start"}
        if to == "charging":
            new_trip = runner._new_return_trip

            def docked():
                trip = new_trip()
                trip.step = lambda: ("docked", "0.03 m, 0.7 deg from the dock")
                return trip
            runner._new_return_trip = docked
            runner._finish("out_of_budget", "battery at the floor")
        else:
            runner._finish("exhausted", "nowhere reachable left to look")
    return {"ok": True}


class _HoldStatus:
    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send):
        if (_state["hold"] and scope["type"] == "http" and scope["method"] == "GET"
                and scope["path"] == "/mission/status"):
            runner = app.state.brain_state.get("runner")
            if runner is not None and runner.is_running():
                pathlib.Path("status-held").touch()
                while runner.is_running():
                    await asyncio.sleep(0.005)
        await self.inner(scope, receive, send)


app.add_middleware(_HoldStatus)
