# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.329.B-2's bars B1, B3 and B6 on `mode: mujoco` (`MujocoRobot`).

    python evaluations/mujoco-3329/B2/bars.py [--only b1 b3 b6 ...] [--out DIR]

Each bar as the section file states it, run as its log entry of 2026-12-06
("before the recorded runs") says; this script measures and reports against
those numbers, never one it chose:
* B1: the contract suite (`tests/test_robot_contract.py -k mujoco`) and the
  import checks, by pytest; each test's outcome recorded.
* B3: four houses, walls only, 50 seeded poses each; the backend's published
  scan against the grid's at the settled pose, beam by beam, 2 cm.
* B6: scaled_house, 600 s of sim time through the wheel loop's calls, every
  sensor at its rate, the brain's reads at 4 Hz; real-time factor.
Writes bars.json.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import random
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT))

HOUSES = ("starter_house", "scaled_house", "home_first_floor", "complex_house")
B3_POSES = 50
B3_SEED0 = 33292
B3_TOL_M = 0.02
B3_SHARE = 0.95
B6_SIM_S = 600.0
B6_TICK_S = 0.05            # robot/server.py WHEEL_LOOP_INTERVAL_S
B6_BRAIN_S = 0.25           # the brain's tick (4 Hz)
B6_SPEED_M_S = 0.3
B6_SEED = 33296
B6_RTF = 2.0
INPUTS = ("sim/mujoco_body", "robot/factory.py", "robot/safety.py",
          "robot/safety_geometry.py", "robot/safety_hold.py", "robot/lidar_ld19.py",
          "sim/mock_robot.py", "config/robot.yaml", "tests/test_robot_contract.py",
          "tests/test_mujoco_body_3329.py", "evaluations/mujoco-3329/B2/bars.py",
          "evaluations/mujoco-3329/B2/v2_dpad.py", "robot/server.py", "web-twin")


def provenance() -> dict:
    """The commit a record ran from (`+dirty` when an input differs from it,
    untracked files included) and the environment."""
    import mujoco
    sha = subprocess.run(["git", "rev-parse", "--short=9", "HEAD"], cwd=ROOT, capture_output=True,
                         text=True, check=True).stdout.strip()
    dirty = subprocess.run(["git", "status", "--porcelain", "--", *INPUTS], cwd=ROOT,
                           capture_output=True, text=True, check=True).stdout.strip()
    return {"_commit": sha + ("+dirty" if dirty else ""),
            "_env": {"mujoco": mujoco.__version__, "python": sys.version.split()[0],
                     "cpus": os.cpu_count()},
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


# -- B1 ------------------------------------------------------------------------

def b1() -> dict:
    """The contract suite on the mujoco backend and the import checks, by
    pytest (JUnit XML read back, so each test's outcome is recorded)."""
    import tempfile
    import xml.etree.ElementTree as ET
    with tempfile.TemporaryDirectory() as tmp:
        xml = Path(tmp) / "b1.xml"
        subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                        "tests/test_robot_contract.py", "-k", "mujoco",
                        "tests/test_mujoco_body_3329.py::test_only_the_factory_picks_the_body",
                        "tests/test_mujoco_body_3329.py::test_the_suite_needs_no_mujoco",
                        "tests/test_ros_containment.py",
                        f"--junitxml={xml}"], cwd=ROOT, capture_output=True, text=True)
        tests = {}
        for case in ET.parse(xml).getroot().iter("testcase"):
            name = f"{Path(case.get('file') or case.get('classname').replace('.', '/')).stem}::{case.get('name')}"
            kids = {c.tag for c in case}
            outcome = ("failed" if kids & {"failure", "error"} else
                       "xfailed" if any(c.tag == "skipped" and (c.get("type") or "").endswith("xfail")
                                        or "xfail" in (c.get("message") or "") for c in case)
                       else "skipped" if "skipped" in kids else "passed")
            tests[name] = outcome
    contract = {k: v for k, v in tests.items() if "test_robot_contract" in k}
    not_met = sorted(k for k, v in contract.items() if v in ("failed", "xfailed"))
    imports_ok = all(v == "passed" for k, v in tests.items() if "test_robot_contract" not in k)
    # Met only on a run that ran: every contract row accounted for, none
    # failed, at least one passed (review: an all-skipped run is not a pass).
    ran = (len(contract) > 0 and sum(v == "passed" for v in contract.values()) > 0
           and all(v in ("passed", "skipped", "failed", "xfailed") for v in contract.values()))
    return {"met": ran and not not_met and imports_ok, "contract_tests": len(contract),
            "contract_passed": sum(v == "passed" for v in contract.values()),
            "contract_skipped": sorted(k for k, v in contract.items() if v == "skipped"),
            "contract_not_met": not_met, "import_checks_passed": imports_ok, "tests": tests}


# -- B3 ------------------------------------------------------------------------

