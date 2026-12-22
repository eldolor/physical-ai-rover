# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/tight-home-3228c/run_nooks.py -- 3.228.C's desktop half
(`docs/plans/ros-alignment/3.228-trip-home-fails.md`, "C: desktop half").

    eval "$(python tools/plan_section.py env 3.228)"; export PICAR_ROS_NETWORK=host
    python evaluations/tight-home-3228c/run_nooks.py <out_dir> [valid_nooks=10] [rerun=k,k]

One live stack per nook (`tests/demo_explore.py`'s `stack()`, which holds the
exclusive desktop lock): three of `scaled_house`'s objects moved into the
nook's U before the ROS container starts, a survey started at the dock with a
10 s limit, a person's nav2 goal (and, failing that, D-pad) into the nook's
mouth while the survey is paused under the person's hold, then let go: the
trip home runs from the mouth. Raw logs stay in each stack's run directory
(EXPLORE_LOGDIR); `<out_dir>/nook-<k>.json` keeps the record per nook.
"""

import json
import math
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
os.environ["ROBOT_LIDAR_SELF_BOX_CM"] = "-7.1,3.2,-10.7,8.5"
os.environ["VISION_URL"] = ""          # no cloud address for the brain
os.environ["LOCAL_VLM_URL"] = ""

import httpx                           # noqa: E402
import demo_explore as dx              # noqa: E402
from tight_home_sweep import nooks     # noqa: E402

CELL = 0.30
HOUSE = "scaled_house"
SOURCES = [(2, 2), (2, 10), (24, 2)]   # sofa, bed, refrigerator
LIMIT_S = 10.0
MAP_LIMIT_S = 300.0
IN_MOUTH_M = 0.75 * CELL
PERSON = {"x-driver": "twin-dpad"}
TRIP_WAIT_S = 700.0

_real_run, _real_popen = subprocess.run, subprocess.Popen
_moves = {"todo": None, "done": None}


def u_cells(c, d):
    p = (-d[1], d[0])
    return [(c[0] + d[0], c[1] + d[1]), (c[0] + p[0], c[1] + p[1]), (c[0] - p[0], c[1] - p[1])]


def _run(args, *a, **k):
    # The nook's objects go in after the robot server is up and before the
    # ROS container starts, so SLAM never maps them where they stood.
    if isinstance(args, list) and args[:2] == ["docker", "run"] and _moves["todo"]:
        out = []
        for src, dst in _moves["todo"]:
            r = httpx.post(f"http://127.0.0.1:{dx.ROBOT}/sim/objects/move",
                           json={"src": list(src), "dst": list(dst)}, timeout=10)
            if r.status_code != 200:
                raise RuntimeError(f"move {src} -> {dst} refused: {r.status_code} {r.text}")
            out.append([list(src), list(dst)])
        _moves["done"], _moves["todo"] = out, None
    return _real_run(args, *a, **k)


def _popen(args, *a, **k):
    # The robot server at INFO, so its REVERSE leg lines are kept.
    if isinstance(args, list) and "robot.server:app" in args and "env" in k:
        k["env"] = dict(k["env"], PICAR_LOG_LEVEL="INFO")
    return _real_popen(args, *a, **k)


dx.subprocess.run = _run
dx.subprocess.Popen = _popen


def truth(robot):
    t = robot.get("/world/truth").json()
    return t["x_m"], t["y_m"], t.get("heading_deg")


class Hold:
    """A person holding the robot: a camera-only LOOK_CENTER every 0.4 s
    (moves no wheel, ends no goal) keeps the person's arbitration."""

    def __init__(self, robot):
        self.robot, self.stop, self.sent = robot, threading.Event(), 0
        self.t = threading.Thread(target=self._loop, daemon=True)

    def _loop(self):
        while not self.stop.is_set():
            try:
                self.robot.post("/action", json={"action": "LOOK_CENTER"}, headers=PERSON)
                self.sent += 1
            except httpx.HTTPError:
                pass
            self.stop.wait(0.4)

    def __enter__(self):
        self.t.start()
        return self

    def __exit__(self, *exc):
        self.stop.set()
        self.t.join(timeout=2)


def goal_and_wait(robot, x, y, centre, cap_s, settle_in_mouth):
    r = robot.post("/world/goal", json={"x_m": x, "y_m": y}, headers=PERSON).json()
    log = [{"goal": [round(x, 3), round(y, 3)], "reply": {k: r.get(k) for k in ("accepted", "reason", "detail")}}]
    if not r.get("accepted"):
        return log
    t0 = time.time()
    last = truth(robot)
    still_since = time.time()
    while time.time() - t0 < cap_s:
        time.sleep(0.25)
        g = (robot.get("/world/goal").json().get("goal") or {})
        p = truth(robot)
        if math.hypot(p[0] - last[0], p[1] - last[1]) > 0.01:
            last, still_since = p, time.time()
        if g.get("state") not in ("pending", "active"):
            log.append({"ended": g.get("state"), "after_s": round(time.time() - t0, 1)})
            return log
        if settle_in_mouth and math.hypot(p[0] - centre[0], p[1] - centre[1]) < IN_MOUTH_M \
                and time.time() - still_since >= 3.0:
            break
    robot.delete("/world/goal")
    log.append({"cancelled_after_s": round(time.time() - t0, 1)})
    time.sleep(1.0)
    return log


