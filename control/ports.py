# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
control/ports.py

`free_port()`: a free TCP port on 127.0.0.1 for a server this process is
about to start, kept from everyone else until that server binds it
(PLAN-ros-alignment.md 3.426, moved here from `tests/ports.py` by 3.429 so
the drills can use it; `tests/ports.py` re-exports it).

Binding port 0 and closing the socket hands back a port that is free for
anyone to take before the server binds it: another program's server, or
any outgoing connection's local port. The server then dies at start-up
with "address already in use" (3.426's and 3.429's cause tests show it).

Here the port is left in TIME_WAIT instead: a connection to it is made and
accepted, and the accepted side closes first. For the next 60 s (Linux's
TIME_WAIT) the kernel refuses a plain bind on it and never hands it out for
port 0 or an outgoing connection. A server that sets SO_REUSEADDR still
binds it: uvicorn and `http.server` both do. Nothing listens there, so a
connection to it is refused, which the "dead URL" tests rely on.

The reservation lasts as long as TIME_WAIT, 60 s, so pick the port just
before its server starts, not ahead of a wait that can take as long.

Standard library only: the brain server imports `control.drills`, and
`tests/manual_*.py` scripts run by hand use this too.
"""

import socket


def free_port(host: str = "127.0.0.1") -> int:
    with socket.socket() as srv:
        # Port 0 is bound before SO_REUSEADDR is set, so the kernel picks a
        # port nobody holds, TIME_WAIT included. The option is set before
        # listen() because the accepted socket, and its TIME_WAIT, inherit
        # it: that is what lets the real server bind the port afterwards.
        srv.bind((host, 0))
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.listen(1)
        addr = srv.getsockname()
        with socket.create_connection(addr, timeout=5) as cli:
            conn, _ = srv.accept()
            conn.close()                  # this side closes first: TIME_WAIT is here
            cli.recv(1)                   # wait for its FIN, so the close completes
        return addr[1]
