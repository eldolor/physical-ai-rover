# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.438 bar 2: every run of the ground-truth sweeps, one JSON row each, so a
before and an after compare row for row and not only by a digest.

    python evaluations/safety-split-3438/rows.py <out dir> [part ...]
    diff -r <before dir> <after dir>

Run from the repo root of the tree being measured. Simulator, in process.

  foot         fs.sweep(3 houses, 40 starts, seed 0) and fs.pivot_sweep(3
               houses, 100 starts, seed 0): 3.278's sweep, instant sensing
  foot_lidar   the same two at 1 and 4 starts a house on the D500's real timing:
               the aged arc of the pivot rows and `_aged()`
  verbs        tests/verb_sweep.py, straight and turn, its defaults
  corner       tests/corner_reverse_sweep.py, 40 seeds straight in, 40 a person's
               run-in with explore's creep after: line-ups, legs, retrace
  drops        tests/drop_sweep.py: 60 approaches, 60 turns
  strip        tests/blind_strip_sweep.py with the memory ON (off by default),
               8 starts of 4 kinds: the corridor and pivot rules' other reader
  hold         the band hold ON (ROBOT_BAND_HOLD=1), phantoms on and off, over
               clutter: every forward clearance, the pose after each verb, and
               the hold's own counters. The other parts never build the hold.

Writes <part>.jsonl and prints its row count and sha256. Which tree it measured
goes to <out dir>.tree.json, beside the directory, so `diff -r` compares rows
only. Refuses a directory that already holds rows, and a robot.safety that is
not this tree's. Exits 1 if the hold part passed no zone or never voided."""
import hashlib
import itertools
import json
import logging
import multiprocessing as mp
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))
for name in ("ROBOT_BAND_HOLD", "SIM_DEPTH_PHANTOM"):
    os.environ.pop(name, None)
logging.disable(logging.CRITICAL)

HOUSES = ("starter_house", "scaled_house", "home_first_floor")


def _job(job):
    """One job on a clock that only moves when it is read, 5 ms a time. The
    retrace track's ages are wall-clock seconds and reach the refusal text, so
    on the real clock two runs of the same code differ ("oldest 0.1s", then
    "0s"). Set on the `time` module itself: every module reads the same one,
    and one read more or fewer after the split shows in the rows."""
    import time
    kind, args = job
    for name in ("ROBOT_BAND_HOLD", "SIM_DEPTH_PHANTOM"):     # `_hold()` sets them in this worker
        os.environ.pop(name, None)
    real, ticks = time.monotonic, itertools.count()
    time.monotonic = lambda: 1000.0 + 0.005 * next(ticks)
    try:
        return globals()["_" + kind](*args)
    finally:
        time.monotonic = real


def _fs(house, lidar):
    from tests import footprint_sweep as fs
    return fs.sweep((house,), 1 if lidar else 40, 0, lidar=lidar)


def _pivot(house, lidar):
    from tests import footprint_sweep as fs
    return fs.pivot_sweep((house,), 4 if lidar else 100, 0, lidar=lidar)


def _verb(which):
    from tests import verb_sweep as vs
    return getattr(vs, which)()


def _corner(seed, approach):
    from tests import corner_reverse_sweep as cr
    return [cr.run(seed, approach, creep=approach == "dpad")]


def _strip(kind, speed, start):
    from tests import blind_strip_sweep as bs
    return [bs.run("MEM", 5.0, kind, speed, *start)]


def _drop(which, args):
    from tests import drop_sweep as ds
    return [getattr(ds, which)(args)]


