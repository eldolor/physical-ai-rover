# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.329.B-1 V1: the scripted drive through scaled_house, open loop, as a video.

    python evaluations/mujoco-3329/B/drive.py [--out DIR] [--no-video]

The route is a FIXED list of wheel setpoints (left, right, seconds), sent to
the board's speed loop (motor.py) with no feedback from the pose: straight
legs at CRUISE_M_S and pivots at PIVOT_RAD_S. A skid-steer body turns less
than its wheels say (B2's finding), so each pivot's duration is scripted
from two calibration pivots run before the drive, on an open floor at the
same friction (`pivot_fit()`): the body's true yaw against the pivot's
length, from rest and through the stop.
After that nothing reads the pose until the drive ends. Records every frame
(1/30 s): pose, speed, Rover-obstacle contacts, deepest penetration. Writes
drive.json and, unless --no-video, drive-scaled_house.mp4 (never committed).
"""

from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("MUJOCO_GL", "egl")

import numpy as np  # noqa: E402

from sim.mujoco_body.body import MujocoBody  # noqa: E402

# From the start (cell 6.5, 4.5, facing east): east through the living-room
# door, down the hallway, east into the study, about, back up the hallway
# and east into the kitchen. (leg in cells, or a turn in degrees, + left).
ROUTE = [("go", 7), ("turn", -90), ("go", 6), ("turn", 90), ("go", 5), ("turn", 180),
         ("go", 5), ("turn", -90), ("go", 6), ("turn", -90), ("go", 7)]
CRUISE_M_S = 0.25
PIVOT_RAD_S = 6.0               # wheel rad/s in a pivot (0.24 m/s at the rim)
CAL_S = (1.0, 3.0)              # the two calibration pivots' lengths, s
SETTLE_S = 0.6                  # a stop after every leg and turn
FPS = 30
W, H = 960, 540


def pivot_fit(params) -> tuple:
    """How far a pivot at PIVOT_RAD_S turns the body, as a line in its
    length: two calibration pivots on an open floor, each from rest and
    each followed by the SETTLE_S stop the route uses, so the spin-up and
    the coast are inside the fit. Returns (rad/s, rad): yaw = a T + b."""
    out = []
    for t in CAL_S:
        b = MujocoBody(None, params=params)
        y0, total, last = (b.pose_world()[2],) * 3
        for left, right, dur in ((-PIVOT_RAD_S, PIVOT_RAD_S, t), (0.0, 0.0, SETTLE_S)):
            b.set_wheel_velocity(left, right)
            for _ in range(int(round(dur / b.m.opt.timestep))):
                b.step()
                y = b.pose_world()[2]
                total += math.atan2(math.sin(y - last), math.cos(y - last))
                last = y
        out.append(total)
    a = (out[1] - out[0]) / (CAL_S[1] - CAL_S[0])
    return a, out[0] - a * CAL_S[0]


def script(route, fit: tuple, r: float, cell_m: float) -> list:
    """The route as [(left rad/s, right rad/s, seconds)]."""
    out = []
    w = CRUISE_M_S / r
    a, b = fit
    for kind, amount in route:
        if kind == "go":
            out.append((w, w, amount * cell_m / CRUISE_M_S))
        else:
            s = PIVOT_RAD_S if amount > 0 else -PIVOT_RAD_S
            out.append((-s, s, max(0.0, (abs(math.radians(amount)) - b) / a)))
        out.append((0.0, 0.0, SETTLE_S))
    return out


def run_open_loop(body, commands, *, on_tick=None, dt=1.0 / FPS):
    """Each command for its whole number of physics steps, recorded about
    every `dt` (the ticks share the steps out; none is lost to rounding)."""
    log = []
    for left, right, dur in commands:
        body.set_wheel_velocity(left, right)
        steps = int(round(dur / body.m.opt.timestep))
        n = max(1, int(round(dur / dt)))
        done = 0
        for k in range(1, n + 1):
            upto = steps * k // n
            body.advance_steps(upto - done)
            done = upto
            rec = {"t": round(body.time, 3), "pose": [round(v, 5) for v in body.pose_world()],
                   "speed": round(body.speed(), 4), "contacts": body.contacts(),
                   "penetration_m": body.max_penetration()}
            log.append(rec)
            if on_tick:
                on_tick(body, rec)
    return log


def chase_camera(body):
    import mujoco
    x, y, yaw = body.pose_world()
    c = mujoco.MjvCamera()
    c.type = mujoco.mjtCamera.mjCAMERA_FREE
    c.lookat[:] = (x, y, 0.08)
    c.distance = 2.2              # above the 1.0 m walls: the view never clips into one
    c.azimuth = math.degrees(yaw) - 160.0
    c.elevation = -64.0
    return c


def overview_camera(body):
    import mujoco
    w = body.world
    c = mujoco.MjvCamera()
    c.type = mujoco.mjtCamera.mjCAMERA_FREE
    c.lookat[:] = (w.width * body.cell_m / 2, -w.height * body.cell_m / 2, 0.0)
    c.distance = 7.5
    c.azimuth = 90.0
    c.elevation = -89.9
    return c


@contextmanager
def video_pipe(path: Path, width: int, height: int, fps: int):
    """Raw RGB frames into ffmpeg, H.264 yuv420p with faststart (plays on a
    phone), as 3.332's harness pipe; a failed run leaves no partial file."""
    ff = subprocess.Popen(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
         "-s", f"{width}x{height}", "-r", str(fps), "-i", "-", "-c:v", "libx264",
         "-pix_fmt", "yuv420p", "-preset", "medium", "-crf", "23",
         "-movflags", "+faststart", str(path)], stdin=subprocess.PIPE)
    ok = False
    try:
        yield lambda img: ff.stdin.write(np.ascontiguousarray(img, dtype=np.uint8).tobytes())
        ok = True
    finally:
        try:
            ff.stdin.close()
        except BrokenPipeError:
            ok = False
        ff.wait()
        if not ok or ff.returncode != 0:
            path.unlink(missing_ok=True)
    if ff.returncode != 0:
        raise RuntimeError(f"ffmpeg exited {ff.returncode}")


