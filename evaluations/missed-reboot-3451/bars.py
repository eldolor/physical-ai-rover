# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/missed-reboot-3451/bars.py

3.451.A's ten bars, measured (the section file has their text). The simulator
only. Bar 10 (each part has a test that fails without it) is
`tests/test_missed_reboot_3451.py`'s; the other nine are rows here.

A boot is modeled deaf as well as silent: `sim/fake_esp32.py` obeys commands
while it sends nothing, and a real board has no loop() then. `Boot` wraps one
fake board from outside: until the boot ends every line is dropped and every
web request is lost. It logs every line obeyed and every frame sent.

Where the host is killed, or its wheel loop dies, `HardwareRobot` runs in a
process of its own (`host()`); elsewhere it runs here.

    python evaluations/missed-reboot-3451/bars.py <out.jsonl> --try      one run a cell, not counted
    python evaluations/missed-reboot-3451/bars.py evaluations/missed-reboot-3451/counted.jsonl --counted
                                                              the counted runs, once
    python evaluations/missed-reboot-3451/bars.py <out.jsonl> --judge    judge saved rows
"""

import argparse
import collections
import itertools
import json
import math
import os
import random
import select
import signal
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
sys.path.insert(0, str(HERE))

from run import DRIVE_M_S, LAMPS, PERIOD_S, Body, wait  # noqa: E402

FIRMWARES = ("stock", "fork")
FORCED_S = 0.05                 # bar 4's refresh
ASK_TIMEOUT_S = 20.0            # a host that never answers is a void row
SLOW_WRITE_S = 0.005            # bar 7: how long one refresh line takes to write
COUNTED = HERE / "counted.jsonl"        # the one counted file: never a second
# The host zeroes a command 0.25 s after the last frame (FEEDBACK_STALE_S),
# seen at the reader's next pass, at most its 0.1 s select() later.
ZEROED_S = 0.25 + 0.10


# ---------- the host, in a process of its own ----------

def host(port: str, opts: dict) -> None:
    from robot import hardware_robot as hr

    if opts.get("refresh_s") is not None:
        hr.SET_UP_REFRESH_S = opts["refresh_s"]
    robot = hr.HardwareRobot(port, command_url=opts.get("url"),
                             set_up_refresh=opts.get("refresh", True))
    alive = threading.Event()
    alive.set()

    def loop():
        while alive.is_set():
            time.sleep(PERIOD_S)
            try:
                robot.advance(PERIOD_S)
            except hr.WheelFeedbackLost:
                pass                    # the server's loop goes on too

    threading.Thread(target=loop, daemon=True).start()
    for line in sys.stdin:
        ask, out = json.loads(line), {}
        try:
            if "drive" in ask:
                w = ask["drive"] / robot.wheel_radius_m
                robot.set_wheel_velocity(w, w)
            if "lamps" in ask:
                robot.set_lights(*ask["lamps"])
            if "loop_dies" in ask:
                alive.clear()
        except Exception as e:  # noqa: BLE001 -- the parent judges it
            out["error"] = f"{type(e).__name__}: {e}"
        fb = robot.feedback_status()
        out.update(frames=fb["frames"], reboots=fb["board_reboots"],
                   resends=fb["set_up_resends"], zeroed=fb["stale_zeroed"])
        print(json.dumps(out), flush=True)


class Host:
    def __init__(self, port, **opts):
        self.child = subprocess.Popen(
            [sys.executable, os.path.abspath(__file__), "--host", port, json.dumps(opts)],
            cwd=HERE.parents[1], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)

    def ask(self, **kw):
        self.child.stdin.write(json.dumps(kw) + "\n")
        self.child.stdin.flush()
        # One line out for one line in, so nothing waits in the file's buffer.
        if not select.select([self.child.stdout], [], [], ASK_TIMEOUT_S)[0]:
            raise TimeoutError(f"the host did not answer {kw} in {ASK_TIMEOUT_S:g} s")
        return json.loads(self.child.stdout.readline())

    def kill(self):
        os.kill(self.child.pid, signal.SIGKILL)

    def close(self):
        self.child.kill()
        self.child.wait()


# ---------- the board, with a real boot ----------

class Boot:
    """One fake board, wrapped: `obeyed` is (time, command) for each line it
    acted on, `dropped` for each it did not, `frames` when each frame left."""

    def __init__(self, firmware, age_ms=10_000, web=False, booting=False):
        from sim.fake_esp32 import FakeEsp32, FakeEsp32Http

        self.body = Body()
        self.deaf_until = math.inf if booting else 0.0
        self.obeyed, self.dropped, self.frames = [], [], []
        self.lose = lambda cmd, now: False      # a line lost on the wire
        self.board = b = FakeEsp32(self.body, firmware=firmware, millis_at_boot=age_ms)
        if booting:
            b.silent_until = math.inf
        handle, write = b._handle, b._write

        def deaf_handle(line):
            now = time.monotonic()
            try:
                cmd = json.loads(line)
            except ValueError:
                cmd = None
            if now < self.deaf_until or self.lose(cmd, now):
                self.dropped.append((now, cmd))
                return
            handle(line)
            self.obeyed.append((time.monotonic(), cmd))

        def noted_write(obj):
            self.frames.append(time.monotonic())
            return write(obj)

        b._handle, b._write = deaf_handle, noted_write
        self.face = FakeEsp32Http(b) if web else None
        if web and booting:
            self.face.lose_next(10 ** 6, hang_s=0.3)

    def end_boot(self, after_s):
        """Frames and commands from `after_s` from now."""
        at = time.monotonic() + after_s
        self.board.silent_until = self.deaf_until = at
        if self.face is not None:
            self.face.lose_next(10 ** 6, hang_s=0.3)
            t = threading.Timer(after_s, lambda: self.face.lose_next(0))
            t.daemon = True
            t.start()

    def reboot(self, silent_s):
        self.end_boot(silent_s)
        self.board.reboot()

    def first_frame_after(self, t):
        assert wait(lambda: self.frames and self.frames[-1] >= t, 5), "no frame after the boot"
        return next(f for f in self.frames if f >= t)

    def times(self, t_type, since, want=None):
        return [t for t, c in list(self.obeyed) if t >= since and isinstance(c, dict)
                and c.get("T") == t_type and (want is None or c == want)]

    def close(self):
        if self.face is not None:
            self.face.close()
        self.board.close()


LAMPS_CMD = {"T": 132, "IO4": LAMPS[0], "IO5": LAMPS[1]}


def after(ts, t0):
    return round(ts[0] - t0, 4) if ts else None


# ---------- bars 1, 2, 3 and 9: a reboot, then a drive and a kill ----------

def reboot_run(cell):
    web = cell["route"] == "web"
    start = cell["cell"].startswith("start")
    b = Boot(cell["firmware"], web=web, booting=start)
    # Bar 1's own cells run part 1 alone. A silence leaves the refresh
    # overdue, so it would go right after the first frame and hide a part 1
    # that did nothing (Thermos).
    h = Host(b.board.path, refresh=cell["refresh"], **({"url": b.face.url} if web else {}))
    try:
        if start:
            # The set-up and the lamps are sent while the board boots.
            if web:
                assert wait(lambda: b.face.requests >= 1, 10), "no set-up tried"
            else:
                assert wait(lambda: any(c and c.get("T") == 136 for _, c in list(b.dropped)), 10)
            h.ask(lamps=LAMPS)
            time.sleep(0.5)
            r0, t0 = 0, time.monotonic()
            b.end_boot(0.2)
        else:
            assert wait(lambda: h.ask()["frames"] >= 3, 10), "no feedback"
            h.ask(lamps=LAMPS)
            assert wait(lambda: b.board.lights == list(LAMPS) and b.board.heartbeat_ms == 200, 2)
            if cell["travel_cm"]:
                assert "error" not in h.ask(drive=0.1)
                assert wait(lambda: b.body.travel_m() >= cell["travel_cm"] / 100.0 - 0.003, 10)
                h.ask(drive=0.0)
                time.sleep(0.2)
            if cell["young_ms"] is not None:
                with b.board.lock:      # as a boot the host saw would leave the clock
                    b.board._millis_start = 0
                    b.board._booted_at = time.monotonic()
                time.sleep(cell["young_ms"] / 1000.0)
            r0, t0 = h.ask()["reboots"], time.monotonic()
            if cell["cell"] == "lost":
                # Part 1's lines lost on the wire: what comes in the first
                # 0.5 s. Armed before the reboot, so none slips through.
                def lose(cmd, now):
                    heard = next((f for f in list(b.frames) if f >= t0 + 1.0), now)
                    return (isinstance(cmd, dict) and cmd.get("T") in (136, 132)
                            and now < heard + 0.5)
                b.lose = lose
            b.reboot(cell["silent_ms"] / 1000.0)
            assert b.board.heartbeat_ms == 3000
        # From inside the silence (0.2 s at least): a frame that was already
        # being built at the reboot is not the first one after it (review).
        first = b.first_frame_after(b.deaf_until - 0.05)
        time.sleep(1.5 if cell["cell"] == "lost" else 0.8)
        said = h.ask()
        out = {"seen": said["reboots"] - r0, "resends": said["resends"],
               "hb_after_s": after(b.times(136, first), first),
               "lamps_after_s": after(b.times(132, first, LAMPS_CMD), first),
               "set_ups_in_half_s": sum(t < first + 0.5 for t in b.times(136, first)),
               "lost_lines": sum(t >= first for t, _ in list(b.dropped)),
               "heartbeat_ms": b.board.heartbeat_ms, "lamps": list(b.board.lights)}
        if web:
            return out
        out["drive_error"] = h.ask(drive=DRIVE_M_S).get("error")
        time.sleep(random.uniform(0.6, 1.0))
        out["driving_at_kill"] = b.board.setpoint == [DRIVE_M_S, DRIVE_M_S]
        h.kill()
        t, at = time.monotonic(), b.body.travel_m()
        stopped = wait(lambda: b.board.setpoint == [0.0, 0.0], 5.0)
        out["run_s"] = round(time.monotonic() - t, 3) if stopped else None
        time.sleep(0.05)
        out["run_cm"] = round((b.body.travel_m() - at) * 100, 2)
        return out
    finally:
        h.close()
        b.close()


# ---------- bar 4: the wheel loop dies and the reader lives ----------

def loop_dies_run(cell):
    b = Boot(cell["firmware"])
    h = Host(b.board.path, refresh_s=FORCED_S)
    try:
        assert wait(lambda: h.ask()["frames"] >= 3, 10), "no feedback"
        assert "error" not in h.ask(drive=DRIVE_M_S)
        time.sleep(random.uniform(0.5, 0.8))
        assert b.board.setpoint == [DRIVE_M_S, DRIVE_M_S]
        h.ask(loop_dies=1)
        stopped = wait(lambda: b.board.setpoint == [0.0, 0.0], 5.0)
        time.sleep(0.5)
        last = b.times(1, 0.0)[-1]
        zero = [(t, cause) for _, t, sp, cause in b.board.setpoint_history()
                if t > last and sp == (0.0, 0.0)]
        return {"stopped": stopped, "stop_s": round(zero[0][0] - last, 4) if zero else None,
                "cause": zero[0][1] if zero else None,
                "refreshes_before_stop": sum(t <= zero[0][0] for t in b.times(136, last)) if zero else None,
                "refreshes_after_stop": sum(t > zero[0][0] for t in b.times(136, last)) if zero else None,
                "alive": h.ask()["frames"] > 0}
    finally:
        h.close()
        b.close()


# ---------- bar 5: no wheel moves, standing or driving ----------

def standing_run(cell):
    b = Boot(cell["firmware"])
    h = Host(b.board.path)
    try:
        assert wait(lambda: h.ask()["frames"] >= 3, 10), "no feedback"
        h.ask(lamps=LAMPS)
        n, t0 = len(b.board.setpoint_history()), time.monotonic()
        time.sleep(10.0)
        b.board.silent_until = time.monotonic() + 1.5       # one re-send, no reboot
        time.sleep(10.0)
        return {"setpoint_changes": len(b.board.setpoint_history()) - n,
                "travel_m": b.body.travel_m(), "refreshes": len(b.times(136, t0)),
                "resends": h.ask()["resends"]}
    finally:
        h.close()
        b.close()


def driving_run(cell):
    b = Boot(cell["firmware"])
    h = Host(b.board.path)
    try:
        assert wait(lambda: h.ask()["frames"] >= 3, 10), "no feedback"
        h.ask(lamps=LAMPS)
        n, t0 = len(b.board.setpoint_history()), time.monotonic()
        assert "error" not in h.ask(drive=DRIVE_M_S)
        time.sleep(10.0)
        with b.board.lock:
            b.board._advance_guarded()
            now, went = b.board._advanced_at, b.body.travel_m()
            log = list(b.board.setpoint_log)[n:]
        return {"setpoint_changes": len(log), "causes": [e[3] for e in log],
                "speed_m_s": went / (now - t0), "stood_speed_m_s": went / (now - log[0][1]),
                "refreshes": len(b.times(136, t0))}
    finally:
        h.close()
        b.close()


# ---------- bar 6: the lamps against a refresh without a pause ----------

def in_process(board, **kw):
    from robot.hardware_robot import HardwareRobot

    robot = HardwareRobot(board.path, **kw)
    assert wait(lambda: robot.frames >= 2, 5), "no feedback"
    return robot


def lamps_run(cell):
    """100 bursts of 10 requests from two threads. Every request's value is
    its own, so an older value after a newer one on the wire is a value that
    comes back once another has replaced it."""
    b = Boot(cell["firmware"])
    robot = in_process(b.board)
    values = itertools.count(1)
    going = threading.Event()
    going.set()
    refreshes = [0]

    def hammer():
        while going.is_set():
            robot._send_refresh()
            refreshes[0] += 1
            time.sleep(0)

    t = threading.Thread(target=hammer, daemon=True)
    asked, wrong_settled = [], 0
    pick = threading.Lock()
    try:
        since = time.monotonic()
        t.start()

        def person(last, i):
            for _ in range(5):
                with pick:
                    v = next(values)
                robot.set_lights(v % 256, v // 256)
                last[i] = [v % 256, v // 256]
                asked.append(v)

        for _ in range(100):
            last = [None, None]
            two = [threading.Thread(target=person, args=(last, i)) for i in range(2)]
            [x.start() for x in two]
            [x.join() for x in two]
            wait(lambda: b.board.lights in last, 1.0)
            time.sleep(0.01)            # refreshes go on: it must stay
            s = robot.lights_status()
            if b.board.lights not in last or b.board.lights != [s["base"], s["head"]]:
                wrong_settled += 1
    finally:
        going.clear()
        t.join(2)
        robot.close()
        b.close()
    wire = [(c["IO4"], c["IO5"]) for at, c in b.obeyed if at >= since and c.get("T") == 132]
    runs = [v for v, _ in itertools.groupby(wire)]
    return {"requests": len(asked), "refreshes": refreshes[0], "wrong_settled": wrong_settled,
            "older_after_newer": len(runs) - len(set(runs)), "values_on_wire": len(set(runs))}


# ---------- bar 7: a stop is never delayed ----------

def stop_serial_run(cell):
    """The refresh due on every pass of the reader (`SET_UP_REFRESH_S` 0), a
    pass every 10 ms, each of its lines SLOW_WRITE_S in the writing, and the
    frame log on: stops land inside a refresh. Counted for each stop: whether
    one was in flight at the call, and how many refreshes finished a line
    between the call and the stop's own line."""
    from robot import hardware_robot as hr
    from robot.frame_log import FrameLog

    b = Boot(cell["firmware"])
    b.board.feedback_interval_ms = 10
    wire = []                   # (command, the refresh it is of or None), as written
    current = [None]            # the refresh in flight
    with tempfile.TemporaryDirectory() as d:
        robot = in_process(b.board, frame_log=FrameLog(d))
        write, refresh, ids = robot._write_line, robot._send_refresh, itertools.count()

        def noted(obj):
            of = current[0] if obj["T"] in (136, 132) else None
            if of is not None:
                time.sleep(SLOW_WRITE_S)
            ok = write(obj)
            wire.append((obj, of))
            return ok

        def numbered():
            current[0] = next(ids)
            try:
                refresh()
            finally:
                current[0] = None

        robot._write_line, robot._send_refresh = noted, numbered
        w = DRIVE_M_S / robot.wheel_radius_m
        ahead, met = [], []
        try:
            for _ in range(cell["stops"]):
                robot.set_wheel_velocity(w, w)
                time.sleep(random.uniform(0.0, 0.03))
                at, in_flight = len(wire), current[0] is not None
                robot.stop()
                lines = wire[at:]
                stop = next(i for i, (c, _) in enumerate(lines) if c["T"] == 1)
                assert lines[stop][0] == {"T": 1, "L": 0.0, "R": 0.0}
                ahead.append(len({of for _, of in lines[:stop]}))
                met.append(in_flight)
        finally:
            robot.close()
            b.close()
    refreshes = sum(1 for _, c in b.obeyed if c.get("T") == 136)
    assert hr.SET_UP_REFRESH_S == 0.0
    return {"stops": len(ahead), "most_ahead": max(ahead), "with_one_ahead": ahead.count(1),
            "in_flight": sum(met), "refreshes": refreshes, "ahead": ahead, "met": met}


