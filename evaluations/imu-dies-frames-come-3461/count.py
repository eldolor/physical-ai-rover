# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.461.B's count: bars 1 to 4, 6 to 10, 10c and 12. (5 and 5b: `strict.py --judge`.) Simulator, fake motor board.

    python evaluations/imu-dies-frames-come-3461/count.py run 3,4 ROWS.jsonl --dev WORKTREE_OF_DEV [--lanes 4] [--few]
    python evaluations/imu-dies-frames-come-3461/count.py judge ROWS.jsonl ...

`--dev`: a worktree at the commit before the build; its robot server runs under the same harness. `--few`: a trial, one run a case.
Every run is a stack of its own (`measure.py`), and its seed sets the moments, the same on both sides. Rows are appended. A run that
broke is a row that says so, and `judge` fails a bar that has one. In bar 3 a false trip before the answer is due, and in bar 8 one before the IMU is back, makes the run a row of its own
(`false_trip`), and the next seed takes its place, at most twice. Bars 4 and 2 keep what the estimator and the guard got, for bar 6.

Each row has the machine beside it: `lanes` (stacks at once), `load` (the 1-minute load at its start and end) and `late_s` (the longest that
a thread which sleeps 10 ms at a time was woken too late during the run). In a bar that is a time (`TIMED`) a run with `late_s` over `STARVED_S`
is `void`: its row stays and the same run is done again, at most twice. Nothing of the run's result is looked at for that. A RUN file that
has rows already is gone on with: what is in it is not done again."""
import argparse
import collections
import concurrent.futures
import fcntl
import json
import logging
import os
import random
import subprocess
import sys
import threading
import time
import types
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1])]
import measure as m  # noqa: E402
from robot import tilt_guard as built  # noqa: E402
from robot.attitude import DEAD_RULES  # noqa: E402
from tests import tilt_guard_reference as today  # noqa: E402

now, BEFORE = time.monotonic, "875f01a63"        # dev before the build
DEATHS = ("zeros", "hold", "hold-5", "hold+5", "turn", "accel0", "gyro")
ACCEL, GYRO, NONE = DEAD_RULES
RIGHT = {"zeros": DEAD_RULES, "accel0": (ACCEL, NONE), "gyro": (GYRO,), **{d: (ACCEL, GYRO) for d in ("hold", "hold-5", "hold+5", "turn")}}
AXLE_M = 0.0855
m.DEATHS["missing"] = {"how": "missing"}


def tilt(s, c=None):
    """(the time, what `/health` tells of the tilt and of the board)."""
    h = (c or s.person).get("/health").raise_for_status().json()
    return now(), h["tilt"], h["motor_board"]


def is_dead(why):
    return why.startswith("tilt_unusable: the IMU is dead (")


# ---- bar 6: the same frames and calls into the code before and the code after
def dev_estimator():
    mod = types.ModuleType("attitude_before")
    exec(subprocess.run(["git", "show", f"{BEFORE}:robot/attitude.py"], cwd=m.REPO, capture_output=True, text=True, check=True).stdout, mod.__dict__)  # noqa: S102
    return mod.AttitudeEstimator()


class Played:
    def __init__(self, before):
        self.row, self.before = None, before

    def clock(self):
        return self.row["t"]

    def get_attitude(self):
        att = self.row.get("att", {"usable": False})
        return {k: v for k, v in att.items() if k != "dead"} if self.before else dict(att)

    def get_wheel_state(self):
        return self.row.get("wheels", {"usable": False})


def same(s):
    """One recording: how much was compared, and how much differs."""
    got = s.person.get("/__calls").json()
    est, out = dev_estimator(), collections.Counter()
    died = next((r["t"] for r in got["calls"] if r.get("att", {}).get("dead")), None)
    # every frame that arrived is a sample that the estimator got, in the same order (the last sample may still wait for its frame)
    out["withheld"] = max(0, len(got["arrived"]) - len(got["samples"])) + sum(a != s[1:7] for a, s in zip(got["arrived"], got["samples"]))
    for t, *six, speed, pitch, roll, pitch_rate, roll_rate in got["samples"]:
        est.update(dict(zip(("ax", "ay", "az", "gx", "gy", "gz"), six)), t, speed)
        out["frames"] += 1
        out["after_death"] += died is not None and t > died
        out["angles_differ"] += (est.pitch, est.roll, est.pitch_rate, est.roll_rate) != (pitch, roll, pitch_rate, roll_rate)
    bodies = Played(True), Played(False)
    guards = today.TiltGuard(bodies[0], clock=bodies[0].clock), built.TiltGuard(bodies[1], clock=bodies[1].clock)
    for row in got["calls"]:
        if row.get("att", {}).get("dead"):
            out["died"] = 1
            break
        for b in bodies:
            b.row = row
        a, z = (getattr(g, row["call"])(*row["args"]) for g in guards)
        out["calls"] += 1
        out["limits"] += row["call"] == "limit"
        out["answers_differ"] += a != z
    out["trips"] = guards[0].trips
    return dict(out)


# ---- the runs. Each takes a stack's side (a worktree, or None for this one), its case and a seed's random numbers.
def bar1(repo, case, rng, few):
    s = m.Stack(NOISE_SEED=rng.noise, repo=repo, **({} if case == "noise" else {"SIM_IMU_NOISE": "0"}))
    try:
        out, t0, minutes = collections.Counter(), now(), 1 if few else 20
        for i in range(minutes):
            end = t0 + 60 * (i + 1) * (0.2 if few else 1)
            while now() < end - (2 if few else 0):       # the move comes on top: a run is never under its minutes
                t, g, mb = tilt(s)
                out["polls"] += 1
                out["alerts"] += bool(g["unusable"] or g["dead"])
                time.sleep(0.2)
            x0, says = s.look()["x_m"], []
            for _ in range(5):
                says.append(m.why(s.wheels(0.10 if i % 2 == 0 else -0.10)))
                time.sleep(0.08)
            s.wheels(0.0)
            time.sleep(0.5)
            moved = abs(s.look()["x_m"] - x0)
            out["refused"] += any("tilt_unusable" in w for w in says)
            out["moves"] += 1
            out["went"] += moved > 0.02 and not any(says)
        t, g, mb = tilt(s)
        return {"minutes": (now() - t0) / 60, "deaths": mb["imu_deaths"], "trips": g["trips"], **out}
    finally:
        s.close()


def bar2(repo, case, rng, few):
    s = m.Stack(NOISE_SEED=rng.noise, repo=repo, SERVO_DPS="270", LATE="0.1" if case == "late" else "0", SEED=str(rng.random()), RECORD="1")
    out, far, t0 = collections.Counter(), 0.0, now()

    def heed(got):
        w = m.why(got)
        out["refused"] += "tilt_unusable" in w
        if "tilt" in w:
            out["tilt_says"] += 1
            end = now() + 9
            while now() < end and tilt(s)[1]["state"] == "backing":
                time.sleep(0.1)
            s.person.post("/safety/tilt/clear")
    try:
        while out["rounds"] < (5 if few else 40):   # by rounds, not by time: a slow minute of the machine must not make one side's way shorter
            for v in (0.1, 0.2, 0.3, 0.4, 0.5):
                for way in (1, -1):
                    x0, end = s.look()["x_m"], now() + min(3.0, 1.2 / v)
                    while now() < end:
                        heed(s.wheels(way * v))
                        t, g, mb = tilt(s)
                        out["polls"] += 1
                        out["alerts"] += bool(g["unusable"] or g.get("dead"))
                        time.sleep(0.06)
                    s.wheels(0.0)
                    time.sleep(0.5)
                    far += abs(s.look()["x_m"] - x0)
                    out["legs"] += 1
                for act in ({"action": "LEFT", "angle": 45}, {"action": "RIGHT", "angle": 45}, {"action": rng.choice(("LOOK_LEFT", "LOOK_RIGHT"))}):
                    heed(s.person.post("/action", json=act).json())
                out["rounds"] += 1
        s.person.post("/action", json={"action": "LOOK_CENTER"})
        t, g, mb = tilt(s)
        return {"minutes": (now() - t0) / 60, "deaths": mb.get("imu_deaths", 0), "trips": g["trips"], "far_m": round(far, 3), **out, **({} if repo else {"same": same(s)})}
    finally:
        s.close()


def bar3(repo, case, rng, few):
    """And bar 10: the same runs."""
    death, moving = case.split()[0], case.endswith("moving")
    s = m.Stack(NOISE_SEED=rng.noise, repo=repo)
    try:
        end = now() + rng.uniform(1.0, 2.0)
        early = 0
        while now() < end:
            if moving:
                early += is_dead(m.why(s.wheels(0.10)))
            time.sleep(0.05)
        early += bool(tilt(s)[1]["dead"])
        died, refused, told, rule, tripped, says, x0 = s.imu(death), None, None, None, None, "", s.look()["x_m"]
        while now() - died < 1.5 and not ((refused or tripped) and told):
            if moving or now() - died > 0.25:    # standing: the finger comes down when the death is not yet told
                says = m.why(s.wheels(0.10))
                refused = refused or (now() if is_dead(says) else None)
            t, g, _ = tilt(s)
            tripped = tripped or (t if g["trips"] and not refused else None)
            if g["unusable"] and not told:
                told, rule = t, g["dead"]
            time.sleep(0.02)
        g = tilt(s)[1]
        heard = {"told_s": told and round(told - died, 3), "rule": rule, "right_rule": rule in RIGHT[death], "says": says, "dead_before": early, "last_new_s": s.last_new_s}
        if tripped and tripped - died <= 0.60:   # before the answer was due. A later one is a missed answer, and the run counts
            return {"false_trip": g["last_trip"], "tripped_s": round(tripped - died, 3), **heard}
        x1 = s.look()["x_m"]
        was = s.body.get("/__truth").json()["heading_deg"]
        turn = s.person.post("/action", json={"action": "LEFT", "duration": 0.3}).json()
        by = abs((s.body.get("/__truth").json()["heading_deg"] - was + 180) % 360 - 180)
        g = tilt(s)[1]
        return {"refused_s": refused and round(refused - died, 3), **heard,
                "turned": turn.get("executed") is True and by > 3, "turned_deg": round(by, 1), "turn_says": m.why(turn), "trips": g["trips"], "gone_m": round(abs(x1 - x0), 3)}
    finally:
        s.close()


def bar4(repo, case, rng, few):
    death, where = case.split()
    s = m.Stack(NOISE_SEED=rng.noise, edge=0.90, repo=repo, RECORD="1")
    at = None if death == "ok" else rng.uniform(0.1, 0.6) if where == "far" else rng.uniform(0.0, 0.06)
    try:
        t0, died, says, r, still, over = now(), None, [], s.look(), None, False
        closest = r["to_edge_m"] - AXLE_M
        while now() - t0 < 25:
            left = r["to_edge_m"] - AXLE_M       # the front axle's way to the drop
            if at is not None and died is None and left <= at:
                died = s.imu(death)
                died_left = left
            w = m.why(s.wheels(0.10))
            if w and (not says or says[-1].split("(")[0] != w.split("(")[0]):
                says.append(w)
            r, last = s.look(), r
            closest = min(closest, r["to_edge_m"] - AXLE_M)
            over = r["com_over"] or r["fallen"] or r["wheels_down"] == 0
            if over:
                break
            still = (still or now()) if says and abs(r["x_m"] - last["x_m"]) < 0.0005 and r["state"] != "backing" else None
            if still and now() - still > 2.0:
                break
            time.sleep(0.03)
        return {"at_m": at and round(at, 3), "died_m": died and round(died_left, 3), "over": over, "ended": bool(over or still), "trips": r["trips"], "left_m": round(r["to_edge_m"] - AXLE_M, 3), "closest_m": round(closest, 3),
                "true_pitch": r["true_pitch"], "says": says, "seconds": round(now() - t0, 1), **({} if repo else {"same": same(s)})}
    finally:
        s.close()


def bar7(repo, case, rng, few):
    s = m.Stack(NOISE_SEED=rng.noise, repo=repo)
    try:
        x0, says = s.look()["x_m"], []
        for _ in range(5):
            says.append(m.why(s.wheels(0.10)))
            time.sleep(0.08)
        s.wheels(0.0)
        time.sleep(rng.uniform(1.0, 1.5))
        went = abs(s.look()["x_m"] - x0) > 0.02 and not any(says)
        died, told = s.imu("missing"), None
        while now() - died < 3 and not told:
            t, g, _ = tilt(s)
            told = t if g["unusable"] else None
            time.sleep(0.01)
        return {"went": went, "told_s": told and round(told - died, 3)}
    finally:
        s.close()


def bar8(repo, case, rng, few):
    death, *more = case.split()
    s = m.Stack(NOISE_SEED=rng.noise, repo=repo)
    try:
        if more == ["blink"]:
            died = s.body.put("/__imu", json={**m.DEATHS[death], "blink": 1.0}).json()["died"]
            time.sleep(0.6)
            says = []
            while now() - died < 12:
                says.append(m.why(s.wheels(0.05)))
                time.sleep(0.04)
            lived, held, run, got = 0, 0, {}, [f[1:] for f in s.person.get("/__att").json()["frames"]]      # the last 3 s as they arrived
            for a, b in zip(got, got[1:]):
                lived += a[:3] != b[:3] and a[3:] != b[3:]
                for half in (slice(0, 3), slice(3, 6)):
                    run[half.start] = run.get(half.start, 0) + 1 if a[half] == b[half] else 0
                    held = max(held, run[half.start])
            return {"asked": len(says), "free": sum(not is_dead(w) for w in says), "trips": s.look()["trips"], "lived_frames": lived, "held_frames": held}
        died = s.imu(death)
        if more == ["tipped"]:
            s.body.put("/__tip", json={"deg": 6})
        time.sleep(rng.uniform(2.0, 4.0))
        if s.look()["trips"]:                    # before the IMU was back
            return {"false_trip": tilt(s)[1]["last_trip"]}
        s.imu("ok")
        free, r = None, None
        while now() - died < 9 and not free:
            r = s.look()                         # before the move is asked, so that a yes has the angle of the moment before it
            t, g, _ = tilt(s)
            if more:                             # a tipped one is asked nothing until it is free
                free = t if g["dead"] is None and not g["unusable"] else None
                time.sleep(0.03)
                continue
            w = m.why(s.wheels(0.02))
            if r["trips"] or w.startswith("tilt") and not w.startswith("tilt_unusable"):
                return {"free_s": None, "error_deg": False, "true_pitch": r["true_pitch"], "tripped_when_back": tilt(s)[1]["last_trip"]}      # wrong, also while the guard still calls it dead: the run counts
            free = None if w else now()
            time.sleep(0.03)
        again = []
        while free and not more and now() - free < 0.5:          # a yes that stays yes
            again.append(m.why(s.wheels(0.02)))
            time.sleep(0.03)
        s.wheels(0.0)
        back = s.body.get("/__truth").json()["back"]
        out = {"free_s": free and round(free - back, 3), "error_deg": r["pitch"] is not None and round(r["pitch"] - r["true_pitch"], 3), "true_pitch": r["true_pitch"], "refused_again": sum(map(bool, again))}
        if more:
            early, first = s.look()["trips"], m.why(s.wheels(0.10))
            trips = s.look()["trips"]
            out.update(first=first, trips_before=early, tripped=not early and trips == 1 and first.startswith("tilt: backing away"), trips=trips)
        return out
    finally:
        s.close()


def bar9(repo, case, rng, few):
    s = m.Stack(NOISE_SEED=rng.noise, repo=repo, start=case)
    try:
        time.sleep(rng.uniform(1.0, 2.0))
        x0, says = s.look()["x_m"], []
        for _ in range(6):
            says.append(m.why(s.wheels(0.10)))
            time.sleep(0.08)
        s.wheels(0.0)
        time.sleep(1.5)
        x1 = s.look()["x_m"]
        verb = s.brain.post("/action", json={"action": "FORWARD", "speed": 30, "duration": 0.4}).json()
        x2, (t, g, mb) = s.look()["x_m"], tilt(s)
        return {"state": g["state"], "dead": g["dead"], "unusable": g["unusable"], "deaths": mb["imu_deaths"], "refusals": sum(map(bool, says)) + (not verb.get("executed")),
                "went": x1 - x0 > 0.02 and x2 - x1 > 0.02}
    finally:
        s.close()


def bar10c(repo, case, rng, few):
    """A look from side to side takes 1.33 s. The death comes 0.3 s before it at the earliest, and 0.03 s before its end at the latest."""
    s = m.Stack(NOISE_SEED=rng.noise, repo=repo, SERVO_DPS="135")
    try:
        s.person.post("/action", json={"action": "LOOK_LEFT"})
        time.sleep(1.0)
        other, step = s.http(str(s.person.base_url), "twin-dpad"), {}

        def look():
            time.sleep(max(0.0, t0 - now()))
            step["from"] = now()
            step["got"] = other.post("/action", json={"action": "LOOK_RIGHT"}).json().get("executed")
            step["until"] = now()
        t0, died, told, rule, alerts, polls = now() + 0.5, None, None, None, 0, 0
        at = t0 + rng.uniform(-0.3, 1.3)
        th = threading.Thread(target=look)
        th.start()
        while now() < t0 + 3.2:
            if case != "ok" and died is None and now() >= at:
                died = s.imu(case)
            t, g, _ = tilt(s)
            polls += 1
            alerts += bool(g["unusable"] or g["dead"]) and died is None
            if died and g["unusable"] and not told:
                told, rule = t, g["dead"]
            time.sleep(0.01)
        th.join()
        return {"step_s": round(step["until"] - step["from"], 2), "looked": step["got"], "died_into_s": died and round(died - step["from"], 2), "told_s": told and round(told - died, 3), "rule": rule, "last_new_s": died and s.last_new_s,
                "right_rule": case != "ok" and rule in RIGHT[case], "alerts": alerts, "polls": polls}
    finally:
        s.close()


def bar12(repo, case, rng, few):
    death, v = case.split()
    s = m.Stack(NOISE_SEED=rng.noise, repo=repo)
    try:
        die, t0, died, refused, dead, trip, x = rng.uniform(0.3, 1.3), now(), None, None, None, None, []
        while now() - t0 < die + 3.4:
            if died is None and now() - t0 >= die:
                died = s.imu(death)
            w = m.why(s.wheels(float(v)))
            if died and w.startswith("tilt"):
                t = now() - died
                refused, dead = refused or [t, w], dead or (t if is_dead(w) else None)
            r = s.look()
            trip = trip or r["trips"] and [died and round(now() - died, 2), round(r["true_pitch"], 2)]
            x.append(r["x_m"])
            time.sleep(0.03)
        return {"died_at_s": round(die, 2), "refused_s": refused and round(refused[0], 3), "says": refused and refused[1], "dead_s": dead and round(dead, 3), "last_new_s": s.last_new_s, "false_trip": bool(trip), "trip": trip, "backed_m": round(max(x) - x[-1], 3)}
    finally:
        s.close()


BOTH = ("built", "dev")
CASES = {                                        # bar: (the run, {case: runs}, the sides)
    "1": (bar1, {"noise": 3, "still": 3}, ("built",)),
    "2": (bar2, {"plain": 3, "late": 3}, BOTH),
    "3": (bar3, {f"{d} {how}": 10 for d in DEATHS for how in ("standing", "moving")}, ("built",)),
    "4": (bar4, {**{f"{d} {w}": 10 for d in DEATHS for w in ("far", "near")}, "ok -": 20}, BOTH),
    "7": (bar7, {"missing": 20}, BOTH),
    "8": (bar8, {**{d: 20 for d in DEATHS}, "hold tipped": 20, "hold blink": 7, "zeros blink": 7, "gyro blink": 6}, ("built",)),
    "9": (bar9, {"zeros": 20, "missing": 20}, ("built",)),
    "10c": (bar10c, {**{d: 3 for d in DEATHS[:6]}, "gyro": 2, "ok": 20}, ("built",)),
    "12": (bar12, {f"{d} {v}": 100 for d in ("hold", "gyro") for v in (0.3, 0.5)}, BOTH),
}


AT = {"built": None, "dev": BEFORE}


def stamp():
    """The commit of what a run depends on, so that a commit of rows or docs is not another build, and whether the tree differs from it."""
    code = ["--", "robot", "sim", "world", "config", "bodies", "brain", "control", "tests/tilt_guard_reference.py", f"{HERE.relative_to(m.REPO)}/*.py"]

    def git(*a):
        return subprocess.run(["git", *a, *code], cwd=m.REPO, capture_output=True, text=True, check=True).stdout.strip()
    return git("log", "-1", "--format=%h") + "-dirty" * bool(git("status", "--porcelain"))


TIMED, STARVED_S = ("3", "7", "8", "10c", "12"), 0.05      # s: one frame of the board


class Watch:
    """How late the machine wakes a thread that asks for 10 ms."""
    def __enter__(self):
        self.late, self.over, self.load = 0.0, threading.Event(), [round(os.getloadavg()[0], 2)]
        self.thread = threading.Thread(target=self.look, daemon=True)
        self.thread.start()
        return self

    def look(self):
        while not self.over.is_set():
            t = now()
            time.sleep(0.01)
            self.late = max(self.late, now() - t - 0.01)

    def __exit__(self, *_):
        self.over.set()
        self.thread.join()
        self.load.append(round(os.getloadavg()[0], 2))


def one(job, dev, few, lanes=1):
    with Watch() as w:
        row = tried(job, dev, few)
    row.update(lanes=lanes, load=w.load, late_s=round(w.late, 3))
    return {**row, "void": True} if job[0] in TIMED and row["late_s"] > STARVED_S else row


def tried(job, dev, few):
    bar, case, side, i = job
    row = {"bar": bar, "case": case, "side": side, "seed": i, "noise_seed": f"noise {bar} {case} {i}", "at": AT[side]}
    try:
        if side == "dev" and not dev:
            return {**row, "broke": "no --dev"}
        rng = random.Random(f"{bar} {case} {i}")
        rng.noise = row["noise_seed"]
        row.update(CASES[bar][0](dev if side == "dev" else None, case, rng, few))
        return row if stamp() == AT["built"] else {**{k: row[k] for k in ("bar", "case", "side", "seed", "noise_seed", "at")}, "broke": "the code changed while it ran"}
    except Exception as e:  # noqa: BLE001 -- a run that broke is a row that says so
        return {**row, "broke": f"{type(e).__name__}: {e}"[:400]}


def following(job, rows):
    """What is still to do of a run whose rows so far are `rows`: itself, itself again after a void one, the seed that takes a false trip's
    place, or None. Only the rows say so, so a count that was killed goes on where it was."""
    bar, case, side, i = job
    trips = void = 0
    for r in rows:
        if r.get("void"):                        # first, before anything of its result
            void += 1
            if void > 2:
                return None
        elif bar in ("3", "8") and r.get("false_trip") and trips < 2:
            trips, void = trips + 1, 0
        else:
            return None
    return bar, case, side, i + 1000 * trips


def read(path):
    """The rows of a count so far. A last line that a kill cut short is no row: it goes to PATH.cut, and its run is done again."""
    if not os.path.exists(path):
        return []
    whole, _, cut = open(path).read().rpartition("\n")
    if cut:
        try:
            json.loads(cut)
            whole = f"{whole}\n{cut}" if whole else cut            # all there but its end of line: a row
        except ValueError:
            print(f"a row cut short, kept in {path}.cut: {cut[:120]}", flush=True)
            with open(f"{path}.cut", "a") as f:
                f.write(cut + "\n")
        with open(f"{path}.new", "w") as f:
            f.write(whole + "\n" * bool(whole))
            f.flush()
            os.fsync(f.fileno())
        os.replace(f"{path}.new", path)          # in one step: a kill here loses nothing
    return [json.loads(x) for x in whole.splitlines()]


def run(bars, path, dev, lanes, few):
    alone = os.open(HERE, os.O_RDONLY)           # held until this process ends
    try:
        fcntl.flock(alone, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        sys.exit("another count is running")
    left = subprocess.run(["pgrep", "-f", f"app-dir .*{HERE.name}"], capture_output=True, text=True).stdout.split()
    if left:
        sys.exit(f"stacks of a count that was killed still run, and would slow this one: stop them first, pids {' '.join(left)}")
    before, lock, stop = collections.defaultdict(list), threading.Lock(), threading.Event()
    for r in read(path):
        before[r["bar"], r["case"], r["side"], r["seed"] % 1000].append(r)
        if bool(r.get("few")) != few:
            sys.exit(f"{path} has rows of a trial (--few), or is one: they do not mix")
    others = {r["at"] for rows in before.values() for r in rows} - set(AT.values())
    if others:
        sys.exit(f"{path} has rows of another build: {others}")

    def chain(job):
        """A run to its end, each row written as it is made."""
        rows = before[job]
        while not stop.is_set() and (nxt := following(job, rows)):
            row = one(nxt, dev, few, lanes)
            if few:
                row["few"] = True
            if "broke" in row:
                time.sleep(2)                    # a kill that reached its stack first reaches this process now: no run broke then
                if stop.is_set():
                    return
            with lock:
                f.write(json.dumps(row) + "\n")
                f.flush()
                if few or "broke" in row:
                    print(json.dumps(row), flush=True)
            rows.append(row)
    jobs = [(b, c, side, i) for b in bars for c, n in CASES[b][1].items() for i in range(1 if few else n) for side in CASES[b][2]]
    jobs = [j for j in jobs if following(j, before[j])]
    random.Random(3461).shuffle(jobs)            # so that a slow minute of the machine does not fall on one case
    t0 = now()
    with open(path, "a") as f, concurrent.futures.ThreadPoolExecutor(lanes) as pool:
        try:
            for k, got in enumerate(concurrent.futures.as_completed([pool.submit(chain, j) for j in jobs]), 1):
                got.result()
                if k % 20 == 0:
                    print(f"{k} of {len(jobs)}, {(now() - t0) / 60:.0f} min", flush=True)
        except BaseException:
            stop.set()                           # the runs under way end and are written, and no other begins
            pool.shutdown(cancel_futures=True)
            raise
    print(f"{len(jobs)} runs, {(now() - t0) / 60:.1f} min", flush=True)


# ---- the bars, as the section has them
def judge(rows):
    void = collections.Counter(f"{r['bar']} {r['case']} {r['side']}" for r in rows if r.get("void"))
    print(json.dumps({"void, the machine was late": sum(void.values()), "of them broke": sum("broke" in r for r in rows if r.get("void")), "by case": void, "of rows": len(rows), "lanes": {b: sorted({r.get("lanes") or 0 for r in rows if r["bar"] == b}) for b in CASES},
                      "load": max((x for r in rows for x in r.get("load", [])), default=None), "late_s, not void": max((r.get("late_s", 0) for r in rows if not r.get("void")), default=None)}))
    rows = [r for r in rows if not r.get("void")]
    by = collections.defaultdict(list)
    for r in rows:
        by[r["bar"], r["side"]].append(r)
    broke = collections.Counter(r["bar"] for r in rows if "broke" in r)
    ok = {k: [r for r in v if "broke" not in r] for k, v in by.items()}
    told = []

    def say(bar, met, **what):
        runs = [(r["case"], r["side"]) for r in rows if r["bar"] == bar and "broke" not in r and not (bar in "38" and r.get("false_trip"))]
        short = {f"{c} {side}": runs.count((c, side)) for c, n in CASES[bar][1].items() for side in CASES[bar][2] if runs.count((c, side)) != n}
        told.append(bool(met) and not short and not broke[bar])
        print(json.dumps({"bar": bar, "met": told[-1], **what, **({"broke": broke[bar]} if broke[bar] else {}), **({"runs short or over": short} if short else {})}))

    def total(v, k):
        return sum(r.get(k) or 0 for r in v)

    def most(v, k):
        got = [r[k] for r in v]                  # a miss is None, and no number of the others makes up for it
        return max(got) if got and all(type(x) in (int, float) for x in got) else None
    def soonest(v, k):
        """No death is told sooner than 0.40 s after the last new sample (1 cs for the clocks). One that is was told of something else."""
        return all(r[k] is None or r[k] + r["last_new_s"] >= 0.39 for r in v)

    def left_out(v):
        """What bars 3 and 8 do not judge, by case: the false trips, and the runs that took their place (seeds from 1000 on)."""
        return {"false_trips": collections.Counter(r["case"] for r in v if r.get("false_trip")), "run_again": collections.Counter(r["case"] for r in v if r["seed"] >= 1000)}
    for bar in CASES:                            # a bar with no rows is a bar not met
        v, d = ok.get((bar, "built"), []), ok.get((bar, "dev"), [])
        if not v:
            say(bar, False)
        elif bar == "1":
            mins = {c: round(total([r for r in v if r["case"] == c], "minutes"), 1) for c in CASES["1"][1]}
            say(bar, min(mins.values()) >= 60 and not total(v, "deaths") and not total(v, "refused") and not total(v, "alerts") and total(v, "went") == total(v, "moves"), minutes=mins,
                deaths=total(v, "deaths"), refused=total(v, "refused"), alerts=total(v, "alerts"), moves=total(v, "moves"), went=total(v, "went"), trips=total(v, "trips"))
        elif bar == "2":
            far = [total(x, "far_m") for x in (v, d)]
            pace = [f / max(1e-9, total(x, "rounds")) for f, x in zip(far, (v, d))]
            say(bar, total(v, "minutes") >= 30 and not total(v, "deaths") and not total(v, "refused") and not total(v, "alerts") and far[0] >= 0.95 * far[1] and pace[0] >= 0.95 * pace[1],
                minutes=round(total(v, "minutes"), 1), deaths=total(v, "deaths"), refused=total(v, "refused"), alerts=total(v, "alerts"), far_m=round(far[0], 1), dev_far_m=round(far[1], 1),
                share=round(far[0] / max(far[1], 1e-9), 3), share_a_round=round(pace[0] / max(pace[1], 1e-9), 3), trips=[total(v, "trips"), total(d, "trips")])
        elif bar == "3":
            good = [r for r in v if not r.get("false_trip")]
            worst = {c: most([r for r in good if r["case"] == c], "refused_s") for c in CASES["3"][1]}
            say(bar, all(w is not None and w <= 0.60 for w in worst.values()) and not total(v, "dead_before") and soonest(good, "refused_s") and soonest(v, "told_s") and all(r["turned"] or r["trips"] for r in good), longest_s=max((w or 9 for w in worst.values())), by_case=worst,
                turned=sum(r["turned"] for r in good), runs=len(good), **left_out(v), farthest_m=most(good, "gone_m"))
            last = most(v, "told_s")             # every death, in the runs that tripped falsely too
            told.append(last is not None and last <= 0.60 and soonest(v, "told_s") and all(r["right_rule"] for r in v) and len(good) == 140 and not broke["3"])
            print(json.dumps({"bar": "10, what is told", "met": told[-1], "longest_s": last, "right_rule": sum(r["right_rule"] for r in v), "runs": len(v)}))
        elif bar == "4":
            def over(x, where):
                return collections.Counter(r["case"].split()[0] for r in x if r["case"].endswith(where) and r["over"])
            far, near, dev = over(v, "far"), over(v, "near"), over(d, "near")
            well, dead = [r for r in v if r["case"] == "ok -"], [r for r in v + d if r["case"] != "ok -" and r["died_m"] is not None]
            away = [r["died_m"] for r in dead if not (0.09 <= r["died_m"] <= 0.60 if r["case"].endswith("far") else -0.01 <= r["died_m"] <= 0.06)]      # one look late at most
            odd = [r["says"] for r in v if not r["over"] and not any(w.startswith("tilt") for w in r["says"]) or any(not w.startswith("tilt") for w in r["says"])]      # something else stopped it
            say(bar, not far and sum(near.values()) <= sum(dev.values()) and sum(r["trips"] > 0 and not r["over"] and r["closest_m"] <= 0.02 for r in well) == 20 and not away and not odd and all(r["ended"] for r in v)
                and all(r["died_m"] is not None for r in v + d if r["case"] != "ok -"), never_died=sum(r["died_m"] is None for r in v + d if r["case"] != "ok -"), died_out_of_range=away, stopped_by_another=odd[:3], over_far=far, over_near=near,
                dev_over_far=over(d, "far"), dev_over_near=dev, healthy_tripped=sum(r["trips"] > 0 for r in well), healthy_over=sum(r["over"] for r in well), never_ended=sum(not r["ended"] for r in v))
        elif bar == "7":
            a, b = most(v, "told_s"), most(d, "told_s")
            say(bar, a is not None and b is not None and a <= b + 0.05 and all(r["went"] for r in v), longest_s=a, dev_longest_s=b, went=sum(r["went"] for r in v))
        elif bar == "8":
            good = [r for r in v if r["case"] in DEATHS and not r.get("false_trip")]
            tipped, blink = [r for r in v if r["case"] == "hold tipped"], [r for r in v if r["case"].endswith("blink")]
            free, err = [r["free_s"] for r in good], [abs(r["error_deg"]) for r in good if r["error_deg"] is not False]
            say(bar, None not in free and min(free) >= 1.4 and max(free) <= 2.0 and len(err) == len(good) and max(err) <= 1.0 and all(r["tripped"] and r["free_s"] and abs(r["true_pitch"]) >= 5 for r in tipped)
                and not total(good, "refused_again") and not total(blink, "free") and all(r["asked"] >= 200 and r["lived_frames"] >= 5 and r["held_frames"] >= 10 for r in blink),
                free_s=[min(f or 99 for f in free), max(f or 99 for f in free)], error_deg=max(err, default=None), tipped_tripped=sum(r["tripped"] for r in tipped), tipped_true_pitch=sorted({round(r["true_pitch"]) for r in tipped}),
                blink_asked=total(blink, "asked"), blink_free=total(blink, "free"), blink_lived=min((r["lived_frames"] for r in blink), default=0), blink_held=min((r["held_frames"] for r in blink), default=0), refused_again=total(good, "refused_again"), tripped_when_back=sum("tripped_when_back" in r for r in v), **left_out(v))
        elif bar == "9":
            say(bar, all(r["state"] == "no_imu" and r["dead"] is None and not r["unusable"] and not r["deaths"] and not r["refusals"] and r["went"] for r in v), states=collections.Counter(r["state"] for r in v),
                dead=sum(r["dead"] is not None for r in v), deaths=total(v, "deaths"), refusals=total(v, "refusals"), went=sum(r["went"] for r in v))
        elif bar == "10c":
            good, well = [r for r in v if r["case"] != "ok"], [r for r in v if r["case"] == "ok"]
            last = most(good, "told_s")
            say(bar, last is not None and last <= 0.90 and soonest(good, "told_s") and all(r["right_rule"] for r in good) and not total(v, "alerts") and all(r["looked"] and r["step_s"] >= 1.25 for r in v)
                and all(-0.35 <= r["died_into_s"] <= r["step_s"] for r in good), died_into_s=[min((r["died_into_s"] for r in good), default=None), most(good, "died_into_s")], longest_s=last,
                right_rule=sum(r["right_rule"] for r in good), healthy_alerts=total(well, "alerts"), step_s=[min(r["step_s"] for r in v), most(v, "step_s")])
        elif bar == "12":
            share = [100 * sum(r["false_trip"] for r in x) / max(1, len(x)) for x in (v, d)]
            last, first = most(v, "refused_s"), [r for r in v if r["refused_s"] != r["dead_s"]]      # a trip that refused before the death was told
            say(bar, last is not None and last <= 0.60 and soonest(v, "dead_s") and share[0] <= share[1] + 10, false_trip_percent=share, by_case={f"{c} {side}": sum(r["false_trip"] for r in x if r["case"] == c) for c in CASES["12"][1]
                for side, x in zip(BOTH, (v, d))}, longest_refusal_s=last, tripped_before_told=len(first), tripped_before_death=[sum(bool(r["trip"]) and r["trip"][0] is None for r in x) for x in (v, d)], longest_told_s=most([r for r in v if r not in first], "dead_s"), farthest_back_m=most(v, "backed_m"))
    six = collections.Counter()
    for r in rows:
        six.update(r.get("same") or {})
    told.append(six["frames"] >= 10000 and six["trips"] >= 20 and six["after_death"] > 0 and not six["withheld"] and not six["angles_differ"] and not six["answers_differ"] and six["limits"] > 0)
    print(json.dumps({"bar": "6", "met": told[-1], **six}))
    at = {side: sorted({str(r.get("at")) for r in rows if r["side"] == side}) for side in BOTH}
    twice = sum(n > 1 for n in collections.Counter((r["bar"], r["case"], r["side"], r["seed"]) for r in rows).values())
    told.append(len(at["built"]) == 1 and "dirty" not in at["built"][0] and at["dev"] == [BEFORE] and not twice)
    print(json.dumps({"bar": "one build, committed, and no run twice", "met": told[-1], "at": at, "twice": twice}))
    return all(told)


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    p = argparse.ArgumentParser()
    p.add_argument("what", choices=("run", "judge"))
    p.add_argument("args", nargs="+")
    p.add_argument("--dev", type=Path)
    p.add_argument("--lanes", type=int, default=4)
    p.add_argument("--few", action="store_true")
    a = p.parse_args()
    if a.what == "run":
        at = a.dev and subprocess.run(["git", "rev-parse", "HEAD"], cwd=a.dev, capture_output=True, text=True, check=True).stdout
        if at and not at.startswith(BEFORE):
            sys.exit(f"--dev is at {at[:9]}, not at {BEFORE}")
        if at and subprocess.run(["git", "status", "--porcelain"], cwd=a.dev, capture_output=True, text=True, check=True).stdout:
            sys.exit("--dev has changes that are not committed")
        if "dirty" in stamp() and not a.few:
            sys.exit("commit first: every row names its build")
        ours = {"NOISE", "NOISE_SEED", "LATE", "SEED", "START", "SEEN", "RECORD", "SERVO_DPS", "EDGE_M"} & set(os.environ)
        if ours:
            sys.exit(f"unset {ours}: the bars set them themselves")
        AT["built"] = stamp()
        run(a.args[0].split(","), a.args[1], a.dev and a.dev.resolve(), a.lanes, a.few)
    else:
        sys.exit(not judge([json.loads(line) for path in a.args for line in open(path)]))
