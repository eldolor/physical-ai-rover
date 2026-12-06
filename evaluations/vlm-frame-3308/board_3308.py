# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/vlm-frame-3308/board_3308.py

3.308.A on the board, from the desktop:

    python evaluations/vlm-frame-3308/board_3308.py a2 [--wait] [--sha REV] [--render 1280x720]
    python evaluations/vlm-frame-3308/board_3308.py score <a2-out>
    python evaluations/vlm-frame-3308/board_3308.py a1 [--wait] [--sha REV] [--render 1280x720]

`a2` is 3.272's `board_3272.py lat` (the exclusive desktop lock, the board
lock, 3.136's `board_run`: snapshot, this commit at ~/bench-3308, the twin's
units stopped, restore and the as-found check) around `lat_a2.sh`, with
SIM_RENDER exported. `a1` is 3.136's `run.py steady` (its full stack and its
P8, 3.78's 299 frames) with SIM_RENDER set for the stack and A1_RESIZE for
the bench's frames, so the shim resizes each frame to 1280x720. `score`
adds the render-time readings to 3.272's summary.
"""

from __future__ import annotations

import argparse
import gzip
import json
import shlex
import statistics
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
LAT_DIR = HERE.parent / "jetson-perf-3136"
L3272 = HERE.parent / "vlm-latency-3272"
sys.path.insert(0, str(LAT_DIR))
sys.path.insert(0, str(L3272))
sys.path.insert(0, str(HERE))

import boardrun as br  # noqa: E402

PY = sys.executable
BENCH = "bench-3308"
LAT_ARGS = ("--p7", "20", "--p6", "0", "--p5", "0")
TICK_S = 0.25


def _pct(xs, p):
    xs = sorted(xs)
    if not xs:
        return None
    k = (len(xs) - 1) * p / 100
    lo, hi = int(k), min(int(k) + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def render_times(board: Path) -> dict:
    """A3's render reading: every `get_camera_frame` the sim's processes
    served in the run (`lat_shim.jsonl.render`, per stack), in seconds."""
    ts, shapes = [], {}
    for p in sorted(board.glob("s[0-9][0-9][0-9]/lat_shim.jsonl.render")):
        for line in p.read_text().splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if not r.get("render"):
                continue
            ts.append(r["t1"] - r["t0"])
            shapes[f"{r['w']}x{r['h']}"] = shapes.get(f"{r['w']}x{r['h']}", 0) + 1
    return {"n": len(ts), "sizes": shapes, "p50_s": _pct(ts, 50), "p90_s": _pct(ts, 90),
            "p99_s": _pct(ts, 99), "max_s": max(ts, default=None),
            "over_tick": sum(1 for t in ts if t > TICK_S), "tick_s": TICK_S}


def summarise(out: Path, rec: dict) -> dict:
    import board_3272
    summary = board_3272.summarise(out, rec)
    summary["render"] = render_times(out / "board")
    (out / "summary.json").write_text(json.dumps(summary, indent=1))
    return summary


def frame640_env(a) -> str:
    """3.308.B: the brain's `tier_local_frame_640` on for the stack."""
    return "TIER_LOCAL_FRAME_640=true " if getattr(a, "frame640", False) else ""


def a2_inner(a) -> int:
    from run import board_run
    out = Path(a.out)
    args = " ".join(shlex.quote(x) for x in LAT_ARGS)
    rec = board_run("b2a2-3308" if a.frame640 else "a2-3308", f"{frame640_env(a)}SIM_RENDER={shlex.quote(a.render)} bash evaluations/vlm-frame-3308/lat_a2.sh $OUT {args}",
                    out, sha=a.sha, allow_sudo=True, stop_twin=True, bench_dir=BENCH)
    rec["desktop_lock"] = "exclusive"
    (out / "record.json").write_text(json.dumps(rec, indent=1))
    summary = summarise(out, rec)
    print(json.dumps({k: v for k, v in summary.items() if k != "validity"}, indent=1)[:6000])
    return 0 if rec.get("cmd_exit") == 0 and rec.get("left_as_found") else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("a2", "_a2", "a1"):
        t = sub.add_parser(name)
        t.add_argument("--sha", default="HEAD")
        t.add_argument("--out", default=None)
        t.add_argument("--render", default="1280x720")
        t.add_argument("--wait", action="store_true", help="wait for the desktop lock")
        t.add_argument("--frame640", action="store_true",
                       help="3.308.B: tier_local_frame_640 on (the brain's client sends a 640x480-area copy)")
    sc = sub.add_parser("score")
    sc.add_argument("out")
    a = ap.parse_args(argv)
    if a.cmd in ("a2", "a1"):
        sha = subprocess.run(["git", "rev-parse", a.sha], cwd=ROOT, capture_output=True, text=True,
                             check=True).stdout.strip()
        stamp = time.strftime("%Y%m%d-%H%M")
        out = a.out or str(HERE / "board" / f"{a.cmd}{'-640' if a.frame640 else ''}-{stamp}")
    if a.cmd == "a2":
        return br.locked([PY, str(Path(__file__).resolve()), "_a2", "--sha", sha, "--out", out,
                          "--render", a.render,
                          *(["--frame640"] if a.frame640 else [])], "3.308 A2", desktop_mode="exclusive",
                         desktop_wait=a.wait)
    if a.cmd == "_a2":
        return a2_inner(a)
    if a.cmd == "a1":
        env = ["--env", f"SIM_RENDER={a.render}", "--env", f"A1_RESIZE={a.render}",
               "--env", f"PYTHONPATH=evaluations/vlm-frame-3308/shim",
               *(["--env", "TIER_LOCAL_FRAME_640=true", "--env", "A1_VLM_COPY=1"] if a.frame640 else [])]
        return subprocess.call([PY, str(LAT_DIR / "run.py"), "steady", "--sha", sha, "--label", "b2a1-3308" if a.frame640 else "a1-3308",
                                "--out", out, *(["--wait"] if a.wait else []), *env], cwd=ROOT)
    out = Path(a.out)
    rec = json.loads((out / "record.json").read_text()) if (out / "record.json").exists() else {}
    print(json.dumps(summarise(out, rec), indent=1)[:12000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