def _poses(world, n: int, seed: int) -> list:
    """`n` uniform floor points whose grid footprint touches no wall, each
    with a uniform heading (the seeded draw B3 names)."""
    from sim.grid_world import CELL_DOOR, CELL_FLOOR
    rng = random.Random(seed)
    cells = [(x, y) for y, row in enumerate(world.layout) for x, c in enumerate(row)
             if c in (CELL_FLOOR, CELL_DOOR)]
    out = []
    while len(out) < n:
        cx, cy = rng.choice(cells)
        x, y, th = cx + rng.random(), cy + rng.random(), rng.uniform(-math.pi, math.pi)
        world.theta = th
        if not world.footprint_overlaps(x, y, solid=frozenset()):
            out.append((x, y, th))
    return out


def scan_agreement(house: str, poses: int = B3_POSES, seed: int | None = None) -> dict:
    from sim.maps import build_world
    from sim.mock_robot import MockRobot
    from sim.mujoco_body.robot import MujocoRobot
    idx = HOUSES.index(house)
    seed = B3_SEED0 + idx if seed is None else seed
    probe = build_world(house)
    probe.objects = {}
    draws = _poses(probe, poses, seed)
    agree = total = 0
    both_none = one_none = 0
    worst = 0.0
    per_pose = []
    raw_ok = raw_n = 0
    for (x, y, th) in draws:
        w = build_world(house)
        w.objects = {}                     # walls only
        w.x, w.y, w.theta = x, y, th
        bot = MujocoRobot(w, render=False)
        mj = bot.get_scan()["ranges_m"]
        grid = MockRobot.get_scan(bot)["ranges_m"]     # the grid's, at the settled pose
        ok = 0
        for a, b in zip(mj, grid):
            if a is None and b is None:
                ok += 1
                both_none += 1
            elif a is None or b is None:
                one_none += 1
            else:
                worst = max(worst, abs(a - b))
                ok += abs(a - b) <= B3_TOL_M
        agree += ok
        total += len(mj)
        # Information, not the bar: each raw point against the grid's EXACT
        # ray at the point's own bearing from the lidar (no binning, no march).
        ok_raw, n_raw = _raw_agreement(bot)
        raw_ok += ok_raw
        raw_n += n_raw
        per_pose.append(round(ok / len(mj), 4))
    share = agree / total
    return {"house": house, "seed": seed, "poses": poses, "beams": total, "agree": agree,
            "share": round(share, 4), "met": share >= B3_SHARE, "both_no_return": both_none,
            "one_no_return": one_none, "worst_m_both_returned": round(worst, 4),
            "min_pose_share": min(per_pose), "per_pose_share": per_pose,
            "information_raw_points_vs_exact_ray_share": round(raw_ok / raw_n, 4)}


def _raw_agreement(bot) -> tuple:
    """The last revolution's 450 points against `renderer.cast_ray_exact` at
    each point's body bearing, from the lidar (the grid's geometry exactly):
    (within 2 cm or both no return, points)."""
    from sim import renderer
    from sim.mock_robot import DEFAULT_CELL_M, LIDAR_OFFSET_M, LIDAR_RANGE_M
    w = bot.world
    ox = w.x + LIDAR_OFFSET_M / DEFAULT_CELL_M * math.cos(w.theta)
    oy = w.y + LIDAR_OFFSET_M / DEFAULT_CELL_M * math.sin(w.theta)
    reach = LIDAR_RANGE_M / DEFAULT_CELL_M
    ok = 0
    for dev, mm, _t in bot.last_points:
        b = math.radians(dev + bot.lidar_yaw_deg)
        cells = renderer.cast_ray_exact(w.layout, ox, oy, w.theta + b, solid=frozenset(), max_dist=reach)
        g = None if cells >= reach else cells * DEFAULT_CELL_M
        m = mm / 1000.0 if mm else None
        ok += (g is None and m is None) or (g is not None and m is not None and abs(g - m) <= B3_TOL_M)
    return ok, len(bot.last_points)


def b3() -> dict:
    houses = {h: scan_agreement(h) for h in HOUSES}
    return {"met": all(r["met"] for r in houses.values()), "tol_m": B3_TOL_M, "share_bar": B3_SHARE,
            "houses": houses}


# -- B6 ------------------------------------------------------------------------

