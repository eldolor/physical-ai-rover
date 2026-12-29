# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_lights_audio_3252.py

PLAN-ros-alignment.md 3.252.D: the front lights (`T:132`) and the speakers
through the robot server, the simulator and the fakes first. Bars DL1-DL3
and DS1-DS2 are in docs/plans/ros-alignment/3.252-near-field-phantoms.md.

The lights run on the real backend, `HardwareRobot`, over the fake board's
serial line and its web route (`FakeEsp32Http`), in process and through the
robot server's routes. The speakers run on a fake player, a shell script
that sleeps, so no test needs a sound device.
"""

import os
import stat
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import robot.server as server
from robot import audio as audio_mod
from robot.hardware_robot import HardwareRobot
from robot.interface import RobotInterface
from robot.ros_drive import RosDriveRobot
from sim.fake_esp32 import FakeEsp32, FakeEsp32Http
from sim.maps.scaled_house import build_scaled_world
from sim.mock_robot import MockRobot


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    # One ALSA card, so a named device reads present (robot/audio.py's
    # device_absent); the tests that need none point it elsewhere.
    cards = tmp_path / "asound"
    (cards / "card0").mkdir(parents=True)
    os.symlink("card0", cards / "Device")
    monkeypatch.setattr(audio_mod, "ASOUND_DIR", cards)
    monkeypatch.delenv("APP_SHARED_SECRET", raising=False)
    monkeypatch.delenv("ROBOT_DRIVE", raising=False)
    monkeypatch.delenv("ROBOT_AUDIO", raising=False)
    monkeypatch.delenv("ROBOT_AUDIO_PLAYER", raising=False)


def _wait(cond, timeout=2.0, step=0.005):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cond():
            return True
        time.sleep(step)
    return cond()


def _car(route, delay_s=0.0, firmware=None, millis_at_boot=0):
    body = MockRobot(build_scaled_world(), render=False)
    board = FakeEsp32(body, firmware=firmware, millis_at_boot=millis_at_boot)
    face = FakeEsp32Http(board, delay_s=delay_s) if route == "http" else None
    robot = HardwareRobot(board.path, sensors=body,
                          command_url=face.url if face is not None else None,
                          set_up_refresh=False)     # 3.451's once a second: these count T:132s
    # Two frames: the first one's set-up (3.451) is sent, or queued, by then.
    assert _wait(lambda: robot.frames >= 2), "no first frame"
    if face is not None:
        assert robot._http.flush(1.0)
    return robot, board, face


def _after_start(cmds):
    """The commands after the start-up's off (Thermos 4), which is pinned
    on its own, and the first frame's (3.451; the web route may have made
    the two one)."""
    off = {"T": 132, "IO4": 0, "IO5": 0}
    assert cmds[:1] == [off], cmds
    return cmds[2:] if cmds[1:2] == [off] else cmds[1:]


def _close(robot, board, face):
    robot.close()
    if face is not None:
        face.close()
    board.close()


def _lights_on_board(board, face):
    """What reached the board: on the web route, what its face handled."""
    if face is not None:
        return [c for _, c in face.received if isinstance(c, dict) and c.get("T") == 132]
    return list(board.light_commands)


def _app_with(monkeypatch, robot):
    monkeypatch.setattr(server, "get_robot", lambda *a, **kw: robot)
    return server.create_app()


BAD = [{"base": 256, "head": 0}, {"base": -1, "head": 0}, {"base": 0, "head": 300},
       {"base": 1.5, "head": 0}, {"base": "255", "head": 0}, {"base": True, "head": 0},
       {"base": 255}, {"base": 1, "head": 2, "flash": 1}, {"base": None, "head": 0}]


# ---------- DL1: the exact command, both routes; out of range refused ----------


@pytest.mark.parametrize("route", ["serial", "http"])
def test_dl1_in_process_the_board_gets_exactly_t132(route):
    robot, board, face = _car(route)
    try:
        out = robot.set_lights(255, 0)
        assert out == {"ok": True, "base": 255, "head": 0}
        assert _wait(lambda: board.lights == [255, 0]), "no T:132 reached the board"
        assert _wait(lambda: _after_start(_lights_on_board(board, face)))
        assert _after_start(_lights_on_board(board, face)) == [{"T": 132, "IO4": 255, "IO5": 0}]
        assert board.lights == [255, 0]
        if face is not None:
            # The web route carries it; the serial line carries nothing.
            assert _after_start(board.light_commands) == [{"T": 132, "IO4": 255, "IO5": 0}]
        status = robot.lights_status()
        assert (status["base"], status["head"], status["sent"], status["route"]) == \
            (255, 0, True, route)
    finally:
        _close(robot, board, face)


@pytest.mark.parametrize("route", ["serial", "http"])
def test_dl1_through_the_server(monkeypatch, route):
    robot, board, face = _car(route)
    try:
        with TestClient(_app_with(monkeypatch, robot)) as client:
            r = client.post("/lights", json={"base": 255, "head": 0})
            assert r.status_code == 200 and r.json() == {"ok": True, "base": 255, "head": 0}
            assert _wait(lambda: _after_start(_lights_on_board(board, face)))
            assert _after_start(_lights_on_board(board, face)) == \
                [{"T": 132, "IO4": 255, "IO5": 0}]
            health = client.get("/health").json()
            assert health["lights"]["base"] == 255 and health["lights"]["head"] == 0
            for bad in BAD:
                r = client.post("/lights", json=bad)
                assert r.status_code == 422, (bad, r.status_code, r.text)
            time.sleep(0.05)
            # Refused, never clamped: nothing more went to the board.
            assert _after_start(_lights_on_board(board, face)) == \
                [{"T": 132, "IO4": 255, "IO5": 0}]
            assert board.lights == [255, 0]
    finally:
        _close(robot, board, face)


def test_dl1_the_simulator_keeps_the_values_and_health_reports_them():
    with TestClient(server.create_app()) as client:
        r = client.post("/lights", json={"base": 10, "head": 200}, headers={"x-driver": "brain"})
        assert r.json() == {"ok": True, "base": 10, "head": 200}
        lights = client.get("/health").json()["lights"]
        assert (lights["base"], lights["head"], lights["route"]) == (10, 200, "sim")
        assert client.post("/lights", json={"base": 0, "head": 256}).status_code == 422


def test_a_body_with_no_lights_says_so():
    assert RobotInterface.set_lights(object(), 1, 2) == {"ok": False, "reason": "no_lights"}
    assert RobotInterface.lights_status(object()) is None


def test_drive_ros_passes_the_lights_to_the_wrapped_body():
    inner = MockRobot(build_scaled_world(), render=False)
    wrapper = SimpleNamespace(inner=inner)
    assert RosDriveRobot.set_lights(wrapper, 7, 8) == {"ok": True, "base": 7, "head": 8}
    assert RosDriveRobot.lights_status(wrapper)["base"] == 7


@pytest.mark.parametrize("route", ["serial", "http"])
def test_the_start_switches_the_lights_off(route):
    """Thermos 4: a server that crashed with them lit must not start
    reporting them off while the lamps still burn."""
    body = MockRobot(build_scaled_world(), render=False)
    board = FakeEsp32(body)
    board.lights = [200, 200]                  # lit by the last run, no reboot
    face = FakeEsp32Http(board) if route == "http" else None
    robot = HardwareRobot(board.path, sensors=body,
                          command_url=face.url if face is not None else None)
    try:
        assert _wait(lambda: board.lights == [0, 0]), board.lights
        assert robot.lights_status()["sent"] is True
    finally:
        _close(robot, board, face)


def test_a_board_reboot_gets_the_lights_again():
    """The firmware switches both off at boot; the host still wants them on.
    Our fork's board clock is what makes a standing board's reboot seen.

    3.252.O: the clock starts at 10 s (the reboot puts it back to 0), so a
    late first frame after the reboot still shows it going back."""
    robot, board, face = _car("serial", firmware="fork", millis_at_boot=10_000)
    try:
        robot.set_lights(40, 50)
        assert _wait(lambda: board.lights == [40, 50])
        reboots = robot.board_reboots
        board.reboot()
        assert board.lights == [0, 0]
        assert _wait(lambda: robot.board_reboots > reboots, timeout=3.0), "reboot unseen"
        assert _wait(lambda: board.lights == [40, 50]), board.lights
    finally:
        _close(robot, board, face)


# ---------- DL2: a stop after a light reaches the board first (web route) ----------


def _is_stop(cmd):
    return cmd.get("T") == 1 and not cmd.get("L") and not cmd.get("R")


@pytest.mark.timing
def test_dl2_a_stop_after_a_light_reaches_the_board_first_50_of_50(monkeypatch):
    """Through the server over its routes: light A is held at the board
    (under the sender's 0.10 s patience), light B and a Stop queue behind
    it; the board must handle the Stop before B, every trial."""
    import threading
    gate = threading.Event()
    gate.set()

    def delay():
        gate.wait(0.09)
        return 0.0

    robot, board, face = _car("http", delay_s=delay)
    first, queued, trials = 0, 0, 50
    try:
        with TestClient(_app_with(monkeypatch, robot)) as client:
            for trial in range(trials):
                a, b = (trial + 1, 0), (0, trial + 1)
                assert robot._http.flush(1.0)
                start = len(face.received)
                gate.clear()
                asked = face.requests
                t0 = time.monotonic()
                assert client.post("/lights", json={"base": a[0], "head": a[1]}).json()["ok"]
                assert _wait(lambda: face.requests > asked, timeout=0.05), "A never left"
                assert client.post("/lights", json={"base": b[0], "head": b[1]}).json()["ok"]
                assert client.post("/stop").json()["executed"]
                in_time = time.monotonic() - t0 < 0.08     # both queued while A was held
                gate.set()
                assert robot._http.flush(1.0)
                got = [c for _, c in face.received[start:] if isinstance(c, dict)]
                i_b = next(i for i, c in enumerate(got)
                           if c == {"T": 132, "IO4": b[0], "IO5": b[1]})
                stops = [i for i, c in enumerate(got) if _is_stop(c)]
                assert stops, f"trial {trial}: no stop reached the board: {got}"
                if in_time:
                    queued += 1
                    first += stops[0] < i_b
    finally:
        gate.set()
        _close(robot, board, face)
    print(f"DL2: stop first in {first} of {queued} queued trials ({trials} run)")
    assert queued >= 45, f"only {queued} of {trials} trials queued behind A: the harness, not the bar"
    assert first == queued, f"the stop went first in {first} of {queued}"


def _stops_behind_a_light_on_the_wire(left_s=0.05):
    """Ten stops, each sent once a light has left: how long each took.
    `left_s`, the wait for the light to leave: the timing test keeps 50 ms,
    since a light seen late has landed (30 ms) and its stop would measure
    nothing; the fast test only needs the stops to land (3.434.C)."""
    robot, board, face = _car("http", delay_s=0.03)
    waits = []
    try:
        for i in range(10):
            assert robot._http.flush(1.0)
            asked = face.requests
            robot.set_lights(i, i)
            assert _wait(lambda: face.requests > asked, timeout=left_s)
            t0 = time.monotonic()
            robot.stop()
            assert _wait(lambda: any(_is_stop(c) for t, c in face.received if t >= t0
                                     and isinstance(c, dict)), timeout=1.0)
            landed = next(t for t, c in face.received if t >= t0 and isinstance(c, dict)
                          and _is_stop(c))
            waits.append(landed - t0)
    finally:
        _close(robot, board, face)
    return waits


def test_dl2_a_light_already_on_the_wire_still_lets_the_stop_land():
    """The stop waits behind a light that left, and lands."""
    assert len(_stops_behind_a_light_on_the_wire(left_s=2.0)) == 10   # 3.434.C: 50 ms missed under load


@pytest.mark.timing
def test_dl2_a_light_already_on_the_wire_delays_a_stop_by_one_request_at_most():
    """The stop waits behind a light that left: 3.252.D's reported figure,
    bounded at 150 ms. 3.437: the wall-clock bar, run alone."""
    waits = _stops_behind_a_light_on_the_wire()
    print(f"DL2 (reported): a stop behind a light on the wire landed in "
          f"max {max(waits) * 1000:.0f} ms over {len(waits)}")
    assert max(waits) < 0.15


def test_a_flood_of_lights_keeps_one_queued_and_drops_no_set_up():
    """Review (/code-review): every T:132 went into the 32-slot set-up
    queue, which drops its oldest, so a slider dragged on the twin could
    push the heartbeat's set-up out. A light now replaces a light queued."""
    import threading
    gate = threading.Event()
    gate.set()

    def delay():
        gate.wait(0.09)
        return 0.0

    robot, board, face = _car("http", delay_s=delay)
    try:
        assert robot._http.flush(1.0)
        start, dropped = len(face.received), robot._http.dropped
        gate.clear()
        asked = face.requests
        robot.set_lights(1, 1)                      # on the wire, held
        assert _wait(lambda: face.requests > asked, timeout=2.0)   # 3.434.C: setup only; 50 ms missed under load
        robot._send({"T": 136, "cmd": 200})         # the heartbeat's set-up
        for i in range(100):
            robot.set_lights(i % 256, 255 - i % 256)
        gate.set()
        assert robot._http.flush(1.0)
        got = [c for _, c in face.received[start:] if isinstance(c, dict)]
        lights = [c for c in got if c.get("T") == 132]
        assert {"T": 136, "cmd": 200} in got, got
        assert robot._http.dropped == dropped
        assert len(lights) == 2, lights             # the held one and the newest
        assert lights[-1] == {"T": 132, "IO4": 99, "IO5": 156}
        assert board.lights == [99, 156]
    finally:
        gate.set()
        _close(robot, board, face)


class _StubRoute:
    """HttpCommandSender with `_request` stubbed: what the board got."""

    @staticmethod
    def make(request):
        from robot.board_http import HttpCommandSender

        class Stub(HttpCommandSender):
            def _request(self, obj):
                return request(obj)
        return Stub("http://127.0.0.1:9")


def test_a_failed_light_never_lands_after_a_newer_one():
    """Thermos 1: L1 times out with L2 queued; L1 used to go back in front,
    the next light replaced it, and the board ended on L2 -- lit after an
    off. Now the board ends on the newest light."""
    import threading
    got, gate, n = [], threading.Event(), [0]

    def request(obj):
        n[0] += 1
        if n[0] == 1:
            gate.wait(2)
            raise TimeoutError("lost")
        got.append(obj)
        return 200
    s = _StubRoute.make(request)
    try:
        s.submit({"T": 132, "IO4": 1, "IO5": 1})
        assert _wait(lambda: n[0] == 1)
        s.submit({"T": 132, "IO4": 2, "IO5": 2})
        gate.set()
        time.sleep(0.005)                           # inside RETRY_PAUSE_S
        s.submit({"T": 132, "IO4": 0, "IO5": 0})
        assert s.flush(1.0, settled=True)
    finally:
        s.close()
    lights = [c["IO4"] for c in got if c.get("T") == 132]
    assert lights and lights[-1] == 0, lights


def test_a_stream_of_lights_does_not_starve_a_speed():
    """Thermos 2: a light every 20 ms over 40 ms requests kept the set-up
    queue full, every speed waited past COMMAND_STALE_S and went out as a
    zero. Now a light never goes twice in a row ahead of a speed."""
    import threading
    got = []

    def request(obj):
        time.sleep(0.04)
        got.append(obj)
        return 200
    s = _StubRoute.make(request)
    run = [True]

    def lights():
        i = 0
        while run[0]:
            s.submit({"T": 132, "IO4": i % 256, "IO5": 0})
            i += 1
            time.sleep(0.02)
    t = threading.Thread(target=lights)
    t.start()
    try:
        time.sleep(0.1)
        ok = []
        for _ in range(30):
            ok.append(s.submit({"T": 1, "L": 0.1, "R": 0.1}))
            time.sleep(0.05)
    finally:
        run[0] = False
        t.join()
        s.close()
    speeds = [c for c in got if c.get("T") == 1 and c.get("L")]
    print(f"Thermos 2: 30 speeds asked, {ok.count(False)} refused, {len(speeds)} delivered, "
          f"{s.expired} expired")
    assert ok.count(False) == 0 and s.expired == 0
    assert len(speeds) >= 10


def test_a_dead_route_still_reads_stale_under_a_stream_of_lights():
    """Review: a failed light dropped for a newer one took its queue time
    with it, so a light every 20 ms kept a dead route's age near 0.1 s and
    a speed was accepted. The age now survives the coalesce."""
    import threading

    def request(obj):
        time.sleep(0.1)
        raise TimeoutError("dead")
    s = _StubRoute.make(request)
    run = [True]

    def lights():
        i = 0
        while run[0]:
            s.submit({"T": 132, "IO4": i % 256, "IO5": 0})
            i += 1
            time.sleep(0.02)
    t = threading.Thread(target=lights)
    t.start()
    try:
        time.sleep(0.8)
        assert s.stale()
        assert s.submit({"T": 1, "L": 0.1, "R": 0.1}) is False
    finally:
        run[0] = False
        t.join()
        s.close()


def test_a_light_the_board_never_answers_is_dropped_and_speeds_go():
    """Review (second opinion): a board that never answers `T:132`. The
    light was retried forever and aged the route, so 56 of 60 speeds over
    3 s were refused. Now it is dropped after LIGHT_TRIES, said so, and
    the speeds go."""
    import logging
    from robot import board_http

    def request(obj):
        if obj.get("T") == 132:
            time.sleep(board_http.COMMAND_TIMEOUT_S)
            raise TimeoutError("timed out")
        time.sleep(0.005)
        return 200
    s = _StubRoute.make(request)
    records = []
    handler = logging.Handler()
    handler.emit = records.append
    board_http.log.addHandler(handler)
    try:
        s.submit({"T": 132, "IO4": 255, "IO5": 0})
        ok = []
        for _ in range(60):
            ok.append(s.submit({"T": 1, "L": 0.1, "R": 0.1}))
            time.sleep(0.05)
        status = s.status()
    finally:
        board_http.log.removeHandler(handler)
        s.close()
    print(f"never-answered light: 60 speeds asked, {ok.count(False)} refused, "
          f"{getattr(s, 'lights_dropped', None)} light dropped")
    assert ok.count(False) <= 2, ok.count(False)       # 0 measured; 55 of 60 before
    assert s.lights_dropped == 1 and status["lights_dropped"] == 1
    assert "no answer" in status["last_error"]
    assert any(r.levelno == logging.WARNING and "light" in r.getMessage() for r in records)


def test_a_route_that_dies_after_an_answer_reads_stale_under_lights():
    """Review of the fix: a light timed out, a speed was answered, then the
    route died while lights streamed. The light put back took that answer
    as its age, the next failure read the route as alive, and a speed was
    accepted. The route's age now runs from the first unanswered request."""
    import threading
    dead = threading.Event()

    def request(obj):
        if dead.is_set():
            time.sleep(0.1)
            raise TimeoutError("dead")
        if obj.get("T") == 132:
            time.sleep(0.1)
            raise TimeoutError("lost")
        dead.set()                          # this speed is the last answer
        return 200
    s = _StubRoute.make(request)
    run = [True]

    def lights():
        i = 0
        while run[0]:
            s.submit({"T": 132, "IO4": i % 256, "IO5": 0})
            i += 1
            time.sleep(0.15)                # each light its own, rarely coalesced
    t = threading.Thread(target=lights)
    try:
        s.submit({"T": 132, "IO4": 255, "IO5": 0})
        s.submit({"T": 1, "L": 0.1, "R": 0.1})
        assert _wait(dead.is_set)
        t.start()
        time.sleep(0.3)
        stale = []
        for _ in range(20):
            stale.append(s.stale())
            time.sleep(0.05)
        accepted = s.submit({"T": 1, "L": 0.1, "R": 0.1})
    finally:
        run[0] = False
        if t.is_alive():
            t.join()
        s.close()
    assert all(stale), stale
    assert accepted is False


def test_a_dead_route_stays_stale_after_its_only_light_is_dropped():
    """Review of the fix: on a dead route with only a light pending, the
    drop left nothing to age, and the next speed was accepted. It is
    refused, and a zero goes in its place."""
    from robot import board_http

    def request(obj):
        time.sleep(board_http.COMMAND_TIMEOUT_S)
        raise TimeoutError("dead")
    s = _StubRoute.make(request)
    try:
        s.submit({"T": 132, "IO4": 255, "IO5": 0})
        assert _wait(lambda: s.lights_dropped == 1, timeout=2.0)
        time.sleep(board_http.COMMAND_STALE_S)      # nothing pending: it ages on
        assert s.stale()
        assert s.submit({"T": 1, "L": 0.3, "R": 0.3}) is False
    finally:
        s.close()


def test_a_route_with_only_lights_recovers_after_a_drop():
    """Review: with no wheel command ever issued, a dropped light left
    nothing to probe the route, so it read down for good after the board
    came back. A zero now goes until it is answered."""
    import threading
    from robot import board_http
    dead = threading.Event()
    dead.set()
    got = []

    def request(obj):
        if dead.is_set():
            time.sleep(board_http.COMMAND_TIMEOUT_S)
            raise TimeoutError("dead")
        got.append(obj)
        return 200
    s = _StubRoute.make(request)
    try:
        s.submit({"T": 132, "IO4": 255, "IO5": 0})
        assert _wait(lambda: s.lights_dropped == 1, timeout=2.0)
        dead.clear()
        assert _wait(lambda: not s.stale() and s.status()["undelivered_age_s"] is None,
                     timeout=1.0)
        assert s.submit({"T": 1, "L": 0.1, "R": 0.1}) is True
    finally:
        s.close()
    assert got[0] == board_http.ZERO, got


def test_no_speed_repeat_goes_on_a_dead_route_after_a_light_is_dropped():
    """Thermos: a speed answered, the route died, a light was tried twice
    and dropped; the newest speed's repeats then went out at route ages
    0.29, 0.41 and 0.53 s. They go as zeros now."""
    import threading
    from robot import board_http
    dead = threading.Event()
    late = []

    def request(obj):
        if obj.get("T") == 1 and not _is_zero_cmd(obj):
            age = s.status()["undelivered_age_s"]
            if dead.is_set() and age is not None and age > board_http.COMMAND_STALE_S:
                late.append((obj, age))
        if dead.is_set():
            time.sleep(board_http.COMMAND_TIMEOUT_S)
            raise TimeoutError("dead")
        return 200
    s = _StubRoute.make(request)
    try:
        assert s.submit({"T": 1, "L": 0.2, "R": 0.2})
        assert s.flush(1.0, settled=True)
        dead.set()
        s.submit({"T": 132, "IO4": 255, "IO5": 0})
        assert _wait(lambda: s.lights_dropped == 1, timeout=2.0)
        time.sleep(0.5)
    finally:
        s.close()
    assert late == [], late


def test_an_older_light_dropped_behind_a_newer_one_leaves_it_sent():
    """Review: L1 timed out twice while L2 waited; L1's drop marked L2's
    set unsent though L2 was then delivered. Only the newest light's fate
    counts."""
    import threading
    from robot import board_http
    gate = threading.Event()

    def request(obj):
        if obj.get("T") == 132 and obj["IO4"] == 1:
            gate.wait(2)
            time.sleep(board_http.COMMAND_TIMEOUT_S)
            raise TimeoutError("lost")
        return 200
    s = _StubRoute.make(request)
    try:
        s.submit({"T": 132, "IO4": 1, "IO5": 0})
        time.sleep(0.02)
        s.submit({"T": 132, "IO4": 2, "IO5": 0})
        assert s.newest_light == "queued"
        gate.set()
        assert s.flush(2.0, settled=True)
    finally:
        s.close()
    assert s.newest_light == "delivered", (s.newest_light, s.lights_dropped)


def test_a_light_pushed_out_of_a_full_queue_reads_dropped():
    """Thermos: on a dead route a queued light pushed out by 32 later
    set-up commands left `newest_light` at queued, so `sent` stayed True."""
    import threading
    from robot import board_http
    gate = threading.Event()

    def request(obj):
        gate.wait(3)
        raise TimeoutError("dead")
    s = _StubRoute.make(request)
    try:
        s.submit({"T": 136, "cmd": 1})                  # held on the wire
        assert _wait(lambda: s._inflight_at is not None)
        s.submit({"T": 132, "IO4": 255, "IO5": 0})
        for i in range(board_http.SETUP_QUEUE_MAX):
            s.submit({"T": 4, "cmd": i})
        assert s.newest_light == "dropped" and s.lights_dropped == 1
    finally:
        gate.set()
        s.close()


def _is_zero_cmd(obj):
    return not obj.get("L") and not obj.get("R")


def test_a_dropped_light_shows_in_the_robots_health(monkeypatch):
    """`dropped` counts them, and `sent` reads False for a set queued
    before the drop (Thermos): the lamps may not show it."""
    robot, board, face = _car("http")
    try:
        assert robot.lights_status()["dropped"] == 0
        robot.set_lights(0, 0)
        assert robot._http.flush(1.0)
        assert robot.lights_status()["sent"] is True
        monkeypatch.setattr(robot._http, "lights_dropped", 1)
        monkeypatch.setattr(robot._http, "newest_light", "dropped")
        assert robot.lights_status()["dropped"] == 1
        assert robot.lights_status()["sent"] is False
        robot.set_lights(0, 0)
        assert robot.lights_status()["sent"] is True
    finally:
        _close(robot, board, face)


# ---------- DL3: the server's shutdown switches both off ----------


@pytest.mark.parametrize("route", ["serial", "http"])
def test_dl3_the_servers_shutdown_sends_io4_0_and_io5_0(monkeypatch, route):
    robot, board, face = _car(route)
    try:
        with TestClient(_app_with(monkeypatch, robot)) as client:
            assert client.post("/lights", json={"base": 200, "head": 100}).json()["ok"]
            assert _wait(lambda: board.lights == [200, 100])
        # The lifespan's close() flushed the web route.
        assert _lights_on_board(board, face)[-1] == {"T": 132, "IO4": 0, "IO5": 0}
        assert board.lights == [0, 0]
        if face is not None:
            got = [c for _, c in face.received if isinstance(c, dict)]
            last_light = max(i for i, c in enumerate(got) if c.get("T") == 132)
            # The wheels' stop went before the lights' off.
            assert any(_is_stop(c) for c in got[:last_light]), got
    finally:
        if face is not None:
            face.close()
        board.close()


def test_dl3_the_simulator_switches_them_off_too():
    app = server.create_app()
    with TestClient(app) as client:
        client.post("/lights", json={"base": 9, "head": 9})
        robot = app.state.battery["robot"]
    assert robot.lights_status()["base"] == 0 and robot.lights_status()["head"] == 0


def test_dl3_a_light_that_raises_still_closes_the_body(monkeypatch):
    robot, board, face = _car("serial")
    closed = []
    real_close = robot.close

    def boom(base, head):
        raise RuntimeError("no lamp")
    robot.set_lights = boom
    robot.close = lambda: (closed.append(True), real_close())
    try:
        with TestClient(_app_with(monkeypatch, robot)):
            pass
        assert closed
    finally:
        board.close()


# ---------- DS1: the speakers ----------


def _fake_player(tmp_path, seconds=2.0):
    """A player that writes its arguments and sleeps, as aplay plays."""
    log = tmp_path / "player.log"
    script = tmp_path / "fake-aplay"
    script.write_text(f"#!/bin/sh\necho \"$@\" >> {log}\nexec sleep {seconds}\n")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return script, log


def _play_then_ask_ten_times(monkeypatch, tmp_path):
    """One sound, then ten more while it plays: each answer checked, and
    how long each took."""
    player, log = _fake_player(tmp_path, 2.0)
    monkeypatch.setenv("ROBOT_AUDIO", "plughw:CARD=Device,DEV=0")
    monkeypatch.setenv("ROBOT_AUDIO_PLAYER", str(player))
    app = server.create_app()
    took, busy = [], []
    with TestClient(app) as client:
        t0 = time.monotonic()
        r = client.post("/sound", json={"sound": "test_tone"})
        took.append(time.monotonic() - t0)
        # 3.252.J added the sound's `id` (what GET /sound names while it plays).
        assert r.status_code == 200 and r.json() == {"ok": True, "sound": "test_tone", "id": 1}
        for _ in range(10):
            t0 = time.monotonic()
            r = client.post("/sound", json={"sound": "test_tone"})
            busy.append(time.monotonic() - t0)
            assert r.json() == {"ok": False, "reason": "busy", "playing": "test_tone"}
        audio = client.get("/health").json()["audio"]
        assert audio["enabled"] and audio["playing"] == "test_tone"
        assert audio["played"] == 1 and audio["busy"] == 10
        assert _wait(lambda: log.exists() and log.read_text().endswith("\n"))
        args = log.read_text().split()
        assert args[:3] == ["-q", "-D", "plughw:CARD=Device,DEV=0"]
        assert args[3].endswith("robot/sounds/test_tone.wav") and os.path.exists(args[3])
        assert client.post("/sound", json={"sound": "/etc/passwd"}).status_code == 422
        assert client.post("/sound", json={"sound": "test_tone", "x": 1}).status_code == 422
    # The shutdown ended the sound still playing.
    assert app.state.audio.status()["playing"] is None
    return took, busy


def test_ds1_a_sound_returns_at_once_and_a_second_reads_busy(monkeypatch, tmp_path):
    _play_then_ask_ten_times(monkeypatch, tmp_path)


@pytest.mark.timing
def test_ds1_sound_answers_within_50_ms(monkeypatch, tmp_path):
    """DS1's wall-clock bar, run alone (3.437): the parallel tier read
    64.2 ms beside other tests."""
    took, busy = _play_then_ask_ten_times(monkeypatch, tmp_path)
    print(f"DS1: /sound answered in {took[0] * 1000:.1f} ms while playing; "
          f"busy answers max {max(busy) * 1000:.1f} ms")
    assert took[0] < 0.050 and max(busy) < 0.050


def test_ds1_the_next_sound_plays_once_the_last_one_ends(tmp_path):
    player, _ = _fake_player(tmp_path, 0.1)
    a = audio_mod.Audio("default", str(player))
    try:
        assert a.play("test_tone")["ok"]
        assert a.play("test_tone")["reason"] == "busy"
        assert _wait(lambda: a.status()["playing"] is None, timeout=2.0)
        assert a.play("test_tone")["ok"]
        assert a.status()["last_exit"] == 0
    finally:
        a.close()
    assert a.play("test_tone")["reason"] == "no_audio"


def _healthy(client, monkeypatch, fresh_s=5.0):
    """control.health's own verdict on this server's /health, judged whole.
    3.434.D: taken on a body whose watchdog had polled within one interval,
    waited for up to `fresh_s`: on a loaded machine the server's watchdog
    loop wakes late, and the verdict then names only its age (3.434.D's
    log). The verdict is not narrowed: any other problem still fails, and
    the problems are printed when it does."""
    import control.health as health
    body = client.get("/health").json()
    deadline = time.monotonic() + fresh_s
    while time.monotonic() < deadline:
        age, interval = body.get("seconds_since_watchdog_poll"), body.get("watchdog_poll_interval_s")
        if age is None or not interval or age <= interval:
            break
        time.sleep(0.02)
        body = client.get("/health").json()
    monkeypatch.setattr(health, "_get", lambda url, path, secret, timeout: body)
    report = health.check_robot("http://robot")
    assert "lights" in report["description"] and "audio" in report["description"]
    if report["status"] != health.OK:
        print(f"_healthy: {report['status']}: {report['problems']}")
    return report["status"] == health.OK


@pytest.mark.parametrize("env", [{}, {"ROBOT_AUDIO": "default",
                                      "ROBOT_AUDIO_PLAYER": "/nonexistent/aplay"}])
def test_ds1_no_device_or_no_player_is_no_audio_and_the_server_is_healthy(monkeypatch, env):
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    with TestClient(server.create_app()) as client:
        r = client.post("/sound", json={"sound": "test_tone"})
        assert r.status_code == 200
        assert r.json()["ok"] is False and r.json()["reason"] == "no_audio"
        health = client.get("/health")
        assert health.status_code == 200 and health.json()["status"] == "ok"
        assert health.json()["audio"]["enabled"] is False
        assert _healthy(client, monkeypatch) is True


def test_a_hung_player_is_killed_and_the_next_sound_plays(monkeypatch, tmp_path):
    """Thermos 5: a player wedged on its device answered every later
    sound `busy` until a restart."""
    player, _ = _fake_player(tmp_path, 60.0)
    monkeypatch.setattr(audio_mod, "PLAY_MAX_S", 0.2)
    a = audio_mod.Audio("default", str(player))
    try:
        assert a.play("test_tone")["ok"]
        assert a.play("test_tone")["reason"] == "busy"
        time.sleep(0.3)
        assert a.play("test_tone")["ok"]
        st = a.status()
        assert st["failed"] == 1 and "hung" in st["last_error"], st
    finally:
        a.close()


def _ask_a_stuck_player_twice(monkeypatch):
    """Two status calls on a player that outlives its kill: the timeouts of
    the waits the first made, then of the waits the second made."""
    import subprocess
    monkeypatch.setattr(audio_mod, "PLAY_MAX_S", 0.0)
    a = audio_mod.Audio("default", "/bin/true")
    a.player, a.off_reason = "/bin/true", None

    waits = []

    class Stuck:
        def poll(self):
            return None

        def kill(self):
            pass

        def terminate(self):
            pass

        def wait(self, timeout=None):
            waits.append(timeout)
            raise subprocess.TimeoutExpired("aplay", timeout)
    a._proc, a._playing, a._started_at = Stuck(), "test_tone", time.monotonic() - 1
    st = a.status()
    first = list(waits)
    st2 = a.status()
    second = waits[len(first):]
    assert st["playing"] is None and st["failed"] == 1 and "hung" in st["last_error"]
    assert st2["failed"] == 1
    a.close()
    return first, second


def test_a_player_that_outlives_its_kill_is_given_up_on(monkeypatch):
    """Review: a player in an uninterruptible wait ignores SIGKILL; it
    must not keep every later sound busy nor every status call waiting."""
    _ask_a_stuck_player_twice(monkeypatch)


def test_a_status_call_does_not_wait_again_on_a_given_up_player(monkeypatch):
    """3.434.E: on the count of waits, not a clock. The fake's wait returns at
    once, so the 1.2 s bar this had could not fail."""
    first, second = _ask_a_stuck_player_twice(monkeypatch)
    assert first == [audio_mod.CLOSE_WAIT_S]
    assert second == [], "a status call waited again"


@pytest.mark.parametrize("device", ["plughw:CARD=Gone,DEV=0", "hw:3,0", "default",
                                    "sysdefault:1", "dmix:CARD=Gone", "hdmi:1",
                                    "default:1", "plug:hw:1", "sysdefault",
                                    "plughw:DEV=0,CARD=Gone"])
def test_a_named_device_that_is_absent_is_no_audio(monkeypatch, tmp_path, device):
    """Review (second opinion): ROBOT_AUDIO naming an absent card answered
    ok and only /health's `failed` showed it. Now it is no_audio, and the
    player is never started. `default` needs some card: here, none."""
    if device in ("default", "sysdefault"):      # need some card: here, none
        empty = tmp_path / "none"
        empty.mkdir()
        monkeypatch.setattr(audio_mod, "ASOUND_DIR", empty)
    started = []
    monkeypatch.setattr(audio_mod.subprocess, "Popen",
                        lambda *a, **k: started.append(a) or pytest.fail("started"))
    a = audio_mod.Audio(device, "/bin/true")
    out = a.play("test_tone")
    assert out["ok"] is False and out["reason"] == "no_audio", out
    assert "no sound card" in out["detail"]
    assert a.status()["device_absent"] == out["detail"]
    assert started == []


def test_an_absent_device_through_the_server_is_no_audio_and_healthy(monkeypatch):
    monkeypatch.setenv("ROBOT_AUDIO", "plughw:CARD=Gone,DEV=0")
    monkeypatch.setenv("ROBOT_AUDIO_PLAYER", "/bin/true")
    with TestClient(server.create_app()) as client:
        r = client.post("/sound", json={"sound": "test_tone"})
        assert r.status_code == 200
        assert r.json()["ok"] is False and r.json()["reason"] == "no_audio"
        assert client.get("/health").json()["audio"]["device_absent"]
        assert _healthy(client, monkeypatch) is True


@pytest.mark.parametrize("device", ["plughw:CARD=Device,DEV=0", "hw:0,0", "default",
                                    "plughw:DEV=0,CARD=Device", "hw:DEV=0,CARD=0"])
def test_a_present_device_plays(tmp_path, device):
    a = audio_mod.Audio(device, str(_fake_player(tmp_path, seconds=0.05)[0]))
    try:
        assert a.play("test_tone")["ok"] is True
    finally:
        a.close()


@pytest.mark.parametrize("device", ["pulse", "bluealsa", "null"])
def test_a_device_with_no_kernel_card_is_left_to_the_player(monkeypatch, tmp_path, device):
    """Thermos: `pulse` and the like need no card under /proc/asound, so
    the player is started even on a host with none."""
    empty = tmp_path / "none"
    empty.mkdir()
    monkeypatch.setattr(audio_mod, "ASOUND_DIR", empty)
    a = audio_mod.Audio(device, str(_fake_player(tmp_path, seconds=0.05)[0]))
    try:
        assert a.play("test_tone")["ok"] is True
    finally:
        a.close()


def test_a_player_that_cannot_start_is_no_audio(tmp_path):
    bad = tmp_path / "not-executable"
    bad.write_text("")
    a = audio_mod.Audio("default", str(bad))
    a.player = str(bad)          # found, as if on PATH, but it cannot run
    a.off_reason = None
    out = a.play("test_tone")
    assert out["ok"] is False and out["reason"] == "no_audio"
    assert a.status()["failed"] == 1


# ---------- DS2: the wheel loop with a sound playing ----------


def _hold_wheels(client, seconds, sound=False):
    end = time.monotonic() + seconds
    next_sound = 0.0
    while time.monotonic() < end:
        r = client.post("/wheels", json={"left_rad_s": 0.5, "right_rad_s": 0.5},
                        headers={"x-driver": "brain"}).json()
        assert r["executed"] is True, r
        if sound and time.monotonic() >= next_sound:
            client.post("/sound", json={"sound": "test_tone"})
            next_sound = time.monotonic() + 0.1
        time.sleep(0.05)
    client.post("/stop", headers={"x-driver": "brain"})    # no person's latch
    return dict(client.get("/health").json()["wheel_loop"])


@pytest.mark.timing
def test_ds2_the_wheel_loop_keeps_time_with_a_sound_playing(monkeypatch, tmp_path):
    player, _ = _fake_player(tmp_path, 0.5)
    monkeypatch.setenv("ROBOT_AUDIO", "default")
    monkeypatch.setenv("ROBOT_AUDIO_PLAYER", str(player))
    with TestClient(server.create_app()) as client:
        silent = _hold_wheels(client, 3.0)
        both = _hold_wheels(client, 3.0, sound=True)
        audio = client.get("/health").json()["audio"]
    sounding = {k: both[k] - silent[k] for k in ("moving_ticks", "late_ticks")}
    print(f"DS2: silent {silent}; with sound {sounding}, max_dt {both['max_dt_s']} s; "
          f"played {audio['played']}, busy {audio['busy']}")
    assert audio["played"] >= 3, audio
    assert silent["moving_ticks"] > 40 and sounding["moving_ticks"] > 40
    assert silent["late_ticks"] == 0, "the silent run already had a late tick: the load"
    assert sounding["late_ticks"] == 0, sounding
