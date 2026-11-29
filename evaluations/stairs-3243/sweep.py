# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.243's sweep: S1-S5 and S10 on ground truth (`tests/stairs_sweep.py`),
written to summary.json beside this file. `python evaluations/stairs-3243/sweep.py`."""

import json
import math
import multiprocessing as mp
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from tests import stairs_sweep as S  # noqa: E402

N_PLACE = 120
N_STALE = 60
N_FAR = 20


def main(workers=None):
    t0 = time.time()
    tmp = tempfile.mkdtemp(prefix="stairs-3243-")
    P = S.placements(N_PLACE, seed=0)
    pool = mp.Pool(workers or max(1, (os.cpu_count() or 2) // 2))
    out = {"placements": N_PLACE, "house": S.HOUSE, "zone": S.ZONE}

    def runs(fn, args):
        return pool.map(fn, args, chunksize=4)

    exact = runs(S.approach_run, [p + (sp, False, tmp) for p in P for sp in S.SPEEDS])
    noisy = runs(S.approach_run, [p + (sp, True, tmp) for p in P for sp in S.SPEEDS])
    out["S1"] = {"runs": len(exact), "entries": sum(r["entered"] for r in exact),
                 "least_gap_cm": min(r["least_gap"] for r in exact),
                 "by_speed": {str(sp): {"runs": sum(r["speed"] == sp for r in exact),
                                        "least_gap_cm": min(r["least_gap"] for r in exact if r["speed"] == sp),
                                        "median_rest_gap_cm": sorted(r["gap"] for r in exact if r["speed"] == sp)[
                                            N_PLACE // 2]}
                              for sp in S.SPEEDS},
                 "rows": {f"{i}-{sp}": {"gap": exact[i * len(S.SPEEDS) + k]["gap"]}
                          for i in range(N_PLACE) for k, sp in enumerate(S.SPEEDS)}}
    out["S2"] = {"runs": len(noisy), "entries": sum(r["entered"] for r in noisy),
                 "least_gap_cm": min(r["least_gap"] for r in noisy)}
    turns = runs(S.turn_and_back_run, [p + (sp, tmp) for p in P for sp in (0.03, 0.2)])

    def away(r):
        return r["back_cm"] >= 5.0 or max(r["turned_deg"].values()) >= 5.0
    out["S3"] = {"runs": len(turns), "entries": sum(r["entered"] for r in turns),
                 "least_gap_cm": min(r["least_gap"] for r in turns),
                 "away_share": round(sum(away(r) for r in turns) / len(turns), 4),
                 "backed_5cm_share": round(sum(r["back_cm"] >= 5 for r in turns) / len(turns), 4),
                 "turned_90_share": {str(sp): round(sum(max(r["turned_deg"].values()) >= 90
                                                        for r in turns if r["speed"] == sp)
                                                    / sum(r["speed"] == sp for r in turns), 4)
                                     for sp in (0.03, 0.2)},
                 "verbs": {v: {res: sum(r["verbs"][v]["result"] == res for r in turns)
                               for res in sorted({r["verbs"][v]["result"] for r in turns})}
                           for v in ("FORWARD", "LEFT", "RIGHT", "REVERSE")}}
    near = [r for r in exact if r["speed"] in (0.1, 0.2)]
    far = S.far_starts(N_FAR)
    far_args = [(x, y, h * 15, mode, tmp) for x, y in far for h in range(24) for mode in ("zone", "off", "empty")]
    far_rows = runs(S.far_run, far_args)
    by = {}
    for a, r in zip(far_args, far_rows):
        by.setdefault(a[:3], {})[a[3]] = r
    out["S4"] = {"near_runs": len(near),
                 "near_share": round(sum(r["gap"] <= 35.0 for r in near) / len(near), 4),
                 "far_runs": len(by),
                 "far_identical": sum(v["zone"]["travel"] == v["off"]["travel"] for v in by.values())}
    out["S10"] = {"runs": len(by),
                  "identical": sum(v["empty"]["answers"] == v["off"]["answers"] for v in by.values())}
    SP = S.placements(N_STALE, seed=1, gap_cm=(50.0, 150.0))
    stale = runs(S.stale_run, [p + (0.2, tmp) for p in SP])
    out["S5"] = {"runs": len(stale), "entries": sum(r["entered"] for r in stale),
                 "states": sorted({r["state"] for r in stale}),
                 "refused_within": round(sum(r["rest_gap"] >= min(r["gap0"], 100.0) - 1.0
                                             for r in stale) / len(stale), 4),
                 "least_rest_gap_cm": min(r["rest_gap"] for r in stale),
                 # As written (the first run's FAILED 0.8167 is in the section file).
                 "away_share_as_written": round(sum(r["away_cm"] >= 25.0 for r in stale) / len(stale), 4),
                 # Amendment 1 (written before this re-run): only starts with
                 # >= 60 cm of true room astern; and no away move held for stairs.
                 "away_runs": sum(r["astern_room_cm"] >= 60.0 for r in stale),
                 "away_share": round(sum(r["away_cm"] >= 25.0 for r in stale if r["astern_room_cm"] >= 60.0)
                                     / max(1, sum(r["astern_room_cm"] >= 60.0 for r in stale)), 4),
                 "away_held_for_stairs": sum("stairs" in r["away_reasons"] for r in stale)}
    pool.close()
    out["seconds"] = round(time.time() - t0, 1)
    (Path(__file__).parent / "summary.json").write_text(json.dumps(out, indent=1, sort_keys=True))
    print(json.dumps({k: v for k, v in out.items() if k != "S1"}, indent=1))
    print("S1", {k: v for k, v in out["S1"].items() if k != "rows"})


if __name__ == "__main__":
    main()
