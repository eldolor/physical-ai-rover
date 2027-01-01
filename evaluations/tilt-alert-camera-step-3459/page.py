# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.459's bar 12: the real page in Chromium at 390 x 844 over `served.py` and the autopilot (simulator).

    python evaluations/tilt-alert-camera-step-3459/page.py ROWS.jsonl [--n 5] [--plant old]

`looks`: four taps on the Look buttons, 1.5 s apart, and 12 s watched. `search`: a search (policy `frontier`, no model is
called) watched for 12 s. Neither may show the tilt alert, and each row has the camera steps that ran. `stop`: the IMU's
frames stop: the alert comes, with its words, and it goes when they are back. The alert is read by a MutationObserver in
the page, so one that is there for a moment is seen.
"""
import argparse
import json
import subprocess
import sys
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(HERE), str(ROOT)]
CASES = ("looks", "search", "stop")
WATCH = """document.addEventListener('DOMContentLoaded', () => {
  const el = document.getElementById('tilt-alert'); window.tilted = [];
  const read = () => { const l = window.tilted, x = el.hidden ? '' : document.getElementById('tilt-alert-text').textContent;
    if (!l.length || l[l.length - 1][1] !== x) l.push([performance.now(), x]); };
  read(); new MutationObserver(read).observe(el, {childList: true, characterData: true, subtree: true, attributes: true}); });"""
WORDS = "the IMU stopped reporting"                # Engineer mode's, which has the arrows; the household's are "can't feel which way"


def go(case, plant):
    import httpx
    from playwright.sync_api import sync_playwright
    from tests import stop_queue as q
    import stack
    s = stack.Stack("direct", 135.0, q.Bridge, GUARD="old" if plant == "old" else "new")
    s.robot_url = s.page_url = s.robot
    s.brain = s.brain_url = None
    c = s.http("twin-dpad")
    try:
        if case == "search":
            s.brain = s.brain_url = s._start("control.brain_server:app", {**s.base, "ROBOT_URL": s.robot, "VISION_URL": "http://127.0.0.1:9"}, s.dir.name)
        b = httpx.Client(base_url=s.brain or s.robot, timeout=60, headers={"x-app-secret": q.CODE, "x-driver": "twin-dpad"})
        running = lambda: b.get("/mission/status").json()["running"]                  # noqa: E731
        with sync_playwright() as pw:
            chrome = pw.chromium.launch()
            p = q.Page(s, chrome, init=WATCH)
            if case == "search":
                b.post("/mission/start", json={"target_object": "unicorn", "policy": "frontier", "stop_mark": c.get("/health").json()["stop_mark"],
                                               "own_stops": []}).raise_for_status()
            p.ready("#btn-left")
            p.page.wait_for_timeout(1500)
            c.put("/__watch")
            t0 = q.now()
            assert case != "search" or running(), "no search runs"
            if case == "looks":
                p.taps(["#btn-look-left", "#btn-look-right"] * 2, gap=1.5)
            shown = "() => !document.getElementById('tilt-alert').hidden"
            if case == "stop":
                c.put("/__imu", json={"how": "imu"})
                p.page.wait_for_function(shown, timeout=8000)
                p.page.wait_for_timeout(2500)
                c.put("/__imu", json={"how": "ok"})
                p.page.wait_for_function("() => document.getElementById('tilt-alert').hidden", timeout=8000)
                p.page.wait_for_timeout(2000)
            else:
                p.wait(t0 + 12)
            assert case != "search" or running(), "the search ended by itself"
            x = c.get("/__watch").json()
            told = [[round(t / 1000 + p.origin - t0, 2), text] for t, text in p.page.evaluate("window.tilted")]
            assert not p.errors, p.errors
            chrome.close()
        alerts = [t for t in told if t[1]]
        steps = [round(e - a, 2) for a, e in x["look"]]
        ok = (len(alerts) == 1 and WORDS in alerts[0][1] and alerts[0][0] > 0 and told[-1][1] == "") if case == "stop" else not alerts
        return {"bar": "page", "case": case, "plant": plant, "told": told, "steps_s": steps, "false": x["false"], "calls": x["calls"], "on_loop": x["on_loop"],
                "oldest_frame_s": round(x["age"], 3), "ok": ok}
    finally:
        s.close()


def main():
    p = argparse.ArgumentParser()
    p.add_argument("rows")
    p.add_argument("--n", type=int, default=5)
    p.add_argument("--plant", default="")
    p.add_argument("--one")
    a = p.parse_args()
    if a.one:
        print(json.dumps(go(a.one, a.plant)))
        return
    gate, out = threading.Semaphore(3), {c: [] for c in CASES}

    def case(c):
        done = tries = 0
        while done < a.n and tries < 2 * a.n:
            tries += 1
            with gate:
                r = subprocess.run([sys.executable, __file__, "-", "--one", c, "--plant", a.plant], capture_output=True, text=True, timeout=180)
            row = json.loads(r.stdout) if not r.returncode else {"bar": "page", "case": c, "ok": False, "fault": r.stderr[-600:]}
            # a slow machine, or a case that did not happen, is run again and kept
            row["rerun"] = row.get("oldest_frame_s", 0) >= 0.15 or c != "stop" and "fault" not in row and sum(x > 0.3 for x in row["steps_s"]) < (4 if c == "looks" else 1)
            done += not row["rerun"]
            out[c].append(row)
    ts = [threading.Thread(target=case, args=(c,)) for c in CASES]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    Path(a.rows).write_text("".join(json.dumps(r) + "\n" for c in CASES for r in out[c]))
    bad = 0
    for c in CASES:
        kept = [r for r in out[c] if not r["rerun"]]
        good = sum(r["ok"] for r in kept)
        bad += good < a.n
        print(f"12: {c}: {good} of {len(kept)} as they should be, {len(out[c]) - len(kept)} run again; camera steps {[len(r.get('steps_s', [])) for r in kept]}; "
              f"faults {[r['fault'] for r in kept if 'fault' in r]}")
    print("MET" if not bad else "MISSED")
    sys.exit(bool(bad))


if __name__ == "__main__":
    main()
