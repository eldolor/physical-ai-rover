# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.AD, stage 1: what the browser and the robot server do with a request that the page drops.
Trials, uncounted, on `probe.py`'s stack. No page of ours is open: a few fetch() calls in an empty one.

    python evaluations/twin-ux-3399/AD/mech.py ROWS.jsonl [--runs 3] [--only room,verb] [--over direct,h1,h2]

`room-*`: eight reads out, each held 6 s, so six are on the wire; then a POST /stop, with nothing dropped, with the
reads dropped in the same turn just before it or just after it, or with one of the six dropped. Times are ms from the
turn in which fetch("/stop") was called. `verb-*`: LEFT 90 as `twin-dpad`, dropped 0.4 s into its turn: does the
server hear it, and how far does the body turn? `-2`: a second LEFT waits behind it, both are dropped, and a STOP follows.
"""
import argparse
import json
from pathlib import Path

import httpx
from playwright import sync_api

import probe
from probe import CODE, now

READS = """(url) => { window.ctl = []; window.reads = [];
  for (let i = 0; i < 8; i++) { const c = new AbortController(); window.ctl.push(c);
    window.reads.push(fetch(url + '/health?i=' + i, {signal: c.signal, cache: 'no-store'}).catch(() => 0)); } }"""
STOP = """([url, how, code]) => { const drop = (n) => window.ctl.slice(0, n).forEach((c) => c.abort());
  const stop = () => fetch(url + '/stop', {method: 'POST', body: '{}',
    headers: {'content-type': 'application/json', 'x-driver': 'twin-dpad', 'x-app-secret': code}});
  if (how === 'before') drop(8);
  if (how === 'one') drop(1);
  const out = stop();
  if (how === 'after') drop(8);
  return out.then((r) => r.status); }"""
VERB = """([url, n, code]) => { window.ctl = [];
  for (let i = 0; i < n; i++) { const c = new AbortController(); window.ctl.push(c);
    fetch(url + '/action', {method: 'POST', body: JSON.stringify({action: 'LEFT', angle: 90}), signal: c.signal,
      headers: {'content-type': 'application/json', 'x-driver': 'twin-dpad', 'x-app-secret': code}}).catch(() => 0); } }"""


def room(stack, b, how):
    ctx = b.new_context(ignore_https_errors=True)
    page = ctx.new_page()
    net = probe.Net(page)
    page.goto(stack.page_url + "/manifest.json")
    page.evaluate(STOP, [stack.robot_url, "none", CODE])      # its permission, where it needs one, is asked for already
    page.wait_for_timeout(300)
    stack.slow({"GET": 6.0})
    page.evaluate(READS, stack.robot_url)
    page.wait_for_timeout(700)
    n = len(stack.rows["robot"])
    on_wire = sum(r["p"] == "/health" and "end" not in r and "hung_up" not in r and r["t"] > now() - 1.0 for r in stack.rows["robot"])
    seen = set(net.by)
    page.evaluate(STOP, [stack.robot_url, how, CODE])
    page.wait_for_timeout(200)
    r = next(v for k, v in net.by.items() if k not in seen and v["p"] == "/stop" and v["m"] == "POST")
    had = next(x for x in stack.rows["robot"][n:] if x["p"] == "/stop" and x["m"] == "POST")
    row = {"reads_at_the_server": on_wire, "left": round(1000 * (r["left"] - r["asked"]), 1), "had": round(1000 * (had["t"] - r["asked"]), 1),
           "proto": r["proto"]}
    ctx.close()
    stack.slow()
    return row


def verb(stack, b, n, stop):
    ctx = b.new_context(ignore_https_errors=True)
    page = ctx.new_page()
    page.goto(stack.page_url + "/manifest.json")

    def heading():
        return httpx.get(stack.body + "/truth", timeout=5, headers={"x-app-secret": CODE}).json()["heading_deg"]
    seen, last, turned = len(stack.rows["robot"]), heading(), 0.0
    page.evaluate(VERB, [stack.robot_url, n, CODE])
    t0, dropped, stopped = now(), None, None
    while now() < t0 + 1.4 * n + 1.5:
        page.wait_for_timeout(40)
        h = heading()
        turned, last = turned + (h - last + 180) % 360 - 180, h
        if dropped is None and now() > t0 + 0.4:
            page.evaluate("() => window.ctl.forEach((c) => c.abort())")
            dropped = (now(), turned)
        elif dropped and stop and stopped is None and now() > t0 + 0.6:
            stack.post("/stop")
            stopped = (now(), turned)
    acts = [r for r in stack.rows["robot"][seen:] if r["p"] == "/action" and r["m"] == "POST"]

    def ms(t):
        return None if t is None else round(1000 * (t - dropped[0]))
    row = {"turned_deg": round(turned, 1), "turned_when_dropped": round(dropped[1], 1),
           "turned_when_stopped": stopped and round(stopped[1], 1),
           "server_heard_the_hang_up_ms": [ms(r.get("hung_up")) for r in acts], "server_answered_ms": [ms(r.get("end")) for r in acts],
           "answers": [(r.get("answer") or "")[:90] for r in acts]}
    ctx.close()
    return row


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("rows")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--only", default="room,verb")
    ap.add_argument("--over", default="direct,h1,h2")
    a = ap.parse_args()
    with sync_api.sync_playwright() as p, open(a.rows, "a") as f:
        b = p.chromium.launch()
        for over in (None if x == "direct" else x for x in a.over.split(",")):
            stack = probe.Stack(bool(over), over)
            try:
                jobs = [(f"room-{how}", room, (how,)) for how in ("none", "one", "before", "after")]
                if over != "h1":
                    jobs += [("verb-1", verb, (1, False)), ("verb-2-stop", verb, (2, True))]
                for name, what, args in (j for j in jobs if j[0].split("-")[0] in a.only.split(",")):
                    for i in range(a.runs):
                        try:
                            row = what(stack, b, *args)
                        except Exception as e:  # noqa: BLE001
                            row = {"broke": f"{type(e).__name__}: {e}"[:400]}
                        row = {"case": name, "over": over or "direct", "run": i, "counted": False, **row}
                        f.write(json.dumps(row) + "\n")
                        print(json.dumps(row), flush=True)
            finally:
                stack.close()
