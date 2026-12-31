# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_slowed_line_3447.py

`PLAN-ros-alignment.md` 3.447: a move the vet slowed keeps the line it was
asked at. Bars 1 and 4 of
`docs/plans/ros-alignment/3.447-slowed-move-keeps-line.md`.

The robot server's wheel loop reads the standing wheel speeds back every
50 ms and vets them again (`revet=True`). A speed the vet had slowed was
judged at its own, lower line, so a held command crept past the line it was
sent at: sent once at 0.3 m/s, to 5 cm of room where the line is 19.5.

Everything but the last test calls the vet by hand with the room given: no
clock, no body moving, the same answer every run.
"""

import threading
import time

import pytest
from fastapi.testclient import TestClient

import robot.server as server
from robot.safety import SafetyController
from sim.maps import build_world
from sim.mock_robot import TRACK_WIDTH_M, WHEEL_RADIUS_M

STOP_CM = 5.0                  # config/robot.yaml's safety.min_distance_cm
PERIOD_S = server.WHEEL_LOOP_INTERVAL_S
FAST = 0.3                     # the move before, always: its line is 19.5 cm
SLOW = 0.05                    # its own line is the 5 cm stop
BETWEEN_CM = 7.0               # room for SLOW, not for FAST (nor for 0.2 m/s)
WITHIN_CM = 0.15               # bar 1: the readings are rounded to 0.1


class Vet:
    """The controller, with the room each way given by hand."""

    def __init__(self, room=100.0, stop=STOP_CM, source="test"):
        from sim.mock_robot import MockRobot
        self.safety = SafetyController(MockRobot(build_world("scaled_house"), render=False), stop)
        self.room, self.source = room, source
        self.safety.forward_clearance = self.safety.reverse_clearance = \
            lambda *a, **k: (round(self.room, 1), self.source)

    def __call__(self, v, omega=0.0, revet=False):
        """(v, omega, reason) the vet lets through."""
        half = omega * TRACK_WIDTH_M / 2.0
        left, right, why = self.safety.vet_wheel_velocity(
            (v - half) / WHEEL_RADIUS_M, (v + half) / WHEEL_RADIUS_M, revet=revet)
        return ((left + right) / 2.0 * WHEEL_RADIUS_M,
                (right - left) * WHEEL_RADIUS_M / TRACK_WIDTH_M, why)

    def loop(self, v, omega=0.0):
        """The wheel loop's re-vet of the speeds it reads back."""
        return self(v, omega, revet=True)

    def line(self, v):
        return self.safety.required_clearance_cm(v)

    def held(self, way=1, slowed=True):
        """A FAST command sent once and standing, slowed by the look-ahead
        (0.5 cm over its line) or not. Returns the speed that stands."""
        self.room = self.line(FAST) + 0.5 if slowed else 100.0
        v, _, why = self(way * FAST)
        assert why is None and (abs(v) < FAST - 1e-6) == slowed
        return v

    def assert_forgotten(self, way=1):
        """A slow setpoint NO vet wrote, re-vetted with room for itself and
        not for FAST: it moves only if nothing is left of the move before. (A
        new command would prove nothing: it replaces the memory.)"""
        self.room = BETWEEN_CM
        v, _, why = self.loop(way * SLOW)
        assert v == pytest.approx(way * SLOW) and why is None, (v, why)


# ---------------- bar 1: the red test ----------------

def _ends_at(v, stop, over_cm, way):
    """The room left where a command sent ONCE stops: started `over_cm` over
    its line, the loop's re-vet every period, the body covering what it was
    let."""
    vet = Vet(stop=stop)
    vet.room = vet.line(v) + over_cm
    speed, _, why = vet(way * v)
    for _ in range(4000):
        if why:
            return vet.room
        vet.room -= abs(speed) * 100.0 * PERIOD_S
        speed, _, why = vet.loop(speed)
    raise AssertionError(f"never stopped: {vet.room} cm, {speed} m/s")


@pytest.mark.parametrize("way", [1, -1], ids=["ahead", "astern"])
@pytest.mark.parametrize("v, stop", [(0.1, 5.0), (0.3, 5.0), (0.6, 5.0), (0.6, 20.0),
                                     (0.1, 20.0), (0.3, 20.0)])
