# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/ports.py

`free_port()`: a free TCP port on 127.0.0.1 for a test's server, kept from
everyone else until that server binds it (PLAN-ros-alignment.md 3.426).

The helper lives in `control/ports.py` since 3.429, so the drills can use it
too (product code imports nothing from `tests/`); its docstring has the
method. Tests keep importing it from here.

No pytest import: `tests/manual_*.py` scripts run by hand use it too.
"""

from control.ports import free_port  # noqa: F401 (re-exported)
