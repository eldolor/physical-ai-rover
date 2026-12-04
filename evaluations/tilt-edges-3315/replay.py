# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/tilt-edges-3315/replay.py -- 3.315.B (C4): the Rover's logs of
2026-12-01 (runs 1-4) and 2026-12-02 replayed through dev's tilt guard,
offline (no board, no Rover, no motion). The method is the section file's
"How C4 is measured", written before this ran.

The logs carry no IMU or wheel samples, only the guard's refusals (the end
and its dip at the trip) and `tilt guard cleared` lines, so the replay is per
event:

1. `events`: every trip in the logs, with the context of the second before
   it (a clamp or block of the leading direction, a Clear just before, the
   driver), labelled with the event 3.315's table or 3.276 names.
2. `verdicts`: dev's guard per event. 12-02's board ran dev's trip rule, so
   its trips trip on dev; on 12-01 (no braking allowance on the board) an
   event passes on dev only if 3.276's allowance covers its dip, which needs
   a logged stop of the leading direction in the second before it (the
   applied speed is not logged: such an event is undecidable, reported with
   the speed change it would need).
3. `attitudes`: the `/health` attitudes read at trips, fed to dev's
   `TiltGuard` on a stand-in body as constant attitudes.
4. `flat`: the Rover's flat-floor records that do have samples (11-30's raw
   frames through `robot/attitude.py`, and the guard's own dips in
   `tilt0b*.log`), every flat sample judged as if moving either way.
5. `travel`: the sim's static attitude standing straddled on a step up and
   on a side lip, nominal body, `travel_m` 0.002-0.020 m, against the logged
   attitudes.

Writes `replay.json` next to this file: no goals, no poses (the logs stay
off the repo).

    python evaluations/tilt-edges-3315/replay.py [--logs DIR]