def _hold(phantom, seed):
    import random
    os.environ["ROBOT_BAND_HOLD"] = "1"
    os.environ.pop("SIM_DEPTH_PHANTOM", None)
    if phantom:
        os.environ["SIM_DEPTH_PHANTOM"] = phantom
    from tests.test_band_hold_3252 import _agent, _forward
    rng = random.Random(seed)
    objects = {(rng.randrange(7, 17), 3): "sock", (rng.randrange(7, 17), rng.choice((2, 4))): "box"}
    agent, world, robot = _agent(objects=objects, heights={"box": 0.05, "sock": 0.03})
    safety, seen = agent.safety, []
    real = safety.forward_clearance

    def fc(grid=None):
        out = real(grid)
        seen.append(out)
        return out
    safety.forward_clearance = fc
    rows = []
    for k in range(40):
        speed = 5 if k % 5 == 0 else rng.choice((20, 35, 50))
        seen.clear()
        if k % 13 == 12:
            try:
                safety.check_and_execute(rng.choice(("REVERSE", "LEFT", "RIGHT")), speed=40)
                ok = True
            except Exception as e:  # noqa: BLE001 -- a refusal is an answer
                ok = str(e)
        else:
            ok = bool(_forward(agent, robot, speed))
        hold = safety._band_hold
        rows.append({"phantom": phantom, "seed": seed, "k": k, "ok": ok, "seen": list(seen),
                     "pose": [world.x, world.y, world.theta], "passed": hold.passed,
                     "voids": dict(hold.voids), "frames": len(hold._frames)})
    return rows


def jobs(part):
    if part in ("foot", "foot_lidar"):
        lidar = part == "foot_lidar"
        return [(k, (h, lidar)) for k in ("fs", "pivot") for h in HOUSES]
    if part == "verbs":
        return [("verb", ("straight_sweep",)), ("verb", ("turn_sweep",))]
    if part == "corner":
        return [("corner", (s, a)) for a in ("straight", "dpad") for s in range(40)]
    if part == "strip":
        from tests import blind_strip_sweep as bs
        return [("strip", (k, v, s)) for k, v in (("approach", 25), ("pivot", 25),
                                                  ("approach-wheels", 25), ("pivot-wheels", 25))
                for s in bs.starts(k, 3438, 8)]
    if part == "drops":
        from tests import drop_sweep as ds
        return ([("drop", ("approach_run", (*a, 0.2, k % 2 == 1, True)))
                 for k, a in enumerate(ds.approach_placements(60))]
                + [("drop", ("turn_run", a)) for a in ds.turn_args(60)[:60]])
    if part == "hold":
        return [("hold", (p, s)) for p in (None, "0.6") for s in range(12)]
    raise SystemExit(f"unknown part {part}")


def tree() -> dict:
    """What was measured: the module that was loaded, the commit and the text."""
    import robot.safety
    loaded = Path(robot.safety.__file__).resolve()
    if loaded != (Path.cwd() / "robot/safety.py").resolve():
        raise SystemExit(f"robot.safety is {loaded}, not this tree's")

    def git(*a):
        return subprocess.run(["git", *a], capture_output=True, text=True, check=True).stdout.strip()
    return {"robot.safety": str(loaded), "commit": git("rev-parse", "HEAD"),
            "changed": git("status", "--porcelain", "--", "robot", "sim", "tests", "brain", "control",
                           "config", "world", "bodies"),
            "sha256": {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                       for p in sorted(Path("robot").glob("safety*.py"))}}


def main():
    out = Path(sys.argv[1])
    if out.exists() and any(out.glob("*.jsonl")):
        raise SystemExit(f"{out} already holds rows: name a new directory")
    out.mkdir(parents=True, exist_ok=True)
    Path(f"{out}.tree.json").write_text(json.dumps(tree(), indent=1) + "\n")
    bad = 0
    with mp.get_context("spawn").Pool(int(os.environ.get("ROWS_WORKERS", os.cpu_count() or 1))) as pool:
        for part in sys.argv[2:] or ["foot", "foot_lidar", "verbs", "corner", "drops", "strip", "hold"]:
            rows = [r for rs in pool.imap(_job, jobs(part), chunksize=1) for r in rs]
            text = "".join(json.dumps(r, sort_keys=True, default=repr) + "\n" for r in rows)
            (out / f"{part}.jsonl").write_text(text)
            print(f"{part:11s} {len(rows):6d} rows  {hashlib.sha256(text.encode()).hexdigest()}",
                  flush=True)
            if part == "hold":
                last = [r for r in rows if r["k"] == 39]        # each run's counters at its end
                passed, voids = sum(r["passed"] for r in last), sum(sum(r["voids"].values()) for r in last)
                bad = not (passed and voids)
                print(f"hold judged: {passed} zones passed, {voids} voids: {'FAIL' if bad else 'PASS'}")
    return int(bad)


if __name__ == "__main__":
    raise SystemExit(main())
