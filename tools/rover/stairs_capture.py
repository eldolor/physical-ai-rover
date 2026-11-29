# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tools/rover/stairs_capture.py -- 3.244: frames of the user's stairs, and of
the floors that must not look like stairs, from the Rover's own pan-tilt
camera, for `python -m control.perception_eval stairs` to score.

Reads only: it GETs the robot server's `/frame` and writes files. It never
moves the Rover or its camera; the person places it (stations) or drives it
from the twin (drives). The checklist: `tools/rover/stairs_capture.md`.

    python -m tools.rover.stairs_capture station --out ~/stairs-frames \\
        --kind top --distance-m 1.0 --angle-deg 30 --light day [--frames 5]
    python -m tools.rover.stairs_capture drive --out ~/stairs-frames \\
        --kind negative --scene glossy-floor --light day --seconds 300
    python -m tools.rover.stairs_capture approach --out ~/stairs-frames \\
        --kind top --from-m 2.0 --angle-deg 0 --light night --seconds 30
    python -m tools.rover.stairs_capture pin --out ~/stairs-frames

Every frame is a JPEG beside one line of `captures.jsonl` (what, where,
the frame's tilt, its time, its SHA-256). `pin` writes `manifest.json`: the
frame set, frozen by hash, which the scorer refuses to run without
(CLAUDE.md 3c: pin the frame set before comparing).

**The frames are the inside of a home: never commit or upload them unasked**
(as a saved map, CLAUDE.md section 6).
"""

import argparse
import base64
import hashlib
import json
import math
import os
import sys
import time
from pathlib import Path
from typing import Callable, Optional

import httpx

KINDS = ("top", "bottom", "negative")
LIGHTS = ("day", "night", "lamp")
SCENES = ("glossy-floor", "doorway", "rug", "threshold", "dark-doorway", "landing",
          "other")
MANIFEST = "manifest.json"
CAPTURES = "captures.jsonl"
DEFAULT_RATE_HZ = 2.0      # about the brain's tick rate on the Rover


def _get_frame(client: httpx.Client, url: str, headers: dict) -> dict:
    r = client.get(f"{url.rstrip('/')}/frame", headers=headers, timeout=5.0)
    r.raise_for_status()
    return r.json()


def save_frame(out: Path, frame: dict, meta: dict, seq: int) -> Optional[dict]:
    """Write one frame's JPEG and its line; None if it carries no image."""
    b64 = frame.get("image_base64")
    if not b64:
        return None
    jpeg = base64.b64decode(b64)
    sha = hashlib.sha256(jpeg).hexdigest()
    name = f"{meta['session']}-{seq:04d}.jpg"
    (out / "frames").mkdir(parents=True, exist_ok=True)
    if (out / "frames" / name).exists():
        raise FileExistsError(f"{name} exists: a frame is never overwritten")
    (out / "frames" / name).write_bytes(jpeg)
    row = {**meta, "file": f"frames/{name}", "sha256": sha, "seq": seq,
           "captured_at": frame.get("captured_at"), "saved_at": time.time(),
           "tilt_deg": frame.get("tilt_deg"), "tilt_source": frame.get("tilt_source"),
           "pan_deg": frame.get("pan_deg")}
    with open(out / CAPTURES, "a") as f:
        f.write(json.dumps(row) + "\n")
    return row


def capture(out: Path, meta: dict, *, frames: Optional[int] = None,
            seconds: Optional[float] = None, rate_hz: float = DEFAULT_RATE_HZ,
            get_frame: Callable[[], dict], clock=time.monotonic, sleep=time.sleep) -> list:
    """`frames` frames, or as many as `seconds` holds at `rate_hz`. A frame
    with no tilt is kept but said: the eye places nothing on it."""
    rows, seq = [], 0
    end = clock() + seconds if seconds is not None else None
    tries = 3 * frames if frames is not None else None    # review: a dead server never spins forever
    period = 1.0 / rate_hz
    while True:
        if frames is not None and len(rows) >= frames:
            break
        if end is not None and clock() >= end:
            break
        if tries is not None and seq >= tries:
            print(f"  gave up: {len(rows)} of {frames} frames in {tries} tries", file=sys.stderr)
            break
        t0 = clock()
        try:
            row = save_frame(out, get_frame(), meta, seq)
        except (httpx.HTTPError, ValueError) as e:
            print(f"  frame {seq}: not read ({e})", file=sys.stderr)
            row = None
        if row is not None:
            rows.append(row)
            if row["tilt_deg"] is None:
                print("  WARNING: the frame has no tilt_deg; set ROBOT_CAMERA_TILT_DEG",
                      file=sys.stderr)
        seq += 1
        sleep(max(0.0, period - (clock() - t0)))
    return rows


def pin(out: Path) -> dict:
    """Freeze the frame set: every captured frame's hash, and the
    manifest's own. A frame whose bytes no longer match is refused."""
    rows = [json.loads(line) for line in open(out / CAPTURES) if line.strip()]
    for row in rows:
        got = hashlib.sha256((out / row["file"]).read_bytes()).hexdigest()
        if got != row["sha256"]:
            raise ValueError(f"{row['file']} changed since it was captured")
    body = {"section": "3.244", "pinned_at": time.time(), "frames": rows}
    blob = json.dumps(body, sort_keys=True).encode()
    body["manifest_sha256"] = hashlib.sha256(blob).hexdigest()
    (out / MANIFEST).write_text(json.dumps(body, indent=1, sort_keys=True))
    return body


def _session(args) -> str:
    bits = [args.kind]
    if args.cmd == "station":
        bits += [f"{args.distance_m:g}m", f"{args.angle_deg:+g}deg"]
    elif args.cmd == "approach":
        bits += [f"from{args.from_m:g}m", f"{args.angle_deg:+g}deg"]
    else:
        bits += [args.scene]
    now = time.time()      # to the millisecond: a re-run never reuses a session's file names
    bits += [args.light, time.strftime("%Y%m%d-%H%M%S", time.localtime(now)) + f".{int(now * 1000) % 1000:03d}"]
    return "-".join(bits)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("station", "drive", "approach"):
        p = sub.add_parser(name)
        p.add_argument("--out", type=Path, required=True)
        p.add_argument("--robot", default=os.environ.get("PICAR_ROBOT_URL", "http://127.0.0.1:8000"))
        p.add_argument("--light", choices=LIGHTS, required=True)
        p.add_argument("--note", default="")
        p.add_argument("--rate-hz", type=float, default=DEFAULT_RATE_HZ)
        if name == "station":
            p.add_argument("--kind", choices=("top", "bottom"), required=True)
            p.add_argument("--distance-m", type=float, required=True,
                           help="from the bumper to the lip (top) or the first riser (bottom)")
            p.add_argument("--angle-deg", type=float, required=True,
                           help="the Rover's heading off square-on to the edge; + turned to the right")
            p.add_argument("--frames", type=int, default=5)
        elif name == "approach":
            p.add_argument("--kind", choices=("top", "bottom"), required=True)
            p.add_argument("--from-m", type=float, required=True)
            p.add_argument("--angle-deg", type=float, required=True)
            p.add_argument("--seconds", type=float, required=True)
        else:
            p.add_argument("--kind", choices=("negative",), default="negative")
            p.add_argument("--scene", choices=SCENES, required=True)
            p.add_argument("--seconds", type=float, required=True)
    p = sub.add_parser("pin")
    p.add_argument("--out", type=Path, required=True)
    args = ap.parse_args(argv)
    rate = getattr(args, "rate_hz", 1.0)
    if not (rate > 0 and math.isfinite(rate)):
        ap.error("--rate-hz must be above 0")
    out = args.out.expanduser()
    if args.cmd == "pin":
        body = pin(out)
        print(f"pinned {len(body['frames'])} frames: manifest {body['manifest_sha256'][:12]}")
        return 0
    out.mkdir(parents=True, exist_ok=True)
    secret = os.environ.get("APP_SHARED_SECRET")
    headers = {"x-app-secret": secret} if secret else {}
    meta = {"session": _session(args), "kind": args.kind, "light": args.light,
            "note": args.note, "mode": args.cmd}
    if args.cmd == "station":
        meta.update(distance_m=args.distance_m, angle_deg=args.angle_deg)
    elif args.cmd == "approach":
        meta.update(from_m=args.from_m, angle_deg=args.angle_deg)
    else:
        meta.update(scene=args.scene)
    try:
        with httpx.Client() as client:
            rows = capture(out, meta, frames=getattr(args, "frames", None),
                           seconds=getattr(args, "seconds", None), rate_hz=args.rate_hz,
                           get_frame=lambda: _get_frame(client, args.robot, headers))
    except FileExistsError as e:
        print(f"refused: {e}; run the session again", file=sys.stderr)
        return 1
    print(f"{meta['session']}: {len(rows)} frames in {out}")
    return 0 if rows else 1


if __name__ == "__main__":
    sys.exit(main())
