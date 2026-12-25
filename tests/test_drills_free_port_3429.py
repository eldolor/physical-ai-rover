# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_drills_free_port_3429.py

PLAN-ros-alignment.md 3.429: the drills' port helper must keep a port until
the drill's server binds it, as 3.426 made the test helpers do.

Each test makes the gap happen on purpose: a stranger socket tries to bind
and listen on every port `control.drills._free_port()` returns, before the
drill starts the server meant for it.
"""

import pytest

from control import drills
from tests.test_free_port_3426 import old_free_port, stranger_takes


def _taking(helper, taken):
    """`helper`, then a stranger tries the port it returned. `taken` keeps
    each stranger's socket (None where it was refused)."""
    def pick() -> int:
        port = helper()
        taken.append(stranger_takes(port))
        return port
    return pick


def _close(taken):
    for s in taken:
        if s is not None:
            s.close()


def test_the_old_helper_lets_a_stranger_take_the_port_and_the_drill_fails(monkeypatch):
    """Criterion 1: with the old helper a stranger in the gap gets the body
    server's port, and the drill fails at start-up."""
    taken = []
    monkeypatch.setattr(drills, "_free_port", _taking(old_free_port, taken))
    try:
        with pytest.raises(RuntimeError, match="exited early"):
            drills.sigterm_drill(runs=1)
        assert taken and all(s is not None for s in taken), "every port was free for the taking"
    finally:
        _close(taken)


def test_the_helper_keeps_the_port_and_the_drill_runs(monkeypatch):
    """Criterion 2: with the drills' helper the same stranger is refused on
    every port (body, sensors, robot server), and the run completes."""
    taken = []
    monkeypatch.setattr(drills, "_free_port", _taking(drills._free_port, taken))
    try:
        out = drills.sigterm_drill(runs=1)
        assert len(taken) == 3 and taken == [None] * 3, "a stranger took a reserved port"
        assert out["summary"]["valid"] == 1, out
    finally:
        _close(taken)


def test_product_code_and_the_tests_share_one_helper():
    """Criterion 5: the drills use `control.ports`, and `tests.ports`
    re-exports it, so the two cannot drift apart."""
    from control import ports
    from tests import ports as test_ports
    assert drills._free_port is ports.free_port
    assert test_ports.free_port is ports.free_port
