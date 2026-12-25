# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
robot/audio.py

`PLAN-ros-alignment.md` 3.252.D -- the Rover's speakers, a USB audio device
on the Jetson (not on the motor board). Off unless `ROBOT_AUDIO` names an
ALSA device (`default`, `plughw:CARD=Device,DEV=0`, ...).

* **A fixed set of short sounds, bundled in the repo** (`robot/sounds/`):
  a request names one of `SOUNDS`, never a path or a text.
* **In a subprocess, never on the server's event loop.** `play()` starts the
  player (`ROBOT_AUDIO_PLAYER`, default `aplay`) and returns; it never waits
  for the sound to end.
* **One sound at a time.** A request while one plays is answered `busy` and
  dropped, never queued.
* **No device or no player: `no_audio`**, and nothing raises: the server
  starts and stays healthy without speakers. A device named but absent (no
  such card in `/proc/asound`, checked on every request, so an unplugged
  speaker reads absent too) is `no_audio` as well (review).

Speech and the events that make a sound (a mission start, a find, a low
battery) are not built: the user's call, one question at a time.

3.252.G adds the chirps: original phrases (`tools/audio/droid_chirps.py`
writes them from a seed) played now and then while the wheels are
commanded to move, behind `ROBOT_CHIRPS` (off by default). `Chirper` is the
schedule alone, on whatever clock it is handed, so a test drives it for
30 minutes in no time; the robot server polls the wheels and plays its
picks through `Audio.play()`, which keeps every sound one at a time.
"""

import math
import os
import random
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Dict, Optional

SOUND_DIR = Path(__file__).resolve().parent / "sounds"
# name -> file. The route accepts these names and no other.
SOUNDS = {"test_tone": "test_tone.wav"}
# 3.252.G: the chirps tools/audio/droid_chirps.py writes (its COUNT).
CHIRPS = tuple(f"chirp_{i:02d}" for i in range(1, 9))
SOUNDS.update({c: f"{c}.wav" for c in CHIRPS})
DEFAULT_PLAYER = "aplay"
# How long close() waits for a sound it terminated, before a kill.
CLOSE_WAIT_S = 0.5
# A player still running this long is hung (a wedged device): killed, so
# one hung player never answers every later sound `busy`. The bundled
# sounds are at most 1.5 s (the chirps, 3.252.G).
PLAY_MAX_S = 10.0
# The kernel's list of ALSA cards: one directory per card, `card<N>` and a
# link named for its ID. A module constant so tests can point it elsewhere.
ASOUND_DIR = Path("/proc/asound")
# The card in an ALSA device name: `hw:1,0`, `plughw:Device`, `CARD=Device`.
# A `CARD=` field wins wherever it sits (`plughw:DEV=0,CARD=x`); else the
# first positional argument, never a `KEY=` field.
_CARD_FIELD = re.compile(r"(?:^|[:,])CARD=([^,:]+)")
_CARD = re.compile(r"^(?:plug)?(?:hw|default|sysdefault|dmix|dsnoop|front"
                   r"|hdmi|iec958|surround\d+):([^,:=]+)(?:,|$)")
# ALSA's own PCMs on the kernel's cards: with no card named they need some
# card. Any other name (`pulse`, `bluealsa`, `null`) needs none.
_KERNEL = re.compile(r"(?:plug)?hw|default|sysdefault|dmix|dsnoop|front|hdmi|iec958"
                     r"|surround\d+")


def device_absent(device: str) -> Optional[str]:
    """Why `device` cannot play, or None. A named card must be present, and
    ALSA's kernel PCMs (`default`, `sysdefault`, `dmix`, ...) need some card;
    any other name (`pulse`, `bluealsa`, `null`)
    needs no kernel card, so the player is left to try (Thermos). A
    file-system read only: it never opens the device."""
    name = device
    while name.startswith("plug:"):         # `plug:hw:1`, `plug:dmix`
        name = name[len("plug:"):]
    m = _CARD_FIELD.search(name) or _CARD.search(name)
    if m is None and not _KERNEL.fullmatch(name.split(":", 1)[0]):
        return None
    try:
        cards = sorted(p.name for p in ASOUND_DIR.glob("card[0-9]*"))
    except OSError:
        cards = []
    if not cards:
        return "no sound card"
    if m is None:
        return None
    card = m.group(1)
    name = f"card{card}" if card.isdigit() else card
    if not (ASOUND_DIR / name).exists():
        return f"no sound card {card}"
    return None


class Audio:
    """The speakers, or their honest absence."""

    def __init__(self, device: Optional[str], player: str = DEFAULT_PLAYER):
        self.device = (device or "").strip() or None
        self.player_name = (player or "").strip() or DEFAULT_PLAYER
        self.player = shutil.which(self.player_name) if self.device else None
        if self.device is None:
            self.off_reason = "ROBOT_AUDIO unset"
        elif self.player is None:
            self.off_reason = f"player not found: {self.player_name}"
        else:
            self.off_reason = None
        self._lock = threading.Lock()
        self._proc: Optional[subprocess.Popen] = None
        self._playing: Optional[str] = None
        self._started_at: Optional[float] = None
        self._closed = False
        self.played = 0
        self.busy = 0
        self.failed = 0
        self.last_exit: Optional[int] = None
        self.last_error: Optional[str] = None

    @classmethod
    def from_env(cls) -> "Audio":
        return cls(os.environ.get("ROBOT_AUDIO", ""),
                   os.environ.get("ROBOT_AUDIO_PLAYER") or DEFAULT_PLAYER)

    @property
    def enabled(self) -> bool:
        return self.off_reason is None

    def _reap_locked(self) -> None:
        """The last sound's end, if it has ended. Under `_lock`."""
        if self._proc is None:
            return
        code, hung = self._proc.poll(), False
        if code is None and time.monotonic() - self._started_at > PLAY_MAX_S:
            # Given up on whatever the kill does (review): a player stuck in
            # an uninterruptible wait outlives SIGKILL, and it must not keep
            # every later sound `busy` or every status call waiting.
            try:
                self._proc.kill()
                code = self._proc.wait(timeout=CLOSE_WAIT_S)
            except subprocess.TimeoutExpired:
                code = -9
            except OSError:
                code = -9
            hung = True
        if code is None:
            return
        self.last_exit = code
        if code != 0:
            self.failed += 1
            self.last_error = (f"{self.player_name} hung over {PLAY_MAX_S:.0f} s: killed"
                               if hung else f"{self.player_name} exited {code}")
        self._proc = self._playing = self._started_at = None

    def play(self, name: str) -> dict:
        if name not in SOUNDS:
            return {"ok": False, "reason": "unknown_sound", "sound": name}
        if not self.enabled:
            return {"ok": False, "reason": "no_audio", "detail": self.off_reason}
        with self._lock:
            if self._closed:
                return {"ok": False, "reason": "no_audio", "detail": "closed"}
            self._reap_locked()
            if self._proc is not None:
                self.busy += 1
                return {"ok": False, "reason": "busy", "playing": self._playing}
            absent = device_absent(self.device)
            if absent is not None:
                return {"ok": False, "reason": "no_audio", "detail": absent}
            path = SOUND_DIR / SOUNDS[name]
            try:
                self._proc = subprocess.Popen(
                    [self.player, "-q", "-D", self.device, str(path)],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, close_fds=True, start_new_session=True)
            except OSError as e:
                self.failed += 1
                self.last_error = f"{type(e).__name__}: {e}"[:200]
                return {"ok": False, "reason": "no_audio", "detail": self.last_error}
            self._playing, self._started_at = name, time.monotonic()
            self.played += 1
            return {"ok": True, "sound": name}

    def status(self) -> dict:
        """For `/health` -- description, never a verdict (M5)."""
        with self._lock:
            self._reap_locked()
            absent = None if not self.enabled else device_absent(self.device)
            return {"enabled": self.enabled, "reason": self.off_reason,
                    "device_absent": absent,
                    "device": self.device, "player": self.player_name,
                    "playing": self._playing,
                    "playing_s": (None if self._started_at is None
                                  else round(time.monotonic() - self._started_at, 3)),
                    "sounds": sorted(SOUNDS), "played": self.played, "busy": self.busy,
                    "failed": self.failed, "last_exit": self.last_exit,
                    "last_error": self.last_error}

    def close(self) -> None:
        """End a sound still playing; nothing plays after this."""
        with self._lock:
            self._closed = True
            proc, self._proc = self._proc, None
            self._playing = self._started_at = None
        if proc is None or proc.poll() is not None:
            return
        try:
            proc.terminate()
            proc.wait(timeout=CLOSE_WAIT_S)
        except subprocess.TimeoutExpired:
            proc.kill()
            try:
                proc.wait(timeout=CLOSE_WAIT_S)
            except subprocess.TimeoutExpired:
                pass
        except OSError:
            pass


