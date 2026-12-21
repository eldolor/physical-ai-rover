"""3.385.G: save a large map with one long explore mission, then reload it.

    python large_map_live.py save     # one explore mission, up to MISSION_S (900), then the save
    python large_map_live.py reload   # a fresh stack on the same /maps: waits for the verdict

G/reload_live.py with a full mission in place of 45 s. Prints JSON lines.
"""
import json
import os
import sys
import time

import httpx

H = {"x-app-secret": os.environ["LOCAL_SECRET"]}
MISSION_S = float(os.environ.get("MISSION_S", "900"))
bridge = httpx.Client(base_url=os.environ["PICAR_BRIDGE_URL"], headers=H, timeout=30)
brain = httpx.Client(base_url=os.environ["PICAR_BRAIN_URL"], headers=H, timeout=30)
t0 = time.monotonic()


def say(**kw):
    print(json.dumps({"t_s": round(time.monotonic() - t0, 1), **kw}), flush=True)


def get(client, path):
    try:
        r = client.get(path)
        r.raise_for_status()
        return r.json()
    except httpx.HTTPError as e:
        say(poll_error=f"{path}: {type(e).__name__}")
        return None


def wait(pred, limit_s, what):
    end = time.monotonic() + limit_s
    h = None
    while time.monotonic() < end:
        h = get(bridge, "/health")
        if h and pred(h):
            return h
        time.sleep(0.5)
    say(timeout=what, slam=(h or {}).get("slam"), map=(h or {}).get("map"))
    sys.exit(1)


if sys.argv[1] == "save":
    h = wait(lambda h: h["slam"]["state"] == "ready" and (h.get("nav2") or {}).get("active"), 120, "slam ready")
    say(phase="save", slam=h["slam"]["state"], mode=h["slam"]["mode"])
    r = brain.post("/mission/start", json={"target_object": "purple elephant", "policy": "explore",
                                           "mission_time_limit_s": MISSION_S})
    r.raise_for_status()
    end, last = time.monotonic() + MISSION_S + 120, 0.0
    while time.monotonic() < end:
        s = get(brain, "/mission/status")
        if s and not s["running"]:
            break
        if s and time.monotonic() - last > 60:
            last = time.monotonic()
            say(running=True, budget=s["budget"].get("elapsed_s"))
        time.sleep(2)
    else:
        brain.post("/mission/stop")
        s = get(brain, "/mission/status")
    say(outcome=(s or {}).get("outcome"), end_reason=(s or {}).get("end_reason"))
    stats = get(bridge, "/nav/stats")
    h = wait(lambda h: (h["map"].get("saved") or 0) >= 1 and not h["map"].get("saving"), 300, "map saved")
    say(phase="save", map=h["map"], nav=stats)
else:
    key, h = None, None
    end = time.monotonic() + 180
    while time.monotonic() < end:
        h = get(bridge, "/health") or h
        s = (h or {}).get("slam") or {}
        now = (s.get("state"), s.get("mode"), (s.get("reload") or {}).get("result"))
        if now != key:
            key = now
            say(state=now[0], mode=now[1], reload=now[2])
        if now[0] in ("ready", "failed"):
            break
        time.sleep(0.2)
    s = (h or {}).get("slam") or {}
    say(phase="reload", slam=s.get("state"), mode=s.get("mode"), reload=s.get("reload"))
    sys.exit(0 if (s.get("reload") or {}).get("result") == "matched" else 1)
