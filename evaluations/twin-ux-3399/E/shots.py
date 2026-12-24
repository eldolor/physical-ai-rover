# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.E's screens at phone sizes, light and dark, on the page before E (its
files from git at `dev` eb5656dd5, served by the page's network) and after.

    eval "$(python tools/plan_section.py env)"
    python tools/desktop_lock.py shared --priority normal --why "3.399.E" -- \
        python evaluations/twin-ux-3399/E/shots.py before|after [state ...]

Fresh simulator servers for each shot (dummy code); C's `common.py` with E's
before commit. A found search is the autopilot's live status with the ending,
debrief and report of tests/test_ui_debrief_3359.py over it, by the page's
network; "stopped" is a live search ended by the page's Stop. Writes
`<which>-<state>-<size>-<theme>.png` here and prints, per shot, axe's serious
and critical findings, controls under 44 px, sideways scroll, the header's
height and words, where the search box and Start are, and standard mode's
jargon.
"""
import base64
import importlib.util
import json
import pathlib
import sys
import tempfile

import httpx
from playwright.sync_api import sync_playwright

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "C"))
import common  # noqa: E402
from common import BRAIN, HDR, ROBOT, ROOT, launch, open_page, stack, start_search  # noqa: E402

common.BEFORE = "eb5656dd5"   # dev before E
sys.path.insert(0, str(ROOT))
from brain import what_i_saw as wis  # noqa: E402
from tests.test_ui_debrief_3359 import MID, _models_debrief  # noqa: E402
from tests.test_ui_operator_words import jargon_hits  # noqa: E402

_spec = importlib.util.spec_from_file_location("ux_measure", ROOT / "evaluations" / "ux-3132" / "measure.py")
M = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(M)
AXE = M.axe_source()        # the cached copy

SIZES = [(430, 740), (390, 664)]
STATES = ["std-found", "eng-found", "std-stopped", "hdr-home", "hdr-drive", "hdr-record", "hdr-settings"]
WORDS = """() => { const vis = el => !!el && el.checkVisibility();
  window.scrollTo(0, 0);
  const box = el => el.getBoundingClientRect();
  const stop = document.getElementById('stop-bar'), h = document.querySelector('header');
  const floor = Math.min(box(document.querySelector('.tab-bar')).top, vis(stop) ? box(stop).top : Infinity);
  const place = id => { const e = document.getElementById(id); const r = box(e);
    return {top: Math.round(r.top), bottom: Math.round(r.bottom),
            inside: vis(e) && r.top >= box(h).bottom - 0.5 && r.bottom <= floor + 0.5}; };
  const tab = document.querySelector('.tab-page.active');
  return {header: {height: Math.round(box(h).height), text: h.innerText.replace(/\\n/g, ' | ')},
          floor: Math.round(floor), box: place('brain-target'), start: place('btn-brain-mission'),
          text: tab ? tab.innerText : '',
          toasts: Array.from(document.querySelectorAll('.toast')).map(e => e.textContent)}; }"""


def found_routes(page, tmp):
    """The autopilot's status ended found, with a debrief, and the report
    store's found picture (the simulator's own frame)."""
    b64 = httpx.get(ROBOT + "/frame", headers=HDR, timeout=10).json()["image_base64"]
    from io import BytesIO

    from PIL import Image
    buf = BytesIO()
    Image.open(BytesIO(base64.b64decode(b64))).convert("RGB").save(buf, "JPEG", quality=85)
    img = base64.b64encode(buf.getvalue()).decode()
    debrief, frames = _models_debrief(img)
    store = wis.ReportStore(tmp)
    store.save(MID, {"outcome": "found", "job": "find", "target": "red backpack"},
               found={"jpeg": buf.getvalue(), "box": [0.35, 0.3, 0.65, 0.85], "confirmed": True})
    store.attach_debrief(MID, debrief, [(n, base64.b64decode(x)) for n, x in frames])
    status = {"running": False, "outcome": "found", "end_state": "found", "job": "find",
              "target_object": "red backpack", "step": 12, "end_reason": "Found.",
              "rooms_searched": ["kitchen"], "mission_id": MID, "debrief": debrief}

    def handler(route):
        try:
            path = route.request.url.split(BRAIN, 1)[1].split("?")[0]
            if path == "/mission/status":
                r = route.fetch()
                body = r.json()
                body.update(status)
                return route.fulfill(response=r, json=body)
            if path == "/mission/reports":
                return route.fulfill(json={"reports": store.list()})
            mid, _, name = path[len("/mission/reports/"):].partition("/")
            if name:
                return route.fulfill(status=200, content_type="image/jpeg", body=store.image(mid, name))
            return route.fulfill(json=store.get(mid))
        except Exception:   # noqa: BLE001 -- the server has gone (teardown)
            pass
    page.route(BRAIN + "/mission/status", handler)
    page.route(BRAIN + "/mission/reports**", handler)


def shoot(b, which, state, scheme, w, h):
    with stack(), tempfile.TemporaryDirectory(prefix="twin-3399e-") as tmp:
        engineer = state.startswith("eng-")
        tab = state[4:] if state.startswith("hdr-") else "home"
        page = open_page(b, which=which, w=w, h=h, scheme=scheme, engineer=engineer, tab=tab)
        page.wait_for_timeout(2500)
        if state.endswith("-found"):
            found_routes(page, tmp)
            page.reload(wait_until="load")
            page.wait_for_function("() => !!document.body.dataset.tab")
            page.wait_for_timeout(5000)
        if state == "std-stopped":
            start_search(page, "unicorn")
            page.wait_for_timeout(3000)
            page.click("#btn-brain-mission")
            page.wait_for_timeout(4000)
        page.wait_for_timeout(4000)              # the connect toasts gone
        words = page.evaluate(WORDS)
        page.screenshot(path=HERE / f"{which}-{state}-{w}x{h}-{scheme}.png")
        page.add_script_tag(content=AXE)
        axe = page.evaluate("""async (tags) => {
          const r = await axe.run(document, {runOnly: {type: 'tag', values: tags}, resultTypes: ['violations']});
          return r.violations.filter(v => v.impact === 'serious' || v.impact === 'critical')
            .map(v => v.id + ': ' + v.nodes.map(n => n.target.join(' ')).join(', '));
        }""", M.AXE_TAGS)
        sc = page.evaluate(M.JS_SCROLL)
        text = " ".join([words.pop("text")] + words.get("toasts", [])) if not engineer else ""
        got = {"which": which, "state": state, "size": f"{w}x{h}", "theme": scheme, "axe": axe,
               "small": page.evaluate(M.JS_SMALL_TARGETS), "sideways": sc["scrollWidth"] > sc["clientWidth"] + 1,
               "jargon": jargon_hits(text), **words}
        got.pop("text", None)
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