# ---------- 3.252.G: chirps while the wheels move ----------

# How often the robot server reads the commanded wheel speeds for the
# chirps, in a worker thread. Drive time is counted in these steps.
CHIRP_POLL_S = 0.25
# The gap between chirps, in seconds of drive time (the user, 2026-12-13).
CHIRP_GAP_S = (20.0, 60.0)
_ON = {"1", "on", "true", "yes"}
_OFF = {"", "0", "off", "false", "no"}


def chirp_settings(env=None) -> dict:
    """`ROBOT_CHIRPS` (unset: off) and `ROBOT_CHIRP_GAP_S` ("20,60"). A value
    it cannot read raises ValueError, which refuses the server's start: a
    typo must not pass for off."""
    if env is None:
        # Read by name, so tools/env_registry.py sees both (Thermos).
        env = {"ROBOT_CHIRPS": os.environ.get("ROBOT_CHIRPS", ""),
               "ROBOT_CHIRP_GAP_S": os.environ.get("ROBOT_CHIRP_GAP_S", "")}
    raw = (env.get("ROBOT_CHIRPS") or "").strip().lower()
    if raw not in _ON | _OFF:
        raise ValueError(f"ROBOT_CHIRPS={raw!r}: use on or off")
    gap = (env.get("ROBOT_CHIRP_GAP_S") or "").strip()
    if gap:
        try:
            lo, hi = (float(x) for x in gap.split(","))
        except ValueError:
            raise ValueError(f"ROBOT_CHIRP_GAP_S={gap!r}: use two seconds, low,high") from None
    else:
        lo, hi = CHIRP_GAP_S
    if not (math.isfinite(lo) and math.isfinite(hi) and 0 < lo <= hi - 2 * CHIRP_POLL_S):
        raise ValueError(f"ROBOT_CHIRP_GAP_S={gap!r}: need 0 < low <= high - "
                         f"{2 * CHIRP_POLL_S}")
    return {"enabled": raw in _ON, "gap_s": (lo, hi),
            "reason": None if raw in _ON else "ROBOT_CHIRPS unset" if not raw
            else f"ROBOT_CHIRPS={raw}"}


