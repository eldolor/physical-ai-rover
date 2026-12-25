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
"""

import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Optional

SOUND_DIR = Path(__file__).resolve().parent / "sounds"
# name -> file. The route accepts these names and no other.
SOUNDS = {"test_tone": "test_tone.wav"}
DEFAULT_PLAYER = "aplay"
# How long close() waits for a sound it terminated, before a kill.
CLOSE_WAIT_S = 0.5
# A player still running this long is hung (a wedged device): killed, so
# one hung player never answers every later sound `busy`. The bundled
# sounds are under a second.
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
