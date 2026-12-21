"""3.385.G: save a large map with one long explore mission, then reload it.

    python large_map_live.py save     # explore missions in one mapping session, until the saved
                                         # graph is MIN_BYTES or SESSION_S (4200) is spent
    python large_map_live.py reload   # a fresh stack on the same /maps: waits for the verdict

G/reload_live.py with a full mission in place of 45 s. Prints JSON lines.
"""
import glob
import json
import os
import sys
import time

import httpx

H = {"x-app-secret": os.environ["LOCAL_SECRET"]}
MISSION_S = float(os.environ.get("MISSION_S", "3600"))
SESSION_S = float(os.environ.get("SESSION_S", "4200"))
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
    saved, short = 0, 0
    while True:
        r = brain.post("/mission/start", json={"target_object": "purple elephant", "policy": "explore",
                                               "mission_time_limit_s": MISSION_S})
        r.raise_for_status()
        began, last, s = time.monotonic(), 0.0, None
        while time.monotonic() < began + MISSION_S + 120:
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
        took = time.monotonic() - began
        say(outcome=(s or {}).get("outcome"), end_reason=(s or {}).get("end_reason"), mission_s=round(took))
        stats = get(bridge, "/nav/stats")
        h = wait(lambda h: (h["map"].get("saved") or 0) > saved and not h["map"].get("saving"), 300, "map saved")
        saved = h["map"]["saved"]
        size = max((os.path.getsize(p) for p in glob.glob(os.environ["MAPS_DIR"] + "/*/v*/graph.posegraph")),
                   default=0)
        say(phase="save", posegraph=size, map=h["map"], nav=stats)
        short = short + 1 if took < 60 else 0
        if size >= int(os.environ["MIN_BYTES"]) or time.monotonic() - t0 > SESSION_S or short >= 3:
            break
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
