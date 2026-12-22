# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
PLAN-ros-alignment.md 3.360.A: the scorer's simulator check (criteria 1-2).

    python evaluations/localization-3360/run_sim.py soak HOUSE MINUTES EVERY_MIN SEED OUT.json
    python evaluations/localization-3360/run_sim.py jumps SLAM_YAML SECONDS OUT.json

`soak`: a fresh stack (tests/demo_explore.stack, under WORLD_MODE=ros) in
HOUSE, and B's session in miniature: back-to-back `explore` missions for a
target that is not in the house, a nav2 tour goal after each, and every
EVERY_MIN minutes a drive back to the start mark (a nav2 goal) and a
simulated "tape" reading at rest (scorer.simulate_tape, seeded). The output
is B's full report (scorer.report) plus criterion 1's comparison of every
check against `/world/error`, read at the same instant.

`jumps`: 3.38's workload on home_first_floor (one `explore` mission for an
absent target, SECONDS long) with SLAM_YAML mounted over the image's; the
scorer's jump detector against 3.38's truth metric.

Both sample at 1 Hz: the bridge's `/slam/pose` (map and odometry poses from
one reply) and `/world/error`. Ports, container and image come from the
environment (`eval "$(python tools/plan_section.py env 3.360)"`). The live
run holds the desktop lock exclusively (demo_explore.stack takes it). The
output keeps numbers only: no map, no frame, no 1 Hz series.
"""

import importlib.util
import json
import math
import os
import re
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.environ.get("PICAR_ROOT") or os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)

import httpx  # noqa: E402

from tests import demo_explore as dx  # noqa: E402

_spec = importlib.util.spec_from_file_location("scorer_3360", os.path.join(HERE, "scorer.py"))
sc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sc)

TARGET = "purple elephant"          # not in any house: the mission never ends "found"
SETTLE_S = 3.0                      # at rest before a reading: the error then is not latency
RETURN_LEAD_S = 180.0               # start the drive back this long before a check is due:
                                    # the goal's timeout plus slack, so every check is on time
GOAL_TIMEOUT_S = 150.0


class Recorder:
    """The 1 Hz samples, the ROS container's CPU and slam_toolbox's /pose delay."""

    def __init__(self, robot_url, bridge_url, house):
        self.robot_url, self.bridge_url, self.house = robot_url, bridge_url, house
        self.samples = []          # (t, map, odom, err_m, err_deg, odom_err_m)
        self.cpu, self.delay = [], []
        self.contacts, self.min_gap_cm = 0, math.inf
        self.failed_samples, self.failed_contacts = 0, 0     # ticks lost, counted
        self.rooms = set()
        self.stop = threading.Event()
        self.threads = []
        self.proc = None           # the `ros2 topic delay` child, killed by finish()
        from sim.grid_world import CELL_WALL
        from sim.maps import build_world
        w = build_world(house)
        self.walls = {(x, y) for y, row in enumerate(w.layout) for x, c in enumerate(row)
                      if c == CELL_WALL}
        self.room_of = {c: n for n, cs in w.rooms.items() for c in cs}

    def start(self):
        for f in (self._sample, self._cpu, self._delay):
            th = threading.Thread(target=f, daemon=True)
            th.start()
            self.threads.append(th)

    def finish(self):
        self.stop.set()
        if self.proc is not None:
            self.proc.kill()
        for th in self.threads:
            th.join(timeout=30)

    def _sample(self):
        from tests.footprint_sweep import CELL_CM, chassis, gap, square
        r = httpx.Client(base_url=self.robot_url, timeout=5)
        b = httpx.Client(base_url=self.bridge_url, timeout=5)
        while not self.stop.is_set():
            t = time.time()
            try:
                p = b.get("/slam/pose").json()
                e = r.get("/world/error").json()
                truth = e.get("truth") or {}
                usable = e.get("usable") and not _stale(p)
                self.samples.append((t, sc.pose_of(p.get("map")) if usable else None,
                                     sc.pose_of(p.get("odom")) if usable else None,
                                     e.get("position_error_m"), e.get("heading_error_deg"),
                                     e.get("odom_position_error_m")))
            except Exception:  # noqa: BLE001 -- a missed sample is a gap, not an end
                self.failed_samples += 1
                self.stop.wait(max(0.0, 1.0 - (time.time() - t)))
                continue
            try:
                self._contact(r, truth, CELL_CM, chassis, gap, square)
            except Exception:  # noqa: BLE001 -- counted, so "0 contacts" cannot hide it
                self.failed_contacts += 1
            self.stop.wait(max(0.0, 1.0 - (time.time() - t)))

    def _contact(self, r, truth, CELL_CM, chassis, gap, square):
        if truth.get("x_m") is None:
            return
        cell = CELL_CM / 100.0
        x, y = truth["x_m"] / cell, truth["y_m"] / cell
        room = self.room_of.get((int(x), int(y)))
        if room:
            self.rooms.add(room)
        objs = {(o["x"], o["y"]) for o in r.get("/sim/objects").json()["objects"]
                if not o.get("mover")}
        a = chassis(x, y, math.radians(truth["heading_deg"]) - math.pi / 2)
        near = [c for c in self.walls | objs
                if abs(c[0] + 0.5 - x) <= 1.6 and abs(c[1] + 0.5 - y) <= 1.6]
        g = min((gap(a, square(*c)) * CELL_CM for c in near), default=math.inf)
        self.min_gap_cm = min(self.min_gap_cm, g)
        self.contacts += g < 1.0       # demo_survey's contact: within 1 cm

    def _cpu(self):
        while not self.stop.wait(10.0):
            try:
                out = subprocess.run(["docker", "stats", "--no-stream", "--format",
                                      "{{.CPUPerc}}", dx.CONTAINER], capture_output=True,
                                     text=True, timeout=30).stdout.strip().rstrip("%")
                self.cpu.append(float(out))
            except Exception:  # noqa: BLE001
                pass

    def _delay(self):
        # slam_toolbox publishes /pose once per processed scan, stamped with
        # the scan's time: now minus that stamp is its scan-processing time
        # plus queueing and transport (`ros2 topic delay`, one window a second).
        cmd = ["docker", "exec", dx.CONTAINER, "/entrypoint.sh", "bash", "-c",
               "ros2 topic delay /pose"]
        while not self.stop.is_set():
            try:
                p = self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                                                 stderr=subprocess.DEVNULL, text=True)
            except Exception:  # noqa: BLE001
                self.stop.wait(10)
                continue
            try:
                for line in p.stdout:
                    m = re.match(r"\s*average delay:\s*([-0-9.]+)", line)
                    if m:
                        self.delay.append(float(m.group(1)))
                    if self.stop.is_set():
                        break
            finally:
                p.kill()
            self.stop.wait(5)


def _stale(p):
    """world/ros_world.py's rule (POSE_STALE_S): a frozen chain answers its
    last pose for ever, and `age_s` is how a reader tells."""
    return any((p.get(k) or {}).get("age_s", 0) > 1.0 for k in ("map", "odom"))


def wait_stopped(brain, timeout_s=15.0):
    """The status once the loop has really stopped, so the mission's outcome
    is its last one and not `running`."""
    t = time.time()
    st = brain.get("/mission/status").json()
    while st.get("running") and time.time() - t < timeout_s:
        time.sleep(0.5)
        st = brain.get("/mission/status").json()
    return st


def slam_pair(bridge):
    """(map, odom) poses from one reply, or (None, None) if either is
    missing or stale."""
    p = bridge.get("/slam/pose").json()
    if _stale(p):
        return None, None
    return sc.pose_of(p.get("map")), sc.pose_of(p.get("odom"))


def stop_all(robot, brain):
    try:
        if brain.get("/mission/status").json().get("running"):
            brain.post("/mission/stop")
            wait_stopped(brain)
    except Exception:  # noqa: BLE001
        pass
    try:
        robot.delete("/world/goal")
    except Exception:  # noqa: BLE001
        pass


def goal(robot, x, y, timeout_s):
    from tests import demo_nav_goals as ng
    r = ng.run_goal(robot, x, y, timeout_s=timeout_s)
    return {"state": r["state"], "seconds": r.get("seconds"), "end_m": r.get("end_error_m")}


def read_check(robot, bridge, mark_truth, rng, t0, goal_result=None, tries=10):
    """One check at rest, or (mark_truth, None) if no usable, fresh pose came
    in `tries` attempts a second apart: a skipped check, never a crash."""
    time.sleep(SETTLE_S)
    for _ in range(tries):
        try:
            pose, odom = slam_pair(bridge)
            e = robot.get("/world/error").json()
        except (httpx.HTTPError, ValueError):
            pose, e = None, {}
        if pose is not None and odom is not None and e.get("usable") and e.get("truth"):
            break
        time.sleep(1.0)
    else:
        return mark_truth, None
    t = e["truth"]
    body = sc.ours_to_ros(t["x_m"], t["y_m"], t["heading_deg"])
    if mark_truth is None:                     # check 0: the robot stands on the mark
        mark_truth = sc.compose(body, sc.LIDAR)
    reading = sc.simulate_tape(mark_truth, body, rng)
    # A diagnostic only, never the verdict: the same reading with no noise,
    # so the scorer's arithmetic can be told from the tape's noise.
    exact = sc.simulate_tape(mark_truth, body, rng, 0.0, 0.0)
    return mark_truth, {"t": time.time(), "t_min": round((time.time() - t0) / 60, 2),
                        "pose": pose, "odom": odom, "reading": reading, "exact": exact,
                        "goal": goal_result,
                        "world_error_m": e["position_error_m"],
                        "world_heading_deg": e["heading_error_deg"],
                        "world_odom_error_m": e.get("odom_position_error_m")}


def compare(scored):
    """Criterion 1's tape half: the scorer against /world/error at each check.
    /world/error's heading is the project's, clockwise positive; the scorer's
    is ROS's, counter-clockwise, so it is negated before comparing."""
    rows = []
    for c in scored:
        dpos = abs(c["error_m"] - c["world_error_m"])
        dh = abs(sc.wrap_deg(-c["heading_deg"] - c["world_heading_deg"]))
        rows.append({"t_min": c["t_min"], "scorer_m": c["error_m"], "world_m": c["world_error_m"],
                     "scorer_deg": round(-c["heading_deg"], 3), "world_deg": c["world_heading_deg"],
                     "d_pos_cm": round(dpos * 100, 2), "d_head_deg": round(dh, 3),
                     "ok": dpos <= 0.02 and dh <= 1.0})
    exact = sc.score_checks([dict(c, reading=c["exact"]) for c in scored])
    ex = [(abs(e["error_m"] - c["world_error_m"]) * 100,
           abs(sc.wrap_deg(-e["heading_deg"] - c["world_heading_deg"])))
          for e, c in zip(exact, scored)]
    return {"rows": rows, "max_d_pos_cm": max(r["d_pos_cm"] for r in rows),
            "max_d_head_deg": max(r["d_head_deg"] for r in rows),
            "met": all(r["ok"] for r in rows),
            # The diagnostic: the same checks scored on noise-free readings.
            "noise_free_max_d_pos_cm": round(max(e[0] for e in ex), 3),
            "noise_free_max_d_head_deg": round(max(e[1] for e in ex), 3)}


