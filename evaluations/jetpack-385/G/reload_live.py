"""3.385.G review of d1db0f8df: save a map, then reload it, on Jazzy.

    python reload_live.py save     # an explore mission ~45 s, stopped; waits for the save
    python reload_live.py reload   # a fresh container on the same /maps: waits for the verdict

Run each through G/live.sh with EXTRA_DOCKER_ARGS="-v <dir>:/maps", a fresh
stack per phase, so the robot starts at the same dock. Prints JSON lines.
"""
import json
import os
import sys
import time

import httpx

SECRET = os.environ["LOCAL_SECRET"]
H = {"x-app-secret": SECRET}
bridge = httpx.Client(base_url=os.environ["PICAR_BRIDGE_URL"], headers=H, timeout=10)
brain = httpx.Client(base_url=os.environ["PICAR_BRAIN_URL"], headers=H, timeout=30)


def health():
    return bridge.get("/health").json()


def wait(pred, limit_s, what):
    end = time.monotonic() + limit_s
    while time.monotonic() < end:
        h = health()
        if pred(h):
            return h
        time.sleep(0.5)
    print(json.dumps({"timeout": what, "slam": health().get("slam"), "map": health().get("map")}))
    sys.exit(1)


phase = sys.argv[1]
t0 = time.monotonic()
if phase == "save":
    h = wait(lambda h: h["slam"]["state"] == "ready" and (h.get("nav2") or {}).get("active"), 120, "slam ready")
    print(json.dumps({"phase": "save", "slam": h["slam"]["state"], "mode": h["slam"]["mode"],
                      "reload": h["slam"]["reload"], "t_s": round(time.monotonic() - t0, 1)}))
    r = brain.post("/mission/start", json={"target_object": "purple elephant", "policy": "explore",
                                           "mission_time_limit_s": 300})
    r.raise_for_status()
    time.sleep(45)
    brain.post("/mission/stop")
    h = wait(lambda h: (h["map"].get("saved") or 0) >= 1 and not h["map"].get("saving"), 60, "map saved")
    print(json.dumps({"phase": "save", "map": h["map"], "t_s": round(time.monotonic() - t0, 1)}))
elif phase == "reload":
    seen = []
    end = time.monotonic() + 120
    while time.monotonic() < end:
        h = health()
        s = h["slam"]
        key = (s["state"], s["mode"], s["reload"].get("result"))
        if not seen or seen[-1][0] != key:
            seen.append((key, round(time.monotonic() - t0, 1)))
            print(json.dumps({"t_s": seen[-1][1], "state": s["state"], "mode": s["mode"],
                              "reload": s["reload"].get("result")}))
        if s["state"] in ("ready", "failed"):
            break
        time.sleep(0.2)
    print(json.dumps({"phase": "reload", "slam": h["slam"]["state"], "mode": h["slam"]["mode"],
                      "reload": h["slam"]["reload"], "map_id": h["map"]["map_id"]}))
    sys.exit(0 if h["slam"]["reload"].get("result") == "matched" else 1)
