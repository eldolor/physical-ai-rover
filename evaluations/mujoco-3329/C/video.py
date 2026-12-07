# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.329.C's videos: one short run a scene type, re-simulated with the CAD
visuals on, rendered at real time from a chase camera beside and behind.

    python evaluations/mujoco-3329/C/video.py [--out out/]

Each video is one row of a committed table, run again by the same function
(`runs.py`) with the same seed; only the visuals differ, and they carry no
mass and no contact, so the physics is the row's. The label on every frame
names the row. The videos go to the console's shelf (`upload.py`), never
into git.
"""

from __future__ import annotations

import argparse
import importlib.util
import math
import os
import sys
from pathlib import Path

os.environ.setdefault("MUJOCO_GL", "egl")
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import runs  # noqa: E402

FPS = 20
W, H = 960, 540
# (file, runner key, args, label): one row of each table.
CLIPS = (("hardwood.mp4", "shag", ("hardwood", "straight", None, 0.3, 0), "hardwood: 1 m straight at 0.3 m/s"),
         ("edge.mp4", "c3", ("hard", 0.020, 30, 0.1, 0), "a hard 20 mm lip at 30 deg, 0.1 m/s"),
         ("shag.mp4", "c3", ("shag", 0.020, 0, 0.1, 0), "onto 20 mm shag, square, 0.1 m/s"),
         ("corner.mp4", "corner", (0.1, 0), "S5's corner: a 0.10 m step ahead, a wall alongside, 0.1 m/s"),
         ("board.mp4", "c2", (0.2, 0), "the balance board pushed square at 0.2 m/s"))


def _b1_drive():
    spec = importlib.util.spec_from_file_location("b1_drive", HERE.parent / "B" / "drive.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# (azimuth off the heading, elevation, distance) a clip; the corner's 1 m
# wall hides a low camera, so that one looks down from above.
VIEWS = {"corner.mp4": (30.0, -50.0, 1.6)}     # behind and right, away from the wall (left in run 0)
VIEW = (-135.0, -22.0, 1.3)                    # ahead and to the left, low (the camera sits opposite its azimuth)


def camera(body, view=VIEW):
    import mujoco
    x, y, yaw = body.pose_world()
    c = mujoco.MjvCamera()
    c.type = mujoco.mjtCamera.mjCAMERA_FREE
    c.lookat[:] = (x, y, 0.06)
    c.azimuth = math.degrees(yaw) + view[0]
    c.elevation, c.distance = view[1], view[2]
    return c


def render(out_dir: Path, clip) -> Path:
    import mujoco
    d1 = _b1_drive()
    name, key, args, text = clip
    state = {}
    plain_build = runs.build

    def build(*a, **k):
        k["visuals"], k["render_size"] = True, (W, H)
        b = plain_build(*a, **k)
        state["body"] = b
        state["rend"] = mujoco.Renderer(b.m, height=H, width=W)
        opt = mujoco.MjvOption()
        opt.geomgroup[:] = 0
        for g in (0, 1, 2):
            opt.geomgroup[g] = 1
        state["opt"] = opt
        return b
    plain_drive = runs.drive
    path = out_dir / name
    with d1.video_pipe(path, W, H, FPS) as write:
        def frame(body, extra=""):
            r = state["rend"]
            r.update_scene(body.d, camera=camera(body, VIEWS.get(name, VIEW)), scene_option=state["opt"])
            write(d1.label(r.render(), [f"3.329.C  {text}", f"t {body.time:5.2f} s{extra}",
                                         "every scene value a [PLACEHOLDER] until D"]))

        def drive(body, probe, v_l, v_r, until, t_max):
            r = body.geo.wheel_r
            body.set_wheel_velocity(v_l / r, v_r / r)
            t0 = body.time
            per = max(1, int(round(1.0 / FPS / body.m.opt.timestep)))
            k = 0
            while body.time - t0 < t_max - 1e-9:
                body.advance_steps(10, probe)
                k += 10
                if k >= per:
                    k -= per
                    frame(body)
                if until is not None and until(body, probe):
                    return True
            return False
        runs.build, runs.drive = build, drive
        try:
            row = runs.RUNNERS[key](*args)
        finally:
            runs.build, runs.drive = plain_build, plain_drive
        body = state["body"]
        for _ in range(FPS):                     # a second's hold on the end
            frame(body, "  (end)")
    rec = recorded_row(key, row)
    diff = [k for k, v in rec.items() if k != "placement" and not _close(row.get(k), v)]
    if diff:
        path.unlink(missing_ok=True)
        raise SystemExit(f"{name}: the re-run differs from its recorded row in {diff}: re-run runs.py first")
    print(name, {k: row.get(k) for k in ("outcome", "response", "slip", "touched_step", "completed")})
    return path


def _close(a, b) -> bool:
    if isinstance(a, float) and isinstance(b, float):
        return math.isclose(a, b, rel_tol=1e-3, abs_tol=1e-4)
    return a == b


ID_KEYS = {"c3": ("edge", "height_m", "angle_deg", "speed_m_s", "i"), "c2": ("speed_m_s", "i"),
           "shag": ("floor", "test", "angle_deg", "speed_m_s", "i"), "corner": ("speed_m_s", "i")}


def recorded_row(key, row) -> dict:
    """The committed record's row the clip re-ran (review: a video is a
    re-simulated row, so it is checked against the record it claims)."""
    import json
    rows = json.loads((runs.RESULTS / runs.FILES[key]).read_text())["rows"]
    ids = ID_KEYS[key]
    hit = [r for r in rows if all(r[k] == row[k] for k in ids)]
    if len(hit) != 1:
        raise SystemExit(f"{key}: {len(hit)} recorded rows match {[row[k] for k in ids]}")
    return hit[0]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(HERE / "out"))
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    import json
    stamp = runs.provenance()
    commits = {json.loads((runs.RESULTS / f).read_text())["_commit"] for f in runs.FILES.values()}
    if commits != {stamp["_commit"]} or stamp["_commit"].endswith("+dirty"):
        raise SystemExit(f"render from the records' clean commit {commits}, not {stamp['_commit']}")
    for clip in CLIPS:
        render(out, clip)
    # The sidecar upload.py checks: the commit the clips were rendered at.
    (out / "videos.json").write_text(json.dumps({"_commit": stamp["_commit"],
                                                 "videos": [c[0] for c in CLIPS]}, indent=1) + "\n")


if __name__ == "__main__":
    main()
