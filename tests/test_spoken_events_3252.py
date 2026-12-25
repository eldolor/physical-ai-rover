# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_spoken_events_3252.py

PLAN-ros-alignment.md 3.252.J (amendment 5): spoken words on four mission
events, behind ROBOT_SPEECH (off by default). Bars J1-J4 and how they are
read are in docs/plans/ros-alignment/3.252-near-field-phantoms.md.

No test needs espeak-ng or a sound device. In process, the body carries a
fake speaker (`Speaker`) whose line lasts a set time. Through the robot
server, the engine and the player are shell scripts: the engine logs the
words it was given on its stdin, the player logs when each sound starts and
ends, and sleeps.
"""

import contextlib
import re
import stat
import threading
import time

import pytest
from fastapi.testclient import TestClient

import robot.server as server
from robot import audio as audio_mod
from control import mission_runner as mr
from control.mission_runner import (ARRIVED_UNCONFIRMED, BLOCKED, CANCELLED, EXHAUSTED,
                                    FAILED, FOUND, OUT_OF_BUDGET, MissionRunner)
from control.remote_robot import RemoteRobot
from control.remote_world import RemoteWorld
from robot.interface import BatteryReserve
from tests.conftest import (ASGI_BASE_URL, asgi_client, free_port, fresh_mock_robot,
                            mock_world_for)

TARGET = "red backpack"
WHEELS = ("drive_forward", "reverse", "turn_left", "turn_right", "set_wheel_velocity")
SPEECH_ENV = ("APP_SHARED_SECRET", "ROBOT_DRIVE", "ROBOT_AUDIO", "ROBOT_AUDIO_PLAYER",
              "ROBOT_CHIRPS", "ROBOT_CHIRP_GAP_S", "ROBOT_SPEECH", "ROBOT_SPEECH_ENGINE")


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    cards = tmp_path / "asound"
    (cards / "card0").mkdir(parents=True)
    monkeypatch.setattr(audio_mod, "ASOUND_DIR", cards)
    for k in SPEECH_ENV:
        monkeypatch.delenv(k, raising=False)


def _wait(cond, timeout=2.0, step=0.005):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cond():
            return True
        time.sleep(step)
    return cond()


# ---------- the fakes ----------


class Speaker:
    """A fake speaker on an in-process body, answering as the robot server
    does. `line_s` is how long each line plays; `answer` replaces the
    answer (`no_audio`, `busy`); `hang` keeps every line playing for good."""

    def __init__(self, line_s=1.0, answer=None, hang=False, raises=False):
        self.line_s, self.answer, self.hang, self.raises = line_s, answer, hang, raises
        self.calls = []                 # (monotonic, event, target)
        self.polls = 0
        self._seq = 0
        self._until = {}

    def say(self, event, target=None):
        t = time.monotonic()
        self.calls.append((t, event, target))
        if self.raises:
            raise RuntimeError("speaker fell over")
        if self.answer is not None:
            return dict(self.answer)
        self._seq += 1
        self._until[self._seq] = float("inf") if self.hang else t + self.line_s
        return {"ok": True, "say": event, "id": self._seq}

    def sound_playing(self, sound_id):
        self.polls += 1
        return time.monotonic() < self._until.get(sound_id, 0.0)

    def events(self):
        return [e for _, e, _ in self.calls]


def _speaking_body(speaker):
    """A fresh simulated body with `speaker`, recording when the first wheel
    command reached it."""
    robot = fresh_mock_robot()
    robot.say = speaker.say
    robot.sound_playing = speaker.sound_playing
    robot.first_wheel = None
    for name in WHEELS:
        inner = getattr(robot, name)

        def wrapped(*a, _inner=inner, _name=name, **kw):
            moving = _name != "set_wheel_velocity" or any(v for v in a[:2])
            if moving and robot.first_wheel is None:
                robot.first_wheel = time.monotonic()
            return _inner(*a, **kw)
        setattr(robot, name, wrapped)
    return robot


def _runner(speaker, **kw):
    robot = _speaking_body(speaker)
    kw.setdefault("target_object", TARGET)
    kw.setdefault("max_steps", 150)
    return MissionRunner(robot, world=mock_world_for(robot), **kw), robot


def _drive(runner, max_ticks=500):
    for _ in range(max_ticks):
        if not runner.tick():
            break
    _join_say(runner)
    return runner.status()


def _join_say(runner):
    if runner._say_thread is not None:
        runner._say_thread.join(timeout=10)


def _moved(runner, robot, max_ticks=50):
    """Tick until the first wheel command has gone out (the start line said)."""
    for _ in range(max_ticks):
        runner.tick()
        if robot.first_wheel is not None:
            return
    pytest.fail("the mission never moved")


def _fake_engine(tmp_path, fail=False):
    """An engine that logs the words it got on stdin and writes a few bytes
    of "speech" to stdout (or exits 1 at once with `fail`)."""
    log = tmp_path / "engine.log"
    script = tmp_path / "fake-espeak"
    body = ("#!/bin/sh\n"
            f"echo \"args $*\" >> {log}\n"
            f"echo \"words $(cat)\" >> {log}\n"
            "printf 'RIFFspeech'\n")
    if fail:
        body = "#!/bin/sh\nexit 1\n"
    script.write_text(body)
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return script, log


def _fake_player(tmp_path, seconds):
    """A player that logs when each sound starts and ends (a file name, or
    `speech` for a line on its stdin), and sleeps; a SIGTERM logs its end
    too, so a chirp cut short shows where it ended."""
    log = tmp_path / "player.log"
    script = tmp_path / "fake-aplay"
    script.write_text("#!/bin/sh\n"
                      "what=$(basename \"${4:-speech}\")\n"
                      f"trap 'echo \"end $(date +%s.%N) $what\" >> {log}; exit 0' TERM\n"
                      f"echo \"start $(date +%s.%N) $what\" >> {log}\n"
                      f"sleep {seconds} &\n"
                      "wait $!\n"
                      f"echo \"end $(date +%s.%N) $what\" >> {log}\n")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return script, log


def _sounds(log):
    """[(start, end or None, name)] from the fake player's log, in order."""
    out, open_ = [], []
    if not log.exists():
        return out
    for line in log.read_text().splitlines():
        kind, at, name = line.split(" ", 2)
        if kind == "start":
            open_.append(len(out))
            out.append([float(at), None, name])
        else:
            for i in open_:
                if out[i][2] == name:
                    out[i][1] = float(at)
                    open_.remove(i)
                    break
    return [tuple(s) for s in out]