def test_bar1_a_command_sent_once_stops_at_the_line_it_was_sent_at(v, stop, way):
    """40 starts 1 mm apart. (0.1 and 0.3 m/s share the 20 cm stop's line, so
    those two cases pass without the fix too: the control.)"""
    line = Vet(stop=stop).line(v)
    ends = [_ends_at(v, stop, k / 10.0, way) for k in range(1, 41)]
    off = [e for e in ends if abs(e - line) > WITHIN_CM]
    assert not off, (f"{len(off)} of 40 end over {WITHIN_CM} cm from the {line:g} cm line, "
                     f"from {min(ends):.2f} to {max(ends):.2f} cm")


# ---------------- bar 4: what slows a move, row by row ----------------

@pytest.mark.parametrize("way", [1, -1], ids=["ahead", "astern"])
def test_slowed_by_the_look_ahead_the_asked_line_holds(way):
    vet = Vet()
    v = vet.held(way)
    vet.room = vet.line(FAST) - 0.1
    assert vet.loop(v)[0] == 0.0
    # And over many ticks: each re-vet hands the line on to the next.
    vet = Vet()
    v = vet.held(way)
    for _ in range(5):
        vet.room -= 0.05
        v = vet.loop(v)[0]
        assert v != 0.0
    vet.room = vet.line(FAST) - 0.1
    assert vet.loop(v)[0] == 0.0


@pytest.mark.parametrize("over_cm", [50.0, 0.2], ids=["the-cap-alone", "with-the-look-ahead"])
def test_slowed_by_a_cap_the_asked_line_holds(over_cm):
    vet = Vet()
    vet.safety.speed_cap = lambda: 0.1
    vet.room = vet.line(FAST) + over_cm
    v = vet(FAST)[0]
    assert v == pytest.approx(min(0.1, over_cm / 100.0 / PERIOD_S))
    vet.room = vet.line(FAST) - 0.1
    assert vet.loop(v)[0] == 0.0


def test_a_command_under_a_live_cap_is_remembered_too():
    """The cap does not bind 0.09 m/s, the look-ahead slows it: on dev a
    command under the cap left no memory at all."""
    vet = Vet()
    vet.safety.speed_cap = lambda: 0.1
    vet.room = vet.line(0.09) + 0.2
    v = vet(0.09)[0]
    assert v == pytest.approx(0.04)
    vet.room = vet.line(0.09) - 0.2
    assert vet.loop(v)[0] == 0.0


def test_a_held_verbs_asked_speed_raises_the_line_only_under_a_cap_and_is_remembered():
    """`drive: ros`: a verb's twists come back as posts of their own. Under a
    cap they are barred at the verb's asked speed, and still are when the cap
    lapses under the standing one; with no cap a ramp-down twist keeps its own
    line (3.250's behavior, kept: 3.447's M92)."""
    vet = Vet(room=15.0)
    with vet.safety._asking(FAST):
        assert vet(0.1)[0] == pytest.approx(0.1), "no cap: the twist's own line"
        assert vet.loop(0.1)[0] == pytest.approx(0.1)
        cap = {"m_s": 0.1}
        vet.safety.speed_cap = lambda: cap["m_s"]
        assert vet(0.1)[0] == 0.0, "capped: the verb's"
        vet.room = 50.0
        assert vet(0.1)[0] == pytest.approx(0.1)
        cap["m_s"] = None
        vet.room = 15.0
        assert vet.loop(0.1)[0] == 0.0, "the cap lapsed under it"


def test_slowed_by_the_retrace_the_asked_line_holds():
    """3.224: a back-out over the body's own track runs at 0.10 m/s at most.
    Sent at 0.3 it stops at 0.3's line of track, as the direct REVERSE does."""
    vet = Vet(room=30.0, source="retrace")
    v = vet(-FAST)[0]
    assert v == pytest.approx(-0.10)
    vet.room = vet.line(FAST) - 0.1
    assert vet.loop(v)[0] == 0.0


class _Tilt:
    """The tilt guard's two answers that matter here."""

    def __init__(self):
        self.answer = None

    def update(self, direction):
        pass

    def limit(self, v, omega):
        return (v, omega, None) if self.answer is None else (*self.answer, "tilt: backing away")

    def confirm(self, v):
        return None