def wrap(a):
    return (a + 180.0) % 360.0 - 180.0


def compass(vx, vy):
    """The bearing of a house-frame direction: `heading_deg` is a compass
    bearing, the grid's angle plus 90 degrees (sim/grid_world.py)."""
    return (math.degrees(math.atan2(vy, vx)) + 90.0) % 360.0


_turn_sign = [1.0]                      # +1: LEFT raises heading_deg; set from what a turn measured


def face(robot, target_deg, log):
    for _ in range(6):
        h = truth(robot)[2]
        err = wrap(target_deg - h)
        if abs(err) < 1.0:
            return
        action = "LEFT" if err * _turn_sign[0] > 0 else "RIGHT"
        r = robot.post("/action", json={"action": action, "angle": max(1, int(round(abs(err))))},
                       headers=PERSON).json()
        log.append({"turn": action, "angle": round(abs(err), 1), "reason": r.get("reason")})
        # The sign from the heading's measured change, never from the error
        # left (review: an overshoot grows the error without a wrong sign).
        turned = wrap(truth(robot)[2] - h)
        if abs(turned) > 0.5:
            _turn_sign[0] = (1.0 if turned > 0 else -1.0) * (1.0 if action == "LEFT" else -1.0)


def line_up(robot, c, d, log):
    """A person lining the robot up on the nook's axis by eye (the true
    pose). A D-pad FORWARD is one 0.30 m move under `drive: ros`, so: turn
    off the axis by asin(offset / 0.30 m) toward it, one move, and back."""
    centre = ((c[0] + 0.5) * CELL, (c[1] + 0.5) * CELL)
    p = (-d[1], d[0])
    for _ in range(4):
        x, y, _h = truth(robot)
        e = (x - centre[0]) * p[0] + (y - centre[1]) * p[1]
        ahead = (centre[0] - x) * d[0] + (centre[1] - y) * d[1]
        if abs(e) < 0.015 or ahead < 1.5 * CELL:     # review: never line up inside the U
            break
        th = math.asin(min(1.0, abs(e) / CELL))
        s = -1.0 if e > 0 else 1.0
        vx = math.cos(th) * d[0] + math.sin(th) * s * p[0]
        vy = math.cos(th) * d[1] + math.sin(th) * s * p[1]
        face(robot, compass(vx, vy), log)
        r = robot.post("/action", json={"action": "FORWARD", "speed": 50, "duration": 1.0},
                       headers=PERSON).json()
        x1, y1, _ = truth(robot)
        log.append({"line_up_from": round(e, 3), "to": round((x1 - centre[0]) * p[0] + (y1 - centre[1]) * p[1], 3),
                    "reason": r.get("reason")})
    face(robot, compass(*d), log)


def stand_free(cell):
    from sim.grid_world import CELL_WALL
    from sim.maps import build_world
    w = build_world(HOUSE)
    return w._cell(*cell) != CELL_WALL and tuple(cell) not in w.objects


def drive_in(robot, c, d):
    centre = ((c[0] + 0.5) * CELL, (c[1] + 0.5) * CELL)
    log = {"a": goal_and_wait(robot, *centre, centre, 120.0, True)}
    p = truth(robot)
    if math.hypot(p[0] - centre[0], p[1] - centre[1]) < IN_MOUTH_M:
        log["way"] = "a"
        return log, p
    # Amendment 4: the stand three cells out where that is floor, so the
    # line-up's 0.30 m step is not clamped short by the U ahead.
    back = 3 if stand_free((c[0] - 3 * d[0], c[1] - 3 * d[1])) else 2
    log["stand_cells"] = back
    stand = ((c[0] - back * d[0] + 0.5) * CELL, (c[1] - back * d[1] + 0.5) * CELL)
    log["b"] = goal_and_wait(robot, *stand, centre, 90.0, False)
    line_up(robot, c, d, log["b"])
    for _ in range(8):
        r = robot.post("/action", json={"action": "FORWARD", "speed": 50, "duration": 1.0},
                       headers=PERSON).json()
        log["b"].append({"forward": {k: r.get(k) for k in ("reason", "detail")},
                         "truth": [round(v, 3) for v in truth(robot)]})
        if r.get("reason"):
            break
    p = truth(robot)
    log["way"] = "b" if math.hypot(p[0] - centre[0], p[1] - centre[1]) < IN_MOUTH_M else None
    return log, p


def wait_mission(brain, robot, cap_s):
    """Poll the mission once a second until it has ended and is not driving
    home; each sample with the true pose."""
    samples, t0 = [], time.time()
    while time.time() - t0 < cap_s:
        s = brain.get("/mission/status").json()
        p = truth(robot)
        ret = s.get("return") or {}
        samples.append({"t": round(time.time() - t0, 1), "truth": [round(p[0], 3), round(p[1], 3), p[2]],
                        "running": s.get("running"), "outcome": s.get("outcome"),
                        "return": {kk: ret.get(kk) for kk in ("state", "reason", "escapes", "metres")}})
        if not s.get("running") and ret.get("state") != "returning":
            break
        time.sleep(1.0)
    return samples


