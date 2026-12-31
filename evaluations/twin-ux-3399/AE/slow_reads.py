# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.AE, stage 1: what the page's own slow reads do to a held press and to a watched search.
Trials, uncounted. No page and no server code is changed.

    python evaluations/twin-ux-3399/AE/slow_reads.py ROWS.jsonl [--only hold-r3,search-r3] [--runs 3] [--lanes 3]
    python evaluations/twin-ux-3399/AE/slow_reads.py ROWS.jsonl --table

3.399.AD's scene as it stands (`tests/stop_queue.py`, `AD/probe.py`, `AD/held.py`): the real page in Chromium over the
real robot server on the fake motor board, whose reads are held at the server. `/wheels` is never held, neither its posts
nor the one read of the wheels' size. The watchdog's record is the server's own (`/health`: `watchdog.last_fired`), read
every 0.1 s past the page, as driver `ros`, which `held.py` neither slows nor lists. Motion is the simulator's true heading.
Times are ms; Chromium's clock and `time.monotonic()` are one clock here.
"""
import argparse
import collections
import concurrent.futures
import json
import multiprocessing
import subprocess
import sys
import threading
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tests"))
import stop_queue as sq  # noqa: E402

now, HOLD_S, WATCH_S, SETTLE_S = sq.now, 8.0, 15.0, 3.0
# hold: a held LEFT, joy: a held joystick, search: a watched search with nothing pressed. r: seconds that each read takes.
# std: standard mode. h1, h2: one address for both servers, a page of another origin, over that protocol.
CELLS = {f"{kind}-r{r}": {"kind": kind, "r": r} for kind in ("hold", "joy", "search") for r in (0, 1, 2, 3)}
CELLS |= {"joy-std-r3": {"kind": "joy", "r": 3, "engineer": False}, "hold-h2-r3": {"kind": "hold", "r": 3, "over": "h2"},
          "hold-h1-r3": {"kind": "hold", "r": 3, "over": "h1"}, "search-h1-r3": {"kind": "search", "r": 3, "over": "h1"}}
# after the first 16: the longest read that /health and /battery (3 s limits) still answer in, reads that all but hang,
# and a press while a search is watched
CELLS |= {"hold-r2.5": {"kind": "hold", "r": 2.5}, "joy-r2.5": {"kind": "joy", "r": 2.5}, "hold-r10": {"kind": "hold", "r": 10},
          **{f"hold-search-r{r}": {"kind": "hold", "r": r, "search": True} for r in (0, 1, 2)}}


class Fired(threading.Thread):
    """Each time the robot server's watchdog stopped the motors, by its own record."""

    def __init__(self, stack):
        super().__init__(daemon=True)
        self.s, self.at, self.off = stack, [], threading.Event()
        self.start()

    def run(self):
        with httpx.Client(base_url=self.s.robot, headers={"x-driver": "ros", "x-app-secret": sq.CODE}, timeout=5) as c:
            while not self.off.wait(0.1):
                f = c.get("/health").json()["watchdog"]["last_fired"]
                if f and (not self.at or self.at[-1] != f["at"]):
                    self.at.append(f["at"])


def scene(stack, browser, name):
    c = CELLS[name]
    # standard mode's own joystick: stop_queue.Page refuses it the wheels' size, so the switch is set by hand
    p = sq.Page(stack, browser, tab="home" if c["kind"] == "search" else "drive",
                controls="joystick" if c["kind"] == "joy" else "buttons",
                init=None if c.get("engineer", True) else "localStorage.setItem('vp_debug_readouts', '0')")
    fired = turned = None
    try:
        if c["kind"] == "search" or c.get("search"):
            mark = httpx.get(stack.robot + "/health", timeout=5).json()["stop_mark"]
            got = stack.post("/mission/start", target_object="unicorn", policy="frontier", stop_mark=mark, own_stops=[]).json()
            assert got.get("status", got).get("running"), f"no search: {got}"
            p.page.wait_for_function("() => document.getElementById('btn-brain-mission').textContent === 'Stop'", timeout=15000)
        if c["kind"] == "joy":
            p.page.wait_for_function("() => document.getElementById('joystick').getAttribute('aria-disabled') === 'false'", timeout=20000)
            p.see("#joystick")
        elif c["kind"] == "hold":
            p.ready(sq.LEFT)
            p.see(sq.LEFT)
        p.page.wait_for_timeout(1500)
        stack.slow({"GET": float(c["r"]), "/wheels": 0} if c["r"] else {})
        p.page.wait_for_timeout(1000 * SETTLE_S)
        fired, turned = Fired(stack), sq.Heading(stack)
        if c["kind"] == "search":
            a = now()
            p.page.wait_for_timeout(1000 * WATCH_S)
            b = now()
        else:
            x, y = p.middle(sq.LEFT if c["kind"] == "hold" else "#joystick")
            n = p.page.evaluate("window.downs.length")
            p.down(1, (x, y))
            if c["kind"] == "joy":
                p.move(1, (x - 40, y - 2))
            a = p.began(n, "pointerdown")
            p.wait(a + HOLD_S)
            n = p.page.evaluate("window.downs.length")
            p.up(1)
            b = p.began(n, "pointerup")
            p.page.wait_for_timeout(3500)              # the zero, also one that waits
        row = facts(p, c, a, b, fired, turned)
        assert not p.errors, p.errors
        return row
    finally:
        for t in (fired, turned):
            if t:
                t.off.set()
                t.join()
        p.rest()