def test_the_tilt_back_off_keeps_its_own_line_each_tick():
    """3.247's back-off at 0.05 m/s after a faster command the same way: the
    old line must not refuse the move that takes the robot off the edge."""
    vet = Vet()
    vet.safety.tilt = tilt = _Tilt()
    v = vet.held(-1, slowed=False)
    tilt.answer = (-SLOW, 0.0)
    vet.room = BETWEEN_CM
    for _ in range(3):
        v, _, why = vet.loop(v)
        assert v == pytest.approx(-SLOW) and why == "tilt: backing away"
    tilt.answer = None
    vet.assert_forgotten(-1)


def test_the_creep_margin_stays_the_asked_verbs_alone():
    """Slowed under creep speed, a FAST command is still barred at FAST's
    line, and a twist nobody asked at creep keeps the 5 cm stop."""
    vet = Vet()
    vet.room = vet.line(FAST) + 0.1
    v = vet(FAST)[0]
    assert 0 < v <= 0.03
    vet.room = 4.0                                   # over creep's 3 cm, under the stop
    assert vet.loop(v)[0] == 0.0
    vet.safety.forget_cap_bar()
    assert vet(0.02)[0] == 0.0
    with vet.safety._asking(0.02):
        assert vet(0.02)[0] == pytest.approx(0.02)
        assert vet.loop(0.02)[0] == pytest.approx(0.02)


# ---------------- bar 4: when it is forgotten, path by path ----------------

def test_a_new_command_replaces_it():
    vet = Vet()
    vet.held()
    vet.room = BETWEEN_CM
    assert vet(SLOW)[0] == pytest.approx(SLOW)
    vet.assert_forgotten()


def test_rest_read_back_forgets_it():
    """What `/stop`, the watchdog, silence and a verb's end all come to: the
    loop reads zero and calls `forget_cap_bar()`."""
    vet = Vet()
    vet.held()
    vet.safety.forget_cap_bar()
    vet.assert_forgotten()


def test_a_zero_command_forgets_it():
    vet = Vet()
    vet.held()
    vet(0.0)
    vet.assert_forgotten()


def test_a_veto_that_leaves_it_turning_forgets_it_when_the_zero_is_read_back():
    vet = Vet()
    vet.room = vet.line(FAST) - 0.1
    v, omega, why = vet(FAST, 0.5)
    assert v == pytest.approx(0.0) and omega == pytest.approx(0.5) and why
    v, omega, _ = vet.loop(0.0, omega)
    assert omega == pytest.approx(0.5)
    vet.assert_forgotten()


def test_a_veto_whose_zero_never_reached_the_wheels_still_refuses():
    """The vet does not forget as it zeroes: the standing speed, read back
    again, is still barred at the line it was sent at."""
    vet = Vet()
    v = vet.held()
    vet.room = vet.line(FAST) - 0.1
    for _ in range(3):
        assert vet.loop(v)[0] == 0.0


def test_a_change_of_direction_forgets_it():
    vet = Vet()
    vet.held()
    vet.assert_forgotten(-1)


def test_a_tilt_refusal_forgets_it():
    vet = Vet()
    vet.safety.tilt = tilt = _Tilt()
    v = vet.held()
    tilt.answer = (0.0, 0.0)
    assert vet.loop(v)[0] == 0.0
    tilt.answer = None
    vet.assert_forgotten()


# ---------------- bar 4: at the server, with both bodies (M96) ----------------

@pytest.fixture(params=["sim-body", "fake-motor-board"])
def served(request, monkeypatch):
    monkeypatch.delenv("APP_SHARED_SECRET", raising=False)
    monkeypatch.setenv("SIM_MAP", "scaled_house")
    if request.param == "fake-motor-board":
        request.getfixturevalue("sim_programs")(SIM_MAP="scaled_house").apply(monkeypatch)
        monkeypatch.setenv("WORLD_MODE", "none")     # the body and its house are other processes
    app = server.create_app()
    with TestClient(app) as c:
        c.safety, c.robot = app.state.safety, app.state.battery["robot"]
        yield c


def _wait(what, until, seconds=10.0):
    end = time.monotonic() + seconds
    while not until():
        assert time.monotonic() < end, f"waited {seconds} s for {what}"
        time.sleep(0.005)


