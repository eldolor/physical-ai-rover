# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/arrival-3374/pair.py

3.374.C's fix, bars F2 and F3: the same missions on the commit before the
fix and on the fix. Each row carries `held_turns` (turns that ended
`stalled` under 0.5 deg, counted at the safety layer, so the fix cannot
change what is counted) and `path` (a hash over every tick's pose and what
explore did, to the first arrived frame).

    python evaluations/arrival-3374/pair.py run SET DIR      # writes DIR/<file>.jsonl
    python evaluations/arrival-3374/pair.py compare BASE_DIR FIX_DIR

SET: arms (five of `sweep.py`'s arms, 275 missions), one of them by name
(A3-graze ...), houses (200 finds, 3.66's sweep) or surveys (18 surveys of
the named houses and 100 of ProcTHOR's, 3.70's sweep). The second hundred
houses and the ProcTHOR surveys have low things on the floor (3.237.A's
scatter): in a house with none, nothing can hold a turn unseen. Records only.
"""

import hashlib
import json
import math
import os
import sys
from multiprocessing import Pool
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
ARMS = {"A0-tall": ("A0", "tall"), "A2-graze": ("A2", "graze"), "A2-low": ("A2", "low"),
        "A3-graze": ("A3", "graze"), "A3-low": ("A3", "low")}
HOUSES = ((0, 100, False), (200, 300, True))    # of `usable()`; True: low things scattered
ROOM_GOOD = 0.95                        # 3.70 S2's bar for a room labeled
COUNTS = {**dict.fromkeys(ARMS, 55), "houses": 200, "surveys": 118}
HELD_DEG = 0.5                          # robot/safety.py's VERB_MIN_TURN_DEG
# Not compared. `wall_s` is wall time; an arm's `sim_s` moves by up to 0.4 s
# from run to run on the same code, after the arrival (step C's diagnosis).
LOOSE = {"wall_s"}
LOOSE_ARM = LOOSE | {"sim_s"}


def _sweep():
    import importlib.util
    if "sweep3374" not in sys.modules:
        spec = importlib.util.spec_from_file_location("sweep3374", Path(__file__).with_name("sweep.py"))
        mod = importlib.util.module_from_spec(spec)
        sys.modules["sweep3374"] = mod
        spec.loader.exec_module(mod)
    return sys.modules["sweep3374"]


class Watch:
    """Counts held turns and hashes the path, on the classes (one job a
    process). Reads the world's own heading: no sensor is read, so no seeded
    draw moves."""

    def __init__(self):
        self.held, self.ticks, self.done, self.hash = 0, 0, False, hashlib.sha256()

    def install(self):
        from brain.explore import ExploreAgent
        from robot.safety import SafetyController
        execute, choose, watch = SafetyController.check_and_execute, ExploreAgent._choose_tick, self

        def checked(safety, action, **kw):
            world = safety.robot.world
            h0 = world.heading_deg
            out = execute(safety, action, **kw)
            if (action in ("LEFT", "RIGHT") and isinstance(out, dict)
                    and out.get("stopped_short") == "stalled"
                    and abs((world.heading_deg - h0 + 180.0) % 360.0 - 180.0) < HELD_DEG):
                watch.held += 1
            return out

        def chosen(agent, frame, scene):
            world = agent.robot.world
            pose = (round(world.x, 6), round(world.y, 6), round(math.degrees(world.theta) % 360.0, 4))
            out = choose(agent, frame, scene)
            if not watch.done:
                watch.ticks += 1
                watch.hash.update(repr((pose, out[0], bool(out[1]))).encode())
                watch.done = (scene.get("_arrival") or {}).get("state") == "arrived"
            return out
        SafetyController.check_and_execute = checked
        ExploreAgent._choose_tick = chosen
        return self


def scatter(house, low):
    """Set `SIM_LOW_SCATTER` for this job: 8 low things, or as many of 8, 4
    or 2 as the house has room for; none when `low` is False."""
    from sim.maps import build_world
    for n in (8, 4, 2) if low else ():
        os.environ["SIM_LOW_SCATTER"] = f"{n}:0"
        try:
            build_world(house)
            return n
        except ValueError:          # not that many free cells
            continue
    os.environ.pop("SIM_LOW_SCATTER", None)
    return 0


def job(task):
    kind, args = task
    if kind == "houses":
        from tests.procthor_sweep import run_house
        index, low = args
        watch, laid = Watch().install(), scatter(f"procthor:val:{index}", low)
        row = {"key": f"house {index}", "scatter": laid, **run_house(index)}
    elif kind == "surveys":
        from tests import survey_sweep
        house, start, mode, low = args
        watch, laid = Watch().install(), scatter(house, low)
        row = {"key": f"survey {house} {start[2] if start else ''} {mode}", "scatter": laid,
               **survey_sweep.run(house, start, mode=mode)}
    else:
        sweep = _sweep()
        watch = Watch().install()
        row = {"key": " ".join(map(str, args)), **sweep.run(args)}
    return {**row, "held_turns": watch.held, "path": watch.hash.hexdigest()[:16],
            "path_ticks": watch.ticks}


def tasks(name):
    if name in ARMS:
        return [(name, t) for t in _sweep().tasks(*ARMS[name])]
    from sim.maps.procthor import usable
    if name == "houses":
        return [("houses", (i, low)) for a, b, low in HOUSES for i in usable()[a:b]]
    from tests import survey_sweep as sw
    return ([("surveys", (h, st, mode, False)) for mode in ("rooms", "spacing")
             for h in sw.HOUSES for st in sw.starts(h)]
            + [("surveys", (f"procthor:val:{i}", None, "spacing", True)) for i in usable()[200:300]])


def run(name, base):
    names = list(ARMS) if name == "arms" else [name]
    if any(n not in COUNTS for n in names):
        raise SystemExit(f"SET must be arms or one of {', '.join(COUNTS)}")
    for n in names:                     # recorded rows are never written over
        if (base / f"{n}.jsonl").exists():
            raise SystemExit(f"{base / n}.jsonl exists; move it first")
    base.mkdir(parents=True, exist_ok=True)
    for n in names:
        with Pool(_sweep().WORKERS, maxtasksperchild=1) as pool, (base / f"{n}.jsonl").open("w") as f:
            for row in pool.imap_unordered(job, tasks(n)):
                f.write(json.dumps(row) + "\n")
                f.flush()
                print(n, row["key"], row.get("outcome"), "held", row["held_turns"],
                      row.get("error") or "", file=sys.stderr, flush=True)


def compare(base, fix):
    """F2 and F3 over the rows of both sides, by set. A set that is short, or
    a row that errored on either side, reads None: not met."""
    out, whole = {}, True
    clean_differ, finds_lost, rooms_lost, ends_lost, capped = [], [], [], [], []
    for name, n in COUNTS.items():
        a, b = ({r["key"]: r for r in side.get(name) or []} for side in (base, fix))
        whole &= len(a) == len(b) == n and a.keys() == b.keys() and not any(
            r.get("error") or r.get("outcome") == "exception" for r in (*a.values(), *b.values()))
        both = sorted(a.keys() & b.keys())
        loose = LOOSE_ARM if name in ARMS else LOOSE
        for k in both:
            # The class is read off the base run: no held turn there.
            if a[k]["held_turns"] == 0 and any(
                    a[k].get(f) != b[k].get(f) for f in (a[k].keys() | b[k].keys()) - loose):
                clean_differ.append(k)
            if a[k].get("outcome") == "found" != b[k].get("outcome"):
                finds_lost.append(k)
            if b[k].get("capped"):
                capped.append(k)
            if name == "surveys":
                if a[k].get("outcome") == "exhausted" != b[k].get("outcome"):
                    ends_lost.append(k)
                rooms_lost += [f"{k}: {room}" for room, share in (a[k].get("per_room") or {}).items()
                               if share >= ROOM_GOOD > (b[k].get("per_room") or {}).get(room, 0.0)]
                if (b[k].get("coverage") or 0.0) < (a[k].get("coverage") or 0.0):
                    rooms_lost.append(f"{k}: coverage")
        out[name] = {"n": [len(a), len(b)], "held_missions": sum(r["held_turns"] > 0 for r in a.values()),
                     "clean": sum(a[k]["held_turns"] == 0 for k in both),
                     "found": [sum(r.get("outcome") == "found" for r in s.values()) for s in (a, b)]}
    return {"sets": out, "whole": whole,
            "F2": (not clean_differ) if whole else None,
            "F3": (not (finds_lost or rooms_lost or ends_lost)) if whole else None,
            "clean_differ": clean_differ, "finds_lost": finds_lost, "rooms_lost": rooms_lost,
            "surveys_not_exhausted": ends_lost, "capped_after": capped}


def rows(base):
    return {n: [json.loads(line) for line in (base / f"{n}.jsonl").open()]
            for n in COUNTS if (base / f"{n}.jsonl").exists()}


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "run":
        run(sys.argv[2], Path(sys.argv[3]))
    elif len(sys.argv) == 4 and sys.argv[1] == "compare":
        print(json.dumps(compare(rows(Path(sys.argv[2])), rows(Path(sys.argv[3]))), indent=1))
    else:
        raise SystemExit(__doc__)
