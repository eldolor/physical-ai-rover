# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_chirps_3252.py

PLAN-ros-alignment.md 3.252.G: original chirps now and then while the wheels
are commanded to move, behind ROBOT_CHIRPS (off by default). Bars G1-G3 and
how they are read are in docs/plans/ros-alignment/3.252-near-field-phantoms.md.

The schedule (`robot.audio.Chirper`) runs on a fake clock for a 30-minute
drive (G1); the robot server runs it on a fake player, a shell script that
logs and sleeps, so no test needs a sound device (G1 through the server, G2,
G3). The bundled set is checked against the script that writes it.
"""

import os
import random
import stat
import time

import pytest
from fastapi.testclient import TestClient

import robot.server as server
from robot import audio as audio_mod
from tools.audio import droid_chirps


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    cards = tmp_path / "asound"
    (cards / "card0").mkdir(parents=True)
    monkeypatch.setattr(audio_mod, "ASOUND_DIR", cards)
    for k in ("APP_SHARED_SECRET", "ROBOT_DRIVE", "ROBOT_AUDIO", "ROBOT_AUDIO_PLAYER",
              "ROBOT_CHIRPS", "ROBOT_CHIRP_GAP_S"):
        monkeypatch.delenv(k, raising=False)


def _wait(cond, timeout=2.0, step=0.005):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cond():
            return True
        time.sleep(step)
    return cond()


def _fake_player(tmp_path, seconds):
    """A player that logs when each sound starts and ends, and sleeps."""
    log = tmp_path / "player.log"
    script = tmp_path / "fake-aplay"
    script.write_text("#!/bin/sh\n"
                      f"echo \"start $(date +%s.%N) $4\" >> {log}\n"
                      f"sleep {seconds}\n"
                      f"echo \"end $(date +%s.%N) $4\" >> {log}\n")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return script, log


def _sounds(log):
    """[(start, end or None, file name)] from the fake player's log."""
    out, open_ = [], {}
    if not log.exists():
        return out
    for line in log.read_text().splitlines():
        kind, at, path = line.split(" ", 2)
        name = os.path.basename(path)
        if kind == "start":
            open_[path] = len(out)
            out.append([float(at), None, name])
        else:
            out[open_.pop(path)][1] = float(at)
    return [tuple(s) for s in out]


def _overlaps(sounds):
    """Pairs of sounds where one started before the last one ended."""
    bad = []
    for a, b in zip(sounds, sounds[1:]):
        if a[1] is None or b[0] < a[1]:
            bad.append((a, b))
    return bad


def _chirps_on(monkeypatch, player, gap="0.3,0.8"):
    monkeypatch.setenv("ROBOT_AUDIO", "default")
    monkeypatch.setenv("ROBOT_AUDIO_PLAYER", str(player))
    monkeypatch.setenv("ROBOT_CHIRPS", "on")
    monkeypatch.setenv("ROBOT_CHIRP_GAP_S", gap)


# ---------- the bundled set ----------


def test_the_bundled_chirps_are_what_the_script_writes():
    assert droid_chirps.check() == []
    assert droid_chirps.main(["--check"]) == 0


def test_every_chirp_is_bundled_and_named_in_sounds():
    names = [droid_chirps.name(i) for i in range(droid_chirps.COUNT)]
    assert list(audio_mod.CHIRPS) == names
    for n in names:
        assert audio_mod.SOUNDS[n] == f"{n}.wav"
        assert (audio_mod.SOUND_DIR / f"{n}.wav").exists()


def test_the_phrases_are_short_quiet_enough_and_seeded():
    a, b = droid_chirps.generate(), droid_chirps.generate()
    assert a == b
    assert droid_chirps.generate(seed=1) != a
    for samples in a.values():
        assert 0.2 < len(samples) / droid_chirps.RATE <= droid_chirps.MAX_PHRASE_S
        assert max(abs(s) for s in samples) <= round(droid_chirps.PEAK * 32767)
        # Faded in and out: no click at either end.
        assert abs(samples[0]) < 200 and abs(samples[-1]) < 200


def test_check_finds_an_edited_file(tmp_path):
    droid_chirps.main(["--out", str(tmp_path)])
    assert droid_chirps.check(tmp_path) == []
    path = tmp_path / "chirp_03.wav"
    samples = droid_chirps.read_wav(path)
    samples[100] += 50
    droid_chirps.write_wav(path, samples)
    assert droid_chirps.check(tmp_path) == ["chirp_03: samples differ by more than one step"]
    (tmp_path / "chirp_09.wav").write_bytes(path.read_bytes())
    assert any(p.startswith("files ") for p in droid_chirps.check(tmp_path))


