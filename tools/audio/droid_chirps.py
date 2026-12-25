# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tools/audio/droid_chirps.py -- the Rover's chirps, generated from a seed.

`PLAN-ros-alignment.md` 3.252.G. Original sounds only: each phrase is a few
elements of three kinds, all plain synthesis written here,

* a sweep: a sine whose pitch glides between two notes (exponential);
* beeps: one note held briefly, one to three times with short rests;
* a warble: a sine whose pitch wobbles 14-30 times a second.

The bundled set (`robot/sounds/chirp_NN.wav`, 16 kHz mono 16-bit, the
test tone's format) is what this script writes with its defaults. Nothing
else is bundled, and the set is never edited by hand: change the script or
the seed, run it, commit the WAVs with it.

    python tools/audio/droid_chirps.py            # write the set
    python tools/audio/droid_chirps.py --check    # the set matches the script

`--check` allows one step of rounding per sample, so a board whose `sin()`
differs in the last bit still passes; `tests/test_chirps_3252.py` runs it.
Standard library only.
"""

import argparse
import math
import random
import sys
import wave
from pathlib import Path
from typing import Dict, List

SEED = 3252
COUNT = 8
RATE = 16000                     # the test tone's rate (robot/sounds/test_tone.wav)
PEAK = 0.45                      # of full scale: loud enough, never clipped
LOW_HZ, HIGH_HZ = 700.0, 3600.0  # the band the phrases stay in
RAMP_S = 0.005                   # each element fades in and out: no clicks
MAX_PHRASE_S = 1.5
OUT = Path(__file__).resolve().parents[2] / "robot" / "sounds"


def name(i: int) -> str:
    """The sound's name in robot/audio.py's SOUNDS, and its file's stem."""
    return f"chirp_{i + 1:02d}"


def _note(rng: random.Random) -> float:
    """A pitch in the band, uniform in log frequency."""
    return math.exp(rng.uniform(math.log(LOW_HZ), math.log(HIGH_HZ)))


def _render(freq_at, seconds: float) -> List[float]:
    """A sine whose instantaneous pitch is `freq_at(t)`, faded at both ends."""
    n = max(1, int(round(seconds * RATE)))
    ramp = max(1, int(RAMP_S * RATE))
    out, phase = [], 0.0
    for i in range(n):
        phase += 2.0 * math.pi * freq_at(i / RATE) / RATE
        env = min(1.0, i / ramp, (n - 1 - i) / ramp)
        out.append(math.sin(phase) * env)
    return out


def _sweep(rng: random.Random) -> List[float]:
    f0, f1 = _note(rng), _note(rng)
    seconds = rng.uniform(0.06, 0.22)
    return _render(lambda t: f0 * (f1 / f0) ** (t / seconds), seconds)


def _beeps(rng: random.Random) -> List[float]:
    f = _note(rng)
    tone_s = rng.uniform(0.035, 0.11)
    rest = [0.0] * int(rng.uniform(0.02, 0.05) * RATE)
    out: List[float] = []
    for k in range(rng.randint(1, 3)):
        if k:
            out += rest
        out += _render(lambda t: f, tone_s)
    return out


def _warble(rng: random.Random) -> List[float]:
    f = _note(rng)
    rate_hz = rng.uniform(14.0, 30.0)
    depth = rng.uniform(0.08, 0.25) * f
    seconds = rng.uniform(0.12, 0.32)
    return _render(lambda t: f + depth * math.sin(2.0 * math.pi * rate_hz * t), seconds)


KINDS = (_sweep, _beeps, _warble)


def phrase(rng: random.Random) -> List[int]:
    """One phrase: 3-7 elements with short gaps, as 16-bit samples."""
    out: List[float] = []
    for k in range(rng.randint(3, 7)):
        part = rng.choice(KINDS)(rng)
        gap = [0.0] * (int(rng.uniform(0.012, 0.05) * RATE) if k else 0)
        if (len(out) + len(gap) + len(part)) / RATE > MAX_PHRASE_S:
            break
        out += gap + part
    scale = PEAK * 32767
    return [int(round(s * scale)) for s in out]


def generate(seed: int = SEED, count: int = COUNT) -> Dict[str, List[int]]:
    """The set: name -> samples. One generator for the whole set, so the
    same seed always gives the same phrases in the same order."""
    rng = random.Random(seed)
    return {name(i): phrase(rng) for i in range(count)}


def write_wav(path: Path, samples: List[int]) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(b"".join(s.to_bytes(2, "little", signed=True) for s in samples))


def read_wav(path: Path) -> List[int]:
    with wave.open(str(path), "rb") as w:
        if (w.getnchannels(), w.getsampwidth(), w.getframerate()) != (1, 2, RATE):
            raise ValueError(f"{path}: not 16 kHz mono 16-bit")
        raw = w.readframes(w.getnframes())
    return [int.from_bytes(raw[i:i + 2], "little", signed=True) for i in range(0, len(raw), 2)]


def check(out: Path = OUT, seed: int = SEED, count: int = COUNT) -> List[str]:
    """What differs between the bundled set and the script's: [] when none.
    A sample may differ by one step (a last-bit difference in sin())."""
    problems = []
    want = generate(seed, count)
    have = sorted(p.stem for p in out.glob("chirp_*.wav"))
    if have != sorted(want):
        problems.append(f"files {have} != {sorted(want)}")
    for stem, samples in want.items():
        path = out / f"{stem}.wav"
        if not path.exists():
            continue
        got = read_wav(path)
        if len(got) != len(samples):
            problems.append(f"{stem}: {len(got)} samples, the script makes {len(samples)}")
        elif any(abs(a - b) > 1 for a, b in zip(got, samples)):
            problems.append(f"{stem}: samples differ by more than one step")
    return problems


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--seed", type=int, default=SEED)
    ap.add_argument("--count", type=int, default=COUNT)
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--check", action="store_true",
                    help="compare the files in --out with the script's; write nothing")
    args = ap.parse_args(argv)
    if args.check:
        problems = check(args.out, args.seed, args.count)
        for p in problems:
            print(p, file=sys.stderr)
        print("ok" if not problems else f"{len(problems)} difference(s)")
        return 1 if problems else 0
    args.out.mkdir(parents=True, exist_ok=True)
    for stem in sorted(p.stem for p in args.out.glob("chirp_*.wav")):
        (args.out / f"{stem}.wav").unlink()
    for stem, samples in generate(args.seed, args.count).items():
        write_wav(args.out / f"{stem}.wav", samples)
        print(f"{stem}.wav  {len(samples) / RATE:.2f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
