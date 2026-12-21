# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""Phone-size screenshots of the Drive tab in operator view (3.398.B).

    eval "$(python tools/plan_section.py env)"
    python evaluations/one-connect-398/drive_shots.py before|after

Starts its own simulator robot server on this section's port and stops it.
`before` shoots Buttons and Joystick; `after` shoots the joystick, the
buttons under a faked `drive: ros`, and Engineer mode. Prints each part's
box against the tab bar.
"""
import json
import os
import sys
import tempfile

from playwright.sync_api import sync_playwright
from shots import OUT, ROOT, RP, up

SIZES = ((390, 664), (430, 740), (814, 380))
BOXES = """() => { const o = {}; for (const s of ['.tab-bar', '#fpv-canvas', '#world-map', '#joystick',
    '#btn-joystick-stop', '#map-inset', '#btn-forward', '#btn-left', '#btn-stop', '#btn-reverse', '#stop-bar']) {
    const e = document.querySelector(s), r = e && e.getBoundingClientRect();
    if (r && r.height) o[s] = [r.left, r.top, r.right, r.bottom].map(Math.round); }
  o.scrollWidth = document.documentElement.scrollWidth; return o; }"""


def ros(route):
    try:
        r = route.fetch()
    except Exception:          # the page is closing
        return
    h = r.json()
    h["drive"] = {**(h.get("drive") or {}), "mode": "ros"}
    route.fulfill(response=r, body=json.dumps(h))


def shoot(b, which, name, size, mode, engineer=False, fake_ros=False):
    ctx = b.new_context(viewport={"width": size[0], "height": size[1]}, device_scale_factor=2)
    ctx.add_init_script("localStorage.setItem('vp_active_tab','drive');"
                        "localStorage.setItem('vp_debug_readouts','%d');" % engineer)
    page = ctx.new_page()
    if fake_ros:
        page.route(f"http://127.0.0.1:{RP}/health", ros)
    page.goto(f"http://127.0.0.1:{RP}", wait_until="load")
    page.wait_for_timeout(5500)            # the connect toast fades
    if mode and page.locator(f'[data-drive-mode="{mode}"]').is_visible():
        page.click(f'[data-drive-mode="{mode}"]')
        page.wait_for_timeout(400)
    page.evaluate("window.scrollTo(0, 0)")
    print(which, name, size, page.evaluate(BOXES), flush=True)
    page.screenshot(path=OUT / f"{which}-drive-{name}-{size[0]}x{size[1]}.png")
    sel = "#joystick" if page.locator("#joystick").is_visible() else "#btn-left"
    if not engineer and not fake_ros:
        box = page.locator(sel).bounding_box()
        cx, cy = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        page.mouse.move(cx, cy)
        page.mouse.down()
        if sel == "#joystick":
            page.mouse.move(cx - 0.9 * box["width"] / 2, cy, steps=3)
        page.wait_for_timeout(1500)
        print("  held", page.evaluate(BOXES), flush=True)
        page.screenshot(path=OUT / f"{which}-drive-{name}-held-{size[0]}x{size[1]}.png")
        page.mouse.up()
    ctx.close()


def main(which):
    with tempfile.TemporaryDirectory() as cwd:
        srv = up("robot.server:app", RP, {**os.environ, "PYTHONPATH": str(ROOT)}, cwd)
        try:
            with sync_playwright() as p:
                b = p.chromium.launch()
                for size in SIZES:
                    if which == "before":
                        shoot(b, which, "buttons", size, "buttons")
                        shoot(b, which, "joystick", size, "joystick")
                    else:
                        shoot(b, which, "joystick", size, None)
                        shoot(b, which, "buttons-ros", size, None, fake_ros=True)
                        shoot(b, which, "engineer", size, "buttons", engineer=True)
                b.close()
        finally:
            srv.terminate()
            srv.wait(timeout=15)


if __name__ == "__main__":
    main(sys.argv[1])
