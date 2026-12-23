# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""Shared by 3.399.C's scripts: a simulator robot server and autopilot on this
section's ports (`eval "$(python tools/plan_section.py env)"`), with a dummy
code, and the page before C served from git by the page's own network."""
import contextlib
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlparse

import httpx

ROOT = pathlib.Path(__file__).resolve().parents[3]
CODE = "dummy-code-1234"
BEFORE = "8b70959e0"        # dev before C; its web-twin/ is eda85b5b3's
RP, BP = os.environ["PICAR_ROBOT_PORT"], os.environ["PICAR_BRAIN_PORT"]
ROBOT, BRAIN = f"http://127.0.0.1:{RP}", f"http://127.0.0.1:{BP}"
HDR = {"x-app-secret": CODE}


def _up(module, port, env, cwd):
    p = subprocess.Popen([sys.executable, "-m", "uvicorn", module, "--port", port,
                          "--log-level", "warning"], cwd=cwd, env=env)
    for _ in range(300):
        with contextlib.suppress(httpx.HTTPError):
            if httpx.get(f"http://127.0.0.1:{port}/health", timeout=1).status_code == 200:
                return p
        time.sleep(0.2)
    p.terminate()
    raise SystemExit(f"{module} did not start")


@contextlib.contextmanager
def stack(**sim_env):
    """Robot and autopilot; yields {"brain": process} so a script can end it."""
    with tempfile.TemporaryDirectory(prefix="twin-3399c-") as cwd:
        env = {**os.environ, "PYTHONPATH": str(ROOT), "APP_SHARED_SECRET": CODE,
               "ROBOT_URL": ROBOT, "VISION_URL": "http://127.0.0.1:9",
               "VISION_SHARED_SECRET": "", "INTERVENTION_DIR": cwd, **sim_env}
        procs = {"robot": _up("robot.server:app", RP, env, cwd),
                 "brain": _up("control.brain_server:app", BP, env, cwd)}
        try:
            yield procs
        finally:
            with contextlib.suppress(httpx.HTTPError):
                httpx.post(BRAIN + "/mission/stop", headers=HDR, timeout=5)
            for p in procs.values():
                if p.poll() is None:
                    p.terminate()
                    p.wait(timeout=15)


def end_brain(procs):
    procs["brain"].terminate()
    procs["brain"].wait(timeout=15)


_OLD = {}


def old_file(path):
    if path not in _OLD:
        r = subprocess.run(["git", "show", f"{BEFORE}:{path}"], cwd=ROOT, capture_output=True)
        _OLD[path] = r.stdout if r.returncode == 0 else None
    return _OLD[path]


def serve_before(page):
    """The robot serves web-twin/ at its root: answer those paths from BEFORE."""
    def handler(route):
        path = urlparse(route.request.url).path.lstrip("/") or "index.html"
        body = old_file("web-twin/" + path)
        if body is None:
            return route.continue_()
        ctype = ("text/html" if path.endswith(".html") else "text/css" if path.endswith(".css")
                 else "application/javascript")
        route.fulfill(status=200, body=body, content_type=ctype)
    page.route(ROBOT + "/**", handler)
    page.route(ROBOT + "/", handler)


# A page the page's network fulfills has no address space of its own, so
# Chromium's local network checks refuse its calls to 127.0.0.1. The before
# and after pages run in the same browser, with these checks off for both.
CHROMIUM_ARGS = ["--disable-features=LocalNetworkAccessChecks,BlockInsecurePrivateNetworkRequests,"
                 "PrivateNetworkAccessSendPreflights,PrivateNetworkAccessRespectPreflightResults"]


def launch(p):
    return p.chromium.launch(args=CHROMIUM_ARGS)


def open_page(browser, *, which, w=430, h=740, scheme="light", engineer=False, tab="home"):
    ctx = browser.new_context(viewport={"width": w, "height": h}, device_scale_factor=2,
                              color_scheme=scheme)
    seed = {"vp_active_tab": tab, "vp_debug_readouts": "1" if engineer else "0",
            "vp_server_url": ROBOT, "vp_cfg_server_secret": CODE,
            "vp_brain_url": BRAIN, "vp_cfg_brain_secret": CODE, "vp_theme": scheme}
    ctx.add_init_script("(() => { const s = %s; for (const k in s) localStorage.setItem(k, s[k]); })()"
                        % json.dumps(seed))
    page = ctx.new_page()
    if which == "before":
        serve_before(page)
    page.goto(ROBOT, wait_until="load")
    page.wait_for_function("() => !!document.body.dataset.tab")
    return page


def start_search(page, target="red backpack"):
    page.fill("#brain-target", target)
    page.wait_for_function("() => !document.getElementById('btn-brain-mission').disabled", timeout=20000)
    page.click("#btn-brain-mission")
    page.wait_for_function("() => document.getElementById('btn-brain-mission').innerText === 'Stop'",
                           timeout=30000)


def drive_into_a_wall():
    for _ in range(80):
        r = httpx.post(ROBOT + "/action", json={"action": "FORWARD"},
                       headers={**HDR, "x-driver": "twin-dpad"}, timeout=10).json()
        if r.get("executed") is False and r.get("reason") == "safety_distance":
            return r.get("detail")
    raise SystemExit("the robot never met a wall")
