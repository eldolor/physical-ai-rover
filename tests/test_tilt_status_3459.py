# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_tilt_status_3459.py

3.459: the twin said "The robot can't feel which way it's tipped right now"
while the IMU reported, because a camera step holds `motion_lock` and nothing
reads the tilt guard meanwhile. `status()` now asks the body before it says
so. The veto's own `unusable()` is as it was.

The bars of `docs/plans/ros-alignment/3.459-tilt-alert-camera-step.md`, as
far as a test can hold them: 1 to 4 on a fake clock, 5 and 6 on the count's
recordings of a live server, 8, 9 and 10 (b) to (d). The live ones are
`evaluations/tilt-alert-camera-step-3459/count.py` and `page.py`.
"""
import functools
import importlib.util
import inspect
import random
import sys
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from robot import tilt_guard as tg
from robot.hardware_robot import FEEDBACK_STALE_S
from robot.tilt_guard import BACKING, HOLDING, TRIP_DROP_M, UNUSABLE_AFTER_S, WATCHING, TiltGuard
from tests import tilt_guard_reference as reference
from tests.test_tilt_guard import Body, _dip_deg

ROOT = Path(__file__).resolve().parents[1]
NO_IMU = "no_imu"                            # what `status()` calls it
TICK_S = 0.05                                # the wheel loop
FRAME_S = 0.01


def _replay():
    path = ROOT / "evaluations/tilt-alert-camera-step-3459/replay.py"
    spec = importlib.util.spec_from_file_location("replay_3459", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


replay = _replay()


class Imu(Body):
    """Its attitude goes stale as `HardwareRobot`'s does; `off` is (from, until), when no frame comes."""

    def __init__(self, off=(9e9, 9e9)):
        super().__init__()
        self.off, self.asked = off, 0

    def last(self):
        """When its last good frame came."""
        a, b = self.off
        at = (self.t + 1e-9) // FRAME_S * FRAME_S
        return (a - 1e-9) // FRAME_S * FRAME_S if a <= at < b else at

    def get_attitude(self):
        self.asked += 1
        return dict(self.att) if self.t - self.last() <= FEEDBACK_STALE_S else {"usable": False}


def run(step, off=(9e9, 9e9), until=4.0, mod=tg):
    """The wheel loop on a fake clock: it reads the guard each 50 ms, but not in the camera step. `status()` each 5 ms.
    Returns (body, guard, [(t, status() says unusable, the body could answer)])."""
    b = Imu(off)
    g, seen, tick = mod.TiltGuard(b, clock=b.clock), [], 0.0
    for i in range(int(until / 0.005)):
        b.t = i * 0.005
        if b.t >= tick and not step[0] <= b.t < step[1]:
            g.observe()
            tick = b.t + TICK_S
        told = g.status()["unusable"]
        seen.append((b.t, told, b.get_attitude()["usable"]))
    return b, g, seen


def alerts(seen):
    """The times at which the alert came, and those at which it went."""
    up = [t for (_, was, _), (t, is_, _) in zip(seen, seen[1:]) if is_ and not was]
    return up, [t for (_, was, _), (t, is_, _) in zip(seen, seen[1:]) if was and not is_]


# ---------------- bars 1 to 4, on a fake clock ----------------

@pytest.mark.parametrize("length", [0.36, 0.67, 1.0, 1.33, 1.51, 2.9])
def test_no_alert_while_the_camera_moves(length):
    _, _, seen = run((1.0, 1.0 + length))
    assert not [t for t, told, _ in seen if told]
    _, _, before = run((1.0, 1.0 + length), mod=reference)       # the fault: the whole step but its first 0.3 s
    wrong = [t for t, told, usable in before if told and usable]
    assert wrong[0] == pytest.approx(1.0 - TICK_S / 2 + UNUSABLE_AFTER_S, abs=TICK_S) and wrong[-1] == pytest.approx(1.0 + length, abs=0.01)


STOPS = [0.9, 0.98, 1.1, 1.4, 1.9, 2.28, 2.33, 2.38, 3.0]        # around a step from 1.0 to 2.33 s


@pytest.mark.parametrize("stop", STOPS)
def test_an_imu_that_really_stops_is_told_in_time_once_and_it_stays(stop):
    """M205: no later than before 3.459, or 0.30 s after the last good frame. One alert, none before the stop, gone when it is back."""
    step, off = (1.0, 2.33), (stop, 4.5)
    b, _, seen = run(step, off, until=5.5)
    last = (stop - 1e-9) // FRAME_S * FRAME_S
    up, down = alerts(seen)
    assert len(up) == 1 and up[0] > last and len(down) == 1 and 4.5 <= down[0] <= 4.5 + TICK_S + 0.005
    _, _, before = run(step, off, until=5.5, mod=reference)
    was = [t for t in alerts(before)[0] if t < 4.5][-1]
    assert up[0] <= max(was, last + 0.30) + 0.006


