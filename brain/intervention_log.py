# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
intervention_log.py -- 3.99: did a person step in, and how often per hour?

**The record.** One JSON line per mission end, interventions or not -- the
missions nobody touched are the rate's denominator -- appended to one file
(`<intervention_dir>/interventions.jsonl`), durably, by 3.88's appender. A
mission holds at most one intervention, the one that ended it: a person's
Stop (`stop`, through the brain's `POST /mission/stop` or 3.84's latch on
the robot server); before 3.288.B also a person taking the wheel (`dpad`,
the D-pad or the phone's tap-to-goal preempting the brain), which since
pauses the mission instead and is counted beside the intervention
(`person_holds`, and their seconds `held_s`, left out of the autonomous
time). A 3.88 goal pick answers a question the robot asked, so it is
counted beside it too (`person_picks`), never as one; an autonomous
preemption and B3.3's abort are faults, never a person's.

The context kept is what a learner would need to ask "what was it doing
when the person stepped in": the step, the last action, explore's last
event, the mission second, and the pose in the house frame -- read after
the robot's stop, so under a D-pad the person may already have moved it
(`pose_after_stop`). Positions only, never an image or a map, and the file
is written on the machine; the board's backup of recordings/ copies it to
the user's own private bucket (3.380).

**The report.** `python -m control.intervention_report [dir]`: missions,
autonomous hours (elapsed minus 3.88's pauses), interventions by kind, and
interventions per hour, overall and per policy. A last line cut by a power
loss is skipped (`read_choices`' rule).
"""

from pathlib import Path
from typing import Optional

from brain.choice_log import ChoiceLog, read_choices

FILE_NAME = "interventions.jsonl"
# The kinds, as `cancelled_by` names them (3.70 E5).
KINDS = ("stop", "dpad")
# How an intervention reached the brain.
VIA_BRAIN_STOP = "brain_stop"      # POST /mission/stop
VIA_ROBOT_STOP = "robot_stop"      # 3.84: the robot server's latch refused the brain
VIA_PREEMPTED = "preempted"        # a person outranked the brain (M4)
# Not a person: the brain's loop cancelled by anything but a Stop (shutdown).
VIA_LOOP_CANCELLED = "loop_cancelled"


class InterventionLog(ChoiceLog):
    """The one file every mission's end line is appended to. Same durable
    append as a goal choice's: created on the first line, each line fsynced.
    The brain server builds ONE and hands it to every mission, so its lock
    covers a writer still in its pose read when the next mission ends.
    Lines are in the order written, not always the order missions ended
    (`ended_at` is the order)."""


def read_missions(path) -> list:
    path = Path(path)
    return read_choices(path) if path.exists() else []


def _tally(lines: list) -> dict:
    seconds = sum(float(x.get("autonomous_s") or 0.0) for x in lines)
    kinds = [(x.get("intervention") or {}).get("kind") for x in lines]
    count = sum(1 for k in kinds if k is not None)
    hours = seconds / 3600.0
    return {"missions": len(lines), "hours": round(hours, 3), "interventions": count,
            **{k: kinds.count(k) for k in KINDS},
            "per_hour": round(count / hours, 3) if hours > 0 else None,
            "person_picks": sum(int(x.get("person_picks") or 0) for x in lines),
            "person_holds": sum(int(x.get("person_holds") or 0) for x in lines)}


def summarise(lines: list) -> dict:
    """Counts and the rate over every line, and per policy."""
    policies = sorted({str(x.get("policy")) for x in lines})
    return {"all": _tally(lines),
            "by_policy": {p: _tally([x for x in lines if str(x.get("policy")) == p])
                          for p in policies}}


def _row(name: str, t: dict) -> str:
    rate = f"{t['per_hour']:.2f} per hour" if t["per_hour"] is not None else "no time recorded"
    return (f"{name}: {t['missions']} missions, {t['hours']:.2f} h of autonomy, "
            f"{t['interventions']} interventions (stop {t['stop']}, dpad {t['dpad']}), "
            f"{rate}; {t['person_picks']} goal picks asked for, "
            f"{t['person_holds']} D-pad holds that paused a mission")


def report(directory) -> str:
    lines = read_missions(Path(directory) / FILE_NAME)
    if not lines:
        return "no missions recorded"
    s = summarise(lines)
    return "\n".join([_row("all", s["all"])]
                     + [_row(f"  {p}", t) for p, t in s["by_policy"].items()])

