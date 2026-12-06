# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.329.B-3's video: B7's survey, rendered as a pose replay.

    python evaluations/mujoco-3329/B3/b7_video.py [--out out/survey-scaled_house.mp4]

The survey ran in the robot server's process, so this does not re-simulate
it: it places the MuJoCo model's chassis at each ground-truth pose the
survey sampled (`b7/poses.json.gz`, `/world/truth` at 10 Hz), on the settled
suspension, and renders a near-overhead follow camera and B-1's overview inset. The wheels do
not spin and the springs do not move; the label says so. Played faster than
real time (the factor is on every frame) so a long survey stays short. The
video goes to the console's shelf (`upload.py`), never into git.
"""

from __future__ import annotations

import argparse
import bisect
import importlib.util
import gzip
import json
import math
import os
import sys
from pathlib import Path

os.environ.setdefault("MUJOCO_GL", "egl")
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT))

FPS = 20
W, H = 960, 540
MAX_VIDEO_S = 150.0


def _b1_drive():
    spec = importlib.util.spec_from_file_location("b1_drive", HERE.parent / "B" / "drive.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def follow_camera(body):
    """Near-overhead and following: B-1's chase camera sits behind the body
    and a 1 m wall between them hides it in a survey's tight rooms."""
    import mujoco
    x, y, yaw = body.pose_world()
    c = mujoco.MjvCamera()
    c.type = mujoco.mjtCamera.mjCAMERA_FREE
    c.lookat[:] = (x, y, 0.08)
    c.distance = 3.2
    c.azimuth = math.degrees(yaw)
    c.elevation = -86.0
    return c


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--poses", default=str(HERE / "b7" / "poses.json.gz"))
    ap.add_argument("--out", default=str(HERE / "out" / "survey-scaled_house.mp4"))
    a = ap.parse_args()
    with (gzip.open(a.poses, "rt") if a.poses.endswith(".gz") else open(a.poses)) as f:
        rec = json.load(f)
    samples = rec["samples"]
    if len(samples) < 2:
        raise SystemExit("no poses to render")
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    import mujoco
    from sim.mujoco_body import model as M
    from sim.mujoco_body.body import MujocoBody

    d1 = _b1_drive()
    house = rec["house"]
    t_end = samples[-1][0]
    speed = max(1, math.ceil(t_end / MAX_VIDEO_S))
    times = [s[0] for s in samples]
    path = [0.0]
    for p, q in zip(samples, samples[1:]):
        path.append(path[-1] + math.hypot(q[1] - p[1], q[2] - p[2]))

    def grid_pose(s):
        return s[1] / 0.3, s[2] / 0.3, math.radians(s[3]) - math.pi / 2

    body = MujocoBody(house, pose=grid_pose(samples[0]), visuals=True, render_size=(W, H))
    q0 = body.root_qadr
    rend = mujoco.Renderer(body.m, height=H, width=W)
    small = mujoco.Renderer(body.m, height=180, width=348)
    opt = mujoco.MjvOption()
    opt.geomgroup[:] = 0
    for g in (0, 1, 2):
        opt.geomgroup[g] = 1
    n_frames = int(t_end * FPS / speed) + 1
    with d1.video_pipe(out, W, H, FPS) as frames:
        for f in range(n_frames):
            t = f * speed / FPS
            i = max(0, min(len(samples) - 1, bisect.bisect_right(times, t) - 1))
            x, y, yaw = M.grid_to_world(*grid_pose(samples[i]), body.cell_m)
            body.d.qpos[q0] = x
            body.d.qpos[q0 + 1] = y
            body.d.qpos[q0 + 3:q0 + 7] = (math.cos(yaw / 2), 0.0, 0.0, math.sin(yaw / 2))
            mujoco.mj_kinematics(body.m, body.d)
            rend.update_scene(body.d, camera=follow_camera(body), scene_option=opt)
            img = rend.render().copy()
            small.update_scene(body.d, camera=d1.overview_camera(body), scene_option=opt)
            ov = small.render()
            img[8:8 + ov.shape[0], W - 8 - ov.shape[1]:W - 8] = ov
            frames(d1.label(img, [
                f"3.329.B-3 B7: explore survey through the brain's HTTP API, {house}",
                f"t {samples[i][0]:7.1f} s   x{speed} speed   path {path[i]:.2f} m",
                "pose replay: the survey's ground-truth pose at 10 Hz on the MuJoCo model",
                "(chassis placed; wheels and springs not simulated in this render)"]))
    print("video", out, {"frames": n_frames, "speed": speed, "survey_s": t_end})


if __name__ == "__main__":
    main()
