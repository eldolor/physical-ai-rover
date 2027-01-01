# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.458.C's judge: does STOP keep its place when the joystick and the arrows change places? The section has the bars.

    python evaluations/moving-pad-3458/one_place.py <folder> [--page new|today|draft] [--plant NAME] [--only 390/std] [--lanes 3]
    python evaluations/moving-pad-3458/one_place.py <folder> --what held|short [--page ...] [--plant NAME]
    python evaluations/moving-pad-3458/one_place.py <folder> --read

A cell is size / mode / scroll / banner. Every cause of a swap but Engineer mode's switch is PLANTED in what the page gets
from the robot server. `new` is the page in `web-twin/`, `today` the page before the step (`one_stop.TODAY`), `draft` stage 1's (`one_stop.py`).
"""
import argparse
import collections
import contextlib
import itertools
import json
import pathlib
import re
import subprocess
import sys
import traceback

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(HERE), str(ROOT)]
import one_stop  # noqa: E402

SIZES = {"360": (360, 640), "390": (390, 844), "430": (430, 932), "320": (320, 568), "844": (844, 390), "640": (640, 360)}
CELLS = ["/".join(c) for c in itertools.product(SIZES, ("std", "eng"), ("top", "scrolled"), ("plain", "env"))]
# Two very short upright screens, where the picture is folded: bars 1 to 4, Engineer mode.
SIZES.update({"320x390": (320, 390), "360x440": (360, 440)})
SHORT = [f"{s}/eng/top/{b}" for s in ("320x390", "360x440") for b in ("plain", "env")]
CELLS += SHORT
CAUSES = {"std": [("the page's own retry", True), ("drive: ros", False), ("drive: direct", True), ("a reconnect, GET /wheels fails", False),
                  ("the retry after it", True), ("a held joystick is refused", False)],
          "eng": [("the switch", False), ("the switch", True)]}
SWAP_MS, EDGE, LEAST, GAP, TURN = 100, 3, 15, 10, 5.0
MOVING = ("joystick", "btn-forward", "btn-left", "btn-right", "btn-reverse")
# A fault planted in the page, to see a bar fail: (file, old, new), on the page with one STOP.
PLANTS = {
    "moved": ("twin.css", None, "\nbody.drive-joystick #btn-stop { margin-bottom: 16px; }"),
    "dead": ("app.js", '    document.body.classList.toggle("drive-joystick", view === "joystick");',
             '    document.body.classList.toggle("drive-joystick", view === "joystick"); document.getElementById("btn-left").disabled = true; joy.el.style.pointerEvents = "none";'),
    "asleep": ("app.js", 'joy.el.setAttribute("aria-disabled", joy.enabled ? "false" : "true");', 'joy.el.setAttribute("aria-disabled", "true");'),
    "no wait": ("app.js", "if (view !== state.driveView && (driveFingers.size || hold.action)) return;   // on release", ""),
    "own row": ("twin.css", None, "\n#btn-stop.danger { grid-column: 1 / -1; grid-row: 1; height: 52px; margin: 0 0 6px; } .joystick-wrap.joystick-wrap, .dpad.dpad { grid-row: 2; }"),
}


def source(page, name):
    if page == "new":
        return (ROOT / "web-twin" / name).read_text()
    return one_stop.draft(name, one_stop.before(name)) if page == "draft" else one_stop.before(name)


def words():
    """The reasons beside the control, as a person reads them."""
    import hold
    return hold.WORDS and {k: v[0] for k, v in hold.WORDS.items()}


def server(page, plant):
    def serve(route, request):
        name = request.url.split("?")[0].rsplit("/", 1)[1] or "index.html"
        text = source(page, name)
        if plant and PLANTS[plant][0] == name:
            _, old, new = PLANTS[plant]
            assert old is None or text.count(old) == 1, (plant, "the plant's place is gone")
            text = text + new if old is None else text.replace(old, new)
        if name == "index.html":
            text = text.replace("<head>", "<head>" + "".join(re.findall(r'<meta name="picar-robot-origin"[^>]*>', route.fetch().text())), 1)
        route.fulfill(body=text, content_type={"html": "text/html", "css": "text/css"}.get(name.rsplit(".", 1)[1], "application/javascript"))
    return serve


WATCH = """(() => { const W = window.place = {on: false, threw: []};
  const stop = () => ['btn-stop', 'btn-joystick-stop'].map((i) => document.getElementById(i)).find((e) => e && e.checkVisibility());
  // Its place, by its middle and its laid-out size: a pressed button is drawn 4 % smaller, which is no move.
  const box = (e) => { const r = e.getBoundingClientRect(), x = (r.left + r.right) / 2, y = (r.top + r.bottom) / 2, w = parseFloat(getComputedStyle(e).width) / 2, h = parseFloat(getComputedStyle(e).height) / 2; return [x - w, y - h, x + w, y + h]; };
  const at = (x, y) => { const e = document.elementFromPoint(x, y), c = e && e.closest('button, #joystick'); return !c ? 'gap' : /^btn-(joystick-)?stop$/.test(c.id) ? 'STOP' : c.id || c.className; };
  addEventListener('pointerdown', (e) => { const b = e.target.closest && e.target.closest('button, #joystick'); W.down = b ? b.id : 'gap'; }, true);
  const look = () => { if (!W.on) return; W.n++; const s = stop();
    const off = s ? Math.max(...box(s).map((v, i) => Math.abs(v - W.box[i]))) : 9999; if (off > W.worst) W.worst = off;
    for (const [x, y] of W.points) { const h = at(x, y); if (h !== 'STOP') W.missed[h] = (W.missed[h] || 0) + 1; else W.hits++; } };
  const port = new MessageChannel(); port.port1.onmessage = look;
  const tick = () => { look(); port.port2.postMessage(0); requestAnimationFrame(tick); }; requestAnimationFrame(tick);
  addEventListener('DOMContentLoaded', () => new MutationObserver(() => { const j = document.body.classList.contains('drive-joystick'); if (W.was !== j) { W.was = j; W.swapped = performance.now(); } })
    .observe(document.body, {attributes: true, attributeFilter: ['class']}));
  W.start = () => { const b = W.box = box(stop()), xs = [b[0] + 8, (b[0] + b[2]) / 2, b[2] - 8], ys = [b[1] + 8, (b[1] + b[3]) / 2, b[3] - 8];
    W.points = ys.flatMap((y) => xs.map((x) => [x, y])); W.n = W.worst = W.hits = 0; W.missed = {}; W.was = document.body.classList.contains('drive-joystick'); W.swapped = null; W.on = true; return b; };
  W.stop = () => { W.on = false; return {n: W.n, hits: W.hits, worst: Math.round(W.worst * 100) / 100, missed: W.missed, swapped: W.swapped}; };
  W.sizes = (moving) => { const s = stop(), b = box(s), size = {stop: b.map((v) => Math.round(v * 10) / 10)}; let gap = 9999;
    for (const id of moving) { const e = document.getElementById(id); if (!e.checkVisibility()) continue; const k = box(e), dx = Math.max(k[0] - b[2], b[0] - k[2], 0), dy = Math.max(k[1] - b[3], b[1] - k[3], 0);
      gap = Math.min(gap, Math.hypot(dx, dy)); size[id] = [k[2] - k[0], k[3] - k[1]].map((v) => Math.round(v * 10) / 10); }
    const c = document.getElementById('fpv-canvas'); size.picture = c.checkVisibility() ? Math.round(c.getBoundingClientRect().height) : 0; return {gap: Math.round(gap * 10) / 10, size}; };
})()"""
JOYSTICK = one_stop.SEEN


class Swapped:
    """The page with its planted causes."""

    def __init__(self, q, s, b, size, mode, env, page, plant, failing):
        self.q, self.plan, self.mode = q, {"ros": False, "no wheels": failing, "refuse": False}, mode
        self.p = q.Page(s, b, controls="joystick", engineer=True, init=WATCH + (";localStorage.setItem('vp_debug_readouts', '0')" if mode == "std" else ""))
        self.page, plan = self.p.page, self.plan

        def health(route, request):
            try:
                got = route.fetch()
                body = got.json()
            except Exception:                    # the page went away
                return route.abort()
            body["drive"] = {**(body.get("drive") or {}), "mode": "ros" if plan["ros"] else "direct"}
            if env:
                body["env_label"] = "staging"
            route.fulfill(response=got, json=body)

        def wheels(route, request):
            if request.method == "GET" and plan["no wheels"]:
                return route.fulfill(status=404, json={"detail": "Not Found"})
            if request.method == "POST" and plan["refuse"]:
                return route.fulfill(json={"executed": False, "reason": "not_the_actuator", "detail": "ROS drives the wheels"})
            route.continue_()
        self.page.set_viewport_size(dict(zip(("width", "height"), SIZES[size])))
        self.page.route("**/health", health)
        self.page.route("**/wheels", wheels)
        if page != "new" or plant:
            self.page.route(re.compile(r"/(app\.js|twin\.css|index\.html)?(\?.*)?$"), server(page, plant))
        self.page.goto(s.page_url, wait_until="load")
        self.p.ready("#btn-look-left")
        self.shown(not failing)
        if env:
            self.page.wait_for_function("() => document.getElementById('env-banner').checkVisibility()", timeout=10000)
        self.page.wait_for_timeout(700)

    def shown(self, joystick, timeout=20000):
        self.page.wait_for_function(JOYSTICK, arg=joystick, timeout=timeout)
        if joystick:                             # its wheels are read
            self.page.wait_for_function("() => document.getElementById('joystick').getAttribute('aria-disabled') === 'false'", timeout=timeout)

    def cause(self, what, joystick):
        plan, page = self.plan, self.page
        if what in ("the page's own retry", "the retry after it"):
            plan["no wheels"] = False
        elif what.startswith("drive"):
            plan["ros"] = not joystick
        elif what.startswith("a reconnect"):
            plan["no wheels"] = True
            page.evaluate("document.getElementById('btn-connect').click()")
        elif what.startswith("a held"):
            plan["refuse"] = True
            x, y = self.p.middle("#joystick")
            self.p.down(9, (x, y))
            self.p.move(9, (x - 80, y))
            page.wait_for_timeout(400)           # refused; the swap waits for the lift
            self.p.up(9)
        else:
            page.evaluate("(j) => document.querySelector(`[data-drive-mode=${j ? 'joystick' : 'buttons'}]`).click()", joystick)

    def close(self):
        self.page.unroute_all(behavior="ignoreErrors")
        self.p.ctx.close()


def drives(r):
    return r["p"] == "/action" and '"STOP"' not in r["body"] or r["p"] == "/wheels" and not one_zero(r["body"]) or r["p"] == "/world/goal"


def one_zero(body):
    from tests import stop_queue as q
    return bool(q.ZERO.search(body))


def finger(w, at):
    """One tap of a finger; when the page saw it land, by the page's clock (ms)."""
    page, n = w.page, w.page.evaluate("window.downs.length")
    w.p.down(1, at)
    page.wait_for_timeout(50)
    w.p.up(1)
    return page.evaluate("(n) => (window.downs.slice(n).find((d) => d[0] === 'pointerdown') || [0, null])[1]", n)


