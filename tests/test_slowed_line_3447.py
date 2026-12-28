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