# ---------- the settings ----------


def test_the_settings_default_off_and_refuse_what_they_cannot_read():
    assert audio_mod.chirp_settings({}) == {"enabled": False, "gap_s": (20.0, 60.0),
                                            "reason": "ROBOT_CHIRPS unset"}
    assert audio_mod.chirp_settings({"ROBOT_CHIRPS": "on"})["enabled"] is True
    assert audio_mod.chirp_settings({"ROBOT_CHIRPS": "0"})["reason"] == "ROBOT_CHIRPS=0"
    assert audio_mod.chirp_settings({"ROBOT_CHIRP_GAP_S": "5, 9"})["gap_s"] == (5.0, 9.0)
    for bad in ({"ROBOT_CHIRPS": "onn"}, {"ROBOT_CHIRP_GAP_S": "20"},
                {"ROBOT_CHIRP_GAP_S": "60,20"}, {"ROBOT_CHIRP_GAP_S": "0,10"},
                {"ROBOT_CHIRP_GAP_S": "20,20.4"}, {"ROBOT_CHIRP_GAP_S": "nan,60"},
                {"ROBOT_CHIRP_GAP_S": "a,b"}):
        with pytest.raises(ValueError):
            audio_mod.chirp_settings(bad)


def test_a_setting_it_cannot_read_refuses_the_start(monkeypatch):
    monkeypatch.setenv("ROBOT_CHIRPS", "maybe")
    with pytest.raises(ValueError, match="ROBOT_CHIRPS"):
        server.create_app()


# ---------- the schedule ----------


def test_nothing_is_due_while_parked_and_drive_time_carries_over_a_park():
    c = audio_mod.Chirper(True, (2.0, 3.0), seed=7)
    gap = c._gap
    t, picks = 0.0, []
    # Drive 1.0 s, park 100 s, drive on: the park adds nothing.
    for moving, seconds in ((True, 1.0), (False, 100.0), (True, 5.0)):
        end = t + seconds
        while t < end - 1e-9:
            t += 0.25
            if c.tick(t, moving):
                picks.append(t)
    # Credited: 0.75 s of the first stretch (its first interval began
    # parked), then the second's from its first poll (101.25 s) on; the
    # chirp is the first poll at or past the gap.
    due = 101.25 + gap - 0.75
    assert picks and 0.0 <= picks[0] - due < 0.25 + 1e-9, (picks, due)


def test_a_chirp_that_meets_a_sound_is_skipped_and_the_next_gap_drawn():
    c = audio_mod.Chirper(True, (1.0, 1.5), seed=3)
    t, picks = 0.0, []
    while len(picks) < 3:
        t += 0.25
        pick = c.tick(t, True)
        if pick:
            picks.append(pick)
            c.played({"ok": False, "reason": "busy"} if len(picks) == 1 else {"ok": True})
    st = c.status()
    assert st["due"] == 3 and st["played"] == 2 and st["skipped"] == {"busy": 1}
    # Never the same phrase twice running.
    assert all(a != b for a, b in zip(picks, picks[1:]))


def test_a_disabled_schedule_never_picks():
    c = audio_mod.Chirper(False, (0.5, 1.0), seed=1, reason="ROBOT_CHIRPS unset")
    assert not any(c.tick(i * 0.25, True) for i in range(1000))
    assert c.status()["due"] == 0 and c.status()["reason"] == "ROBOT_CHIRPS unset"


# ---------- G1: a 30-minute simulated drive on a fake clock ----------


def _drive(seed, total_s=1800.0, steady=(600.0, 1200.0)):
    """Stretches [(start, end, moving)]: missions of 5-120 s and parks of
    2-45 s, with one continuous drive over `steady`."""
    rng = random.Random(seed)
    out, t, moving = [], 0.0, False
    while t < total_s:
        if steady[0] <= t < steady[1]:
            end, moving = steady[1], True
        else:
            end = t + (rng.uniform(5, 120) if not moving else rng.uniform(2, 45))
            moving = not moving
            if t < steady[0] < end:
                end = steady[0]
        out.append((t, min(end, total_s), moving))
        t = end
    return out


def _moving_at(stretches, t):
    for a, b, m in stretches:
        if a <= t < b:
            return m
    return False