def facts(p, c, a, b, fired, turned):
    def ms(t, since=a):
        return None if t is None else round(1000 * (t - since), 1)
    ours = {p.s.robot_url.split("//")[1], (p.s.brain_url or "//").split("//")[1].split("/")[0]}
    reads = [r for r in p.net.by.values() if r["m"] == "GET" and r["at"] in ours and "/mission/" not in r["p"]]
    mine = [r for r in reads if r["at"] == p.s.robot_url.split("//")[1] and r["asked"] < b]
    most = {k: sq.most_open([r for r in mine if (r["over"] or 9e9) > a and k in ("all", r["p"])], "asked", "over")
            for k in ["all", *sorted({r["p"] for r in mine if (r["over"] or 9e9) > a})]}
    out = {"open_reads_most": most, "answered_in_it": dict(collections.Counter(
        r["p"] for r in mine if r["over"] and not r.get("failed") and a <= r["over"] <= b)),
        "frames_in": [ms(r["over"]) for r in mine if r["p"] == "/frame" and r["over"] and not r.get("failed") and a <= r["over"] <= b],
        "said_lost": [x[1] for x in p.said("line", a) if "contact" in x[1].lower() or "reach" in x[1].lower()]}
    if c["kind"] == "search":
        asks = [r for r in p.net.by.values() if r["p"].endswith("/mission/status")]
        polls = sorted((r for r in asks if r["m"] == "GET" and r["over"] is not None and not r.get("failed") and a <= r["over"] <= b),
                       key=lambda r: r["over"])
        came = [ms(r["over"]) for r in polls]
        out["status_in"] = len(polls)                  # the poll's own GETs; no permission asked for (OPTIONS)
        out["status_any_method"] = dict(collections.Counter(r["m"] for r in asks if r["over"] is not None and a <= r["over"] <= b))
        out["status_polls"] = [[ms(r["asked"]), ms(r["left"]), ms(r["over"])] for r in polls]
        out["status_longest_gap"] = round(max([y - x for x, y in zip(came, came[1:])] or [0]), 1)
        return out
    posts = sorted((r for r in p.net.by.values() if r["m"] == "POST" and r["p"] == "/wheels" and r["asked"] >= a), key=lambda r: r["asked"])
    had = [r for r in p.s.rows["robot"] if r["m"] == "POST" and r["p"] == "/wheels" and r["driver"] == "twin-dpad" and r["t"] >= a]
    zeros = [r for r in had if sq.ZERO.search(r.get("body", ""))]
    drives = [r for r in had if r not in zeros]
    ts = [r["t"] for r in drives]
    asked = [r for r in posts if not sq.ZERO.search(r["body"])]
    lift = [r for r in posts if sq.ZERO.search(r["body"])]
    still = [x for (x, h), (y, g) in zip(turned.at, turned.at[10:]) if ts and ts[0] + 0.3 <= x <= b and abs(g - h) < 0.05]
    seen = [x for x, _ in turned.at if ts and ts[0] + 0.3 <= x <= b]
    out.update(posts=[[ms(r["asked"]), ms(r["left"]), ms(r["over"])] for r in asked], had=[ms(t) for t in ts],
               longest_wait=max([ms(r["left"], r["asked"]) for r in asked if r["left"]] or [None], key=lambda x: x or 0),
               longest_gap=max([ms(y, x) for x, y in zip(ts, [*ts[1:], b]) if x < b] or [None], key=lambda x: x or 0),
               watchdog=[ms(t) for t in fired.at if ts and ts[0] < t < (zeros[0]["t"] if zeros else b)],
               watchdog_held=[ms(t) for t in fired.at if ts and ts[0] < t < b],
               still_pct=round(100 * len(still) / len(seen), 1) if seen else None, turned_deg=round(turned.moved(a, b), 1),
               way_deg=round(sum(abs(g - h) for (x, h), (_, g) in zip(turned.at, turned.at[1:]) if a <= x <= b), 1),
               zero_left=ms(lift[0]["left"], b) if lift else None, zero_had=ms(zeros[0]["t"], b) if zeros else None,
               open_at_longest=None)
    slowest = max((r for r in asked if r["left"]), key=lambda r: r["left"] - r["asked"], default=None)
    if slowest:
        out["open_at_longest"] = dict(collections.Counter(f"{r['m']} {r['p']}" for r in p.open_at(slowest["asked"] + 0.001) if r is not slowest))
    return out


