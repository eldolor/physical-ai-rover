# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.448: one `/stop` this brain sends, and how it went."""
import threading
import time
from typing import Optional

# A `/stop` never settled (its thread died with it) holds a start no longer than
# this: over the 10 s that a request waits in each of its parts.
GIVEN_UP_S = 40.0


class StopSent:
    """Not begun, out, then answered (the robot server's 2xx) or failed. `begin()`
    comes before the thread that sends it, so a start never looks and finds nothing
    out."""

    def __init__(self):
        self.done = threading.Event()
        self.heard: Optional[bool] = None       # None until it is settled
        self.error: Optional[BaseException] = None
        self._began: Optional[float] = None

    def begin(self) -> "StopSent":
        if self._began is None:
            self._began = time.monotonic()
        return self

    @property
    def out(self) -> bool:
        return (self._began is not None and not self.done.is_set()
                and time.monotonic() - self._began < GIVEN_UP_S)

    def settle(self, error: Optional[BaseException] = None) -> None:
        """Once: a later word changes nothing."""
        if self.done.is_set():
            return
        self.error, self.heard = error, error is None
        self.done.set()
