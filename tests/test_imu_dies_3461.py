# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_imu_dies_3461.py

3.461: an IMU that dies while the motor board's frames still come. The stock
firmware sends the last sample again when a read fails, and until 3.461
nothing told that from a robot standing level.

The bars of `docs/plans/ros-alignment/3.461-imu-dies-frames-come.md`, as far
as a test can hold them. The live ones are
`evaluations/imu-dies-frames-come-3461/count.py`.
"""
import importlib.util
import random
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from robot import attitude, hardware_robot
from robot import tilt_guard as tg
from robot.attitude import ALIVE_GAP_S, ALIVE_S, DEAD_FRAMES, DEAD_RULES, DEAD_S, AttitudeEstimator, ImuAlive, raw_from_body
from robot.hardware_robot import HardwareRobot
from robot.interface import unusable_attitude
from robot.safety import SafetyController
from robot.tilt_guard import BACKING, TRIP_DROP_M, WATCHING, TiltGuard
from sim.fake_esp32 import FakeEsp32
from sim.maps import build_world
from sim.mock_robot import MockRobot
from tests import tilt_guard_reference as reference
from tests.test_tilt_guard import Body, _dip_deg

ROOT = Path(__file__).resolve().parents[1]
ACCEL, GYRO, GRAVITY = DEAD_RULES
FRAME_S = 0.05
IMU = ("ax", "ay", "az", "gx", "gy", "gz")
ZEROS = dict.fromkeys(IMU, 0)


def sample(rng, pitch_rate=0.0):
    """A standing robot's sample, with about the noise of the Rover's standing log."""
    n = rng.gauss
    return raw_from_body((n(0, .003), n(0, .003), 1 + n(0, .004)), (n(0, .3), n(0, .2) - pitch_rate, n(0, .2)))


def half(raw, held, prefix):
    """`raw` with one sensor's three numbers from `held`."""
    return {**raw, **{k: held[k] for k in IMU if k[0] == prefix}}


DEATHS = {"zeros": (lambda raw, held: ZEROS, {GRAVITY, ACCEL, GYRO}), "hold": (lambda raw, held: held, {ACCEL, GYRO}),
          "accel held": (lambda raw, held: half(raw, held, "a"), {ACCEL}), "gyro held": (lambda raw, held: half(raw, held, "g"), {GYRO}),
          "accel zero": (lambda raw, held: half(raw, ZEROS, "a"), {GRAVITY, ACCEL})}


def feed(alive, rng, seconds, spoil=None, t=0.0, each=2):
    """Frames every 0.05 s from `t`, a new healthy sample in each `each`-th. [(t, why)]."""
    out, raw, held = [], sample(rng), None
    for i in range(round(seconds / FRAME_S)):
        if i % each == 0:
            raw = sample(rng)
        held = held or raw
        at = t + i * FRAME_S
        out.append((at, alive.feed(spoil(raw, held) if spoil else raw, at)))
    return out


# ---------------- ImuAlive ----------------

@pytest.mark.parametrize("each", [1, 2, 4])
def test_a_healthy_imu_is_never_dead(each):
    alive = ImuAlive()
    assert not [why for _, why in feed(alive, random.Random(each), 600, each=each) if why] and alive.deaths == 0


@pytest.mark.parametrize("how", list(DEATHS))
def test_each_death_is_seen_in_time_and_named(how):
    spoil, rules = DEATHS[how]
    for seed in range(20):
        alive, rng = ImuAlive(), random.Random(seed)
        feed(alive, rng, 3.0)
        got = feed(alive, rng, 2.0, spoil, t=3.0)
        first = next(t for t, why in got if why)
        assert DEAD_S - 0.05 <= first - 3.0 <= DEAD_S + 0.1, first
        assert {why for t, why in got if t >= first} <= rules and alive.deaths == 1


