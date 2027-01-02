# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.464.A's trials: simulator, fake motor board, cloud container, uncounted. Six stacks side by side, about a minute a set.

    python evaluations/wheel-loop-stops-vetting-3464/measure.py SET ROWS.jsonl [--n 4] [--lanes 6]
    python evaluations/wheel-loop-stops-vetting-3464/measure.py table ROWS.jsonl

SET: `wall`, `appears`, `drop`, `silent`, `verb`, `ros`, `fast` (0.6 m/s), `stop` (a STOP 3 s into the fault), `stoplate` (6 s), `tilt`.

One run: the robot is put down facing a wall, a drop's edge or open floor; a driver of the measurement's own starts
it through the robot server's routes; the fault begins when its nose is a random 0.60 to 0.85 m short (the same seed for each
fault, so the same places). `keep` is the page's held button: a POST /wheels every 250 ms, one at a time, and a zero once one is
refused or fails (`web-twin/app.js`, HOLD_REFRESH_MS and holdPost()). `silent` posts once. `verb` is one FORWARD. `ros` is the
wheel plugin: a post every 50 ms, each given up after 40 ms. Nothing here stops the robot but what is in the robot's own code.
"""
import argparse
import collections
import concurrent.futures
import importlib.util
import json
import os
import random
import statistics
import sys
import threading
import time
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO))
_spec = importlib.util.spec_from_file_location("stack_3459", REPO / "evaluations/tilt-alert-camera-step-3459/stack.py")
stack = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(stack)
stack.HERE = HERE
from control.health import check_robot  # noqa: E402

now = time.monotonic
CODE = stack.probe.CODE
NOSE_M, CELL = 0.1265, 0.3              # bodies/rover/body.yaml: half the length; sim/grid_world.py's cell
WALL_M, EDGE_M = 11 * CELL, 6 * CELL
ALL = [("ok", 0), ("pre", 0), ("vet", 0), ("vetall", 0), ("post", 0), ("often", 0), ("lock", 0), ("block", 0.5), ("block", 1.5), ("block", 5.0), ("dead", 0)]
SETS = {"wall": [(f, "keep", "wall", 0.3) for f in ALL], "fast": [(f, "keep", "wall", 0.6) for f in ALL],
        "appears": [(f, "keep", "appears", 0.3) for f in ALL], "drop": [(f, "keep", "drop", 0.3) for f in ALL],
        "silent": [(f, "silent", "wall", 0.3) for f in ALL],
        "verb": [(f, "verb", "wall", 0.3) for f in ALL + [("hang", 0)]], "ros": [(f, "ros", "wall", 0.3) for f in ALL],
        "stop": [(f, w, "wall", 0.3) for f in ALL + [("hang", 0)] for w in ("keep", "ros") if f[0] != "hang" or w == "keep"],
        "stoplate": [(("lock", 0), w, "wall", 0.3) for w in ("keep", "ros", "taps")],
        "tilt": [(f, "keep", "wall", 0.3) for f in (("dip", 0), ("deaddip", 0))]}


class Stack(stack.Stack):
    def _start(self, target, env, cwd=REPO):
        return super()._start("body:app" if target == "slow_body:app" else target, {**env, "SIM_MAP": "scaled_house_stairs"}, cwd)

    def _actuator(self, *a):                    # the measurement posts the plugin's commands itself
        return None


def fixed(s):
    """Back to a healthy robot, standing, with no driver."""
    with s.http("twin-dpad") as c:
        c.put("/__fault", json={"kind": "ok"})
        c.post("/stop")
        for _ in range(20):
            if c.get("/health").json()["tilt"]["state"] == "watching":
                break
            c.post("/stop")                      # it ends a back-off: the guard holds, and a person clears it
            c.post("/tilt/clear")
            time.sleep(0.5)
    time.sleep(2.3)                              # over the watchdog's 1 s and the 2 s quiet time of the design


def one(s, case, seed, name):
    (kind, for_s), path, scene, v = case
    rng = random.Random(f"{scene}-{seed}")
    room, w, end = rng.uniform(0.60, 0.85) * (v / 0.3 if v < 0.5 else 1.3), v / s.r, threading.Event()
    fixed(s)
    body = httpx.Client(base_url=s.body, timeout=10, headers={"x-app-secret": CODE})
    row_y, face = (11.6, EDGE_M) if scene == "drop" else (6.5, WALL_M)
    back = room + NOSE_M + (0.12 if scene == "drop" or path == "silent" else 0.35 if v < 0.5 else 0.5)
    body.put("/__place", json={"x": (face - back) / CELL, "y": row_y, "deg": 90})
    if scene == "appears":                      # it stands 0.35 to 0.45 m ahead of the nose when it comes
        here = [(o["x"], o["y"]) for o in body.get("/sim/objects").json()["objects"] if o["name"] == "sofa"][0]
        if here != (2, 2):
            body.post("/sim/objects/move", json={"src": here, "dst": (2, 2)})
        body.put("/__place", json={"x": 3.0, "y": 6.5, "deg": 90})
        face, room = 7 * CELL, rng.uniform(0.35, 0.45)
    time.sleep(0.3)
    body.put("/__track")
    posts, polls, out, begun = [], [], {}, threading.Event()
    t_start = now()

    def post(c, path_, j, **k):
        row = [now(), None, None]
        posts.append(row)
        try:
            r = c.post(path_, json=j, **k)
            row[1:] = [now(), r.json() if r.status_code == 200 else {"executed": False, "reason": f"HTTP {r.status_code}"}]
        except httpx.HTTPError as e:
            row[1:] = [now(), {"executed": False, "reason": type(e).__name__}]
        return row[2]

    def drive():
        go, zero = {"left_rad_s": w, "right_rad_s": w}, {"left_rad_s": 0, "right_rad_s": 0}
        if path == "verb":
            return post(s.http("twin-dpad"), "/action", {"action": "FORWARD", "speed": round(v / 0.6 * 100), "duration": 4.0})
        if path == "silent":
            return post(s.http("twin-dpad"), "/wheels", go)
        if path == "taps":                      # the D-pad tapped 4 times a second, 10 from the fault on, each answer given up after 0.3 s
            c = s.http("twin-dpad")
            while not end.wait(0.1 if begun.is_set() else 0.25):
                threading.Thread(target=post, args=(c, "/action", {"action": "FORWARD", "speed": 50, "duration": 0.15}), kwargs={"timeout": 0.3}, daemon=True).start()
            return None
        if path == "ros":
            c = s.http("ros")
            while not end.wait(0.05):
                post(c, "/wheels", go, timeout=0.04)
            return None
        c, n = s.http("twin-dpad"), 0
        while not end.is_set():
            got = post(c, "/wheels", go)
            if not got["executed"] and not end.is_set():
                return post(c, "/wheels", zero)
            n += 1
            end.wait(max(0.0, t_start + 0.25 * n - now()))
        return None

    def poll():
        while not end.is_set():
            t = now()
            got = check_robot(s.robot, CODE, 2.0)
            polls.append([t, now(), got["status"], got["problems"]])
            end.wait(0.2)
    threads = [threading.Thread(target=f, daemon=True) for f in (drive, poll)]
    for t in threads:
        t.start()
    hit = face - NOSE_M - room
    while True:                                 # the fault's moment: the nose at its place
        x = body.get("/__track").json()
        if x and x[-1][1] >= hit:
            break
        if now() - t_start > 6:
            end.set()
            for t in threads:
                t.join(timeout=12)
            raise RuntimeError(f"{kind}, seed {seed}: the robot never reached the fault's place")
        time.sleep(0.004)
    x0 = x[-1][1]
    if scene == "appears":
        body.post("/sim/objects/move", json={"src": (2, 2), "dst": (7, 6)}).raise_for_status()
    t0 = s.http("twin-dpad").put("/__fault", json={"kind": kind, "for_s": for_s}).json()["t"]
    begun.set()
    if name.startswith("stop"):
        time.sleep(max(0.0, t0 + (3.0 if name == "stop" else 6.0) - now()))
        t = now()
        try:
            s.http("twin-dpad").post("/stop", timeout=4.0).raise_for_status()
            out["stop_s"] = round(now() - t, 3)
        except httpx.HTTPError:
            out["stop_s"] = None
    time.sleep(max(0.0, t0 + max({"stop": 4.0, "stoplate": 11.0}.get(name, 5.0), for_s + 2.0) - now()))
    track = body.get("/__track").json()
    if kind in ("lock", "hang"):                # given back: does what waited drive on? (a held command is still sent, taps are not)
        if path == "taps":
            end.set()
        s.http("twin-dpad").put("/__fault", json={"kind": "ok"})
        n0 = len(track)
        time.sleep(2.0)
        after = body.get("/__track").json()[n0:]
        out["after_release_cm"] = round(100 * (after[-1][1] - after[0][1]), 1)
    with s.http("twin-dpad") as c:
        h = c.get("/health", timeout=10).json() if kind != "block" or for_s <= 5 else {}
    end.set()
    for t in threads:
        t.join(timeout=12)
    rows = [r for r in track if r[0] >= t0]
    moving = [r for r in rows if r[3] or r[4]]
    zero_at = next((r[0] for r in rows if not (r[3] or r[4])), None)
    starts = sum(1 for a, b in zip(rows, rows[1:]) if not (a[3] or a[4]) and (b[3] or b[4]))
    sick = [p for p in polls if p[1] > t0 and p[2] != "ok"]
    fed = [r[5] for r in rows if r[5] >= t0]
    unheard = [p for p in posts if p[2] and not p[2]["executed"] and p[1] >= t0]
    out.update(set=name, fault=f"{kind} {for_s}" if for_s else kind, path=path, scene=scene, v=v, seed=seed,
               first_stop_s=zero_at and round(zero_at - t0, 3), last_motion_s=round(moving[-1][0] - t0, 3) if moving else 0.0,
               restarts=starts, went_cm=round(100 * (track[-1][1] - x0), 1), gap_cm=round(100 * (face - NOSE_M - max(r[1] for r in track)), 1),
               contact=track[-1][7] > 0, last_fed_s=round(max(fed) - t0, 3) if fed else None, feeds=rows[-1][6] - rows[0][6],
               sick_s=round(sick[0][1] - t0, 2) if sick else None, sick=f"{sick[0][2]}: {sick[0][3]}"[:160] if sick else None,
               told=next((str(p[2].get("reason")) for p in unheard), None),
               clamps=sorted({str(p[2].get("clamped"))[:90] for p in posts if p[2] and p[2].get("clamped") and p[1] >= t0})[:3], post_s=round(max((p[1] or now()) - p[0] for p in posts if (p[1] or now()) >= t0), 2),
               late=h.get("wheel_loop"), stop_reason=(h.get("last_stop_reason") or {}).get("reason"), tilt=(h.get("tilt") or {}).get("state"))
    body.close()
    return out


def compared(s, design):
    """[vets of posts, looser than today's, changed] on one stack: the same frame, wheels and command."""
    vets = s.http("twin-dpad").get("/__vets").json() if design else []
    return [len(vets), sum(any(abs(g) > abs(t) + 1e-9 or g * t < 0 for g, t in zip(v[2], v[1])) for v in vets), sum(v[1] != v[2] for v in vets)]


def lane(job):
    cases, name, n, design = job
    s, rows = Stack("ros" if cases[0][1] == "ros" else "direct", TRY=design), []
    try:
        for case in cases:
            for seed in range(n):
                if (case[2] == "drop" or name == "tilt") and rows:   # these guards keep what they saw; a robot put down elsewhere does not clear it
                    rows[-1].setdefault("vets", compared(s, design))
                    s.close()
                    s = Stack("direct", TRY=design)
                for tries in (1, 2):     # a run that never set off is no run
                    try:
                        rows.append({**one(s, case, seed, name), "tries": tries, "heartbeat_ms": int(os.environ.get("HB_MS", 200))})
                        break
                    except RuntimeError as e:
                        print(f"run again: {e}" if tries == 1 else f"LOST: {e}", flush=True)
                        if tries == 2:
                            raise            # a set with a lost run is not a set
        if rows:
            rows[-1]["vets"] = compared(s, design)
    finally:
        s.close()
    return rows


def table(rows):
    groups = collections.OrderedDict()
    for r in rows:
        groups.setdefault((r["set"], r["path"], r["scene"], r["v"], r["fault"]), []).append(r)

    def span(rs, k):
        x = [r[k] for r in rs if r.get(k) is not None]
        return f"{min(x):g} to {max(x):g}" + (f" ({len(rs) - len(x)} none)" if len(x) < len(rs) else "") if x else "--"
    print("| Set | Path, scene, m/s | Fault | Runs | First stop, s | Last motion, s | Restarts | Went, cm | Least gap, cm | Contacts | Health not ok, s | Told | STOP, s |")
    print("|---" * 13 + "|")
    for (name, path, scene, v, f), rs in groups.items():
        print(f"| {name} | {path}, {scene}, {v} | {f} | {len(rs)} | {span(rs, 'first_stop_s')} | {span(rs, 'last_motion_s')} | {span(rs, 'restarts')} | {span(rs, 'went_cm')} "
              f"| {span(rs, 'gap_cm')} (median {statistics.median(r['gap_cm'] for r in rs):g}) | {sum(r['contact'] for r in rs)} | {span(rs, 'sick_s')} | {', '.join(sorted({str(r['told']) for r in rs}))} | {span(rs, 'stop_s')} |")


def looser(rows):
    got = [r["vets"] for r in rows if "vets" in r]
    if sum(g[0] for g in got):
        print(f"vets of /wheels posts: {sum(g[0] for g in got)}; looser than today's: {sum(g[1] for g in got)}; changed: {sum(g[2] for g in got)}")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("set", choices=[*SETS, "table"])
    p.add_argument("rows")
    p.add_argument("--n", type=int, default=4)
    p.add_argument("--lanes", type=int, default=6)
    p.add_argument("--only", default="")
    p.add_argument("--design", default="", help="`design` or `looser`: served.py's trial of the design")
    a = p.parse_args()
    if a.set == "table":
        return table([json.loads(x) for x in Path(a.rows).read_text().splitlines()])
    cases = [c for c in SETS[a.set] if not a.only or c[0][0] in a.only.split(",")]
    jobs = []
    for drive in (False, True):                 # a stack serves one drive
        of = [c for c in cases if (c[1] == "ros") == drive]
        k = max(1, round(a.lanes * len(of) / len(cases)))
        jobs += [(of[i::k], a.set, a.n, a.design) for i in range(k) if of[i::k]]
    with concurrent.futures.ThreadPoolExecutor(len(jobs)) as ex:
        rows = [r for rs in ex.map(lane, jobs) for r in rs]
    rows.sort(key=lambda r: [c for c in range(len(cases)) if (f"{cases[c][0][0]} {cases[c][0][1]}" if cases[c][0][1] else cases[c][0][0]) == r["fault"]][0])
    Path(a.rows).write_text("".join(json.dumps(r) + "\n" for r in rows))
    table(rows)
    looser(rows)


if __name__ == "__main__":
    main()
