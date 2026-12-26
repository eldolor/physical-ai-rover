# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.439.A, the maps SLAM really drew: where would explore's approach goal be?

    python evaluations/approach-clearance-3439/slam.py OUT.jsonl [--jobs=4]

Every fourth map snapshot (5 cm cells) the recorded live runs of 3.45, 3.57, 3.67, 3.68
and 3.74 kept in `home_first_floor`, with the pose and the true pose beside it.
At each, for every object the simulator's detector reports with the body turned
to it at the true place, explore's own `_sighting_now` places it and its own
`_approach_point` answers, on that map, from that SLAM pose. Judged on ground
truth, the goal moved by the pose's error at that moment. No mission runs here:
it is the choice a map invites, as `slam-345/goal_sweep.py` measures it.
"""
import glob
import gzip
import json
import logging
import math
import sys
from multiprocessing import Pool
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import measure                                            # noqa: E402

HOUSE = "home_first_floor"
RUNS = [f"evaluations/{d}/*/maps.jsonl.gz" for d in ("slam-345", "slam-357", "slam-367", "slam-368", "floor-374")]
EVERY = 4            # a snapshot each 20 s; the script takes one each 80 s


class _Snapshot:
    def __init__(self, m, pose):
        self.m, self.p = m, pose

    def get_map(self):
        return self.m

    def get_pose(self):
        return self.p


def run(path):
    logging.disable(logging.WARNING)
    from brain.explore import APPROACH_STANDOFF_M, ExploreAgent
    from brain.memory import MissionMemory
    from sim.maps import build_world
    from sim.mock_robot import MockRobot
    out = []
    for i, line in enumerate(gzip.open(path, "rt")):
        if i % EVERY:
            continue
        try:
            s = json.loads(line)
        except json.JSONDecodeError:                      # a run killed mid-write
            continue
        m, pose, true = s.get("map") or {}, s.get("pose") or {}, s.get("truth") or {}
        if not (m.get("usable") and pose.get("usable") and true.get("x_m") is not None):
            continue
        grid = build_world(HOUSE)
        grid.x, grid.y = true["x_m"] / .3, true["y_m"] / .3
        robot = MockRobot(grid, render=False)
        assert not measure.overlap(grid, true["x_m"], true["y_m"], 0.0) or grid._cell(int(grid.x), int(grid.y)) != "#", "not this house"
        seen = set()
        turn = (pose["heading_deg"] - true["heading_deg"] + 180) % 360 - 180      # SLAM's heading error
        ex, ey = pose["x_m"] - true["x_m"], pose["y_m"] - true["y_m"]
        for (cx, cy), name in sorted(grid.objects.items()):
            if math.hypot(cx + .5 - grid.x, cy + .5 - grid.y) > 14:
                continue
            grid.theta = math.atan2(cy + .5 - grid.y, cx + .5 - grid.x)
            here = {**pose, "heading_deg": math.degrees(grid.theta) + 90.0 + turn}
            agent = ExploreAgent(robot, MissionMemory(mission="m", target_object=name), navigator=object(),
                                 clock=lambda: 0.0, world=_Snapshot(m, here))
            at = agent._sighting_now(grid.frame_description())
            if at is None or (d := math.hypot(at[0] - here["x_m"], at[1] - here["y_m"])) <= APPROACH_STANDOFF_M + .05:
                continue
            straight = agent._band_point(here, *at) is None
            x, y = agent._approach_point(here, *at, d)
            if (name, x, y) in seen:                      # the same goal for another cell of the same thing
                continue
            seen.add((name, x, y))
            x, y = x - ex, y - ey
            way = math.atan2(y - true["y_m"], x - true["x_m"])
            face, what = measure.face_cm(grid, x, y)
            out.append({"run": "/".join(Path(path).parts[-3:-1]), "t": round(s["t"]), "target": name, "cell": [cx, cy],
                        "goal": [round(x, 3), round(y, 3)], "face_cm": face, "beside": what, "straight": straight,
                        "headings_ok": measure.headings_ok(grid, x, y),
                        "touches": [grid.objects.get(q) or "wall" for q in measure.overlap(grid, x, y, way)]})
    return out


def main(argv):
    out = argv[0]
    jobs = next((int(a.split("=")[1]) for a in argv if a.startswith("--jobs=")), 4)
    paths = sorted(p for g in RUNS for p in glob.glob(str(measure.ROOT / g)))
    with Pool(jobs) as pool, open(out, "w") as f:
        for rows in pool.imap(run, paths, chunksize=1):
            f.writelines(json.dumps(r) + "\n" for r in rows)


if __name__ == "__main__":
    main(sys.argv[1:])