def took(w, s, since):
    """What came of a tap: Stops the robot server got, and drive commands the page sent."""
    stops = w.p.had("/stop", since)
    posts = [r["p"] for r in w.p.net.by.values() if r["m"] == "POST" and r["asked"] >= since]
    return {"on": w.page.evaluate("place.down"), "sent": posts, "stops": len(stops), "drives": [(r["p"], r["body"][:60]) for r in w.p.net.by.values() if r["m"] == "POST" and r["asked"] >= since and drives(r)]}


@contextlib.contextmanager
def kept(rows, name, p, s):
    """What a cell has seen stays when it breaks off. A page that does not come round while both servers answer is a miss, not a void cell."""
    from playwright.sync_api import TimeoutError as Late
    try:
        yield
    except Exception as e:
        traceback.print_exc()
        words = f"{type(e).__name__}: {e}"[:400]
        rows.append({"cell": name, "threw": [words]} if isinstance(e, Late) and answers(s) else {"cell": name, "void": words})
    if p.errors:
        rows.append({"cell": name, "threw": p.errors[:3]})


def answers(s):
    import httpx
    try:
        return all(httpx.get(at + "/health", timeout=5).status_code < 500 for at in (s.robot, s.body))
    except httpx.HTTPError:
        return False


def cell(s, b, name, page="new", plant=None):
    from tests import stop_queue as q
    size, mode, scroll, banner = name.split("/")
    w = Swapped(q, s, b, size, mode, banner == "env", page, plant, failing=mode == "std")
    rows, heading = [], q.Heading(s)
    try:
        with kept(rows, name, w.p, s):
            for i, (what, joystick) in enumerate(CAUSES[mode]):
                w.page.evaluate("(y) => scrollTo(0, y)", 60 if scroll == "scrolled" else 0)
                w.page.wait_for_timeout(150)
                row = {"cell": name, "event": what, "to": "joystick" if joystick else "arrows"}
                x0, y0, x1, y1 = w.page.evaluate("place.start()")
                middle, edge = ((x0 + x1) / 2, (y0 + y1) / 2), (x1 - EDGE, (y0 + y1) / 2)
                first, second = (("middle", middle), ("edge", edge))[::1 if (i + CELLS.index(name)) % 2 else -1]
                w.cause(what, joystick)
                try:
                    w.page.wait_for_function("() => place.swapped !== null", timeout=15000)
                except Exception:
                    rows.append({**row, "never": True})
                    break
                since = q.now()
                landed = finger(w, first[1])
                w.page.wait_for_timeout(250)
                row.update(w.page.evaluate("place.stop()"))
                row["late_ms"] = None if landed is None else round(landed - row["swapped"], 1)
                row["taps"] = {first[0]: took(w, s, since)}
                w.p.idle()
                since = q.now()
                finger(w, second[1])
                w.page.wait_for_timeout(250)
                row["taps"][second[0]] = took(w, s, since)
                w.p.idle()
                row.update(w.page.evaluate("(m) => place.sizes(m)", list(MOVING)))
                row["turned"] = None             # until it has been tried
                rows.append(row)
                # Then it drives: the simulator's own heading, until 5 degrees or 3 s.
                s.http.post("/stop", json={})
                w.page.wait_for_timeout(200)
                t = q.now()
                if joystick:
                    w.shown(True)
                    x, y = w.p.middle("#joystick")
                    w.p.down(6, (x, y))
                    w.p.move(6, (x - 80, y))
                else:
                    finger(w, w.p.middle("#btn-left"))
                while heading.moved(t, q.now()) < TURN + 1 and q.now() - t < 3:
                    w.page.wait_for_timeout(40)
                row["turned"] = round(heading.moved(t, q.now()), 1)
                if joystick:
                    w.p.up(6)
                s.http.post("/stop", json={})
                w.p.idle()
    finally:
        heading.off.set()
        w.close()
    return rows


