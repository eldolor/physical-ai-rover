# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.458, steps 3 and 4: what each banner does to the pad and to every STOP, in each state. Uncounted, no bars.

    python evaluations/moving-pad-3458/states.py <folder> [lanes]
    python evaluations/moving-pad-3458/states.py <folder> --read

The events are PLANTED: the robot server's own answers to `/health` and `/battery` reach the page with the one field
changed (`page.route`). The page and its code are as they ship; the servers are `tests/stop_queue.py`'s, in the
simulator. Before an event the place of each control is taken; once the page is still, 9 points of that old place are
asked with `elementFromPoint` (the fifth is the middle). Each event is then taken back, and the same is asked again.
"""
import collections
import json
import pathlib
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(HERE), str(ROOT)]
import recorder  # noqa: E402

SIZES = [(390, 844), (360, 640), (430, 932)]         # the third: a tall phone, where more height is to spare
STATES = ["idle", "scrolled", "driving", "search", "stopped", "lost", "standard", "joystick", "home"]
STANDARD = ("standard", "joystick")          # not Engineer mode: the arrows stand in for a joystick with no wheels; the joystick
PAD = ["btn-stop", "btn-left", "btn-right", "btn-forward", "btn-reverse", "btn-look-left", "btn-look-right"]
STOPS = {"joystick": ["btn-joystick-stop", "joystick"], "home": ["btn-brain-mission"]}
UNUSABLE = {"state": "ok", "unusable": True}
TRIP = {"state": "holding", "last_trip": {"end": "front", "drop_cm": 3.1, "held": "forward"}}
EVENTS = {"tilt-unusable": ("health", UNUSABLE), "tilt-holding": ("health", TRIP),
          "tilt-record-line": ("health", None),            # an answer with `tilt`, after answers with none
          "battery-low": ("battery", "low"), "battery-reserve": ("battery", "reserve")}
MOVES = {"#btn-forward", "#btn-reverse", "#btn-left", "#btn-right", "#joystick", "#joystick-knob", "#world-map", "#btn-remap",
         "#btn-last-seen-go", "#btn-brain-mission", "#btn-guidance"}
CAMERA = {"#btn-look-left", "#btn-look-center", "#btn-look-right", "#btn-tilt-up", "#btn-tilt-down"}

BOXES = """(ids) => { const out = {}; for (const id of ids) { const e = document.getElementById(id), r = e.getBoundingClientRect();
  if (r.height && e.checkVisibility()) out[id] = [r.left, r.top, r.right, r.bottom]; } return out; }"""


def go(folder, state, size):
    from playwright.sync_api import sync_playwright
    from tests import stop_queue as q
    rows, s = [], q.Stack(brain=state in ("search", "home"))
    try:
        return play(s, q, sync_playwright, rows, state, size)
    finally:
        s.close()
        with open(folder / "states.jsonl", "a") as f:
            f.writelines(json.dumps(r) + "\n" for r in rows)


def play(s, q, sync_playwright, rows, state, size):
    import httpx
    running = lambda: httpx.get(s.brain + "/mission/status", headers={"x-app-secret": q.CODE}, timeout=10).json()["running"]      # noqa: E731
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        p = q.Page(s, b, tab="drive", controls="joystick" if state == "joystick" else "buttons", engineer=state != "standard",
                   init=recorder.WATCH + (";localStorage.setItem('vp_debug_readouts', '0')" if state == "joystick" else ""))
        page, plan = p.page, {}

        def answer(route):
            kind = route.request.url.split("?")[0].rsplit("/", 1)[1]
            if plan.get("cut"):
                return route.abort()
            if route.request.url.split("/")[2] != s.robot_url.split("/")[2] or route.request.method != "GET" or kind not in ("health", "battery"):
                return route.continue_()
            try:
                got = route.fetch()
                body = got.json()
            except Exception:                    # the page went away, or the robot is cut off
                return route.abort()
            # The real answer in this container says "unusable" now and then by itself: here only what is planted counts.
            if kind == "health" and isinstance(body.get("tilt"), dict):
                body["tilt"] = {**body["tilt"], "state": "ok", "unusable": False, "record": False, **(plan.get("health") or {})}
                if plan.get("no tilt"):
                    del body["tilt"]
            if kind == "battery":
                level = plan.get("battery", "ok")
                body = {**body, "usable": True, "v": 9.9, "level": level,
                        "ladder": {**body.get("ladder", {}), "level": level, "poweroff_in_s": 250.0 if level == "reserve" else None, "reserve_speed": 20}}
            route.fulfill(response=got, json=body)
        page.set_viewport_size({"width": size[0], "height": size[1]})
        page.route("**/health" if state != "lost" else s.robot_url + "/**", answer)
        page.route("**/battery", answer)
        ids = STOPS.get(state, PAD) + ["btn-stop-bar"]
        if state in ("search", "home"):
            p.s.post("/mission/start", target_object="unicorn", policy="frontier",
                     stop_mark=s.http.get("/health").json()["stop_mark"], own_stops=[])
            page.wait_for_function("() => document.getElementById('btn-brain-mission').textContent === 'Stop'", timeout=20000)
        if state == "home":
            p.tab("home")
        elif state == "joystick":
            page.wait_for_function("() => document.getElementById('joystick').getAttribute('aria-disabled') === 'false'", timeout=20000)
        else:
            p.ready("#btn-left")
        page.wait_for_timeout(1200)

        def settle(shown, sel):
            if sel is None:
                return page.wait_for_timeout(1500)
            page.wait_for_function("([s, on]) => document.querySelector(s).checkVisibility() === on", arg=[sel, shown], timeout=12000)
            page.wait_for_timeout(250)

        def step(name, change, sel, shown):
            if state == "scrolled" and name.endswith(" on"):
                page.evaluate("window.scrollTo(0, 60)")
                page.wait_for_timeout(300)
            assert state not in ("search", "home") or running(), "the search ended by itself"
            old, n = page.evaluate(BOXES, ids), page.evaluate("pad.shifts.length")
            had = {i: page.evaluate("(b) => pad.grid(b)", box) for i, box in old.items()}       # a part can be covered before it
            was = page.evaluate("pad.look()")
            change()
            settle(shown, sel)
            new = page.evaluate(BOXES, ids)
            hits = {i: page.evaluate("(b) => pad.grid(b)", box) for i, box in old.items()}
            after = page.evaluate("pad.look()")
            shifts = page.evaluate("(n) => pad.shifts.slice(n).map(({old, ...x}) => x)", n)
            rows.append({"state": state, "size": size[0], "event": name, "moved": {i: round(new[i][1] - old[i][1], 1) for i in old if i in new and i != "btn-stop-bar"},
                         "gone": [i for i in old if i not in new], "came": {i: page.evaluate("(b) => pad.grid(b)", new[i]) for i in new if i not in old},
                         "hits": hits, "had": {i: g for i, g in had.items() if set(g) != {"#" + i}}, "y": [was["y"]["window"], after["y"]["window"]], "h": [was["h"], after["h"]],
                         "parts": [[x["parts"], x["y"], x["cls"]] for x in shifts]})

        if state == "driving":                   # a held press: what the press itself moves, then the events
            step("the press itself", lambda: p.down(9, p.middle("#btn-left")), None, True)
        if state == "stopped":
            step("the STOP itself", lambda: p.press("#btn-stop"), None, True)
        if state == "lost":                      # with the tilt alert up, then not
            for with_ in (None, "tilt-unusable"):
                if with_:
                    plan["health"] = UNUSABLE
                    settle(True, "#tilt-alert")
                step(f"contact lost ({with_ or 'no banner'})", lambda: plan.update(cut=True), "#drive-note", True)
                page.wait_for_timeout(1500)
                step(f"contact back ({with_ or 'no banner'})", lambda: plan.pop("cut"), "#drive-note", False)
        for name, (kind, what) in EVENTS.items() if state != "lost" else ():
            if what is None and state in STANDARD:      # the line shows there only in an edge test
                continue
            if what is None:                     # Engineer mode always has the line: it goes only with answers that carry no `tilt`
                step(name + " off", lambda: plan.update({"no tilt": True}), "#tilt-record-line", False)
                step(name + " on", lambda: plan.pop("no tilt"), "#tilt-record-line", True)
                continue
            sel = {"health": "#tilt-alert", "battery": "#battery-banner"}[kind]
            step(name + " on", lambda: plan.__setitem__(kind, what), sel, True)
            step(name + " off", lambda: plan.pop(kind), sel, False)
        if state == "home":                      # its Stop over a whole search, with nothing planted, and what it is after
            page.unroute_all(behavior="ignoreErrors")          # from here the real answers, the false alert too
            page.evaluate("""() => { const b = document.getElementById('btn-brain-mission'); window.tops = [];
                const go = () => { const t = Math.round(b.getBoundingClientRect().top * 10) / 10, x = tops[tops.length - 1];
                  if (!x || x[1] !== t || x[2] !== b.textContent) tops.push([Math.round(performance.now()), t, b.textContent]); requestAnimationFrame(go); }; go(); }""")
            page.wait_for_timeout(6000)
            assert running(), "the search ended by itself"
            box = page.evaluate(BOXES, ids)
            p.s.post("/mission/stop")
            page.wait_for_function("() => document.getElementById('btn-brain-mission').textContent !== 'Stop'", timeout=20000)
            page.wait_for_timeout(2500)
            rows.append({"state": state, "size": size[0], "event": "a search, and its end", "moved": {}, "gone": [], "came": {}, "parts": [], "y": [0, 0], "h": [0, 0],
                         "tops": page.evaluate("tops"), "hits": {i: page.evaluate("(b) => pad.grid(b)", b) for i, b in box.items()}})
        if state == "search":                    # the STOP bar goes: what lies at its place
            bar = page.evaluate(BOXES, ["btn-stop-bar"])
            p.s.post("/mission/stop")
            page.wait_for_function("() => document.getElementById('stop-bar').hidden", timeout=20000)
            rows.append({"state": state, "size": size[0], "event": "the bar goes", "moved": {}, "gone": ["btn-stop-bar"], "came": {}, "parts": [],
                         "hits": {"btn-stop-bar": page.evaluate("(b) => pad.grid(b)", bar["btn-stop-bar"])}, "y": [0, 0], "h": [0, 0]})
        if state == "driving":
            p.up(9)
        page.unroute_all(behavior="ignoreErrors")
        errors = p.errors
        p.ctx.close()
        b.close()
    return errors


def tell(folder):
    rows = [json.loads(x) for x in (folder / "states.jsonl").read_text().splitlines()]
    for r in sorted(rows, key=lambda r: (r["size"], STATES.index(r["state"]))):
        print(f"{r['size']} {r['state']:9} {r['event']:28} moved {sorted(set(r['moved'].values()))} offset {r['y'][0]:.0f}->{r['y'][1]:.0f}"
              + (f" gone {r['gone']}" if r["gone"] else "") + (f" came {list(r['came'])}" if r["came"] else ""))
        if "tops" in r:
            print("      its Stop's top over the search:", r["tops"])
        if any(r["moved"].values()):
            print("      steps:", [f"{k} {a}->{b}" for x in r["parts"] for k, a, b, _ in x[0]])
        for i, got in r["hits"].items():
            had = r.get("had", {}).get(i, ["#" + i] * 9)
            if got != had:
                print(f"      {i}: middle {got[4]}; of 9 {dict(collections.Counter(got))}" + (f"; before it {dict(collections.Counter(had))}" if i in r.get("had", {}) else ""))


def main():
    folder = pathlib.Path(sys.argv[1]).resolve()
    if "--one" in sys.argv:
        state, w, h = sys.argv[3:6]
        errors = go(folder, state, (int(w), int(h)))
        sys.exit(f"the page's errors: {errors}" if errors else 0)
    if "--read" not in sys.argv:
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "states.jsonl").unlink(missing_ok=True)
        lanes, live = int((sys.argv[2:] + ["6"])[0]), []
        for state, (w, h) in [(s, z) for s in STATES for z in SIZES]:
            while sum(x.poll() is None for *_, x in live) >= lanes:
                next(x for *_, x in live if x.poll() is None).wait()
            live.append((state, w, subprocess.Popen([sys.executable, __file__, str(folder), "--one", state, str(w), str(h)],
                                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)))
        for state, w, x in live:
            text = x.communicate()[0]
            if x.returncode:
                print("FAILED", state, w, text[-900:])
    tell(folder)


if __name__ == "__main__":
    main()