def _speech_on(monkeypatch, tmp_path, line_s=1.0, device="default"):
    engine, engine_log = _fake_engine(tmp_path)
    player, player_log = _fake_player(tmp_path, line_s)
    monkeypatch.setenv("ROBOT_AUDIO", device)
    monkeypatch.setenv("ROBOT_AUDIO_PLAYER", str(player))
    monkeypatch.setenv("ROBOT_SPEECH", "on")
    monkeypatch.setenv("ROBOT_SPEECH_ENGINE", str(engine))
    return engine_log, player_log


def _words(engine_log):
    if not engine_log.exists():
        return []
    return [line[len("words "):] for line in engine_log.read_text().splitlines()
            if line.startswith("words ")]


# ---------- the table, the target's words, the switch ----------


def test_the_four_lines_are_the_amendments():
    assert audio_mod.LINES == {
        "start": "Starting. Please stand clear.",
        "found": "Found the {target}.",
        "stuck": "I am stuck. Please help.",
        "low_battery": "Battery low. Mission stopped.",
    }
    assert audio_mod.line_for("found", TARGET) == "Found the red backpack."
    assert mr.SAY_START == "start" and mr.SAY_FOUND == "found"
    assert mr.SAY_STUCK == "stuck" and mr.SAY_LOW_BATTERY == "low_battery"


def test_the_targets_words_are_cut_to_40_and_cleaned():
    long = "the very long name of a thing nobody would ever type out"
    assert audio_mod.clean_target(long) == long[:40].strip()
    assert len(audio_mod.clean_target("x" * 200)) == 40
    assert audio_mod.clean_target("  my\tred \n keys [[h@l]] ") == "my red keys h@l"
    assert audio_mod.clean_target("[[]]") is None and audio_mod.clean_target(None) is None
    assert audio_mod.line_for("found", "") == "Found it."
    assert audio_mod.line_for("stuck", "ignored") == "I am stuck. Please help."


def test_speech_is_off_by_default_and_a_value_it_cannot_read_refuses_the_start(monkeypatch):
    assert audio_mod.speech_settings({}) == {"enabled": False, "engine": "espeak-ng",
                                             "reason": "ROBOT_SPEECH unset"}
    assert audio_mod.speech_settings({"ROBOT_SPEECH": "on"})["enabled"] is True
    with pytest.raises(ValueError):
        audio_mod.speech_settings({"ROBOT_SPEECH": "maybe"})
    monkeypatch.setenv("ROBOT_SPEECH", "maybe")
    with pytest.raises(ValueError):
        server.create_app()


def test_off_health_says_so_and_a_say_answers_no_audio(monkeypatch, tmp_path):
    """Speakers on, speech unset: `/health` says why, and a say is `no_audio`."""
    player, log = _fake_player(tmp_path, 0.2)
    monkeypatch.setenv("ROBOT_AUDIO", "default")
    monkeypatch.setenv("ROBOT_AUDIO_PLAYER", str(player))
    with TestClient(server.create_app()) as client:
        h = client.get("/health").json()
        r = client.post("/sound", json={"say": "start"}).json()
        assert _healthy(client, monkeypatch)
    assert h["audio"]["speech"]["enabled"] is False
    assert h["audio"]["speech"]["reason"] == "ROBOT_SPEECH unset"
    assert r == {"ok": False, "reason": "no_audio", "detail": "ROBOT_SPEECH unset"}
    assert not log.exists()


def _healthy(client, monkeypatch):
    """control/health.py's verdict on this robot server: speech is
    description (inside `audio`), never verdict (M5)."""
    import control.health as health
    monkeypatch.setattr(health, "_get", lambda url, path, secret, timeout:
                        client.get(path).json())
    report = health.check_robot("http://robot")
    assert report["description"]["audio"]["speech"] == client.get("/health").json()["audio"]["speech"]
    # Speech is never a verdict input. The whole verdict is not asserted:
    # its watchdog poll age can slip under the parallel suite's load right
    # after start (ready, 2026-12-25), which says nothing about speech.
    return not any("audio" in p or "speech" in p for p in report["problems"])


def test_on_with_no_engine_says_why(monkeypatch, tmp_path):
    player, _ = _fake_player(tmp_path, 0.2)
    a = audio_mod.Audio("default", str(player),
                        speech={"enabled": True, "engine": "/nonexistent/espeak-ng"})
    assert a.say("start")["reason"] == "no_audio"
    assert a.status()["speech"]["reason"] == "speech engine not found: /nonexistent/espeak-ng"
    b = audio_mod.Audio(None, speech={"enabled": True, "engine": "espeak-ng"})
    assert b.status()["speech"]["reason"] == "no audio: ROBOT_AUDIO unset"


def test_the_route_refuses_what_it_should(monkeypatch, tmp_path):
    _speech_on(monkeypatch, tmp_path, 0.1)
    with TestClient(server.create_app()) as client:
        for body in ({}, {"say": "start", "sound": "test_tone"}, {"say": "hello"},
                     {"sound": "test_tone", "target": "x"}, {"say": "found", "target": 3},
                     {"say": "found", "target": "x" * 201}, {"say": "start", "x": 1}):
            assert client.post("/sound", json=body).status_code == 422, body
        assert client.get("/sound").json()["id"] is None


def test_a_line_goes_to_the_engine_on_stdin_never_in_argv(monkeypatch, tmp_path):
    engine_log, player_log = _speech_on(monkeypatch, tmp_path, 0.2)
    with TestClient(server.create_app()) as client:
        r = client.post("/sound", json={"say": "found", "target": "-rf [[x]] " + "y" * 60}).json()
        assert r["ok"] is True and r["say"] == "found" and isinstance(r["id"], int)
        assert client.get("/sound").json()["id"] == r["id"]
        assert _wait(lambda: client.get("/sound").json()["id"] is None, timeout=3.0)
        st = client.get("/health").json()["audio"]["speech"]
    words = _words(engine_log)
    assert words == ["Found the -rf x " + "y" * 34 + "."], words
    args = [l for l in engine_log.read_text().splitlines() if l.startswith("args ")]
    assert args == ["args --stdout --stdin"]
    assert st["enabled"] and st["spoken"] == 1 and st["last"] == "found"
    assert "rf" not in str(st)          # the target's words are not in /health
    assert [s[2] for s in _sounds(player_log)] == ["speech"]


