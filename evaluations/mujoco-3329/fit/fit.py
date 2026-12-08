# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.354: 3.329 section E1's fit-only slice on 3.352's hardwood runs.

    python evaluations/mujoco-3329/fit/fit.py [--out DIR] [--no-search]

The bars, the parameters, their bounds and the order are the section file's
(docs/plans/ros-alignment/3.354-rover-e-fit.md), written before this ran.
This script measures; it judges only against those bars:

1. the Rover's value per condition from 3.352's runs.csv, with its CV, and
   the conditions that fail 3.329 D's 15 % rule marked "data insufficient";
2. MuJoCo driven with the commands the Rover got (`/wheels` at v until the
   odometry reads 1.00 m then `/stop`; a pivot at -w/+w held by the stock
   rule's time, angle x 0.172 / (2 w r); 2.00 m at 0.2 m/s), through the
   body's own board loop, in process, before (params.yaml) and after
   (`sim/mujoco_body/fits/hardwood_fit.yaml`);
3. the fit itself (`--no-search` skips it and only checks the file): friction
   on the qualifying pivots, then the route latency on the qualifying stop;
4. E5's proposed constants (recorded, never written to the grid).

Writes fit.json.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import re
import statistics
import sys
import time
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT))

from sim.mujoco_body.body import COUNTS_PER_REV, MujocoBody  # noqa: E402
from sim.mujoco_body.params import load_fit, load_params  # noqa: E402

RUNS_CSV = ROOT / "evaluations" / "mujoco-3329" / "rover" / "results" / "20261206-07" / "runs.csv"
FIT_NAME = "hardwood_fit"

# -- the bars (section file, "Criteria") -----------------------------------------
CV_BAR = 0.15                  # 3.329 D's criterion
STOP_ABS_M, STOP_REL = 0.03, 0.20
PIVOT_REL = 0.08
DRIFT_ABS_M = 0.03
SET_VALUES = {"mass__whole_kg": 2.903,                         # D7
              "motor__pid_kp": 20.0, "motor__pid_ki": 2000.0, "motor__pid_kd": 0.0}  # firmware
FRICTION_BOUNDS = (0.10, 1.20, 0.01)
LATENCY_BOUNDS = (0.000, 0.200, 0.005)
PHYSICAL_FRICTION_FLOOR = 0.40

# -- the run-book's commands (RUNBOOK.md section 6) ---------------------------------
RUN_UP_M = 1.00
DRIFT_M, DRIFT_V = 2.00, 0.20
REST_SPEED_M_S = 0.005
REST_YAW_RAD_S = 0.01
REST_STEPS = 60                # 60 ms at the 1 ms step
CAP_S = 30.0
NOMINAL_TRACK_M = 0.172        # the stock rule's track (body.yaml)

STOPS = (0.10, 0.40, 0.50)
PIVOTS = ((90, 2.5), (90, 5.0), (180, 2.5))


def wrap(a: float) -> float:
    return math.atan2(math.sin(a), math.cos(a))


# -- the Rover's numbers --------------------------------------------------------------

def _cv(xs):
    m = statistics.mean(xs)
    return statistics.stdev(xs) / abs(m) if m else math.inf


def tape_lateral_m(note: str) -> float:
    """A D3 tape note's lateral offset, metres, left +: "6 in left",
    "4 in right; ...", "centred; ...". A note it cannot read is refused."""
    head = note.split(";")[0].strip().lower()
    if head.startswith("centred"):
        return 0.0
    m = re.fullmatch(r"(\d+(?:\.\d+)?) in (left|right)", head)
    if not m:
        raise ValueError(f"D3 tape note not understood: {note!r}")
    return float(m.group(1)) * 0.0254 * (1 if m.group(2) == "left" else -1)