@pytest.mark.timing     # the server's own loop and its 1 s watchdog, on the wall clock
@pytest.mark.parametrize("ends", ["stop", "zero-post", "watchdog"])
def test_at_the_server_the_line_dies_with_the_move(served, ends):
    """A held 0.3 m/s post the vet slowed, ended, then a new slow post inside
    the old line: it moves, with its re-vets. The memory is there before the
    end and gone at the loop's first idle tick after it, before the new post,
    which would replace it anyway."""
    c, safety, robot = served, served.safety, served.robot
    assert safety.min_distance_cm == STOP_CM
    room = {"cm": safety.required_clearance_cm(FAST) + 0.4}       # slowed to 0.08 m/s
    safety.forward_clearance = lambda *a, **k: (room["cm"], "test")
    revets, vet = [], safety.vet_wheel_velocity

    def counted(left, right, revet=False):
        answer = vet(left, right, revet=revet)
        if revet:
            revets.append((left, safety._cap_bar_v))
        return answer
    safety.vet_wheel_velocity = counted
    idle, real = [], safety.forget_cap_bar

    def forget():
        real()
        idle.append(safety._cap_bar_v)
    safety.forget_cap_bar = forget

    def post(v):
        w = v / WHEEL_RADIUS_M
        return c.post("/wheels", json={"left_rad_s": w, "right_rad_s": w},
                      headers={"x-driver": "twin-dpad"}).json()

    def wheels():
        w = robot.get_wheel_state()
        return w["left"]["velocity_rad_s"] * WHEEL_RADIUS_M, w["left"]["position_rad"] * WHEEL_RADIUS_M

    _wait("the body's wheels", lambda: robot.get_wheel_state()["usable"])
    r = post(FAST)
    assert r.get("applied"), r
    _wait("three re-vets of the slowed speed", lambda: len(revets) >= 3)
    for left, line in revets[:3]:
        assert left * WHEEL_RADIUS_M == pytest.approx(0.08, abs=0.005)
        assert line == pytest.approx(FAST)
    assert safety._cap_bar_v == pytest.approx(FAST), "there is a line to lose"
    idle.clear()
    if ends == "stop":
        assert c.post("/stop", headers={"x-driver": "twin-dpad"}).status_code == 200
    elif ends == "zero-post":
        post(0.0)
    _wait("the loop's first idle tick", lambda: idle)
    assert idle[0] is None and safety._cap_bar_v is None
    room["cm"] = BETWEEN_CM
    r = post(SLOW)
    assert r.get("applied") and not r.get("clamped"), r
    start = wheels()[1]
    _wait("2 cm of travel at 0.05 m/s",
          lambda: post(SLOW).get("applied") and wheels()[1] - start > 0.02)
    assert wheels()[0] == pytest.approx(SLOW, abs=0.005)
    post(0.0)


# ---------------- 3.447.C: a new command that fails (bars C1, C2, C3, C10) ----------------

class Planted(Exception):
    """An exception nobody foresaw, out of a sensor read."""


def _boom(*a, **k):
    raise Planted("a sensor read")


def _ends_after_a_failed_post(stand, new, omega, cap, source, over_cm, way):
    """`_ends_at()`, with a new command whose vet raises in the first tick
    after something has slowed the standing one. (A start whole steps from its
    line is never slowed, so nothing fails in it.) A faster one fails at once:
    what it does is stop the slow one early. The room, and whether it failed."""
    vet = Vet(source=source)
    vet.safety.speed_cap = lambda: cap
    vet.room = vet.line(stand) + over_cm
    speed, _, why = vet(way * stand)
    failed = False
    for _ in range(4000):
        if why:
            return vet.room, failed
        if not failed and (abs(speed) < stand - 1e-6 or new > stand):
            safety, failed = vet.safety, True
            reads = safety.forward_clearance, safety.reverse_clearance, safety.pivot_scale
            safety.forward_clearance = safety.reverse_clearance = safety.pivot_scale = _boom
            with pytest.raises(Planted):
                vet(way * new, omega)
            safety.forward_clearance, safety.reverse_clearance, safety.pivot_scale = reads
        vet.room -= abs(speed) * 100.0 * PERIOD_S
        speed, _, why = vet.loop(speed)
    raise AssertionError(f"never stopped: {vet.room} cm, {speed} m/s")