# ---------- J1: each event once, on its outcome, the rest silent ----------


def test_j1_found_says_start_then_found_with_the_target_once():
    sp = Speaker(line_s=0.05)
    runner, _ = _runner(sp)
    runner.start()
    s = _drive(runner)
    assert s["outcome"] == FOUND
    assert sp.events() == ["start", "found"]
    assert sp.calls[1][2] == TARGET
    assert runner.speech["end"] == {"event": "found", "ok": True, "reason": None, "tries": 1}


@pytest.mark.parametrize("outcome,event", [
    (BLOCKED, "stuck"),
    (ARRIVED_UNCONFIRMED, None),
    (EXHAUSTED, None),
    (FAILED, None),
])
def test_j1_each_end_through_finish(outcome, event):
    """The ends hard to provoke in a short mission, through the real end
    path (`_finish` -> `_end`) after the mission moved."""
    sp = Speaker(line_s=0.05)
    runner, robot = _runner(sp)
    runner.start()
    _moved(runner, robot)
    runner._finish(outcome, "ended by the test")
    _join_say(runner)
    assert runner.status()["outcome"] == outcome
    assert sp.events() == ["start"] + ([event] if event else [])
    if event:
        assert sp.calls[1][2] is None       # only `found` sends the target


def test_j1_cancelled_is_silent():
    sp = Speaker(line_s=0.05)
    runner, robot = _runner(sp)
    runner.start()
    _moved(runner, robot)
    runner.stop()
    _join_say(runner)
    assert runner.status()["outcome"] == CANCELLED
    assert sp.events() == ["start"]


class _Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def _tick_on_clock(runner, clock, step=1.0, max_ticks=200):
    for _ in range(max_ticks):
        clock.t += step
        if not runner.tick():
            break
    _join_say(runner)
    return runner.status()


def test_j1_a_time_limit_out_of_budget_is_silent():
    sp = Speaker(line_s=0.05)
    clock = _Clock()
    runner, _ = _runner(sp, target_object="purple elephant", clock=clock,
                        mission_time_limit_s=8.0, max_steps=None)
    runner.start()
    s = _tick_on_clock(runner, clock)
    assert s["outcome"] == OUT_OF_BUDGET and "time limit" in s["end_reason"], s["end_reason"]
    assert sp.events() == ["start"]


def test_j1_the_step_backstop_is_silent():
    sp = Speaker(line_s=0.05)
    runner, _ = _runner(sp, target_object="purple elephant", max_steps=4)
    runner.start()
    s = _drive(runner)
    assert s["outcome"] == OUT_OF_BUDGET and "backstop" in s["end_reason"], s["end_reason"]
    assert sp.events() == ["start"]


def _low_battery(robot, level=None):
    volts = iter([9.0 - 0.01 * i for i in range(1000)])

    def get_battery():
        out = {"usable": True, "v": next(volts)}
        if level:
            out["level"] = level
        return out
    robot.get_battery = get_battery


def test_j1_the_battery_floor_says_low_battery_once():
    sp = Speaker(line_s=0.05)
    clock = _Clock()
    runner, robot = _runner(sp, target_object="purple elephant", clock=clock,
                            mission_time_limit_s=600.0, battery_floor_v=10.5, max_steps=None)
    runner.start()
    _moved(runner, robot)
    _low_battery(robot)
    s = _tick_on_clock(runner, clock)
    assert s["outcome"] == OUT_OF_BUDGET and "floor" in s["end_reason"], s["end_reason"]
    assert sp.events() == ["start", "low_battery"]


def test_j1_the_ladders_reserve_says_low_battery():
    sp = Speaker(line_s=0.05)
    clock = _Clock()
    runner, robot = _runner(sp, target_object="purple elephant", clock=clock,
                            mission_time_limit_s=600.0, battery_floor_v=9.0, max_steps=None)
    runner.start()
    _moved(runner, robot)
    _low_battery(robot, level="reserve")
    s = _tick_on_clock(runner, clock)
    assert s["outcome"] == OUT_OF_BUDGET and "reserve" in s["end_reason"], s["end_reason"]
    assert sp.events() == ["start", "low_battery"]


def test_j1_the_robot_servers_battery_refusal_says_low_battery():
    sp = Speaker(line_s=0.05)
    runner, robot = _runner(sp)
    runner.start()
    _moved(runner, robot)
    runner._finish_preempted(BatteryReserve("battery_reserve: 10.1 V"))
    _join_say(runner)
    assert runner.status()["outcome"] == OUT_OF_BUDGET
    assert sp.events() == ["start", "low_battery"]


class _NoNav:
    """A navigator that is there (so D3 runs) and never drives."""
    sent_goal = False

    def end(self):
        pass

    def cancel_own(self):
        pass


def _reserve_runner(sp, clock, **kw):
    """A started mission with D3's real home budget (`brain/dock.py`
    `HomeBudget.reserve_reason`) and a dock far from the robot, so the
    return reserve is what ends it."""
    from brain import dock as docking
    runner, robot = _runner(sp, target_object="purple elephant", clock=clock,
                            max_steps=None, **kw)
    runner.start()
    runner._home = docking.HomeBudget({"x_m": 20.0, "y_m": 20.0, "theta": 0.0},
                                      pass_m=lambda: 0.3)
    runner._navigator = _NoNav()        # a trip home is possible
    return runner, robot


def test_j1_a_return_reserve_short_on_battery_says_low_battery():
    """Second opinion (b): the battery side of the return reserve, through
    the real `reserve_reason` wording, so a reworded reason fails here."""
    sp = Speaker(line_s=0.05)
    clock = _Clock()
    runner, robot = _reserve_runner(sp, clock, battery_floor_v=10.5)
    runner._home.observe_battery(12.0, -1000.0)     # a drain of 1.4 V in 1,000 s
    runner._home.observe_battery(10.6, -1.0)
    robot.get_battery = lambda: {"usable": True, "v": 10.55}    # over the floor
    clock.t = 1.0
    assert runner._out_of_budget() is True
    _join_say(runner)
    s = runner.status()
    assert s["outcome"] == OUT_OF_BUDGET, s["end_reason"]
    assert s["end_reason"].startswith("return reserve -- battery:"), s["end_reason"]
    assert sp.events() == ["low_battery"]


