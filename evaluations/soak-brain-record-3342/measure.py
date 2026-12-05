# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.342 criterion 4: the size of the soak's brain record on one in-process
sim explore mission (FakeNav over MockRobot; no ROS, no docker). The status
is polled on the soak's 2 s cadence of the mission's own (simulated) clock,
and the brain's log is written at INFO in `brain.log`'s own format.

    .venv/bin/python evaluations/soak-brain-record-3342/measure.py [house]
"""
import json
import logging
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "evaluations" / "jetson-fmea-3135")]

from brain_record import BrainRecord  # noqa: E402
from robot.identity import TEXT_FORMAT, MissionFilter  # noqa: E402
from tests.test_explore_ask import _runner  # noqa: E402

POLL_S = 2.0


def main(house: str = "scaled_house") -> dict:
    out = Path(tempfile.mkdtemp(prefix="brainrec-"))
    handler = logging.FileHandler(out / "brain.log")
    handler.addFilter(MissionFilter())
    handler.setFormatter(logging.Formatter(TEXT_FORMAT))
    logging.getLogger().addHandler(handler)
    logging.getLogger().setLevel(logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    runner, _nav, grid = _runner(house, ask=False, max_steps=400)
    runner.start()
    rec = BrainRecord(out / "brain_record.jsonl")
    next_poll, ticks = 0.0, 0
    while runner.tick():
        ticks += 1
        if grid.sim_time >= next_poll:
            rec.observe(runner.status(), grid.sim_time)
            next_poll = grid.sim_time + POLL_S
    rec.observe(runner.status(), grid.sim_time)
    n_log = rec.add_brain_log(out / "brain.log")
    handler.close()
    rows = [json.loads(x) for x in (out / "brain_record.jsonl").read_text().splitlines()]
    kinds = {}
    for r in rows:
        kinds[r["kind"]] = kinds.get(r["kind"], 0) + 1
    res = {"house": house, "outcome": runner.status().get("outcome"), "ticks": ticks,
           "sim_s": round(grid.sim_time), "record_lines": len(rows), "kinds": kinds,
           "explore_event_lines": n_log,
           "brain_record_bytes": (out / "brain_record.jsonl").stat().st_size,
           "brain_log_bytes": (out / "brain.log").stat().st_size, "dir": str(out)}
    print(json.dumps(res, indent=1))
    return res


if __name__ == "__main__":
    main(*sys.argv[1:2])
