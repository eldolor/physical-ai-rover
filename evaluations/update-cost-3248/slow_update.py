# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.248.D: a pytest plugin that makes `RetraceTrack.update()` about twice as
slow (every stamp done twice), to prove criterion 6's test fails on it."""
from robot.retrace import RetraceTrack

_stamp = RetraceTrack._stamp


def _twice(self, *a):
    _stamp(self, *a)
    _stamp(self, *a)


RetraceTrack._stamp = _twice
