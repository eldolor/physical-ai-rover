"""3.399.AA, by reading: a tap on Stop while Home's own Start still asks who holds the robot. Copy to tests/ as a
test_*.py and run with -s. 2026-12-29, simulator, cloud container, Chromium, once each on dev's page (0025d66b) and on 30f05eb7:
the button read Stop, the tap sent nothing, the other phone's search ran on, the page said "Start canceled."."""
import json
import urllib.request
from tests.test_ui_second_tap_3399 import *  # noqa: F401,F403
from tests.test_ui_second_tap_3399 import _status, browser, home, servers, twin_server, free_port  # noqa
for _k in [k for k in list(globals()) if k.startswith("test_")]:
    del globals()[_k]
def test_race(home, servers):
    p = searching(home, servers)
    held, on = [], [False]
    def status(route):
        if on[0]: held.append(route)
        else: route.fallback()
    p.page.route(p.s.brain + "/mission/status", quiet(status))
    since = end(p, "elsewhere")
    on[0] = True
    p.page.wait_for_timeout(2300)
    health = []
    p.page.route(p.s.robot + "/health", quiet(lambda r: health.append(r)))
    p.sent.clear()
    p.tap(START)
    p.page.wait_for_timeout(200)
    req = urllib.request.Request(p.s.brain + MST, method="POST", data=json.dumps({"target_object": "unicorn", "policy": "frontier"}).encode(),
                                 headers={"x-app-secret": CODE, "content-type": "application/json"})
    urllib.request.urlopen(req, timeout=10)
    on[0] = False
    for r in held: r.fallback()
    p.page.wait_for_timeout(600)
    look = "() => { const b = document.getElementById('btn-brain-mission'); return [b.textContent, b.disabled, b.className]; }"
    print("DBG button", p.page.evaluate(look), p.sent)
    p.tap(START)
    p.page.wait_for_timeout(1500)
    print("DBG after the tap", p.sent, _status(p.s.brain)["running"])
    p.page.unroute(p.s.robot + "/health")
    for r in health: r.fallback()
    p.page.wait_for_timeout(2500)
    print("DBG health back", p.sent, _status(p.s.brain)["running"], p.page.evaluate(look), p.page.evaluate("window.said.slice(-3)"))