def write(out, row):
    with open(out, "a") as f:
        f.write(json.dumps(row) + "\n")


def lane(cell, runs, out, sha):
    from playwright import sync_api
    c, stack = CELLS[cell], None
    try:
        with sync_api.sync_playwright() as pw:
            stack = sq.Stack(bool(c["kind"] == "search" or c.get("search") or c.get("over")), c.get("over"))
            b = pw.chromium.launch()
            for i in range(runs):
                try:
                    row = scene(stack, b, cell)
                except Exception as e:  # noqa: BLE001 -- a trial that broke is a row that says so
                    row = {"broke": f"{type(e).__name__}: {e}"[:500]}
                row = {"cell": cell, "run": i, "dev": sha, "counted": False, **row}
                write(out, row)
                print(cell, i, row.get("broke") or {k: row.get(k) for k in ("longest_wait", "longest_gap", "watchdog", "still_pct", "open_reads_most")},
                      flush=True)
    except Exception as e:  # noqa: BLE001
        write(out, {"cell": cell, "dev": sha, "counted": False, "broke": f"the stack: {type(e).__name__}: {e}"[:900]})
        print(cell, "the stack broke:", f"{type(e).__name__}: {e}"[:900], flush=True)
    finally:
        if stack:
            stack.close()


def table(path):
    by = {}
    for r in map(json.loads, open(path)):
        by.setdefault(r["cell"], []).append(r)

    def span(v):
        v = [x for x in v if x is not None]
        return "-" if not v else f"{min(v):.0f} to {max(v):.0f}"
    for cell in [c for c in CELLS if c in by]:
        ok = [r for r in by[cell] if "broke" not in r]
        print(f"{cell}: {len(ok)} runs, {len(by[cell]) - len(ok)} broke")
        if ok and "had" in ok[0]:
            print("   ", "; ".join(f"{k} {span([r[k] for r in ok])}" for k in ("longest_wait", "longest_gap", "still_pct", "way_deg", "zero_left", "zero_had")),
                  "; drive posts had", span([len(r["had"]) for r in ok]), "; watchdog", [len(r["watchdog_held"]) for r in ok])
        for k in ("open_reads_most", "answered_in_it"):
            print("   ", k, {q: span([r[k].get(q, 0) for r in ok]) for q in sorted({q for r in ok for q in r[k]})})
        print("    said:", sorted({w for r in ok for w in r["said_lost"]}), "status", [r["status_in"] for r in ok if "status_in" in r])


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("rows")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--lanes", type=int, default=3)
    ap.add_argument("--only", default=",".join(CELLS))
    ap.add_argument("--table", action="store_true")
    a = ap.parse_args()
    if a.table:
        sys.exit(table(a.rows))
    head = subprocess.run(["git", "rev-parse", "--short=9", "origin/dev"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    # a process each: the scene sets a variable of its environment as it starts
    with concurrent.futures.ProcessPoolExecutor(a.lanes, mp_context=multiprocessing.get_context("spawn"), max_tasks_per_child=1) as x:
        for f in [x.submit(lane, cell, a.runs, a.rows, head) for cell in a.only.split(",")]:
            f.result()
