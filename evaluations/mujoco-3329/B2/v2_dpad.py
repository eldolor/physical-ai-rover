# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.329.B-2's V2: the twin's D-pad drives the MuJoCo body on a local robot
server, through the safety veto.

    python evaluations/mujoco-3329/B2/v2_dpad.py [--port 8000] [--shots DIR]

Starts `ROBOT_MODE=mujoco SIM_MAP=scaled_house uvicorn robot.server:app`,
opens the twin at a 390 px phone viewport (device scale 2) in Playwright's
Chromium, connects it in Settings, and on the Drive tab:
  1. holds Forward 2 s, then releases;
  2. holds Left 2 s, then releases;
  3. holds Forward until the wheels stop while it is still held (15 s at
     most) -- a stop by `robot/safety.py`, seen as `/health`'s last refusal.
Each step records the world's pose (`/world/pose`, the GridWorld that takes
MuJoCo's pose every advance), the odometry, and the pose 2 s after release
(the body coasts under a zero command). Screenshots: after step 1 and at the
wall. Writes results/v2.json. Met when steps 1 and 2 move the pose and step 3
ends stopped while held with a `safety_distance` refusal.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT))

PHONE = {"width": 390, "height": 844}
HOLD_S = 2.0
WALL_S = 15.0


def _get(url, path):
    return httpx.get(url + path, timeout=3).json()


def _pose(url):
    p = _get(url, "/world/pose")
    return {k: p.get(k) for k in ("x_m", "y_m", "heading_deg", "x", "y", "theta") if k in p} or p


def _moving(url):
    w = _get(url, "/wheels")
    return bool(w["left"]["velocity_rad_s"] or w["right"]["velocity_rad_s"])


def _wait_server(url, proc, limit=30.0):
    t0 = time.monotonic()
    while time.monotonic() - t0 < limit:
        if proc.poll() is not None:
            raise RuntimeError("the robot server exited")
        try:
            if httpx.get(url + "/health", timeout=1).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.2)
    raise RuntimeError("the robot server never answered /health")


def _centre(page, sel):
    box = page.locator(sel).bounding_box()
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2


def _hold(page, url, sel, seconds, until_stopped=False):
    x, y = _centre(page, sel)
    page.mouse.move(x, y)
    page.mouse.down()
    t0 = time.monotonic()
    stopped_while_held = False
    while time.monotonic() - t0 < seconds:
        page.wait_for_timeout(100)
        if until_stopped and time.monotonic() - t0 > 0.6 and not _moving(url):
            stopped_while_held = True
            break
    held = time.monotonic() - t0
    return held, stopped_while_held, (x, y)