def stop_web_run(cell):
    """Part 1's set-up queued behind a request on the wire, then a stop: it
    is the next request. And no refresh, with one due on every pass."""
    b = Boot(cell["firmware"], web=True)
    b.face.delay_s = 0.02
    robot = in_process(b.board, command_url=b.face.url, camera_tilt_deg=10.0)
    next_ok = queued = 0
    try:
        assert robot._http.flush(3.0, settled=True)
        n = len(b.times(136, 0.0))
        time.sleep(1.0)
        periodic = len(b.times(136, 0.0)) - n
        for _ in range(cell["stops"]):
            before, asked = len(b.face.received), b.face.requests
            robot._restore_set_up()
            assert wait(lambda: b.face.requests > asked, 1.0)
            with robot._http._cond:
                waiting = len(robot._http._setup)
                robot.stop()            # the condition is an RLock: nothing leaves between
            assert robot._http.flush(2.0)
            got = [c for _, c in b.face.received[before:]]
            queued += waiting >= 1
            next_ok += got[1] == {"T": 1, "L": 0.0, "R": 0.0}
    finally:
        robot.close()
        b.close()
    return {"stops": cell["stops"], "with_set_up_queued": queued, "stop_was_next": next_ok,
            "periodic": periodic, "failed": robot._http.failed}