def rover_conditions(path: Path = RUNS_CSV) -> dict:
    """Per condition: each run's value, the mean, the CV and its status. A
    condition re-measured once is judged on its re-measure (3.329 D)."""
    sets = defaultdict(lambda: defaultdict(list))
    for r in csv.DictReader(path.open()):
        if r["outcome"] != "done":
            continue
        attempt = 2 if "attempt 2" in r["run"] else 1
        sets[r["condition"]][attempt].append(r)
    out = {}
    for v in STOPS:
        name = f"D1 HW {v:.2f}"
        attempts = {}
        for a, rows in sorted(sets[name].items()):
            vals = [float(r["wheel_stop_m"]) * float(r["lidar_forward_m"]) / float(r["wheel_travel_m"])
                    for r in rows]
            attempts[a] = {"values_m": vals, "mean_m": statistics.mean(vals), "cv": _cv(vals),
                           "wheels_stop_mean_m": statistics.mean(float(r["wheel_stop_m"]) for r in rows)}
        last = attempts[max(attempts)]
        out[name] = {"kind": "stop", "v_m_s": v, "attempts": attempts, "value": last["mean_m"],
                     "cv": last["cv"], "fit": last["cv"] <= CV_BAR}
    for ang, w in PIVOTS:
        name = f"D2 HW {ang}deg w{w:g}"
        rows = sets[name][max(sets[name])]
        vals = [float(r["lidar_turn_left_deg"]) for r in rows]
        wheels = [float(r["wheel_angle_left_deg"]) for r in rows]
        out[name] = {"kind": "pivot", "angle_deg": ang, "w_rad_s": w, "values_deg": vals,
                     "value": statistics.mean(vals), "cv": _cv(vals), "fit": _cv(vals) <= CV_BAR,
                     "wheels_angle_mean_deg": statistics.mean(wheels)}
    # D3: the user's tape, lateral by eye, from each run's tape note (left +).
    d3 = sets["D3 HW 0.20 2.00m"]
    vals = [tape_lateral_m(r["tape_note"]) for r in d3[max(d3)]]
    out["D3 HW 0.20 2.00m"] = {"kind": "drift", "values_m": vals, "value": statistics.mean(vals),
                               "cv": _cv(vals), "fit": _cv(vals) <= CV_BAR}
    return out


# -- MuJoCo through the Rover's commands ---------------------------------------------------

class Route:
    """The command route: a command sent at step k reaches the board's
    setpoint `latency` later (the harness's, not the body's)."""

    def __init__(self, body: MujocoBody, latency_s: float):
        self.body = body
        self.delay = int(round(latency_s / body.m.opt.timestep))
        self.pending = []          # (due step, left, right)
        self.k = 0

    def send(self, left: float, right: float) -> None:
        self.pending.append((self.k + self.delay, left, right))

    def step(self) -> None:
        while self.pending and self.pending[0][0] <= self.k:
            _, l, r = self.pending.pop(0)
            self.body.set_wheel_velocity(l, r)
        self.body.step()
        self.k += 1


def _odometry_m(body, c0) -> float:
    c = body.encoder_counts()
    per = 2 * math.pi * body.geo.wheel_r / COUNTS_PER_REV
    return ((c[0] - c0[0]) + (c[1] - c0[1])) / 2 * per


def _until_rest(route: Route, yaw_track=None) -> bool:
    """Steps until the chassis rests; False if the cap came first."""
    b = route.body
    still = 0
    t_end = b.time + CAP_S
    while still < REST_STEPS and b.time < t_end:
        route.step()
        if yaw_track:
            yaw_track(b)
        wz = b.d.qvel[b.root_vadr + 5]
        still = still + 1 if (b.speed() < REST_SPEED_M_S and abs(wz) < REST_YAW_RAD_S) else 0
    return still >= REST_STEPS


def run_stop(P, v: float, latency_s: float) -> dict:
    b = MujocoBody(None, params=P)
    route = Route(b, latency_s)
    x0, y0, _ = b.pose_world()
    c0 = b.encoder_counts()
    w = v / b.geo.wheel_r
    route.send(w, w)
    t_end = b.time + CAP_S
    while _odometry_m(b, c0) < RUN_UP_M and b.time < t_end:
        route.step()
    reached = _odometry_m(b, c0) >= RUN_UP_M
    xs, ys, _ = b.pose_world()
    route.send(0.0, 0.0)
    rested = _until_rest(route)
    x, y, _ = b.pose_world()
    return {"stop_m": math.hypot(x - xs, y - ys), "total_m": math.hypot(x - x0, y - y0),
            "capped": not (reached and rested)}


