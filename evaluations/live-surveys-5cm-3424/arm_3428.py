#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.428's bar 4: ONE live survey of the third arm, 3.428's build as shipped.

    python evaluations/live-surveys-5cm-3424/arm_3428.py            # one survey
    python evaluations/live-surveys-5cm-3424/arm_3428.py --check    # the checks that need no stack or lock

It is `survey.py` with these differences and no others: the build must want 7
cells for an ordinary goal on a 5 cm map, check 8 is turned round (the
small-room goal is on), rows go to `arm-3428.jsonl` with the arm in each, the
brain state is its own and empty before the first, and none starts from 9:45
PM Central. The config is the shipped one: `survey.py` strips every override.
Its five surveys, 3.5 h cap, invalid rule and exits are `survey.py`'s.
"""
import datetime
import os
import sys

import survey as S

ARM, STATE = "goal3428", "brain-state-3428"
# The product trees of 382356e0c, the head of 3.428's build. The image's tree is `survey.py`'s.
TREES = {"brain": "321c72993e3f114ce198a75ed78d09a017f0eb12", "control": "84a09ab0432488be0f415217382c8a79295a2670",
         "robot": "b773f5f7cadf685af0f1a8fe55f32aafc6cc2756", "sim": "dbf831d73181d1ef6271fcb2ce59be109639d685",
         "world": "852c4b347886b27acf6222a44d7af3698e04f54a", "config": "9fbb6af71f1f9e86e822f2dc412bbb054be98323",
         "service/slam": S.IMAGE_TREE}
OUT = S.HERE / "arm-3428.jsonl"
GOAL_CELLS, MAP_RES_M = 7, 0.05
LAST_START = datetime.time(21, 45)

_book_blocks, _set_environment, _add_row = S.book_blocks, S.set_environment, S.add_row
_nightly_blocks = S.nightly_blocks


def build_fault():
    """What this build's own code and shipped config say, or None."""
    from brain.explore import goal_cells
    from config.schema import load
    from control.brain_config import load_brain_config
    from robot.body import load_body
    path = str(S.ROOT / "config" / "robot.yaml")
    stops = load(path).safety.min_distance_cm, load_brain_config(path)["min_distance_cm"]
    if stops != (S.STOP_CM, S.STOP_CM):
        return f"the shipped stops are {stops[0]} cm in the robot server, {stops[1]} in the brain"
    got = goal_cells(load_body(), MAP_RES_M)
    return None if got == GOAL_CELLS else f"an ordinary goal wants {got} cells, not {GOAL_CELLS}"


def state_fault(rows, state):
    """The brain state is empty before the first survey, and only then."""
    held = state.exists() and any(p.is_file() for p in state.rglob("*"))
    if not rows and held:
        return f"{state} is not empty before the first survey"
    if any(r["status"] == "counted" for r in rows) and not held:
        return f"{state} is empty, but surveys have counted"
    return None


def set_environment():
    _set_environment()
    why = build_fault() or state_fault(S.read_rows(), S.RAW / STATE)
    if why:
        raise S.Refused(why)
    kept = S.RAW / STATE
    os.environ.update(
        INVENTORY_DIR=str(kept / "inventory"), SCHEDULE_DIR=str(kept / "schedules"),
        MISSION_RECORD_DIR=str(kept / "missions"), INTERVENTION_DIR=str(kept / "interventions"),
        EXPLORE_CHOICE_DIR=str(kept / "explore-choices"))
    import truth
    truth.small_rooms = small_rooms


def small_rooms(path):
    """Check 8's reading, in `truth.small_rooms`' shape: ("off", None), ("sent",
    None) or (None, None). An "off" line anywhere so far wins. A small-room goal
    refused by nav2's door was chosen all the same."""
    import truth
    sent = False
    for _, text in truth.log_lines(path):
        if "small rooms: off" in text:
            return "off", None
        sent = sent or (('"event": "goal_sent"' in text or '"event": "goal_refused"' in text)
                        and '"kind": "small_room"' in text)
    return ("sent" if sent else None), None


def small_room_fault(said, _):
    if said == "off":
        return "the brain said the small-room goal is off"
    if said is None:
        return f"no small-room goal in {S.OFF_WAIT_S:.0f} s, so nothing shows it is on"
    return None


def book_blocks(rows, build):
    if build["trees"] != TREES:
        return "the product code is not 3.428's build, 382356e0c"
    return _book_blocks(rows, build)


def nightly_blocks(now, first_line):
    if now.time() >= LAST_START:
        return "no survey starts from 9:45 PM Central"
    return _nightly_blocks(now, first_line)


def add_row(row):
    _add_row({**row, "arm": ARM})


def arm():
    """Point `survey.py`, in this process only, at this arm."""
    S.OUT = OUT
    S.book_blocks, S.set_environment, S.add_row = book_blocks, set_environment, add_row
    S.small_room_fault, S.nightly_blocks = small_room_fault, nightly_blocks


if __name__ == "__main__":
    arm()
    if "--check" in sys.argv:                 # a real run checks it in set_environment()
        sys.path.insert(0, str(S.ROOT))
        print("the build and the state:", build_fault() or state_fault(S.read_rows(), S.RAW / STATE) or "good")
    sys.exit(S.main())