# ---------- bar 8: a silence that was no reboot ----------

def silence_run(cell):
    b = Boot(cell["firmware"])
    robot = in_process(b.board, gimbal=True)
    going = threading.Event()
    going.set()

    def loop():
        while going.is_set():
            time.sleep(PERIOD_S)
            try:
                robot.advance(PERIOD_S)
            except Exception:  # noqa: BLE001 -- WheelFeedbackLost, as the server's loop
                pass

    t = threading.Thread(target=loop, daemon=True)
    t.start()
    try:
        robot.set_lights(*LAMPS)
        robot.look_step(40.0)
        assert wait(lambda: b.board.lights == list(LAMPS), 2)
        time.sleep(0.5)
        w = DRIVE_M_S / robot.wheel_radius_m
        robot.set_wheel_velocity(w, w)
        time.sleep(0.5)
        if cell["cell"] == "silence-standing":
            robot.stop()
            time.sleep(0.3)
        pan, travel = b.board.gimbal_angles, robot.get_odometry()["distance_m"]
        t0 = time.monotonic()
        b.board.silent_until = t0 + 1.5
        back = b.first_frame_after(t0 + 1.4)
        time.sleep(1.5)
        moves = [(at - t0, sp, cause) for _, at, sp, cause in b.board.setpoint_history() if at >= t0]
        starts = [m for m in moves if m[1] != (0.0, 0.0)]
        zero = [m for m in moves if m[1] == (0.0, 0.0)]
        out = {"resends": robot.set_up_resends, "seen": robot.board_reboots,
               "wheel_starts": len(starts), "setpoint_changes": len(moves),
               "zeroed_after_s": round(zero[0][0], 3) if zero else None,
               "zero_cause": zero[0][2] if zero else None,
               "standing_at_end": b.board.setpoint == [0.0, 0.0],
               "gimbal_commands": len(b.times(133, t0)),
               "pan_moved_deg": round(abs(b.board.gimbal_angles[0] - pan[0]), 3),
               "lamps": list(b.board.lights), "sent_again": len(b.times(136, back)),
               # Any, a zero too: the fix sends no wheel command (bar 8).
               "wheel_lines_after": len(b.times(1, back))}
        out["travel_step_m"] = round(abs(robot.get_odometry()["distance_m"] - travel), 4)
        out["travel_error_m"] = round(abs(robot.get_odometry()["distance_m"] - b.body.travel_m()), 4)
        return out
    finally:
        going.clear()
        t.join(1)
        robot.close()
        b.close()