class Chirper:
    """When to chirp, on the clock it is handed: `tick(now, moving)` every
    poll; it answers a chirp's name when one is due, else None.

    * Drive time is the time between two polls that both read moving, so a
      parked stretch never counts, nor the poll interval a move began in.
      Each interval is capped at two poll steps: a poll that stalled cannot
      vouch for the time it missed.
    * Each gap is drawn uniform in [low, high - cap] of drive time, where
      cap is that two steps: the poll that crosses it lands in [low, high].
    * Nothing is due while parked; the drive time carries over a park.
    * `played()` takes what `Audio.play()` answered: a chirp that met a sound
      playing is skipped, never queued, and the next gap is drawn anyway.
    """

    def __init__(self, enabled: bool, gap_s=CHIRP_GAP_S, step_s: float = CHIRP_POLL_S,
                 seed: Optional[int] = None, reason: Optional[str] = None):
        self.enabled = bool(enabled)
        self.reason = reason
        self.low, self.high = float(gap_s[0]), float(gap_s[1])
        self.step = float(step_s)
        self.cap = 2.0 * self.step
        self._rng = random.Random(seed)
        self._lock = threading.Lock()
        self._last: Optional[float] = None
        self._was_moving = False
        self._drive_s = 0.0
        self._gap = self._draw()
        self._last_name: Optional[str] = None
        self.due = 0
        self.played_n = 0
        self.skipped: Dict[str, int] = {}
        self.last_at: Optional[float] = None
        self.last_gap_s: Optional[float] = None

    def _draw(self) -> float:
        return self._rng.uniform(self.low, self.high - self.cap)

    def tick(self, now: float, moving: bool) -> Optional[str]:
        with self._lock:
            dt = 0.0 if self._last is None else min(max(now - self._last, 0.0), self.cap)
            self._last = now
            both = moving and self._was_moving
            self._was_moving = bool(moving)
            if not (self.enabled and both):
                return None
            self._drive_s += dt
            if self._drive_s < self._gap:
                return None
            self.last_gap_s = round(self._drive_s, 3)
            self._drive_s, self._gap = 0.0, self._draw()
            pick = self._rng.choice([c for c in CHIRPS if c != self._last_name])
            self._last_name = pick
            self.due += 1
            self.last_at = now
            return pick

    def played(self, out: dict) -> None:
        with self._lock:
            if out.get("ok"):
                self.played_n += 1
            else:
                why = str(out.get("reason") or "failed")
                self.skipped[why] = self.skipped.get(why, 0) + 1

    def status(self) -> dict:
        """For `/health` -- description, never a verdict (M5)."""
        with self._lock:
            return {"enabled": self.enabled, "reason": self.reason,
                    "gap_s": [self.low, self.high], "poll_s": self.step,
                    "drive_s": round(self._drive_s, 1), "next_gap_s": round(self._gap, 1),
                    "due": self.due, "played": self.played_n, "skipped": dict(self.skipped),
                    "last_gap_s": self.last_gap_s, "last": self._last_name}
