# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.413.A: which rule moved the survey pins at the 5 cm stop distance.

`tests/survey_sweep.py`'s 9 surveys, in process, one rule changed at a time.
The labeller only watches, so one survey drives both label modes. No model is
called: the simulator's `room` answers.

    python evaluations/survey-pins-3413/ablate.py OUT.jsonl ARM[,ARM...] [--tree=DIR]

Arms: `shipped` (5 cm) | `full20` (20 cm) | `leave20` (the goal clearance alone as at 20 cm) |
`brake20` (everything but the goal clearance at 20 cm) | `leave20_nosmall`
(leave20, the small-room goal off) | `shipped_noback` (no back-off after an
"unknown" room); `walk_` before one drives cell by cell (`WalkingNav`) where
`FakeNav` jumps. `--tree` runs another checkout's code.
"""
import collections
import json
import logging
import os
import statistics
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

for _k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_k, "1")
TREE = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--tree=")),
            str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, TREE)

ARMS = {"shipped": (5, None), "full20": (20, None), "leave20": (5, 20), "brake20": (20, 5),
        "leave20_nosmall": (5, 20), "shipped_noback": (5, None)}


def survey(job):
    """Both modes' rows for one survey. One job a process: it patches modules."""
    arm, house, i = job
    logging.disable(logging.CRITICAL)
    from brain import explore, room_labels as rl
    from sim.maps import build_world
    from tests import survey_sweep as sw
    from tests.stop_distance import set_stop
    from tests.test_explore import WalkingNav
    name = arm.removeprefix("walk_")
    stop, leave = ARMS[name]
    set_stop(setattr, stop, leave_cm=leave)
    if name.endswith("nosmall"):
        explore.SMALL_ROOMS = False
    if name.endswith("noback"):
        rl.RoomLabeller._back_off = lambda self: None
    if name != arm:
        sw.FakeNav = WalkingNav
    kept, places = [], {}
    real = sw.MissionRunner

    def runner(*a, **kw):
        r = real(*a, **kw)
        main = r.room_labeller
        rooms = rl.RoomLabeller(main.label_fn, mode="rooms", clock=main.clock, names=main.names)
        observe = main.observe

        def both(m, pose, look, *x, **y):
            rooms.observe(m, pose, look, *x, **y)
            cut = rooms._cut
            c = cut.cell(pose["x_m"], pose["y_m"]) if cut and pose.get("usable") else None
            if c is not None and cut.seg[c] >= 0:
                places[c] = bool(cut.d[c] >= rooms.neck_ratio * cut.peaks[cut.seg[c]])
            return observe(m, pose, look, *x, **y)

        main.observe = both
        kept.append((r, rooms))
        return r

    sw.MissionRunner = runner
    row = sw.run(house, sw.starts(house)[i], mode="spacing", keep=True)
    if row["outcome"] == "exception":
        raise RuntimeError(row["error"])
    r, rooms = kept[0]
    m = r.world.get_map()
    truth = build_world(house)
    kinds = collections.Counter(e["kind"] for e in r.agent.events if e["event"] == "goal_sent")
    same = {"arm": arm, "i": i, "goal_kinds": dict(kinds), "places": len(places),
            "places_inside": sum(places.values())}
    return [{**row, **same, "mode": "spacing"},
            {**row, **same, "mode": "rooms", "label_calls": rooms.calls,
             "seeds": [list(s) for s in rooms.seeds],
             **sw.score_labels(truth, rooms.layer(m), m["width"])}]


def main(argv):
    out, arms = argv[0], argv[1].split(",")
    unknown = [a for a in arms if a.removeprefix("walk_") not in ARMS]
    if unknown:
        sys.exit(f"unknown arm: {', '.join(unknown)}")
    from tests.survey_sweep import HOUSES, STARTS_PER_HOUSE
    jobs = [(a, h, i) for a in arms for h in HOUSES for i in range(STARTS_PER_HOUSE)]
    with ProcessPoolExecutor(min(4, os.cpu_count() or 1), max_tasks_per_child=1) as pool:
        rows = [r for pair in pool.map(survey, jobs) for r in pair]
    with open(out, "w") as f:
        f.writelines(json.dumps(r) + "\n" for r in rows)
    for arm in arms:
        for mode in ("rooms", "spacing"):
            part = [r for r in rows if (r["arm"], r["mode"]) == (arm, mode)]
            calls = [r["label_calls"] for r in part]
            print(f"{arm:18}{mode:8} calls {calls} median {statistics.median(calls)} max {max(calls)}"
                  f" good {sum(v >= 0.95 for r in part for v in r['per_room'].values())}"
                  f" wrong_deep {sum(r['wrong_deep'] for r in part)}"
                  f" exhausted {sum(r['outcome'] == 'exhausted' for r in part)}"
                  f" inside {sum(r['places_inside'] for r in part)}/{sum(r['places'] for r in part)}")


if __name__ == "__main__":
    main([a for a in sys.argv[1:] if not a.startswith("--tree=")])
