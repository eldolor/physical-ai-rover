# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.438 bar 6: what the split costs the wheel loop's vet.

    python evaluations/safety-split-3438/cost.py <base commit> [--aa]

One process, one thread. The base's `robot/safety.py` (from git, loaded under
another name) and this tree's judge the same scans and wheel commands
(tests/test_pivot_3141.py's `case()`, seed 3438, a fresh scan each so nothing
is answered from the points kept): 400 cases a block, the two sides in turn,
the first of each pair alternating, 60 pairs. That is the scan and the pivot
path. A second set, `band`, is the depth cone, the floor band and the band
hold ON: 60 periods of a drive at a sock with phantoms, every reading the
simulator gave recorded once and played back to both sides, so the block
times the vet and not the simulator's rays. Reported for each: the median
over pairs of (new / base) for a block's time, each side's median per vet.
`--aa` loads the base twice: the harness's own noise. Prints PASS or FAIL
against bar 6 (at most 1.03; --aa within 0.98 to 1.02) and exits 1 on a FAIL.
Refuses a base that is split, and without --aa a tree that is not: either
would time a thing against itself."""
import gc
import importlib.util
import logging
import os
import random
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))
CASES, PAIRS = 400, 60
BAR, AA = 1.03, (0.98, 1.02)
logging.disable(logging.CRITICAL)


def load(text, name):
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / f"{name}.py"
        p.write_text(text)
        spec = importlib.util.spec_from_file_location(name, p)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    return mod


def main():
    import robot.safety as now
    from tests.test_pivot_3141 import Body, case
    text = subprocess.check_output(["git", "show", f"{sys.argv[1]}:robot/safety.py"], text=True)
    if "class _PivotRows" not in text:
        raise SystemExit(f"{sys.argv[1]} is already split: not a base")
    if "--aa" not in sys.argv and now._PivotRows.__module__ != "robot.safety_geometry":
        raise SystemExit("this tree is not split: it would be timed against itself")
    base, bad = load(text, "safety_base"), 0
    new = load(text, "safety_base_again") if "--aa" in sys.argv else now
    rng = random.Random(3438)
    cases = [case(rng) for _ in range(CASES)]
    frames = record()

    def scan(mod):
        rigs = [(mod.SafetyController(Body(r, m, lr)), lr) for r, m, _w, lr in cases]
        t0 = time.perf_counter()
        for ctl, lr in rigs:
            ctl.vet_wheel_velocity(*lr)
        return time.perf_counter() - t0

    def band(mod):
        tape = Tape(frames)
        ctl = mod.SafetyController(tape, 20.0, band_hold=True)
        t0 = time.perf_counter()
        for tape.at in range(len(frames)):
            ctl.vet_wheel_velocity(5.0, 5.0)
        t = time.perf_counter() - t0
        assert ctl._band_hold.passed, "the hold judged nothing"
        return t
    for name, block, n in (("scan", scan, CASES), ("band", band, len(frames))):
        for mod in (base, new):
            block(mod)
        gc.disable()
        times = {"base": [], "new": []}
        for k in range(PAIRS):
            for side in (("base", "new") if k % 2 else ("new", "base")):
                times[side].append(block(base if side == "base" else new))
            gc.collect()
        gc.enable()
        ratio = statistics.median(b / a for a, b in zip(times["base"], times["new"]))
        us = {s: statistics.median(t) / n * 1e6 for s, t in times.items()}
        print(f"{name} {'A/A' if '--aa' in sys.argv else 'new/base'} median ratio {ratio:.4f}; "
              f"median per vet: base {us['base']:.1f} us, new {us['new']:.1f} us", end=": ")
        ok = AA[0] <= ratio <= AA[1] if "--aa" in sys.argv else ratio <= BAR
        print("PASS" if ok else "FAIL")
        bad |= not ok
    return int(bad)


class Tape:
    """A recorded body: the answer each getter gave in the frame `at`."""

    def __init__(self, frames):
        self.frames, self.at = frames, 0

    def __getattr__(self, name):
        if name not in self.frames[0]:
            raise AttributeError(name)
        return lambda *a, **k: self.frames[self.at][name]


def record():
    """60 periods of a creep toward a sock, phantoms on (3.252's harness)."""
    os.environ["SIM_DEPTH_PHANTOM"], os.environ["ROBOT_BAND_HOLD"] = "0.6", "1"
    from tests.test_band_hold_3252 import _agent
    _agent_, world, robot = _agent(objects={(10, 3): "sock"}, heights={"sock": 0.03})
    os.environ.pop("SIM_DEPTH_PHANTOM"), os.environ.pop("ROBOT_BAND_HOLD")
    frames = []
    os.environ["SIM_DEPTH_PHANTOM"] = "0.6"
    for _ in range(60):
        frames.append({"get_depth_grid": robot.get_depth_grid(), "get_scan": robot.get_scan(8.0),
                       "get_wheel_state": robot.get_wheel_state(), "get_odometry": robot.get_odometry(),
                       "get_distance": robot.get_distance(), "describe": robot.describe()})
        robot.set_wheel_velocity(4.0, 4.0)
        robot.advance(0.05)
    os.environ.pop("SIM_DEPTH_PHANTOM")
    return frames


if __name__ == "__main__":
    raise SystemExit(main())