def test_one_axis_that_repeats_says_nothing():
    alive, rng = ImuAlive(), random.Random(1)
    feed(alive, rng, 1.0)
    got = feed(alive, rng, 5.0, lambda raw, held: {**raw, "ax": held["ax"], "gz": held["gz"]}, t=1.0)
    assert not [why for _, why in got if why]


def test_an_imu_that_never_gave_gravity_is_none_and_not_a_dead_one():
    alive = ImuAlive()
    assert not [why for _, why in feed(alive, random.Random(1), 10, lambda raw, held: ZEROS) if why]
    assert alive.deaths == 0


def test_few_frames_are_no_death_however_long_it_takes():
    alive, rng = ImuAlive(), random.Random(1)
    feed(alive, rng, 1.0)
    raw = sample(rng)
    alive.feed(raw, 1.0)
    for i in range(1, DEAD_FRAMES):              # the board speaks once a second
        assert alive.feed(raw, 1.0 + i) is None
    assert alive.feed(raw, 1.0 + DEAD_FRAMES) in (ACCEL, GYRO)


def dead_one(rng):
    alive = ImuAlive()
    feed(alive, rng, 1.0)
    feed(alive, rng, 1.0, DEATHS["hold"][0], t=1.0)
    assert alive.why
    return alive


def test_it_is_alive_again_after_its_time_and_dies_again():
    alive, rng = dead_one(random.Random(2)), random.Random(3)
    got = feed(alive, rng, 3.0, t=2.0)
    back = next(t for t, why in got if why is None)
    assert back - 2.0 == pytest.approx(ALIVE_S, abs=FRAME_S)
    assert all(why is None for t, why in got if t >= back)
    feed(alive, rng, 1.0, DEATHS["zeros"][0], t=5.0)
    assert alive.why and alive.deaths == 2


@pytest.mark.parametrize("how", list(DEATHS))
def test_an_imu_that_flickers_is_not_alive(how):
    alive, rng = dead_one(random.Random(2)), random.Random(3)
    for k in range(10):                          # 1 s alive, 0.3 s dead
        t = 2.0 + 1.3 * k
        assert all(why for _, why in feed(alive, rng, 1.0, t=t) + feed(alive, rng, 0.3, DEATHS[how][0], t=t + 1.0))


@pytest.mark.parametrize("silence, starts_again", [(0.1, False), (0.3, True), (2.0, True)])
def test_a_silence_is_missing_time_too(silence, starts_again):
    """The 1.5 s starts again once the three have been missing for 0.25 s or longer, the silence counted in (the design, 4)."""
    alive, rng = dead_one(random.Random(2)), random.Random(3)
    got = feed(alive, rng, 1.0, t=2.0)
    got += feed(alive, rng, 3.0, t=2.95 + silence)
    back = next(t for t, why in got if why is None)
    assert back == pytest.approx((2.95 + silence if starts_again else 2.0) + ALIVE_S, abs=FRAME_S + 1e-6)


def test_a_sample_that_is_late_each_time_is_not_alive():
    """A new one every 0.3 s: missing for 0.25 s or longer each time, though every death is over before 0.4 s."""
    alive = dead_one(random.Random(2))
    assert all(why for _, why in feed(alive, random.Random(3), 10, t=2.0, each=6))


@pytest.mark.parametrize("prefix", ["a", "g"])
def test_one_repeated_sample_does_not_hold_it_back(prefix):
    """Two samples in a row can be equal by chance, in one sensor: 0.2 s with nothing new, and it is alive after 1.5 s all the same."""
    alive, rng = dead_one(random.Random(2)), random.Random(3)
    first = sample(rng)
    got = [(2.0 + i * FRAME_S, alive.feed(half(sample(rng), first, prefix) if i in (2, 3) else first if i < 2 else raw, 2.0 + i * FRAME_S))
           for i, raw in enumerate(s for s in (sample(rng) for _ in range(20)) for _ in range(2))]
    assert next(t for t, why in got if why is None) == pytest.approx(2.0 + ALIVE_S, abs=FRAME_S + 1e-6)