@pytest.mark.parametrize("stand, new, omega, cap, source", [
    (0.3, 0.1, 0.0, None, "test"), (0.3, 0.05, 0.0, None, "test"), (0.3, 0.2, 0.0, None, "test"),
    (0.2, 0.1, 0.0, None, "test"), (0.6, 0.1, 0.0, None, "test"), (0.6, 0.3, 0.0, None, "test"),
    (0.3, -0.1, 0.0, None, "test"), (0.3, 0.0, 0.5, None, "test"), (0.1, 0.3, 0.0, None, "test"),
    (0.3, 0.1, 0.0, 0.1, "test"), (0.3, 0.1, 0.0, None, "retrace")],
    ids=["0.3-then-0.1", "0.3-then-0.05", "0.3-then-0.2", "0.2-then-0.1", "0.6-then-0.1", "0.6-then-0.3",
         "0.3-then-a-reverse", "0.3-then-a-turn", "0.1-then-0.3", "under-a-cap", "retracing"])
def test_c1_a_command_whose_vet_raises_leaves_the_standing_ones_line(stand, new, omega, cap, source):
    """40 starts 1 mm apart. On dev a slower one that failed left 0.3 m/s to
    creep up to 14.5 cm past its line; a faster one stopped 0.1 m/s early."""
    way = -1 if source == "retrace" else 1
    line = Vet().line(stand)
    runs = [_ends_after_a_failed_post(stand, new, omega, cap, source, k / 10.0, way) for k in range(1, 41)]
    assert sum(failed for _, failed in runs) >= 30, "most starts must take the failure"
    ends = [end for end, _ in runs]
    off = [e for e in ends if abs(e - line) > WITHIN_CM]
    assert not off, (f"{len(off)} of 40 end over {WITHIN_CM} cm from the {line:g} cm line, "
                     f"from {min(ends):.2f} to {max(ends):.2f} cm")


class Drive:
    """`served`'s server driven by posts that may answer 500."""

    def __init__(self, served):
        self.safety, self.robot = served.safety, served.robot
        self.lax = TestClient(served.app, raise_server_exceptions=False)    # the app is up already
        self.room = 100.0
        self.safety.forward_clearance = lambda *a, **k: (self.room, "test")
        self.revets, self.on_post, vet = [], None, self.safety.vet_wheel_velocity

        def watched(left, right, revet=False):
            if not revet and self.on_post:
                hook, self.on_post = self.on_post, None
                return hook(lambda: vet(left, right))
            answer = vet(left, right, revet=revet)
            if revet:
                self.revets.append((left * WHEEL_RADIUS_M, answer[2]))
            return answer
        self.safety.vet_wheel_velocity = watched
        _wait("the body's wheels", lambda: self.robot.get_wheel_state()["usable"])

    def post(self, v):
        w = v / WHEEL_RADIUS_M
        return self.lax.post("/wheels", json={"left_rad_s": w, "right_rad_s": w},
                             headers={"x-driver": "twin-dpad"})

    def wheels(self):
        """(setpoint m/s, travel m): the travel is what the wheels turned."""
        w = self.robot.get_wheel_state()["left"]
        return w["velocity_rad_s"] * WHEEL_RADIUS_M, w["position_rad"] * WHEEL_RADIUS_M

    def stands(self, v, revets=3):
        r = self.post(v)
        assert r.status_code == 200 and r.json().get("applied"), r.text
        _wait("its re-vets", lambda: len(self.revets) >= revets)