def jumps_vs_truth(rec):
    samples = [(s[0], s[1], s[2]) for s in rec.samples]
    st = sc.steps(samples)
    found = sc.jumps(st)
    truth = sc.truth_jumps([(s[0], s[3]) for s in rec.samples])
    m = sc.match(found, truth)
    t0 = rec.samples[0][0] if rec.samples else 0
    # keyed as steps() rounds an event's time
    err_at = {round(s[0], 2): s[3] for s in rec.samples}
    prev = {round(b[0], 2): round(a[0], 2) for a, b in zip(rec.samples, rec.samples[1:])}
    for ev in m["extra"]:
        # Not part of the verdict: how the TRUE error changed across an extra,
        # so a correcting step (the error falling) reads apart from a false alarm.
        a, b = err_at.get(prev.get(ev["t"])), err_at.get(ev["t"])
        ev["truth_change_m"] = round(b - a, 3) if a is not None and b is not None else None

    def rel(ev):
        return dict(ev, t=round(ev["t"] - t0, 1))
    pairs = sum(1 for a, b in zip(samples, samples[1:]) if b[0] - a[0] <= sc.JUMP_GAP_S)
    scored = sum(1 for a, b in zip(samples, samples[1:]) if b[0] - a[0] <= sc.JUMP_GAP_S
                 and None not in (a[1], a[2], b[1], b[2]))
    span = (samples[-1][0] - samples[0][0]) if samples else 0.0
    return {"samples": len(rec.samples), "failed_samples": rec.failed_samples,
            "failed_contacts": rec.failed_contacts,
            # coverage: pairs the detector could score, against one a second
            "pairs_within_gap": pairs, "pairs_scored": scored,
            "coverage": round(scored / span, 3) if span else None,
            "truth_jumps": [rel(j) for j in truth],
            "found": [rel(j) for j in found], "missed": [rel(j) for j in m["missed"]],
            "extra": [rel(j) for j in m["extra"]],
            "steps_over_0_2_m": [rel(s) for s in st],
            "literal_found": sum(1 for j in found if j["literal"]),
            "max_error_m": round(max((s[3] or 0) for s in rec.samples), 3) if rec.samples else None,
            "met": not m["missed"] and not m["extra"]}