def one(k, c, d, out_dir):
    _moves["todo"] = list(zip(SOURCES, u_cells(c, d)))
    load = os.getloadavg()
    robot = dx.stack(HOUSE)
    brain = httpx.Client(base_url=f"http://127.0.0.1:{dx.BRAIN}", timeout=30)
    rec = {"nook": k, "cell": list(c), "dir": list(d), "moves": _moves["done"], "load_before": load,
           "run_dir": dx.RUN_DIR, "health": robot.get("/health").json()}
    time.sleep(35)                      # the bridge's start truth (service/slam/README.md)
    rec["house_dock_truth"] = truth(robot)
    r = brain.post("/mission/start", json={"job": "survey", "policy": "explore",
                                            "mission_time_limit_s": MAP_LIMIT_S})
    rec["map_start"] = r.status_code
    map_samples = wait_mission(brain, robot, MAP_LIMIT_S + TRIP_WAIT_S)
    Path(dx.RUN_DIR, "map_samples.jsonl").write_text("\n".join(json.dumps(x) for x in map_samples))
    m = brain.get("/mission/status").json()
    rec["map_survey"] = {"outcome": m.get("outcome"), "end_reason": m.get("end_reason"),
                         "return": m.get("return")}
    dock = truth(robot)
    rec["dock_truth"] = dock
    with Hold(robot) as hold:
        time.sleep(0.5)
        r = brain.post("/mission/start", json={"job": "survey", "policy": "explore",
                                                "mission_time_limit_s": LIMIT_S})
        rec["start"] = {"status": r.status_code, "body": r.json()}
        rec["drive_in"], at = drive_in(robot, c, d)
        rec["hold_probes"] = hold.sent
    rec["let_go_truth"] = at
    rec["let_go_wall"] = time.time()
    centre = ((c[0] + 0.5) * CELL, (c[1] + 0.5) * CELL)
    rec["valid"] = rec["drive_in"]["way"] is not None
    samples, trip_start = [], None
    if rec["valid"]:
        samples = wait_mission(brain, robot, TRIP_WAIT_S)
        trip_start = next((x["truth"] for x in samples if x["return"]["state"] == "returning"), None)
        rec["status"] = brain.get("/mission/status").json()
        if trip_start is not None and math.hypot(trip_start[0] - at[0], trip_start[1] - at[1]) > IN_MOUTH_M:
            rec["valid"], rec["invalid_why"] = False, "the trip home did not start in the mouth"
    else:
        rec["invalid_why"] = "the drive-in did not reach the mouth"
    end = truth(robot)
    rec["trip_start_truth"] = trip_start
    rec["end_truth"] = end
    rec["end_err_m"] = round(math.hypot(end[0] - dock[0], end[1] - dock[1]), 3)
    hd = rec["house_dock_truth"]
    rec["start_to_house_dock_m"] = round(math.hypot(dock[0] - hd[0], dock[1] - hd[1]), 3)
    rec["centre"] = centre
    Path(out_dir, f"nook-{k}.json").write_text(json.dumps(rec, indent=1, default=str))
    Path(dx.RUN_DIR, "samples.jsonl").write_text("\n".join(json.dumps(x) for x in samples))
    ret = (rec.get("status") or {}).get("return") or {}
    print(f"nook {k} {c} {d}: valid={rec['valid']} way={rec['drive_in']['way']} "
          f"return={ret.get('state')} reason={str(ret.get('reason'))[:80]} escapes={ret.get('escapes')} "
          f"err={rec['end_err_m']} m", flush=True)
    return rec


def main(argv):
    """`want` is the total of valid nooks in `out_dir`. A nook already
    recorded there is kept and counted (review: a resumed run must not run
    `want` more); an invalid one is run again only if named in `rerun`
    (a comma list), its old record kept as `nook-<k>-attempt<n>.json`."""
    out_dir = Path(argv[1])
    out_dir.mkdir(parents=True, exist_ok=True)
    want = int(argv[2]) if len(argv) > 2 else 10
    rerun = {int(x) for x in argv[3].split(",") if x} if len(argv) > 3 else set()
    valid = 0
    try:
        for k, (c, d) in enumerate(nooks(want + 20)):
            if valid >= want:
                break
            old = out_dir / f"nook-{k}.json"
            if old.exists():
                if json.loads(old.read_text())["valid"]:
                    valid += 1
                    continue
                if k not in rerun:
                    continue
                n = 1
                while (out_dir / f"nook-{k}-attempt{n}.json").exists():
                    n += 1
                old.rename(out_dir / f"nook-{k}-attempt{n}.json")
            rec = one(k, c, d, out_dir)
            valid += bool(rec["valid"])
        if valid < want:
            print(f"only {valid} valid nooks of {want}", flush=True)
    finally:
        dx._kill_ports()                # keeps the last container's log in its run directory


if __name__ == "__main__":
    main(sys.argv)