@pytest.mark.parametrize("gap", [0.35, 0.4, 0.45, 0.6, 1.0])
@pytest.mark.parametrize("back", [0.0, 0.03, 0.2])
def test_the_alert_is_up_whenever_the_veto_refuses_for_a_quiet_imu(gap, back):
    """A vet reads the IMU and then asks `unusable()`. When that says quiet, `status()` in the same moment says so too."""
    step, moments = (1.0, 2.33), 0
    b = Imu((2.33 + back - gap, 2.33 + back))
    g, tick = TiltGuard(b, clock=b.clock), 0.0
    for i in range(int(3.5 / 0.005)):
        b.t = i * 0.005
        if b.t >= tick and not step[0] <= b.t < step[1]:
            tick = b.t + TICK_S
            g.update(1)
            out = g.limit(0.1, 0.0)
            if (out[2] or "").startswith("tilt_unusable"):
                moments += 1
                assert g.status()["unusable"], b.t
    assert moments or not back or gap - back < FEEDBACK_STALE_S      # else it reads again before its clock runs out


# ---------------- bars 5 and 6: the veto, on a live server's calls ----------------

@functools.lru_cache
def _recording(path):
    return replay.load(path)


def test_the_recordings_hold_what_the_bar_names():
    assert len(replay.RECORDINGS) == 5
    total = {"trips": 0, "resume": 0, "backed away": 0, "clears": 0, "would_trips": 0, "tilt_unusable": 0}
    gated = 0
    for path in replay.RECORDINGS:
        rec = _recording(path)
        assert rec["calls"][-1]["t"] - rec["calls"][0]["t"] >= 60
        gated += "gate" in rec["calls"][0]
        saw = replay.play(rec, random.Random(0))
        for k in total:
            total[k] += saw[k]
    assert gated == 1 and total["trips"] >= 10 and total["backed away"] >= 10 and total["tilt_unusable"] >= 10, total
    assert total["resume"] and total["clears"] and total["would_trips"], total


@pytest.mark.parametrize("path", replay.RECORDINGS, ids=lambda p: p.name[:4])
def test_the_veto_is_the_same_on_a_live_servers_calls(path):
    """Every answer, every field of the guard and every field of `status()` but `unusable`, with `status()` put in at random."""
    rec, rng, taken = _recording(path), random.Random(3459), 0
    for _ in range(3):
        taken += replay.play(rec, rng)["taken away"]
    assert taken                                                 # and there `status()` did ask the body
    for plant in ("writes", "keeps", "observes", "dead"):        # "dead": 3.461's own field and key are None in these
        with pytest.raises(AssertionError):
            for _ in range(5):
                replay.play(rec, rng, replay.PLANTS[plant])


def test_the_veto_is_the_same_while_another_thread_asks_status():
    rec = _recording(replay.RECORDINGS[0])
    alone = replay.answers(rec)[:2]
    was = sys.getswitchinterval()
    sys.setswitchinterval(1e-5)
    try:
        for _ in range(3):
            out, held, _, asked = replay.answers(rec, beside=True)
            assert (out, held) == alone and asked > 30           # inside the camera steps, where `status()` asks the body
        with pytest.raises(AssertionError):
            assert replay.answers(rec, replay.PLANTS["keeps"], beside=True)[:2] == alone
    finally:
        sys.setswitchinterval(was)


def _states():
    """(name, a guard and its body) in each state; the quiet ones by the guard's clock alone, and with the body quiet too."""
    def tripped():
        b, g = Imu(), None
        g = TiltGuard(b, clock=b.clock)
        g.observe()
        b.att["pitch_deg"] = _dip_deg(TRIP_DROP_M * 1.5)
        g.update(1)
        b.att["pitch_deg"] = 0.0
        return b, g

    def held():
        b, g = tripped()
        g.stop_backoff("planted")
        return b, g

    def watching(**k):
        b = Imu()
        g = TiltGuard(b, clock=b.clock, **k)
        g.observe()
        return b, g
    return {NO_IMU: lambda: (lambda b: (b, TiltGuard(b, clock=b.clock)))(Imu()), WATCHING: watching, BACKING: tripped, HOLDING: held,
            "recording": lambda: watching(record=True)}