def _simulate(seed):
    stretches = _drive(seed)
    rng = random.Random(seed + 1)
    c = audio_mod.Chirper(True, audio_mod.CHIRP_GAP_S, seed=seed)
    cap = 2 * audio_mod.CHIRP_POLL_S
    t, prev_t, prev_m = 0.0, None, False
    drive, chirps = 0.0, []      # drive time as the bar defines it, since the last chirp
    while t < 1800.0:
        t += audio_mod.CHIRP_POLL_S + rng.uniform(0.0, 0.020)
        if rng.random() < 0.01:
            t += 0.4                                  # a stalled poll
        m = _moving_at(stretches, t)
        if prev_t is not None and m and prev_m:
            drive += min(t - prev_t, cap)
        pick = c.tick(t, m)
        if pick:
            c.played({"ok": True})
            chirps.append({"t": t, "moving": m, "gap": drive})
            drive = 0.0
        prev_t, prev_m = t, m
    return stretches, chirps


def _true_drive(stretches, a, b):
    """The drive's own continuous time between a and b (reported only)."""
    return sum(max(0.0, min(e, b) - max(s, a)) for s, e, m in stretches if m)


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_g1_chirps_only_while_moving_with_gaps_in_20_60_over_30_minutes(seed):
    stretches, chirps = _simulate(seed)
    parked = [c for c in chirps if not c["moving"]]
    gaps = [c["gap"] for c in chirps[1:]]
    steady = [c["t"] for c in chirps if 600.0 <= c["t"] < 1200.0]
    wall = [b - a for a, b in zip(steady, steady[1:])]
    true = [_true_drive(stretches, a["t"], b["t"]) for a, b in zip(chirps, chirps[1:])]
    moving_s = _true_drive(stretches, 0.0, 1800.0)
    print(f"G1 seed {seed}: {len(chirps)} chirps over 1800 s ({moving_s:.0f} s moving, "
          f"{len(stretches)} stretches); parked {len(parked)}; drive gaps "
          f"{min(gaps):.2f}-{max(gaps):.2f} s; steady wall gaps {min(wall):.2f}-"
          f"{max(wall):.2f} s ({len(wall)}); continuous truth {min(true):.2f}-"
          f"{max(true):.2f} s (reported)")
    assert len(chirps) >= 15, len(chirps)
    assert parked == []
    assert all(20.0 <= g <= 60.0 for g in gaps), gaps
    assert len(wall) >= 9 and all(20.0 <= g <= 60.0 for g in wall), wall


# ---------- G1 through the robot server ----------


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


def test_g1_through_the_server_chirps_play_while_the_wheels_turn_and_stop_with_them(
        monkeypatch, tmp_path):
    player, log = _fake_player(tmp_path, 0.05)
    _chirps_on(monkeypatch, player)
    with TestClient(server.create_app()) as client:
        time.sleep(1.5)                                     # parked
        parked = client.get("/health").json()["chirps"]
        _hold_wheels(client, 3.0)
        driven = client.get("/health").json()["chirps"]
        time.sleep(1.5)                                     # parked again
        after = client.get("/health").json()["chirps"]
        assert _wait(lambda: all(e is not None for _, e, _ in _sounds(log)))
    sounds = _sounds(log)
    print(f"G1 server: parked {parked['due']}, driven {driven['due']} due "
          f"{driven['played']} played, after the stop {after['due'] - driven['due']}")
    assert parked["enabled"] is True and parked["due"] == 0
    assert driven["played"] >= 2 and driven["skipped"] == {}
    assert after["due"] == driven["due"]
    assert len(sounds) == driven["played"]
    assert all(n.startswith("chirp_") and n.endswith(".wav") for _, _, n in sounds)


def test_a_chirp_poll_that_raises_does_not_end_the_loop(monkeypatch, tmp_path):
    player, log = _fake_player(tmp_path, 0.05)
    _chirps_on(monkeypatch, player)
    app = server.create_app()
    calls = {"n": 0}
    real = app.state.chirper.tick

    def flaky(now, moving):
        calls["n"] += 1
        if calls["n"] <= 2:
            raise RuntimeError("a bad poll")
        return real(now, moving)

    monkeypatch.setattr(app.state.chirper, "tick", flaky)
    with TestClient(app) as client:
        _hold_wheels(client, 2.0)
        st = client.get("/health").json()["chirps"]
    assert calls["n"] > 4 and st["played"] >= 1, (calls, st)


# ---------- G2: no overlap, and the wheel loop keeps time ----------