# ---------------- HardwareRobot ----------------

@pytest.fixture
def robot(monkeypatch):
    """A `HardwareRobot` whose clock and frames are the test's (the fake board is silent)."""
    board = FakeEsp32(MockRobot(build_world("scaled_house"), render=False))
    board.silent_until = float("inf")
    r = HardwareRobot(board.path, sensors=board.body)
    time.sleep(0.1)                              # what the board sent before it fell silent
    clock = SimpleNamespace(now=1000.0)
    monkeypatch.setattr(hardware_robot, "time", SimpleNamespace(monotonic=lambda: clock.now, sleep=time.sleep, time=time.time))
    r._attitude, r._imu_alive, r.clock = AttitudeEstimator(), ImuAlive(), clock
    r.sent = []                                  # (IMU fields, time, speed) of each frame that `frames()` gives it
    yield r
    monkeypatch.undo()
    r.close()
    board.close()


def frames(r, rng, seconds, spoil=None, v=0.0, each=2):
    """Frames into the robot. [get_attitude() after each]."""
    out, raw, held = [], sample(rng), None
    for i in range(round(seconds / FRAME_S)):
        raw = sample(rng) if i % each == 0 else raw
        held = held or raw
        r.clock.now += FRAME_S
        r.sent.append((spoil(raw, held) if spoil else raw, r.clock.now, v))
        r._on_base_feedback({"T": 1001, "L": v, "R": v, "odl": 0, "odr": 0, **r.sent[-1][0]})
        out.append(r.get_attitude())
    return out


@pytest.mark.parametrize("how", list(DEATHS))
def test_the_body_says_dead_and_still_tells_the_angle(robot, how):
    rng = random.Random(4)
    assert {a["dead"] for a in frames(robot, rng, 2.0)} == {None}
    got = frames(robot, rng, 2.0, DEATHS[how][0])
    assert got[-1]["dead"] in DEATHS[how][1] and got[-1]["usable"] is True and got[-1]["pitch_deg"] is not None
    assert robot.feedback_status()["imu_deaths"] == 1
    assert frames(robot, rng, 2.0)[-1]["dead"] is None


def test_the_estimator_gets_every_sample_as_before(robot):
    """Bar 6, in small: the angle is the one that the same frames give to an estimator of its own, also after a death."""
    rng, alone = random.Random(5), AttitudeEstimator()
    for how in (None, "hold", None, "zeros", "gyro held", None):
        frames(robot, rng, 1.5, DEATHS[how][0] if how else None, v=0.1)
        for raw, t, v in robot.sent:
            alone.update(raw, t, v)
        robot.sent.clear()
        assert (alone.pitch, alone.roll, alone.pitch_rate) == (robot._attitude.pitch, robot._attitude.roll, robot._attitude.pitch_rate)
    assert robot.imu_frames == alone.samples


def test_frames_without_an_imu_drive_the_wheels_and_are_no_death(robot):
    rng = random.Random(6)
    frames(robot, rng, 1.0)
    for _ in range(40):
        robot.clock.now += FRAME_S
        robot._on_base_feedback({"T": 1001, "L": 0.1, "R": 0.1, "odl": 0, "odr": 0})
    assert robot._speed == [0.1, 0.1] and robot.imu_dropped == 40
    a = robot.get_attitude()
    assert a["usable"] is False and a["dead"] is None and robot.feedback_status()["imu_deaths"] == 0


def test_a_dead_imu_stays_dead_while_no_frame_comes(robot):
    rng = random.Random(7)
    frames(robot, rng, 1.0)
    frames(robot, rng, 1.0, DEATHS["hold"][0])
    robot.clock.now += 5.0
    assert robot.get_attitude() == {**unusable_attitude(), "dead": robot._imu_alive.why} and robot._imu_alive.why