@pytest.mark.parametrize("quiet", ["reads", "the guard is not asked", "the body is quiet", "the body raises"])
@pytest.mark.parametrize("state", list(_states()))
def test_status_writes_nothing(state, quiet, monkeypatch):
    b, g = _states()[state]()
    assert g.status()["state"] == (WATCHING if state == "recording" else state)
    if quiet != "reads":
        b.t += 2.0
    if quiet == "the body is quiet":
        b.off = (0.1, 9e9)
    if quiet == "the body raises":
        b.get_attitude = lambda: 1 / 0
    held = replay.fields(g)

    def never(self, name, value):
        raise AssertionError(f"status() set {name}")
    monkeypatch.setattr(TiltGuard, "__setattr__", never, raising=False)
    told = g.status()
    monkeypatch.undo()
    assert replay.fields(g) == held                              # nor into a dict or a deque of it
    assert told["unusable"] is (state != NO_IMU and quiet in ("the body is quiet", "the body raises"))


# ---------------- bars 8 and 9: a body that fails, and one with no IMU ----------------

def _raises():
    raise RuntimeError("planted")


FAILS = {"raises": _raises, "None": lambda: None, "no `usable`": lambda: {"pitch_deg": 0.0}, "unusable": lambda: {"usable": False},
         "a word for yes": lambda: {"usable": "stale"}}


@pytest.fixture
def server_app(monkeypatch):
    from robot import server
    monkeypatch.delenv("APP_SHARED_SECRET", raising=False)
    monkeypatch.setenv("SIM_MAP", "scaled_house")
    return server.create_app()


@pytest.mark.parametrize("how", list(FAILS))
def test_a_body_that_cannot_say_leaves_the_guards_word(how, server_app):
    guard = server_app.state.tilt_guard
    guard.observe()
    c = TestClient(server_app)                                   # no wheel loop: nothing else reads the guard
    assert c.get("/health").json()["tilt"]["unusable"] is False
    guard._last_usable_at -= 1.0                                 # a camera step of 1 s
    assert guard.unusable() and c.get("/health").json()["tilt"]["unusable"] is False
    guard.robot = type("Fails", (), {"get_attitude": staticmethod(FAILS[how])})()
    r = c.get("/health")
    assert r.status_code == 200 and r.json()["tilt"]["unusable"] is True


def test_no_imu_is_as_it_was_and_the_body_is_not_asked():
    b = Imu((-1.0, 9e9))
    g = TiltGuard(b, clock=b.clock)
    for i in range(20):
        b.t = i * TICK_S
        g.observe()
    b.asked = 0
    for i in range(1000):
        b.t += 0.01
        told = g.status()
        assert told["state"] == NO_IMU and told["unusable"] is False
    assert b.asked == 0


# ---------------- bar 10: the locks and the event loop ----------------

def test_a_working_imu_costs_status_nothing():
    b = Imu()
    g = TiltGuard(b, clock=b.clock)
    asked = 0
    for i in range(1000):
        b.t = i * 0.01
        if i % 5 == 0:
            g.observe()
        n = b.asked
        assert g.status()["unusable"] is False
        asked += b.asked - n
    assert asked == 0


@pytest.mark.timing
def test_a_body_slow_to_answer_status_holds_back_no_vet():
    """`get_attitude()` takes 1 s, but only when `status()` is what called it."""
    b = Imu()
    g = TiltGuard(b, clock=b.clock)
    g.observe()
    b.t = 1.0
    real, mine, asked = b.get_attitude, threading.local(), threading.Event()

    def slow():
        if getattr(mine, "status", False):
            asked.set()
            time.sleep(1.0)
        return real()
    b.get_attitude = slow

    def status():
        mine.status = True
        g.status()
    t = threading.Thread(target=status)
    t.start()
    assert asked.wait(5)
    took = []
    for _ in range(20):
        t0 = time.monotonic()
        g.update(1)
        g.limit(0.1, 0.0)
        g.unusable()
        took.append(time.monotonic() - t0)
    assert t.is_alive(), "the slow read was over before the vets"
    t.join()
    assert max(took) < 0.05, took


def test_no_status_on_the_event_loop(server_app, monkeypatch):
    """The two routes that tell it are plain functions, which the server runs on a worker thread."""
    routes = {r.path: r.endpoint for r in server_app.routes if hasattr(r, "endpoint") and r.path in ("/health", "/safety/tilt/clear")}
    assert len(routes) == 2 and not any(inspect.iscoroutinefunction(inspect.unwrap(f)) for f in routes.values())
    guard, seen, loop = server_app.state.tilt_guard, [], []
    real = guard.status
    guard.status = lambda: (seen.append(threading.get_ident()), real())[1]

    async def outer(scope, receive, send):
        loop.append(threading.get_ident())
        await server_app(scope, receive, send)
    c = TestClient(outer)
    assert c.get("/health").status_code == 200
    assert c.post("/safety/tilt/clear", headers={"x-driver": "twin-dpad"}).status_code == 200
    assert len(seen) == 2 and not set(seen) & set(loop)
