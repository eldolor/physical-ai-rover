# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/low_step_sweep.py

3.230.B's B2 and B3: seeded approaches to one low step, in a bare room, at
a speed and a threshold drawn per approach, and the model's rule checked on
ground truth (the body's pose and the chassis rectangle against the step's
cell), never on what the encoders say.

Each approach: the body starts square or up to 45 degrees off, a small gap
short of the step, a little to one side of its centre line, and is driven
straight at a constant speed by `carry_out_verb()` (the verb loop every
straight verb runs, 3.22) far enough to cross the step's cell and its own
length beyond. Then:

* **The rule.** held iff speed < the step's `hold_below_m_s`.
* **Held** (B2): the chassis never overlaps the step; the encoders advance
  0 mm while held (their total equals the body's true travel); the verb
  ends `stalled` (3.35); a turn on the spot then is not held (it turns the
  whole angle asked).
* **Across** (B2): the chassis overlaps the step and then clears it beyond,
  and the travel from first contact to clear is at most the cell's extent
  along the heading plus the chassis length (one sub-step's slack).
* **The two bodies** (B3): `body="mock"` runs `MockRobot` in process
  (`advance()`); `body="fake"` runs the same body behind `sim/fake_esp32.py`
  on a pty, read by `robot/hardware_robot.py`, on the wall clock -- what
  `SIM_MOTOR_BOARD=fake` runs. The answers must agree.

    python tests/low_step_sweep.py [mock|fake|both] [n] [out.json]
"""

import json
import math
import os
import random
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from robot.interface import carry_out_verb                                  # noqa: E402
from sim.grid_world import FOOTPRINT_HALF_LENGTH, GridWorld                 # noqa: E402
from sim.mock_robot import DEFAULT_CELL_M, WHEEL_RADIUS_M, MockRobot        # noqa: E402

ROOM = ["#" * 14] + ["#" + "." * 12 + "#" for _ in range(12)] + ["#" * 14]
STEP = (6, 6)
STEP_HEIGHT_M = 0.02          # a mat's lip: under the lidar's plane
SPEEDS = (0.05, 0.60)         # m/s, B2
THRESHOLDS = (0.03, 0.30)     # m/s: HOLD_BELOW_M_S's placeholder range
MAX_OFF_DEG = 45.0
AT_THRESHOLD_EVERY = 20       # one approach in 20 drives exactly at its threshold
TURN_DEG = 30.0
# How short of TURN_DEG a turn that ran may end: the verb closes on the
# body's wheel estimate. In process that is exact; through the fake board's
# stock firmware it is whole-centimetre odometers (`odl`/`odr`), and a turn
# ended 28.3-29.3 degrees true in the first B3 run (a held turn ends
# `stalled` and near 0, so this cannot pass one).
TURN_SLACK_DEG = {"mock": 0.5, "fake": 3.0}
SLACK_CELLS = 1e-4            # the edges are bisected to 1e-6 of a cell


def approaches(n: int = 200, seed: int = 0) -> list:
    """`n` seeded approaches: dicts of speed, threshold, heading off square,
    lateral offset, gap, slip_low (3.263's slip on or off: a step ignores it)."""
    rng = random.Random(f"low-step-{seed}")
    out = []
    for k in range(n):
        speed = round(rng.uniform(*SPEEDS), 4)
        thr = round(rng.uniform(*THRESHOLDS), 4)
        if k % AT_THRESHOLD_EVERY == AT_THRESHOLD_EVERY - 1:
            thr = speed if speed <= THRESHOLDS[1] else thr
        out.append({"k": k, "speed": speed, "threshold": thr,
                    "off_deg": round(rng.uniform(-MAX_OFF_DEG, MAX_OFF_DEG), 2),
                    "side": round(rng.uniform(-0.2, 0.2), 3),
                    "gap": round(rng.uniform(0.05, 0.25), 3),
                    "slip_low": rng.random() < 0.5,
                    "turn_sign": rng.choice((-1, 1))})
    return out


def _world(a: dict) -> GridWorld:
    w = GridWorld(ROOM, {"r": set()}, objects={STEP: "mat"},
                  object_heights={"mat": STEP_HEIGHT_M})
    theta = math.radians(a["off_deg"])           # 0 is +x, square to the step's west face
    ext = abs(math.cos(theta)) + abs(math.sin(theta))
    cx, cy = STEP[0] + 0.5, STEP[1] + 0.5
    back = ext / 2 + FOOTPRINT_HALF_LENGTH + a["gap"]
    nx, ny = -math.sin(theta), math.cos(theta)
    w.x = cx - math.cos(theta) * back + nx * a["side"]
    w.y = cy - math.sin(theta) * back + ny * a["side"]
    w.theta = theta
    return w


def _overlaps(w: GridWorld) -> bool:
    return w.footprint_overlaps(w.x, w.y, solid=frozenset((STEP,)), walls=False)


def _distance_m(a: dict) -> float:
    theta = math.radians(a["off_deg"])
    ext = abs(math.cos(theta)) + abs(math.sin(theta))
    return (a["gap"] + ext + 2 * FOOTPRINT_HALF_LENGTH + 0.15) * DEFAULT_CELL_M


def _plan(a: dict, target_m: float, wall_clock: bool) -> dict:
    w = a["speed"] / WHEEL_RADIUS_M
    return {"kind": "straight", "left_rad_s": w, "right_rad_s": w,
            "target": target_m, "wall_clock": wall_clock}


def _edge(w: GridWorld, a: tuple, b: tuple, on_at_b: bool) -> tuple:
    """The pose on the segment a -> b (one sub-step, heading fixed) where the
    chassis' overlap with the step changes, to 1e-6 of a cell."""
    lo, hi = 0.0, 1.0
    for _ in range(20):
        mid = (lo + hi) / 2
        p = (a[0] + (b[0] - a[0]) * mid, a[1] + (b[1] - a[1]) * mid)
        if w.footprint_overlaps(p[0], p[1], solid=frozenset((STEP,)), walls=False) == on_at_b:
            hi = mid
        else:
            lo = mid
    return (a[0] + (b[0] - a[0]) * hi, a[1] + (b[1] - a[1]) * hi)


class _Watch:
    """Ground truth at every sub-step's translation (the body's own
    integration grain), the edges found within the sub-step: first contact
    with the step, and the first clear pose after it."""

    def __init__(self, body: MockRobot):
        self.contact, self.cleared, self.ever = None, None, False
        w = body.world
        translate = w.translate

        def watched(cells, solid=None):
            before, was = (w.x, w.y), _overlaps(w)
            got = translate(cells, solid=solid)
            on = _overlaps(w)
            if on and not was and self.contact is None:
                self.contact = _edge(w, before, (w.x, w.y), True)
            if on:
                self.ever = True
            if self.ever and was and not on and self.cleared is None:
                self.cleared = _edge(w, before, (w.x, w.y), False)
            return got
        w.translate = watched


def _turn(robot, sign: int, wall_clock: bool) -> float:
    """A pivot of TURN_DEG on the spot through the verb loop; the degrees the
    body truly turned."""
    body = robot if isinstance(robot, MockRobot) else robot.sensors
    th0 = body.world.theta
    w = 1.2 * 0.172 / 2 / WHEEL_RADIUS_M
    plan = {"kind": "turn", "left_rad_s": -sign * w, "right_rad_s": sign * w,
            "target": TURN_DEG, "wall_clock": wall_clock}
    ended = carry_out_verb(robot, plan)["ended"]
    d = math.degrees(body.world.theta - th0)
    return abs((d + 180.0) % 360.0 - 180.0), ended


def run(a: dict, body: str = "mock") -> dict:
    """One approach; the facts B2 and B3 judge."""
    world = _world(a)
    mock = MockRobot(world, render=False, slip_low=a["slip_low"],
                     low_steps={STEP: a["threshold"]})
    watch = _Watch(mock)
    x0, y0 = world.x, world.y
    board = None
    if body == "fake":
        from robot.hardware_robot import HardwareRobot
        from sim.fake_esp32 import FakeEsp32
        board = FakeEsp32(mock)
        robot = HardwareRobot(board.path, sensors=mock)
        time.sleep(0.2)
    else:
        robot = mock
    try:
        wall = body == "fake"
        enc0 = mock.get_wheel_state()
        left_m = _distance_m(a)
        ends = []
        while left_m > 0.005:
            out = carry_out_verb(robot, _plan(a, left_m, wall))
            ends.append(out["ended"])
            left_m -= out["done"]
            if out["ended"] != "timeout":      # VERB_MAX_S on the wall clock: go on
                break
        if wall:
            time.sleep(0.15)                   # the board's last loop
        enc1 = mock.get_wheel_state()
        r = mock.get_wheel_state()["wheel_radius_m"]
        enc_m = ((enc1["left"]["position_rad"] - enc0["left"]["position_rad"])
                 + (enc1["right"]["position_rad"] - enc0["right"]["position_rad"])) / 2 * r
        true_m = math.hypot(world.x - x0, world.y - y0) * DEFAULT_CELL_M
        held = not watch.ever
        turned, turn_end = _turn(robot, a["turn_sign"], wall) if held else (None, None)
        theta = math.radians(a["off_deg"])
        ext = abs(math.cos(theta)) + abs(math.sin(theta))
        across_cells = (math.hypot(watch.cleared[0] - watch.contact[0],
                                   watch.cleared[1] - watch.contact[1])
                        if watch.cleared and watch.contact else None)
        return {**a, "body": body,
                "expected": "held" if a["speed"] < a["threshold"] else "across",
                "got": "held" if held else ("across" if watch.cleared else "on"),
                "ends": ends,
                "encoder_m": round(enc_m, 5), "true_m": round(true_m, 5),
                "encoder_excess_mm": round((enc_m - true_m) * 1000, 3),
                "turned_deg": None if turned is None else round(turned, 2),
                "turn_ended": turn_end,
                "across_cells": None if across_cells is None else round(across_cells, 4),
                "across_bar_cells": round(ext + 2 * FOOTPRINT_HALF_LENGTH + SLACK_CELLS, 4),
                "step_hold_s": round(mock.step_hold_s, 3),
                "crossings": mock.step_crossings}
    finally:
        if board is not None:
            robot.close()
            board.close()


def agrees(row: dict) -> bool:
    """B2's contract for one approach (and the end 3.35 gives a held push)."""
    if row["got"] != row["expected"]:
        return False
    # The fake board's odometers are whole centimetres (`odl`/`odr`): the
    # body's encoders are read here, exact on both bodies.
    if row["expected"] == "held":
        return (abs(row["encoder_excess_mm"]) < 1e-3 and row["ends"][-1] == "stalled"
                and row["turn_ended"] == "complete"
                and row["turned_deg"] >= TURN_DEG - TURN_SLACK_DEG[row["body"]]
                and row["crossings"] == 0)
    return row["across_cells"] <= row["across_bar_cells"] and row["crossings"] == 1


def sweep(body: str = "mock", n: int = 200, seed: int = 0, workers: int = 1) -> list:
    args = approaches(n, seed)
    if workers > 1:
        from concurrent.futures import ProcessPoolExecutor
        with ProcessPoolExecutor(workers) as ex:
            return list(ex.map(run, args, [body] * len(args)))
    return [run(a, body) for a in args]


def verdict(rows: list) -> dict:
    held = [r for r in rows if r["expected"] == "held"]
    return {"approaches": len(rows), "agree": sum(1 for r in rows if agrees(r)),
            "expected_held": len(held),
            "at_threshold": sum(1 for r in rows if r["speed"] == r["threshold"]),
            "held_encoder_excess_mm_max": max((abs(r["encoder_excess_mm"]) for r in held), default=None),
            "held_turned_deg_min": min((r["turned_deg"] for r in held if r["turned_deg"] is not None),
                                       default=None),
            "held_turn_ends": sorted({r["turn_ended"] for r in held}),
            "held_ends": sorted({r["ends"][-1] for r in held}),
            "across_margin_cells_min": min((r["across_bar_cells"] - r["across_cells"]
                                            for r in rows if r["across_cells"] is not None),
                                           default=None),
            "disagree": [r["k"] for r in rows if not agrees(r)]}


if __name__ == "__main__":
    which = sys.argv[1] if len(sys.argv) > 1 else "both"
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 200
    out = {}
    for body in (("mock", "fake") if which == "both" else (which,)):
        t0 = time.time()
        rows = sweep(body, n, workers=1 if body == "mock" else max(1, (os.cpu_count() or 2) // 2))
        out[body] = {"verdict": verdict(rows), "rows": rows, "wall_s": round(time.time() - t0, 1)}
        print(body, json.dumps(out[body]["verdict"]))
    if "mock" in out and "fake" in out:
        a = {r["k"]: r["got"] for r in out["mock"]["rows"]}
        b = {r["k"]: r for r in out["fake"]["rows"]}
        same = [k for k in a if a[k] == b[k]["got"]]
        out["b3"] = {"same_answer": len(same), "of": len(a),
                     "held_stalled_both": sum(1 for k in a if a[k] == "held"
                                              and b[k]["ends"][-1] == "stalled")}
        print("b3", json.dumps(out["b3"]))
    if len(sys.argv) > 3:
        with open(sys.argv[3], "w") as f:
            json.dump(out, f, indent=1)
