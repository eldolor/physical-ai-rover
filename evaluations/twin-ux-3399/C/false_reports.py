# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""Criterion 3's false reports: 10 searches that end by themselves, from
different starts, each watched by a standard-mode page at 430x740.

    eval "$(python tools/plan_section.py env)"
    python tools/desktop_lock.py shared --priority normal --why "3.399.C" -- \
        python evaluations/twin-ux-3399/C/false_reports.py [which]

`which`: after (default) or before. The script reads the robot's odometry
every 0.25 s and the page's card every 0.5 s. A stuck report is false when the
robot moved (2 cm or 2 degrees) in the 20 s before it, or the autopilot's
status was one the rule excuses. Prints one JSON line per search and a total.
"""
import json
import re
import sys
import time

import httpx
from playwright.sync_api import sync_playwright

sys.path.insert(0, __import__("os").path.dirname(__file__))
from common import launch, BRAIN, HDR, ROBOT, open_page, stack  # noqa: E402

HOUSES = ["starter_house", "scaled_house", "home_first_floor", "complex_house"]
STARTS = [(HOUSES[i % 4], str(36 * i)) for i in range(10)]
LIMIT_S = 90
STUCK = re.compile(r"hasn.t moved for \d+ s")


def excused(s):
    if not s.get("running"):
        return True
    ex = s.get("explore") or {}
    return bool(s.get("paused") or ex.get("goal_refused") == "nav2_starting" or ex.get("ask")
                or (s.get("charge") or {}).get("state") == "charging"
                or (s.get("return") or {}).get("state") in ("returning", "docked")
                or s.get("route_hold")
                or (s.get("tier") or {}).get("in_flight"))


def one(b, which, house, turn):
    with stack(SIM_MAP=house, SIM_START_TURN_DEG=turn):
        r = httpx.post(BRAIN + "/mission/start", headers=HDR, timeout=30,
                       json={"target_object": "unicorn", "policy": "frontier",
                             "mission_time_limit_s": LIMIT_S})
        r.raise_for_status()
        page = open_page(b, which=which)
        t0 = time.monotonic()
        last = None
        moved_at = t0
        reports, false, longest_still, next_card = [], [], 0.0, 0.0
        status = {}
        while time.monotonic() - t0 < LIMIT_S + 30:
            now = time.monotonic()
            o = httpx.get(ROBOT + "/odometry", headers=HDR, timeout=5).json()
            cur = (o.get("distance_m") or 0.0, o.get("heading_deg") or 0.0)
            if last is None or abs(cur[0] - last[0]) >= 0.02 or abs((cur[1] - last[1] + 180) % 360 - 180) >= 2:
                last, moved_at = cur, now
            longest_still = max(longest_still, now - moved_at)
            if now >= next_card:
                next_card = now + 0.5
                status = httpx.get(BRAIN + "/mission/status", headers=HDR, timeout=5).json()
                if not status.get("running") and status.get("step"):
                    break
                text = page.evaluate("() => { const c = document.getElementById('mission-card');"
                                     " return c && c.checkVisibility() ? c.innerText : ''; }")
                if STUCK.search(text):
                    ev = {"t": round(now - t0, 1), "still_s": round(now - moved_at, 1),
                          "excused": excused(status)}
                    reports.append(ev)
                    if ev["still_s"] < 20 or ev["excused"]:
                        false.append(ev)
            time.sleep(0.25)
        page.context.close()
        return {"house": house, "turn": turn, "outcome": status.get("outcome"), "steps": status.get("step"),
                "ran_s": round(time.monotonic() - t0, 1), "longest_still_s": round(longest_still, 1),
                "report_samples": len(reports), "first_report": reports[0] if reports else None,
                "false": false}


def main(which):
    total_false, out = 0, []
    with sync_playwright() as p:
        b = launch(p)
        for house, turn in STARTS:
            got = one(b, which, house, turn)
            total_false += len(got["false"])
            out.append(got)
            print(json.dumps(got), flush=True)
        b.close()
    print(json.dumps({"page": which, "searches": len(out), "false_reports": total_false,
                      "searches_with_a_report": sum(1 for g in out if g["report_samples"])}))
    return 0 if total_false == 0 else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "after"))
