# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.458.B's judge: does any control move, at any frame, when a banner comes or goes? The section has the bars.

    python evaluations/moving-pad-3458/hold.py <folder> [--page old] [--lanes 3] [--only 390/eng/top/up]
    python evaluations/moving-pad-3458/hold.py <folder> --read

The banners are PLANTED: the robot server's answers to `/health` and `/battery` reach the page with the one field
changed. The environment banner is the page's own, from its one read of `/health`, answered late; that it goes is
planted by hand, since the page never takes it away. `--page old` serves the page as it was at `OLD`.
A cell is size / mode / scroll / finger. `down`: a finger holds Turn left, or the joystick to the left, throughout.
"""
import argparse
import itertools
import json
import pathlib
import re
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(HERE), str(ROOT)]
OLD = "0279e4db"
SIZES = {"360": (360, 640), "390": (390, 844), "430": (430, 932)}
SIDES = {"844": (844, 390), "640": (640, 360)}      # a phone on its side: the control is pinned at the right, beside the page
CELLS = ["/".join(c) for c in itertools.product(SIZES, ("eng", "std", "joy"), ("top", "scrolled"), ("up", "down"))]
CELLS += ["/".join(c) for c in itertools.product(SIDES, ("eng", "std", "joy"), ("top", "scrolled"), ("up",))]
CELLS += [f"turn/{m}/top/up" for m in ("eng", "std", "joy")]
LOOKS = ["btn-look-left", "btn-look-center", "btn-look-right", "btn-tilt-up", "btn-tilt-down"]
ARROWS = ["btn-forward", "btn-left", "btn-right", "btn-reverse", "btn-stop"] + LOOKS
JOY = ["joystick", "btn-joystick-stop"] + LOOKS
STOPS = ["btn-stop", "btn-joystick-stop", "btn-stop-bar"]
HOLDING = {"state": "holding", "last_trip": {"end": "front", "drop_cm": 3.1, "held": "forward"}}
TEST = {"record": True, "record_active": True, "would_trips": 2, "hard_drop_cm": 5.0}
LEAST_FRAMES = 15
REASONS = {"std": ("dpad.noWheels", "dpad.rosDrive", "dpad.noAnswer"), "joy": ("joystick.offline", "joystick.asking", "joystick.noAnswer")}
WORDS = {}
for key, words in re.findall(r'^ +"((?:dpad|joystick)\.\w+)": "([^"]*)"', (ROOT / "web-twin/strings.js").read_text(), re.M):
    WORDS.setdefault(key, words)                 # a person's words come first in the file, then Engineer mode's

WATCH = """(() => { const W = window.held = {lost: [], clicks: []}, real = window.fetch;
  // The environment banner's own read, the page's one with no-store, is answered when the judge says.
  window.fetch = function (u, o) { return o && o.cache === 'no-store' && /\\/health$/.test(String(u))
    ? new Promise((r) => { W.env = () => { r(new Response('{"env_label": "staging"}')); }; }) : real.apply(this, arguments); };
  const box = (e) => { const r = e.getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]; };
  const shown = (e) => !!e && e.checkVisibility() && e.getBoundingClientRect().height > 0;
  const nine = (b) => { const xs = [b[0] + 8, (b[0] + b[2]) / 2, b[2] - 8], ys = [b[1] + 8, (b[1] + b[3]) / 2, b[3] - 8]; return ys.flatMap((y) => xs.map((x) => [x, y])); };
  const at = (x, y) => { const e = document.elementFromPoint(x, y), b = e && (e.closest('button, #joystick') || e); return b ? b.id || b.className || b.tagName : 'nothing'; };
  const sample = (when) => { if (!W.on) return; W.n[when] = (W.n[when] || 0) + 1;
    for (const id in W.base) { const e = document.getElementById(id), now = shown(e) ? box(e) : null;
      const off = now ? Math.max(...now.map((v, i) => Math.abs(v - W.base[id][i]))) : 9999;
      if (off > (W.worst[id] || [0])[0]) W.worst[id] = [Math.round(off * 100) / 100, when]; }
    for (const id of W.stops) for (const [x, y] of nine(W.base[id])) { const h = at(x, y); if (h !== id) W.missed[id + ' -> ' + h] = (W.missed[id + ' -> ' + h] || 0) + 1; } };
  const port = new MessageChannel(); port.port1.onmessage = (e) => sample(e.data);
  const tick = () => { sample('frame'); port.port2.postMessage('painted'); requestAnimationFrame(tick); }; requestAnimationFrame(tick);
  addEventListener('DOMContentLoaded', () => { const seen = new MutationObserver(() => port.port2.postMessage('task'));
    for (const id of ['battery-banner', 'tilt-alert', 'tilt-record-line', 'env-banner']) seen.observe(document.getElementById(id), {attributes: true, childList: true, subtree: true}); });
  for (const k of ['pointercancel', 'pointerup', 'touchcancel']) addEventListener(k, () => W.lost.push(k), true);
  addEventListener('click', (e) => { const b = e.target.closest && e.target.closest('button'); W.clicks.push(b ? b.id : 'nothing'); }, true);
  W.start = (ids, stops) => { W.base = {}; W.worst = {}; W.missed = {}; W.n = {};
    for (const id of ids) { const e = document.getElementById(id); if (shown(e)) W.base[id] = box(e); }
    W.stops = stops.filter((id) => W.base[id]); W.on = true; };
  W.stop = () => { W.on = false; return {worst: W.worst, missed: W.missed, n: W.n, ids: Object.keys(W.base), stops: W.stops}; };
  // On its side: every alert's words and Clear are on the screen, whole, seen, and off the pinned control.
  W.beside = (ids) => { const bad = [], size = {}, foot = box(document.querySelector('.tab-bar'))[1], pic = document.getElementById('fpv-canvas').getBoundingClientRect().height;
    const meet = (a, b) => Math.min(a[2], b[2]) - Math.max(a[0], b[0]) > 0.5 && Math.min(a[3], b[3]) - Math.max(a[1], b[1]) > 0.5;
    for (const id of ['env-banner', 'battery-banner', 'tilt-alert', 'drive-note', 'tilt-record-line', 'pan-badge']) { const e = document.getElementById(id);
      if (!shown(e)) { if (id === 'drive-note' && !e.hidden) bad.push(id + ' is hidden with the view'); continue; }
      const b = box(e); size[id] = Math.round((b[3] - b[1]) * 10) / 10;
      for (const c of ids) { const k = document.getElementById(c); if (k.closest('#drive-controls, .stop-bar') && shown(k) && meet(b, box(k))) bad.push(id + ' lies on ' + c); }
      for (const t of id === 'drive-note' ? [e] : e.querySelectorAll('.tilt-alert-text, .battery-title, #btn-tilt-clear')) { if (!shown(t)) continue; const r = box(t), what = t.id === 'btn-tilt-clear' ? 'Clear' : id;
        if (id === 'drive-note' && scrollY > 0) continue;                        // it goes with the view, as upright
        if (r[1] < -0.5 || r[3] > foot + 0.5) { bad.push(what + ' is cut: off the screen'); continue; }
        if (t.scrollHeight > t.clientHeight + 1 && what !== 'Clear') bad.push(id + ' cuts its words');
        for (const [x, y] of nine(r)) { const g = document.elementFromPoint(x, y); if (!e.contains(g) && getComputedStyle(e).pointerEvents !== 'none') { bad.push(what + ' is covered by ' + at(x, y)); break; } } } }
    for (const [a, b] of W.meets(scrollY > 0 ? ['drive-note', 'tilt-record-line'] : [])) bad.push(`${a} and ${b}: one is covered by the other`);
    return {bad, size, side: true, picture: Math.round(pic * 10) / 10}; };
  // What is over the view once it is still: inside the view's box, off every control, half of the picture at the most, its words whole.
  // No two of the parts meet, by their boxes, whether or not they take a tap. Bar "4 and 5, on its side" leaves out lost contact and the record line once scrolled.
  const PARTS = ['env-banner', 'battery-banner', 'tilt-alert', 'drive-note', 'tilt-record-line', 'pan-badge'];
  W.meets = (free) => { const up = PARTS.map((id) => [id, document.getElementById(id)]).filter(([id, e]) => shown(e) && !free.includes(id)).map(([id, e]) => [id, box(e)]), out = [];
    up.forEach(([i, a], n) => up.slice(n + 1).forEach(([j, b]) => { if (Math.min(a[2], b[2]) - Math.max(a[0], b[0]) > 0.5 && Math.min(a[3], b[3]) - Math.max(a[1], b[1]) > 0.5) out.push([i, j]); }));
    return out; };
  // For a recount from the row alone: each part's box, the view's, the controls', what 9 points of a STOP and of Clear hit, and whether each text is whole.
  W.detail = (ids) => { const out = scrollY > 0 && getComputedStyle(document.getElementById('drive-controls')).position === 'fixed' ? ['drive-note', 'tilt-record-line'] : [], boxes = {}, hits = {}, whole = {}, put = (id, e) => { if (shown(e)) boxes[id] = box(e).map((v) => Math.round(v * 10) / 10); };
    put('view', document.querySelector('.drive-view')); put('picture', document.getElementById('fpv-canvas')); put('tab bar', document.querySelector('.tab-bar'));
    for (const id of ['env-banner', 'battery-banner', 'tilt-alert', 'drive-note', 'tilt-record-line', 'pan-badge', 'btn-tilt-clear', ...ids]) put(id, document.getElementById(id));
    for (const id of ['btn-stop', 'btn-joystick-stop', 'btn-stop-bar', 'btn-tilt-clear']) { const e = document.getElementById(id); if (shown(e)) hits[id] = nine(box(e)).map(([x, y]) => at(x, y)); }
    for (const s of ['#drive-note', '#tilt-alert-text', '#battery-title', '#tilt-record-line']) { const e = document.querySelector(s); if (!shown(e)) continue; const b = box(e);
      const words = document.createRange(); words.selectNodeContents(e); const w = words.getBoundingClientRect(), v = box(e.closest('.drive-view') || document.documentElement);
      const part = e.closest(PARTS.map((id) => '#' + id).join(',')).id;
      whole[s] = !W.meets(out.includes(part) ? [] : out).flat().includes(part) && e.scrollHeight <= e.clientHeight + 1 && w.left >= b[0] - 0.5 && w.right <= b[2] + 0.5 && w.top >= Math.max(0, v[1]) - 0.5 && w.bottom <= Math.min(v[3], boxes['tab bar'][1]) + 0.5; }
    return {boxes, hits, whole, words: Object.fromEntries(Object.keys(whole).map((s) => [s, document.querySelector(s).textContent]))}; };
  W.over = (ids) => { if (getComputedStyle(document.getElementById('drive-controls')).position === 'fixed') return W.beside(ids);
    const bad = [], size = {}, view = box(document.querySelector('.drive-view')), pic = document.getElementById('fpv-canvas').getBoundingClientRect().height;
    const env = document.getElementById('env-banner'), from = shown(env) ? box(env)[3] : 0;
    const meet = (a, b) => Math.min(a[2], b[2]) - Math.max(a[0], b[0]) > 0.5 && Math.min(a[3], b[3]) - Math.max(a[1], b[1]) > 0.5;
    for (const id of ['battery-banner', 'tilt-alert', 'drive-note', 'tilt-record-line', 'pan-badge']) { const e = document.getElementById(id); if (!shown(e)) continue;
      const b = box(e), h = b[3] - b[1]; size[id] = Math.round(h * 10) / 10;
      if (b[1] < view[1] - 0.5 || b[3] > view[3] + 0.5 || b[0] < view[0] - 0.5 || b[2] > view[2] + 0.5) bad.push(id + ' leaves the view');
      if (h > pic / 2) bad.push(id + ' is over half of the picture');
      if (b[1] < from - 0.5) bad.push(id + ' is cut at the top');
      for (const c of ids) { const k = document.getElementById(c); if (shown(k) && meet(b, box(k))) bad.push(id + ' lies on ' + c); }
      for (const t of id === 'drive-note' ? [e] : e.querySelectorAll('.tilt-alert-text, .battery-title')) { const r = box(t);
        if (t.scrollHeight > t.clientHeight + 1 || t.scrollWidth > t.clientWidth + 1) bad.push(id + ' cuts its words');
        for (const [x, y] of nine(r)) { const g = document.elementFromPoint(x, y); if (getComputedStyle(e).pointerEvents !== 'none' && !e.contains(g)) { bad.push(id + ' is covered by ' + at(x, y)); break; } } } }
    const c = document.getElementById('btn-tilt-clear');
    if (shown(c)) { const b = box(c); if (b[2] - b[0] < 43.5 || b[3] - b[1] < 43.5) bad.push('Clear is small'); for (const [x, y] of nine(b)) if (at(x, y) !== 'btn-tilt-clear') { bad.push('Clear is covered by ' + at(x, y)); break; } }
    for (const [a, b] of W.meets([])) bad.push(`${a} and ${b}: one is covered by the other`);
    return {bad, size, picture: Math.round(pic * 10) / 10, view: Math.round((view[3] - view[1]) * 10) / 10}; };
})()"""


def old_page(route, request):
    name = request.url.split("?")[0].rsplit("/", 1)[1] or "index.html"
    text = subprocess.run(["git", "show", f"{OLD}:web-twin/{name}"], capture_output=True, text=True, cwd=ROOT, check=True).stdout
    if name == "index.html":                     # the robot server's mark on its own page
        text = text.replace("<head>", "<head>" + "".join(re.findall(r'<meta name="picar-robot-origin"[^>]*>', route.fetch().text())), 1)
    route.fulfill(body=text, content_type={"html": "text/html", "css": "text/css"}.get(name.rsplit(".", 1)[1], "application/javascript"))


def cell(s, b, name, old):
    from tests import stop_queue as q
    size, mode, scroll, finger = name.split("/")
    plan = {}
    p = q.Page(s, b, controls="joystick" if mode == "joy" else "buttons", engineer=mode != "std",
               init=WATCH + (";localStorage.setItem('vp_debug_readouts', '0')" if mode == "joy" else ""))
    page, rows = p.page, []

    def answer(route, request):
        kind = request.url.split("?")[0].rsplit("/", 1)[1]
        if request.method != "GET":
            return route.continue_()
        if plan.get("cut"):
            return route.abort()
        try:
            got = route.fetch()
            body = got.json()
        except Exception:                        # the page went away
            return route.abort()
        if kind == "health" and isinstance(body.get("tilt"), dict):
            body["tilt"] = {**body["tilt"], "state": "ok", "unusable": False, "record": False, **plan.get("health", {})}
            if plan.get("no tilt"):
                del body["tilt"]
        if kind == "battery":
            level = plan.get("battery", "ok")
            body = {**body, "usable": True, "v": 9.9, "level": level, "ladder": {**body.get("ladder", {}), "level": level,
                    "poweroff_in_s": 250.0 if level == "reserve" else None, "reserve_speed": 20}}
        route.fulfill(response=got, json=body)
    page.set_viewport_size(dict(zip(("width", "height"), {**SIZES, **SIDES, "turn": SIZES["390"]}[size])))
    page.route("**/health", answer)
    page.route("**/battery", answer)
    if old:
        page.route(re.compile(r"/(app\.js|twin\.css|index\.html)?(\?.*)?$"), old_page)
    page.goto(s.page_url, wait_until="load")
    page.evaluate(q.SAYS)
    if mode == "joy":
        page.wait_for_function("() => document.getElementById('joystick').getAttribute('aria-disabled') === 'false'", timeout=20000)
    else:
        p.ready("#btn-left")
    page.wait_for_timeout(900)
    if scroll == "scrolled":
        page.evaluate("window.scrollTo(0, 60)")
        page.wait_for_timeout(200)
    ids = (JOY if mode == "joy" else ARROWS) + ["btn-stop-bar"]
    # The last cell's move is over, and its bar gone.
    page.wait_for_function("() => !document.getElementById('btn-stop-bar').checkVisibility()", timeout=20000)
    if finger == "down":
        x, y = p.middle("#joystick" if mode == "joy" else "#btn-left")
        p.down(7, (x, y))
        if mode == "joy":
            p.move(7, (x - 80, y))
        if mode != "std":                        # there an arrow acts at its click, so nothing moves yet
            page.wait_for_function("() => document.getElementById('btn-stop-bar').checkVisibility()", timeout=8000)
        page.wait_for_timeout(300)
        page.evaluate("held.lost.length = held.clicks.length = 0")

    def event(what, change, sel, shown):
        page.evaluate("([i, s]) => held.start(i, s)", [ids, STOPS])
        change()
        page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")          # both reads, now
        for one in sel.split():
            page.wait_for_function("([s, on]) => { const e = document.querySelector(s); return (s === '#drive-note' ? !e.hidden : e.checkVisibility()) === on; }", arg=[one, shown], timeout=12000)
        page.wait_for_timeout(300)
        rows.append({"cell": name, "event": what, **page.evaluate("held.stop()"), "over": page.evaluate("(i) => held.over(i)", ids),
                     **({"detail": page.evaluate("(i) => held.detail(i)", ids)} if what.endswith("under battery and holding comes") or size == "turn" else {}),
                     "pressed": None if finger == "up" or mode == "std" else page.evaluate(
                         "(j) => j ? document.getElementById('joystick').classList.contains('holding') : document.getElementById('btn-left').classList.contains('holding')", mode == "joy"),
                     "lost": page.evaluate("held.lost")})

    def both(what, sel, on, off):
        event(what + " comes", on, sel, True)
        event(what + " goes", off, sel, False)

    put = lambda **k: (lambda: plan.update(k))                                          # noqa: E731
    drop = lambda *k: (lambda: [plan.pop(x) for x in k])                                # noqa: E731
    BAT, TILT = "#battery-banner", "#tilt-alert"
    if size == "turn":                           # the phone is turned with the alerts up, each way
        on, off = put(health=HOLDING, battery="reserve"), drop("health", "battery")
        event("both come, upright", on, BAT + " " + TILT, True)
        for way, (w, h) in {"on its side": SIDES["844"], "upright again": SIZES["390"]}.items():
            page.set_viewport_size({"width": w, "height": h})
            page.wait_for_timeout(500)
            event("still, turned " + way, lambda: None, BAT + " " + TILT, True)
            event("both go, " + way, off, BAT + " " + TILT, False)
            event("both come, " + way, on, BAT + " " + TILT, True)
        page.unroute_all(behavior="ignoreErrors")
        assert not p.errors, p.errors
        p.ctx.close()
        return rows
    both("battery low", BAT, put(battery="low"), drop("battery"))
    both("battery reserve", BAT, put(battery="reserve"), drop("battery"))
    both("tilt quiet", TILT, put(health={"unusable": True}), drop("health"))
    both("tilt holding", TILT, put(health=HOLDING), drop("health"))
    event("battery and holding comes", put(health=HOLDING, battery="reserve"), BAT + " " + TILT, True)
    if finger == "up":                           # the most that can lie over the view at once
        both("contact lost under battery and holding", "#drive-note", put(cut=True), drop("cut"))
    event("battery and holding goes", drop("health", "battery"), BAT + " " + TILT, False)
    if mode == "eng":
        event("record line goes", put(**{"no tilt": True}), "#tilt-record-line", False)
        event("record line comes", drop("no tilt"), "#tilt-record-line", True)
    else:                                        # the line is Engineer mode's: here an edge test, which brings the alert too
        both("edge test", TILT, put(health=TEST), drop("health"))

    # What else stands above or between, its longest and its shortest words put there by hand (the judge's own plant).
    write = "([id, words]) => { const e = document.getElementById(id); e.hidden = !words; e.textContent = words; }"
    for what, words in {"header long": ("Not answering", "teleop mode"), "header empty": ("", "")}.items():
        event(what, lambda w=words: [page.evaluate(write, [i, x]) for i, x in zip(("header-conn-text", "header-mode"), w)], "", True)
    event("depth strip empty", lambda: page.evaluate("document.getElementById('depth-strip').replaceChildren()"), "", True)
    if mode != "eng":
        for key in REASONS[mode]:
            event("reason " + key, lambda k=key: page.evaluate(write, ["joystick-reason" if mode == "joy" else "dpad-reason", WORDS[k]]), "", True)
    if mode == "joy":
        event("reason goes", lambda: page.evaluate(write, ["joystick-reason", ""]), "", True)
    if finger == "up":                           # a held press ends with its robot
        both("contact lost", "#drive-note", put(cut=True), drop("cut"))
    event("environment comes", lambda: page.evaluate("held.env()"), "#env-banner", True)
    both("battery and holding under environment", BAT + " " + TILT, put(health=HOLDING, battery="reserve"), drop("health", "battery"))
    event("environment goes", lambda: page.evaluate("document.getElementById('env-banner').classList.remove('visible')"), "#env-banner", False)
    if finger == "down":
        p.up(7)
        page.wait_for_timeout(100)
        rows[-1]["clicks"] = page.evaluate("held.clicks")       # an arrow's finger, lifted, is a click on that arrow
    page.unroute_all(behavior="ignoreErrors")
    assert not p.errors, p.errors
    p.ctx.close()
    return rows


def lane(args, cells):
    from playwright.sync_api import sync_playwright
    from tests import stop_queue as q
    s = q.Stack()
    try:
        with sync_playwright() as pw:
            b = pw.chromium.launch()
            for name in cells:
                try:
                    rows = cell(s, b, name, args.page == "old")
                except Exception as e:           # a void cell: told, never judged
                    rows = [{"cell": name, "void": f"{type(e).__name__}: {e}"[:400]}]
                with open(args.folder / "hold.jsonl", "a") as f:
                    f.write("".join(json.dumps(r) + "\n" for r in rows))
                s.http.post("/action", json={"action": "STOP"})
            b.close()
    finally:
        s.close()


def faults(r):
    """What breaks a bar in this row: {bar: words}."""
    out = {}
    beside = r["over"].get("side")               # on its side the Look buttons are in the page, not with the control
    moved = {i: w for i, w in r["worst"].items() if w[0] > 1 and not (beside and i in LOOKS)}
    if moved:
        out[1] = f"{max(w[0] for w in moved.values())} px ({len(moved)} of {len(r['ids'])})"
    if r["missed"]:
        out[2] = r["missed"]
    arrow = "clicks" in r and "/joy/" not in r["cell"]
    if r["pressed"] is False or r["lost"] or arrow and r["clicks"] != ["btn-left"]:
        out[3] = [r["pressed"], r["lost"], r.get("clicks")]
    for w in r["over"]["bad"]:
        out.setdefault(6 if "half" in w else 5 if "Clear" in w or "words" in w or "cut" in w or "covered" in w else 4, []).append(w)
    if r["cell"].startswith("360") and r["over"]["picture"] < 120:
        out[7] = r["over"]["picture"]
    d = r.get("detail")
    free = ("#drive-note", "#tilt-record-line") if beside and "scrolled" in r["cell"] else ()
    cut = [k for k, v in d["whole"].items() if not v and k not in free] if d else []
    if cut:
        out.setdefault(5, []).append(f"words not whole: {cut}")
    return out


def tell(folder, every):
    rows = [json.loads(x) for x in (folder / "hold.jsonl").read_text().splitlines()]
    voids = [r for r in rows if "void" in r or sum(r["n"].values()) < LEAST_FRAMES]
    good, count, red = [r for r in rows if r not in voids], {}, {}
    for r in good:
        for bar, words in faults(r).items():
            count[bar] = count.get(bar, 0) + 1
            red.setdefault((bar, r["event"]), []).append((r["cell"], words))
    print(f"{len({r['cell'] for r in good})} cells, {len(good)} events, {sum(sum(r['n'].values()) for r in good)} samples, void {len(voids)}")
    print("the least picture at 360 x 640:", min((r["over"]["picture"] for r in good if r["cell"].startswith("360")), default=None),
          "; the tallest parts:", {k: max(r["over"]["size"].get(k, 0) for r in good) for k in ("battery-banner", "tilt-alert", "drive-note", "tilt-record-line")} if good else "")
    print("events that break a bar:", dict(sorted(count.items())) or "none")
    for (bar, what), got in sorted(red.items()):
        print(f"  bar {bar} {what}: {len(got)} cells", got if every else got[:1])
    for r in voids:
        print("VOID", r["cell"], r.get("event", ""), r.get("void", r.get("n")))


def main():
    a = argparse.ArgumentParser()
    a.add_argument("folder", type=pathlib.Path)
    a.add_argument("--page", choices=("new", "old"), default="new")
    a.add_argument("--lanes", type=int, default=3)
    a.add_argument("--only", help="cells that hold this text")
    a.add_argument("--cells", nargs="*")
    a.add_argument("--read", action="store_true")
    a.add_argument("--all", action="store_true")
    args = a.parse_args()
    args.folder = args.folder.resolve()
    if args.cells:
        return lane(args, args.cells)
    if not args.read:
        args.folder.mkdir(parents=True, exist_ok=True)
        if (args.folder / "hold.jsonl").exists():
            sys.exit("that folder holds a run: name a new one")
        cells = [c for c in CELLS if (args.only or "") in c]
        live = [subprocess.Popen([sys.executable, __file__, str(args.folder), "--page", args.page, "--cells", *cells[i::args.lanes]])
                for i in range(min(args.lanes, len(cells)))]
        bad = [x.wait() for x in live]
        if any(bad):
            print("a lane failed:", bad)
    tell(args.folder, args.all)


if __name__ == "__main__":
    main()
