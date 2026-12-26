# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""The real brain server, with the saw's save held SAW_HOLD_S and the times of
the mission's end and of the debrief's file written to TIMES (run.py starts it)."""
import os
import time

from brain.what_i_saw import ReportStore
from control.mission_runner import MissionRunner

HOLD_S = float(os.environ.get("SAW_HOLD_S", "0"))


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


_around(MissionRunner, "_end", before=lambda: _note("end"))
_around(ReportStore, "save", before=lambda: time.sleep(HOLD_S))
_around(ReportStore, "attach_debrief", after=lambda: _note("debrief"))

from control.brain_server import app  # noqa: E402,F401