def held(s, b, size, page="new", plant=None):
    """Bar 6: a finger that is down when the cause comes."""
    from tests import stop_queue as q
    rows = []
    w = Swapped(q, s, b, size, "std", False, page, plant, failing=False)
    try:
        with kept(rows, "held/" + size, w.p, s):
            for on, joystick in itertools.product(("STOP", "the control"), (False, True)):
                stop = "#btn-stop" if joystick or page != "today" else "#btn-joystick-stop"
                at = stop if on == "STOP" else "#btn-left" if joystick else "#joystick"
                since = q.now()
                w.p.down(5, w.p.middle(at))
                w.cause("drive", joystick)
                w.page.wait_for_timeout(2600)        # /health is read every 1 to 2 s
                row = {"cell": "held/" + size, "event": f"a finger on {on}", "to": "joystick" if joystick else "arrows",
                       "waited": w.page.evaluate(JOYSTICK, not joystick), "down": took(w, s, since)}
                lift = q.now()
                w.p.up(5)
                try:
                    w.page.wait_for_function(JOYSTICK, arg=joystick, timeout=5000)
                except Exception:
                    row["never"] = True
                w.page.wait_for_timeout(300)
                row["lift"] = took(w, s, lift)
                rows.append(row)
                s.http.post("/stop", json={})
                w.p.idle()
    finally:
        w.close()
    return rows


