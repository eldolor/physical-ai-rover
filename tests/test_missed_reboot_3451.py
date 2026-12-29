# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_missed_reboot_3451.py

PLAN-ros-alignment.md 3.451: a motor-board reboot that neither the board's
clock nor its odometers showed. Part 1 sends the set-up again when frames
come back after a silence; part 2 sends the heartbeat and the lamps once a
second on the serial line. Bar 10: each has a test here that fails without
it. The boards are `evaluations/missed-reboot-3451/bars.py`'s `Boot`: deaf as
well as silent while they boot, as a real one is.
"""

import contextlib
import importlib.util
import threading
import time
from pathlib import Path

import pytest

import robot.hardware_robot as hr
from robot.hardware_robot import HardwareRobot, WheelFeedbackLost

BARS = Path(__file__).resolve().parents[1] / "evaluations" / "missed-reboot-3451" / "bars.py"
SPEED = 0.3                 # m/s
LAMPS = {"T": 132, "IO4": 40, "IO5": 50}


@pytest.fixture(scope="module")
def bars():
    with pytest.MonkeyPatch.context() as mp:
        mp.syspath_prepend(str(BARS.parent))
        spec = importlib.util.spec_from_file_location("missed_reboot_3451_bars", BARS)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        yield module


@pytest.fixture
def car(bars):
    """make(firmware, web=, booting=, **HardwareRobot's) -> (robot, boot)"""
    made = []

    def make(firmware="stock", web=False, booting=False, age_ms=10_000, ready=True, **kw):
        boot = bars.Boot(firmware, age_ms=age_ms, web=web, booting=booting)
        made.append(boot)
        robot = HardwareRobot(boot.board.path, **kw,
                              **({"command_url": boot.face.url} if web else {}))
        made.append(robot)
        if ready:
            # Two frames: what the first one sent has gone out.
            assert _wait(lambda: robot.frames >= 2), "no feedback"
            assert robot._http is None or robot._http.flush(2.0)
        return robot, boot

    yield make
    for x in reversed(made):
        x.close()


def _wait(cond, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.005)
    return cond()


def _lit(robot, boot):
    robot.set_lights(40, 50)
    assert _wait(lambda: boot.board.lights == [40, 50] and boot.board.heartbeat_ms == 200)


def _missed_reboot(robot, boot, silent_s=1.2):
    """A reboot neither path can see: a standing car, and on the fork a board
    that lived a shorter time than its next boot takes."""
    with boot.board.lock:
        boot.board._booted_at, boot.board._millis_start = time.monotonic(), 0
    time.sleep(0.15)                    # the host hears the young clock
    seen, t0 = robot.board_reboots, time.monotonic()
    boot.reboot(silent_s)
    assert boot.board.heartbeat_ms == 3000 and boot.board.lights == [0, 0]
    return seen, boot.first_frame_after(t0 + silent_s / 2)


# ---------- part 1: frames after a silence ----------

@pytest.mark.parametrize("web", [False, True], ids=["serial", "web"])
@pytest.mark.parametrize("firmware", ["stock", "fork"])
def test_a_missed_reboot_gets_the_heartbeat_and_the_lamps_back(car, firmware, web):
    robot, boot = car(firmware, web=web, set_up_refresh=False)      # part 1 alone
    _lit(robot, boot)
    seen, _ = _missed_reboot(robot, boot)
    assert _wait(lambda: boot.board.heartbeat_ms == 200 and boot.board.lights == [40, 50]), \
        (boot.board.heartbeat_ms, boot.board.lights)
    assert robot.board_reboots == seen, "the reboot was seen: this tests nothing"
    assert robot.feedback_status()["set_up_resends"] == 1
    assert robot.lights_status()["sent"] is True


@pytest.mark.parametrize("firmware", ["stock", "fork"])
def test_a_set_up_lost_while_the_board_boots_goes_again(car, firmware):
    robot, boot = car(firmware, booting=True, ready=False, set_up_refresh=False,
                      camera_tilt_deg=10.0)
    assert _wait(lambda: len(boot.dropped) >= 4), boot.dropped      # 136, 131, 133, 132
    robot.set_lights(40, 50)
    assert _wait(lambda: any(c == LAMPS for _, c in list(boot.dropped)))
    assert boot.board.heartbeat_ms == 3000
    boot.end_boot(0.05)
    assert _wait(lambda: boot.board.heartbeat_ms == 200 and boot.board.lights == [40, 50])
    assert _wait(lambda: boot.board.gimbal_commands), "the open-loop tilt did not go again"
    assert robot.feedback_status()["set_up_resends"] == 0       # a clean start reads 0


def test_a_seen_reboot_gets_one_set_up_not_two(car):
    robot, boot = car("fork", age_ms=60_000, set_up_refresh=False)
    _lit(robot, boot)
    t0 = time.monotonic()
    boot.reboot(1.2)
    assert _wait(lambda: robot.board_reboots == 1)
    time.sleep(0.2)
    assert len(boot.times(136, t0)) == 1 and len(boot.times(132, t0)) == 1
    assert robot.feedback_status()["set_up_resends"] == 0


def test_a_silence_that_was_no_reboot_moves_neither_the_camera_nor_a_wheel(car):
    """Bar 8, the car driving: the host's own rule zeroes the command, and
    nothing starts a wheel, or undoes a look, when the frames come back."""
    robot, boot = car("stock", gimbal=True, set_up_refresh=False)
    robot.look_step(40.0)
    w = SPEED / robot.wheel_radius_m
    going = threading.Event()
    going.set()

    def loop():
        while going.is_set():
            time.sleep(0.05)
            with contextlib.suppress(WheelFeedbackLost):
                robot.advance(0.05)

    t = threading.Thread(target=loop, daemon=True)
    t.start()
    try:
        robot.set_wheel_velocity(w, w)
        assert _wait(lambda: boot.board.setpoint == [SPEED, SPEED])
        time.sleep(0.3)
        looks, t0 = len(boot.board.gimbal_commands), time.monotonic()
        boot.board.silent_until = t0 + 1.2
        assert _wait(lambda: robot.set_up_resends == 1)
        time.sleep(0.4)
    finally:
        going.clear()
        t.join(1)
    # The one change is the host's own stale zero (3.34), not a start.
    moves = [e[2:] for e in boot.board.setpoint_history() if e[1] >= t0]
    assert moves == [((0.0, 0.0), "T:1")], moves
    assert robot.board_reboots == 0
    assert len(boot.board.gimbal_commands) == looks


# ---------- part 2: the refresh ----------

def test_a_set_up_lost_on_the_wire_comes_back_with_the_refresh(car, monkeypatch):
    monkeypatch.setattr(hr, "SET_UP_REFRESH_S", 0.4)
    monkeypatch.setattr(hr, "BOOT_SILENCE_S", 1e9)                  # part 2 alone
    robot, boot = car("stock")
    _lit(robot, boot)
    seen, _ = _missed_reboot(robot, boot, silent_s=0.3)
    assert _wait(lambda: boot.board.heartbeat_ms == 200 and boot.board.lights == [40, 50])
    assert robot.board_reboots == seen and robot.set_up_resends == 0


def test_the_refresh_is_never_near_the_heartbeat():
    """M130: slower than twice the heartbeat, it could not hold the wheels on
    even if `T:136` fed the heartbeat."""
    assert hr.SET_UP_REFRESH_S >= 2 * hr.HEARTBEAT_MS / 1000.0
    assert hr.BOOT_SILENCE_S < 1.7          # setup()'s two unconditional delays


def test_a_dead_wheel_loop_still_stops_under_a_forced_refresh(car, monkeypatch):
    """Bar 4: the reader lives and refreshes; the board's heartbeat still
    fires, because `T:136` does not feed it."""
    monkeypatch.setattr(hr, "SET_UP_REFRESH_S", 0.05)
    robot, boot = car("stock")
    w = SPEED / robot.wheel_radius_m
    robot.set_wheel_velocity(w, w)                  # and no loop sends it again
    assert _wait(lambda: boot.board.setpoint == [SPEED, SPEED])
    assert _wait(lambda: boot.board.setpoint == [0.0, 0.0]), "the refresh held the wheels on"
    _, stopped, _, cause = boot.board.setpoint_history()[-1]
    last = boot.times(1, 0.0)[-1]
    assert cause == "heartbeat"
    assert any(last < t <= stopped for t in boot.times(136, 0.0)), "no refresh in the window"


def test_the_refresh_can_be_turned_off_and_a_typo_refuses(car, monkeypatch):
    from robot import factory

    monkeypatch.delenv("ROBOT_SET_UP_REFRESH", raising=False)
    assert factory._set_up_refresh() is True
    for value, on in (("", True), ("on", True), ("off", False), (" OFF ", False)):
        monkeypatch.setenv("ROBOT_SET_UP_REFRESH", value)
        assert factory._set_up_refresh() is on, value
    monkeypatch.setenv("ROBOT_SET_UP_REFRESH", "of")
    with pytest.raises(ValueError, match="ROBOT_SET_UP_REFRESH"):
        factory._set_up_refresh()
    monkeypatch.setattr(hr, "SET_UP_REFRESH_S", 0.1)
    robot, boot = car("stock", set_up_refresh=False)
    n = len(boot.times(136, 0.0))
    time.sleep(0.5)
    assert len(boot.times(136, 0.0)) == n
    assert robot.feedback_status()["set_up_refresh"] is False


def test_the_factory_hands_the_switch_to_the_body(monkeypatch):
    from robot import factory

    given = {}

    class Fake:
        def __init__(self, port, **kw):
            given.update(kw)

    monkeypatch.setattr(hr, "HardwareRobot", Fake)
    monkeypatch.setattr(factory, "real_board_body", lambda config: factory.fake_board_body())
    for name in ("SIM_MOTOR_BOARD", "ROBOT_LIDAR", "ROBOT_CAMERA", "SIM_CAMERA", "ROBOT_DEPTH",
                 "ROBOT_DRIVE", "ROBOT_COMMAND_URL", "ROBOT_FRAME_LOG", "ROBOT_SET_UP_REFRESH"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ROBOT_MODE", "hardware")
    monkeypatch.setenv("ROBOT_SERIAL", "/dev/null")
    factory.get_robot()
    assert given.get("set_up_refresh", True) is True
    monkeypatch.setenv("ROBOT_SET_UP_REFRESH", "off")
    factory.get_robot()
    assert given["set_up_refresh"] is False


def test_the_web_route_gets_no_refresh(car, monkeypatch):
    monkeypatch.setattr(hr, "SET_UP_REFRESH_S", 0.05)
    robot, boot = car("stock", web=True)
    n = boot.face.requests
    time.sleep(0.5)
    assert boot.face.requests == n
    assert robot.feedback_status()["set_up_refresh"] is False


# ---------- the lamps are what a person last asked ----------

def test_a_request_during_a_refresh_is_not_undone_by_it(car):
    """The refresh has read the old lamps and not yet sent them when a person
    asks for new ones. Without `_lights_lock` the old value lands last."""
    robot, boot = car("stock", set_up_refresh=False)
    _lit(robot, boot)
    held, send = threading.Event(), robot._send

    def slow(obj):
        if obj == LAMPS:
            held.set()
            time.sleep(0.3)
        return send(obj)

    robot._send = slow
    refresh = threading.Thread(target=robot._send_refresh, daemon=True)
    refresh.start()
    assert held.wait(1.0)
    robot.set_lights(7, 8)
    refresh.join(2.0)
    time.sleep(0.1)
    assert boot.board.lights == [7, 8], boot.board.lights