# ---------------- the fake board ----------------

def test_the_fake_boards_imu_is_alive_standing_without_noise():
    """The design, 7: a simulated robot that stands sends one sample for ever, and would count as dead."""
    body = MockRobot(build_world("scaled_house"), render=False)
    board = FakeEsp32(body)
    sent, write = [], board._write
    board._write = lambda f: (sent.append(f), write(f))[1]
    r = HardwareRobot(board.path, sensors=body)
    try:
        time.sleep(1.5)
        assert body.imu_raw() == body.imu_raw()                 # the chassis itself repeats
        got = [f for f in list(sent) if f["T"] == 1001][-20:]
        assert len(got) == 20
        assert all(a["az"] != b["az"] and a["gz"] != b["gz"] for a, b in zip(got, got[1:]))
        assert r.get_attitude()["dead"] is None and r.feedback_status()["imu_deaths"] == 0
        assert abs(r.get_attitude()["pitch_deg"]) < 0.01
        sent.clear()
        body.imu_raw = lambda: dict(ZEROS)                      # a body with no IMU sends zeros, as before
        time.sleep(0.3)
        late = [f for f in list(sent) if f["T"] == 1001][1:]
        assert late and all(f[k] == 0 for f in late for k in IMU)
    finally:
        r.close()
        board.close()


# ---------------- the guard ----------------

def guard(dead=None, mod=tg):
    b = Body()
    g = mod.TiltGuard(b, clock=b.clock)
    g.observe()
    b.att["dead"] = dead
    return b, g


def test_a_dead_imu_refuses_straight_moves_and_lets_a_turn_go():
    b, g = guard(ACCEL)
    g.update(1)
    why = f"tilt_unusable: the IMU is dead ({ACCEL})"
    assert g.limit(0.1, 0.0) == (0.0, 0.0, why) and g.limit(-0.1, 0.0) == (0.0, 0.0, why)
    assert g.limit(0.1, 0.5) == (0.0, 0.5, why)                 # an arc becomes a turn in place
    assert g.limit(0.0, 0.5) == (0.0, 0.5, None)
    assert g.unusable() is False and g.state == WATCHING
    c = SimpleNamespace(tilt=g)
    assert SafetyController.tilt_refusal(c, "FORWARD") == why and SafetyController.tilt_refusal(c, "REVERSE") == why
    assert SafetyController.tilt_refusal(c, "LEFT") is None
    b.att["dead"] = None
    g.update(1)
    assert g.limit(0.1, 0.0) == (0.1, 0.0, None) and SafetyController.tilt_refusal(c, "FORWARD") is None


@pytest.mark.parametrize("way", [1, 0, -1])
def test_a_dip_still_trips_with_a_dead_imu(way):
    """3.461.A's first design judged nothing once the IMU was dead, and was looser than the guard before it."""
    b, g = guard(GYRO)
    b.att["pitch_deg"] = (-1 if way < 0 else 1) * _dip_deg(1.5 * TRIP_DROP_M)
    assert g.update(way) == BACKING
    v, _, why = g.limit(-0.1 * (way or 1), 0.0)
    assert v and why.startswith("tilt: backing away")           # the back-off goes on with a dead IMU


def test_a_dead_imu_earns_no_braking_allowance():
    """The stop that the refusal makes is a stop: with its allowance the next dip would trip later than before."""
    for dead, trips in ((None, 0), (ACCEL, 1)):
        b, g = guard()
        b.v = 0.3
        for _ in range(5):
            b.t += 0.05
            g.update(1)
        b.v, b.att["dead"] = 0.0, dead
        b.t += 0.05
        b.att["pitch_deg"] = _dip_deg(1.3 * TRIP_DROP_M)
        g.update(1)
        assert g.trips == trips and (g.front_allow == 0.0) is bool(dead)


