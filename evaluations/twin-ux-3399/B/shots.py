# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""Home's card in each state, at phone sizes, light and dark (3.399.B).

    eval "$(python tools/plan_section.py env)"
    python tools/desktop_lock.py shared --why "3.399.B" -- \
        python evaluations/twin-ux-3399/B/shots.py before|after [state ...]

Starts its own simulator robot server and brain on this section's ports, with
a dummy access code, and stops them. Writes `<which>-<state>-<size>-<theme>.png`
here and prints, for each state, the card's words, whether Start is off and
any jargon in Home's visible text (standard mode).
"""
import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import time

import httpx
from playwright.sync_api import sync_playwright

ROOT = pathlib.Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from tests.test_ui_operator_words import jargon_hits  # noqa: E402

_spec = importlib.util.spec_from_file_location("ux_measure", ROOT / "evaluations" / "ux-3132" / "measure.py")
M = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(M)
AXE = M.axe_source()        # the cached copy; never fetched here unless missing

OUT = pathlib.Path(__file__).resolve().parent
CODE = "dummy-code-1234"
RP, BP = os.environ["PICAR_ROBOT_PORT"], os.environ["PICAR_BRAIN_PORT"]
ROBOT, BRAIN, DEAD = f"http://127.0.0.1:{RP}", f"http://127.0.0.1:{BP}", "http://127.0.0.1:9"
SIZES = [(430, 740), (390, 664)]
STATES = ["ready", "wrong-code", "robot-unreachable", "autopilot-unreachable", "shut-down",
          "running", "survey", "camera-white", "camera-black"]
# Robot view's move and Guide me's caption over a flat scene (no camera here).
CAMERA = r"""(scene) => {
  const fs = document.getElementById('guide-fullscreen');
  fs.classList.add('active');
  fs.style.background = scene;
  document.getElementById('guidance-video').style.visibility = 'hidden';
  const b = document.getElementById('robot-action-badge');
  b.dataset.action = 'LEFT';
  document.getElementById('robot-action-verb').textContent = 'Turn left';
  document.getElementById('robot-action-target').textContent = 'red backpack visible, left';
  document.getElementById('guide-caption-text').textContent = 'Turn left a little';
  b.classList.add('visible');
}"""

VISIBLE = r"""() => {
  const out = [], vis = el => el && el.checkVisibility({checkOpacity: true, checkVisibilityCSS: true});
  for (const root of [document.querySelector('#tab-home'), document.querySelector('header'),
                      ...document.querySelectorAll('.toast, .stop-bar, [role=alert]')]) {
    if (!root) continue;
    const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    let n;
    while ((n = w.nextNode())) {
      const t = n.textContent.replace(/\s+/g, " ").trim(), p = n.parentElement;
      if (t && p && !["SCRIPT", "STYLE", "OPTION"].includes(p.tagName) && vis(p)) out.push(t);
    }
  }
  return out.join(" | ");
}"""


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


def seed_for(state):
    s = {"vp_active_tab": "home", "vp_debug_readouts": "0", "vp_server_url": ROBOT,
         "vp_cfg_server_secret": CODE, "vp_brain_url": BRAIN, "vp_cfg_brain_secret": CODE}
    if state == "wrong-code":
        s["vp_cfg_server_secret"] = s["vp_cfg_brain_secret"] = "dummy-wrong-0000"
    if state == "robot-unreachable":
        s["vp_server_url"] = DEAD
    if state == "autopilot-unreachable":
        s["vp_brain_url"] = DEAD
    return s


def card(page):
    return page.evaluate("""() => {
      const c = document.getElementById('mission-card'), b = document.getElementById('btn-brain-mission');
      const vis = el => !!el && el.checkVisibility();
      return {card: vis(c) ? c.innerText : null, start: b.innerText, start_off: b.disabled};
    }""")


def setup(page, state):
    if state == "shut-down":
        page.click("#btn-settings")
        page.click("#btn-shutdown")
        page.click("#btn-shutdown-yes")
        page.wait_for_timeout(4000)
        page.click("#tab-btn-home")
    elif state == "running":
        page.fill("#brain-target", "red backpack")
        page.wait_for_function("() => !document.getElementById('btn-brain-mission').disabled", timeout=15000)
        page.click("#btn-brain-mission")
        page.wait_for_function("() => document.getElementById('btn-brain-mission').innerText === 'Stop'",
                               timeout=20000)
    elif state.startswith("camera"):
        page.evaluate(CAMERA, "#FFFFFF" if state.endswith("white") else "#000000")
        page.wait_for_timeout(500)
        return
    elif state == "survey":
        page.select_option("#brain-job", "survey")
        page.wait_for_timeout(1500)
        if not page.locator("#btn-brain-mission").is_disabled():
            page.click("#btn-brain-mission")
            page.wait_for_timeout(2500)
    page.wait_for_timeout(1500)


def main(which, states):
    with tempfile.TemporaryDirectory() as cwd:
        env = {**os.environ, "PYTHONPATH": str(ROOT), "APP_SHARED_SECRET": CODE,
               "ROBOT_URL": ROBOT, "VISION_URL": "http://127.0.0.1:9",
               "VISION_SHARED_SECRET": "", "INTERVENTION_DIR": cwd}
        report = {}
        with sync_playwright() as p:
            b = p.chromium.launch()
            for state in states:
                for scheme in ("light", "dark"):
                    for w, h in SIZES:
                        # Fresh servers for each shot: a shut-down robot stays so.
                        procs = [up("robot.server:app", RP, env, cwd),
                                 up("control.brain_server:app", BP, env, cwd)]
                        try:
                            got = shoot(b, which, state, scheme, w, h)
                            if got:
                                report[state] = got
                        finally:
                            for pr in procs:
                                pr.terminate()
                                pr.wait(timeout=15)
            b.close()
        print(json.dumps(report, indent=1))


def shoot(b, which, state, scheme, w, h):
    got = None
    ctx = b.new_context(viewport={"width": w, "height": h}, device_scale_factor=2, color_scheme=scheme)
    ctx.add_init_script("(() => { const s = %s; for (const k in s) localStorage.setItem(k, s[k]);"
                        " localStorage.setItem('vp_theme', %s); })()"
                        % (json.dumps(seed_for(state)), json.dumps(scheme)))
    page = ctx.new_page()
    page.goto(ROBOT, wait_until="load")
    page.wait_for_function("() => !!document.body.dataset.tab")
    page.wait_for_timeout(3000)
    setup(page, state)
    page.screenshot(path=OUT / f"{which}-{state}-{w}x{h}-{scheme}.png")
    page.add_script_tag(content=AXE)
    axe = page.evaluate("""async (tags) => {
      const r = await axe.run(document, {runOnly: {type: 'tag', values: tags}, resultTypes: ['violations']});
      return r.violations.filter(v => v.impact === 'serious' || v.impact === 'critical')
        .map(v => v.id + ': ' + v.nodes.map(n => n.target.join(' ')).join(', '));
    }""", M.AXE_TAGS)
    sc = page.evaluate(M.JS_SCROLL)
    checks = {"axe": axe, "small": page.evaluate(M.JS_SMALL_TARGETS),
              "sideways": sc["scrollWidth"] > sc["clientWidth"] + 1}
    if state.startswith("camera"):
        from tests.test_ui_twin_status_3399 import CONTRAST, SHOW
        scene = [255] * 3 if state.endswith("white") else [0] * 3
        ratios = {}
        for action in ("LEFT", "FORWARD", "STOP", "REACHED"):
            page.evaluate(SHOW, action)
            page.wait_for_timeout(300)
            for sel in ("#robot-action-verb", "#robot-action-target", "#guide-caption-text"):
                ratios[f"{action} {sel}"] = page.evaluate(CONTRAST, [sel, scene])
        checks["contrast_min"] = min(ratios.items(), key=lambda kv: kv[1])
    print(state, scheme, f"{w}x{h}", json.dumps(checks), flush=True)
    if scheme == "light" and w == 430 and not state.startswith("camera"):
        text = page.evaluate(VISIBLE)
        got = {**card(page), "jargon": jargon_hits(text), "text": text[:600]}
    if state == "running":
        page.click("#btn-brain-mission")
        page.wait_for_timeout(1500)
    ctx.close()
    return got


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2:] or STATES)