def test_j1_a_return_reserve_short_on_time_is_silent():
    sp = Speaker(line_s=0.05)
    clock = _Clock()
    runner, _ = _reserve_runner(sp, clock, mission_time_limit_s=60.0)
    clock.t = 1.0
    assert runner._out_of_budget() is True
    _join_say(runner)
    s = runner.status()
    assert s["outcome"] == OUT_OF_BUDGET, s["end_reason"]
    assert s["end_reason"].startswith("return reserve -- time:"), s["end_reason"]
    assert sp.events() == [] and runner.speech["end"] is None


def test_j1_the_end_mapping_is_exactly_the_amendments():
    """Every outcome the runner can end with, against the table."""
    outcomes = {v for k, v in vars(mr).items()
                if k.isupper() and isinstance(v, str) and v in mr.READ_OUTCOMES} \
        if hasattr(mr, "READ_OUTCOMES") else set()
    outcomes |= {FOUND, BLOCKED, OUT_OF_BUDGET, ARRIVED_UNCONFIRMED, EXHAUSTED,
                 CANCELLED, FAILED, mr.ROOM_REACHED}
    for o in outcomes:
        for battery in (False, True):
            got = MissionRunner._end_event(o, battery)
            want = {FOUND: "found", BLOCKED: "stuck"}.get(o)
            if o == OUT_OF_BUDGET and battery:
                want = "low_battery"
            assert got == want, (o, battery, got)


def test_j1_an_end_line_meeting_busy_is_asked_again(monkeypatch):
    monkeypatch.setattr(mr, "SAY_RETRY_EVERY_S", 0.01)
    sp = Speaker(line_s=0.05)
    runner, robot = _runner(sp)
    runner.start()
    _moved(runner, robot)
    answers = iter([{"ok": False, "reason": "busy"}] * 3)
    real = sp.say

    def say(event, target=None):
        a = next(answers, None)
        if a is not None:
            sp.calls.append((time.monotonic(), event, target))
            return a
        return real(event, target)
    robot.say = say
    runner._finish(BLOCKED, "ended by the test")
    _join_say(runner)
    assert sp.events() == ["start", "stuck", "stuck", "stuck", "stuck"]
    assert runner.speech["end"] == {"event": "stuck", "ok": True, "reason": None, "tries": 4}


# ---------- J2: the start line before the first wheel command ----------


def test_j2_the_first_wheel_command_follows_the_line_within_its_length_plus_half_a_second():
    line_s = 1.0
    sp = Speaker(line_s=line_s)
    runner, robot = _runner(sp)
    runner.start()
    _moved(runner, robot)
    said = sp.calls[0][0]
    gap = robot.first_wheel - said
    print(f"J2: line {line_s:.1f} s; first wheel command {gap:.3f} s after the say; "
          f"waited {runner.speech['start']['waited_s']} s, {sp.polls} polls")
    assert sp.events()[0] == "start"
    assert line_s <= gap <= line_s + 0.5, gap
    assert runner.speech["start"]["ok"] is True


@pytest.mark.parametrize("answer", [{"ok": False, "reason": "no_audio"},
                                    {"ok": False, "reason": "busy", "playing": "test_tone"}])
def test_j2_no_audio_or_busy_waits_for_nothing(answer):
    sp = Speaker(answer=answer)
    runner, robot = _runner(sp)
    runner.start()
    _moved(runner, robot)
    gap = robot.first_wheel - sp.calls[0][0]
    print(f"J2: {answer['reason']}: first wheel command {gap * 1000:.1f} ms after the say")
    assert sp.polls == 0 and runner.speech["start"]["waited_s"] == 0.0
    assert gap < 0.1, gap
    assert sp.events() == ["start"]         # never asked again


def test_j2_a_body_with_no_speaker_moves_as_before():
    """The default body (no `say`): the honest `no_audio`, no wait, and no
    log line about speech."""
    robot = fresh_mock_robot()
    runner = MissionRunner(robot, target_object=TARGET, max_steps=150,
                           world=mock_world_for(robot))
    runner.start()
    s = _drive(runner)
    assert s["outcome"] == FOUND
    assert runner.speech["start"]["reason"] == "no_audio"
    assert runner.speech["start"]["waited_s"] == 0.0 and runner.speech["end"]["ok"] is False
    assert not any("start line" in l for l in runner.status()["log_tail"])


def test_j2_the_line_is_said_once_even_for_a_nav2_goal():
    """The navigator's gate asks it too, and the flag keeps it once."""
    sp = Speaker(line_s=0.05)
    runner, robot = _runner(sp)
    calls = []

    class Nav:
        def set_goal(self, x, y):
            calls.append((x, y))
            return {"accepted": True, "goal_id": "g1"}
    gate = mr._GatedNavigator(Nav(), runner.is_running, before_motion=runner._start_line)
    runner.start()
    gate.set_goal(1.0, 2.0)
    gate.set_goal(1.5, 2.0)
    _moved(runner, robot)
    assert sp.events() == ["start"] and len(calls) == 2


def test_j2_a_stop_during_the_wait_ends_it_and_the_move_is_refused():
    sp = Speaker(hang=True)
    runner, robot = _runner(sp)
    runner.start()
    t = threading.Timer(0.3, runner.stop)
    t.start()
    t0 = time.monotonic()
    for _ in range(20):
        if not runner.tick():
            break
    took = time.monotonic() - t0
    t.join()
    assert runner.status()["outcome"] == CANCELLED
    assert robot.first_wheel is None and took < 1.0, took


# ---------- J3: a failing or hanging speech never stalls the mission ----------


def test_j3_a_line_that_never_ends_holds_the_first_move_4_s_at_most():
    sp = Speaker(hang=True)
    runner, robot = _runner(sp)
    runner.start()
    t0 = time.monotonic()
    _moved(runner, robot)
    gap = robot.first_wheel - sp.calls[0][0]
    print(f"J3: a hung line held the first move {gap:.3f} s")
    assert mr.SAY_START_WAIT_S - 0.05 <= gap <= mr.SAY_START_WAIT_S + 0.3, gap
    assert time.monotonic() - t0 < mr.SAY_START_WAIT_S + 1.0


