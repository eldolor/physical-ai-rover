# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.436 bar 10: one `frontier` mission over HTTP, both servers, on the config as it would ship at LINE.

    eval "$(python tools/plan_section.py env)"
    python evaluations/boxed-in-longer-line-3436/live3436.py LINE I OUT.json

3.432's `live.py` on `judge` start I, 5 cm. The config is `config/robot.yaml` with `boxed_in_s: LINE` and nothing else
changed, given to both servers by ROBOT_CONFIG_PATH.
"""
import contextlib
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
OLD = HERE.parent / "boxed-in-search-3432"
sys.path[:0] = [str(ROOT), str(OLD)]
import httpx  # noqa: E402

from live import BP, BRAIN, ROBOT, RP, up  # noqa: E402

GAIN_M, TARGET = 0.05, "red backpack"


def main(line, i, out):
    r = json.loads((HERE / "starts.json").read_text())["judge"][int(i)]
    env = {k: v for k, v in os.environ.items() if k not in ("APP_SHARED_SECRET", "LOCAL_SECRET")}
    with tempfile.TemporaryDirectory(prefix="boxed-3436-") as cwd:
        text, n = re.subn(r"(?m)^  boxed_in_s: .*$", f"  boxed_in_s: {float(line)}", (ROOT / "config/robot.yaml").read_text())
        assert n == 1
        config = Path(cwd) / "robot.yaml"
        config.write_text(text)
        env.update(PYTHONPATH=f"{ROOT}{os.pathsep}{OLD}", SIM_MAP=r["house"], ROBOT_URL=ROBOT, ROBOT_CONFIG_PATH=str(config),
                   SIM_START=",".join(map(str, r["start"])), VISION_URL="http://127.0.0.1:9", INTERVENTION_DIR=cwd)
        procs = []
        try:
            procs.append(up("start_server:app", RP, env, cwd))
            procs.append(up("control.brain_server:app", BP, env, cwd))
            httpx.post(BRAIN + "/mission/start", timeout=30, json={"target_object": TARGET, "policy": "frontier"}).raise_for_status()
            began = moved = time.monotonic()
            base, s = 0.0, {"running": True}
            while s["running"] and time.monotonic() - began < 1300:
                time.sleep(0.25)
                d = httpx.get(ROBOT + "/odometry", timeout=5).json()["distance_m"]
                if d - base >= GAIN_M:
                    base, moved = d, time.monotonic()
                s = httpx.get(BRAIN + "/mission/status", timeout=5).json()
            end = time.monotonic()
            got = {"i": int(i), **r, "line": float(line), "running": s["running"], "outcome": s["outcome"],
                   "end_reason": s.get("end_reason"), "steps": s.get("step"), "metres": round(base, 3),
                   "wall_s": round(end - began, 1), "since_last_gain_s": round(end - moved, 1)}
        finally:
            for p in procs:
                p.terminate()
            for p in procs:
                with contextlib.suppress(Exception):
                    p.wait(timeout=15)
    Path(out).write_text(json.dumps(got, indent=1) + "\n")
    print(json.dumps(got))


if __name__ == "__main__":
    main(*sys.argv[1:])
