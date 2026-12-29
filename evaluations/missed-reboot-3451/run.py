# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/missed-reboot-3451/run.py

3.451.A: a motor-board reboot that `robot/hardware_robot.py` does not see,
shown on both firmwares. The simulator only.

`HardwareRobot` runs in a process of its own (`host()` below) and re-sends
its standing command every 50 ms (`advance()`), as the robot server's wheel
loop does. The fake motor board runs here, on its pty. One run:

1. (`start`: the host starts while the board boots, and its set-up is lost)
   the board starts with its clock at `age_ms`; 40 and 50 are asked of the
   lamps; the car drives `travel_cm` and stands;
2. the board reboots and sends nothing for `silent_ms`;
3. 1 s after its first frame: the reboots the host counted, the heartbeat
   the board holds, the lamps on the board and as the host reports them;
4. the host drives at 0.3 m/s for 1 s and is killed (SIGKILL). The wheels'
   run after the kill is read off the simulated wheels.

    python evaluations/missed-reboot-3451/run.py <out.jsonl> [--runs 5] [--jobs 8]
"""

import argparse
import json
import math
import os
import signal
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

PERIOD_S = 0.05
DRIVE_M_S = 0.3
LAMPS = (40, 50)


def host(port: str) -> None:
    """The robot server's half: one JSON request a line in, one answer out."""
    from robot.hardware_robot import HardwareRobot

    robot = HardwareRobot(port)

    def loop():
        while True:
            time.sleep(PERIOD_S)
            robot.advance(PERIOD_S)

    threading.Thread(target=loop, daemon=True).start()
    for line in sys.stdin:
        ask = json.loads(line)
        out = {}
        try:
            if "drive" in ask:
                w = ask["drive"] / robot.wheel_radius_m
                robot.set_wheel_velocity(w, w)
            if "lamps" in ask:
                robot.set_lights(*ask["lamps"])
        except Exception as e:  # noqa: BLE001 -- the parent judges it
            out["error"] = f"{type(e).__name__}: {e}"
        fb = robot.feedback_status()
        out.update(frames=fb["frames"], reboots=fb["board_reboots"], fresh=fb["fresh"],
                   fork=fb["fork_firmware"], lights=robot.lights_status())
        print(json.dumps(out), flush=True)


class Body:
    """Two wheels on a floor with no walls: the angle each has turned."""

    def __init__(self):
        self.rad, self.w = [0.0, 0.0], [0.0, 0.0]

    def set_wheel_velocity(self, left, right):
        self.w = [left, right]

    def advance(self, dt):
        self.rad = [r + w * dt for r, w in zip(self.rad, self.w)]

    def get_wheel_state(self):
        side = [{"position_rad": r, "velocity_rad_s": w} for r, w in zip(self.rad, self.w)]
        return {"usable": True, "left": side[0], "right": side[1], "wheel_radius_m": 0.04}

    def travel_m(self):
        return sum(self.rad) / 2.0 * 0.04


def wait(cond, timeout_s):
    end = time.monotonic() + timeout_s
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.005)
    return False


