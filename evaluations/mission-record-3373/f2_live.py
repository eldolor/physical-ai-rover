# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
3.373.F, C4 again: the 25 missions, recorded with 3.373.L's inputs.

    PICAR_ROS_NETWORK=host python evaluations/mission-record-3373/f2_live.py \\
        --records <dir> --out <dir>/../f2-live.jsonl
    ... --smoke      one 60 s tiered mission, to see the harness start

The list and the rules are `3.373-mission-recording.md`, "C4 again on new
records: the plan", written before any mission. The desktop simulator through
the live stack (c1.py's `run_tiered` and `run_ros`): no paid call, the cloud
unreachable. Each mission is its own process under the desktop's exclusive
lock, let go between missions so other sessions get their turn. A mission
already in --out is not run again; one that wrote no step row is started once
more. Rows hold counts only; the records stay under --records, never committed.
Write --out outside the tree: a changed file here marks the next record dirty.
"""

import argparse
import collections
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parent))

import c1          # noqa: E402

THIRD = "no,no,yes"
MISSIONS = [("tiered", "scaled_house", "red backpack", "no"),
            ("tiered", "scaled_house", "bed", THIRD),
            ("tiered", "scaled_house", "refrigerator", "no"),
            ("tiered", "scaled_house", "sofa", "no"),
            ("tiered", "scaled_house", "red backpack", "yes"),
            ("tiered", "home_first_floor", "red backpack", "no"),
            ("tiered", "home_first_floor", "toilet", "yes"),
            ("tiered", "home_first_floor", "desk", THIRD),
            ("tiered", "home_first_floor", "washer", "yes"),
            ("tiered", "home_first_floor", "armchair", "no"),
            *(("explore", house, target, None) for house in c1.TARGETS for target in c1.TARGETS[house]),
            *(("survey", "scaled_house", None, None),) * 3,
            *(("survey", "home_first_floor", None, None),) * 2]
SMOKE = ("tiered", "scaled_house", "bed", THIRD)
SMOKE_LIMIT_S = 60
TRIES = 2               # only for a mission that wrote no step row

# demo_local_tier's local VLM, with the frame's answer taken in turn from a list.
_SAYS = "WORDS[sys.argv[3 if box else 2]]"
_TURN = "WORDS[next(TURNS) if box else sys.argv[2]]"
assert c1.lt.SERVICE.count(_SAYS) == 1
SERVICE = ("import itertools, sys\nTURNS = itertools.cycle(sys.argv[3].split(','))\n"
           + c1.lt.SERVICE.replace(_SAYS, _TURN))


def steps_in(record: Path) -> list:
    path = record / "trace.jsonl"
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:              # cut short by a crash
            continue
    return [r for r in rows if r.get("kind") == "step"]


def run_one(mission: tuple, root: Path) -> dict:
    """One mission: what it did and what its record holds."""
    kind, house, target, says = mission
    before = {p.name for p in root.iterdir()}
    try:
        got = (c1.run_tiered(house, target, root, service=SERVICE, sightings=says)
               if kind == "tiered" else c1.run_ros(kind, house, target, root))
    except Exception as e:  # noqa: BLE001 -- a failed mission, never skipped
        got = {"error": f"{type(e).__name__}: {e}"[:300]}
    new = sorted(p for p in root.iterdir() if p.name not in before)
    steps = [s for p in new for s in steps_in(p)]
    landed = collections.Counter(
        (s.get("tier") or {}).get("local_landed", {}).get("answer") for s in steps
        if (s.get("tier") or {}).get("local_landed"))
    got.pop("logs", None)
    got.pop("run_dir", None)
    record = got.get("record")
    return {"kind": kind, "house": house, "target": target, "frame_question": says, **got,
            "record": record if isinstance(record, str) else (new[0].name if new else None),
            "whole": bool(got.get("whole")), "wrote_steps": len(steps),
            "steps_with_inputs": sum("inputs" in s for s in steps), "landed": dict(landed)}


def rows_of(out: Path) -> list:
    return [json.loads(x) for x in out.read_text().splitlines()] if out.exists() else []


def to_run(rows: list, n: int) -> bool:
    """Mission `n` has a try left: none yet, or only tries with no step row."""
    mine = [r for r in rows if r["n"] == n]
    return len(mine) < TRIES and not any(r["wrote_steps"] for r in mine)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--records", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--one", type=int, help="mission n of the list, in this process (0: the smoke)")
    ap.add_argument("--smoke", action="store_true")
    args = ap.parse_args()
    set_here = sorted(k for k in os.environ if k.startswith("SIM_"))
    if set_here:
        ap.error(f"unset {', '.join(set_here)}: the missions use the simulator's defaults")
    if os.environ.get("PICAR_ROS_NETWORK") != "host":
        ap.error("this desktop's ROS runs need PICAR_ROS_NETWORK=host")
    if args.out.resolve().is_relative_to(c1.ROOT) or args.records.resolve().is_relative_to(c1.ROOT):
        ap.error("--records and --out go outside the tree")
    root = args.records.resolve()
    root.mkdir(parents=True, exist_ok=True)
    if args.one is not None:
        if args.one == 0:
            c1.LIMIT_S = SMOKE_LIMIT_S
        started = time.strftime("%Y-%m-%dT%H:%M:%S")
        row = {"n": args.one, "started": started,
               **run_one(MISSIONS[args.one - 1] if args.one else SMOKE, root)}
        print(json.dumps(row), flush=True)
        with open(args.out, "a") as f:
            f.write(json.dumps(row) + "\n")
        return 0
    for n in [0] if args.smoke else range(1, len(MISSIONS) + 1):
        while to_run(rows_of(args.out), n):
            tried = len(rows_of(args.out))
            subprocess.run([sys.executable, str(c1.ROOT / "tools" / "desktop_lock.py"), "exclusive",
                            "--priority", "normal", "--why", f"3.373.F C4 mission {n} of 25", "--",
                            sys.executable, str(HERE), "--one", str(n),
                            "--records", str(root), "--out", str(args.out)], cwd=c1.ROOT)
            if len(rows_of(args.out)) == tried:
                print(f"mission {n} left no row (killed, or the lock refused): stopped", flush=True)
                return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
