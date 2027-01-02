# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.461.A's trials: simulator, fake motor board, cloud container, uncounted.

    python evaluations/imu-dies-frames-come-3461/measure.py ROWS.jsonl [--design] [--only NAME,...] [--lanes 3]

The robot server is the real one in a process of its own; the body with its board, and the sensors, are programs of their own.
Moves are asked at `/wheels` (0.10 m/s, sent again every 0.1 s, as a finger held down) and at `/action`. One stack a run.
`stand`: 6 s of a dead IMU on flat floor, then a straight move, a turn and a verb, then the IMU comes back. `edge`: the IMU dies
while the robot drives at a drop that the depth camera does not see, 0.5 s in. `tip`: it dies standing, before the same drive.
`fast`: flat floor at 0.3 or 0.5 m/s. `--design kept`: my second design. `verb`: as `tip`, by the brain's FORWARD verbs. `seen`: as `edge`, with a camera that sees the drop.
`NOISE=0`: the simulated IMU without noise, as the fake board's is today unless `SIM_IMU_NOISE=1`."""
import argparse
import concurrent.futures
import itertools
import json
import os
import random
import socket
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
now, CODE = time.monotonic, "a-3461"
DEATHS = {"ok": {"how": "ok"}, "zeros": {"how": "zeros"}, "hold": {"how": "hold"}, "accel0": {"how": "accel0"}, "gyro": {"how": "gyro"},
          **{f"hold{d:+d}": {"how": "hold", "pitch_dps": d} for d in (-20, -5, -1, 5, 20)},
          "turn": {"how": "hold", "yaw_dps": 60}, "reboot": {"how": "zeros", "silent_s": 1.0}}


PORTS, given = threading.Lock(), set()


class Stack:
    def __init__(self, edge=None, seen=False, design=False, start="", repo=None, **more):
        self.procs, self.shm, self.log = [], f"p3461_{uuid.uuid4().hex[:8]}", tempfile.TemporaryFile("w+")
        self.dir = tempfile.TemporaryDirectory()
        drop = ("PICAR_", "ROBOT_", "ROS_", "SIM_", "WORLD_", "APP_SHARED", "ANTHROPIC", "VISION_")
        base = {k: v for k, v in os.environ.items() if not k.startswith(drop)}
        base.update(ROBOT_STOP_FILE="off", SIM_MAP="scaled_house", SIM_IMU_NOISE=os.environ.get("NOISE", "1"), PYTHONPATH=f"{repo or REPO}:{HERE}", APP_SHARED_SECRET=CODE,
                    SIM_BODY_SHM=self.shm, RECORDINGS_DIR=self.dir.name, INTERVENTION_DIR=self.dir.name, WORLD_MODE="none",
                    ROBOT_DRIVE="direct", OMP_NUM_THREADS="1", **({"EDGE_M": str(edge)} if edge else {}), SEEN="1" if seen else "0", START=start)
        base.update(more)
        self.repo = repo or REPO
        try:
            self.body = self.http(self._start("body:app", base), "sim")
            sensors = self._start("sensors:app", base)
            url = self._start("served:app", {**base, "ROBOT_MODE": "hardware", "SIM_MOTOR_BOARD": "fake", "SIM_BODY_URL": str(self.body.base_url),
                                             "SIM_SENSORS_URL": sensors, "DESIGN": design if isinstance(design, str) else "1" if design else "0"})
            self.person, self.brain = self.http(url, "twin-dpad"), self.http(url, "brain")
            self.r = self.person.get("/wheels").json()["wheel_radius_m"]
            time.sleep(1.5)
        except BaseException:
            self.close()
            raise

    def http(self, url, driver):
        return httpx.Client(base_url=url, timeout=30, headers={"x-app-secret": CODE, "x-driver": driver})

    def _start(self, target, env):
        with PORTS:                              # never one that another stack of this process was given: it may not listen yet
            port = None
            while port is None or port in given:
                with socket.socket() as s:
                    s.bind(("127.0.0.1", 0))
                    port = s.getsockname()[1]
            given.add(port)
        p = subprocess.Popen([sys.executable, "-m", "uvicorn", target, "--app-dir", str(HERE), "--host", "127.0.0.1", "--port", str(port),
                              "--log-level", "warning"], cwd=self.repo, env=env, stderr=self.log, stdout=self.log)
        self.procs.append(p)
        url, end = f"http://127.0.0.1:{port}", now() + 60
        while now() < end and p.poll() is None:
            try:
                if httpx.get(url + "/health", timeout=2).status_code < 500:
                    return url
            except httpx.HTTPError:
                time.sleep(0.05)
        self.log.seek(0)
        raise RuntimeError(f"{target} never answered: {self.log.read()[-1500:]}")

    def close(self):
        for p in self.procs:
            p.kill()
            p.wait()
        Path("/dev/shm", self.shm).unlink(missing_ok=True)

    # ---- what is asked and read
    def imu(self, death):
        got = self.body.put("/__imu", json=DEATHS[death]).json()
        self.last_new_s = round(got["died"] - got["fresh"], 3)      # how old the last new sample was at the death
        return got["died"]

    def look(self):
        a, t = self.person.get("/__att").json(), self.body.get("/__truth").json()
        g = a["tilt"]
        return {"t": a["now"], "usable": a["att"]["usable"], "pitch": a["att"].get("pitch_deg"), "state": g["state"], "unusable": g["unusable"],
                "trips": g["trips"], "true_pitch": t["pitch_deg"], "to_edge_m": t["to_edge_m"], "wheels_down": t["wheels_down"],
                "fallen": t["fallen"], "com_over": t["com_over"], "x_m": t["x_m"]}

    def wheels(self, v, turn=False, c=None):
        w = v / self.r
        return (c or self.person).post("/wheels", json={"left_rad_s": -w if turn else w, "right_rad_s": w}).json()