def short(s, b, size, page="new", plant=None):
    """Bar 9, at 320 x 390 in Standard mode: both controls."""
    from tests import stop_queue as q
    rows = []
    for joystick in (True, False):
        tilt = {"state": "ok", "unusable": True}
        p = q.Page(s, b, controls="joystick" if joystick else "buttons", engineer=joystick, init=";localStorage.setItem('vp_debug_readouts', '0')")
        g = p.page

        def answer(route, request, tilt=tilt):
            if request.method != "GET":
                return route.continue_()
            got = route.fetch()
            body = got.json()
            if request.url.split("?")[0].endswith("health"):
                body["tilt"] = {**(body.get("tilt") or {}), "record": False, **tilt}
            else:
                body = {"usable": True, "v": 9.9, "level": "reserve", "ladder": {"level": "reserve", "poweroff_in_s": 250.0, "reserve_speed": 20}}
            route.fulfill(response=got, json=body)
        g.set_viewport_size({"width": 320, "height": 390})
        g.route("**/health", answer)
        g.route("**/battery", answer)
        if page != "new" or plant:
            g.route(re.compile(r"/(app\.js|twin\.css|index\.html)?(\?.*)?$"), server(page, plant))
        g.goto(s.page_url, wait_until="load")
        for part in ("#tilt-alert", "#battery-banner"):
            g.locator(part).wait_for(state="visible", timeout=15000)
        g.wait_for_timeout(500)
        name = "short/" + ("joystick" if joystick else "arrows")
        with kept(rows, name, p, s):
            row = {"cell": name, "event": "short", "scrolled": g.evaluate("() => { const c = document.getElementById('drive-over'); c.scrollTop = 999; return c.scrollTop; }")}
            tilt.update(state="backing", unusable=False, backoff_left_cm=4, last_trip={"end": "front", "drop_cm": 3.1, "held": "forward"})
            g.wait_for_function("() => document.getElementById('tilt-alert').dataset.state === 'backing'", timeout=15000)
            row["alert"] = g.evaluate("""() => { const c = document.getElementById('drive-over').getBoundingClientRect(), a = document.getElementById('tilt-alert').getBoundingClientRect();
                return [a.top - c.top, a.top].map((v) => Math.round(v * 10) / 10); }""")
            tilt.update(state="ok", last_trip=None)
            g.locator("#tilt-alert").wait_for(state="hidden", timeout=15000)
            g.route("**/health", lambda r: r.abort())      # no poll writes over the words below
            g.route("**/battery", lambda r: r.abort())
            seen = g.evaluate("(w) => { (%s)(w); return (%s)(); }" % (one_stop.PUT, one_stop.SEE), {"note": one_stop.LOST})["drive-note"]
            row["lost contact"] = [seen["seen"], seen["lines"]]
            x, y = g.evaluate("(w) => { (%s)(w); const c = document.getElementById('drive-over'); c.scrollTop = 0; const r = c.getBoundingClientRect(); return [r.left + 60, r.top + 30]; }" % one_stop.PUT,
                              {"battery": one_stop.BATTERY, "line": one_stop.LINE})
            p.down(3, (x, y))
            for k in range(1, 9):
                p.move(3, (x, y - 5 * k))
                g.wait_for_timeout(16)
            p.up(3)
            g.wait_for_timeout(200)
            row["line cut_px"] = g.evaluate(one_stop.SEE)["tilt-record-line"]["cut_px"]
            row["line under_px"] = g.evaluate("""() => { const c = document.getElementById('drive-over').getBoundingClientRect(), t = document.createRange(); t.selectNodeContents(document.getElementById('tilt-record-line'));
                return Math.round((t.getBoundingClientRect().bottom - c.bottom) * 10) / 10; }""")
            rows.append(row)
        g.unroute_all(behavior="ignoreErrors")
        p.ctx.close()
    return rows


