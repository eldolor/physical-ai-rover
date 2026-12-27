# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""The real brain server, with the saw's save held SAW_HOLD_S and the times of
the mission's end and of the debrief's file written to TIMES (run.py starts it).
3.434.F: one move held GATE_HOLD_S between the mission's gate and the request,
once RUN_DIR/hold is there; the record's last write held RECORD_HOLD_S once
RUN_DIR/armed is; a mission's runner held START_HOLD_S as it is built."""
import os
import time
from pathlib import Path

import control.stream_recorder as stream_recorder
from brain.what_i_saw import ReportStore
from control.mission_runner import MissionRunner
from control.remote_robot import RemoteRobot

HOLD_S = float(os.environ.get("SAW_HOLD_S", "0"))
GATE_HOLD_S = float(os.environ.get("GATE_HOLD_S", "0"))
RECORD_HOLD_S = float(os.environ.get("RECORD_HOLD_S", "0"))
START_HOLD_S = float(os.environ.get("START_HOLD_S", "0"))
RUN_DIR = Path(os.environ["RUN_DIR"])


def _note(what):
    with open(os.environ["TIMES"], "a") as f:
        f.write(f"{what} {time.time():.4f}\n")


def _around(cls, name, before=None, after=None):
    real = getattr(cls, name)

    def call(*args, **kwargs):
        if before is not None:
            before()
        out = real(*args, **kwargs)
        if after is not None:
            after()
        return out
    setattr(cls, name, call)


def _hold_once():
    if (RUN_DIR / "hold").exists() and not (RUN_DIR / "held").exists():
        (RUN_DIR / "held").touch()
        time.sleep(GATE_HOLD_S or START_HOLD_S)


if GATE_HOLD_S:
    for _name in ("drive_forward", "reverse", "turn_left", "turn_right"):
        _around(RemoteRobot, _name, before=_hold_once)
if START_HOLD_S:
    _around(MissionRunner, "__init__", before=_hold_once)
if os.environ.get("DOOR_OUT"):              # the control: the door lets everything by
    import contextlib

    from control.remote_robot import MoveDoor
    MoveDoor.passing = lambda self, what: contextlib.nullcontext()
if RECORD_HOLD_S:
    _around(stream_recorder, "finish_walk_meta",
            before=lambda: (RUN_DIR / "armed").exists() and time.sleep(RECORD_HOLD_S))
_around(MissionRunner, "_end", before=lambda: _note("end"))
_around(ReportStore, "save", before=lambda: time.sleep(HOLD_S))
_around(ReportStore, "attach_debrief", after=lambda: _note("debrief"))

from control.brain_server import app  # noqa: E402,F401
