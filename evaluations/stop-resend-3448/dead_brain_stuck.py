# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.448.B, bar 9: the robot server as it is, on a disk that never lets go of a removal
(dead_brain.py --part stuck starts it). RUN_DIR/stuck is there once the thread is held."""
import os
import threading
from pathlib import Path

from robot import stop_owed


def _held(_path):
    (Path(os.environ["RUN_DIR"]) / "stuck").touch()
    threading.Event().wait()


class _Os:
    """`os` for that one module, with a removal that never returns."""
    unlink = staticmethod(_held)

    def __getattr__(self, name):
        return getattr(os, name)


stop_owed.os = _Os()

from robot.server import app  # noqa: E402,F401
