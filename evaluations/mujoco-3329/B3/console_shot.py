# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.329.B-3: a 390 px screenshot of the admin console's Evaluations tab
listing B-3's page, records and video from the real bucket.

    python evaluations/mujoco-3329/B3/console_shot.py

`control/admin_server.py` run locally against the recordings bucket (as
B-2's was), the Lab page in Chromium at 390 x 844, device scale 2. The
listing and its links are the bucket's; walks, models, stats and metrics are
stubbed (no walks secret here), as `tests/test_ui_lab.py` stubs them. Writes
`screenshots/eval-tab-3329-b3.png` (B-3's folders listed) and
`eval-tab-3329-b3-video.png` (the video playing).
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(HERE))
from upload import BUCKET  # noqa: E402

FOLDER = "mujoco-3329/B3"
SHOTS = HERE / "screenshots"


def _port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def main():
    from playwright.sync_api import sync_playwright
    SHOTS.mkdir(exist_ok=True)
    port = _port()
    env = dict(os.environ, RECORDING_BACKEND="s3", RECORDING_BUCKET=BUCKET)
    env.pop("APP_SHARED_SECRET", None)
    srv = subprocess.Popen([sys.executable, "-m", "uvicorn", "control.admin_server:app",
                            "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
                           cwd=ROOT, env=env)
    url = f"http://127.0.0.1:{port}"
    try:
        for _ in range(60):
            try:
                if httpx.get(url + "/health", timeout=1).status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            time.sleep(0.5)
        listing = httpx.get(url + "/recording/evaluations", timeout=60).json()
        keys = sorted(o["key"] for o in listing["objects"] if f"/{FOLDER}/" in o["key"])
        print("listed:", keys)

        def stub(body):
            return lambda route: route.fulfill(status=200, content_type="application/json",
                                               body=json.dumps(body))

        with sync_playwright() as p:
            b = p.chromium.launch()
            ctx = b.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2)
            ctx.add_init_script('localStorage.setItem("vp_admin_secret", "unused")')
            page = ctx.new_page()
            page.route("**/recording/models", stub({"models": []}))
            page.route("**/recording/walks", stub({"walks": []}))
            page.route("**/recording/summary", stub({}))
            page.route("**/stats", stub({"walks": 0, "frames": 0, "bytes": 0}))
            page.route("**/estimate*", stub({}))
            page.route("**/metrics/summary*", stub({}))
            page.goto(url + "/admin#evaluations")
            folder = page.locator(".ev-folder", has=page.locator(".ev-folder-name", has_text=FOLDER)).first
            folder.wait_for(timeout=30000)
            folder.locator("summary").first.click()
            page.wait_for_timeout(500)
            folder.scroll_into_view_if_needed()
            page.screenshot(path=str(SHOTS / "eval-tab-3329-b3.png"))
            vids = page.locator(".ev-folder", has=page.locator(".ev-folder-name",
                                                                has_text=FOLDER + "/videos")).first
            if not vids.count():
                raise SystemExit(f"no {FOLDER}/videos folder listed: upload the video first")
            vids.locator("summary").first.click()
            vids.get_by_role("button", name="Play").first.click()
            page.locator(".ev-view video").first.wait_for(timeout=30000)
            page.wait_for_timeout(3000)
            page.locator(".ev-view video").first.scroll_into_view_if_needed()
            page.screenshot(path=str(SHOTS / "eval-tab-3329-b3-video.png"))
            b.close()
    finally:
        srv.terminate()
        srv.wait(timeout=20)
    print("screenshots in", SHOTS)


if __name__ == "__main__":
    main()