def void(r):
    """Why this row cannot be judged, or None."""
    if "void" in r:
        return r["void"]
    if "n" in r and r["n"] < LEAST:
        return f"{r['n']} samples"
    if "late_ms" in r and (r["late_ms"] is None or r["late_ms"] > SWAP_MS):
        return f"the first tap began {r['late_ms']} ms after the swap"
    return None


def faults(r, today=None):
    """What breaks a bar in this row: {bar: words}. `today`: today's page's row of the same event, for bar 7."""
    if "threw" in r:
        return {0: r["threw"]}
    if r.get("never"):
        return {0: "the swap never came"}
    if r["cell"].startswith("held"):
        want = 1 if "STOP" in r["event"] else 0        # a finger on the control may drive: that is its work
        bad = [k for k, ok in {"swapped under the finger": r["waited"], "Stops as it landed": r["down"]["stops"] == want, "drove": not want or not r["down"]["drives"],
                               "a Stop at the lift": not r["lift"]["stops"], "drove at the lift": "control" in r["event"] or not r["lift"]["drives"]}.items() if not ok]
        return {6: bad} if bad else {}
    if r["cell"].startswith("short"):
        bad = [k for k, ok in {"the column was not scrolled": r["scrolled"] > 0, "the alert is out of sight": r["alert"][0] >= -0.5 and r["alert"][1] >= 0, "lost contact is cut": r["lost contact"][0] >= 2.8,
                               "the line's foot is out of reach": -40 <= r["line under_px"] <= 0.5}.items() if not ok]
        return {9: bad} if bad else {}
    out, z = {}, r["size"]
    if r["worst"] > 1:
        out[1] = r["worst"]
    # At 320 x 390 the STOP bar, which stops the robot too, lies over STOP's foot while it is up: a point there may hit either.
    missed = {k: v for k, v in r["missed"].items() if k != "btn-stop-bar" or not r["cell"].startswith("320x390")}
    if missed:
        out[2] = missed
    if r["gap"] < GAP:
        out[3] = r["gap"]
    taps = {k: v for k, v in r["taps"].items() if v["stops"] != 1 or v["drives"]}
    if taps:
        out[4] = taps
    if r["cell"] in SHORT:
        return out
    if r["turned"] is not None and r["turned"] < TURN:
        out[5] = r["turned"]
    bad = []
    if z["stop"][3] - z["stop"][1] < 87.5:
        bad.append("STOP is low")
    if "joystick" in z and z["joystick"] != [200, 200]:
        bad.append(f"joystick {z['joystick']}")
    bad += [f"{k} {v}" for k, v in z.items() if k.startswith("btn-") and (v[0] < 96 or v[1] < 47)]
    if today and "size" in today:
        if r["cell"].startswith("360") and z["picture"] < today["size"]["picture"]:
            bad.append(f"picture {z['picture']}, today {today['size']['picture']}")
        if not z["picture"] and today["size"]["picture"]:
            bad.append("the picture folds")
        if r["to"] == "joystick" and abs((z["stop"][2] - z["stop"][0]) - (today["size"]["stop"][2] - today["size"]["stop"][0])) > 1:
            bad.append("STOP's width")
    if bad:
        out[7] = bad
    return out


