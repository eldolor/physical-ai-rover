# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.329.B-1's bars S1, B2 (amendment 7) and B5 on the MuJoCo body.

    python evaluations/mujoco-3329/B/bars.py [--only s1|b2|b5 ...] [--out DIR]

Bars as the row wrote them before measuring (docs/plans/ros-alignment/
3.329-mujoco-contact-body.md); this script measures, it never judges against
a number it chose:
* S1: parked 60 s in scaled_house after the settle; every body's largest
  displacement and the deepest interpenetration of any pair.
* B2 (amendment 7): `track_scrub` fitted ONCE, on a calibration pivot that is
  not one of the 50 sequences, at B2_FRICTION on an open floor, then frozen;
  50 seeded open-loop sequences (straights, arcs, pivots, stops; 2 m of
  nominal travel each) each judged against a reference that integrates the
  encoder wheels' TRUE joint angles every physics step with the effective
  track scrub x 0.172 m. MockRobot's end pose under the same setpoints is
  reported as information.
* B5: one seeded sequence run 10 times, each in a fresh model; the SHA-256 of
  the full physics state every board loop must be the same 10 of 10.
Writes bars.json.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

from sim.mujoco_body.body import MujocoBody  # noqa: E402
from sim.mujoco_body.params import load_params  # noqa: E402

S1_PARK_S = 60.0
B2_FRICTION = 1.0              # B2's "friction high": stated in the section file before the run (A.6 names no number)
B2_SEQUENCES = 50
B2_TRAVEL_M = 2.0
B2_SEED0 = 3329_000
CAL_WHEEL_RAD_S = 4.5          # the calibration pivot's wheel speed: not a speed the 50 draw
CAL_YAW_DEG = 90.0
B5_RUNS = 10
B5_SEED = 3329_005


# -- the sequences -------------------------------------------------------------

def sequence(seed: int, r: float, track: float) -> list:
    """[(left rad/s, right rad/s, seconds)], 2 m of nominal (rim) travel in
    straights and arcs, with pivots and stops between them."""
    rng = random.Random(seed)
    segs, travelled = [], 0.0
    while travelled < B2_TRAVEL_M - 1e-9:
        kind = rng.choice(("straight", "arc", "pivot", "stop"))
        if kind in ("straight", "arc"):
            v = rng.uniform(0.1, 0.35) * rng.choice((1, 1, 1, -1))
            d = min(rng.uniform(0.2, 0.6), B2_TRAVEL_M - travelled)
            dur = d / abs(v)
            w = 0.0
            if kind == "arc":
                R = rng.uniform(0.3, 1.5) * rng.choice((1, -1))
                w = v / R
            segs.append(((v - w * track / 2) / r, (v + w * track / 2) / r, dur))
            travelled += d
        elif kind == "pivot":
            s = rng.uniform(3.0, 6.0) * rng.choice((1, -1))
            if abs(abs(s) - CAL_WHEEL_RAD_S) < 0.25:
                s = math.copysign(abs(s) + 0.5, s)
            segs.append((-s, s, rng.uniform(0.3, 1.2)))
        else:
            segs.append((0.0, 0.0, rng.uniform(0.2, 0.8)))
    segs.append((0.0, 0.0, 1.0))           # end at rest
    return segs


class WheelReference:
    """Integrates the encoder wheels' true angles every physics step (B2's
    reference under amendment 7)."""

    def __init__(self, body, scrub: float):
        self.r, self.track = body.geo.wheel_r, body.geo.track * scrub
        self.L, self.R = body.encoder_wheels
        x, y, yaw = body.pose_world()
        self.x, self.y, self.yaw = x, y, yaw
        a = body.wheel_angles()
        self.al, self.ar = a[self.L], a[self.R]

    def __call__(self, body):
        q = body.d.qpos
        al, ar = q[body.wheel_qadr[self.L]], q[body.wheel_qadr[self.R]]
        dl, dr = (al - self.al) * self.r, (ar - self.ar) * self.r
        self.al, self.ar = al, ar
        ds, dyaw = (dl + dr) / 2, (dr - dl) / self.track
        mid = self.yaw + dyaw / 2
        self.x += ds * math.cos(mid)
        self.y += ds * math.sin(mid)
        self.yaw += dyaw


def wrap(a: float) -> float:
    return math.atan2(math.sin(a), math.cos(a))


def run_sequence(segs, params, scrub=1.0, hasher=None):
    body = MujocoBody(None, params=params)
    ref = WheelReference(body, scrub)
    ref.start = body.pose_world()

    def each(b):
        ref(b)
        if hasher is not None and b._step_count % b._steps_per_loop == 0:
            hasher.update(b.state_bytes())
    for left, right, dur in segs:
        body.set_wheel_velocity(left, right)
        body.advance(dur, each_step=each)
    return body, ref


