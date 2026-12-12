# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/clutter-3369/g5_gym.py

3.369.A, G5 (`docs/plans/ros-alignment/3.369-clutter-threader.md`,
amendment 1): with the honesty knobs on, today's explore (`dev`) on the gym
layout fails as the gym did: more than 2 hazards per dumbbell, and at least
half its blocked steps explore's own refusal.

The world is G4's layout (`sim.clutter.layout.gym_1209()`) drawn into the
grid world, with `sim.clutter.honesty.ON` applied (start k seeds the pitch
error and the dropped commands with k). The mission is 3.358.A's sweep
(`evaluations/hazard-course-3358/sweep.py`: its 10 starts, explore with
camera hazards, tilt -15 deg, perception's sightings, `found` only from a
confirmed arrival), given this world. Arm `off` runs the same layout with
every knob off, beside it, for comparison only.

Counted here, beside the sweep's own row:
  * each new camera hazard (`HazardList.add` returning True), counted
    against the layout object nearest its point (`RunMeter.hazard`);
  * each explore verb that did not run and was not a wait (a blocked step),
    and `hazard_moves_refused`, explore's own refusals among them.

    python evaluations/clutter-3369/g5_gym.py on off
    python evaluations/clutter-3369/g5_gym.py judge
"""

import importlib.util
import json
import os
import statistics
import sys
from multiprocessing import Pool
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

RESULTS = Path(__file__).with_name("results")
ARMS = ("on", "off")
WORKERS = int(os.environ.get("SWEEP_WORKERS", "4"))
CELL_M = 0.30
G5_PER_DUMBBELL = 2.0          # more than
G5_OWN_SHARE = 0.5             # at least

_COUNT = {"blocked": 0, "why": {}, "hazards": []}
_LAST_WORLD = {}


def _load_3358():
    if "sweep3358" in sys.modules:
        return sys.modules["sweep3358"]
    spec = importlib.util.spec_from_file_location(
        "sweep3358", ROOT / "evaluations" / "hazard-course-3358" / "sweep.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["sweep3358"] = mod
    spec.loader.exec_module(mod)
    return mod


def _hooks():
    """Count blocked verbs and new camera hazards, in this process."""
    from brain import explore, hazards
    if getattr(explore.ExploreAgent, "_g5_hooked", False):
        return
    event = explore.ExploreAgent._event

    def counted_event(self, name, pose=None, **fields):
        if name == "verb" and not fields.get("executed") and not fields.get("waited"):
            _COUNT["blocked"] += 1
            why = str(fields.get("detail", ""))[:48]
            _COUNT["why"][why] = _COUNT["why"].get(why, 0) + 1
        return event(self, name, pose, **fields)
    explore.ExploreAgent._event = counted_event
    explore.ExploreAgent._g5_hooked = True
    add = hazards.HazardList.add

    def counted_add(self, x, y, now, source, *a, **kw):
        new = add(self, x, y, now, source, *a, **kw)
        if new and source == "camera":
            _COUNT["hazards"].append((x, y))
        return new
    hazards.HazardList.add = counted_add


def world_for_arm(arm):
    def world_for(k):
        from sim.clutter.honesty import OFF, ON
        from sim.clutter.layout import gym_1209, to_grid_world
        for var in ("SIM_LIDAR_GRAZE", "SIM_FLOOR_RANGE_SIGMA", "SIM_LOW_SCATTER", "SIM_START_TURN_DEG"):
            os.environ.pop(var, None)
        lay = gym_1209()
        world = to_grid_world(lay)
        (ON if arm == "on" else OFF).apply(world, lay, seed=k)
        if world.camera_range_error is None:
            # The sweep reads the cast counters; an off arm casts nothing.
            from sim.grid_world import CameraRangeError
            world.camera_range_error = CameraRangeError((), pitch_sigma_deg=0.0)
        world.map_name = "gym-1209"
        _LAST_WORLD["w"] = world
        return world
    return world_for


def job(args):
    arm, k, x, y, heading = args
    from sim.clutter.layout import gym_1209
    from sim.clutter.metrics import RunMeter
    s58 = _load_3358()
    _hooks()
    s58.world_for = world_for_arm(arm)
    _COUNT["blocked"] = 0
    _COUNT["why"] = {}
    _COUNT["hazards"] = []
    row = s58.run((arm, k, x, y, heading))
    meter = RunMeter(gym_1209())
    for hx, hy in _COUNT["hazards"]:
        meter.hazard(hx - CELL_M, hy - CELL_M)      # the house frame has the wall cell
    row["blocked_verbs"] = _COUNT["blocked"]
    row["blocked_why"] = dict(sorted(_COUNT["why"].items(), key=lambda kv: -kv[1]))
    drop = getattr(_LAST_WORLD.get("w"), "command_drop", None)
    row["dropped_windows"] = drop.dropped_windows if drop is not None else 0
    row["hazards_by"] = dict(sorted(meter.hazards_by.items()))
    print(f"{arm} k={k} {row.get('outcome')!s:12} hazards {row.get('camera_hazards')} "
          f"{row['hazards_by']} refused {row.get('hazard_moves_refused')}/{row['blocked_verbs']} "
          f"{row.get('error') or ''}{row.get('wall_s')} s", file=sys.stderr, flush=True)
    return row


def run_arm(arm):
    s58 = _load_3358()
    RESULTS.mkdir(exist_ok=True)
    tasks = [(arm, k, x, y, h) for k, x, y, h in s58.starts()]
    with Pool(WORKERS, maxtasksperchild=1) as pool:
        rows = sorted(pool.map(job, tasks), key=lambda r: r["k"])
    path = RESULTS / f"g5-{arm}.jsonl"
    with path.open("w") as f:
        for r in rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    return path


def per_dumbbell(row) -> tuple:
    """(hazards per dumbbell that got one, per all four)."""
    dumb = {k: v for k, v in row.get("hazards_by", {}).items() if k.startswith("dumbbell")}
    h = sum(dumb.values())
    marked = sum(1 for v in dumb.values() if v)
    return (h / marked if marked else 0.0), h / 4.0


def stats(rows) -> tuple:
    ok = [r for r in rows if not r.get("error")]
    ratios = [per_dumbbell(r) for r in ok]
    refused = sum(r.get("hazard_moves_refused") or 0 for r in ok)
    blocked = sum(r.get("blocked_verbs") or 0 for r in ok)
    out = {
        "n": len(rows), "errors": len(rows) - len(ok),
        "outcomes": {o: sum(1 for r in ok if str(r["outcome"]) == o)
                     for o in sorted({str(r["outcome"]) for r in ok})},
        "camera_hazards": [r.get("camera_hazards") for r in ok],
        "per_marked_dumbbell": [round(a, 2) for a, _ in ratios],
        "per_marked_dumbbell_median": round(statistics.median(a for a, _ in ratios), 2) if ratios else None,
        "per_all_four_median": round(statistics.median(b for _, b in ratios), 2) if ratios else None,
        "not_dumbbell_hazards": sum(v for r in ok for k, v in r.get("hazards_by", {}).items()
                                    if not k.startswith("dumbbell")),
        "refused": refused, "blocked": blocked,
        "own_share": round(refused / blocked, 3) if blocked else None,
        "contacts": sum(r.get("low_contacts", 0) + r.get("other_contacts", 0) for r in ok),
    }
    verdict = (not out["errors"] and bool(ratios)
               and out["per_marked_dumbbell_median"] > G5_PER_DUMBBELL
               and out["own_share"] is not None and out["own_share"] >= G5_OWN_SHARE)
    return out, verdict


def judge():
    out = {}
    for arm in ARMS:
        path = RESULTS / f"g5-{arm}.jsonl"
        if path.exists():
            rows = [json.loads(line) for line in path.open() if line.strip()]
            st, v = stats(rows)
            out[arm] = {"stats": st, "G5": v if arm == "on" else None}
    print(json.dumps(out, indent=1))
    return out


if __name__ == "__main__":
    args = sys.argv[1:]
    for arm in [a for a in args if a in ARMS]:
        print(run_arm(arm), file=sys.stderr)
    judge()