@pytest.mark.timing
def test_c3_at_the_server_a_post_whose_vet_raises_leaves_the_line(served):
    """The standing 0.3 m/s post is slowed, the next one's vet raises: 500,
    and the loop still stops the move under 0.3's 19.5 cm, before the
    watchdog's 1 s could."""
    d = Drive(served)
    d.room = d.safety.required_clearance_cm(FAST) + 0.4       # slowed to 0.08 m/s
    d.stands(FAST)

    def failing(vet):
        real, d.safety.forward_clearance = d.safety.forward_clearance, _boom
        try:
            return vet()
        finally:
            d.safety.forward_clearance = real
    d.on_post = failing
    assert d.post(SLOW).status_code == 500
    assert d.wheels()[0] == pytest.approx(0.08, abs=0.005), "the old command stands"
    assert d.safety._cap_bar_v == pytest.approx(FAST)
    d.room = d.safety.required_clearance_cm(FAST) - 0.1
    n = len(d.revets)
    _wait("two re-vets under the line", lambda: len(d.revets) >= n + 2 or d.wheels()[0] == 0.0, 0.8)
    _wait("the loop's stop", lambda: d.wheels()[0] == 0.0, 0.2)
    assert "clamped" in (d.revets[-1][1] or ""), d.revets[-3:]


def _serial_error(robot, on, monkeypatch):
    import robot.hardware_robot as hw
    write = hw.os.write

    def broken(fd, data):
        if fd == robot._fd and on():
            raise OSError(5, "Input/output error")
        return write(fd, data)
    monkeypatch.setattr(hw.os, "write", broken)


def _stale_feedback(robot, on, monkeypatch):
    fresh = robot._fresh
    monkeypatch.setattr(robot, "_fresh", lambda: False if on() else fresh())


def _stale_web_route(robot, on, monkeypatch):
    send = robot._send
    monkeypatch.setattr(robot, "_send", lambda obj: False if on() and (obj.get("L") or obj.get("R"))
                        else send(obj))


@pytest.mark.timing
@pytest.mark.parametrize("served", ["fake-motor-board"], indirect=True)
@pytest.mark.parametrize("plant", [_serial_error, _stale_feedback, _stale_web_route])
def test_c2_a_write_that_fails_leaves_the_motor_boards_setpoint_at_zero(served, plant, monkeypatch):
    """Why a failed write needs no code in the vet: the older speed never
    stands after it, so its line is never asked again. Only the post's own
    write fails, on its own thread."""
    d, mine = Drive(served), threading.local()
    plant(d.robot, lambda: getattr(mine, "failing", False), monkeypatch)
    d.stands(FAST)
    write, after = d.robot.set_wheel_velocity, []

    def failing(vet):
        def once(left, right):
            d.robot.set_wheel_velocity, mine.failing = write, True
            try:
                return write(left, right)
            finally:
                mine.failing = False
                after.append(d.robot._cmd)
        d.robot.set_wheel_velocity = once
        return vet()
    d.on_post = failing
    r = d.post(0.1)
    assert r.status_code == 200 and r.json()["reason"] == "no_feedback", r.text
    assert after == [(0.0, 0.0)]
    _wait("the line forgotten", lambda: d.safety._cap_bar_v is None, 0.5)
    assert d.wheels()[0] == 0.0


@pytest.mark.timing
@pytest.mark.parametrize("served", ["fake-motor-board"], indirect=True)
def test_c10_a_vet_that_keeps_raising_stops_the_wheels_by_the_boards_heartbeat(served):
    """M175: the loop's tick raises before `advance()`, so nothing feeds the
    board's 200 ms heartbeat. The posts keep the watchdog quiet and the
    setpoint standing; the wheels stop all the same. (`MockRobot` cannot
    show it: it moves only in `advance()`.)"""
    d = Drive(served)
    d.stands(0.2)
    start = d.wheels()[1]
    _wait("the wheels turning", lambda: d.wheels()[1] > start + 0.01)
    first = []

    def raising(*a, **k):
        first.append(time.monotonic())
        raise Planted("every read")
    d.safety.forward_clearance = raising
    _wait("the first raise", lambda: first)
    codes, last, moved_at, post_at = [], d.wheels()[1], first[0], 0.0
    while time.monotonic() < first[0] + 1.5:             # past the watchdog's 1 s
        if time.monotonic() >= post_at:
            post_at = time.monotonic() + 0.1
            codes.append(d.post(0.2).status_code)
        at = d.wheels()[1]
        if at != last:
            last, moved_at = at, time.monotonic()
        time.sleep(0.005)
    assert len(codes) >= 8 and set(codes) == {500}, codes
    assert moved_at - first[0] < 0.5, f"the wheels turned for {moved_at - first[0]:.2f} s"
    assert d.wheels()[0] == pytest.approx(0.2, abs=0.005), "the setpoint stands"