def run_pivot(P, angle_deg: float, w: float, latency_s: float) -> dict:
    b = MujocoBody(None, params=P)
    route = Route(b, latency_s)
    hold_s = math.radians(angle_deg) * NOMINAL_TRACK_M / (2 * w * b.geo.wheel_r)
    acc = {"turned": 0.0, "last": b.pose_world()[2]}

    def track(body):
        yaw = body.pose_world()[2]
        acc["turned"] += wrap(yaw - acc["last"])
        acc["last"] = yaw
    a0 = b.wheel_angles()
    route.send(-w, w)
    n_hold = int(round(hold_s / b.m.opt.timestep))
    for _ in range(n_hold):
        route.step()
        track(b)
    route.send(0.0, 0.0)
    for _ in range(route.delay):            # the stop's own trip down the route
        route.step()
        track(b)
    rested = _until_rest(route, track)
    a1 = b.wheel_angles()
    L, R = b.encoder_wheels
    wheels = ((a1[R] - a0[R]) - (a1[L] - a0[L])) * b.geo.wheel_r / NOMINAL_TRACK_M
    return {"turn_deg": math.degrees(acc["turned"]), "wheels_angle_deg": math.degrees(wheels),
            "hold_s": hold_s, "capped": not rested}


def run_drift(P, latency_s: float) -> dict:
    b = MujocoBody(None, params=P)
    route = Route(b, latency_s)
    x0, y0, yaw0 = b.pose_world()
    c0 = b.encoder_counts()
    w = DRIFT_V / b.geo.wheel_r
    route.send(w, w)
    t_end = b.time + CAP_S
    while _odometry_m(b, c0) < DRIFT_M and b.time < t_end:
        route.step()
    reached = _odometry_m(b, c0) >= DRIFT_M
    route.send(0.0, 0.0)
    rested = _until_rest(route)
    x, y, _ = b.pose_world()
    dx, dy = x - x0, y - y0
    lateral = -math.sin(yaw0) * dx + math.cos(yaw0) * dy
    return {"lateral_m": lateral, "capped": not (reached and rested)}


def measure(P, latency_s: float) -> dict:
    """Every condition's MuJoCo value; a run that hit its cap is refused."""
    runs = {}
    for v in STOPS:
        runs[f"D1 HW {v:.2f}"] = (run_stop(P, v, latency_s), "stop_m")
    for ang, w in PIVOTS:
        runs[f"D2 HW {ang}deg w{w:g}"] = (run_pivot(P, ang, w, latency_s), "turn_deg")
    runs["D3 HW 0.20 2.00m"] = (run_drift(P, latency_s), "lateral_m")
    capped = [k for k, (r, _) in runs.items() if r["capped"]]
    if capped:
        raise RuntimeError(f"capped runs (never reached the distance or rest): {capped}")
    return {k: r[key] for k, (r, key) in runs.items()}


def bound(cond: dict) -> float:
    """E1's allowed |MuJoCo - Rover| for the condition."""
    if cond["kind"] == "stop":
        return max(STOP_ABS_M, STOP_REL * cond["value"])
    if cond["kind"] == "pivot":
        return PIVOT_REL * abs(cond["value"])
    return DRIFT_ABS_M


# -- the fit (section file, steps 3 and 4) ----------------------------------------------

def _grid(lo, hi, step):
    n = int(round((hi - lo) / step))
    return [round(lo + i * step, 6) for i in range(n + 1)]