def keep_series(rec, checks, out):
    """The raw 1 Hz series and checks beside OUT, for re-scoring. Pass OUT in
    a scratch directory: the series is not a record and never enters git."""
    side = os.environ.get("LOC3360_SERIES_DIR")
    if side:
        name = os.path.join(side, os.path.basename(out) + ".series.json")
        json.dump({"samples": rec.samples, "checks": checks}, open(name, "w"))


def environment():
    img = os.environ.get("ROS_IMAGE", "vision-picar-ros:latest")
    iid = subprocess.run(["docker", "image", "inspect", "-f", "{{.Id}}", img],
                         capture_output=True, text=True).stdout.strip()[:19]
    distro = subprocess.run(["docker", "exec", dx.CONTAINER, "bash", "-c", "echo $ROS_DISTRO"],
                            capture_output=True, text=True).stdout.strip()
    return {"source": "simulator, the desktop", "image": img, "image_id": iid,
            "ros_distro": distro, "load_avg": [round(x, 2) for x in os.getloadavg()],
            "cores": os.cpu_count()}


def soak(house, minutes, every_min, seed, out):
    robot = dx.stack(house)
    try:
        env_start = environment()
    except Exception:
        dx._kill_ports()
        raise
    brain = httpx.Client(base_url=f"http://127.0.0.1:{dx.BRAIN}", timeout=60)
    bridge = httpx.Client(base_url=f"http://127.0.0.1:{dx.BRIDGE}", timeout=10)
    rng = sc.seeded(seed)
    rec = Recorder(f"http://127.0.0.1:{dx.ROBOT}", f"http://127.0.0.1:{dx.BRIDGE}", house)
    rec.start()
    try:
        return _soak(robot, brain, bridge, rng, rec, house, minutes, every_min, seed, out,
                     env_start)
    finally:
        rec.finish()
        dx._kill_ports()