def why(got):
    return " ".join(str(x) for x in (got.get("reason"), got.get("detail"), got.get("clamped"), (got.get("result") or {}).get("reason")) if x)[:160]


def drive(s, seconds, death=None, at=0.5, verb=False, died=None):
    """Drive forward until something stops it, it falls, or `seconds` pass. Rows at every step, and each new answer."""
    t0, rows, says = now(), [], []
    still = None
    while now() - t0 < seconds:
        if death and died is None and now() - t0 >= at:
            died = s.imu(death)
        got = s.brain.post("/action", json={"action": "FORWARD", "speed": 20, "duration": 0.3}).json() if verb else s.wheels(0.10)
        w = why(got)
        if w and (not says or says[-1][1].split("(")[0][:24] != w.split("(")[0][:24]):
            says.append([round(now() - t0, 2), w])
        rows.append(s.look())
        r = rows[-1]
        if r["fallen"] or r["com_over"] or r["wheels_down"] == 0:
            break
        if len(rows) > 8 and abs(rows[-1]["x_m"] - rows[-8]["x_m"]) < 0.002 and now() - t0 > 1.5:
            still = still or now()
            if now() - still > 1.0 and r["state"] != "backing":
                break
        else:
            still = None
        time.sleep(0.02 if verb else 0.07)
    end = rows[-1]
    told = next((r["t"] for r in rows if died and r["t"] > died and r["unusable"]), None)
    trip = next((r["t"] for r in rows if r["trips"]), None)
    return {"died_s": died and round(died - t0, 2), "told_after_s": told and round(told - died, 2), "trip_at_s": trip and round(trip - t0, 2),
            "trip_after_s": trip and died and round(trip - died, 2), "moved_m": round(max(r["x_m"] for r in rows) - rows[0]["x_m"], 3),
            "nearest_edge_m": min(r["to_edge_m"] for r in rows), "com_over": any(r["com_over"] for r in rows),
            "end": {k: end[k] for k in ("usable", "pitch", "state", "unusable", "trips", "true_pitch", "wheels_down", "fallen")}, "says": says[:6]}


def stand(death, design, start=""):
    s = Stack(design=design, start=start)
    try:
        before, died, rows = s.look(), now() if start else s.imu(death), []
        while now() - died < 6.0:
            rows.append(s.look())
            time.sleep(0.05)
        told = next((r["t"] - died for r in rows if r["unusable"]), None)
        out = {"before": before["pitch"], "told_after_s": told and round(told, 2), "usable": sum(r["usable"] for r in rows) / len(rows),
               "pitch_least": min((r["pitch"] for r in rows if r["usable"]), default=None),
               "pitch_most": max((r["pitch"] for r in rows if r["usable"]), default=None)}
        x0, answers = s.look()["x_m"], []
        for _ in range(6):
            answers.append(why(s.wheels(0.10)))
            time.sleep(0.1)
        s.wheels(0.0)
        out["wheels"], out["wheels_moved_m"] = [a for a in answers if a][:1], round(s.look()["x_m"] - x0, 3)
        turn = s.person.post("/action", json={"action": "LEFT", "duration": 0.3}).json()
        out["turn"] = [turn.get("executed"), why(turn)]
        time.sleep(1.3)                          # the person's turn at the wheel lapses
        verb = s.brain.post("/action", json={"action": "FORWARD", "speed": 30, "duration": 0.3}).json()
        out["verb"] = [verb.get("executed"), why(verb)]
        h = s.person.get("/health").json()
        mb = h["motor_board"]
        out["health"] = {"state": h["tilt"]["state"], "unusable": h["tilt"]["unusable"], "trips": h["tilt"]["trips"], "front_drop_cm": h["tilt"]["front_drop_cm"],
                         "imu_dropped": mb["imu_dropped"], "imu_frames": mb["imu_frames"], "frames": mb["frames"], "fresh": mb["fresh"]}
        lost = not s.look()["usable"]
        back, rows, free = s.imu("ok"), [], None
        while now() - back < 1.2:                # standing: nothing is asked, so that the wheels do not move the angle
            rows.append(s.look())
            time.sleep(0.05)
        first = next((r for r in rows if r["usable"]), None) if lost else None
        out["usable_again_s"] = first and round(first["t"] - back, 2)          # null: it was never lost
        out["error_standing_deg"] = rows[-1]["usable"] and round(rows[-1]["pitch"] - rows[-1]["true_pitch"], 2)
        while now() - back < 2.5:                # and then a creep is asked: free from the first yes that stays yes
            free = None if why(s.wheels(0.02)) else free or now()
            time.sleep(0.05)
        out["straight_free_s"] = free and round(free - back, 2)
        out["trips_since"] = s.look()["trips"] - h["tilt"]["trips"]
        s.wheels(0.0)
        sent = s.body.get("/__truth").json()["sent"][-40:]
        out["repeats_healthy"] = [max(len(list(g)) for _, g in itertools.groupby(x[:3] for x in sent)),
                                  max(len(list(g)) for _, g in itertools.groupby(x[3:] for x in sent))]
        return out
    finally:
        s.close()