def test_j3_a_drills_short_tick_deadline_gets_no_wait():
    sp = Speaker(hang=True)
    runner, robot = _runner(sp)
    runner.tick_timeout_s = 3.0
    assert runner._start_wait_s() == 0.0
    runner.tick_timeout_s = 30.0
    assert runner._start_wait_s() == 4.0
    runner.tick_timeout_s = 3.0
    runner.start()
    _moved(runner, robot)
    # review: under a 3 s deadline not even the say's own request is made
    assert sp.calls == [] and runner.speech["start"]["reason"] == "tick_deadline"


def test_j3_a_speaker_that_raises_ends_nothing():
    sp = Speaker(raises=True)
    runner, _ = _runner(sp)
    runner.start()
    s = _drive(runner)
    assert s["outcome"] == FOUND
    assert runner.speech["start"]["reason"] == "error: RuntimeError"
    assert runner.speech["end"]["reason"] == "error: RuntimeError"


def test_j3_remote_say_never_raises_and_never_touches_the_link():
    """A robot server that does not answer: `say` answers `unreachable` in
    its own deadline, and 3.208's link record never hears of it."""
    remote = RemoteRobot(f"http://127.0.0.1:{free_port()}")
    t0 = time.monotonic()
    r = remote.say("start")
    took = time.monotonic() - t0
    assert r["ok"] is False and r["reason"] == "unreachable"
    assert remote.sound_playing(1) is False
    assert remote.link.counts() == (0, 0)
    assert took < 2.0


def test_j3_an_older_server_with_no_say_is_no_audio():
    """A robot server from before 3.252.J refuses `say` (422): no_audio."""
    from fastapi import FastAPI
    app = FastAPI()

    @app.post("/sound")
    def sound(body: dict):
        from fastapi import HTTPException
        raise HTTPException(422, "sound required")
    remote = RemoteRobot(ASGI_BASE_URL, client=asgi_client(app))
    assert remote.say("start") == {"ok": False, "reason": "no_audio", "detail": "HTTP 422"}


def test_j3_an_engine_that_fails_at_once_lets_the_mission_go_on(monkeypatch, tmp_path):
    engine, _ = _fake_engine(tmp_path, fail=True)
    player, _ = _fake_player(tmp_path, 0.05)
    a = audio_mod.Audio("default", str(player),
                        speech={"enabled": True, "engine": str(engine)})
    try:
        r = a.say("start")
        assert r["ok"] is True      # started; the player ends on the engine's EOF
        assert _wait(lambda: a.now_playing()["id"] is None, timeout=2.0)
    finally:
        a.close()


def test_j3_a_hung_player_is_killed_and_the_next_line_speaks(monkeypatch, tmp_path):
    monkeypatch.setattr(audio_mod, "PLAY_MAX_S", 0.3)
    engine, _ = _fake_engine(tmp_path)
    player, _ = _fake_player(tmp_path, 30)
    a = audio_mod.Audio("default", str(player), speech={"enabled": True, "engine": str(engine)})
    try:
        assert a.say("start")["ok"] is True
        assert a.say("stuck")["reason"] == "busy"
        time.sleep(0.4)
        assert a.say("stuck")["ok"] is True
        assert "hung" in a.status()["last_error"]
    finally:
        a.close()
    assert a.now_playing()["id"] is None


# ---------- through both servers over HTTP ----------


def _brain_config(tmp_path):
    cfg = tmp_path / "robot.yaml"
    cfg.write_text("brain:\n  tick_interval_s: 0.0\n")
    return str(cfg)


