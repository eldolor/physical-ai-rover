# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.458.C, stage 1, uncounted: today's page on very short screens, and what one shared STOP would cost.

    python evaluations/moving-pad-3458/one_stop.py findings <out.jsonl>
    python evaluations/moving-pad-3458/one_stop.py layout <out.jsonl>
    python evaluations/moving-pad-3458/one_stop.py swaps <out.jsonl>
    python evaluations/moving-pad-3458/one_stop.py held <out.jsonl>

`layout` measures today's page and the DRAFT: one `#btn-stop` beside the control, planted in the files as the browser
asks for them, on the page at `TODAY`. The rows called "today" were taken while `web-twin/` was still that page. `swaps` sets the swap off on both pages, reads at every frame what lies at
the old place of STOP, and then taps its middle; its causes are PLANTED as in `swap.py`. The alerts' words are the page's own, put there by hand.
"""
import itertools
import json
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path[:0] = [str(pathlib.Path(__file__).resolve().parent), str(ROOT)]
import hold  # noqa: E402

TODAY = "f3c3adf1c"
STOP_OLD = '<button id="btn-stop" class="danger" disabled>STOP</button>'
CSS = """
/* DRAFT 3.458.C */
.drive-controls { position: relative; display: grid; grid-template-columns: 1fr 200px; gap: 0 12px; align-items: end; padding-bottom: 8px; }
.drive-stage:not(.fills) .drive-controls { min-height: 208px; }
#btn-stop { grid-column: 1; grid-row: 1; height: 88px; margin-bottom: 40px; padding: 12px 0; font-size: var(--fs-md);
  touch-action: none; user-select: none; -webkit-user-select: none; -webkit-touch-callout: none; }
.joystick-wrap { display: grid; grid-template: 200px / 200px; grid-column: 2; grid-row: 1; margin: 0; }
.joystick-wrap .joystick, .joystick-wrap #joystick-reason { grid-area: 1 / 1; }
.dpad { grid-column: 2; grid-row: 1; margin: 0; height: 168px; grid-template: repeat(3, 1fr) / 1fr 1fr; }
.dpad button { padding: 0; } #btn-forward, #btn-reverse { grid-column: 1 / -1; }
.dpad-reason { position: absolute; top: 0; left: 0; right: 0; margin: 0; min-height: 0; }
.drive-view.folded .drive-over > * { pointer-events: auto; } .drive-view.folded .drive-note { max-height: 100cqh; }
body:not(.debug-readouts) .drive-controls { min-height: 208px; }
body:not(.debug-readouts) .dpad { height: 155px; }
@media (max-height: 480px) and (min-width: 560px) and (orientation: landscape) {
  .drive-controls { position: fixed; padding-bottom: 0; } .drive-controls > #btn-stop { margin-bottom: 40px; }
  body .drive-stage .drive-controls.drive-controls { min-height: 200px; } }
