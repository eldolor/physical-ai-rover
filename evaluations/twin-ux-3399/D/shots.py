# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.D's screens at phone sizes, light and dark, on the page before D (its
files from git at `dev` c40068711, served by the page's network) and after.

    eval "$(python tools/plan_section.py env)"
    python tools/desktop_lock.py shared --priority normal --why "3.399.D" -- \
        python evaluations/twin-ux-3399/D/shots.py before|after [state ...]

Fresh simulator servers for each shot (dummy code); C's `common.py` with D's
before commit. Writes `<which>-<state>-<size>-<theme>.png` here and prints, per
shot, axe's serious and critical findings, controls under 44 px, sideways
scroll, the result line's place and words, and standard mode's jargon.
"""
import importlib.util
import json
import pathlib
import sys

from playwright.sync_api import sync_playwright

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "C"))
import common  # noqa: E402
from common import BRAIN, ROOT, launch, open_page, stack, start_search  # noqa: E402

common.BEFORE = "c40068711"   # dev before D
sys.path.insert(0, str(ROOT))
from tests.test_ui_operator_words import jargon_hits  # noqa: E402

_spec = importlib.util.spec_from_file_location("ux_measure", ROOT / "evaluations" / "ux-3132" / "measure.py")
M = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(M)
AXE = M.axe_source()        # the cached copy

SIZES = [(430, 740), (390, 664)]
STATES = ["eng-running", "eng-stopped", "eng-failed", "eng-found", "debug-copied", "debug-refused"]
CLIPBOARD = """(() => { window.__copied = [];
  const clip = { writeText: t => window.__refuse ? Promise.reject(new Error('denied'))
                                                : (window.__copied.push(t), Promise.resolve()) };
  Object.defineProperty(navigator, 'clipboard', { value: clip, configurable: true }); })()"""
WORDS = """() => { const vis = el => el && el.checkVisibility();
  const box = el => el.getBoundingClientRect();
  const l = document.getElementById('eng-result'), stop = document.getElementById('stop-bar');
  const floor = Math.min(box(document.querySelector('.tab-bar')).top, vis(stop) ? box(stop).top : Infinity);
  const head = box(document.querySelector('header')).bottom;
  const line = vis(l) ? {text: l.innerText, top: box(l).top, bottom: box(l).bottom,
                         inside: box(l).top >= head - 0.5 && box(l).bottom <= floor + 0.5} : null;
  const panel = document.getElementById('btn-copy-debug').closest('.panel');
  return {line: line, settings: vis(panel) ? panel.innerText : null,
          toasts: Array.from(document.querySelectorAll('.toast')).map(e => e.textContent)}; }"""


def setup(page, state):
    if state.startswith("eng-"):
        page.wait_for_timeout(2500)
        if state == "eng-failed":
            page.select_option("#brain-fault", "tick_hang")
        if state == "eng-found":
            flag = {}

            def patched(route):
                try:
                    r = route.fetch()
                    body = r.json()
                    if flag.get("on"):
                        body.update(running=False, outcome="found", found=True,
                                    end_reason="Found red backpack in kitchen.")
                    route.fulfill(response=r, json=body)
                except Exception:   # noqa: BLE001 -- the server has gone (teardown)
                    pass
            page.route(BRAIN + "/mission/status", patched)
        start_search(page)
        page.wait_for_timeout(3000)
        if state == "eng-stopped":
            page.click("#btn-brain-mission")
            page.wait_for_timeout(2500)
        if state == "eng-failed":
            page.wait_for_timeout(12000)
        if state == "eng-found":
            flag["on"] = True
            page.wait_for_timeout(2500)
        page.evaluate("() => window.scrollTo(0, 0)")
    else:
        page.wait_for_timeout(2500)
        if state == "debug-refused":
            page.evaluate("() => { window.__refuse = true; }")
        page.locator("#btn-copy-debug").scroll_into_view_if_needed()
        page.click("#btn-copy-debug")
        page.wait_for_timeout(3000)
        page.locator("#btn-copy-debug").scroll_into_view_if_needed()


def shoot(b, which, state, scheme, w, h):
    with stack():
        engineer = state.startswith("eng-")
        page = open_page(b, which=which, w=w, h=h, scheme=scheme, engineer=engineer,
                         tab="home" if engineer else "settings")
        page.context.add_init_script(CLIPBOARD)
        page.reload(wait_until="load")
        page.wait_for_function("() => !!document.body.dataset.tab")
        setup(page, state)
        page.screenshot(path=HERE / f"{which}-{state}-{w}x{h}-{scheme}.png")
        words = page.evaluate(WORDS)
        page.add_script_tag(content=AXE)
        axe = page.evaluate("""async (tags) => {
          const r = await axe.run(document, {runOnly: {type: 'tag', values: tags}, resultTypes: ['violations']});
          return r.violations.filter(v => v.impact === 'serious' || v.impact === 'critical')
            .map(v => v.id + ': ' + v.nodes.map(n => n.target.join(' ')).join(', '));
        }""", M.AXE_TAGS)
        sc = page.evaluate(M.JS_SCROLL)
        text = " ".join(x for x in [words.get("settings")] + words.get("toasts", []) if x) if not engineer else ""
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