def run(port: int, shots: Path) -> dict:
    from playwright.sync_api import sync_playwright
    url = f"http://127.0.0.1:{port}"
    env = dict(os.environ, ROBOT_MODE="mujoco", SIM_MAP="scaled_house", WORLD_MODE="sim")
    for k in ("APP_SHARED_SECRET", "ROBOT_DRIVE", "SIM_MOVERS"):
        env.pop(k, None)
    log = open(HERE / "results" / "v2-server.log", "w")
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "robot.server:app", "--port", str(port)],
                            cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
    out = {"url": url, "house": "scaled_house"}
    try:
        _wait_server(url, proc)
        health = _get(url, "/health")
        out["mode"] = health.get("mode")
        out["sim_map"] = health.get("sim_map")
        with sync_playwright() as p:
            b = p.chromium.launch()
            ctx = b.new_context(viewport=PHONE, device_scale_factor=2)
            ctx.add_init_script("(() => { try { localStorage.setItem('vp_active_tab', 'drive');"
                                " } catch (e) {} })();")
            page = ctx.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(url + "/", wait_until="load")
            page.click("#btn-settings")
            page.fill("#cfg-server-url", url)
            page.click("#btn-connect")
            page.click('.tab-btn[data-tab="drive"]')
            page.wait_for_function("() => !document.getElementById('btn-forward').disabled",
                                   timeout=10000)
            steps = []
            for name, sel, secs, wall in (("forward", "#btn-forward", HOLD_S, False),
                                          ("left", "#btn-left", HOLD_S, False),
                                          ("forward_to_wall", "#btn-forward", WALL_S, True)):
                pose0, odo0 = _pose(url), _get(url, "/odometry")
                started = time.monotonic()      # the server's `at` is the same system clock
                held, stopped, _ = _hold(page, url, sel, secs, until_stopped=wall)
                pose_release = _pose(url)
                refusal = (_get(url, "/health").get("last_refusal") or {})
                if wall:
                    page.wait_for_timeout(500)
                    shots.mkdir(parents=True, exist_ok=True)
                    page.eval_on_selector(".dpad", "d => d.scrollIntoView({block: 'center'})")
                    page.screenshot(path=str(shots / "v2-dpad-mujoco-wall-390.png"), full_page=True)
                page.mouse.up()
                page.wait_for_timeout(2000)
                pose_after, odo1 = _pose(url), _get(url, "/odometry")
                if name == "forward":
                    shots.mkdir(parents=True, exist_ok=True)
                    page.eval_on_selector(".dpad", "d => d.scrollIntoView({block: 'center'})")
                    page.screenshot(path=str(shots / "v2-dpad-mujoco-390.png"))
                steps.append({"step": name, "held_s": round(held, 2), "stopped_while_held": stopped,
                              "pose_before": pose0, "pose_at_release": pose_release,
                              "pose_2s_after_release": pose_after, "odometry_before": odo0,
                              "odometry_after": odo1, "last_refusal": refusal,
                              "refusal_in_this_step": (refusal.get("at") or 0) >= started})
            out["page_errors"] = errors
            b.close()
        out["steps"] = steps
        s1, s2, s3 = steps

        def moved(s):
            a, c = s["pose_before"], s["pose_2s_after_release"]
            return math.hypot(c["x_m"] - a["x_m"], c["y_m"] - a["y_m"])

        def turned(s):
            return abs((s["pose_2s_after_release"]["heading_deg"] - s["pose_before"]["heading_deg"]
                        + 540) % 360 - 180)
        out["forward_moved_m"] = round(moved(s1), 3)
        out["left_turned_deg"] = round(turned(s2), 1)
        out["left_encoder_turned_deg"] = round(abs((s2["odometry_after"]["heading_deg"]
                                                    - s2["odometry_before"]["heading_deg"] + 540)
                                                   % 360 - 180), 1)
        out["wall_stop_reason"] = (s3["last_refusal"].get("reason")
                                   if s3["refusal_in_this_step"] else None)
        out["wall_moved_m"] = round(moved(s3), 3)
        # Step 3 must travel, be stopped while held, and the stop must be a
        # refusal by the veto in THIS step (review: not a stale one).
        out["met"] = (out["forward_moved_m"] > 0.2 and out["left_turned_deg"] > 5
                      and out["wall_moved_m"] > 0.1 and s3["stopped_while_held"]
                      and out["wall_stop_reason"] == "safety_distance" and not out["page_errors"])
        return out
    finally:
        proc.terminate()
        try:
            proc.wait(10)
        except subprocess.TimeoutExpired:
            proc.kill()
        log.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--shots", default=str(HERE / "screenshots"))
    a = ap.parse_args()
    (HERE / "results").mkdir(exist_ok=True)
    sys.path.insert(0, str(HERE))
    from bars import provenance
    res = run(a.port, Path(a.shots))
    res.update(provenance())
    (HERE / "results" / "v2.json").write_text(json.dumps(res, indent=1) + "\n")
    print("v2", "met" if res["met"] else "NOT MET",
          {k: v for k, v in res.items() if k not in ("steps",)})


if __name__ == "__main__":
    main()
