# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.464.A: what the person's page says in each case. The real page in Chromium at 390 x 844 over `served.py` (simulator).

    python evaluations/wheel-loop-stops-vetting-3464/page.py ROWS.jsonl [--only dead,lock] [--shots DIR]

In Engineer mode the Forward arrow is held down, in the standard page the joystick is held forward. The fault comes 1.2 s later,
and the page is read every 0.1 s for 8 s more with the finger still down. A row has each line of text that the page did not show before the fault, with the seconds from the fault, and when
the robot last moved. Numbers in a line are replaced by `#`, so that a reading that changes is not a new line.
"""
import argparse
import concurrent.futures
import json
import re
import signal
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(HERE), str(ROOT)]
CASES = ("ok 0", "pre 0", "vetall 0", "lock 0", "block 1.5", "block 30", "dead 0")


def go(case, engineer, shots):
    import httpx
    import measure
    from playwright.sync_api import sync_playwright
    from tests import stop_queue as q
    kind, for_s = case.split()
    s = measure.Stack("direct")
    s.robot_url = s.page_url = s.robot
    s.brain = s.brain_url = None
    body = httpx.Client(base_url=s.body, timeout=10, headers={"x-app-secret": q.CODE})
    try:
        with sync_playwright() as pw:
            p = q.Page(s, pw.chromium.launch(), controls="buttons" if engineer else "joystick",
                       init=None if engineer else "localStorage.setItem('vp_debug_readouts', '0')")
            if engineer:
                p.ready("#btn-forward")
            else:
                p.page.wait_for_function("() => document.getElementById('joystick').getAttribute('aria-disabled') === 'false'", timeout=30000)
            p.page.wait_for_timeout(2000)
            body.put("/__place", json={"x": 1.5, "y": 6.5, "deg": 90})

            def lines():
                return [re.sub(r"[\d.]+", "#", x).strip() for x in p.page.evaluate("document.body.innerText").splitlines() if x.strip()]
            x0, y0 = p.middle("#btn-forward" if engineer else "#joystick")
            p.page.mouse.move(x0, y0)
            p.page.mouse.down()
            if not engineer:
                p.page.mouse.move(x0, y0 - 35, steps=4)
            before, end = set(), measure.now() + 1.2
            while measure.now() < end:
                before.update(lines())
                p.page.wait_for_timeout(50)
            body.put("/__track")
            t0 = s.http("twin-dpad").put("/__fault", json={"kind": kind, "for_s": float(for_s)}).json()["t"]
            new = []
            while measure.now() < t0 + 8:
                for x in lines():
                    if x not in before:
                        before.add(x)
                        new.append([round(measure.now() - t0, 1), x[:200]])
                p.page.wait_for_timeout(100)
            if shots:
                p.page.screenshot(path=str(Path(shots, f"{kind}-{for_s}-{'engineer' if engineer else 'standard'}-390.png")))
            p.page.mouse.up()
        track = body.get("/__track").json()
        moving = [r[0] for r in track if r[3] or r[4]]
        return {"case": case, "engineer": engineer, "new": new, "last_motion_s": round(moving[-1] - t0, 2) if moving else 0.0,
                "restarts": sum(1 for a, b in zip(track, track[1:]) if not a[3] and b[3])}
    finally:
        s.close()


def main():
    p = argparse.ArgumentParser()
    p.add_argument("rows")
    p.add_argument("--only", default="")
    p.add_argument("--shots", default="")
    p.add_argument("--one")
    a = p.parse_args()
    if a.one:
        case, engineer = a.one.split(",")
        return print(json.dumps(go(case, engineer == "1", a.shots)))

    def run(x):
        r = subprocess.Popen([sys.executable, __file__, "-", "--one", x, "--shots", a.shots], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            out, err = r.communicate(timeout=120)
        except subprocess.TimeoutExpired:
            r.send_signal(signal.SIGINT)        # so that its `finally` closes the servers
            out, err = r.communicate(timeout=30)
        return json.loads(out) if not r.returncode else {"case": x, "fault": err[-800:]}
    cases = [f"{c},{e}" for c in CASES for e in "01" if not a.only or c.split()[0] in a.only.split(",")]
    with concurrent.futures.ThreadPoolExecutor(4) as ex:
        rows = list(ex.map(run, cases))
    Path(a.rows).write_text("".join(json.dumps(r) + "\n" for r in rows))
    for r in rows:
        print(json.dumps(r, indent=None))


if __name__ == "__main__":
    main()