# ---------- the cells ----------

KINDS = {"reboot": reboot_run, "loop": loop_dies_run, "standing": standing_run,
         "driving": driving_run, "lamps": lamps_run, "stop-serial": stop_serial_run,
         "stop-web": stop_web_run, "silence": silence_run}


def cells(counted):
    n = 5 if counted else 1
    out = []

    def add(kind, cell, times, **kw):
        for i in range(times):
            out.append({"kind": kind, "cell": cell, "run": i, **kw})

    def reboot(cell, fw, times, route="serial", travel_cm=0, young_ms=None, silent_ms=2000,
               refresh=False):
        add("reboot", cell, times, firmware=fw, route=route, travel_cm=travel_cm,
            young_ms=young_ms, silent_ms=silent_ms, refresh=refresh)

    for route in ("serial", "web"):
        for fw in FIRMWARES:
            reboot("missed", fw, n, route, young_ms=1800 if fw == "fork" else None)
            reboot("start", fw, n, route)
            reboot("seen", fw, n, route, travel_cm=12, refresh=True)
        for cm in (1, 2, 3, 4, 5, 7, 10):
            reboot("edge", "stock", n, route, travel_cm=cm)
        for young in (1800, 2100, 2600):
            for silent in (1700, 2000, 2400):
                reboot("edge", "fork", n, route, young_ms=young, silent_ms=silent)
    for fw in FIRMWARES:
        # As shipped, both parts on: bars 1 and 3 again.
        reboot("missed-shipped", fw, n, young_ms=1800 if fw == "fork" else None, refresh=True)
        reboot("start-shipped", fw, n, refresh=True)
        reboot("lost", fw, 10 if counted else 1, young_ms=1800 if fw == "fork" else None,
               refresh=True)
        add("loop", "loop-dies", 10 if counted else 1, firmware=fw)
        add("standing", "standing", 1, firmware=fw)
        add("driving", "driving", 1, firmware=fw)
        add("silence", "silence-standing", 1, firmware=fw)
        add("silence", "silence-driving", 1, firmware=fw)
    # Alone, after the rest: these force the refresh for their whole process.
    add("lamps", "lamps", 1, firmware="fork")
    add("stop-serial", "stop-serial", 1, firmware="fork", stops=200 if counted else 40)
    add("stop-web", "stop-web", 1, firmware="fork", stops=50 if counted else 10)
    return out


