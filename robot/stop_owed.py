# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
stop_owed.py -- 3.448.B: a person's Stop is owed until a person's search has
begun after it, and a restart does not forget it.

`owed` is set by a person's `POST /stop` and cleared when a person's start has
had its first command accepted. While it is set the robot server refuses a
schedule's start. Nothing else reads it: not a person's start, not a verb.

On disk the good news is what is written: the file is there, with one fixed
line, only while nothing is owed. No file, or any other content, is a Stop
owed, so a lost or damaged file holds schedules and lets none run.

`set()` and `clear()` do no I/O and wait for nothing: a Stop never waits for
the disk. One thread (`start()`, the server's lifespan) makes the disk say what
memory says, and goes on until it does.
"""

import logging
import os
import threading
from pathlib import Path
from typing import Optional

logger = logging.getLogger("robot.stop_owed")

NOTHING_OWED = b'{"stop_owed": false}\n'
# Beside `recordings/schedules`, which a release leaves where it is.
DEFAULT_FILE = Path(__file__).resolve().parents[1] / "recordings" / "robot" / "no_stop_owed.json"
RETRY_S = 1.0           # a write or a removal that failed is tried again this often
CLOSE_WAIT_S = 1.0      # the server's end waits this long for the disk


def default_file() -> Optional[Path]:
    """`ROBOT_STOP_FILE`; unset or empty, the file above. `off` keeps none, for
    the tests: such a server starts with nothing owed, as before 3.448.B."""
    name = os.environ.get("ROBOT_STOP_FILE", "").strip()
    return None if name.lower() == "off" else Path(name or DEFAULT_FILE)


class StopOwed:
    """The caller holds its own lock around `set()`, `clear()` and what it reads
    beside `owed` (the robot server: `goal_gen_lock`). The thread takes no lock."""

    def __init__(self, path: Optional[Path]):
        self.path = path
        said = path and self._read()
        self.owed = path is not None and said is not True
        # Whether the file is known to say a Stop is owed; None: it could not be read, or
        # a change of it was begun and not made safe.
        self._on_disk: Optional[bool] = None if path is not None and said is None else self.owed
        self._failed = False
        self._changed = threading.Event()
        self._closing = threading.Event()
        self._thread: Optional[threading.Thread] = None
        if path is None:
            logger.warning("ROBOT_STOP_FILE is off: a person's Stop is not kept over a restart")
        elif self.owed:
            logger.warning("a person's Stop is owed at the start (%s says no other): "
                           "schedules wait for a person's Start that drives", path)

    def _read(self) -> Optional[bool]:
        """Whether it says that nothing is owed; None: it cannot be read."""
        try:
            if not self.path.is_file():         # a pipe would hold the start
                return False
            with open(self.path, "rb") as f:
                return f.read(len(NOTHING_OWED) + 1) == NOTHING_OWED
        except OSError as e:
            logger.error("%s unreadable (%s): read as a Stop owed", self.path, e)
            return None

    # ---------- under the caller's lock ----------

    def set(self) -> None:
        self.owed = True
        self._changed.set()

    def clear(self) -> None:
        """At every command of a running mission: nothing to do after the first."""
        if self.owed:
            self.owed = False
            self._changed.set()

    def status(self) -> dict:
        """For /health. A description, no verdict."""
        return {"stop_owed": self.owed,
                "stop_file": "off" if self.path is None else "failed" if self._failed else "ok"}

    # ---------- the thread ----------

    def start(self) -> None:
        if self.path is None or self._thread is not None:
            return
        self._closing.clear()
        if self._on_disk is None:
            self._changed.set()             # it may say anything: made to say what memory says
        self._thread = threading.Thread(target=self._keep, daemon=True, name="stop-owed")
        self._thread.start()

    def close(self) -> None:
        """What was asked for is on the disk, or CLOSE_WAIT_S have passed."""
        thread, self._thread = self._thread, None
        if thread is None:
            return
        self._closing.set()
        self._changed.set()
        thread.join(CLOSE_WAIT_S)
        if thread.is_alive() or self._on_disk != self.owed:
            logger.error("%s does not say yet that a Stop is %s", self.path, "owed" if self.owed else "not owed")

    def _keep(self) -> None:
        while True:
            self._changed.wait()
            self._changed.clear()           # before the read: a change after it wakes this again
            if self.owed != self._on_disk:
                try:
                    self._remove() if self.owed else self._write()
                    self._failed = False
                except Exception as e:  # noqa: BLE001 -- the thread outlives a bad disk
                    if not self._failed:
                        logger.error("%s cannot be brought up to date (%s): tried again every %g s",
                                     self.path, e, RETRY_S)
                    self._failed = True
            if self.owed == self._on_disk:
                self._failed = False        # a change taken back mends a failure too
                if self._closing.is_set():
                    return
            elif self._closing.is_set() and self._failed:
                return
            elif self._failed:
                self._changed.wait(RETRY_S)     # a Stop does not wait for the next try
                self._changed.set()
            # Else it changed while the disk was being written, and that woke this again.

    def _write(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        with open(tmp, "wb") as f:
            f.write(NOTHING_OWED)
            f.flush()
            os.fsync(f.fileno())
        if self.owed:                       # a Stop meanwhile: the file never appears
            return
        self._on_disk = None                # from here it may be there, whatever fails
        os.replace(tmp, self.path)
        if self.owed:                       # a Stop between that look and the rename
            self._remove()
            return
        self._sync_folder()
        self._on_disk = False

    def _remove(self) -> None:
        self._on_disk = None
        try:
            os.unlink(self.path)
        except FileNotFoundError:
            pass
        except OSError:
            with open(self.path, "wb") as f:        # emptied, it says a Stop is owed
                os.fsync(f.fileno())
        self._sync_folder()
        self._on_disk = True

    def _sync_folder(self) -> None:
        fd = os.open(self.path.parent, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
