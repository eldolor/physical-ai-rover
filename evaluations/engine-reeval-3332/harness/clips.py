# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.332.R1 (3.340.D): the clips the user views in the console's Evaluations
tab: H1, H3, H8, G and one forced-contact recovery, per engine variant.

    python3 clips.py <engine> [--variant V] [--clips h1,h3,...] [--out DIR]
                     [--pivot results/<engine>/pivot.json] [--allow-dirty] [--list]

One clip is one case of one scene, run through the engine's adapter with
`render=True`, the camera following the Rover (`common.camera`), piped to
H.264 `yuv420p` faststart by `common.video_pipe` (960x540, 30 fps, 3.332).
The case is named in the file name:

    <out>/<engine>-<variant>-<clip>-<scene>-<case>-v<speed>-s<seed>.mp4

so `videos.md` (written by `upload.py`) carries it through the key. The run
is the harness's forced-contact run (protocol.phase2: avoidance off, drive at
the hurdle), not a sweep: it renders, it judges nothing and writes no record.
A clip is not a record; the records come from the sweep. The point is the
first plausible point of `--pivot` (a pivot record), else the nominal point;
the choice is printed. Videos are never committed (`upload.py` refuses a
tracked one); render from the commit the engine's records ran from, which
this prints with the adapter's source hash.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import common as C            # noqa: E402
import protocol as PR         # noqa: E402
import scenes as S            # noqa: E402

# clip -> (scene, case selector, mode, speed m/s, why this case)
CLIPS = {
    "h1": ("H1", {"kind": "step", "height": 0.012, "top": "hardwood", "angle_deg": 0.0}, "forward", 0.2,
           "the 12 mm hardwood edge, the bar's own height, head on"),
    "h3": ("H3", {"kind": "board", "floor": "hardwood", "tilt": "overhang"}, "forward", 0.2,
           "the overhanging board on hardwood: the stall case"),
    "h8": ("H8", {"kind": "legs"}, "forward", 0.2,
           "the table legs: the wedge case"),
    "g": ("G", {"floor": "polished_hardwood", "curtains": True}, "forward", 0.2,
          "glare: the polished floor with the curtains and lights"),
    "recovery": ("H1", {"kind": "step", "height": 0.02, "top": "hardwood", "angle_deg": 0.0}, "recovery", 0.2,
                 "forced contact with the 20 mm edge, then E3's 0.3 m reverse retrace"),
}
MAX_S = 25.0                  # a clip never runs longer than this (sim seconds)
SEED = 0


class ClipError(Exception):
    """A clip that cannot be made: the adapter cannot render, the scene lacks the case."""


def pick_point(pivot: Path | None) -> tuple[dict, str]:
    """The first pivot-plausible point of a pivot record, else the nominal one."""
    if pivot is not None:
        doc = json.loads(Path(pivot).read_text())
        for pt in doc.get("points", []):
            if pt.get("plausible"):
                return pt["point"], f"{pt.get('id')} (first plausible point of {Path(pivot).name})"
        raise ClipError(f"{pivot}: no pivot-plausible point")
    pt = C.nominal_point(PR.P)
    return pt, f"{C.point_id(pt)} (the nominal point; no pivot record given)"


def case_id(clip: str, scene: str, case: dict, speed: float, seed: int) -> str:
    c = "-".join(str(v) for v in case.values()).replace(".", "p").replace(" ", "")
    return f"{clip}-{scene}-{c}-v{speed:g}-s{seed}"


def find_case(scene: str, want: dict) -> dict:
    hit = [c for c in S.cases(scene, PR.P) if all(c.get(k) == v for k, v in want.items())]
    if len(hit) != 1:
        raise ClipError(f"{scene}: {len(hit)} cases match {want}")
    return hit[0]


