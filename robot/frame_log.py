# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
robot/frame_log.py

`PLAN-ros-alignment.md` 3.331.B -- the motor board's frame log: every line
read off the board and every command sent to it, one JSON object a line,
for the attended Rover session (3.329.D). Off unless `ROBOT_FRAME_LOG`
names a directory; `robot/factory.py` reads it, `robot/hardware_robot.py`
and `robot/board_http.py` feed it.

**Never in the loop's way.** A producer -- the serial reader, the wheel
loop's `_send()`, the web route's sender -- only puts a dict on a bounded
queue (`put_nowait`); one thread of its own formats and writes. A full
queue drops the row and counts it (`dropped`); every row offered takes a
`seq`, so a gap in the file is a drop. Nothing here raises into a producer.

**Bounded on disk.** The file stops at `max_bytes` with one `cap` line;
rows past it are counted (`capped`), never written. A write error (a full
disk) stops the writer the same way, its reason in `error`. Each row is
one unbuffered write, so a killed server loses at most the rows still
queued.

The record (3.331.B's B2): `seq`, `dir`, `mono` (`time.monotonic()` of the
event) and `wall` (`time.time()` of the same instant) on every row; the
rest per `dir` (`rx`, `tx`, `dl`, `gone`, `cap`), as the section file
lists them.
"""

import json
import logging
import os
import queue
import threading
import time
from typing import Optional

log = logging.getLogger("robot.frame_log")

QUEUE_MAX = 4096                # about a minute at the web route's 60 rows a second
DEFAULT_MAX_MB = 2048
CLOSE_DRAIN_S = 2.0             # what close() waits for the queue to reach the file
_RESERVE = 1024                 # bytes kept under the cap for the `cap` line


class ShortWrite(OSError):
    """The disk took part of a row: `written` bytes of it are in the file."""

    def __init__(self, written: int, size: int):
        super().__init__(f"a short write: {written} of {size} bytes")
        self.written = written


def _plain(o):
    """A line read off the board arrives as bytes; anything else as its text."""
    if isinstance(o, (bytes, bytearray)):
        return bytes(o).decode("utf-8", "backslashreplace")
    return str(o)


def stamp() -> tuple:
    """(monotonic, wall) of one instant, taken together."""
    return time.monotonic(), time.time()


class FrameLog:
    def __init__(self, directory: str, max_bytes: int = DEFAULT_MAX_MB << 20,
                 queue_max: int = QUEUE_MAX):
        if not directory:
            raise ValueError("the frame log needs a directory")
        if max_bytes <= _RESERVE:
            raise ValueError(f"the frame log's cap must be above {_RESERVE} bytes, got {max_bytes}")
        os.makedirs(directory, exist_ok=True)
        # Named by the server's start time (UTC), with the pid so two robots
        # started in one second never share a file; "x" never appends to one.
        name = time.strftime("frames-%Y%m%dT%H%M%SZ", time.gmtime()) + f"-{os.getpid()}"
        for n in range(100):
            path = os.path.join(directory, name + (f"-{n}" if n else "") + ".jsonl")
            try:
                # Unbuffered: each row is one write of its own, so a full disk
                # fails that row's write and `rows` never counts a row the
                # file lacks; nothing is left in a buffer to land later (review).
                self._file = open(path, "xb", buffering=0)
                break
            except FileExistsError:
                continue
        else:
            raise OSError(f"no free frame-log name under {directory!r}")
        self.path = path
        self.max_bytes = int(max_bytes)
        self._queue: "queue.Queue" = queue.Queue(maxsize=queue_max)
        # Taken for a row's seq and its place in the queue together, so the
        # file's order is the seq's order.
        self._lock = threading.Lock()
        self._seq = 0
        self._next_id = 0
        self.dropped = 0            # rows a full queue refused
        self.capped = 0             # rows that came after the cap or an error
        self.after_close = 0        # rows put after close() began (review)
        self.rows = 0               # rows written
        self.bytes = 0
        self.error: Optional[str] = None
        self._stopped = False       # the writer has written its last row
        self._closing = False
        self._thread = threading.Thread(target=self._writer, name="frame-log", daemon=True)
        self._thread.start()

    # ---------- the producers' side: never blocks, never raises ----------

    def command_id(self) -> int:
        with self._lock:
            self._next_id += 1
            return self._next_id

    def put(self, row: dict) -> None:
        """Queue one row (`dir`, `mono`, `wall` and the rest already in it)."""
        try:
            with self._lock:
                row["seq"] = self._seq
                self._seq += 1
                if self._closing:
                    self.after_close += 1
                    return
                try:
                    self._queue.put_nowait(row)
                except queue.Full:
                    self.dropped += 1
        except Exception:  # noqa: BLE001 -- a log is never why a stop did not go out
            pass

    def status(self) -> dict:
        with self._lock:
            return {"path": self.path, "rows": self.rows, "dropped": self.dropped,
                    "capped": self.capped, "after_close": self.after_close,
                    "queued": self._queue.qsize(),
                    "bytes": self.bytes, "max_bytes": self.max_bytes, "error": self.error}

    def close(self, timeout_s: float = CLOSE_DRAIN_S) -> None:
        """Write what is queued (up to `timeout_s`), then close the file."""
        with self._lock:
            if self._closing:
                return
            self._closing = True
        self._thread.join(timeout=timeout_s)
        if self._thread.is_alive():
            log.warning("frame log %s: %d rows still queued at close", self.path,
                        self._queue.qsize())
            return              # the daemon writer still owns the file

    # ---------- the writer thread ----------

    def _line(self, row: dict) -> str:
        return json.dumps(row, separators=(",", ":"), allow_nan=False, default=_plain) + "\n"

    def _write(self, text: str) -> None:
        """One line to the file (the seam a test stalls). A short write is an
        error: the disk took part of the row."""
        data = text.encode("utf-8")
        n = self._file.write(data)
        if n != len(data):
            raise ShortWrite(n or 0, len(data))

    def _stop(self, why: str, row: dict, after_error: bool = False) -> None:
        """The last line: the cap or a write error; then no more. After an
        error that left part of a row in the file it starts on a new line."""
        self._stopped = True
        log.warning("frame log %s stopped: %s", self.path, why)
        try:
            self._write(("\n" if after_error else "") + self._line(row))
        except Exception:  # noqa: BLE001
            pass

    def _take_one(self, row: dict) -> None:
        if self._stopped:
            with self._lock:
                self.capped += 1
            return
        try:
            text = self._line(row)
        except (TypeError, ValueError) as e:
            text = self._line({"seq": row.get("seq"), "dir": "bad", "mono": row.get("mono"),
                               "error": f"{type(e).__name__}: {e}"[:200]})
        size = len(text.encode("utf-8"))
        if self.bytes + size > self.max_bytes - _RESERVE:
            with self._lock:
                self.capped += 1
            mono, wall = stamp()
            self._stop(f"size cap {self.max_bytes} bytes reached",
                       {"seq": None, "dir": "cap", "mono": mono, "wall": wall,
                        "max_bytes": self.max_bytes, "bytes": self.bytes})
            return
        try:
            self._write(text)
        except Exception as e:  # noqa: BLE001 -- OSError (a full disk), anything else
            with self._lock:
                self.error = f"{type(e).__name__}: {e}"[:200]
                self.capped += 1
            mono, wall = stamp()
            # A blank line would stop a JSONL reader: a newline only after a
            # partial row (review).
            self._stop(self.error, {"seq": None, "dir": "cap", "mono": mono, "wall": wall,
                                    "error": self.error},
                       after_error=isinstance(e, ShortWrite) and e.written > 0)
            return
        with self._lock:
            self.rows += 1
            self.bytes += size

    def _writer(self) -> None:
        try:
            while True:
                try:
                    row = self._queue.get(timeout=0.1)
                except queue.Empty:
                    if self._closing:
                        return
                    continue
                self._take_one(row)
                while True:                     # drain what is there
                    try:
                        row = self._queue.get_nowait()
                    except queue.Empty:
                        break
                    self._take_one(row)
        finally:
            try:
                self._file.close()
            except Exception:  # noqa: BLE001
                pass


def from_env() -> Optional[FrameLog]:
    """The frame log `ROBOT_FRAME_LOG` asks for, or None when it is unset or
    empty. A directory that cannot be made or written raises: a log asked
    for and silently absent is the run-book's check 3b failing (3.331.B B1)."""
    directory = os.environ.get("ROBOT_FRAME_LOG", "").strip()
    if not directory:
        return None
    raw = os.environ.get("ROBOT_FRAME_LOG_MAX_MB", "").strip()
    try:
        mb = float(raw) if raw else float(DEFAULT_MAX_MB)
    except ValueError:
        raise ValueError(f"ROBOT_FRAME_LOG_MAX_MB must be a number of MB, got {raw!r}") from None
    if not mb > 0 or mb != mb or mb == float("inf"):
        raise ValueError(f"ROBOT_FRAME_LOG_MAX_MB must be positive and finite, got {raw!r}")
    return FrameLog(directory, max_bytes=int(mb * (1 << 20)))