def mock_end_pose(segs, start):
    """MockRobot's end pose under the same setpoints (information only), in
    the world frame, from `start` (world x, y, yaw)."""
    from sim.grid_world import GridWorld, Heading, OUTLINE_CELL_M
    from sim.mock_robot import MockRobot
    n = 81
    layout = ["#" * n] + ["#" + "." * (n - 2) + "#" for _ in range(n - 2)] + ["#" * n]
    w = GridWorld(layout=layout, rooms={}, objects={}, robot_x=n // 2, robot_y=n // 2,
                  heading=Heading.E)
    rb = MockRobot(w, render=False)
    gx0, gy0, th0 = w.x, w.y, w.theta
    for left, right, dur in segs:
        rb.set_wheel_velocity(left, right)
        rb.step(dur)
    # the grid frame (y down, theta clockwise) relative to its start, rotated onto `start`
    dx, dy = (w.x - gx0) * OUTLINE_CELL_M, -(w.y - gy0) * OUTLINE_CELL_M
    dyaw = -(w.theta - th0)
    x0, y0, yaw0 = start
    c, s = math.cos(yaw0), math.sin(yaw0)
    return x0 + c * dx - s * dy, y0 + s * dx + c * dy, yaw0 + dyaw


# Everything a bar's numbers depend on, for the clean-tree stamp.
INPUTS = ("sim/mujoco_body", "evaluations/mujoco-3329/B/bars.py", "evaluations/mujoco-3329/B/drive.py",
          "robot/body.py", "bodies/rover/body.yaml", "sim/maps", "sim/grid_world.py", "sim/mock_robot.py",
          "service/slam/src/picar_description/urdf/picar.urdf.xacro", "evaluations/rover-cad-sim/drake")


def provenance() -> dict:
    """The commit a record ran from (`+dirty` when any input differs from
    it, untracked files included) and the environment."""
    import subprocess
    import mujoco
    sha = subprocess.run(["git", "rev-parse", "--short=9", "HEAD"], cwd=ROOT, capture_output=True,
                         text=True, check=True).stdout.strip()
    dirty = subprocess.run(["git", "status", "--porcelain", "--", *INPUTS], cwd=ROOT,
                           capture_output=True, text=True, check=True).stdout.strip()
    return {"_commit": sha + ("+dirty" if dirty else ""),
            "_env": {"mujoco": mujoco.__version__, "python": sys.version.split()[0]},
            "_pid": pid_stamp()}


def pid_stamp(params=None) -> dict:
    """3.409: the speed-PID gains a record ran on, read from the params the
    run builds (3.329's kp 200 records stamped none)."""
    from sim.mujoco_body.params import load_params
    m = (params or load_params()).motor
    return {"kp": float(m["pid_kp"]), "ki": float(m["pid_ki"]), "kd": float(m["pid_kd"])}


FROZEN_KP = 200.0     # 3.409: results/ holds the records measured at kp 200, kept as they are


def refuse_frozen(folder, pid) -> None:
    """3.409: never write a record on other gains into the kp 200 folder."""
    if Path(folder).resolve() == (HERE / "results").resolve() and pid["kp"] != FROZEN_KP:
        raise SystemExit(f"{folder} holds the kp {FROZEN_KP:g} records, kept as they are (3.409); "
                         f"this run is on kp {pid['kp']:g}: pass the results-kp20 folder")


# -- the bars ------------------------------------------------------------------

def s1() -> dict:
    body = MujocoBody("scaled_house")
    p0 = body.body_positions()
    worst_move = 0.0
    worst_pen = body.max_penetration()

    def each(b):
        nonlocal worst_move, worst_pen
        if b._step_count % 100 == 0:
            worst_move = max(worst_move, float(np.abs(b.body_positions() - p0).max()))
        worst_pen = max(worst_pen, b.max_penetration())
    body.advance(S1_PARK_S, each_step=each)
    worst_move = max(worst_move, float(np.abs(body.body_positions() - p0).max()))
    return {"park_s": S1_PARK_S, "max_displacement_m": worst_move, "max_penetration_m": worst_pen,
            "bars": {"displacement_le_m": 0.001, "penetration_le_m": 0.002},
            "met": worst_move <= 0.001 and worst_pen <= 0.002}


def fit_scrub(params) -> dict:
    """One calibration pivot at CAL_WHEEL_RAD_S until the true yaw has turned
    CAL_YAW_DEG, then a stop; scrub = the encoder wheels' nominal-track yaw
    over the true yaw (as `bodies/rover/calibration/` fits the car's)."""
    body = MujocoBody(None, params=params)
    ref = WheelReference(body, 1.0)
    yaw0 = body.pose_world()[2]
    turned = 0.0
    last = yaw0
    body.set_wheel_velocity(-CAL_WHEEL_RAD_S, CAL_WHEEL_RAD_S)
    limit = 30.0
    while math.degrees(turned) < CAL_YAW_DEG and body.time < limit:
        body.advance(0.001, each_step=ref)
        yaw = body.pose_world()[2]
        turned += wrap(yaw - last)
        last = yaw
    body.set_wheel_velocity(0.0, 0.0)
    body.advance(1.0, each_step=ref)
    true_yaw = wrap(body.pose_world()[2] - yaw0) % (2 * math.pi)
    kin_yaw = ref.yaw - yaw0
    return {"wheel_rad_s": CAL_WHEEL_RAD_S, "true_yaw_deg": math.degrees(true_yaw),
            "nominal_track_yaw_deg": math.degrees(kin_yaw), "track_scrub": float(kin_yaw / true_yaw),
            "time_s": round(body.time, 3)}