"""


def draft(name, text):
    def swap(old, new):
        nonlocal text
        assert text.count(old) == 1, (name, old, text.count(old))
        text = text.replace(old, new)
    if name == "index.html":
        swap('            <button id="btn-joystick-stop" class="danger" disabled>STOP</button>\n', "")
        swap(STOP_OLD, "")
        swap('<div class="drive-controls" id="drive-controls">', '<div class="drive-controls" id="drive-controls">' + STOP_OLD)
        row = text[text.index('<div class="dpad">'):]
        row = row[:row.index("          </div>")]
        text = text.replace(row, row.replace('<div class="spacer"></div>', ""))
    if name == "app.js":
        swap('    landOn("btn-joystick-stop", driveStop);\n    clickOn("btn-joystick-stop", driveStop);\n', "")
        swap('     "btn-joystick-stop",\n', "")
        # Whether the view fills is judged with the taller control, so that it is the same with either.
        swap("room + env - whole <= VIEW_SLACK", "room - Math.max(0, 208 - document.getElementById('drive-controls').offsetHeight) + env - whole <= VIEW_SLACK")
        # At 390 x 844 the Engineer joystick leaves about 114, and the Look rows still end above the STOP bar's row.
        swap("const VIEW_SLACK = 120;", "const VIEW_SLACK = 100;")
        swap("if (asks && clear.hidden) el.parentNode.scrollTop = 0;", "if (text && (el.hidden || el.dataset.was !== key)) el.parentNode.scrollTop = 0; el.dataset.was = key || '';")
    if name == "twin.css":
        text += CSS
    return text


def before(name):
    """The page before the step, which the draft was written on."""
    return subprocess.run(["git", "show", f"{TODAY}:web-twin/{name}"], capture_output=True, text=True, cwd=ROOT, check=True).stdout


def serve(route, request):
    name = request.url.split("?")[0].rsplit("/", 1)[1] or "index.html"
    text = draft(name, before(name))
    if name == "index.html":
        text = text.replace("<head>", "<head>" + "".join(re.findall(r'<meta name="picar-robot-origin"[^>]*>', route.fetch().text())), 1)
    route.fulfill(body=text, content_type={"html": "text/html", "css": "text/css"}.get(name.rsplit(".", 1)[1], "application/javascript"))


def opened(q, s, b, size, mode, new=False):
    """`mode`: eng, std (arrows) or joy (joystick) as in hold.py, or engjoy."""
    p = q.Page(s, b, controls="joystick" if "joy" in mode else "buttons", engineer=mode != "std",
               init=";localStorage.setItem('vp_debug_readouts', '0')" if mode == "joy" else None)
    p.page.set_viewport_size({"width": size[0], "height": size[1]})
    if new:
        p.page.route(re.compile(r"/(app\.js|twin\.css|index\.html)?(\?.*)?$"), serve)
    p.page.goto(s.page_url, wait_until="load")
    if "joy" in mode:
        p.page.wait_for_function("() => document.getElementById('joystick').getAttribute('aria-disabled') === 'false'", timeout=20000)
    else:
        p.ready("#btn-left")
    p.page.wait_for_timeout(700)
    return p


BOXES = """() => { const out = {}; for (const id of ['fpv-canvas', 'btn-stop', 'btn-joystick-stop', 'joystick', 'btn-forward', 'btn-left', 'btn-right', 'btn-reverse', 'btn-look-left', 'btn-tilt-up', 'dpad-reason']) {
  const e = document.getElementById(id); if (e && e.checkVisibility()) { const r = e.getBoundingClientRect(); out[id] = [r.left, r.top, r.right, r.bottom].map((v) => Math.round(v * 10) / 10); } }
  out.fills = document.getElementById('drive-stage').classList.contains('fills'); out.folded = document.querySelector('.drive-view').classList.contains('folded');
  out.tabs = document.querySelector('.tab-bar').getBoundingClientRect().top; return out; }"""
ENV = "() => { const e = document.getElementById('env-banner'); e.classList.add('visible'); document.body.classList.add('env-flagged'); if (!e.textContent.trim()) e.textContent = 'STAGING'; }"

# Each alert's words, whole or cut: the text's own box against what its scrollers leave of it.
PUT = """(what) => { const put = (id, words) => { const e = document.getElementById(id); e.textContent = words; };
  const show = (id, on) => { document.getElementById(id).hidden = !on; };
  if (what.note) { put('drive-note', what.note); show('drive-note', true); } else show('drive-note', false);
  if (what.tilt) { put('tilt-alert-text', what.tilt); show('tilt-alert', true); show('btn-tilt-clear', !!what.clear); } else show('tilt-alert', false);
  if (what.battery) { put('battery-title', what.battery); show('battery-banner', true); } else show('battery-banner', false);
  if (what.line) { put('tilt-record-line', what.line); const l = document.getElementById('tilt-record-line'); l.dataset.record = 'on'; l.hidden = false; } }"""
SEE = """() => { const col = document.getElementById('drive-over'), c = col.getBoundingClientRect(), out = {column: [Math.round(c.top), Math.round(c.bottom)], scrollable: col.scrollHeight - col.clientHeight};
  for (const id of ['drive-note', 'tilt-alert-text', 'battery-title', 'tilt-record-line']) { const e = document.getElementById(id); if (!e.checkVisibility()) continue;
    const g = document.createRange(); g.selectNodeContents(e); const t = g.getBoundingClientRect(), own = e.getBoundingClientRect(), line = parseFloat(getComputedStyle(e).lineHeight) || 16;
    const top = Math.max(t.top, own.top, c.top), foot = Math.min(t.bottom, own.bottom, c.bottom);
    out[id] = {lines: Math.round(t.height / line * 10) / 10, seen: Math.round(Math.max(0, foot - top) / line * 10) / 10, cut_px: Math.round((t.height - Math.max(0, foot - top)) * 10) / 10,
      touch: getComputedStyle(e).pointerEvents}; }
  return out; }"""
LOST = "Lost contact with the robot 2 s ago. If it is still moving, go to it and switch it off."
LOST_LONG = "Lost contact with the robot 2 s ago. If nothing else is driving it, it stops by itself after 2 s without a command. If it is still moving, go to it and switch it off."
TILT = "The robot stopped because its front tipped down, as if over an edge. Check the floor ahead, then tap Clear to drive again."
BATTERY, LINE = "Battery low: charge it soon", "tilt record SUSPENDED (drop_guard_stale): trips at 3 cm"


def findings(q, s, b, size):
    rows = []
    for mode, new in itertools.product(("eng", "std", "joy"), (False, True)):
        p = opened(q, s, b, size, mode, new)
        page = p.page
        row = {"size": size, "mode": mode, "page": "draft" if new else "today", "still": page.evaluate(BOXES)}
        for name, what in {"note alone": {"note": LOST}, "long note alone": {"note": LOST_LONG}, "note under tilt": {"note": LOST, "tilt": TILT, "clear": True},
                           "battery and line": {"battery": BATTERY, "line": LINE}}.items():
            # Put and read in one task: the page's own poll writes the same parts again.
            row[name] = page.evaluate("(w) => { (%s)(w); return (%s)(); }" % (PUT, SEE), what)
        # A finger that pulls the column up by 40 px, for real, with battery and line up (finding 5).
        at = page.evaluate("(w) => { (%s)(w); document.getElementById('drive-over').scrollTop = 0; const r = document.getElementById('drive-over').getBoundingClientRect(); return [r.left + 60, r.top + 30]; }" % PUT, {"battery": BATTERY, "line": LINE})
        y0 = page.evaluate("scrollY")
        p.down(3, tuple(at))
        for k in range(1, 9):
            p.move(3, (at[0], at[1] - 5 * k))
            page.wait_for_timeout(16)
        p.up(3)
        page.wait_for_timeout(150)
        row["pulled by 40 px"] = {"column": page.evaluate("document.getElementById('drive-over').scrollTop"), "page": page.evaluate("scrollY") - y0}
        page.evaluate("scrollTo(0, 0)")
        page.evaluate(PUT, {})
        page.wait_for_timeout(200)
        a = page.evaluate(BOXES)
        page.evaluate(ENV)
        page.wait_for_timeout(300)
        z = page.evaluate(BOXES)
        stop = "btn-joystick-stop" if mode == "joy" and not new else "btn-stop"
        row["environment moves STOP by"] = round(z[stop][1] - a[stop][1], 1)
        foot = "joystick" if mode == "joy" else "btn-reverse"
        row["STOP bar over the foot of " + foot] = round(max(0, a[foot][3] - (a["tabs"] - 60)), 1)      # the bar's button: 52 px and 8 under it
        rows.append(row)
        assert not p.errors, p.errors
        p.ctx.close()
    return rows


def layout(q, s, b, size):
    rows = []
    for mode in ("eng", "engjoy", "std", "joy"):
        for new in (False, True):
            p = opened(q, s, b, size, mode, new)
            row = {"size": size, "mode": mode, "page": "draft" if new else "today", **p.page.evaluate(BOXES)}
            if new and size == (360, 640):
                p.page.screenshot(path=str(OUT.with_name(f"draft-{size[0]}x{size[1]}-{mode}.png")))
            p.page.evaluate(ENV)
            p.page.wait_for_timeout(300)
            row["env"] = p.page.evaluate(BOXES)
            rows.append(row)
            assert not p.errors, p.errors
            p.ctx.close()
    return rows


# What lies at the 9 points of STOP's old place, at every frame, and in a task after it.
AT = """() => { const old = document.querySelector('#btn-stop').checkVisibility() ? '#btn-stop' : '#btn-joystick-stop', r = document.querySelector(old).getBoundingClientRect();
  const W = window.place = {box: [r.left, r.top, r.right, r.bottom], frames: 0, hits: {}, moved: 0, on: true, seen: {}};
  const pts = [r.top + 8, (r.top + r.bottom) / 2, r.bottom - 8].flatMap((y) => [r.left + 8, (r.left + r.right) / 2, r.right - 8].map((x) => [x, y]));
  const look = () => { if (!W.on) return; W.frames++;
    for (const [x, y] of pts) { const e = document.elementFromPoint(x, y), c = e && e.closest('button, #joystick'), k = !c ? 'gap' : /stop/.test(c.id) ? 'STOP' : c.id; W.hits[k] = (W.hits[k] || 0) + 1; }
    const now = ['btn-stop', 'btn-joystick-stop'].map((i) => document.getElementById(i)).find((e) => e && e.checkVisibility());
    if (now) { const n = now.getBoundingClientRect(); W.moved = Math.max(W.moved, ...[n.left, n.top, n.right, n.bottom].map((v, i) => Math.abs(v - W.box[i]))); } };
  const port = new MessageChannel(); port.port1.onmessage = look;
  const tick = () => { look(); port.port2.postMessage(0); if (W.on) requestAnimationFrame(tick); }; tick(); }"""
SEEN = "(j) => document.getElementById('joystick-wrap').checkVisibility() === j && document.querySelector('.dpad').checkVisibility() !== j"


def swaps(q, s, b, size):
    """Standard mode: `/health` says `drive: ros`, and `direct` again. Engineer mode: a tap on the switch. After each, a tap at STOP's old middle."""
    rows = []
    for mode, scroll, new in itertools.product(("std", "eng"), (0, 60), (False, True)):
        p = opened(q, s, b, size, "joy" if mode == "std" else "engjoy", new)
        page, plan = p.page, {"ros": False}

        def health(route, request, plan=plan):
            got = route.fetch()
            body = got.json()
            body["drive"] = {**(body.get("drive") or {}), "mode": "ros" if plan["ros"] else "direct"}
            route.fulfill(response=got, json=body)
        page.route("**/health", health)
        for joystick in (False, True):
            page.evaluate("(y) => scrollTo(0, y)", scroll)
            page.wait_for_timeout(200)
            page.evaluate(AT)
            if mode == "std":
                plan["ros"] = not joystick
            else:                                # the switch's own handler: a tap may need a scroll first, which is no part of the swap
                page.evaluate("(j) => document.querySelector(`[data-drive-mode=${j ? 'joystick' : 'buttons'}]`).click()", joystick)
            page.wait_for_function(SEEN, arg=joystick, timeout=20000)
            page.wait_for_timeout(250)
            got = page.evaluate("() => { place.on = false; return place; }")
            x, y = (got["box"][0] + got["box"][2]) / 2, (got["box"][1] + got["box"][3]) / 2
            since = q.now()
            p.press("", "touch", (x, y))
            page.wait_for_timeout(400)
            sent = [(r["p"], "STOP" if "STOP" in r["body"] else r["body"][:60]) for r in p.net.by.values() if r["m"] == "POST" and r["asked"] >= since]
            rows.append({"size": size, "mode": mode, "scroll": scroll, "page": "draft" if new else "today", "to": "joystick" if joystick else "arrows",
                         "moved_px": round(got["moved"], 1), "frames": got["frames"], "hits": got["hits"], "tap sent": sent})
            p.idle()
            page.wait_for_timeout(300)
        page.unroute_all(behavior="ignoreErrors")
        assert not p.errors, p.errors
        p.ctx.close()
    return rows


