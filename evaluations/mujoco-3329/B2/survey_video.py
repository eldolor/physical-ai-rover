# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.329.B-2's video: the first 60 s of B6's wander, rendered.

    python evaluations/mujoco-3329/B2/survey_video.py [--out out/wander-scaled_house.mp4]

The body is driven exactly as B6 drives it (`bars.survey_rtf`, the same
seed): the wheel loop's calls each 50 ms tick, `robot/safety.py`'s vet on
every one, a seeded pivot when the vet stops it. One frame a tick (20 fps),
B-1's chase camera and overview inset (`../B/drive.py`). The video goes to
the console's shelf (`upload.py`), never into git.
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import sys
from pathlib import Path

os.environ.setdefault("MUJOCO_GL", "egl")
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))

import bars  # noqa: E402

SIM_S = 60.0
FPS = 20                        # one frame a wheel-loop tick
W, H = 960, 540


def _b1_drive():
    spec = importlib.util.spec_from_file_location("b1_drive", HERE.parent / "B" / "drive.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(HERE / "out" / "wander-scaled_house.mp4"))
    a = ap.parse_args()
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    import mujoco
    d1 = _b1_drive()
    state = {}
    with d1.video_pipe(out, W, H, FPS) as frames:
        def tick(bot, i, stops, pivots):
            if "rend" not in state:
                state["rend"] = mujoco.Renderer(bot.body.m, height=H, width=W)
                state["small"] = mujoco.Renderer(bot.body.m, height=180, width=348)
                opt = mujoco.MjvOption()
                opt.geomgroup[:] = 0
                for g in (0, 1, 2):
                    opt.geomgroup[g] = 1
                state["opt"] = opt
            r, sm, opt = state["rend"], state["small"], state["opt"]
            r.update_scene(bot.body.d, camera=d1.chase_camera(bot.body), scene_option=opt)
            img = r.render().copy()
            sm.update_scene(bot.body.d, camera=d1.overview_camera(bot.body), scene_option=opt)
            ov = sm.render()
            img[8:8 + ov.shape[0], W - 8 - ov.shape[1]:W - 8] = ov
            odo = bot.get_odometry()
            frames(d1.label(img, [
                f"3.329.B-2 mode: mujoco, scaled_house   t {(i + 1) * bars.B6_TICK_S:6.2f} s",
                f"wheel loop: robot/safety.py vets every 50 ms tick; stops {stops}, pivots {pivots}",
                f"odometry path {odo['distance_m']:.2f} m, speed {bot.body.speed():.2f} m/s",
                f"Rover-obstacle contacts now: {len(bot.body.contacts())}"]))
        r = bars.survey_rtf(sim_s=SIM_S, on_tick=tick, visuals=True)
    print("video", out, {k: r[k] for k in ("sim_s", "vet_stops", "pivots", "path_m")})


if __name__ == "__main__":
    main()
