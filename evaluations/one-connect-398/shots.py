# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""Phone-size screenshots of Settings and the first-run card (3.398).

    eval "$(python tools/plan_section.py env)"
    python evaluations/one-connect-398/shots.py before|after

Starts its own simulator robot server and brain on this section's ports, with
a dummy access code, and stops them. `localhost` is the page's host and
127.0.0.1 the robot's, so the page is one the robot did not serve.
"""
import os
import pathlib
import subprocess
import sys
import tempfile
import time

import httpx
from playwright.sync_api import sync_playwright

ROOT = pathlib.Path(__file__).resolve().parents[2]
OUT = pathlib.Path(__file__).resolve().parent
CODE = "dummy-code-1234"
RP, BP = os.environ["PICAR_ROBOT_PORT"], os.environ["PICAR_BRAIN_PORT"]


def up(module, port, env, cwd):
    p = subprocess.Popen([sys.executable, "-m", "uvicorn", module, "--port", port,
                          "--log-level", "warning"], cwd=cwd, env=env)
    for _ in range(300):
        try:
            if httpx.get(f"http://127.0.0.1:{port}/health", timeout=1).status_code == 200:
                return p
        except httpx.HTTPError:
            time.sleep(0.2)
    p.terminate()
    raise SystemExit(f"{module} did not start")


def main(which):
    procs = []
    with tempfile.TemporaryDirectory() as cwd:
        env = {**os.environ, "PYTHONPATH": str(ROOT), "APP_SHARED_SECRET": CODE,
               "ROBOT_URL": f"http://127.0.0.1:{RP}", "VISION_URL": "http://127.0.0.1:9",
               "VISION_SHARED_SECRET": "", "INTERVENTION_DIR": cwd}
        try:
            procs.append(up("robot.server:app", RP, env, cwd))
            procs.append(up("control.brain_server:app", BP, env, cwd))
            with sync_playwright() as p:
                b = p.chromium.launch()
                shoot(b, which)
                b.close()
        finally:
            for pr in procs:
                pr.terminate()
                pr.wait(timeout=15)


def shoot(b, which):
    def page_(seed):
        ctx = b.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2)
        ctx.add_init_script("(() => { const s = %s; for (const k in s)"
                            " if (!localStorage.getItem(k)) localStorage.setItem(k, s[k]); })()" % seed)
        page = ctx.new_page()
        # The guessed autopilot is the robot's host on :8001; this section's is on BP.
        def to_brain(route):
            try:
                route.fulfill(response=route.fetch(
                    url=route.request.url.replace(":8001", f":{BP}")))
            except Exception:
                pass
        page.route("http://127.0.0.1:8001/**", to_brain)
        return page

    def snap(page, name, full=True):
        page.wait_for_timeout(400)
        page.screenshot(path=OUT / f"{which}-{name}.png", full_page=full)

    robot = f"http://127.0.0.1:{RP}"
    page = page_("{}")
    page.goto(f"http://localhost:{RP}/", wait_until="load")
    page.wait_for_timeout(1200)
    snap(page, "first-run", full=False)
    page.fill("#wiz-robot-url", robot)
    page.fill("#wiz-robot-secret", CODE)
    page.click("#btn-wiz-connect")
    page.wait_for_timeout(3000)
    snap(page, "first-run-one-tap", full=False)
    page = page_("{vp_active_tab: 'settings', vp_server_url: '%s'}" % robot)
    page.goto(robot, wait_until="load")
    page.wait_for_timeout(1200)
    snap(page, "settings")
    page.fill("#cfg-server-url", robot)
    page.fill("#cfg-server-secret", CODE)
    page.click("#btn-connect")
    page.wait_for_timeout(6000)
    snap(page, "settings-one-tap", full=False)
    if page.locator("#connection-advanced").count():
        page.click("#connection-advanced > summary")
        snap(page, "settings-advanced")


if __name__ == "__main__":
    main(sys.argv[1])
