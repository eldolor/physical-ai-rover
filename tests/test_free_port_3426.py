# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_free_port_3426.py

PLAN-ros-alignment.md 3.426: a test helper that picks a port for a server
must keep it until the server binds it.

The old `free_port()` bound port 0, closed the socket and returned the
number. Between that return and the server's bind, any other process could
take the port: another xdist worker's server, or an outgoing connection's
local port. The server then failed at start-up with "address already in
use", which is how `test_c3_a_person_stop_latches_the_driver_out_3_of_3`
errored once in a desktop `ready`.

Each test here makes the gap happen on purpose: a stranger socket tries to
bind and listen on the port the helper returned, before the server starts.
"""

import errno
import glob
import os
import socket

import pytest

from tests import conftest, ports
from tests import manual_contact_runs_3331 as mcr


def old_free_port() -> int:
    """The helper before 3.426, kept as the fault: bind 0, close, return."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def stranger_takes(port):
    """Another process binding and listening on `port` the plain way, as
    another worker's `free_port()` and server would. The listening socket,
    or None when the port is refused."""
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", port))
        s.listen(1)
        return s
    except OSError as e:
        s.close()
        assert e.errno == errno.EADDRINUSE, e
        return None


def _logs(run_dir) -> str:
    out = []
    for path in sorted(glob.glob(os.path.join(run_dir, "*.log"))):
        with open(path) as f:
            out.append(f"--- {os.path.basename(path)}\n{f.read()}")
    return "\n".join(out)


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


def test_the_old_helper_lets_a_stranger_take_the_port_and_the_stack_fails(monkeypatch, tmp_path):
    """Criterion 1: with the old helper, a stranger in the gap gets the
    port and the fake stack fails at start-up, its log naming the bind."""
    taken = []
    monkeypatch.setattr(mcr, "free_port", _taking(old_free_port, taken))
    try:
        with pytest.raises(RuntimeError, match="a program exited early"):
            mcr.FakeStack(run_dir=str(tmp_path))
        assert taken and all(s is not None for s in taken), "every port was free for the taking"
        assert "address already in use" in _logs(str(tmp_path)).lower(), _logs(str(tmp_path))
    finally:
        _close(taken)


def test_the_helper_keeps_the_port_and_the_stack_starts(monkeypatch, tmp_path):
    """Criterion 2: with the fixed helper the same stranger is refused on
    every port, and the fake stack starts and reports ready."""
    taken = []
    monkeypatch.setattr(mcr, "free_port", _taking(mcr.free_port, taken))
    try:
        stack = mcr.FakeStack(run_dir=str(tmp_path))
        try:
            assert len(taken) == 4 and taken == [None] * 4, "a stranger took a reserved port"
            assert stack.server().get("/health", timeout=3)
        finally:
            stack.close()
    finally:
        _close(taken)


HELPERS = [pytest.param(ports.free_port, id="tests.ports"),
           pytest.param(conftest.free_port, id="tests.conftest"),
           pytest.param(mcr.free_port, id="manual_contact_runs_3331")]


@pytest.mark.parametrize("helper", HELPERS)
def test_a_reserved_port_refuses_a_plain_bind(helper):
    port = helper()
    assert stranger_takes(port) is None


@pytest.mark.parametrize("helper", HELPERS)
def test_a_server_that_reuses_addresses_binds_a_reserved_port(helper):
    """uvicorn and `http.server` (the ROS bridge) set SO_REUSEADDR: the
    reservation must not block the server the port was picked for."""
    port = helper()
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        srv.bind(("127.0.0.1", port))
        srv.listen(1)
        with socket.create_connection(("127.0.0.1", port), timeout=2):
            conn, _ = srv.accept()
            conn.close()
    finally:
        srv.close()


@pytest.mark.parametrize("helper", HELPERS)
def test_a_reserved_port_with_no_server_refuses_a_connection(helper):
    """The "dead URL" uses: nothing answers there."""
    port = helper()
    with pytest.raises(ConnectionRefusedError):
        socket.create_connection(("127.0.0.1", port), timeout=2).close()


def test_the_old_helper_fails_the_reservation_check():
    """Criterion 3, kept in the suite: the check above fails on the old
    body, so it tests the reservation and not the kernel's luck."""
    port = old_free_port()
    s = stranger_takes(port)
    try:
        assert s is not None
    finally:
        if s is not None:
            s.close()


def test_ports_picked_one_after_another_differ():
    """FakeStack picks four in a row; the old helper could hand back a port
    it had just closed."""
    got = [ports.free_port() for _ in range(64)]
    assert len(set(got)) == len(got)
