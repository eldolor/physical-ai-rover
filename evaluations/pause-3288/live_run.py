"""3.288.B's live mission (CLAUDE.md 7.2): uvicorn robot + brain servers, a
`frontier` find through the brain's HTTP API, and a person's D-pad hold
(POST /wheels as twin-dpad, refreshed every 0.25 s as the twin's hold is)
mid-mission. Prints a JSON summary. Run from the repo root with the servers
up on PICAR_ROBOT_PORT / PICAR_BRAIN_PORT."""
import json
import os
import sys
import time

import httpx

R = f"http://127.0.0.1:{os.environ['PICAR_ROBOT_PORT']}"
B = f"http://127.0.0.1:{os.environ['PICAR_BRAIN_PORT']}"
HOLD_S = float(sys.argv[1]) if len(sys.argv) > 1 else 4.0
c = httpx.Client(timeout=10)


def st():
    return c.get(B + "/mission/status").json()


r = c.post(B + "/mission/start", json={"target_object": "red backpack", "policy": "frontier",
                                        "mission_time_limit_s": 240})
assert r.status_code == 200, r.text
t0 = time.monotonic()
while st()["step"] < 6:
    time.sleep(0.2)
steps_before = st()["step"]
odo = c.get(R + "/odometry").json()
press = time.monotonic()
held, paused_polls, polls = [], 0, 0
w = c.get(R + "/wheels").json()
speed = 0.15 / w["wheel_radius_m"]
while time.monotonic() - press < HOLD_S:
    a = c.post(R + "/wheels", json={"left_rad_s": -speed, "right_rad_s": speed},
               headers={"x-driver": "twin-dpad"}).json()
    held.append(a.get("executed"))
    s = st()
    polls += 1
    paused_polls += bool(s.get("paused"))
    time.sleep(0.25)
c.post(R + "/wheels", json={"left_rad_s": 0, "right_rad_s": 0}, headers={"x-driver": "twin-dpad"})
release = time.monotonic()
odo_held = c.get(R + "/odometry").json()
s = st()
paused_at_release = s.get("paused")
resumed_after = None
while time.monotonic() - release < 10:
    s = st()
    if not s.get("paused"):
        resumed_after = round(time.monotonic() - release, 2)
        break
    time.sleep(0.05)
steps_resume = st()["step"]
while st()["running"] and time.monotonic() - t0 < 300:
    time.sleep(1)
if st()["running"]:
    c.post(B + "/mission/stop")
end = st()
print(json.dumps({
    "hold_s": HOLD_S, "person_posts": len(held), "person_posts_executed": sum(bool(x) for x in held),
    "status_polls_while_held": polls, "paused_on_polls": paused_polls,
    "paused_at_release": paused_at_release, "resumed_after_release_s": resumed_after,
    "steps_before_press": steps_before, "steps_at_resume": steps_resume, "steps_end": end["step"],
    "odometry_before": odo, "odometry_after_hold": odo_held,
    "outcome": end["outcome"], "cancelled_by": end["cancelled_by"], "end_reason": end["end_reason"],
    "holds": end.get("holds"), "log_tail": end["log_tail"][-25:],
}, indent=1))