def b2() -> dict:
    params = load_params(tyre__friction=B2_FRICTION)
    cal = fit_scrub(params)
    scrub = cal["track_scrub"]
    from sim.mujoco_body.model import Geometry
    g = Geometry()
    geo_r, geo_t = g.wheel_r, g.track
    rows = []
    for k in range(B2_SEQUENCES):
        seed = B2_SEED0 + k
        segs = sequence(seed, geo_r, geo_t)
        body, ref = run_sequence(segs, params, scrub)
        x, y, yaw = body.pose_world()
        mx, my, myaw = mock_end_pose(segs, ref.start)
        kinds = {"pivot": sum(1 for l, r_, _ in segs if l == -r_ and l != 0),
                 "arc": sum(1 for l, r_, _ in segs if l != r_ and l != -r_),
                 "straight": sum(1 for l, r_, _ in segs if l == r_ and l != 0)}
        radii = [round(geo_t / 2 * (r_ + l) / (r_ - l), 3) for l, r_, _ in segs
                 if l != r_ and l != -r_]
        rows.append({"seed": seed, "segments": len(segs), "kinds": kinds, "arc_radii_m": radii,
                     "pos_err_m": math.hypot(x - ref.x, y - ref.y),
                     "yaw_err_deg": abs(math.degrees(wrap(yaw - ref.yaw))),
                     "mock_pos_err_m": math.hypot(x - mx, y - my),
                     "mock_yaw_err_deg": abs(math.degrees(wrap(yaw - myaw)))})
    def within(r):
        return r["pos_err_m"] <= 0.02 and r["yaw_err_deg"] <= 2.0
    ok = [r for r in rows if within(r)]
    by_kind = {}
    for name, pick in (("with_pivots", lambda r: r["kinds"]["pivot"] > 0),
                       ("without_pivots", lambda r: r["kinds"]["pivot"] == 0)):
        sub = [r for r in rows if pick(r)]
        by_kind[name] = {"within": sum(within(r) for r in sub), "of": len(sub)}
    radii = {"failing": sorted(abs(x) for r in rows if not within(r) for x in r["arc_radii_m"]),
             "passing": sorted(abs(x) for r in rows if within(r) for x in r["arc_radii_m"])}
    return {"friction": B2_FRICTION, "calibration": cal, "track_scrub": float(scrub),
            "scrub_finding": bool(scrub > 3.0), "scrub_ge_1": bool(scrub >= 1.0),
            "sequences": rows, "within": len(ok), "of": len(rows), "by_kind": by_kind,
            "arc_radii_m": radii,
            "worst_pos_err_m": max(r["pos_err_m"] for r in rows),
            "worst_yaw_err_deg": max(r["yaw_err_deg"] for r in rows),
            "median_pos_err_m": float(np.median([r["pos_err_m"] for r in rows])),
            "median_yaw_err_deg": float(np.median([r["yaw_err_deg"] for r in rows])),
            "mock_median_pos_err_m": float(np.median([r["mock_pos_err_m"] for r in rows])),
            "mock_median_yaw_err_deg": float(np.median([r["mock_yaw_err_deg"] for r in rows])),
            "bars": {"pos_le_m": 0.02, "yaw_le_deg": 2.0, "of": B2_SEQUENCES},
            "met": bool(len(ok) == len(rows) and scrub >= 1.0)}


def b5() -> dict:
    params = load_params()
    probe = MujocoBody(None, params=params, settle=False)
    segs = sequence(B5_SEED, probe.geo.wheel_r, probe.geo.track)
    digests = []
    for _ in range(B5_RUNS):
        h = hashlib.sha256()
        run_sequence(segs, params, 1.0, hasher=h)
        digests.append(h.hexdigest())
    same = sum(1 for d in digests if d == digests[0])
    return {"runs": B5_RUNS, "seed": B5_SEED, "digest": digests[0], "same": same,
            "met": same == B5_RUNS}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="*", default=["s1", "b2", "b5"])
    ap.add_argument("--out", default=str(HERE / "results"))
    a = ap.parse_args()
    out = Path(a.out)
    refuse_frozen(out, pid_stamp())
    out.mkdir(parents=True, exist_ok=True)
    path = out / "bars.json"
    res = json.loads(path.read_text()) if path.exists() else {}
    for name in a.only:
        t = time.time()
        res[name] = {"s1": s1, "b2": b2, "b5": b5}[name]()
        res[name].update(provenance())
        res[name]["wall_s"] = round(time.time() - t, 1)
        path.write_text(json.dumps(res, indent=1) + "\n")
        r = res[name]
        print(name, "met" if r["met"] else "NOT MET",
              {k: v for k, v in r.items() if k not in ("sequences",)})


if __name__ == "__main__":
    main()
