# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
3.373.L criterion 4: fresh live records hold every input, by 3.373.F's rules.

    python evaluations/mission-record-3373/l_live.py --records <dir> [--out l-live.json]
        [--score-only]

The desktop simulator through the live stack (c1.py's `run_ros` and
`run_tiered`: no paid call): 3 explore finds, 3 tiered finds and 1 survey,
recording on. Each record is then replayed (`control/mission_replay.py`) and
its steps are counted. `demo_explore.stack()` takes the desktop's exclusive
lock at the first explore mission and this process keeps it; the tiered finds
run after them. Writes counts only: the records stay under --records, never
committed.
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import c1          # noqa: E402
from control import mission_replay as mr      # noqa: E402

RUNS = [("explore", "scaled_house", "red backpack"), ("explore", "scaled_house", "bed"),
        ("explore", "home_first_floor", "toilet"), ("survey", "home_first_floor", None),
        ("tiered", "scaled_house", "red backpack"), ("tiered", "scaled_house", "refrigerator"),
        ("tiered", "home_first_floor", "red backpack")]


def score(d: Path) -> dict:
    """One record's counts: no place, no map."""
    got = mr.replay_record(mr.load_record(d))
    s = mr.summarize([got])
    meta = json.loads((d / "meta.json").read_text())
    size = sum(p.stat().st_size for p in d.rglob("*") if p.is_file())
    maps = sum(p.stat().st_size for p in (d / "sensors").glob("read-*.json"))
    span = meta.get("elapsed_s") or 0
    trace = (d / "trace.jsonl").read_text().splitlines()
    wrote = [r["event"]["event"] for r in map(json.loads, trace) if r["kind"] == "explore"]
    first, last = json.loads(trace[0])["t"], json.loads(trace[-1])["t"]
    return {**{k: s[k] for k in ("steps", "reproduced", "not_held", "not_held_by_input",
                                 "held_but_different", "different_by_choice",
                                 "equal_with_stand_ins", "by_recorded_choice")},
            "maps_read": meta.get("maps_read"), "maps_read_failed": meta.get("maps_read_failed"),
            "maps_read_skipped": meta.get("maps_read_skipped"),
            "write_errors": meta.get("write_errors"),
            "events": {k: wrote.count(k) for k in ("felt", "hazard_nav_refused")},
            "bytes": size, "read_map_bytes": maps, "elapsed_s": span,
            "mb_per_min": round(size / 1e6 / ((last - first) / 60), 2)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--records", type=Path, required=True)
    ap.add_argument("--out", type=Path, default=Path(__file__).with_name("l-live.json"))
    ap.add_argument("--score-only", action="store_true",
                    help="score the records an earlier run listed in --out again")
    args = ap.parse_args()
    root = args.records.resolve()
    root.mkdir(parents=True, exist_ok=True)
    before = json.loads(args.out.read_text())["runs"] if args.score_only else []
    runs = []

    def save(done=False):
        met = done and all(r.get("whole") and r.get("steps") and r.get("not_held") == 0
                           for r in runs)
        args.out.write_text(json.dumps({"source": "the desktop simulator, the live local stack",
                                        "criterion_4_met": met, "runs": runs}, indent=1) + "\n")
        return met
    for i, (kind, house, target) in enumerate(RUNS):
        if args.score_only:
            row = {k: before[i][k] for k in ("kind", "house", "target", "outcome", "whole",
                                             "record", "git_revision", "dirty")}
        else:
            try:
                got = (c1.run_tiered(house, target, root) if kind == "tiered"
                       else c1.run_ros(kind, house, target, root))
            except Exception as e:  # noqa: BLE001 -- a failed mission, never skipped
                got = {"detail": f"{type(e).__name__}: {e}"[:300]}
            row = {"kind": kind, "house": house, "target": target,
                   **{k: got.get(k) for k in ("outcome", "whole", "record", "git_revision", "dirty")}}
            if not isinstance(got.get("record"), str):
                row["error"] = {k: got.get(k) for k in ("start", "detail", "why")}
        if isinstance(row.get("record"), str):
            try:
                row.update(score(root / row["record"]))
            except Exception as e:  # noqa: BLE001 -- not replayed: its steps are not held
                row["not_replayed"] = f"{type(e).__name__}: {e}"[:300]
        print(json.dumps(row), flush=True)
        runs.append(row)
        save()
    met = save(done=True)
    print("criterion 4", "met" if met else "FAILED")


if __name__ == "__main__":
    main()
