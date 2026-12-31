# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""PROBE for 3.447.C: a new command whose vet or wheel write fails while an older one stands.

    python evaluations/slowed-line-3447/probes/failed_write.py exact
    python evaluations/slowed-line-3447/probes/failed_write.py server none|vet|write <runs>
    python evaluations/slowed-line-3447/probes/failed_write.py write

* `exact`: the room given by hand, an exact 50 ms clock, no seed. The failure lands once, at every
  tick of the approach in turn, from 40 starts 1 mm apart.
* `server`: the server's `/wheels` and its own wheel loop on the wall clock, `MockRobot` in the
  starter house. The failure is injected in the tick after the loop first slows the command.
* `write`: what `HardwareRobot` leaves standing after each real write failure (fake motor board).

The failures `exact` and `server` plant are not claimed to happen: `write` and the section say which can.
"""
import logging
import math
import os
import sys
import threading
import time
from multiprocessing import get_context
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
logging.disable(logging.CRITICAL)

from robot.safety import SafetyController                     # noqa: E402
from sim.maps import build_world                              # noqa: E402
from sim.mock_robot import TRACK_WIDTH_M, WHEEL_RADIUS_M as R, MockRobot   # noqa: E402

STOP = 5.0
DT = 0.05


class Planted(Exception):
    pass


def wheels(v, omega=0.0):
    half = omega * TRACK_WIDTH_M / 2.0
    return (v - half) / R, (v + half) / R


def one(robot, stand, new, omega, fail, tick, over, way, cap, source, start_cm=10.0):
    """The room left where the standing command stops, and whether the failure landed before it did."""
    s = SafetyController(robot, STOP)
    if cap:
        s.speed_cap = lambda: cap
    line = s.required_clearance_cm(stand)
    landed = False
    room, boom = [line + start_cm + over], [False]

    def clearance(*a, **k):
        if boom[0]:
            raise Planted
        return round(room[0], 1), source
    s.forward_clearance = s.reverse_clearance = clearance
    turn = s.pivot_scale

    def pivot(*a, **k):
        if boom[0]:
            raise Planted
        return turn(*a, **k)
    s.pivot_scale = pivot
    left, right, why = s.vet_wheel_velocity(*wheels(way * stand))
    for k in range(4000):
        if why:
            return line, room[0], landed
        landed = k >= tick
        if k == tick:                            # the new command: it never reaches the wheels
            boom[0] = fail == "vet"
            try:
                s.vet_wheel_velocity(*wheels(way * new, omega))
            except Planted:
                pass
            boom[0] = False
        room[0] -= abs(left + right) / 2 * R * 100 * DT
        left, right, why = s.vet_wheel_velocity(left, right, revet=True)
    raise AssertionError("never stopped")


def exact():
    print("standing new omega cap source fails | line | failures landed, that end past it by >0.15 cm | worst past cm | worst short cm")
    rows = [(st, nw, 0.0, None, "test") for st, nw in
            ((0.3, 0.1), (0.3, 0.05), (0.3, 0.2), (0.2, 0.1), (0.6, 0.1), (0.6, 0.3), (0.1, 0.3), (0.3, 0.6))]
    rows += [(0.3, -0.1, 0.0, None, "test"), (0.3, 0.0, 0.5, None, "test"), (0.3, 0.1, 0.5, None, "test"),
             (0.3, 0.1, 0.0, 0.1, "test"), (0.3, 0.05, 0.0, 0.1, "test"), (0.6, 0.1, 0.0, 0.1, "test"),
             (0.3, 0.1, 0.0, None, "retrace"), (0.3, 0.05, 0.0, None, "retrace")]
    with get_context("fork").Pool(min(4, os.cpu_count() or 1)) as pool:
        for text in pool.imap(sweep, [(r, fail) for r in rows for fail in ("vet", "write")]):
            print(text, flush=True)


def sweep(job):
    """One row: 40 starts, the failure at each tick of the approach (each fifth when a cap or the
    retrace slows the whole of it, which is five times the ticks)."""
    (stand, new, omega, cap, source), fail = job
    robot = MockRobot(build_world("scaled_house"), render=False)
    way, every = (-1 if source == "retrace" else 1), (5 if cap or source == "retrace" else 1)
    n = bad = 0
    past = short = 0.0
    for k in range(1, 41):
        for tick in range(k % every, 400, every):
            line, end, landed = one(robot, stand, new, omega, fail, tick, k / 10, way, cap, source)
            if not landed:
                break
            n += 1
            bad += line - end > 0.15
            past, short = max(past, line - end), max(short, end - line)
    return (f"{stand} {new} {omega} {cap} {source} {fail} | {line:g} | {bad} of {n} | "
            f"{past:.2f} | {short:.2f}")


def server(fail, runs):
    os.environ.pop("APP_SHARED_SECRET", None)
    os.environ["SIM_MAP"] = "starter_house"
    from fastapi.testclient import TestClient
    import robot.server as srv
    from tests import footprint_sweep as fs
    print("fails standing new cap | asked line | ends, read by the vet, cm | true room at the end | contacts")
    for stand, new, cap in ((0.3, 0.1, None), (0.3, 0.05, None), (0.3, 0.1, 0.1), (0.3, 0.05, 0.1)):
        reads, trues, contacts, missed = [], [], 0, 0
        for i in range(runs):
            app = srv.create_app()
            with TestClient(app, raise_server_exceptions=False) as c:
                robot, safety = app.state.battery["robot"], app.state.safety
                if robot.world is None:
                    raise SystemExit("no world")
                who = {"x-driver": "brain" if cap else "twin-dpad"}
                robot.turn_left(angle=90)
                d = (math.cos(robot.world.theta), math.sin(robot.world.theta))
                # Cells: 0 to 1.2 cm further off, one phase a run; a capped move starts 10.5 cm nearer,
                # or the 1 s watchdog ends it before its line.
                back = (0.012 * i / runs - (0.105 if cap else 0.0)) / 0.3
                robot.world.x -= d[0] * back
                robot.world.y -= d[1] * back
                if cap:
                    c.put("/world/speed_limit", json={"cap_m_s": cap, "ttl_s": 10})
                slowed, armed = threading.Event(), {"vet": False, "write": False}
                vet, write, ahead = safety.vet_wheel_velocity, robot.set_wheel_velocity, safety.forward_clearance

                def vetted(left, right, revet=False):
                    answer = vet(left, right, revet=revet)
                    if revet and 0 < answer[0] < left - 1e-9 or (cap and revet):
                        slowed.set()
                    return answer

                def written(left, right):
                    if armed["write"]:
                        armed["write"] = False
                        raise Planted
                    return write(left, right)

                def cleared(*a, **k):
                    if armed["vet"]:
                        armed["vet"] = False
                        raise Planted
                    return ahead(*a, **k)
                safety.vet_wheel_velocity, robot.set_wheel_velocity = vetted, written
                safety.forward_clearance = cleared
                w = stand / R
                r = c.post("/wheels", json={"left_rad_s": w, "right_rad_s": w}, headers=who)
                assert r.status_code == 200 and r.json().get("applied"), r.text
                assert slowed.wait(5)
                if fail != "none":
                    # From another thread than the loop's, as a second post is.
                    w = new / R
                    real_post = {"left_rad_s": w, "right_rad_s": w}
                    armed[fail] = True
                    r = c.post("/wheels", json=real_post, headers=who)
                    missed += r.status_code != 500
                gap = math.inf
                end = time.monotonic() + 8
                while time.monotonic() < end and robot.get_wheel_state()["left"]["velocity_rad_s"]:
                    gap = min(gap, fs.truth(robot.world)[1])
                    time.sleep(0.01)
                reads.append(ahead()[0])
                trues.append(fs.truth(robot.world)[0])
                contacts += min(gap, fs.truth(robot.world)[1]) <= 0
        print(f"{fail} {stand} {new} {cap} | {safety.required_clearance_cm(stand):g} | "
              f"{sorted(reads)} | {min(trues):.1f} to {max(trues):.1f} | {contacts}"
              + (f" | {missed} not a 500" if missed else ""), flush=True)


def write():
    from robot.hardware_robot import HardwareRobot
    from sim.fake_esp32 import FakeEsp32

    class DeadRoute:
        last_error = "planted"

        def submit(self, obj): return not (obj.get("L") or obj.get("R"))
        def stale(self): return False
        def __getattr__(self, name): return lambda *a, **k: None

    def broken_line(bot):
        read, end = os.pipe()
        os.close(read)
        bot._write_line.__self__._fd = end       # EPIPE at the next write

    def stale(bot): bot._fresh = lambda: False
    def web_route(bot): bot._http = DeadRoute()
    for name, plant in (("the serial write fails (EPIPE)", broken_line), ("the feedback is stale", stale),
                        ("the web route is stale", web_route)):
        board = FakeEsp32(MockRobot(build_world("starter_house"), render=False))
        bot = HardwareRobot(board.path)
        try:
            end = time.monotonic() + 3
            while bot.frames == 0 and time.monotonic() < end:
                time.sleep(0.01)
            bot.set_wheel_velocity(*wheels(0.3))
            before = bot._cmd
            plant(bot)
            try:
                bot.set_wheel_velocity(*wheels(0.1))
                got = "returned"
            except Exception as e:  # noqa: BLE001
                got = type(e).__name__
            print(f"{name}: stood at {before[0] * R:.2f} m/s, {got}, now stands at {bot._cmd[0] * R:.2f} m/s", flush=True)
        finally:
            bot._running = False
            time.sleep(0.15)
            board.close()


if __name__ == "__main__":
    {"exact": exact, "server": lambda: server(sys.argv[2], int(sys.argv[3])), "write": write}[sys.argv[1]]()