def one(cell: dict) -> dict:
    from sim.fake_esp32 import FakeEsp32

    body = Body()
    row = dict(cell)
    board = FakeEsp32(body, firmware=cell["firmware"], millis_at_boot=cell["age_ms"])
    if cell["cell"] == "start":
        board.silent_until = math.inf       # still booting when the host starts
    child = subprocess.Popen([sys.executable, os.path.abspath(__file__), "--host", board.path],
                             cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)

    def ask(**kw):
        child.stdin.write(json.dumps(kw) + "\n")
        child.stdin.flush()
        return json.loads(child.stdout.readline())

    try:
        if cell["cell"] == "start":
            # The host's set-up lands before the board's boot ends, and is
            # lost: what the UART does with it before Serial.begin().
            assert wait(lambda: board.heartbeat_ms == 200, 10), "no set-up"
            ask(lamps=LAMPS)
            assert wait(lambda: board.lights == list(LAMPS), 2)
        else:
            assert wait(lambda: ask()["frames"] >= 3, 10), "no feedback"
            ask(lamps=LAMPS)
            assert wait(lambda: board.lights == list(LAMPS) and board.heartbeat_ms == 200, 2)
        if cell["travel_cm"]:
            at = body.travel_m()
            assert "error" not in ask(drive=0.1)
            assert wait(lambda: body.travel_m() - at >= cell["travel_cm"] / 100.0 - 0.003, 10)
            ask(drive=0.0)
            time.sleep(0.2)
        row["travel_true_cm"] = round(body.travel_m() * 100, 2)
        if cell["young_ms"] is not None:
            # A board that reboots `young_ms` after a boot the host saw: its
            # clock is set back here as that boot would have left it.
            with board.lock:
                board._millis_start = 0
                board._booted_at = time.monotonic()
            before = ask()["frames"]
            time.sleep(cell["young_ms"] / 1000.0)
            row["frames_young"] = ask()["frames"] - before
        r0 = ask()["reboots"]
        row["ms_before"] = board.millis()
        board.silent_until = time.monotonic() + cell["silent_ms"] / 1000.0
        board.reboot()
        time.sleep(cell["silent_ms"] / 1000.0 + 1.0)
        said = ask()
        row.update(seen=said["reboots"] - r0, heartbeat_ms=board.heartbeat_ms,
                   lamps_board=list(board.lights),
                   lamps_said=[said["lights"]["base"], said["lights"]["head"]],
                   lamps_said_sent=said["lights"]["sent"])
        row["drive_error"] = ask(drive=DRIVE_M_S).get("error")
        time.sleep(1.0)
        said = ask()
        row.update(seen_at_kill=said["reboots"] - r0, heartbeat_at_kill_ms=board.heartbeat_ms,
                   driving_at_kill=board.setpoint == [DRIVE_M_S, DRIVE_M_S])
        os.kill(child.pid, signal.SIGKILL)
        t0, at = time.monotonic(), body.travel_m()
        child.wait()
        stopped = wait(lambda: board.setpoint == [0.0, 0.0], 5.0)
        row["run_s"] = round(time.monotonic() - t0, 3) if stopped else None
        time.sleep(0.05)
        row["run_cm"] = round((body.travel_m() - at) * 100, 1)
        assert math.isfinite(row["run_cm"])
    except Exception as e:  # noqa: BLE001 -- a void run is a row, never dropped
        row["void"] = f"{type(e).__name__}: {e}"
    finally:
        child.kill()
        child.wait()
        board.close()
    return row


def cells(runs: int) -> list:
    out = []

    def add(name, firmware, n=1, travel_cm=0, age_ms=10_000, young_ms=None, silent_ms=2000):
        for i in range(n):
            out.append({"cell": name, "firmware": firmware, "run": i, "travel_cm": travel_cm,
                        "age_ms": age_ms, "young_ms": young_ms, "silent_ms": silent_ms})

    for fw in ("stock", "fork"):
        add("seen", fw, runs, travel_cm=12)
        add("start", fw, runs)
    add("missed", "stock", runs)
    add("missed", "fork", runs, young_ms=1800)
    for cm in (1, 2, 3, 4, 5, 7, 10):
        add("edge-travel", "stock", travel_cm=cm)
    for young in (1800, 2100, 2600):
        for silent in (1700, 2000, 2400):
            add("edge-age", "fork", young_ms=young, silent_ms=silent)
    return out


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("out")
    p.add_argument("--runs", type=int, default=5)
    p.add_argument("--jobs", type=int, default=8)
    a = p.parse_args()
    todo = cells(a.runs)
    with ThreadPoolExecutor(a.jobs) as pool:
        rows = list(pool.map(one, todo))
    Path(a.out).write_text("".join(json.dumps(r) + "\n" for r in rows))
    for r in rows:
        print(f"{r['cell']:12}{r['firmware']:6} travel {r['travel_cm']:>2} young {r['young_ms']} "
              f"silent {r['silent_ms']}: " + (f"VOID {r['void']}" if "void" in r else
              f"seen {r['seen']} hb {r['heartbeat_ms']} lamps {r['lamps_board']} said {r['lamps_said']} "
              f"run {r['run_s']} s {r['run_cm']} cm"))


if __name__ == "__main__":
    if sys.argv[1:2] == ["--host"]:
        host(sys.argv[2])
    else:
        main()