def fit_friction(rover: dict, latency_s: float = 0.0) -> dict:
    pivots = [(k, c) for k, c in rover.items() if c["kind"] == "pivot" and c["fit"]]
    rows = []
    for mu in _grid(*FRICTION_BOUNDS):
        P = load_params(**SET_VALUES, tyre__friction=mu)
        runs = {k: run_pivot(P, c["angle_deg"], c["w_rad_s"], latency_s) for k, c in pivots}
        errs = {k: (runs[k]["turn_deg"] - c["value"]) / c["value"] for k, c in pivots}
        rows.append({"friction": mu, "rel_err": errs, "objective": max(abs(e) for e in errs.values()),
                     "capped": any(r["capped"] for r in runs.values())})
    best = min((r for r in rows if not r["capped"]), key=lambda r: (r["objective"], r["friction"]))
    lo, hi = FRICTION_BOUNDS[0], FRICTION_BOUNDS[1]
    return {"on": [k for k, _ in pivots], "latency_s": latency_s, "best": best["friction"],
            "objective": best["objective"], "capped_rows": sum(r["capped"] for r in rows),
            "at_bound": best["friction"] in (lo, hi),
            "below_physical_floor": best["friction"] < PHYSICAL_FRICTION_FLOOR, "grid": rows}


def fit_latency(rover: dict, friction: float) -> dict:
    stops = [(k, c) for k, c in rover.items() if c["kind"] == "stop" and c["fit"]]
    P = load_params(**SET_VALUES, tyre__friction=friction)
    rows = []
    for lat in _grid(*LATENCY_BOUNDS):
        runs = {k: run_stop(P, c["v_m_s"], lat) for k, c in stops}
        errs = {k: runs[k]["stop_m"] - c["value"] for k, c in stops}
        rows.append({"latency_s": lat, "err_m": errs, "objective": max(abs(e) for e in errs.values()),
                     "capped": any(r["capped"] for r in runs.values())})
    best = min((r for r in rows if not r["capped"]), key=lambda r: (r["objective"], r["latency_s"]))
    return {"on": [k for k, _ in stops], "friction": friction, "best": best["latency_s"],
            "objective": best["objective"], "capped_rows": sum(r["capped"] for r in rows),
            "at_bound": best["latency_s"] in (LATENCY_BOUNDS[0], LATENCY_BOUNDS[1]), "grid": rows}


# -- E5 (a proposal, never written to the grid) ------------------------------------------

MAX_ROUNDS = 5


def fit_alternating(rover: dict) -> dict:
    """Amendment 1: friction at the current latency, then the latency at that
    friction, until both repeat (at most MAX_ROUNDS)."""
    latency, rounds, prev, settled = 0.0, [], None, False
    for _ in range(MAX_ROUNDS):
        fr = fit_friction(rover, latency)
        la = fit_latency(rover, fr["best"])
        rounds.append({"friction": fr, "route_latency_s": la})
        latency = la["best"]
        if prev == (fr["best"], la["best"]):
            settled = True
            break
        prev = (fr["best"], la["best"])
    return {"rounds": rounds, "settled": settled, "friction": rounds[-1]["friction"],
            "route_latency_s": rounds[-1]["route_latency_s"]}


def e5_proposal(rover: dict, latency_s: float) -> dict:
    decel = {}
    for k, c in rover.items():
        if c["kind"] != "stop":
            continue
        v, s = c["v_m_s"], c["value"]
        net = s - v * latency_s
        decel[k] = {"fit": c["fit"], "gross_m_s2": v * v / (2 * s),
                    "net_m_s2": v * v / (2 * net) if net > 0 else None}
    scrub = {k: {"fit": c["fit"], "track_scrub": c["wheels_angle_mean_deg"] / c["value"]}
             for k, c in rover.items() if c["kind"] == "pivot"}
    fit_stops = [d["gross_m_s2"] for d in decel.values() if d["fit"]]
    fit_scrubs = [d["track_scrub"] for d in scrub.values() if d["fit"]]
    return {"DECEL_M_S2": {"per_condition": decel,
                           "proposed": statistics.mean(fit_stops) if fit_stops else None,
                           "proposed_is": "gross (amendment 1): net depends on the fitted latency",
                           "n_conditions": len(fit_stops),
                           "current": 0.5},
            "track_scrub": {"per_condition": scrub,
                            "proposed": statistics.mean(fit_scrubs) if fit_scrubs else None,
                            "n_conditions": len(fit_scrubs),
                            "current": 1.0},
            "HOLD_BELOW_M_S": {"proposed": None, "current": 0.10,
                               "why": "D4 (edges, 3.230.E0) has not run: no data measures it"}}