@pytest.mark.timing
def test_g2_the_wheel_loop_keeps_time_with_chirps_and_sounds(monkeypatch, tmp_path):
    player, log = _fake_player(tmp_path, 0.5)
    _chirps_on(monkeypatch, player)
    with TestClient(server.create_app()) as client:
        silent = _hold_wheels(client, 3.0)
        both = _hold_wheels(client, 3.0, sound=True)
        health = client.get("/health").json()
        assert _wait(lambda: all(e is not None for _, e, _ in _sounds(log)), timeout=3.0)
    audio, chirps = health["audio"], health["chirps"]
    sounding = {k: both[k] - silent[k] for k in ("moving_ticks", "late_ticks")}
    sounds = _sounds(log)
    played = [n for _, _, n in sounds]
    print(f"G2: silent {silent}; with chirps and sounds {sounding}, max_dt "
          f"{both['max_dt_s']} s; chirps due {chirps['due']} played {chirps['played']} "
          f"skipped {chirps['skipped']}; sounds played {audio['played']} busy "
          f"{audio['busy']}; overlaps {len(_overlaps(sounds))} of {len(sounds)}")
    assert chirps["played"] >= 3, chirps
    assert any(n.startswith("chirp_") for n in played)
    assert any(n == "test_tone.wav" for n in played)
    assert _overlaps(sounds) == []
    assert silent["moving_ticks"] > 40 and sounding["moving_ticks"] > 40
    assert silent["late_ticks"] == 0, "the silent run already had a late tick: the load"
    assert sounding["late_ticks"] == 0, sounding


def test_g2_a_chirp_never_cuts_a_sound_short(monkeypatch, tmp_path):
    """A due chirp that meets a sound playing is skipped (`busy`), and the
    sound plays to its end."""
    player, log = _fake_player(tmp_path, 1.0)
    _chirps_on(monkeypatch, player)
    with TestClient(server.create_app()) as client:
        assert client.post("/sound", json={"sound": "test_tone"}).json()["ok"] is True
        _hold_wheels(client, 0.9)
        st = client.get("/health").json()["chirps"]
        assert _wait(lambda: all(e is not None for _, e, _ in _sounds(log)), timeout=3.0)
    sounds = _sounds(log)
    assert sounds[0][2] == "test_tone.wav" and sounds[0][1] - sounds[0][0] >= 0.95
    assert st["skipped"].get("busy", 0) >= 1 and st["played"] == 0, st
    assert _overlaps(sounds) == []


# ---------- G3: off by default, and /health says so ----------


def _healthy(client, monkeypatch):
    import control.health as health
    monkeypatch.setattr(health, "_get", lambda url, path, secret, timeout:
                        client.get(path).json())
    report = health.check_robot("http://robot")
    assert "chirps" in report["description"]
    assert report["description"]["chirps"] == client.get("/health").json()["chirps"]
    return report["status"] == health.OK


def test_g3_off_by_default_and_health_says_so(monkeypatch, tmp_path):
    player, log = _fake_player(tmp_path, 0.05)
    monkeypatch.setenv("ROBOT_AUDIO", "default")              # speakers on, chirps unset
    monkeypatch.setenv("ROBOT_AUDIO_PLAYER", str(player))
    monkeypatch.setenv("ROBOT_CHIRP_GAP_S", "0.3,0.8")
    app = server.create_app()
    ticks = {"n": 0}
    real = app.state.chirper.tick
    monkeypatch.setattr(app.state.chirper, "tick",
                        lambda now, m: (ticks.__setitem__("n", ticks["n"] + 1), real(now, m))[1])
    with TestClient(app) as client:
        _hold_wheels(client, 1.5)
        body = client.get("/health").json()
        assert _healthy(client, monkeypatch) is True
    chirps = body["chirps"]
    print(f"G3: {chirps}")
    assert chirps["enabled"] is False and chirps["reason"] == "ROBOT_CHIRPS unset"
    assert chirps["due"] == 0 and ticks["n"] == 0            # no loop ran
    assert body["audio"]["enabled"] is True and body["audio"]["played"] == 0
    assert not log.exists()


def test_g3_chirps_on_with_no_speakers_says_why_and_stays_healthy(monkeypatch):
    monkeypatch.setenv("ROBOT_CHIRPS", "on")
    with TestClient(server.create_app()) as client:
        _hold_wheels(client, 0.5)
        chirps = client.get("/health").json()["chirps"]
        assert _healthy(client, monkeypatch) is True
    assert chirps["enabled"] is False
    assert chirps["reason"] == "no audio: ROBOT_AUDIO unset"
