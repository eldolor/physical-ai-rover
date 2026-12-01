# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
robot/serial_port.py

3.266 / Y5 (audit L2): `open_serial`, moved out of `robot/hardware_robot.py`
so the D500 lidar driver (`robot/lidar_ld19.py`) no longer imports the motor
board's driver. Both drivers use it; neither imports the other.
`robot.hardware_robot.open_serial` stays importable (re-exported there).
"""

import fcntl
import os
import termios


def open_serial(port: str, baud: int = 115200, read_only: bool = False) -> int:
    """Open `port` raw at `baud` (8N1, no echo, no flow control) and return
    a blocking fd, without ever waiting on the line (3.238).

    `tty.setraw()` applies its settings with `TCSAFLUSH`, which first waits
    for the port's output to drain. After a boot `/dev/ttyTHS1` is at its
    defaults (9600 baud, echo on) while the board streams frames at 115200:
    every byte it receives is echoed back out at 9600, the output never
    drains, and the robot server hung in `set_termios` before binding :8000.
    Here nothing waits: the open is `O_NONBLOCK` (no wait for a carrier
    either), the baud, raw mode and `CLOCAL` go in one `TCSANOW` call
    (never waits), then `tcflush` (never waits) discards the echo backlog
    and what arrived at the old baud. The settings are read back (a refused
    one raises), and `O_NONBLOCK` is cleared, so the reader's `select()` + `os.read()` and `_send()`'s
    `os.write()` behave as they always have.

    `read_only` (3.238.C, the D500 lidar's port, `robot/lidar_ld19.py`) opens
    `O_RDONLY`: echo belongs to the line discipline, not the fd, so a read-only
    open is no exemption from the drain and gets the same set-up."""
    speed = getattr(termios, f"B{baud}", None)
    if speed is None:
        raise ValueError(f"no termios speed for {baud} baud")
    fd = os.open(port, (os.O_RDONLY if read_only else os.O_RDWR)
                 | os.O_NOCTTY | os.O_NONBLOCK)
    try:
        iflag, oflag, cflag, lflag, _, _, cc = termios.tcgetattr(fd)
        # cfmakeraw(3), plus no software flow control, which would put
        # XON/XOFF bytes into the JSON or stall a write on a stray XOFF.
        iflag &= ~(termios.IGNBRK | termios.BRKINT | termios.PARMRK
                   | termios.ISTRIP | termios.INLCR | termios.IGNCR
                   | termios.ICRNL | termios.IXON | termios.IXOFF
                   | termios.IXANY | termios.INPCK)
        oflag &= ~termios.OPOST
        lflag &= ~(termios.ECHO | termios.ECHONL | termios.ICANON
                   | termios.ISIG | termios.IEXTEN)
        # 8N1, receiver on, modem lines ignored, no hardware flow control
        # (the board's UART has no RTS/CTS: on, a write would wait for good).
        cflag &= ~(termios.CSIZE | termios.PARENB | termios.CSTOPB
                   | getattr(termios, "CRTSCTS", 0))
        cflag |= termios.CS8 | termios.CREAD | termios.CLOCAL
        cc = list(cc)
        cc[termios.VMIN] = 1
        cc[termios.VTIME] = 0
        termios.tcsetattr(fd, termios.TCSANOW,
                          [iflag, oflag, cflag, lflag, speed, speed, cc])
        # After the set, so no echo can queue behind the flush: the echo
        # backlog would otherwise go out ahead of the first `T:136`.
        termios.tcflush(fd, termios.TCIOFLUSH)
        # tcsetattr succeeds if ANY change took; check the ones the link needs.
        got = termios.tcgetattr(fd)
        if (got[4] != speed or got[5] != speed
                or got[2] & termios.CSIZE != termios.CS8
                or got[3] & (termios.ECHO | termios.ICANON)):
            raise OSError(f"{port}: the port refused raw {baud} 8N1")
        flags = fcntl.fcntl(fd, fcntl.F_GETFL)
        fcntl.fcntl(fd, fcntl.F_SETFL, flags & ~os.O_NONBLOCK)
    except BaseException:
        os.close(fd)
        raise
    return fd