# -- the record ---------------------------------------------------------------------------

def table(rover, before, after) -> list:
    rows = []
    for k, c in rover.items():
        b = bound(c)
        rows.append({"condition": k, "status": "fit" if c["fit"] else "data insufficient",
                     "rover": c["value"], "cv": c["cv"], "mujoco_before": before[k],
                     "mujoco_after": after[k], "bound": b,
                     "inside_before": abs(before[k] - c["value"]) <= b,
                     "inside_after": abs(after[k] - c["value"]) <= b,
                     "verdict": ("MET" if abs(after[k] - c["value"]) <= b else "FAILED")
                     if c["fit"] else "data insufficient (not judged)"})
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", default=str(HERE / "results"))
    ap.add_argument("--no-search", action="store_true", help="skip the grid search; check the file only")
    a = ap.parse_args(argv)
    t0 = time.time()
    rover = rover_conditions()
    before = measure(load_params(), 0.0)
    record = {"section": "3.354", "runs_csv": str(RUNS_CSV.relative_to(ROOT)), "set": SET_VALUES}
    if not a.no_search:
        record["fit"] = fit_alternating(rover)
        # Information only (not the fit): the latency D1 HW 0.40 would take at
        # the default friction, to show how far step 3 moved step 4.
        default_mu = load_params().tyre["friction"]
        record["info_latency_at_default_friction"] = {
            "friction": default_mu, "best": fit_latency(rover, default_mu)["best"]}
        set_only = measure(load_params(**SET_VALUES), 0.0)
        record["after_set_only"] = set_only
    fit = load_fit(FIT_NAME)
    if not a.no_search:
        want = {"tyre__friction": record["fit"]["friction"]["best"]}
        got = {"tyre__friction": fit.overrides.get("tyre__friction")}
        if got != want or fit.harness.get("route_latency_s") != record["fit"]["route_latency_s"]["best"] \
                or any(fit.overrides.get(k) != v for k, v in SET_VALUES.items()):
            Path(a.out).mkdir(parents=True, exist_ok=True)
            (Path(a.out) / "search.json").write_text(json.dumps(record, indent=1, sort_keys=True) + "\n")
            raise SystemExit(f"search.json written; {FIT_NAME}.yaml disagrees with the fit: file {fit.overrides} "
                             f"{fit.harness}, fit {want} latency {record['fit']['route_latency_s']['best']}")
    after = measure(fit.params, fit.harness.get("route_latency_s", 0.0))
    record["rover"] = rover
    record["table"] = table(rover, before, after)
    record["e5"] = e5_proposal(rover, fit.harness.get("route_latency_s", 0.0))
    record["fitted_set"] = {"overrides": fit.overrides, "harness": fit.harness}
    record["elapsed_s"] = round(time.time() - t0, 1)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    name = "fit.json" if not a.no_search else "check.json"
    (out / name).write_text(json.dumps(record, indent=1, sort_keys=True) + "\n")
    for r in record["table"]:
        print(f"{r['condition']:20s} {r['status']:18s} rover {r['rover']:+.4f} cv {r['cv']*100:5.1f}% "
              f"before {r['mujoco_before']:+.4f} after {r['mujoco_after']:+.4f} bound {r['bound']:.4f} "
              f"{r['verdict']}")
    if "fit" in record:
        print("friction", record["fit"]["friction"]["best"], "latency", record["fit"]["route_latency_s"]["best"])
    print("e5", json.dumps({k: v.get("proposed") for k, v in record["e5"].items()}))
    return record


if __name__ == "__main__":
    main()
