# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.459.A's trials: simulator, cloud container, uncounted. About a minute each, six stacks side by side: that takes about two of the
four cores, and every row says how old the oldest IMU frame was.

    python evaluations/tilt-alert-camera-step-3459/measure.py refused ROWS.jsonl     2a: a move straight after a long camera step
    python evaluations/tilt-alert-camera-step-3459/measure.py blips ROWS.jsonl       2a: the same, with an IMU that misses frames
    python evaluations/tilt-alert-camera-step-3459/measure.py stops ROWS.jsonl       2b: how long after a real stop it is told
    python evaluations/tilt-alert-camera-step-3459/measure.py steps ROWS.jsonl       2c: false spells by camera step length
    python evaluations/tilt-alert-camera-step-3459/measure.py others ROWS.jsonl      2c: what else keeps the guard from reading
    python evaluations/tilt-alert-camera-step-3459/measure.py plain ROWS.jsonl      2b and 2c on the plain simulator
    python evaluations/tilt-alert-camera-step-3459/measure.py health ROWS.jsonl     how long GET /health takes today (--lanes 1)
    python evaluations/tilt-alert-camera-step-3459/measure.py table ROWS.jsonl       the tables of a file again

The `-design1` rows come from
`served.py` as it was at 3617304a0, which had a trial of design 1. `--busy N` runs N busy processes beside it. Times are seconds from the event the column names.
"""
import argparse
import collections
import concurrent.futures
import json
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import stack  # noqa: E402

now = time.monotonic
SLOW = 135.0                    # degrees a second: a look from one side to the other takes 1.33 s
LONG = 1.33
SIDES = ("LOOK_LEFT", "LOOK_RIGHT")


class Rig:
    def __init__(self, drive="direct", dps=SLOW, driver="twin-dpad", **env):
        # 3.459.A's trials were of the guard before the fix: so are they still
        self.s, self.turn = stack.Stack(drive, dps, **{"GUARD": "old", **env}), 0
        self.c, self.c2, self.way = self.s.http(driver), self.s.http(driver), 1
        self.look()

    def look(self):
        self.turn += 1
        return self.c.post("/action", json={"action": SIDES[self.turn % 2]}).json()

    def imu(self, how, **k):
        self.c2.put("/__imu", json={"how": how, **k})

    def forget(self):
        self.c2.put("/__watch", json={})

    def seen(self):
        return self.c2.get("/__watch").json()

    def straight(self, kind, c=None):
        """One straight move, the other way from the last."""
        self.way, c = -self.way, c or self.c2
        if kind == "verb":
            return c.post("/action", json={"action": "FORWARD" if self.way > 0 else "REVERSE", "speed": 30, "duration": 0.5}).json()
        w = self.way * 0.1 / self.s.r
        got = c.post("/wheels", json={"left_rad_s": w, "right_rad_s": w}).json()
        for _ in range(3):                       # held for 0.3 s, as a finger down
            time.sleep(0.1)
            again = c.post("/wheels", json={"left_rad_s": w, "right_rad_s": w}).json()
            if "tilt" in json.dumps(again):
                got = again
        c.post("/wheels", json={"left_rad_s": 0, "right_rad_s": 0})
        return got


def said(got):
    why = " ".join(str(x) for x in (got.get("reason"), got.get("detail"), got.get("clamped"), (got.get("result") or {}).get("reason")) if x)
    return {"executed": got.get("executed"), "tilt": "tilt" in why, "why": why[:140]}


def agrees(x):
    """[times the veto said tilt_unusable, of them with `status()` saying so too, of the rest with a frame in between]."""
    q = [t for t in x["tilt"] if t[2] is not None]
    return [len(q), sum(t[2] for t in q), sum(not t[2] and t[3] > 0 for t in q)]


def behind_look(r, kind, blip=None):
    """A move sent 0.3 s before the camera step ends, so that it waits for the lock and runs as it is let go."""
    r.forget()
    if blip:                                     # the IMU misses frames from 0.3 s before the end
        r.imu("imu", at="look", after_s=LONG - 0.3, for_s=blip)
    t = threading.Thread(target=r.look)
    t.start()
    time.sleep(LONG - 0.3)
    got = r.straight(kind)
    t.join()
    x = r.seen()
    step = x["look"][-1]
    return {**said(got), "tilt": bool(x["tilt"]), "agrees": agrees(x), "step_s": round(step[1] - step[0], 3), "oldest_frame_s": round(x["age"], 3)}


REFUSED = [("person", "direct", "twin-dpad", "verb"), ("person", "direct", "twin-dpad", "wheels"), ("brain", "direct", "brain", "verb"),
           ("brain", "direct", "brain", "wheels"), ("person", "ros", "twin-dpad", "verb"), ("person", "fallback", "twin-dpad", "verb")]


def refused(case, n=20):
    who, drive, driver, kind = case
    r, out = Rig(drive, driver=driver), []
    try:
        for i in range(n):
            out.append({"kind": "refused", "case": f"{who}, {kind}, {drive}", **behind_look(r, kind)})
            time.sleep(0.15)
    finally:
        r.s.close()
    return out


def blips(case, n=8):
    kind, gaps = case
    r, out = Rig(), []
    try:
        for gap in gaps:
            for i in range(n):
                out.append({"kind": "blips", "case": f"{kind}, after a camera step", "blip_s": gap, **behind_look(r, kind, gap)})
                time.sleep(0.7)
                r.imu("imu", for_s=gap)          # the same, standing with no camera step
                time.sleep(0.3)
                r.forget()
                got = said(r.straight(kind))
                out.append({"kind": "blips", "case": f"{kind}, standing", "blip_s": gap, **got, "tilt": bool((x := r.seen())["tilt"]), "agrees": agrees(x)})
                time.sleep(0.7)
    finally:
        r.s.close()
    return out


# case: (what the robot does, when the stop comes, seconds after that)
STOPS = {"idle": ("idle", "now", 0), "turning": ("turn", "now", 0), "driving straight": ("straight", "now", 0),
         "0.1 s before a camera step": ("look", "before", 0.1), "0.02 s before it": ("look", "before", 0.02),
         "0.1 s into it": ("look", "look", 0.1), "0.4 s into it": ("look", "look", 0.4), "0.9 s into it": ("look", "look", 0.9),
         "0.05 s before its end": ("look", "look", LONG - 0.05), "at its end": ("look", "lock", 0.0), "0.05 s after its end": ("look", "lock", 0.05)}
BOARD = ("idle", "0.02 s before it", "0.4 s into it", "at its end")
STOP_CASES = [("imu", c) for c in STOPS] + [("board", c) for c in BOARD]


def stops(lane, n=6):
    r, out = Rig(), []
    try:
        for how, name in lane:
            what, at, after = STOPS[name]
            for i in range(n):
                r.imu("ok")
                time.sleep(0.5)
                r.forget()
                end = now() + 1.4
                if what in ("turn", "straight"):
                    r.way = -r.way
                    w = r.way * (0.1 if what == "straight" else 0.06) / r.s.r
                    left = w if what == "straight" else -w
                    while now() < end:
                        if at and now() > end - 1.0:
                            r.imu(how)
                            at = None
                        r.c.post("/wheels", json={"left_rad_s": left, "right_rad_s": w})
                        time.sleep(0.08)
                    r.c.post("/wheels", json={"left_rad_s": 0, "right_rad_s": 0})
                    at = "now"
                elif what == "idle":
                    time.sleep(0.2)
                    r.imu(how)
                    time.sleep(0.9)
                else:
                    if at == "before":
                        r.imu(how)
                        time.sleep(after)
                    else:
                        r.imu(how, at=at, after_s=after)
                    r.look()
                    time.sleep(0.9)
                x = r.seen()
                last, st = x["last"][0], x["status"]
                # [from, for good] of the last spell that says so: `told` today's words, `now` with the body asked
                said_at = [next((a[0] for a, b in zip(st[::-1], st[::-1][1:] + [None]) if b is None or not b[k]), None) if st[-1][k] else None
                           for k in (1, 3)]
                out.append({"kind": "stops", "how": how, "case": name, "today_s": said_at[0] and round(said_at[0] - last, 3),
                            "asked_s": said_at[1] and round(said_at[1] - last, 3),
                            "alerts": sum(1 for a, b in zip([[0, 0]] + st, st) if b[1] and not a[1]), "read_ms": round(x["read_ms"], 2), "false_first": any(a[1] and a[2] for a in st), "oldest_frame_s": round(x["age"], 3)})
    finally:
        r.s.close()
    return out


def spells(st, end):
    """(spells that say unusable while the body has an attitude, their seconds)."""
    out = [b[0] - a[0] for a, b in zip(st, st[1:] + [[end]]) if a[1] and a[2]]
    return out


def steps(case, n=8):
    dps, degrees = case
    r, out = Rig(dps=dps), []
    try:
        for deg in degrees:
            sign = -1 if r.turn % 2 else 1       # it looks to one side now
            for i in range(n):
                time.sleep(0.25)
                r.forget()
                r.c.post("/action", json={"action": "LOOK_STEP", "angle": sign * deg})
                sign = -sign
                time.sleep(0.15)
                x = r.seen()
                a, b = x["look"][-1]
                got = spells(x["status"], x["now"])
                out.append({"kind": "steps", "degrees": deg, "dps": dps, "step_s": round(b - a, 3), "false_spells": len(got),
                            "false_s": round(sum(got), 3), "gap_s": round(max([g[1] - g[0] for g in x["gap"]] or [0]), 3),
                            "oldest_frame_s": round(x["age"], 3)})
    finally:
        r.s.close()
    return out


A = "/action"
OTHERS = {"FORWARD, 2 s": [(A, {"action": "FORWARD", "speed": 30, "duration": 2.0}), (A, {"action": "REVERSE", "speed": 30, "duration": 2.0})],
          "LEFT 180": [(A, {"action": "LEFT", "angle": 180}), (A, {"action": "RIGHT", "angle": 180})],
          "TILT_STEP 20": [(A, {"action": "TILT_STEP", "angle": 20}), (A, {"action": "TILT_STEP", "angle": -20})],
          "TILT_STEP 2": [(A, {"action": "TILT_STEP", "angle": 2}), (A, {"action": "TILT_STEP", "angle": -2})],
          "LOOK_CENTER, there already": [(A, {"action": "LOOK_CENTER"})],
          "STOP": [(A, {"action": "STOP"}), ("/stop", {})], "a light": [("/lights", {"base": 0, "head": 50}), ("/lights", {"base": 0, "head": 0})],
          "a spoken line": [("/sound", {"say": "found", "target": "the red backpack by the door"})], "nothing": []}


def others(case, n=4):
    drive, names, dps = case
    r, out = Rig(drive, dps), []
    try:
        for name in names:
            out += one_other(r, name, drive + (", a servo that does not move" if dps < 1 else ""), n)
    finally:
        r.s.close()
    return out


def one_other(r, name, where, n):
    out = []
    for i in range(n):
        time.sleep(0.4)
        r.forget()
        codes = [r.c.post(A, json={"action": SIDES[i % 2]}).status_code] if name == "a look" else []
        for path, body in OTHERS.get(name, []):
            codes.append(r.c.post(path, json=body).status_code)
        time.sleep(0.5)
        x = r.seen()
        got = spells(x["status"], x["now"])
        out.append({"kind": "others", "case": f"{name}, {where}", "codes": codes,
                    "hold_s": round(max([h[1] - h[0] for h in x["hold"]] or [0]), 3),
                    "gap_s": round(max([g[1] - g[0] for g in x["gap"]] or [0]), 3), "false_spells": len(got), "false_s": round(sum(got), 3)})
    return out


def health(what, n=300):
    """How long GET /health takes: the time a client sees, one at a time, 10 ms apart."""
    r, out, off = Rig(), [], threading.Event()

    def looks():
        while not off.is_set():
            r.look()
    t = threading.Thread(target=looks)
    try:
        if what == "looking all the time":
            t.start()
        c, ms = r.s.http("twin-dpad"), []
        for _ in range(n):
            a = now()
            c.get("/health")
            ms.append(1000 * (now() - a))
            time.sleep(0.01)
        ms.sort()
        out.append({"kind": "health", "case": what, "median_ms": round(ms[n // 2], 2), "p99_ms": round(ms[int(n * 0.99)], 2), "most_ms": round(ms[-1], 2)})
    finally:
        off.set()
        if t.ident:
            t.join()
        r.s.close()
    return out


def plain(what, n=6):
    """The plain simulator: the same questions of it, in short."""
    r, out = Rig("sim"), []
    try:
        for i in range(n if what == "stops" else 0):
            r.imu("ok")
            time.sleep(0.5)
            r.forget()
            time.sleep(0.2)
            r.imu("imu")
            time.sleep(1.3)
            x = r.seen()
            last, st = x["last"][0], x["status"]
            out.append({"kind": "stops", "how": "plain simulator", "case": "idle", "today_s": round(st[-1][0] - last, 3) if st[-1][1] else None,
                        "asked_s": round(st[-1][0] - last, 3) if st[-1][3] else None, "false_first": any(a[1] and a[2] for a in st), "oldest_frame_s": 0})
        for name in (() if what == "stops" else ("a look", "FORWARD, 2 s", "LEFT 180", "TILT_STEP 20", "nothing")):
            out += one_other(r, name, "plain simulator", n)
    finally:
        r.s.close()
    return out


def deal(cases, n):
    return [cases[i::n] for i in range(n)]


JOBS = {"refused": (refused, REFUSED), "blips": (blips, [("verb", (0.2,)), ("verb", (0.35,)), ("verb", (0.45,)), ("verb", (0.6,)), ("wheels", (0.35,)), ("wheels", (0.45,))]),
        "stops": (stops, deal(STOP_CASES, 6)),
        "steps": (steps, [(270.0, (5, 20, 45)), (270.0, (90, 180)), (270.0, (60, 75, 120)), (270.0, (135, 150)),
                          (135.0, (45, 90)), (135.0, (135, 180))]),
        "others": (others, [("direct", tuple(OTHERS)[:4], SLOW), ("direct", tuple(OTHERS)[4:], SLOW), ("ros", ("a look", "FORWARD, 2 s", "LEFT 180", "nothing"), SLOW),
                            ("direct", ("a look",), 0.01), ("fallback", ("a look", "FORWARD, 2 s"), SLOW)]),
        "plain": (plain, ["stops", "others"]), "health": (health, ["standing", "looking all the time"] * 2)}


def span(v):
    v = [x for x in v if x is not None]
    return f"{statistics.median(v):.2f} ({min(v):.2f} to {max(v):.2f})" if v else "never"


def table(rows):
    by = collections.OrderedDict()
    for r in rows:
        key = {"refused": ("case",), "blips": ("case", "blip_s"), "stops": ("how", "case"), "steps": ("dps", "degrees"), "others": ("case",), "health": ("case",)}[r["kind"]]
        by.setdefault((r["kind"], *(r[k] for k in key)), []).append(r)
    for k, g in sorted(by.items(), key=lambda x: str(x[0]) if x[0][0] != "steps" else str(("steps", x[0][1], 1000 + x[0][2]))):
        head = " | ".join(str(x) for x in k)
        if k[0] in ("refused", "blips"):
            print(f"{head} | runs {len(g)} | executed {sum(bool(r['executed']) for r in g)} | tilt {sum(r['tilt'] for r in g)} | "
                  f"{dict(collections.Counter(r['why'] for r in g if r['why']))} | step {span([r.get('step_s') for r in g])} | "
                  f"oldest frame {max(r.get('oldest_frame_s', 0) for r in g)} | veto quiet, status too, frame between "
                  f"{[sum(r['agrees'][i] for r in g) for i in range(3)]}")
        elif k[0] == "health":
            print(head, *({x: r[x] for x in ("median_ms", "p99_ms", "most_ms")} for r in g))
        elif k[0] == "stops":
            print(f"{head} | runs {len(g)} | today {span([r['today_s'] for r in g])} | body asked {span([r['asked_s'] for r in g])} | false first "
                  f"{sum(r['false_first'] for r in g)} | alerts a run {sorted({r.get('alerts') for r in g}, key=str)} | longest read {max(r.get('read_ms', 0) for r in g)} ms | oldest frame {max(r['oldest_frame_s'] for r in g)}")
        else:
            print(f"{head} | runs {len(g)} | " + " | ".join(f"{x} {span([r[x] for r in g])}" for x in ("step_s", "hold_s", "gap_s", "false_s") if x in g[0])
                  + f" | with a false spell {sum(r['false_spells'] > 0 for r in g)}"
                  + (f" | oldest frame {max(r['oldest_frame_s'] for r in g)}" if k[0] == "steps" else
                     f" | codes {sorted({c for r in g for c in r['codes']})}"))


def main():
    a = argparse.ArgumentParser()
    a.add_argument("what", choices=[*JOBS, "table"])
    a.add_argument("rows")
    a.add_argument("--busy", type=int, default=0)
    a.add_argument("--lanes", type=int, default=6)
    a = a.parse_args()
    if a.what == "table":
        return table([json.loads(x) for x in Path(a.rows).read_text().splitlines()])
    busy = [subprocess.Popen([sys.executable, "-c", "while True: pass"]) for _ in range(a.busy)]
    t0, (fn, cases) = now(), JOBS[a.what]
    try:
        with concurrent.futures.ThreadPoolExecutor(a.lanes) as pool:
            rows = [r for got in pool.map(fn, cases) for r in got]
    finally:
        for p in busy:
            p.kill()
    Path(a.rows).write_text("".join(json.dumps({**r, "busy": a.busy}) + "\n" for r in rows))
    table(rows)
    print(f"{len(rows)} rows in {now() - t0:.0f} s")


if __name__ == "__main__":
    main()