def test_the_history_of_the_speeds_goes_on_while_dead():
    b, g = guard()
    b.v = 0.3
    for dead in (None, None, ACCEL, ACCEL):
        b.att["dead"] = dead
        b.t += 0.05
        g.update(1)
    b.v, b.att["dead"] = 0.0, None                              # alive again just as it brakes
    b.t += 0.05
    g.update(1)
    assert g.front_allow == pytest.approx(0.009)


def fails():
    raise RuntimeError("planted")


NO_WORD = {"raises": fails, "unusable": lambda: {**unusable_attitude(), "dead": None}, "no word of it": lambda: {"usable": False}}


@pytest.mark.parametrize("how", list(NO_WORD))
def test_only_a_usable_answer_takes_a_death_back(how):
    """Else one failed read would let a straight move through until the guard's 0.3 s ran out."""
    b, g = guard(ACCEL)
    g.update(1)
    real, b.get_attitude = b.get_attitude, NO_WORD[how]
    b.t += 0.05
    g.update(1)
    assert not g.unusable()
    assert g.limit(0.1, 0.0)[2] == f"tilt_unusable: the IMU is dead ({ACCEL})"
    assert g.status()["dead"] == ACCEL and g.status()["unusable"] is True
    b.t += 1.0                                                  # quiet by its clock: `status()` asks the body, and it cannot say
    assert g.status()["dead"] == ACCEL and g.status()["unusable"] is True
    b.get_attitude = real
    b.att["dead"] = None
    g.update(1)
    assert g.limit(0.1, 0.0)[2] is None and g.status()["dead"] is None


def test_a_body_that_answers_nothing_is_refused_as_before():
    for mod in (tg, reference):
        b, g = guard(mod=mod)
        b.get_attitude = lambda: None
        with pytest.raises(AttributeError):                     # and `SafetyController` refuses on a raise
            g.update(1)


def test_a_guard_that_never_knew_an_imu_knows_no_dead_one():
    b = Body()
    b.att = {**unusable_attitude(), "dead": GRAVITY}
    g = TiltGuard(b, clock=b.clock)
    g.update(1)
    told = g.status()
    assert g.limit(0.1, 0.0) == (0.1, 0.0, None) and told["state"] == "no_imu"
    assert told["dead"] is None and told["unusable"] is False


def test_status_tells_what_the_veto_judged_by():
    """Within 0.3 s of a read the kept word, and the body is not asked (3.459's bar 10 b). Later the body's own."""
    b, g = guard()
    b.att["dead"] = GYRO
    b.t += 0.1
    assert g.status()["dead"] is None and g.status()["unusable"] is False
    g.observe()
    told = g.status()
    assert told["dead"] == GYRO and told["unusable"] is True and told["state"] == WATCHING
    b.att["dead"] = None
    b.t += 1.0                                                  # a camera step: nothing read the guard
    assert g.unusable() and g.status()["dead"] is None and g.status()["unusable"] is False
    b.att["dead"] = ACCEL
    assert g.status()["dead"] == ACCEL and g.status()["unusable"] is True
    b.att = {**unusable_attitude(), "dead": ACCEL}
    assert g.status()["dead"] == ACCEL and g.status()["unusable"] is True


@pytest.mark.parametrize("drove, before, built", [(1, ("rear", 1), ("front", -1)), (-1, ("front", -1), ("rear", 1))])
def test_the_end_that_trips_just_after_braking_can_be_the_other(drove, before, built):
    """The one case known to move the robot another way than before 3.461, and decided so: a turn in place just after
    braking, and the end that it drove toward dips. Before, that end still has its braking allowance, so the other end
    trips once it dips too. Built, with no allowance while the IMU is dead, trips it at once and backs off the way the robot came."""
    ends, at = {}, {}
    for name, mod in (("before", reference), ("built", tg)):
        b, g = guard(mod=mod)
        b.v = 0.3 * drove
        for _ in range(5):
            b.t += 0.05
            g.update(drove)
        b.v, b.att["dead"] = 0.0, ACCEL
        for n, (pitch, roll) in enumerate(((-drove, 3.8), (-0.3 * drove, 4.8))):        # first its own end alone past 0.6 cm, then both
            b.t += 0.05
            b.att["pitch_deg"], b.att["roll_deg"] = pitch, roll
            if g.update(0) == BACKING:
                break
        ends[name], at[name] = (g.last_trip["end"], g._away), n
    assert ends == {"before": before, "built": built} and at == {"before": 1, "built": 0}


