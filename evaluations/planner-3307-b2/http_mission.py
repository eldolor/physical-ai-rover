# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/planner-3307-b2/http_mission.py -- 3.307.B2's W7: a find through
the brain's HTTP API, with the planner's key on (`PLANNER=mock`) and off.

`control.brain_server.create_app()`'s real routes (`POST /mission/start`,
`GET /mission/status`), its real config load (the env override included) and
its real `MissionRunner`, on MockRobot/MockWorld (`scaled_house`), with
`tests/test_explore.py`'s FakeNav as nav2 (in place of `_new_navigator`).
In process (FastAPI's TestClient), NOT the live uvicorn stack: this cloud
container has no Docker daemon, so no ROS container and no nav2 for a live
explore mission (the section file's "Not run here"). No model is called: the
planner's model is the mock.

    python evaluations/planner-3307-b2/http_mission.py > evaluations/planner-3307-b2/http.json
"""

import json
import os
import sys
import tempfile
import time

ROOT = os.path.realpath(os.path.join(os.path.dirname(__file__), "..", ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

HOUSE, TARGET = "scaled_house", "red backpack"
TIMEOUT_S = 120.0


def mission(planner: str, house: str = HOUSE, target: str = TARGET) -> dict:
    """One find through the brain's HTTP API; returns its final status's
    outcome, steps, goals and planner block."""
    from fastapi.testclient import TestClient

    import control.brain_server as bs
    from sim.maps import build_world
    from sim.mock_robot import MockRobot
    from tests.conftest import RecordingRobot, mock_world_for
    from tests.test_explore import FakeNav

    class Nav(FakeNav):
        base_url = "http://robot.invalid"

        def available(self):
            return True

        def close(self):
            pass

    old_env = os.environ.get("PLANNER")
    old_nav = bs._new_navigator
    with tempfile.TemporaryDirectory() as d:
        cfg = os.path.join(d, "robot.yaml")
        with open(cfg, "w") as f:
            f.write("brain:\n  tick_interval_s: 0.0\n  explore_goal_policy: rule\n")
        os.environ["PLANNER"] = planner
        bs._new_navigator = lambda config, robot, secret: Nav(robot.delegate)
        try:
            app = bs.create_app(config_path=cfg,
                                robot_factory=lambda: RecordingRobot(
                                    MockRobot(build_world(house))),
                                world_factory=mock_world_for)
            with TestClient(app) as client:
                t0 = time.monotonic()
                r = client.post("/mission/start", json={"target_object": target,
                                                        "policy": "explore"})
                if r.status_code != 200:
                    return {"planner": planner, "start": r.status_code, "error": r.text}
                running_planner = client.get("/mission/status").json().get("planner")
                while True:
                    s = client.get("/mission/status").json()
                    if not s["running"] or time.monotonic() - t0 > TIMEOUT_S:
                        break
                    time.sleep(0.05)
                if s["running"]:
                    client.post("/mission/stop")
                    s = client.get("/mission/status").json()
                t1 = time.monotonic()      # a report is set once the robot has stopped
                while (s.get("outcome") in ("exhausted", "out_of_budget", "cancelled")
                       and s.get("report") is None and time.monotonic() - t1 < 5.0):
                    time.sleep(0.05)
                    s = client.get("/mission/status").json()
        finally:
            bs._new_navigator = old_nav
            if old_env is None:
                os.environ.pop("PLANNER", None)
            else:
                os.environ["PLANNER"] = old_env
    return {"planner_key": planner, "house": house, "target": target,
            "start": 200, "outcome": s["outcome"], "end_state": s["end_state"],
            "error": s["error"], "step": s["step"],
            "goals": (s.get("explore") or {}).get("goals_sent"),
            "wall_s": round(time.monotonic() - t0, 1),
            "planner_while_running": running_planner is not None,
            "planner": s.get("planner"),
            # A report is built for exhausted, out_of_budget and cancelled ends
            # only (the runner's REPORTED): None after a found.
            "report_has_planner": (None if s.get("report") is None
                                   else "planner" in s["report"])}


def main():
    out = {"on": mission("mock"), "off": mission("off")}
    print(json.dumps(out, indent=1, sort_keys=True))


if __name__ == "__main__":
    main()