def edge(death, design, when="edge"):
    s = Stack(edge=0.60, seen=when == "seen", design=design)
    try:
        if when in ("edge", "seen"):
            return drive(s, 14, death if death != "ok" else None)
        died = s.imu(death) if death != "ok" else None
        time.sleep(1.5)
        got = s.look()
        out = drive(s, 20, verb=when == "verb", died=died)
        # told before the drive: only that it was, by 1.5 s (the time itself is `stand`'s)
        return {**out, **({"told_after_s": "before 1.5"} if got["unusable"] else {})}
    finally:
        s.close()


def fast(death, design, v=0.5, on=False):
    """A flat floor at speed, and a death at any moment of the drive. On today's code (`design` false) the person lets go 0.4 s after it,
    when the design would refuse. Then 3 s of nothing but the same finger (design) or none (today): does the stop look like a dip?
    `on`: the finger stays down on today's code too, and the robot drives on."""
    s = Stack(design=design)
    try:
        die, t0, died, x, rows = random.uniform(0.3, 1.3), now(), None, None, []
        while now() - t0 < die + 3.4:
            if died is None and now() - t0 >= die:
                died = s.imu(death)
            if on or design or died is None or now() - died < 0.4:
                s.wheels(v)
            else:
                s.wheels(0.0)
            rows.append({**s.look(), "since": died and round(now() - died, 2)})
            time.sleep(0.05)
        trip = next((r for r in rows if r["trips"]), None)
        far = max(r["x_m"] for r in rows)
        return {"died_s": round(die, 2), "trips": rows[-1]["trips"], "trip_after_s": trip and trip["since"], "backed_m": round(far - rows[-1]["x_m"], 3),
                "pitch_least": min(r["pitch"] for r in rows if r["usable"]), "true_least": min(r["true_pitch"] for r in rows), "state": rows[-1]["state"]}
    finally:
        s.close()


CASES = {**{f"fast {d} {v}": (fast, d, v) for d in ("ok", "zeros", "hold", "accel0", "gyro") for v in (0.3, 0.5)},
         **{f"faston {d} 0.5": (fast, d, 0.5, True) for d in ("zeros", "hold", "gyro")}, **{f"stand {d}": (stand, d) for d in DEATHS}, **{f"start {d}": (stand, d, d) for d in ("zeros", "hold")}, **{f"edge {d}": (edge, d) for d in DEATHS},
         **{f"tip {d}": (edge, d, "tip") for d in ("ok", "zeros", "hold", "accel0", "gyro")}, **{f"verb {d}": (edge, d, "verb") for d in ("ok", "zeros", "hold")},
         **{f"seen {d}": (edge, d, "seen") for d in ("ok", "hold")}}


def one(name, design):
    f, death, *more = CASES[name]
    try:
        return {"case": name, "design": design, **f(death, design, *more)}
    except Exception as e:  # noqa: BLE001 -- a run that broke is a row that says so
        return {"case": name, "design": design, "broke": f"{type(e).__name__}: {e}"[:400]}


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("rows")
    p.add_argument("--design", nargs="?", const=True, default=False, choices=(True, "kept"))
    p.add_argument("--only", default="")
    p.add_argument("--lanes", type=int, default=3)
    p.add_argument("--runs", type=int, default=1)
    a = p.parse_args()
    names = [n for n in CASES if not a.only or any(n.startswith(o) for o in a.only.split(","))] * a.runs
    with concurrent.futures.ThreadPoolExecutor(a.lanes) as pool, open(a.rows, "a") as f:
        for row in pool.map(lambda n: one(n, a.design), names):
            f.write(json.dumps(row) + "\n")
            f.flush()
            print(json.dumps(row))