DIR holds `rover-2026-12-01/run{1..4}-tunnel.log` and
`rover-2026-12-02-all.log` (default: the main checkout's
`.git/orchestrator/`).
"""

import argparse
import json
import logging
import math
import os
import re
import subprocess
import sys
from multiprocessing import Pool

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)

from robot import attitude  # noqa: E402
from robot import tilt_guard as tg  # noqa: E402
from robot.body import nominal  # noqa: E402
from robot.tilt_guard import TiltGuard, dips  # noqa: E402

OUT = os.path.join(HERE, "replay.json")
D1130 = os.path.join(ROOT, "evaluations", "rover-2026-11-30")

DIP = re.compile(r"\(the (front|rear) dipped ([0-9.]+)cm\)")
# 12-02's evening in the -all log starts at the robot server's start on
# board 1099a237 (3.276.B: lines 15836-19922).
D1202_FROM_LINE = 15836
# 12-02's three Surveys (mission start lines, epoch s; 3.276.B's table).
SURVEYS_1202 = ((1796258898.5, "Survey 1 (corner)"),
                (1796259110.8, "Survey 2"),
                (1796259340.9, "Survey 3 (felt board)"))
# The events 3.315's table and 3.276's Why name. Keyed by (day, run or
# survey, end); None is any end.
LABELS = {
    ("12-01", "run1", "front"): ("flat_braking_or_dpad", "3.276: front 0.82/0.70 within 0.05 s of "
                                 "forward clamps that stopped the robot; 0.63 a D-pad move"),
    ("12-01", "run3", "rear"): ("rug", "3.315: shag rug edge under the rear, reversing"),
    ("12-01", "run4", "rear"): ("rug", "3.315: shag rug edge under the rear, reversing"),
    ("12-01", "run4", "front"): ("unattributed", "3.276: 1.12 possibly a balance board (a real "
                                 "lip); 0.76 under nav2"),
    ("12-02", "Survey 1 (corner)", None): ("carpet", "3.315: front on carpet, rear on hardwood"),
    ("12-02", "Survey 2", None): ("tile_lip", "3.315: left wheels on a tile lip"),
    ("12-02", "Survey 3 (felt board)", None): ("floor_edge", "3.276.B: floor edges by the felt "
                                               "board"),
}
C4_EVENTS = ("rug", "carpet", "tile_lip")   # C4's bar: 0 trips at these

TRIP_CM = 100 * tg.TRIP_DROP_M
ALLOW_PER = 100 * tg.BRAKE_ALLOW_M_PER_M_S      # cm per m/s
ALLOW_MAX_CM = 100 * tg.BRAKE_ALLOW_MAX_M


def default_logs() -> str:
    common = subprocess.run(["git", "rev-parse", "--git-common-dir"], cwd=ROOT,
                            capture_output=True, text=True, check=True).stdout.strip()
    return os.path.join(os.path.abspath(os.path.join(ROOT, common)), "orchestrator")


# ---------------------------------------------------------------- 1. events

def _t(line: str):
    try:
        return float(line.split(None, 1)[0])
    except (ValueError, IndexError):
        return None


def events_of(lines, day: str, run: str, carried=None) -> tuple:
    """(events, the open key at the end). `carried`: the key held open at the
    end of the previous file of the same evening (a hold that spans files)."""
    out, cur = [], carried
    for i, line in enumerate(lines):
        if "tilt guard cleared" in line:
            cur = None
            continue
        m = DIP.search(line)
        if not m:
            continue
        key = (m.group(1), m.group(2))
        if key == cur:
            continue
        cur = key
        t = _t(line)
        before = [ln for ln in lines[max(0, i - 400):i] if (_t(ln) is not None and 0 <= t - _t(ln) <= 3.0)]
        lead = "forward" if key[0] == "front" else "reverse"
        stop_lines = [ln for ln in before if t - _t(ln) <= 1.0 and "tilt" not in ln
                      and (f"{lead} clamped" in ln or f"Blocked {lead.upper()}" in ln)]
        cleared = [t - _t(ln) for ln in before if "tilt guard cleared" in ln]
        drv = re.search(r" for ([\w-]+):", line)
        out.append({
            "day": day, "run": run, "line": i + 1, "t": round(t, 3), "end": key[0],
            "dip_cm": float(key[1]), "driver": drv.group(1) if drv else None,
            "resume": "on a resume" in line,
            "lead_stop_within_1s": len(stop_lines),
            "cleared_s_before": round(min(cleared), 2) if cleared else None,
        })
    return out, cur


def survey_of(t: float):
    name = None
    for start, label in SURVEYS_1202:
        if t >= start:
            name = label
    return name


def all_events(logs: str) -> list:
    ev, carried = [], None
    for n in (1, 2, 3, 4):
        path = os.path.join(logs, "rover-2026-12-01", f"run{n}-tunnel.log")
        with open(path, errors="replace") as f:
            lines = f.read().splitlines()
        got, carried = events_of(lines, "12-01", f"run{n}", carried)
        ev += got
    with open(os.path.join(logs, "rover-2026-12-02-all.log"), errors="replace") as f:
        lines = f.read().splitlines()[D1202_FROM_LINE - 1:]
    got, _ = events_of(lines, "12-02", "evening")
    for e in got:
        e["line"] += D1202_FROM_LINE - 1
        e["run"] = survey_of(e["t"]) or "before the Surveys"
    ev += got
    for e in ev:
        lab = LABELS.get((e["day"], e["run"], e["end"])) or LABELS.get((e["day"], e["run"], None))
        e["event"], e["source"] = lab if lab else ("unattributed", "")
    return ev


# ---------------------------------------------------------------- 2. verdicts

def need_change_m_s(dip_cm: float):
    """The applied-speed change (m/s, in the dipping sense) 3.276's allowance
    needs to pass this dip; None when no change can (the allowance's cap)."""
    over = dip_cm - TRIP_CM
    if over < 0:
        return 0.0
    if over >= ALLOW_MAX_CM:
        return None
    return round(max(tg.BRAKE_MIN_CHANGE_M_S, over / ALLOW_PER), 3)


def verdict(e: dict) -> dict:
    need = need_change_m_s(e["dip_cm"])
    if e["day"] == "12-02":
        return {"dev": "trip", "basis": "board_rule",
                "why": "the board ran dev's trip rule (1099a237): the same IMU stream trips "
                       "the same"}
    if e["dip_cm"] < TRIP_CM:
        return {"dev": "pass", "why": "below the trip"}
    if need is None:
        return {"dev": "trip", "why": f"over {TRIP_CM + ALLOW_MAX_CM:.1f} cm: no allowance covers it"}
    if e["resume"]:
        return {"dev": "trip", "why": "a resume is judged without the allowance (3.276.C)"}
    if e["lead_stop_within_1s"] == 0:
        # The written rule (the section file, before the run): no logged stop,
        # no allowance. Review: a slowdown nav2 or the brain applied is not
        # logged as a clamp, so this is "trip unless an unlogged change of
        # `need_change_m_s` came first" -- weaker than 12-02's.
        return {"dev": "trip", "basis": "written_rule",
                "why": "no logged stop of the leading direction in the second before: no "
                       "allowance (unless an unlogged slowdown came first)",
                "need_change_m_s": need}
    return {"dev": "undecidable", "why": "a logged stop of the leading direction in the second "
                                         "before; the applied speed is not logged",
            "need_change_m_s": need}


# ---------------------------------------------------------------- 3. attitudes

class Stand:
    """The Rover's description, an attitude and a steady command set here."""

    def __init__(self):
        self.att = {"usable": True, "pitch_deg": 0.0, "roll_deg": 0.0,
                    "pitch_rate_dps": 0.0, "roll_rate_dps": 0.0, "age_s": 0.0}
        self.t = 0.0
        self.pos = 0.0
        self.v = 0.0
        self._body = nominal()

    def describe(self):
        return self._body

    def get_attitude(self):
        return dict(self.att)

    def get_wheel_state(self):
        r = self._body.drive.diff.wheel_radius_m
        return {"usable": True, "wheel_radius_m": r,
                "left": {"position_rad": self.pos / r, "velocity_rad_s": self.v / r},
                "right": {"position_rad": self.pos / r, "velocity_rad_s": self.v / r}}

    def clock(self):
        return self.t


def guard_on(base: tuple, att: tuple, direction: int, v: float = 0.1) -> dict:
    """Dev's guard: 3 s standing at `base` (pitch, roll), then 1 s at `att`
    moving `direction` at a steady `v` (the command steady throughout: no
    braking allowance)."""
    s = Stand()
    g = TiltGuard(s, clock=s.clock)
    s.att.update(pitch_deg=base[0], roll_deg=base[1])
    s.v = direction * v if direction else 0.0
    for _ in range(60):
        g.observe()
        s.t += 0.05
    s.att.update(pitch_deg=att[0], roll_deg=att[1])
    first = None
    for _ in range(20):
        s.t += 0.05
        s.pos += s.v * 0.05
        g.update(direction)
        if g.state != tg.WATCHING and first is None:
            first = dict(g.last_trip)
    return {"base": base, "att": att, "direction": direction,
            "front_cm": round(100 * g.front_drop, 3), "rear_cm": round(100 * g.rear_drop, 3),
            "trip": first}


def roll_for(dip_cm: float, pitch_dev: float, end: str) -> float:
    """The roll deviation (deg) that, with `pitch_dev`, gives `end` this dip."""
    front_x, rear_x = tg.axles_x_m(nominal())
    x = front_x if end == "front" else rear_x
    side = dip_cm / 100 + x * math.sin(math.radians(pitch_dev))
    return round(math.degrees(math.asin(max(-1.0, min(1.0, side / tg.half_track_m(nominal()))))), 3)


def attitudes() -> list:
    out = []
    # 12-02 Survey 1: pitch 4.81 nose up, baseline -0.06; roll not read.
    dp = 4.81 - (-0.06)
    out.append({"case": "12-02 Survey 1, carpet, roll level", **guard_on((-0.06, 0.0), (4.81, 0.0), -1)})
    for d in (0.91, 0.95):
        r = roll_for(d, dp, "rear")
        out.append({"case": f"12-02 Survey 1, carpet, roll {r} deg (the logged rear {d} cm)",
                    **guard_on((-0.06, 0.0), (4.81, r), -1)})
    # The same attitude met the other ways: standing (no trip), forward.
    out.append({"case": "12-02 Survey 1, carpet, driving forward", **guard_on((-0.06, 0.0), (4.81, 0.0), 1)})
    # 12-02 Survey 2: roll +1.67 (baseline -1.27), pitch -1.27, the
    # baseline pitch not read: as level and as unchanged.
    out.append({"case": "12-02 Survey 2, tile lip, baseline pitch 0",
                **guard_on((0.0, -1.27), (-1.27, 1.67), 1)})
    out.append({"case": "12-02 Survey 2, tile lip, pitch unchanged",
                **guard_on((-1.27, -1.27), (-1.27, 1.67), 1)})
    # 11-30 trip 1 (d4-results.md): pitch -3.99 vs baseline -0.28, forward.
    out.append({"case": "11-30 trip 1, near a wall (out of C4's scope)",
                **guard_on((-0.28, 0.0), (-3.99, 0.0), 1)})
    return out


# ---------------------------------------------------------------- 4. flat floor

RAW = re.compile(r"^\s*([0-9.]+) n=\d+ a=\[(-?\d+), (-?\d+), (-?\d+)\].*g=\[(-?\d+), (-?\d+), (-?\d+)\]")
# |ax|, |ay| under this: level (the hand tilts are ~900-1500 LSB). Review: the
# filter itself bounds the dip (both axes at it: ~0.63 cm), so the flat
# frames' 0 trips is weak evidence; tilt0b's dips are not selected so.
FLAT_LSB = 300


def flat_raw() -> dict:
    est = attitude.AttitudeEstimator()
    s = Stand()
    g = TiltGuard(s, trip_drop_m=10.0, clock=s.clock)    # never trips: the dips are read
    worst, n, flat_n, trips = 0.0, 0, 0, 0
    with open(os.path.join(D1130, "raw_tilt.log")) as f:
        for line in f:
            m = RAW.match(line)
            if not m:
                continue
            t, ax, ay, az, gx, gy, gz = (float(x) for x in m.groups())
            est.update({"ax": ax, "ay": ay, "az": az, "gx": gx, "gy": gy, "gz": gz}, t)
            s.t = t
            s.att = est.reading(t, 5.0)
            g.observe()
            n += 1
            if abs(ax) < FLAT_LSB and abs(ay) < FLAT_LSB:
                flat_n += 1
                d = max(g.front_drop, g.rear_drop)
                worst = max(worst, d)
                trips += d >= tg.TRIP_DROP_M
    return {"file": "rover-2026-11-30/raw_tilt.log", "frames": n, "flat_frames": flat_n,
            "flat_worst_dip_cm": round(100 * worst, 3), "flat_trips_either_way": trips,
            "note": "standing, 1 Hz frames (each through the estimator afresh: gaps > 0.5 s)"}


def flat_tilt0b() -> list:
    out = []
    for name, tilted in (("tilt0b.log", ()), ("tilt0b-2.log", ((54.0, 72.0), (87.0, 104.0)))):
        worst, n, trips = 0.0, 0, 0
        with open(os.path.join(D1130, name)) as f:
            for line in f:
                p = line.split()
                if len(p) != 7 or p[1] != "watching":
                    continue
                try:
                    t, fr, rr = float(p[0]), float(p[2]), float(p[3])
                except ValueError:
                    continue
                if any(a <= t <= b for a, b in tilted):
                    continue
                n += 1
                d = max(fr, rr)
                worst = max(worst, d)
                trips += d >= TRIP_CM
        out.append({"file": f"rover-2026-11-30/{name}", "flat_samples": n,
                    "flat_worst_dip_cm": round(worst, 3), "flat_trips_either_way": trips,
                    "excluded_s": list(tilted)})
    return out


# ---------------------------------------------------------------- 5. travel_m

def _static(h: float, travel: float, kind: str, c: float) -> float:
    """The sim's settled true pitch (kind 'step') or roll ('lip'), degrees,
    the nominal body with `travel_m` = travel, standing still."""
    from sim.chassis_tilt import BodyParams, add_bump
    from sim.grid_world import GridWorld
    from sim.mock_robot import MockRobot
    from tests import tilt_sweep as ts
    world = GridWorld(ts.layout_of("flat"), {"room": set()})
    world.bumps = []
    e = ts.EDGE_Y_M
    x0 = 3.5
    params = BodyParams(travel_m=travel)
    if kind == "step":
        add_bump(world, (0.3, e + 1.0), (6.9, e + 1.0), 2.0, h, "carpet")
        world.x, world.y = x0 / ts.CELL_M, (e + c) / ts.CELL_M
    else:
        # A lip along the travel under one side's wheels (facing +y, which is
        # south in the grid's frame: x0 - wheel_y is the RIGHT side; the roll
        # comes out negative, right up; dips() takes its size).
        add_bump(world, (x0 - params.wheel_y_m, e - 1.0), (x0 - params.wheel_y_m, e + 1.0),
                 0.05, h, "lip")
        world.x, world.y = x0 / ts.CELL_M, e / ts.CELL_M
    world.theta = math.pi / 2
    robot = MockRobot(world, render=False, drop_sensor=False, imu_noise=False, body_params=params)
    car = ts.Car(robot)
    for _ in range(60):
        car.command(0, 0)
        car.run_period()
    tr = robot.chassis.truth()
    return tr["pitch_deg"] if kind == "step" else tr["roll_deg"]


def _static_job(args) -> float:
    logging.disable(logging.WARNING)
    return _static(*args)


def travel() -> dict:
    hs = (0.003, 0.005, 0.006, 0.008, 0.010, 0.012, 0.015, 0.020, 0.025, 0.030)
    travels = (0.002, 0.005, 0.010, 0.020)
    offsets = [round(-0.12 + 0.02 * i, 2) for i in range(13)]
    jobs = [(h, tv, "step", c) for tv in travels for h in hs for c in offsets]
    jobs += [(h, tv, "lip", 0.0) for tv in travels for h in hs]
    with Pool(4) as pool:
        got = dict(zip(jobs, pool.map(_static_job, jobs)))
    rows = []
    for tv in travels:
        for h in hs:
            pitches = [got[(h, tv, "step", c)] for c in offsets]
            k = max(range(len(pitches)), key=lambda i: abs(pitches[i]))
            roll = got[(h, tv, "lip", 0.0)]
            rows.append({"travel_m": tv, "h_cm": round(100 * h, 1),
                         "step_max_pitch_deg": round(pitches[k], 3),
                         "step_at_offset_m": offsets[k],
                         "step_pitch_by_offset": [round(p, 3) for p in pitches],
                         "lip_roll_deg": round(roll, 3)})
    return {"offsets_m": offsets, "rows": rows,
            "logged": {"carpet_pitch_dev_deg": round(4.81 + 0.06, 2),
                       "tile_lip_roll_dev_deg": round(1.67 + 1.27, 2)}}


# ---------------------------------------------------------------- main

def summary(ev: list) -> dict:
    by = {}
    for e in ev:
        k = f"{e['day']} {e['event']}"
        b = by.setdefault(k, {"events": 0, "dev_trip": 0, "dev_undecidable": 0, "dev_pass": 0,
                              "dips_cm": []})
        b["events"] += 1
        b[f"dev_{e['verdict']['dev']}"] += 1
        b["dips_cm"].append(e["dip_cm"])
    c4 = [e for e in ev if e["event"] in C4_EVENTS]
    c4_trips = sum(e["verdict"]["dev"] == "trip" for e in c4)
    c4_und = sum(e["verdict"]["dev"] == "undecidable" for e in c4)
    c4_board = sum(e["verdict"].get("basis") == "board_rule" for e in c4)
    return {"by_event": by, "c4_events": len(c4), "c4_dev_trips": c4_trips,
            "c4_dev_trips_board_rule": c4_board,
            "c4_dev_trips_written_rule": c4_trips - c4_board,
            "c4_dev_undecidable": c4_und,
            "c4_first_half": "NOT MET" if c4_trips else ("UNKNOWN" if c4_und else "MET")}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--logs", default=None)
    ap.add_argument("--no-travel", action="store_true", help="skip the sim probe (slow)")
    a = ap.parse_args()
    logging.disable(logging.WARNING)
    logs = a.logs or default_logs()
    ev = all_events(logs)
    for e in ev:
        e["verdict"] = verdict(e)
    out = {"guard": {"trip_cm": TRIP_CM, "allow_cm_per_m_s": ALLOW_PER,
                     "allow_max_cm": ALLOW_MAX_CM, "brake_travel_m": tg.BRAKE_TRAVEL_M,
                     "brake_min_change_m_s": tg.BRAKE_MIN_CHANGE_M_S},
           "events": ev, "summary": summary(ev), "attitudes": attitudes(),
           "flat": {"raw": flat_raw(), "tilt0b": flat_tilt0b()}}
    if not a.no_travel:
        out["travel"] = travel()
    with open(OUT, "w") as f:
        json.dump(out, f, indent=1)
    for e in ev:
        v = e["verdict"]
        print(f"{e['day']} {e['run']:22s} {e['event']:20s} {e['end']:5s} {e['dip_cm']:.2f} cm "
              f"drv={e['driver']} stop1s={e['lead_stop_within_1s']} clr={e['cleared_s_before']} "
              f"-> {v['dev']} {v.get('need_change_m_s', '')}")
    print(json.dumps(out["summary"], indent=1))
    for r in out["attitudes"]:
        print(r["case"], r["front_cm"], r["rear_cm"], (r["trip"] or {}).get("end"))
    print(json.dumps(out["flat"], indent=1))
    if "travel" in out:
        for r in out["travel"]["rows"]:
            print(f"travel {r['travel_m']} h {r['h_cm']} cm: step pitch {r['step_max_pitch_deg']} "
                  f"(at {r['step_at_offset_m']}), lip roll {r['lip_roll_deg']}")


if __name__ == "__main__":
    main()
