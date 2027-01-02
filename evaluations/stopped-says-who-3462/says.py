# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.462: what the page says of a tapped turn that a stop ended, and who ended it.

    python evaluations/stopped-says-who-3462/says.py OUT_DIR [--runs 5] [--only watchdog,pressed]

Trials, uncounted. 3.455's stack (the real robot server under `drive: ros`, the fake motor board, a stub bridge, a
stand-in for ROS's wheel plugin) with the real page on it: Chromium, 390 by 844, the page's own Turn left and STOP
buttons. No answer and no server code is planted. One JSON row a run, and a screenshot of each cell's first run."""
import argparse
import concurrent.futures
import functools
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "watchdog-cuts-3455")]
import cuts  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

now = time.monotonic
CELLS = {
    # the goal read hangs for 2 s; the plugin dies at 1.7 s; the watchdog ends the turn. Nobody presses Stop.
    "watchdog": dict(faults=cuts.HANG, mute=1.7),
    # the same read; the person presses STOP while the turn waits.
    "pressed": dict(faults=cuts.HANG, stop=0.6),
    # healthy; the plugin pauses, and the person presses STOP before the turn drives.
    "ended": dict(pause=True, stop=0.1),
    # as `ended`, and the stop is the autopilot's (`x-driver: brain`, posted by this script). Nobody presses Stop.
    "brain-stop": dict(pause=True, stop=0.1, by="brain"),
}


def _serve(text, route):
    route.fulfill(body=text, content_type="text/javascript")


def open_page(browser, url, engineer, files=None):
    """`files`: {name: text} of page scripts from another checkout than the server's."""
    page = browser.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2).new_page()
    page.add_init_script("localStorage.setItem('vp_server_url', %s); localStorage.setItem('vp_active_tab', 'drive');"
                         "localStorage.setItem('vp_drive_controls', 'buttons');"
                         "localStorage.setItem('vp_debug_readouts', '%d');" % (json.dumps(url), engineer))
    for name, text in (files or {}).items():
        page.route(f"{url}/{name}*", functools.partial(_serve, text))
    page.goto(url, wait_until="load")
    page.wait_for_function("() => { const b = document.getElementById('btn-left');"
                           " return b && !b.disabled && b.getClientRects().length; }", timeout=20000)
    return page


def one(stack, page, cell, shot):
    c = CELLS[cell]
    stack.mute.clear()
    if not stack.rested():
        raise RuntimeError("the robot was not at rest before the run")
    page.wait_for_timeout(300)                              # the plugin posts again
    left, stop = (page.locator(x).bounding_box() for x in ("#btn-left", "#btn-stop"))

    def tap(box):
        page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        page.mouse.down()
        page.wait_for_timeout(30)
        page.mouse.up()
    n, fired, seq = len(stack.rows), len(stack.fires), (stack.setpoints() or [{"seq": 0}])[-1]["seq"]
    stack.bridge.faults.update(c.get("faults", {}))
    if c.get("pause"):
        stack.mute.set()
        page.wait_for_timeout(30)
    lefts = "[...document.querySelectorAll('#log .entry')].filter(e => /LEFT/.test(e.textContent)).length"
    seen, t0 = page.evaluate(lefts), now()
    stack.tapped = True
    tap(left)
    if "stop" in c:
        page.wait_for_timeout(max(0, 1000 * (t0 + c["stop"] - now())))
        if c.get("by"):
            stack.http.post(stack.url + "/stop", json={}, headers={"x-driver": c["by"]})
        else:
            tap(stop)
    if c.get("pause"):
        page.wait_for_timeout(100)
        stack.mute.clear()
    if "mute" in c:
        page.wait_for_timeout(max(0, 1000 * (t0 + c["mute"] - now())))
        stack.mute.set()
    # this turn's own answer: the line of the run before still shows, and would pass for it
    page.wait_for_function("n => %s > n" % lefts, arg=seen, timeout=15000)
    page.wait_for_timeout(150)
    said = page.evaluate("""() => { const n = document.getElementById('drive-note'), s = document.getElementById('tel-safety'),
        l = [...document.querySelectorAll('#log .entry')].filter(e => /LEFT/.test(e.textContent)).pop();
        return {note: n.textContent, kind: n.dataset.kind, color: getComputedStyle(n).color, safety: s.textContent,
                log: l && l.textContent, log_class: l && l.className, log_title: l && l.title}; }""")
    if shot:
        page.screenshot(path=str(shot))
    rows = stack.rows[n:]
    act = next(r for r in rows if r["p"].endswith("/action"))
    h = stack.http.get(stack.url + "/health").json()["last_stop_reason"] or {}
    return {**said, "answer": {k: json.loads(act["answer"]).get(k) for k in ("executed", "reason", "detail")},
            "stops": [r["driver"] for r in rows if r["p"].endswith("/stop")], "watchdog_polls": len(stack.fires) - fired,
            "drove": any(e["left"] or e["right"] for e in stack.setpoints(seq)),
            "last_stop_reason": [h.get("reason"), h.get("detail")]}


def lane(job):
    cell, engineer, runs, out = job
    rows, stack = [], cuts.Stack("ros", cuts.show.REPO)
    try:
        with sync_playwright() as p:
            page = open_page(p.chromium.launch(), stack.url, engineer)
            for i in range(runs):
                voice = "engineer" if engineer else "standard"
                try:
                    got = one(stack, page, cell, out / f"{cell}-{voice}.png" if i == 0 else None)
                except Exception as e:  # noqa: BLE001 -- kept as a row
                    got = {"broke": f"{type(e).__name__}: {e}"[:300]}
                rows.append({"cell": cell, "voice": voice, "run": i, "counted": False, **got})
    finally:
        stack.close()
    return rows


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("out", type=Path)
    ap.add_argument("--runs", type=int, default=5)
    ap.add_argument("--only", default=",".join(CELLS))
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    jobs = [(c, e, a.runs if not e else min(2, a.runs), a.out) for c in a.only.split(",") for e in (0, 1)]
    with concurrent.futures.ProcessPoolExecutor(3) as x, open(a.out / "rows.jsonl", "a") as f:
        for rows in x.map(lane, jobs):
            for r in rows:
                f.write(json.dumps(r) + "\n")
                print(r["cell"], r["voice"], r["run"], r.get("broke") or [r["note"], r["kind"], r["answer"]["detail"], r["stops"], r["drove"]], flush=True)