def render_clip(Sim, variant: str, clip: str, point: dict, out_dir: Path, engine: str) -> tuple[Path, dict]:
    """Render one clip; -> (path, facts). Leaves no file on failure."""
    for what, val in (("engine", engine), ("variant", variant)):
        if not re.fullmatch(r"[A-Za-z0-9_-]+", val or ""):
            raise ClipError(f"{what} {val!r}: only letters, digits, _ and - (it becomes a file name and a key)")
    if clip not in CLIPS:
        raise ClipError(f"unknown clip {clip!r}; known: {', '.join(CLIPS)}")
    if not getattr(Sim, "CAN_RENDER", False):
        raise ClipError(f"{engine}: the adapter cannot render (CAN_RENDER is False)")
    scene_name, want, mode, speed, why = CLIPS[clip]
    case = find_case(scene_name, want)
    scene = S.build(scene_name, PR.P, point, case)
    cid = case_id(clip, scene_name, case, speed, SEED)
    path = out_dir / f"{engine}-{variant}-{cid}.mp4"
    dur = PR._duration(scene, speed)
    if dur > MAX_S:
        raise ClipError(f"{clip}: the approach needs {dur:.0f} s at {speed} m/s, over the {MAX_S:.0f} s cap: "
                        "the clip would end before the hurdle")
    R = PR.P["render"]
    w, h, fps = R["width"], R["height"], R["fps"]
    pose = C.seed_pose(SEED, *scene.start, P=PR.P)
    run = PR.Run(Sim, scene, point, variant, SEED, pose=pose, render=True)
    frames = 0
    try:
        with C.video_pipe(path, w, h, fps) as write:
            state = {"next": None}

            def shoot(rn):                       # one frame per 1/fps of sim time; never stops the run
                nonlocal frames
                if state["next"] is None or rn.sim.time >= state["next"] - 1e-9:
                    c = rn.sim.chassis()
                    write(rn.sim.render(C.camera(PR.P, (c["x"], c["y"], c["z"]))))
                    frames += 1
                    state["next"] = (state["next"] if state["next"] is not None else rn.sim.time) + 1.0 / fps
                return True

            run.drive(0.0)
            run.run_for(PR.SETTLE_S, shoot)
            run.drive(speed)
            if mode == "recovery":
                # forced contact as phase 2 does it: drive until the first contact with a scene body,
                # push on for a moment (the stall), then E3's retrace
                names = {b.name for b in scene.bodies}
                t_go = run.sim.time

                def until_touch(rn):
                    shoot(rn)
                    return not any(b in names and t >= t_go for b, (t, _) in rn.rec.first.items())
                run.run_for(dur, until_touch)
                if not any(b in names and t >= t_go for b, (t, _) in run.rec.first.items()):
                    raise ClipError(f"{clip}: the Rover never touched the hurdle in {dur:.0f} s: "
                                    "no forced contact to recover from")
                run.run_for(1.5, shoot)
                run.drive(-PR.RUNS["retrace_speed"])
                run.run_for(PR.RUNS["retrace"] / PR.RUNS["retrace_speed"], shoot)
                run.drive(0.0)
                run.run_for(1.0, shoot)
            else:
                run.run_for(dur, shoot)
    except BaseException:
        try:
            run.close()
        except Exception:        # never let a close failure hide the render's own error
            pass
        raise
    else:
        run.close()
    return path, {"clip": clip, "case_id": cid, "scene": scene_name, "case": case, "speed": speed,
                  "seed": SEED, "why": why, "frames": frames, "seconds": frames / fps}


REPO = HERE.parents[2]
VIDEOS_DIR = "evaluations/engine-reeval-3332/R1/videos"      # never committed: not part of "dirty"


def git(*args: str) -> str:
    r = subprocess.run(["git", *args], cwd=REPO, capture_output=True, text=True, timeout=30)
    if r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {r.stderr.strip()[:200]}")
    return r.stdout.strip()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("engine")
    ap.add_argument("--variant", default="default")
    ap.add_argument("--clips", default=",".join(CLIPS))
    ap.add_argument("--out", type=Path, default=None, help="default: R1/videos/<engine>/")
    ap.add_argument("--pivot", type=Path, default=None)
    ap.add_argument("--allow-dirty", action="store_true")
    ap.add_argument("--list", action="store_true", help="print the clips and their cases, render nothing")
    a = ap.parse_args(argv)
    if a.list:
        for k, (sc, want, mode, sp, why) in CLIPS.items():
            print(f"{k}: {sc} {want} {mode} at {sp} m/s: {why}")
        return 0
    dirty = git("status", "--porcelain", "--", "evaluations", f":(exclude){VIDEOS_DIR}")
    if dirty and not a.allow_dirty:
        print("refused: evaluations/ has uncommitted changes, so videos.md could not name the commit "
              "that rendered them (--allow-dirty to render anyway):\n" + dirty, file=sys.stderr)
        return 2
    out = a.out or (HERE.parent / "R1" / "videos" / a.engine)
    Sim = PR.load(a.engine)
    point, ptxt = pick_point(a.pivot)
    print(f"commit {git('rev-parse', '--short=12', 'HEAD')}{'+dirty' if dirty else ''}; "
          f"adapter {PR.adapter_hash(Sim)}; variant {a.variant}; point {ptxt}")
    bad = 0
    for clip in [c for c in a.clips.split(",") if c]:
        try:
            path, f = render_clip(Sim, a.variant, clip, point, out, a.engine)
            print(f"{clip}: {path}  ({f['seconds']:.1f} s, {f['frames']} frames; case {f['case_id']}: {f['why']})")
        except ClipError as e:
            bad += 1
            print(f"{clip}: NOT RENDERED: {e}", file=sys.stderr)
        except Exception as e:     # one engine failure must not hide the other clips
            bad += 1
            print(f"{clip}: NOT RENDERED: {type(e).__name__}: {str(e)[:300]}", file=sys.stderr)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