def one(cell):
    try:
        return {**cell, **KINDS[cell["kind"]](cell)}
    except Exception as e:  # noqa: BLE001 -- a void run is a row, never dropped
        return {**cell, "void": f"{type(e).__name__}: {e}"}


KEYS = ("kind", "cell", "run", "firmware", "route", "travel_cm", "young_ms", "silent_ms",
        "refresh", "stops")


def judge(rows):
    """Each bar's verdict. A void run fails the bars it belongs to, and so
    does a row that is missing."""
    counted = bool(rows) and all(r["counted"] for r in rows)
    plan = cells(counted)
    print(f"{'COUNTED' if counted else 'NOT COUNTED (a try)'}: {len(rows)} rows of {len(plan)}")

    def keys(xs):
        return collections.Counter(tuple(r.get(k) for k in KEYS) for r in xs)

    whole = keys(rows) == keys(plan)
    if not whole:
        print(f"REFUSED, every bar fails: {sum((keys(plan) - keys(rows)).values())} rows missing, "
              f"{sum((keys(rows) - keys(plan)).values())} not in the plan or there twice")

    class Of(list):
        """The rows of some cells, and how many the plan holds (`due`)."""
        def __init__(self, *names, **kw):
            def mine(xs):
                return [r for r in xs if r["cell"] in names
                        and all(r.get(k) == v for k, v in kw.items())]
            super().__init__(mine(rows))
            self.due = len(mine(plan))

    of = Of

    def bar(name, rs, ok, note):
        def passes(r):
            try:
                return "void" not in r and bool(ok(r))
            except (KeyError, TypeError):       # a number that never came
                return False
        good = sum(passes(r) for r in rs)
        met = whole and good == len(rs) == rs.due > 0
        print(f"{'MET   ' if met else 'FAILED'} {name}: {good} of {rs.due}; {note}")

    def span(rs, key):
        got = [r[key] for r in rs if r.get(key) is not None]
        return f"{key} {min(got)} to {max(got)}" if got else f"{key} none"

    def unseen(r):          # an edge may be seen; the others must not be
        return r["cell"] == "edge" or r["seen"] == 0

    names = ("missed", "start", "edge", "missed-shipped", "start-shipped")
    s, w = of(*names, route="serial"), of(*names, route="web")
    edges = [r for r in s + w if r["cell"] == "edge"]
    print(f"edges: seen in {sum(r.get('seen') == 1 for r in edges)} of {len(edges)}")
    bar("1 serial", s, lambda r: unseen(r) and max(r["hb_after_s"], r["lamps_after_s"]) <= 0.10,
        span(s, "hb_after_s") + ", " + span(s, "lamps_after_s"))
    bar("1 web", w, lambda r: unseen(r) and max(r["hb_after_s"], r["lamps_after_s"]) <= 0.50,
        span(w, "hb_after_s") + ", " + span(w, "lamps_after_s"))
    x = of("lost")
    bar("2", x, lambda r: r["seen"] == 0 and r["lost_lines"] >= 2 and None not in (r["hb_after_s"], r["lamps_after_s"])
        and max(r["hb_after_s"], r["lamps_after_s"]) <= 1.2,
        span(x, "hb_after_s") + ", " + span(x, "lamps_after_s"))
    bar("3", s, lambda r: unseen(r) and r["driving_at_kill"] and r["run_s"] is not None and r["run_s"] <= 0.25
        and r["run_cm"] <= 7.5, span(s, "run_s") + ", " + span(s, "run_cm"))
    x = of("loop-dies")
    bar("4", x, lambda r: r["stopped"] and r["refreshes_before_stop"] >= 1 and r["stop_s"] <= 0.25,
        span(x, "stop_s") + ", " + span(x, "refreshes_before_stop"))
    x = of("standing")
    bar("5 standing", x, lambda r: r["setpoint_changes"] == 0 and r["travel_m"] == 0
        and r["resends"] == 1 and r["refreshes"] >= 10, span(x, "refreshes"))
    x = of("driving")
    bar("5 driving", x, lambda r: r["causes"] == ["T:1"] and r["refreshes"] >= 8
        and abs(r["stood_speed_m_s"] / DRIVE_M_S - 1) <= 0.01,
        span(x, "stood_speed_m_s") + ", " + span(x, "refreshes"))
    x = of("lamps")
    bar("6", x, lambda r: r["requests"] == 1000 and r["wrong_settled"] == 0
        and r["older_after_newer"] == 0, span(x, "refreshes") + ", " + span(x, "values_on_wire"))
    x = of("stop-serial")
    bar("7 serial", x, lambda r: r["most_ahead"] <= 1 and r["in_flight"] >= r["stops"] / 4,
        ", ".join(span(x, k) for k in ("stops", "in_flight", "with_one_ahead", "refreshes")))
    x = of("stop-web")
    bar("7 web", x, lambda r: r["stop_was_next"] == r["with_set_up_queued"] == r["stops"]
        and r["periodic"] == 0, span(x, "stops"))
    x = of("silence-standing", "silence-driving")
    bar("8", x, lambda r: r["resends"] == 1 and r["seen"] == 0 and r["wheel_starts"] == 0
        and r["wheel_lines_after"] == 0 and r["standing_at_end"] and r["gimbal_commands"] == 0
        and r["pan_moved_deg"] == 0 and r["lamps"] == list(LAMPS)
        and (r["travel_step_m"] <= 0.001 if r["cell"] == "silence-standing"
             else r["zero_cause"] == "T:1" and r["zeroed_after_s"] <= ZEROED_S),
        span(of("silence-driving"), "zeroed_after_s") + ", " + span(x, "travel_error_m"))
    x = of("seen")
    bar("9", x, lambda r: r["seen"] == 1 and r["set_ups_in_half_s"] == 1, span(x, "seen"))


