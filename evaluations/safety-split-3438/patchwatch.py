# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.438 bar 3: a pytest plugin that writes down every name set on the
`robot.safety` module while the tests run, however the test spells it.

    PYTEST_PLUGINS=patchwatch PATCHWATCH=<file> \\
        PYTHONPATH=evaluations/safety-split-3438 pytest <tests>

(Not `-p patchwatch`: pytest-xdist's workers do not load it from there.)

One line per write: the name and the test's file. `_warned_missing_fov` set by
`path_zone_indices()` itself is a global write, not an attribute set, and is
not seen."""
import os
import types

import robot.safety


class _Watched(types.ModuleType):
    def __setattr__(self, name, value):
        test = os.environ.get("PYTEST_CURRENT_TEST", "<collection>").split("[")[0].split(" (")[0]
        with open(os.environ["PATCHWATCH"], "a") as f:
            f.write(f"{name}\t{test}\n")
        super().__setattr__(name, value)


robot.safety.__class__ = _Watched
