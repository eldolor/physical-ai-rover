# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.N: the screens B to E changed, in Playwright's WebKit, at 390 px.

    eval "$(python tools/plan_section.py env)"
    python tools/desktop_lock.py shared --priority normal --why "3.399.N" -- \
        timeout 900 python evaluations/twin-ux-3399/webkit/screens.py [screen ...]

Each screen gets fresh simulator servers (dummy code, the simulator's house),
is checked in light, then in dark by emulating the color scheme on the same
page, and must show its own words or the run fails. Per screen and theme: axe
violations (WCAG tags of evaluations/ux-3132/measure.py), scrollWidth against
clientWidth, and every visible control's box against 44 px (a checkbox or
radio is measured by its label, the finger's target). Writes
`<screen>-light.png` here (dark ones go to PICAR_DARK_SHOTS if set) and
`results/screens.json`. The last check plants a bad control and fails unless
all three checks catch it.
"""
import importlib.util
import json
import os
import pathlib
import sys
import tempfile
from contextlib import contextmanager

from playwright.sync_api import sync_playwright

HERE = pathlib.Path(__file__).resolve().parent
UX = HERE.parent
sys.path.insert(0, str(UX / "C"))
import common  # noqa: E402
from common import BP, BRAIN, CODE, ROBOT, ROOT, RP, drive_into_a_wall, end_brain, start_search  # noqa: E402

sys.path.insert(0, str(ROOT))
from tests.conftest import TAP_MIN_PX  # noqa: E402


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


M = _load("ux_measure", ROOT / "evaluations" / "ux-3132" / "measure.py")
E = _load("shots_e", UX / "E" / "shots.py")        # found_routes
AXE = M.axe_source()                               # the cached copy
SIZE = {"width": 390, "height": 664}
DARK_SHOTS = os.environ.get("PICAR_DARK_SHOTS")
# 3.399.O: another engine, and folders that keep N's record as it was.
ENGINE = os.environ.get("PICAR_ENGINE", "webkit")
LIGHT_SHOTS = pathlib.Path(os.environ.get("PICAR_LIGHT_SHOTS", HERE))
RESULTS = pathlib.Path(os.environ.get("PICAR_RESULTS", HERE / "results"))

CONTROLS = """min => {
  const sel = 'button, a[href], input:not([type=hidden]), select, textarea, summary, [role=button], [tabindex]';
  const seen = el => el.checkVisibility({checkOpacity: true, checkVisibilityCSS: true});
  const out = {checked: 0, small: [], inline_exempt: []};
  for (const el of document.querySelectorAll(sel)) {
    if (el.matches('[tabindex="-1"]') && !el.matches('button, a[href], input, select, textarea, summary')) continue;
    const label = el.matches('input[type=checkbox], input[type=radio]') && el.labels && el.labels[0];
    const target = label || el;
    if (!seen(target)) continue;
    const r = target.getBoundingClientRect();
    if (r.width < 0.5 || r.height < 0.5) continue;
    const row = {id: el.id || null, tag: el.tagName.toLowerCase(), disabled: !!el.disabled,
                 words: (el.getAttribute('aria-label') || el.textContent || el.value || '')
                          .replace(/\\s+/g, ' ').trim().slice(0, 40),
                 w: Math.round(r.width * 100) / 100, h: Math.round(r.height * 100) / 100};
    const small = r.width < min || r.height < min;
    if (small && el.tagName === 'A' && getComputedStyle(el).display === 'inline') { out.inline_exempt.push(row); continue; }
    out.checked += 1;
    if (small) out.small.push(row);
  }
  return out; }"""

SEEN = """() => { const t = id => { const e = document.getElementById(id);
    return e && e.checkVisibility() ? e.innerText.replace(/\\s+/g, ' ').trim() : ''; };
  const d = document.getElementById('eng-result-text');
  return {tab: document.body.dataset.tab, card: t('mission-card'), note: t('drive-note'),
          safety: t('tel-safety'), start: t('btn-brain-mission'), result: t('eng-result'),
          debug: d && d.checkVisibility() ? (d.value || d.innerText) : '',
          background: getComputedStyle(document.body).backgroundColor}; }"""


@contextmanager
def stack(brain_app="control.brain_server:app", **sim_env):
    """C's stack, with the autopilot's module named (the stuck screen's)."""
    with tempfile.TemporaryDirectory(prefix="twin-3399n-") as cwd:
        env = {**os.environ, "PYTHONPATH": str(ROOT), "APP_SHARED_SECRET": CODE,
               "ROBOT_URL": ROBOT, "VISION_URL": "http://127.0.0.1:9",
               "VISION_SHARED_SECRET": "", "INTERVENTION_DIR": cwd, **sim_env}
        procs = {}
        try:
            procs["robot"] = common._up("robot.server:app", RP, env, cwd)
            procs["brain"] = common._up(brain_app, BP, env, cwd)
            yield procs
        finally:
            for p in procs.values():
                if p.poll() is None:
                    p.terminate()
                    p.wait(timeout=15)


def open_page(browser, *, engineer=False, tab="home"):
    ctx = browser.new_context(viewport=SIZE, device_scale_factor=2, color_scheme="light")
    seed = {"vp_active_tab": tab, "vp_debug_readouts": "1" if engineer else "0",
            "vp_server_url": ROBOT, "vp_cfg_server_secret": CODE,
            "vp_brain_url": BRAIN, "vp_cfg_brain_secret": CODE}
    ctx.add_init_script("(() => { const s = %s; for (const k in s) localStorage.setItem(k, s[k]); })()"
                        % json.dumps(seed))
    # Copy debug info shows its text for selecting when the clipboard refuses.
    # The whole object is replaced, as the suite does: the page tries
    # clipboard.write() before writeText().
    ctx.add_init_script("Object.defineProperty(navigator, 'clipboard', {configurable: true, "
                        "value: {writeText: () => Promise.reject(new Error('refused'))}});")
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(ROBOT, wait_until="load")
    page.wait_for_function("() => !!document.body.dataset.tab")
    page.wait_for_timeout(2500)
    return page, errors


def push_stick(page):
    page.wait_for_function("() => document.getElementById('joystick').getAttribute('aria-disabled') === 'false'",
                           timeout=10000)
    box = page.locator("#joystick").bounding_box()
    cx, cy = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    page.mouse.move(cx, cy)
    page.mouse.down()
    page.mouse.move(cx, cy - box["height"] * 0.45, steps=4)
    page.wait_for_timeout(1200)
    page.mouse.up()
    page.wait_for_timeout(800)


def _before(page, procs, tmp):
    page.fill("#brain-target", "red backpack")
    page.wait_for_timeout(4000)


def _running(page, procs, tmp):
    start_search(page)
    page.wait_for_timeout(2000)


def _stopped(page, procs, tmp):
    start_search(page, "unicorn")
    page.wait_for_timeout(3000)
    page.click("#btn-brain-mission")
    page.wait_for_timeout(4000)


def _found(page, procs, tmp):
    E.found_routes(page, tmp)
    page.reload(wait_until="load")
    page.wait_for_function("() => !!document.body.dataset.tab")
    page.wait_for_timeout(8000)


def _stuck(page, procs, tmp):
    start_search(page)
    page.wait_for_function("() => /hasn.t moved for \\d+ s/.test(document.getElementById('mission-card').innerText)",
                           timeout=60000)


def _lost(both):
    def steps(page, procs, tmp):
        _running(page, procs, tmp)
        if both:
            page.route(ROBOT + "/**", lambda route: route.abort())
        end_brain(procs)
        page.wait_for_timeout(12000)
        if both:
            page.click("#btn-stop-bar")
            page.wait_for_timeout(2000)
    return steps


def _refused(page, procs, tmp):
    drive_into_a_wall()
    push_stick(page)


def _debug(page, procs, tmp):
    _stopped(page, procs, tmp)
    page.click("#btn-result-debug")
    page.wait_for_selector("#eng-result-text", state="visible", timeout=20000)
    page.locator("#eng-result-text").scroll_into_view_if_needed()


def _idle(page, procs, tmp):
    page.wait_for_timeout(4000)


# name: (open_page args, stack args, steps, what must be on the page)
SCREENS = {
    "home-before": ({}, {}, _before, lambda s: s["start"] and s["tab"] == "home"),
    "home-running": ({}, {}, _running, lambda s: s["start"] == "Stop" and s["card"]),
    "home-found": ({}, {}, _found, lambda s: "found" in s["card"].lower()),
    "home-stopped": ({}, {}, _stopped, lambda s: "stop" in s["card"].lower()),
    "card-stuck": ({}, {"brain_app": "tests.insisting_brain:app", "SIM_DEPTH_PHANTOM": "1,20,20"},
                   _stuck, lambda s: "moved for" in s["card"]),
    "card-lost-autopilot": ({}, {}, _lost(False), lambda s: "Lost contact" in s["card"]),
    "card-lost-both-stop": ({}, {}, _lost(True), lambda s: "Lost contact" in s["card"]),
    "drive-refused": ({"tab": "drive"}, {}, _refused, lambda s: s["tab"] == "drive" and s["note"]),
    "settings": ({"tab": "settings"}, {}, _idle, lambda s: s["tab"] == "settings"),
    "record": ({"tab": "record"}, {}, _idle, lambda s: s["tab"] == "record"),
    "engineer-result": ({"engineer": True}, {}, _stopped, lambda s: s["result"]),
    "engineer-debug": ({"engineer": True}, {}, _debug, lambda s: len(s["debug"]) > 100),
}


def check(page):
    if not page.evaluate("() => !!window.axe"):
        page.add_script_tag(content=AXE)
    axe = page.evaluate("""async (tags) => {
      const r = await axe.run(document, {runOnly: {type: 'tag', values: tags}});
      return {passes: r.passes.length,
              violations: r.violations.map(v => ({id: v.id, impact: v.impact,
                                                  nodes: v.nodes.map(n => n.target.join(' '))})),
              incomplete: r.incomplete.map(v => v.id)};
    }""", M.AXE_TAGS)
    sc = page.evaluate(M.JS_SCROLL)
    return {"axe": axe, "scroll": sc, "sideways": sc["scrollWidth"] > sc["clientWidth"],
            "controls": page.evaluate(CONTROLS, TAP_MIN_PX)}


def shoot(browser, name):
    page_args, stack_args, steps, shows = SCREENS[name]
    rows = []
    with stack(**stack_args) as procs, tempfile.TemporaryDirectory(prefix="twin-3399n-") as tmp:
        page, errors = open_page(browser, **page_args)
        steps(page, procs, tmp)
        for scheme in ("light", "dark"):
            page.emulate_media(color_scheme=scheme)
            page.wait_for_timeout(500)
            seen = page.evaluate(SEEN)
            where = LIGHT_SHOTS if scheme == "light" else DARK_SHOTS and pathlib.Path(DARK_SHOTS)
            if where:
                of = "" if ENGINE == "webkit" else f"-{ENGINE}"
                page.screenshot(path=where / f"{name}{of}-{scheme}.png")
            rows.append({"screen": name, "theme": scheme, "shown": bool(shows(seen)), "seen": seen,
                         "page_errors": list(errors), **check(page)})
        page.context.close()
    return rows


def planted(browser):
    """The three checks on a page with a 20 px nameless button and a wide box."""
    with stack():
        page, _ = open_page(browser)
        page.evaluate("""() => {
          const b = document.createElement('button'); b.id = 'planted';
          b.style.cssText = 'width:20px;height:20px;min-width:0;min-height:0;padding:0';
          const d = document.createElement('div'); d.style.cssText = 'width:900px;height:1px;flex:none';
          document.querySelector('.tab-page.active').prepend(b, d); }""")
        got = check(page)
        page.context.close()
    return {"small": any(c["id"] == "planted" for c in got["controls"]["small"]),
            "axe": any("#planted" in v["nodes"] for v in got["axe"]["violations"]),
            "sideways": got["sideways"], "scroll": got["scroll"]}


def main(names):
    for folder in (RESULTS, LIGHT_SHOTS, *([pathlib.Path(DARK_SHOTS)] if DARK_SHOTS else [])):
        folder.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        b = getattr(p, ENGINE).launch()
        page = b.new_page()
        result = {"browser": b.browser_type.name, "version": b.version,
                  "user_agent": page.evaluate("navigator.userAgent"), "viewport": SIZE,
                  "device_scale_factor": 2, "rows": []}
        page.close()
        for name in names:
            try:
                rows = shoot(b, name)
            except Exception as e:  # noqa: BLE001 -- recorded, and fails the run
                rows = [{"screen": name, "theme": "-", "shown": False, "error": str(e)[:600]}]
            for r in rows:
                result["rows"].append(r)
                if "axe" not in r:
                    print(f"{name}: ERROR {r['error']}", flush=True)
                    continue
                print(f"{name:22} {r['theme']:5} shown={r['shown']} controls={r['controls']['checked']:3} "
                      f"small={[c['id'] or c['words'] for c in r['controls']['small']]} "
                      f"axe={[v['id'] for v in r['axe']['violations']]} (passes {r['axe']['passes']}) "
                      f"scroll={r['scroll']['scrollWidth']}/{r['scroll']['clientWidth']} "
                      f"errors={len(r['page_errors'])}", flush=True)
        result["planted"] = planted(b)
        print("planted:", result["planted"], flush=True)
        b.close()
    part = "" if names == list(SCREENS) else "-part"
    out = RESULTS / f"screens{part}{'' if ENGINE == 'webkit' else '.' + ENGINE}.json"
    out.write_text(json.dumps(result, indent=1) + "\n")
    ok = all(r["shown"] and "axe" in r and r["controls"]["checked"] > 0 and not r["controls"]["small"]
             and not r["sideways"] and not r["axe"]["violations"] and not r["page_errors"]
             for r in result["rows"])
    caught = all(result["planted"][k] for k in ("small", "axe", "sideways"))
    print("CLEAN" if ok else "FINDINGS", "planted caught" if caught else "PLANTED MISSED")
    return 0 if ok and caught else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:] or list(SCREENS)))