def label(img, lines):
    from PIL import Image, ImageDraw
    im = Image.fromarray(img)
    d = ImageDraw.Draw(im)
    y = 8
    for ln in lines:
        d.rectangle((6, y - 2, 12 + 7 * len(ln), y + 14), fill=(0, 0, 0))
        d.text((10, y), ln, fill=(255, 255, 255))
        y += 18
    return np.asarray(im)


PLANNED_END = (20.5, 4.5)       # the route's last cell centre, in the kitchen


def drive(video: Path | None) -> dict:
    body = MujocoBody("scaled_house", visuals=video is not None, render_size=(W, H))
    fit = pivot_fit(body.P)
    commands = script(ROUTE, fit, body.geo.wheel_r, body.cell_m)
    worst = {"pen": 0.0, "contacts": 0, "names": set()}

    def record(rec):
        worst["pen"] = max(worst["pen"], rec["penetration_m"])
        worst["contacts"] += bool(rec["contacts"])
        worst["names"].update(c[1] for c in rec["contacts"])

    if video is None:
        log = run_open_loop(body, commands, on_tick=lambda b, rec: record(rec))
    else:
        import mujoco
        rend = mujoco.Renderer(body.m, height=H, width=W)
        small = mujoco.Renderer(body.m, height=180, width=348)
        opt = mujoco.MjvOption()
        opt.geomgroup[:] = 0
        for g in (0, 1, 2):
            opt.geomgroup[g] = 1
        with video_pipe(video, W, H, FPS) as frames:
            def tick(b, rec):
                record(rec)
                rend.update_scene(b.d, camera=chase_camera(b), scene_option=opt)
                img = rend.render().copy()
                small.update_scene(b.d, camera=overview_camera(b), scene_option=opt)
                ov = small.render()
                img[8:8 + ov.shape[0], W - 8 - ov.shape[1]:W - 8] = ov
                frames(label(img, [
                    f"3.329.B-1 MuJoCo body, scaled_house   t {rec['t']:6.2f} s",
                    f"speed {rec['speed']:.2f} m/s",
                    f"frames with a Rover-obstacle contact: {worst['contacts']}",
                    "open loop: scripted wheel commands, no pose feedback"]))
            log = run_open_loop(body, commands, on_tick=tick)
    gx, gy, th = body.pose_grid()
    end_err_m = math.hypot(gx - PLANNED_END[0], gy - PLANNED_END[1]) * body.cell_m
    return {"route": ROUTE, "pivot_fit": {"deg_per_s": math.degrees(fit[0]), "deg_offset": math.degrees(fit[1]),
                                          "wheel_rad_s": PIVOT_RAD_S, "lengths_s": list(CAL_S)},
            "commands": [[round(v, 4) for v in c] for c in commands],
            "sim_s": round(body.time, 2), "frames_with_contact": worst["contacts"],
            "contact_geoms": sorted(worst["names"]), "max_penetration_m": worst["pen"],
            "end_pose_grid": [round(gx, 4), round(gy, 4), round(math.degrees(th), 2)],
            "planned_end_grid": list(PLANNED_END), "end_error_m": round(end_err_m, 4),
            "ended_in_kitchen": bool(17 <= gx < 26 and 1 <= gy < 8),
            "path_m": round(sum(math.hypot(b["pose"][0] - a["pose"][0], b["pose"][1] - a["pose"][1])
                                for a, b in zip(log, log[1:])), 3)}, log


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(HERE / "out"))
    ap.add_argument("--no-video", action="store_true")
    ap.add_argument("--results", default=str(HERE / "results"),
                    help="where drive.json goes (3.409: results-kp20)")
    a = ap.parse_args()
    res = Path(a.results)
    sys.path.insert(0, str(HERE))
    from bars import pid_stamp, provenance, refuse_frozen
    refuse_frozen(res, pid_stamp())          # before the drive, not after it
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    video = None if a.no_video else out / "drive-scaled_house.mp4"
    summary, log = drive(video)
    res.mkdir(parents=True, exist_ok=True)
    (res / "drive.json").write_text(json.dumps({**provenance(), "summary": summary, "log": log[::6]}) + "\n")
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