def main():
    p = argparse.ArgumentParser()
    p.add_argument("out")
    how = p.add_mutually_exclusive_group(required=True)
    how.add_argument("--try", dest="tried", action="store_true")
    how.add_argument("--counted", action="store_true")
    how.add_argument("--judge", action="store_true")
    p.add_argument("--jobs", type=int, default=12)
    a = p.parse_args()
    if a.judge:
        return judge([json.loads(x) for x in Path(a.out).read_text().splitlines()])
    if a.counted and Path(a.out).resolve() != COUNTED:
        raise SystemExit(f"the counted rows go to {COUNTED}, once")
    if Path(a.out).exists():
        raise SystemExit(f"{a.out} exists: rows are never overwritten")
    from robot import hardware_robot as hr

    todo = cells(a.counted)
    alone = [c for c in todo if c["kind"] in ("lamps", "stop-serial", "stop-web")]
    rows = []
    with open(a.out, "w") as f:
        def keep(r):
            rows.append({**r, "counted": a.counted})
            f.write(json.dumps(rows[-1]) + "\n")
            f.flush()
            if "void" in r:
                print("VOID", {k: r[k] for k in ("kind", "cell", "firmware", "void")}, flush=True)
        with ThreadPoolExecutor(a.jobs) as pool:
            for r in pool.map(one, [c for c in todo if c not in alone]):
                keep(r)
        for c in alone:
            hr.SET_UP_REFRESH_S = 0.0 if c["kind"] != "lamps" else 1.0
            keep(one(c))
    judge(rows)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--host"]:
        host(sys.argv[2], json.loads(sys.argv[3]))
    else:
        main()