def lane(args, cells):
    from playwright.sync_api import sync_playwright
    from tests import stop_queue as q
    act = {"swap": cell, "held": held, "short": short}[args.what]
    s = q.Stack()
    try:
        with sync_playwright() as pw:
            b = pw.chromium.launch()
            for name in cells:
                try:
                    rows = act(s, b, name, args.page, args.plant)
                except Exception as e:
                    traceback.print_exc()
                    rows = [{"cell": name, "void": f"{type(e).__name__}: {e}"[:400]}]
                with open(args.folder / "rows.jsonl", "a") as f:
                    f.write("".join(json.dumps(r) + "\n" for r in rows))
                s.http.post("/stop", json={})
            b.close()
    finally:
        s.close()


def read(folder):
    return [json.loads(x) for x in (folder / "rows.jsonl").read_text().splitlines()]


def tell(folder, against):
    rows, old = read(folder), {}
    if against:
        old = {(r["cell"], r.get("event"), r.get("to")): r for r in read(against) if not void(r)}
    voids, good = [r for r in rows if void(r)], [r for r in rows if not void(r)]
    red, count = {}, collections.Counter()
    for r in good:
        for bar, words in faults(r, old.get((r["cell"], r.get("event"), r.get("to")))).items():
            count[bar] += 1
            red.setdefault((bar, r.get("event", ""), r.get("to", "")), []).append((r["cell"], words))
    swaps = [r for r in good if "taps" in r]
    print(f"{len({r['cell'] for r in rows})} cells, {len(good)} events, {len(voids)} void", f"; {sum(r['n'] for r in swaps)} samples, at least {min(r['n'] for r in swaps)}; STOP moved by up to {max(r['worst'] for r in swaps)} px; "
          f"the nearest control {min(r['gap'] for r in swaps)} px; first tap {min(r['late_ms'] for r in swaps)} to {max(r['late_ms'] for r in swaps)} ms after the swap; turned at least {min((r['turned'] for r in swaps if r['turned'] is not None), default=None)} degrees" if swaps else "")
    print("events that break a bar (0: the page threw, or no swap):", dict(sorted(count.items())) or "none")
    for (bar, what, to), got in sorted(red.items()):
        print(f"  bar {bar} {what} -> {to}: {len(got)}", got[0])
    for r in swaps:
        if r["cell"].startswith("320x390"):
            print(f"  {r['cell']} -> {r['to']}: points on STOP {r['hits']}, on the STOP bar {r['missed'].get('btn-stop-bar', 0)}; taps " + "; ".join(f"{k} on {v['on']} sent {v['sent']}" for k, v in r["taps"].items()))
    if swaps and not against:
        print("NOT JUDGED: bar 7's picture and STOP's width; give --against and the folder of today's page")
    if len({r["cell"] for r in voids}) > 3:
        print("THE RUN IS VOID: more than 3 void cells")
    for r in voids:
        print("VOID", r["cell"], r.get("event", ""), void(r))


