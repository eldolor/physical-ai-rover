# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
3.373.I: the new fields on fresh live records, and recording's cost.

    python evaluations/mission-record-3373/i_live.py --records <dir> [--out i-live.json]

The desktop simulator through the live stack (c1.py's `run_tiered`: the fake
local VLM, a dead cloud URL, no paid call). Six finds, three with recording
on and three off, alternating, the same targets; then one mission a person
interrupts: the D-pad for 3 s, let go, a cancel with a reason. The tick times
are timed, so the caller holds the desktop's exclusive lock. Writes counts
only: the records stay under --records, never committed.
"""

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import c1          # noqa: E402

RUNS = [("red backpack", True), ("red backpack", False), ("refrigerator", False),
        ("refrigerator", True), ("red backpack", True), ("red backpack", False)]


def fields(d: Path) -> dict:
    """How far the record holds 3.373.I's fields: counts, never a position."""
    def lines(name):
        p = d / name
        return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []
    trace, robot = lines("trace.jsonl"), lines("robot.jsonl")
    steps = [r for r in trace if r["kind"] == "step"]
    meta = json.loads((d / "meta.json").read_text())
    return {"steps": len(steps), "with_pose": sum(1 for r in steps if r.get("pose")),
            "with_odometry": sum(1 for r in steps if r.get("odometry")),
            "robot_rows": len(robot), "with_halted": sum(1 for r in robot if "halted" in r),
            "slowed_only": sum(1 for r in robot if r.get("halted") is False),
            "interventions": meta.get("interventions"), "via": meta.get("via"),
            "cancel_reason": meta.get("cancel_reason"),
            "intervention_rows": [{k: r["event"].get(k) for k in
                                   ("kind", "via", "by", "held_s", "refusals", "resumed", "reason")
                                   if r["event"].get(k) is not None}
                                  for r in trace if r["kind"] == "intervention"]}


def a_person(robot, brain):
    time.sleep(8)
    t0 = time.time()
    while time.time() - t0 < 3.0:
        robot.post("/action", json={"action": "LEFT", "angle": 10}, headers={"x-driver": "twin-dpad"})
        time.sleep(0.1)
    while (brain.get("/mission/status").json().get("paused") and time.time() - t0 < 60):
        time.sleep(0.2)
    time.sleep(3)
    brain.post("/mission/stop", params={"reason": "test over"}).raise_for_status()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--records", type=Path, required=True)
    ap.add_argument("--out", type=Path, default=Path(__file__).with_name("i-live.json"))
    args = ap.parse_args()
    root = args.records.resolve()
    root.mkdir(parents=True, exist_ok=True)
    out = {"source": "the desktop simulator, scaled_house, tiered, the live local stack", "runs": []}
    for target, on in RUNS:
        got = c1.run_tiered("scaled_house", target, root, extra={"record": on})
        row = {"record_on": on, "target": target, "outcome": got.get("outcome"),
               "tick_time_s": got.get("tick_time_s"), "whole": got.get("whole")}
        if on:
            row.update(git_revision=got.get("git_revision"), dirty=got.get("dirty"),
                       **fields(root / got["record"]))
        print(json.dumps(row), flush=True)
        out["runs"].append(row)
    got = c1.run_tiered("home_first_floor", "toilet", root, during=a_person)
    out["person"] = {"outcome": got.get("outcome"), "whole": got.get("whole"),
                     **fields(root / got["record"])}
    print(json.dumps(out["person"]), flush=True)
    for on in (True, False):
        p90 = [r["tick_time_s"]["p90"] for r in out["runs"] if r["record_on"] is on]
        out["p90_mean_on_s" if on else "p90_mean_off_s"] = round(sum(p90) / len(p90), 4)
    out["rise"] = round(out["p90_mean_on_s"] / out["p90_mean_off_s"] - 1, 4)
    args.out.write_text(json.dumps(out, indent=1) + "\n")
    print(out["p90_mean_on_s"], out["p90_mean_off_s"], out["rise"])


if __name__ == "__main__":
    main()