def _soak(robot, brain, bridge, rng, rec, house, minutes, every_min, seed, out, env_start):
    from tests import demo_nav_goals as ng
    tour = {"scaled_house": ng.SCALED_GOALS, "home_first_floor": ng.HOME_GOALS}[house]
    t0 = time.time()
    odo0 = robot.get("/odometry").json().get("distance_m") or 0.0
    start = robot.get("/world/pose").json()
    mark_truth, c0 = read_check(robot, bridge, None, rng, t0)
    if c0 is None:
        raise RuntimeError("check 0 had no usable pose: the session has no mark")
    checks, missions, legs, skipped = [c0], [], 0, []
    # Due times count from check 0's reading, and every check waits for its
    # time: the gaps are EVERY_MIN and the span is MINUTES, never a little short.
    due = [c0["t"] + k * every_min * 60 for k in range(1, int(minutes // every_min) + 1)]
    while due:
        nxt = due[0]
        if time.time() >= nxt - RETURN_LEAD_S:
            stop_all(robot, brain)
            time.sleep(2)
            g = goal(robot, start["x_m"], start["y_m"], GOAL_TIMEOUT_S)
            stop_all(robot, brain)          # a timed-out goal is still driving: cancel it
            time.sleep(max(0.0, nxt - SETTLE_S - time.time()))
            mark_truth, c = read_check(robot, bridge, mark_truth, rng, t0, g)
            if c is None:
                skipped.append(round((nxt - t0) / 60, 2))
            else:
                checks.append(c)
            due.pop(0)
            continue
        budget = nxt - RETURN_LEAD_S - time.time()
        if budget < 20:
            time.sleep(max(0.0, budget))
            continue
        r = brain.post("/mission/start", json={"target_object": TARGET, "policy": "explore",
                                               "max_steps": 400,
                                               "mission_time_limit_s": int(min(budget, 300))})
        ts = time.time()
        st = {}
        while r.status_code == 200 and time.time() - ts < budget:
            st = brain.get("/mission/status").json()
            if not st.get("running") and st.get("outcome") not in (None, "idle", "running"):
                break
            time.sleep(2)
        if r.status_code == 200 and brain.get("/mission/status").json().get("running"):
            brain.post("/mission/stop")
            st = wait_stopped(brain)
        # A refused start has no outcome: criterion 6 counts it as unrecorded.
        missions.append({"outcome": st.get("outcome") if r.status_code == 200 else None,
                         "start_status": r.status_code, "seconds": round(time.time() - ts)})
        budget = nxt - RETURN_LEAD_S - time.time()
        if budget > 30:
            name, x, y = tour[legs % len(tour)]
            legs += 1
            goal(robot, x, y, min(GOAL_TIMEOUT_S, budget))
    distance = (robot.get("/odometry").json().get("distance_m") or 0.0) - odo0
    env_end = environment()
    rec.finish()
    keep_series(rec, checks, out)
    scored = sc.score_checks(checks)
    rep = sc.report(scored, [(s[0], s[1], s[2]) for s in rec.samples], missions=missions,
                    distance_m=distance, rooms=rec.rooms, contact_samples=rec.contacts,
                    pose_delay_s=rec.delay, cpu_pct=rec.cpu, cores=os.cpu_count())
    for c in rep["checks"]:
        c["t"] = round(c["t"] - t0, 1)
    rep["criterion_4"]["jumps"] = [dict(j, t=round(j["t"] - t0, 1)) for j in rep["criterion_4"]["jumps"]]
    rep["criterion_4"]["steps_over_0_2_m"] = [dict(j, t=round(j["t"] - t0, 1))
                                              for j in rep["criterion_4"]["steps_over_0_2_m"]]
    result = {"mode": "soak", "house": house, "minutes": minutes, "every_min": every_min,
              "seed": seed, "env_start": env_start, "env_end": env_end,
              "skipped_checks_min": skipped,
              # None: the chassis was never within 0.5 m of a wall or object
              "min_gap_cm": round(rec.min_gap_cm, 2) if rec.min_gap_cm < math.inf else None,
              "criterion_1_tape": compare(scored), "jumps_vs_truth": jumps_vs_truth(rec),
              "report": rep}
    json.dump(result, open(out, "w"), indent=1)
    print(json.dumps({k: result[k] for k in ("house", "env_start")}
                     | {"c1": result["criterion_1_tape"]["met"],
                        "jumps": result["jumps_vs_truth"]["met"]}), flush=True)


def jumps_run(slam_yaml, seconds, out):
    house = "home_first_floor"
    robot = dx.stack(house, slam_yaml=slam_yaml)
    try:
        env_start = environment()
    except Exception:
        dx._kill_ports()
        raise
    brain = httpx.Client(base_url=f"http://127.0.0.1:{dx.BRAIN}", timeout=60)
    rec = Recorder(f"http://127.0.0.1:{dx.ROBOT}", f"http://127.0.0.1:{dx.BRIDGE}", house)
    rec.start()
    try:
        r = brain.post("/mission/start", json={"target_object": TARGET, "policy": "explore",
                                               "max_steps": 400, "mission_time_limit_s": seconds})
        t0, st = time.time(), {}
        while r.status_code == 200 and time.time() - t0 < seconds + 60:
            st = brain.get("/mission/status").json()
            if not st.get("running") and st.get("outcome") not in (None, "idle", "running"):
                break
            time.sleep(2)
        stop_all(robot, brain)
        time.sleep(SETTLE_S)
    finally:
        rec.finish()
        keep_series(rec, [], out)
        dx._kill_ports()
    result = {"mode": "jumps", "house": house, "slam": os.path.relpath(slam_yaml, ROOT),
              "seconds": round(time.time() - t0), "outcome": st.get("outcome"),
              "start": r.status_code, "env_start": env_start,
              "jumps_vs_truth": jumps_vs_truth(rec)}
    json.dump(result, open(out, "w"), indent=1)
    j = result["jumps_vs_truth"]
    print(json.dumps({"truth": len(j["truth_jumps"]), "found": len(j["found"]),
                      "missed": len(j["missed"]), "extra": len(j["extra"]),
                      "max_error_m": j["max_error_m"]}), flush=True)


def main():
    a = sys.argv[1:]
    if a[0] == "soak":
        soak(a[1], float(a[2]), float(a[3]), int(a[4]), a[5])
    elif a[0] == "jumps":
        jumps_run(os.path.abspath(a[1]), int(a[2]), a[3])
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