def survey_rtf(sim_s: float = B6_SIM_S, seed: int = B6_SEED, house: str = "scaled_house",
               on_tick=None, visuals: bool = False) -> dict:
    """The wheel loop's per-tick calls, the brain's 4 Hz reads, a seeded
    wander; wall time against sim time. `on_tick(bot, i, vetted_reason)`
    (the video's) runs after each tick, outside the timed part's purpose."""
    from robot.factory import load_config
    from robot.safety import SafetyController
    from sim.maps import build_world
    from sim.mujoco_body.robot import MujocoRobot
    cfg = load_config()
    sc = cfg.get("safety", {})
    rng = random.Random(seed)
    build_t = time.perf_counter()
    bot = MujocoRobot(build_world(house), visuals=visuals)
    build_s = time.perf_counter() - build_t
    safety = SafetyController(bot, min_distance_cm=float(sc.get("min_distance_cm", 20.0)),
                              body=bot.describe())
    v = B6_SPEED_M_S / bot.wheel_r
    ticks = int(round(sim_s / B6_TICK_S))
    brain_every = int(round(B6_BRAIN_S / B6_TICK_S))
    pivot_left = 0
    clamps = pivots = 0
    tick_ms = []
    bot.set_wheel_velocity(v, v)
    t_start = time.perf_counter()
    for i in range(ticks):
        t0 = time.perf_counter()
        # The wheel loop's tick (robot/server.py wheel_loop), as it calls the body.
        w = bot.get_wheel_state()
        left, right = w["left"]["velocity_rad_s"], w["right"]["velocity_rad_s"]
        if left == 0 and right == 0:
            bot.pass_time(B6_TICK_S)
        else:
            nl, nr, reason = safety.vet_wheel_velocity(left, right, revet=True)
            if (nl, nr) != (left, right):
                bot.set_wheel_velocity(nl, nr)
            if reason and not (nl or nr):
                clamps += 1
            bot.advance(B6_TICK_S)
        # The brain's reads at its tick.
        if i % brain_every == 0:
            bot.get_camera_frame()
            bot.get_odometry()
            bot.get_attitude()
            bot.get_depth_grid()
        # The wander: ahead until the vet stops it, then a seeded pivot.
        if pivot_left > 0:
            pivot_left -= 1
            if pivot_left == 0:
                bot.set_wheel_velocity(v, v)
        else:
            w = bot.get_wheel_state()
            if w["left"]["velocity_rad_s"] == 0 and w["right"]["velocity_rad_s"] == 0:
                side = rng.choice((-1.0, 1.0))
                bot.set_wheel_velocity(side * v, -side * v)
                pivot_left = rng.randint(10, 40)
                pivots += 1
        tick_ms.append((time.perf_counter() - t0) * 1000.0)
        if on_tick is not None:
            on_tick(bot, i, clamps, pivots)
    wall = time.perf_counter() - t_start
    tick_ms.sort()
    gx, gy, _ = bot.body.pose_grid()
    return {"house": house, "sim_s": sim_s, "wall_s": round(wall, 2), "rtf": round(sim_s / wall, 2),
            "met": sim_s / wall >= B6_RTF, "build_s": round(build_s, 2), "ticks": ticks,
            "tick_ms_p50": round(tick_ms[len(tick_ms) // 2], 2),
            "tick_ms_p99": round(tick_ms[int(len(tick_ms) * 0.99)], 2),
            "tick_ms_max": round(tick_ms[-1], 2), "vet_stops": clamps, "pivots": pivots,
            "path_m": bot.get_odometry()["distance_m"], "end_cell": [int(gx), int(gy)],
            "seed": seed}


def physics_only_rtf(sim_s: float = 60.0) -> dict:
    """Information: the body standing, its sensors cast every step, no vet
    and no brain reads."""
    from sim.maps import build_world
    from sim.mujoco_body.robot import MujocoRobot
    bot = MujocoRobot(build_world("scaled_house"), render=False)
    t = time.perf_counter()
    for _ in range(int(round(sim_s / B6_TICK_S))):
        bot.advance(B6_TICK_S)
    wall = time.perf_counter() - t
    return {"sim_s": sim_s, "wall_s": round(wall, 2), "rtf": round(sim_s / wall, 2)}


def b6() -> dict:
    r = survey_rtf()
    r["information_physics_and_sensors_only"] = physics_only_rtf()
    return r


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="*", default=["b1", "b3", "b6"])
    ap.add_argument("--out", default=str(HERE / "results"))
    a = ap.parse_args()
    out = Path(a.out)
    refuse_frozen(out, pid_stamp())
    out.mkdir(parents=True, exist_ok=True)
    path = out / "bars.json"
    res = json.loads(path.read_text()) if path.exists() else {}
    for name in a.only:
        t = time.time()
        res[name] = {"b1": b1, "b3": b3, "b6": b6}[name]()
        res[name].update(provenance())
        res[name]["wall_clock_s"] = round(time.time() - t, 1)
        path.write_text(json.dumps(res, indent=1) + "\n")
        r = res[name]
        print(name, "met" if r["met"] else "NOT MET",
              {k: v for k, v in r.items() if k not in ("tests", "houses", "per_pose_share")})
        if name == "b3":
            for h, hr in r["houses"].items():
                print("  ", h, {k: v for k, v in hr.items() if k != "per_pose_share"})


if __name__ == "__main__":
    main()
