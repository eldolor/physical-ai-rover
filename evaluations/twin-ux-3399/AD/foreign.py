# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.AD, stage 1: what a tap's answer says when a STOP that is not this page's cuts it. HTTP posts,
no page. Trials, uncounted.

    python evaluations/twin-ux-3399/AD/foreign.py ROWS.jsonl [--runs 3] [--only direct,ros,fallback] [--scenes tap1,tap2-hang]

`probe.py`'s stack. Under `ros` a stand-in for the wheel plugin posts every 50 ms: `_actuator()` of 3.454's
`count.py` at fda9d95f0. `fallback` is `ROBOT_DRIVE=ros` without it, so a person drives by the direct fallback.
One or two LEFT 90 as `twin-dpad`, 0.25 s apart, then a STOP of `by`: `person` (another phone: `twin-dpad` with a
tap id of its own) or `brain`. Times are ms from the STOP's arrival. `health`: a GET /health sent as the first answer
of a tap came, and what its `stop_mark` counted beside the one before the taps.
"""
import argparse
import json
import threading
import time
import uuid

import httpx

import probe
from probe import CODE, now

LEFT = {"action": "LEFT", "angle": 90}
# bridge: None (healthy), or what each `GET /goal` does: seconds late, or "hang"
SCENES = [("tap1", 1, None, "person"), ("tap2", 2, None, "person"), ("tap1-slow", 1, 0.8, "person"),
          ("tap2-slow", 2, 0.8, "person"), ("tap2-hang", 2, "hang", "person"), ("tap2-brain", 2, None, "brain"),
          ("tap2-brain-slow", 2, 0.8, "brain")]


class Bridge(probe.Bridge):
    twist = (0.0, 0.0, 0.0)

    def act(self, route, body):
        if route == "POST /cmd_vel":
            t = json.loads(body)
            self.twist = (t.get("linear_m_s", 0.0), t.get("angular_rad_s", 0.0), now())
        return super().act(route, body)


class Stack(probe.Stack):
    def __init__(self, drive):
        super().__init__(drive="direct" if drive == "direct" else "ros", bridge=Bridge)
        self.http = httpx.Client(base_url=self.robot, timeout=40, headers={"x-app-secret": CODE, "x-driver": "twin-dpad"})
        self.done = threading.Event()
        if drive == "ros":
            w = self.http.get("/wheels").json()
            threading.Thread(target=self._actuator, args=(w["wheel_radius_m"], w["track_width_m"]), daemon=True).start()
            time.sleep(1.0)

    def _actuator(self, r, track):
        c = httpx.Client(base_url=self.robot, timeout=5, headers={"x-driver": "ros", "x-app-secret": CODE})
        while not self.done.wait(0.05):
            v, w, at = self.bridge.twist
            w, v = (w, v) if now() - at < 0.25 else (0.0, 0.0)
            try:
                c.post("/wheels", json={"left_rad_s": (v - w * track / 2) / r, "right_rad_s": (v + w * track / 2) / r})
            except httpx.HTTPError:
                pass

    def heading(self):
        return httpx.get(self.body + "/truth", headers={"x-app-secret": CODE}, timeout=5).json()["heading_deg"]


def turned(a, b):
    return round((b - a + 180) % 360 - 180, 1)


def one(s, name, taps, bridge, by, run):
    s.well()
    time.sleep(1.5)
    mark = s.http.get("/health").json()["stop_mark"]
    if bridge:
        s.bridge.faults = {"GET /goal": bridge}
    answers, health, first, lock = [None] * taps, {}, [], threading.Lock()

    def tap(i):
        got = s.http.post("/action", json=LEFT).json()
        at = now()
        answers[i] = (at, got)
        with lock:
            mine = not first
            first.append(1)
        if mine:
            h = s.http.get("/health").json()
            health.update(asked=at, over=now(), counted=h["stop_mark"]["count"] - mark["count"])
    jobs = []
    for i in range(taps):
        jobs.append(threading.Thread(target=tap, args=(i,)))
        jobs[-1].start()
        time.sleep(0.25)
    time.sleep(0.3)
    t = now()
    head = {"x-stop-tap": uuid.uuid4().hex} if by == "person" else {"x-driver": "brain"}
    said = s.http.post("/stop", json={}, headers=head).json()
    at_stop, over = s.heading(), now()
    for j in jobs:
        j.join()
    time.sleep(0.6)

    def ms(x):
        return round(1000 * (x - t))
    return {"scene": name, "run": run, "counted": False, "by": by, "stop_ms": ms(over),
            "taps": [{"ms": ms(at), "answer": got} for at, got in answers],
            "health_ms": [ms(health["asked"]), ms(health["over"])], "the_mark_counted": health["counted"],
            "stop_said": said["stop_mark"]["count"] - mark["count"], "turned_after_deg": turned(at_stop, s.heading())}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("rows")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--only", default="direct,ros,fallback")
    ap.add_argument("--scenes", default=",".join(x[0] for x in SCENES))
    a = ap.parse_args()
    lock = threading.Lock()

    def lane(drive):
        s = Stack(drive)
        try:
            for run in range(a.runs):
                for scene in (x for x in SCENES if x[0] in a.scenes.split(",")):
                    try:
                        row = one(s, *scene, run)
                    except Exception as e:  # noqa: BLE001 -- a run that breaks is a row too
                        row = {"scene": scene[0], "run": run, "counted": False, "broke": repr(e)[:300]}
                    with lock, open(a.rows, "a") as f:
                        f.write(json.dumps({"drive": drive, **row}) + "\n")
        finally:
            s.done.set()
            s.close()
    lanes = [threading.Thread(target=lane, args=(d,)) for d in a.only.split(",")]
    for x in lanes:
        x.start()
    for x in lanes:
        x.join()