def main():
    a = argparse.ArgumentParser()
    a.add_argument("folder", type=pathlib.Path)
    a.add_argument("--page", choices=("new", "today", "draft"), default="new")
    a.add_argument("--plant", choices=tuple(PLANTS))
    a.add_argument("--what", choices=("swap", "held", "short"), default="swap")
    a.add_argument("--lanes", type=int, default=3)
    a.add_argument("--only", nargs="*", default=[""], help="cells that hold one of these texts")
    a.add_argument("--cells", nargs="*")
    a.add_argument("--against", type=pathlib.Path, help="the folder of today's page, for bar 7's picture")
    a.add_argument("--read", action="store_true")
    args = a.parse_args()
    args.folder = args.folder.resolve()
    if args.cells:
        return lane(args, args.cells)
    if not args.read:
        args.folder.mkdir(parents=True, exist_ok=True)
        if (args.folder / "rows.jsonl").exists():
            sys.exit("that folder holds a run: name a new one")
        cells = {"swap": [c for c in CELLS if any(o in c for o in args.only)], "held": ["360", "390", "430"], "short": ["320"]}[args.what]
        extra = ["--page", args.page, "--what", args.what] + (["--plant", args.plant] if args.plant else [])
        # Standard cells take longest: dealt out first.
        cells.sort(key=lambda c: "/eng/" in c)
        runs = [subprocess.Popen([sys.executable, __file__, str(args.folder), *extra, "--cells", *cells[i::args.lanes]], cwd=ROOT) for i in range(args.lanes) if cells[i::args.lanes]]
        if any([r.wait() for r in runs]):
            sys.exit("a lane failed")
    tell(args.folder, args.against and args.against.resolve())


if __name__ == "__main__":
    main()
