# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.458.B, seen on the way: the joystick gives way to the arrows, and comes back. What lies at each STOP's old place?

    python evaluations/moving-pad-3458/swap.py <out.jsonl>

Standard mode, page at the top, no finger down. Two swaps, each without a tap, PLANTED:
`wheels`: the first `GET /wheels` of the page answers 404, so the arrows stand in, and the page's own retry brings the
joystick back. `drive`: `/health` says `drive: ros`, then `direct` again. Uncounted.
"""
import collections
import json
import pathlib
import sys
import time

sys.path[:0] = [str(pathlib.Path(__file__).resolve().parent), str(pathlib.Path(__file__).resolve().parents[2])]
import hold  # noqa: E402

NINE = """(id) => { const b = document.getElementById(id).getBoundingClientRect(); window.old = [b.left, b.top, b.right, b.bottom]; return window.old.map(Math.round); }"""
HITS = """() => { const [l, t, r, b] = window.old, out = [];
  for (const y of [t + 4, (t + b) / 2, b - 4]) for (const x of [l + 4, (l + r) / 2, r - 4]) { const e = document.elementFromPoint(x, y), k = e && (e.closest('button, #joystick') || e); out.push(k ? k.id || k.className || k.tagName : 'nothing'); }
  return out; }"""
SEEN = "(j) => document.getElementById('joystick-wrap').checkVisibility() === j && document.querySelector('.dpad').checkVisibility() !== j"


def main():
    from playwright.sync_api import sync_playwright
    from tests import stop_queue as q
    s, rows = q.Stack(), []
    try:
        with sync_playwright() as pw:
            b = pw.chromium.launch()
            for name, (w, h) in hold.SIZES.items():
                p = q.Page(s, b, controls="joystick", init=";localStorage.setItem('vp_debug_readouts', '0')")
                page, plan = p.page, {"wheels": True, "ros": False}

                def health(route, request, plan=plan):
                    got = route.fetch()
                    body = got.json()
                    body["drive"] = {**(body.get("drive") or {}), "mode": "ros" if plan["ros"] else "direct"}
                    route.fulfill(response=got, json=body)

                def wheels(route, request, plan=plan):
                    if request.method == "GET" and plan["wheels"]:
                        return route.fulfill(status=404, json={"detail": "Not Found"})
                    route.continue_()
                page.set_viewport_size({"width": w, "height": h})
                page.route("**/health", health)
                page.route("**/wheels", wheels)
                page.goto(s.page_url, wait_until="load")
                page.wait_for_function(SEEN, arg=False, timeout=20000)
                page.wait_for_timeout(1000)
                for cause, change, joystick in (("wheels", {"wheels": False}, True), ("drive", {"ros": True}, False), ("drive", {"ros": False}, True)):
                    stop = "btn-stop" if joystick else "btn-joystick-stop"
                    place, since = page.evaluate(NINE, stop), time.monotonic()
                    plan.update(change)
                    page.wait_for_function(SEEN, arg=joystick, timeout=20000)
                    took = time.monotonic() - since
                    page.wait_for_timeout(300)
                    got = page.evaluate(HITS)
                    rows.append({"size": name, "cause": cause, "way": "to the joystick" if joystick else "to the arrows", "after_s": round(took, 1),
                                 "stop": stop, "place": place, "middle": got[4], "hits": dict(collections.Counter(got))})
                    print(rows[-1])
                page.unroute_all(behavior="ignoreErrors")
                p.ctx.close()
    finally:
        s.close()
    pathlib.Path(sys.argv[1]).write_text("".join(json.dumps(r) + "\n" for r in rows))


if __name__ == "__main__":
    main()