def held(q, s, b, size):
    """Standard mode. A finger on STOP while the swap's cause comes: what the page sends, and when it swaps. Then each control drives."""
    rows = []
    for new in (False, True):
        p = opened(q, s, b, size, "joy", new)
        page, plan, row = p.page, {"ros": False}, {"size": size, "page": "draft" if new else "today"}

        def health(route, request, plan=plan):
            got = route.fetch()
            body = got.json()
            body["drive"] = {**(body.get("drive") or {}), "mode": "ros" if plan["ros"] else "direct"}
            route.fulfill(response=got, json=body)
        page.route("**/health", health)
        posts = lambda t: [(r["p"], r["body"][:40]) for r in p.net.by.values() if r["m"] == "POST" and r["asked"] >= t]        # noqa: E731
        for to in ("arrows", "joystick"):
            stop = "#btn-stop" if new or to == "joystick" else "#btn-joystick-stop"
            t0 = q.now()
            p.down(5, p.middle(stop))
            plan["ros"] = to == "arrows"
            page.wait_for_timeout(4000)          # /health is read every 2 s or so
            row["to " + to] = {"swapped under the finger": page.evaluate(SEEN, to == "joystick"), "sent while down": posts(t0)}
            t1 = q.now()
            p.up(5)
            page.wait_for_function(SEEN, arg=to == "joystick", timeout=8000)
            page.wait_for_timeout(400)
            row["to " + to].update({"sent after the lift": posts(t1)})
            p.idle()
            t2 = q.now()
            if to == "arrows":
                p.press("#btn-left", "touch")
            else:
                x, y = p.middle("#joystick")
                p.down(6, (x, y))
                p.move(6, (x - 80, y))
                page.wait_for_timeout(500)
                p.up(6)
            page.wait_for_timeout(300)
            row["the " + to + " then send"] = posts(t2)[:2]
            p.idle()
        rows.append(row)
        page.unroute_all(behavior="ignoreErrors")
        assert not p.errors, p.errors
        p.ctx.close()
    return rows


OUT = pathlib.Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else None
SIZES = {"findings": [(320, 390), (320, 420), (320, 460), (360, 560)],
         "swaps": [(360, 640), (390, 844), (430, 932), (844, 390), (640, 360)],
         "held": [(360, 640), (390, 844), (844, 390)],
         "layout": [(360, 640), (390, 844), (430, 932), (375, 667), (360, 740), (360, 741), (390, 830), (320, 568), (844, 390), (640, 360)]}


def lane(args):
    from playwright.sync_api import sync_playwright
    from tests import stop_queue as q
    what, sizes = args
    s, rows = q.Stack(), []
    try:
        with sync_playwright() as pw:
            b = pw.chromium.launch()
            for size in sizes:
                rows += globals()[what](q, s, b, size)
    finally:
        s.close()
    return rows


if __name__ == "__main__":
    import multiprocessing
    from concurrent.futures import ProcessPoolExecutor
    sizes = SIZES[sys.argv[1]]
    with ProcessPoolExecutor(3, mp_context=multiprocessing.get_context("spawn")) as pool:
        got = [r for rows in pool.map(lane, [(sys.argv[1], sizes[i::3]) for i in range(3)]) for r in rows]
    OUT.write_text("".join(json.dumps(r) + "\n" for r in got))
