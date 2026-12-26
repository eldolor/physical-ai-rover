# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""Each of 3.399.C's new messages at phone sizes, light and dark, on the page
before C (its files from git, served by the page's network) and after.

    eval "$(python tools/plan_section.py env)"
    python tools/desktop_lock.py shared --priority normal --why "3.399.C" -- \
        python evaluations/twin-ux-3399/C/shots.py before|after [state ...]

Fresh simulator servers for each shot (dummy code). Writes
`<which>-<state>-<size>-<theme>.png` here and prints, per shot, axe's serious
and critical findings, controls under 44 px, sideways scroll and the words.
"""
import importlib.util
import json
import pathlib
import sys

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from common import launch, BRAIN, ROBOT, ROOT, drive_into_a_wall, end_brain, open_page, stack, start_search  # noqa: E402

sys.path.insert(0, str(ROOT))
from tests.test_ui_operator_words import jargon_hits  # noqa: E402

_spec = importlib.util.spec_from_file_location("ux_measure", ROOT / "evaluations" / "ux-3132" / "measure.py")
M = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(M)
AXE = M.axe_source()        # the cached copy

OUT = pathlib.Path(__file__).resolve().parent
SIZES = [(430, 740), (390, 664)]
STATES = ["stuck", "lost-autopilot", "lost-robot", "lost-both-stop", "refused", "drive-lost"]
WORDS = """() => { const vis = el => el && el.checkVisibility();
  const c = document.getElementById('mission-card'), n = document.getElementById('drive-note');
  const s = document.getElementById('tel-safety');
  return {card: vis(c) ? c.innerText : null, note: vis(n) ? n.innerText : null,
          safety: vis(s) ? s.innerText : null,
          toasts: Array.from(document.querySelectorAll('.toast')).map(e => e.textContent),
          stop_bar: vis(document.getElementById('stop-bar'))}; }"""


def joystick(page, x, y, ms):
    page.wait_for_function("() => document.getElementById('joystick').getAttribute('aria-disabled') === 'false'",
                           timeout=10000)
    box = page.locator("#joystick").bounding_box()
    cx, cy, r = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2, box["width"] / 2
    page.mouse.move(cx, cy)
    page.mouse.down()
    page.mouse.move(cx + x * r * 0.9, cy - y * r * 0.9, steps=4)
    page.wait_for_timeout(ms)
    page.mouse.up()


def setup(page, state, procs):
    if state in ("stuck", "lost-autopilot", "lost-robot", "lost-both-stop"):
        page.wait_for_timeout(2500)
        start_search(page)
        page.wait_for_timeout(1500)
    if state == "stuck":
        page.wait_for_timeout(25000)
    if state in ("lost-robot", "lost-both-stop", "drive-lost"):
        page.route(ROBOT + "/**", lambda route: route.abort())
    if state in ("lost-autopilot", "lost-both-stop"):
        end_brain(procs)
    if state.startswith("lost"):
        page.wait_for_timeout(12000)
    if state == "lost-both-stop":
        page.click("#btn-stop-bar")
        page.wait_for_timeout(1500)
    if state == "refused":
        page.wait_for_timeout(2500)
        joystick(page, 0, 1, 1200)
        page.wait_for_timeout(800)
    if state == "drive-lost":
        page.wait_for_timeout(20000)


def shoot(b, which, state, scheme, w, h):
    env = {"SIM_DEPTH_PHANTOM": "1,20,20"} if state == "stuck" else {}
    with stack(**env) as procs:
        if state == "refused":
            drive_into_a_wall()
        tab = "drive" if state in ("refused", "drive-lost") else "home"
        page = open_page(b, which=which, w=w, h=h, scheme=scheme, tab=tab)
        setup(page, state, procs)
        page.screenshot(path=OUT / f"{which}-{state}-{w}x{h}-{scheme}.png")
        words = page.evaluate(WORDS)
        page.add_script_tag(content=AXE)
        axe = page.evaluate("""async (tags) => {
          const r = await axe.run(document, {runOnly: {type: 'tag', values: tags}, resultTypes: ['violations']});
          return r.violations.filter(v => v.impact === 'serious' || v.impact === 'critical')
            .map(v => v.id + ': ' + v.nodes.map(n => n.target.join(' ')).join(', '));
        }""", M.AXE_TAGS)
        sc = page.evaluate(M.JS_SCROLL)
        text = " ".join(x for x in [words["card"], words["note"]] + words["toasts"] if x)
        got = {"which": which, "state": state, "size": f"{w}x{h}", "theme": scheme, "axe": axe,
               "small": page.evaluate(M.JS_SMALL_TARGETS), "sideways": sc["scrollWidth"] > sc["clientWidth"] + 1,
               "jargon": jargon_hits(text), **words}
        print(json.dumps(got), flush=True)
        page.context.close()


def main(which, states):
    with sync_playwright() as p:
        b = launch(p)
        for state in states:
            for scheme in ("light", "dark"):
                for w, h in SIZES:
                    shoot(b, which, state, scheme, w, h)
        b.close()


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2:] or STATES)