def _wait_mission(client, timeout=120.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        s = client.get("/mission/status").json()
        if not s["running"]:
            return s
        time.sleep(0.05)
    pytest.fail("the mission never ended")


# 3.434: the brain's threads that may still call the robot server after its
# mission has ended and the brain's own client has exited: the mission
# record's last map snapshot and the walk's frame poller
# (control/stream_recorder.py), the end report's map read, the mission's
# close, the end line, a nav2 goal's end, the intervention's pose read, and
# the no-go keeper's last pass (its join is 2 s). The brain's
# `asyncio.to_thread` workers are not here: its client's exit joins them.
# `test_3434_every_late_thread_name_is_one_the_brain_starts` pins each name
# to its `threading.Thread(name=...)` in control/.
BRAIN_LATE_THREADS = ("mission-recorder", "stream-recorder", "mission-report",
                      "mission-close", "mission-say", "mission-goal-end",
                      "mission-intervention", "mission-debrief", "mission-saw",
                      "nogo-keeper", "nogo-send")
QUIET_S = 30.0


def _late_brain_threads(before):
    """The threads in BRAIN_LATE_THREADS this test started (not in `before`)
    that are still alive."""
    return sorted(t.name for t in threading.enumerate()
                  if t.name in BRAIN_LATE_THREADS and t not in before and t.is_alive())


@contextlib.contextmanager
def _robot_client(app, before, seen=None):
    """3.434: the robot server's TestClient for a test that drives a brain
    over it. A request still running in it when it exits can hang the exit
    for ever: Starlette's TestClient closes the response's memory stream from
    the calling thread once the portal has stopped, anyio's Event is not
    thread-safe, and the send's wakeup is lost on an idle loop (3.434's log;
    a test client's hazard: uvicorn sends on the loop). So on the way out it
    waits, up to QUIET_S, for the brain's late threads to end and for no
    request to be in flight, then exits the client on a thread of its own
    and fails the test if either wait runs out: it never hangs the suite.
    `seen`, a dict, gets the requests still in flight once the wait ended
    (`open_at_exit`) and when it ended (`quiet_at`)."""
    rc = TestClient(app, base_url=ASGI_BASE_URL)
    handle = rc._transport.handle_request
    lock = threading.Lock()
    open_ = [0]

    def counted(request):
        """A request into the robot server, counted until its answer's body
        stream is closed (httpx reads the body, then closes it)."""
        done = [False]

        def end():
            with lock:
                if not done[0]:
                    done[0] = True
                    open_[0] -= 1
        with lock:
            open_[0] += 1
        try:
            response = handle(request)
        except BaseException:
            end()
            raise
        close = response.stream.close

        def closed():
            try:
                close()
            finally:
                end()
        response.stream.close = closed
        return response
    rc._transport.handle_request = counted
    rc.__enter__()
    try:
        yield rc
    finally:
        quiet = _wait(lambda: not _late_brain_threads(before) and open_[0] == 0,
                      timeout=QUIET_S, step=0.02)
        late, in_flight = _late_brain_threads(before), open_[0]
        if seen is not None:
            seen["open_at_exit"] = in_flight
            seen["quiet_at"] = time.monotonic()
        exited, raised = threading.Event(), []

        def leave():
            try:
                rc.__exit__(None, None, None)
            except BaseException as e:  # noqa: BLE001 -- raised again on the test's thread
                raised.append(e)
            finally:
                exited.set()
        threading.Thread(target=leave, daemon=True, name="robot-client-exit").start()
        returned = exited.wait(QUIET_S)
        if raised:
            raise raised[0]
    if not quiet:
        pytest.fail(f"still calling the robot server after {QUIET_S} s: threads {late}, "
                    f"{in_flight} request(s) in flight")
    if not returned:
        pytest.fail(f"the robot server's TestClient never finished its exit ({QUIET_S} s)")


def test_j1_j2_through_both_servers_found_says_start_then_found(monkeypatch, tmp_path):
    from control.brain_server import create_app as brain_app
    before = set(threading.enumerate())
    engine_log, player_log = _speech_on(monkeypatch, tmp_path, line_s=1.0)
    first_wheel = []
    built = server.get_robot

    def get_robot(cfg):
        """The robot server's body, recording its first wheel command."""
        body = built(cfg)
        for name in WHEELS:
            inner = getattr(body, name)

            def wrapped(*a, _inner=inner, _name=name, **kw):
                if not first_wheel and (_name != "set_wheel_velocity" or any(v for v in a[:2])):
                    first_wheel.append(time.time())
                return _inner(*a, **kw)
            setattr(body, name, wrapped)
        return body
    monkeypatch.setattr(server, "get_robot", get_robot)
    robot_app = server.create_app()
    with _robot_client(robot_app, before) as rc:
        remote = RemoteRobot(ASGI_BASE_URL, client=rc)
        with TestClient(brain_app(config_path=_brain_config(tmp_path),
                                  robot_factory=lambda: remote,
                                  world_factory=lambda robot: RemoteWorld(
                                      ASGI_BASE_URL, client=rc))) as brain:
            r = brain.post("/mission/start", json={"target_object": TARGET, "max_steps": 150})
            assert r.status_code == 200, r.text
            s = _wait_mission(brain)
            assert _wait(lambda: len(_words(engine_log)) >= 2, timeout=8.0)
            assert _wait(lambda: all(e is not None for _, e, _ in _sounds(player_log)),
                         timeout=4.0)
            speech = rc.get("/health").json()["audio"]["speech"]
    words = _words(engine_log)
    sounds = _sounds(player_log)
    print(f"J1/J2 over HTTP: {s['outcome']}; words {words}; "
          f"player {[(round(b - a, 2), n) for a, b, n in sounds]}")
    assert s["outcome"] == FOUND
    assert words == ["Starting. Please stand clear.", "Found the red backpack."]
    assert speech["spoken"] == 2 and speech["last"] == "found"
    assert len(sounds) == 2 and sounds[0][1] <= sounds[1][0]
    # J2 over HTTP (second opinion c): the first wheel command after the
    # start line began, within its length (1.0 s) plus 0.5 s.
    gap = first_wheel[0] - sounds[0][0]
    print(f"J2 over HTTP: first wheel command {gap:.3f} s after the start line began")
    assert 1.0 - 0.05 <= gap <= 1.0 + 0.5, gap


# ---------- J3 through the robot server: a hung player ----------


def test_j3_through_both_servers_a_hung_player_holds_the_start_4_s_and_the_end_is_on_time(
        monkeypatch, tmp_path):
    from control.brain_server import create_app as brain_app
    before = set(threading.enumerate())
    engine_log, _ = _speech_on(monkeypatch, tmp_path, line_s=30)
    robot_app = server.create_app()
    with _robot_client(robot_app, before) as rc:
        remote = RemoteRobot(ASGI_BASE_URL, client=rc)
        with TestClient(brain_app(config_path=_brain_config(tmp_path),
                                  robot_factory=lambda: remote,
                                  world_factory=lambda robot: RemoteWorld(
                                      ASGI_BASE_URL, client=rc))) as brain:
            t0 = time.monotonic()
            r = brain.post("/mission/start", json={"target_object": "purple elephant",
                                                   "mission_time_limit_s": 6.0})
            assert r.status_code == 200, r.text
            s = _wait_mission(brain, timeout=30)
            took = time.monotonic() - t0
    start = s["speech"]["start"]
    print(f"J3 over HTTP: {s['outcome']} in {took:.2f} s; start {start}; {s['end_reason']}")
    assert s["outcome"] == OUT_OF_BUDGET and "time limit" in s["end_reason"]
    assert took <= 6.0 + 2.0, took
    assert start["ok"] is True and 3.9 <= start["waited_s"] <= 4.6, start
    assert s["speech"]["end"] is None           # a time limit is silent
    assert _words(engine_log) == ["Starting. Please stand clear."]


def test_3434_the_robot_client_exits_only_after_the_brains_late_map_reads(monkeypatch, tmp_path):
    """3.434: the shape of the two tests above, with every map read held 2.5 s,
    so the end report is still reading the map through the robot server as
    the brain's client exits, and the mission record's last snapshot held
    5 s before it reads (the brain's exit never waits for it), so its read
    begins after the report's ends: the request counter alone would call
    the robot server quiet.
    `_robot_client` must hold the robot client's exit until no request is in
    flight (the counter) and until the report's thread is done (the thread
    wait): nothing open at the exit, and no map read begun after the wait
    ended. With the wait made a no-op, reads were in flight at the exit and
    the exit hung, 3 runs of 3 (3.434's log)."""
    from control.brain_server import create_app as brain_app
    from sim import mock_world
    before = set(threading.enumerate())
    slow_get_map = mock_world.MockWorld.get_map

    ended = threading.Event()
    late_maps, late_record = [], []
    seen = {}

    def get_map(self):
        if ended.is_set():
            late_maps.append(time.monotonic())
        time.sleep(2.5)         # longer than the brain's exit: a late read is in flight
        return slow_get_map(self)
    monkeypatch.setattr(mock_world.MockWorld, "get_map", get_map)
    from control import stream_recorder
    finish = stream_recorder.MissionRecorder._finish

    def late_finish(self):
        time.sleep(5.0)         # past the report's 2.5 s read: alive, its request not sent
        late_record.append(time.monotonic())
        return finish(self)
    monkeypatch.setattr(stream_recorder.MissionRecorder, "_finish", late_finish)
    with _robot_client(server.create_app(), before, seen) as rc:
        remote = RemoteRobot(ASGI_BASE_URL, client=rc)
        with TestClient(brain_app(config_path=_brain_config(tmp_path),
                                  robot_factory=lambda: remote,
                                  world_factory=lambda robot: RemoteWorld(
                                      ASGI_BASE_URL, client=rc))) as brain:
            r = brain.post("/mission/start", json={"target_object": "purple elephant",
                                                   "mission_time_limit_s": 2.0})
            assert r.status_code == 200, r.text
            s = _wait_mission(brain, timeout=30)
            ended.set()
    after_quiet = [t for t in late_maps if t >= seen["quiet_at"]]
    print(f"3.434: {s['outcome']}; map reads begun after the end {len(late_maps)}, "
          f"after the wait {len(after_quiet)}; the record's last pass "
          f"{[round(t - seen['quiet_at'], 2) for t in late_record]} s from the wait's end; "
          f"open at the robot client's exit {seen['open_at_exit']}")
    assert s["outcome"] == OUT_OF_BUDGET
    # The thread half of the wait: the record's last pass (held 5 s) began
    # before the wait ended. Empty means the wait ended, and the test with it,
    # while that thread was still to call the robot server.
    assert late_record and late_record[0] < seen["quiet_at"], (
        "the wait ended before the mission record's last pass", late_record)
    assert seen["open_at_exit"] == 0
    assert not after_quiet, "a map read began after the wait called the robot server quiet"


def test_3434_every_late_thread_name_is_one_the_brain_starts():
    """3.434: a thread renamed in control/ would drop out of the wait
    silently; each name `_robot_client` waits for is started there."""
    import pathlib
    started = set()
    for path in (pathlib.Path(__file__).resolve().parents[1] / "control").glob("*.py"):
        started |= set(re.findall(r'name="([a-z-]+)"', path.read_text(encoding="utf-8")))
    assert set(BRAIN_LATE_THREADS) <= started, set(BRAIN_LATE_THREADS) - started


@pytest.mark.timing
def test_j3_the_wheel_loop_keeps_time_while_a_line_hangs(monkeypatch, tmp_path):
    _speech_on(monkeypatch, tmp_path, line_s=30)
    with TestClient(server.create_app()) as client:
        silent = _hold_wheels(client, 3.0)
        assert client.post("/sound", json={"say": "start"}).json()["ok"] is True
        both = _hold_wheels(client, 3.0, poll=True)
        playing = client.get("/sound").json()
    hung = {k: both[k] - silent[k] for k in ("moving_ticks", "late_ticks")}
    print(f"J3: silent {silent}; with a hung line {hung}, max_dt {both['max_dt_s']} s")
    assert playing["playing"] == "say:start"
    assert silent["late_ticks"] == 0, "the silent run already had a late tick: the load"
    assert hung["moving_ticks"] > 40 and hung["late_ticks"] == 0, hung


def _hold_wheels(client, seconds, poll=False, driver="brain"):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        r = client.post("/wheels", json={"left_rad_s": 0.5, "right_rad_s": 0.5},
                        headers={"x-driver": driver}).json()
        assert r["executed"] is True, r
        if poll:
            client.get("/sound")
        time.sleep(0.05)
    client.post("/stop", headers={"x-driver": driver})
    return dict(client.get("/health").json()["wheel_loop"])


# ---------- J4: the D-pad never speaks; chirps never over a line ----------


def test_j4_a_dpad_drive_speaks_nothing(monkeypatch, tmp_path):
    engine_log, player_log = _speech_on(monkeypatch, tmp_path, 0.2)
    with TestClient(server.create_app()) as client:
        _hold_wheels(client, 1.0, driver="twin-dpad")
        for action in ("FORWARD", "LEFT", "RIGHT"):
            client.post("/action", json={"action": action, "speed": 30, "duration": 0.2,
                                         "angle": 15},
                        headers={"x-driver": "twin-dpad"})
        client.post("/stop", headers={"x-driver": "twin-dpad"})
        speech = client.get("/health").json()["audio"]["speech"]
    assert speech["spoken"] == 0
    assert _words(engine_log) == [] and not player_log.exists()


def _chirps_and_speech(monkeypatch, tmp_path, line_s, gap="0.3,0.8"):
    logs = _speech_on(monkeypatch, tmp_path, line_s)
    monkeypatch.setenv("ROBOT_CHIRPS", "on")
    monkeypatch.setenv("ROBOT_CHIRP_GAP_S", gap)
    return logs


def test_j4_a_line_cuts_a_chirp_short_and_no_chirp_plays_over_a_line(monkeypatch, tmp_path):
    """Chirps every 0.3-0.8 s of drive while the wheels turn, each 3 s long
    on the fake player so one is surely playing when the line is asked."""
    _, log = _chirps_and_speech(monkeypatch, tmp_path, 3.0)
    with TestClient(server.create_app()) as client:
        end = time.monotonic() + 8.0
        said = None
        while time.monotonic() < end:
            client.post("/wheels", json={"left_rad_s": 0.5, "right_rad_s": 0.5},
                        headers={"x-driver": "brain"})
            now = client.get("/sound").json()
            if said is None and (now["playing"] or "").startswith("chirp_"):
                said = client.post("/sound", json={"say": "stuck"}).json()
                said_at = time.time()
            if said is not None and time.time() > said_at + 4.0:
                break
            time.sleep(0.05)
        client.post("/stop", headers={"x-driver": "brain"})
        h = client.get("/health").json()
        assert _wait(lambda: all(e is not None for _, e, _ in _sounds(log)), timeout=4.0)
    sounds = _sounds(log)
    lines = [s for s in sounds if s[2] == "speech"]
    print(f"J4: {[(round(a % 100, 2), round(b % 100, 2), n) for a, b, n in sounds]}; "
          f"cut {h['audio']['speech']['cut_chirps']}; chirps {h['chirps']}")
    assert said is not None and said["ok"] is True, said
    assert h["audio"]["speech"]["cut_chirps"] == 1
    assert len(lines) == 1
    a, b = lines[0][0], lines[0][1]
    cut = [s for s in sounds if s[2].startswith("chirp_") and s[0] < a]
    assert cut and cut[-1][1] is not None and cut[-1][1] <= a, cut
    inside = [s for s in sounds if s[2].startswith("chirp_") and a <= s[0] < b]
    assert inside == [], inside
    assert h["chirps"]["skipped"].get("busy", 0) >= 1      # due inside the line: skipped


def test_review_the_start_line_cuts_a_previous_missions_end_line(tmp_path):
    """Review: mission A's `found` still playing must not cost mission B its
    warning before the first move."""
    engine, _ = _fake_engine(tmp_path)
    player, log = _fake_player(tmp_path, 2.0)
    a = audio_mod.Audio("default", str(player), speech={"enabled": True, "engine": str(engine)})
    try:
        assert a.say("found", TARGET)["ok"] is True
        assert _wait(lambda: log.exists())
        r = a.say("start")
        assert r["ok"] is True and a.now_playing()["playing"] == "say:start"
        st = a.status()["speech"]
        assert st["cut_lines"] == 1 and st["cut_chirps"] == 0
        assert a.say("found", TARGET)["reason"] == "busy"      # an end never cuts the start
        assert _wait(lambda: len(_sounds(log)) == 2)
    finally:
        a.close()
    sounds = _sounds(log)
    assert len(sounds) == 2 and sounds[0][1] is not None and sounds[0][1] <= sounds[1][0]


def test_review_an_end_line_stops_asking_once_a_newer_mission_starts(monkeypatch):
    monkeypatch.setattr(mr, "SAY_RETRY_EVERY_S", 0.05)
    sp = Speaker(answer={"ok": False, "reason": "busy"})
    runner, robot = _runner(sp)
    runner.start()
    _moved(runner, robot)
    runner._finish(FOUND, "ended by the test")
    time.sleep(0.12)
    nxt, _ = _runner(Speaker(line_s=0.05))
    nxt.start()                                 # a newer mission
    _join_say(runner)
    asks = sp.events().count("found")
    assert runner.speech["end"]["reason"] == "superseded", runner.speech
    assert 1 <= asks <= 4, asks                 # not the 5 s of asking (about 20)
    nxt.stop()


def test_thermos_a_person_who_ended_the_trip_home_hears_no_end_line():
    """The decided `found` stands, but a person's Stop ended its return."""
    sp = Speaker(line_s=0.05)
    runner, robot = _runner(sp)
    runner.start()
    _moved(runner, robot)
    runner._end(FOUND, "found it", interrupt={"note": "stopped by a person",
                                              "cancelled_by": "stop"})
    _join_say(runner)
    assert runner.status()["outcome"] == FOUND
    assert sp.events() == ["start"] and runner.speech["end"] is None


def test_thermos_a_lone_surrogate_in_the_target_is_dropped_not_a_500(monkeypatch, tmp_path):
    """Over HTTP the JSON parse refuses one (422, never a 500); called
    directly, the speaker drops it."""
    engine_log, _ = _speech_on(monkeypatch, tmp_path, 0.1)
    with TestClient(server.create_app(), raise_server_exceptions=False) as client:
        r = client.post("/sound", content=b'{"say": "found", "target": "cup\\ud800s"}',
                        headers={"content-type": "application/json"})
        assert r.status_code == 422, r.text
        audio = client.app.state.audio
        assert audio.say("found", "cup\ud800s")["ok"] is True
        assert _wait(lambda: client.get("/sound").json()["id"] is None, timeout=3.0)
    assert _words(engine_log) == ["Found the cup s."]


def test_thermos_the_say_deadline_covers_the_servers_cut():
    from control import remote_robot
    assert remote_robot.SAY_TIMEOUT_S >= 2 * audio_mod.CLOSE_WAIT_S + 0.5
    assert mr.SAY_CALL_MARGIN_S >= remote_robot.SAY_TIMEOUT_S + remote_robot.SOUND_POLL_TIMEOUT_S


def test_j4_a_line_never_cuts_a_named_sound_or_another_line(tmp_path):
    engine, _ = _fake_engine(tmp_path)
    player, _ = _fake_player(tmp_path, 1.0)
    a = audio_mod.Audio("default", str(player), speech={"enabled": True, "engine": str(engine)})
    try:
        assert a.play("test_tone")["ok"] is True
        assert a.say("start") == {"ok": False, "reason": "busy", "playing": "test_tone"}
        assert _wait(lambda: a.now_playing()["id"] is None, timeout=3.0)
        assert a.say("start")["ok"] is True
        assert a.say("stuck") == {"ok": False, "reason": "busy", "playing": "say:start"}
        assert a.play(audio_mod.CHIRPS[0])["reason"] == "busy"
        assert a.status()["speech"]["cut_chirps"] == 0
    finally:
        a.close()


def test_a_tiny_setpoint_at_rest_is_parked_for_the_chirps():
    """G's Thermos fact: a body reporting a tiny non-zero setpoint at rest."""
    w = lambda l, r: {"usable": True, "left": {"velocity_rad_s": l},
                      "right": {"velocity_rad_s": r}}
    assert audio_mod.wheels_moving(w(0.0, 0.0)) is False
    assert audio_mod.wheels_moving(w(1e-6, -0.05)) is False
    assert audio_mod.wheels_moving(w(0.1, 0.0)) is False
    assert audio_mod.wheels_moving(w(0.0, -0.11)) is True
    assert audio_mod.wheels_moving(w(0.5, 0.5)) is True
    assert audio_mod.wheels_moving(w(None, "x")) is False
    assert audio_mod.wheels_moving({"usable": False, "left": {"velocity_rad_s": 5}}) is False
    assert audio_mod.wheels_moving(w(float("nan"), 0.0)) is False
