# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""Criterion 4, byte for byte: every request a STOP bar tap sends with contact
lost mid-search (the autopilot's process ended, the robot cut off by the
page's network, both), on the page before C and after.

    eval "$(python tools/plan_section.py env)"
    python tools/desktop_lock.py shared --priority normal --why "3.399.C" -- \
        python evaluations/twin-ux-3399/C/stop_requests.py

Prints one JSON line per page and state, then whether the lists are equal.
Each request: method, URL, body and every header but the browser's own.
"""
import json
import sys

from playwright.sync_api import sync_playwright

sys.path.insert(0, __import__("os").path.dirname(__file__))
from common import launch, BRAIN, ROBOT, end_brain, open_page, stack, start_search  # noqa: E402

BROWSER_HEADERS = {"user-agent", "accept", "accept-language", "referer", "origin", "sec-ch-ua",
                   "sec-ch-ua-mobile", "sec-ch-ua-platform", "content-length"}


def run(b, which, lost):
    with stack() as procs:
        page = open_page(b, which=which)
        page.wait_for_timeout(2500)
        start_search(page)
        page.wait_for_timeout(2000)
        if lost in ("robot", "both"):
            page.route(ROBOT + "/**", lambda route: route.abort())
        if lost in ("brain", "both"):
            end_brain(procs)
        page.wait_for_timeout(9000)          # the robot goes quiet, the autopilot lost
        sent = []

        def seen(r):
            # The Find box's reading of the running target (rules only) is no stop's.
            if r.method != "GET" and (r.url.startswith(ROBOT) or r.url.startswith(BRAIN)) \
                    and not r.url.endswith("/mission/request/parse"):
                sent.append([r.method, r.url, r.post_data,
                             sorted((k, v) for k, v in r.headers.items() if k not in BROWSER_HEADERS)])
        page.on("request", seen)
        page.click("#btn-stop-bar")
        page.wait_for_timeout(3000)
        toasts = page.eval_on_selector_all(".toast", "els => els.map(e => e.textContent)")
        card = page.evaluate("() => { const c = document.getElementById('mission-card');"
                             " return c.checkVisibility() ? c.innerText : null; }")
        page.context.close()
        return sent, toasts, card


def main():
    got = {}
    with sync_playwright() as p:
        b = launch(p)
        for lost in ("brain", "robot", "both"):
            for which in ("before", "after"):
                sent, toasts, card = run(b, which, lost)
                got[(which, lost)] = sent
                print(json.dumps({"page": which, "lost": lost, "sent": sent, "card": card,
                                  "toasts": toasts}), flush=True)
        b.close()
    same = {lost: got[("before", lost)] == got[("after", lost)] for lost in ("brain", "robot", "both")}
    print(json.dumps({"same": same}))
    return 0 if all(same.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