# ---------------- never looser (bars 5 and 5b, in small) ----------------

@pytest.fixture(scope="module")
def strict():
    spec = importlib.util.spec_from_file_location("strict_3461", ROOT / "evaluations/imu-dies-frames-come-3461/strict.py")
    mod, was = importlib.util.module_from_spec(spec), list(sys.path)
    import logging
    level = logging.root.manager.disable
    spec.loader.exec_module(mod)
    logging.disable(level)
    sys.path[:] = was
    return mod


@pytest.fixture
def quiet(caplog):
    import logging
    logging.disable(logging.CRITICAL)
    yield
    logging.disable(logging.NOTSET)


def test_the_guard_is_never_looser_on_the_same_robot(strict, quiet):
    c = strict.whole(strict.totals(250)[0])
    assert c["late_same"] == 0 and c["other_end_unexpected"] == 0 and c["late_driving_dead"] == 0
    assert c["today_trips"] > 80 and c["after_death"] > 20 and c["stricter"] > 2000


@pytest.mark.parametrize("plant", ["unfed", "blind"])
def test_and_a_looser_one_is_found(strict, quiet, plant):
    assert strict.whole(strict.totals(120, plant)[0])["late_same"] >= 5


# ---------------- through the robot server ----------------

@pytest.fixture
def app(monkeypatch):
    from robot import server
    monkeypatch.delenv("APP_SHARED_SECRET", raising=False)
    monkeypatch.setenv("SIM_MAP", "scaled_house")
    return server.create_app()


def test_health_tells_it_and_every_path_refuses_a_straight_move(app):
    g = app.state.tilt_guard
    real, dead = g.robot.get_attitude, {"why": None}
    g.robot.get_attitude = lambda: {**real(), "dead": dead["why"]}
    c, who = TestClient(app), {"x-driver": "twin-dpad"}
    g.observe()
    t = c.get("/health").json()["tilt"]
    assert t["dead"] is None and t["unusable"] is False
    dead["why"] = ACCEL
    g.observe()
    t = c.get("/health").json()["tilt"]
    assert t["dead"] == ACCEL and t["unusable"] is True and t["state"] == WATCHING
    w = 0.1 / c.get("/wheels").json()["wheel_radius_m"]
    assert "the IMU is dead" in str(c.post("/wheels", json={"left_rad_s": w, "right_rad_s": w}, headers=who).json())
    got = c.post("/action", json={"action": "FORWARD", "duration": 0.2}, headers=who).json()
    assert got.get("executed") is not True and "the IMU is dead" in str(got)
    assert c.post("/action", json={"action": "LEFT", "duration": 0.2}, headers=who).json()["executed"] is True


def test_the_guard_asks_the_body_once_a_read(app):
    """One read a judgement, so what is refused and what is judged cannot disagree, and a slow body is asked no more than before."""
    b, g = guard(ACCEL)
    asked, real = [], b.get_attitude
    b.get_attitude = lambda: (asked.append(threading.get_ident()), real())[1]
    g.update(1)
    g.limit(0.1, 0.0)
    g.confirm(0.1)
    g.status()
    assert len(asked) == 1


def test_the_limits_are_the_sections():
    assert (DEAD_S, DEAD_FRAMES, ALIVE_S, ALIVE_GAP_S) == (0.40, 5, 1.5, 0.25) and ALIVE_S == 3 * attitude.FILTER_TAU_S
