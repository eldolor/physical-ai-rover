#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.424.C: ONE live survey of the control arm, at the 20 cm stop.

    python evaluations/live-surveys-5cm-3424/arm_20cm.py            # one survey
    python evaluations/live-surveys-5cm-3424/arm_20cm.py --check    # the checks that need no stack or lock

It is `survey.py` with the section's named differences and no others: a copy
of `config/robot.yaml` with both `min_distance_cm` at 20, start-up checks 3
and 8 for that stop, rows in `control.jsonl` with the arm in each, its own
three surveys, 2 h cap and brain state. `survey.py` itself is not changed, so
the 5 cm arm runs what it always ran. (Not named `control.py`: that would hide
the brain service's `control` package from every module here.) The exits are `survey.py`'s.
"""
import json
import math
import os
import re
import sys

import survey as S

ARM = "stop20"
STOP_CM, GOAL_CLEARANCE_M = 20.0, 0.3265
SURVEYS, CAP_S = 3, 2 * 3600
SHIPPED = S.ROOT / "config" / "robot.yaml"
CONFIG = S.RAW / "control-20cm.yaml"          # outside git
OUT = S.HERE / "control.jsonl"
B_ROWS = S.HERE / "surveys.jsonl"
LINE = re.compile(r"(?m)^(  min_distance_cm: )5(?:\.0)?(?=\s|$)")

_book_blocks, _set_environment, _add_row = S.book_blocks, S.set_environment, S.add_row


def config_text(shipped):
    """The shipped config with its two stop distances at 20, and nothing else."""
    text, n = LINE.subn(r"\g<1>20.0", shipped)
    if n != 2:
        raise S.Refused(f"config/robot.yaml has {n} stop distances of 5 cm, not 2")
    return text


def config_fault(path):
    """What the servers' own loaders make of the control's config, or None."""
    from config.schema import load
    from control.brain_config import load_brain_config
    robot, brain = load(str(path)).safety.min_distance_cm, load_brain_config(str(path))["min_distance_cm"]
    if (robot, brain) != (STOP_CM, STOP_CM):
        return f"the control's config reads {robot} cm in the robot server, {brain} in the brain"
    shipped = {k: v for k, v in load_brain_config().items() if k != "min_distance_cm"}
    ours = {k: v for k, v in load_brain_config(str(path)).items() if k != "min_distance_cm"}
    if ours != shipped:
        return "the control's config differs from the shipped one in more than the stop"
    from robot.body import load_body
    from brain.explore import goal_cells
    # The arm ran on 0.3265 m, 7 cells of SLAM's map. 3.428 took the stop out of the brain's rule.
    got, want = goal_cells(load_body(), 0.05), math.ceil(GOAL_CLEARANCE_M / 0.05)
    if got != want:
        return f"the brain keeps a goal {got} cells of SLAM's map off a wall, not {want}"
    return None


def set_environment():
    """`survey.py`'s, then the override: it strips every `ROBOT_` setting first."""
    _set_environment()
    S.RAW.mkdir(exist_ok=True)
    CONFIG.write_text(config_text(SHIPPED.read_text()))
    why = config_fault(CONFIG)
    if why:
        raise S.Refused(why)
    kept = S.RAW / "brain-state-control"
    os.environ.update(
        ROBOT_CONFIG_PATH=str(CONFIG), INVENTORY_DIR=str(kept / "inventory"),
        SCHEDULE_DIR=str(kept / "schedules"), MISSION_RECORD_DIR=str(kept / "missions"),
        INTERVENTION_DIR=str(kept / "interventions"),
        EXPLORE_CHOICE_DIR=str(kept / "explore-choices"))
    import truth
    truth.small_rooms = small_rooms


def small_rooms(path):
    """Check 8's reading for this arm, in `truth.small_rooms`' shape: ("off",
    clearance), ("sent", the config the brain started with) or (None, None).
    A small-room goal refused by nav2's door was chosen all the same."""
    import truth
    config = None
    for _, text in truth.log_lines(path):
        m = re.search(r"brain server starting -- .* config=(\S+)", text)
        if m:
            config = m.group(1)
        m = truth.OFF.search(text)
        if m:
            return "off", float(m.group(1))
        if ('"event": "goal_sent"' in text or '"event": "goal_refused"' in text) \
                and '"kind": "small_room"' in text:
            return "sent", config
    return None, None


def small_room_fault(said, detail):
    """Check 8 at 20 cm: the small-room goal is on, from the control's config."""
    if said == "off":
        return f"the brain said the small-room goal is off (goal clearance {detail} m)"
    if said is None:
        return f"no small-room goal in {S.OFF_WAIT_S:.0f} s, so nothing shows it is on"
    if detail != str(CONFIG):
        return f"the brain started with config {detail}, not the control's"
    return None


def book_blocks(rows, build):
    """This arm's own count and cap, and B's: it runs after the five, on their build."""
    b = [r for r in rows_of(B_ROWS) if r["status"] == "begun"]
    if len(b) < 5:
        return f"the control runs after the five surveys; {len(b)} have counted"
    if b[0]["build"] != build:
        return "the product code or the image is not the five surveys'"
    return _book_blocks(rows, build)


def rows_of(path):
    return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []


def add_row(row):
    _add_row({**row, "arm": ARM})


def arm():
    """Point `survey.py`, in this process only, at the control arm."""
    S.OUT, S.STOP_CM, S.GOAL_CLEARANCE_M = OUT, STOP_CM, GOAL_CLEARANCE_M
    S.SURVEYS, S.CAP_S = SURVEYS, CAP_S
    S.book_blocks, S.set_environment, S.add_row = book_blocks, set_environment, add_row
    S.small_room_fault = small_room_fault


if __name__ == "__main__":
    arm()
    if "--check" in sys.argv:                 # a real run checks it in set_environment()
        sys.path.insert(0, str(S.ROOT))
        S.RAW.mkdir(exist_ok=True)
        CONFIG.write_text(config_text(SHIPPED.read_text()))
        print("the control's config:", config_fault(CONFIG) or "good")
    sys.exit(S.main())
