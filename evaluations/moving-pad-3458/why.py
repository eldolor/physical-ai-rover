# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.458, step 2: why the tilt alert comes by itself, and what it does to the pad. NOTHING IS PLANTED. Uncounted.

    python evaluations/moving-pad-3458/why.py ROWS.jsonl        six cases, three at a time, about a minute

12 s of each: the page alone, eight taps on Turn left, four on the Look buttons, a search watched. `/health` is read
every 30 ms beside the page, and every `/action` the robot server had is kept. `inside`: of the spells in which
`/health` called the IMU quiet, how many lie in a camera step (or end at most 60 ms after it).
"""
import collections
import itertools
import json
import pathlib
import subprocess
import sys
import threading

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(HERE), str(ROOT)]
import recorder  # noqa: E402

CASES = ["still 390 844", "turns 390 844", "looks 390 844", "looks 430 932", "search 390 844", "search 430 932"]
LOOKS = ("LOOK_LEFT", "LOOK_RIGHT", "LOOK_CENTER")


def go(what, w, h):
    import httpx
    from playwright.sync_api import sync_playwright
    from tests import stop_queue as q
    s, got, off, fault = q.Stack(brain=what == "search"), [], threading.Event(), []

    def read():
        try:
            reads()
        except Exception as e:                   # a reader that died has seen nothing, and "no spell" would pass
            fault.append(repr(e))

    def reads():
        with httpx.Client(base_url=s.robot, headers={"x-app-secret": q.CODE}, timeout=30) as c:
            while not off.wait(0.03):
                h = c.get("/health").json()
                got.append((q.now(), h["tilt"]["unusable"], h["motor_board"]["age_s"], h["motor_board"]["imu_dropped"]))
    running = lambda: httpx.get(s.brain + "/mission/status", headers={"x-app-secret": q.CODE}, timeout=10).json()["running"]      # noqa: E731
    try:
        return watch(q, s, got, off, fault, read, running, sync_playwright, what, w, h)
    finally:
        off.set()
        s.close()


def watch(q, s, got, off, fault, read, running, sync_playwright, what, w, h):
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        p = q.Page(s, b, init=recorder.WATCH)
        p.page.set_viewport_size({"width": w, "height": h})
        if what == "search":
            s.post("/mission/start", target_object="unicorn", policy="frontier", stop_mark=s.http.get("/health").json()["stop_mark"], own_stops=[])
        p.ready("#btn-left")
        p.page.wait_for_timeout(1500)
        t0, t = q.now(), threading.Thread(target=read, daemon=True)
        t.start()
        assert what != "search" or running(), "no search runs"
        if what == "turns":
            p.taps(["#btn-left"] * 8)
        if what == "looks":
            p.taps(["#btn-look-left", "#btn-look-right"] * 2, gap=1.5)
        p.wait(t0 + 12)
        off.set()
        t.join(40)
        assert not fault and not t.is_alive() and got[-1][0] - t0 > 11, ("the reader did not see it all", fault)
        assert what != "search" or running(), "the search ended by itself"
        shifts = [x for x in p.page.evaluate("pad.shifts") if x["t"] / 1000 + p.origin >= t0]
        since = lambda x: round(x - t0, 2)               # noqa: E731
        acts = [(json.loads(r.get("body") or "{}").get("action", ""), since(r["t"]), since(r.get("end") or q.now()))
                for r in s.rows["robot"] if r["m"] == "POST" and r["p"] == "/action" and r["t"] >= t0 - 2]
        spells = [(since(g[0][0]), since(g[-1][0])) for k, g in ((k, list(g)) for k, g in itertools.groupby(got, lambda x: x[1])) if k]
        steps = []                               # camera steps, those that follow one another within 60 ms as one
        for a, x, y in sorted(acts, key=lambda v: v[1]):
            if a in LOOKS:
                if steps and x <= steps[-1][1] + 0.06:
                    steps[-1][1] = max(y, steps[-1][1])
                else:
                    steps.append([x, y])
        inside = sum(any(x <= u0 and u1 <= y + 0.06 for x, y in steps) for u0, u1 in spells)
        b.close()
    moved = [[round(x["t"] / 1000 + p.origin - t0, 2), x["moved"].get("btn-stop"), [y[0] for y in x["parts"]], x["old"]["btn-stop"][4]] for x in shifts]
    return {"case": what, "size": w, "reads": len(got), "unusable_reads": sum(x[1] for x in got), "spells": spells, "inside": inside,
            "oldest_frame_s": max(x[2] for x in got), "imu_dropped": max(x[3] for x in got), "actions": acts,
            "shifts": moved}            # [s, px of STOP, what changed, what the middle of STOP's old place hit]


def main():
    if sys.argv[1] == "--one":
        print(json.dumps(go(sys.argv[2], int(sys.argv[3]), int(sys.argv[4]))))
        return
    live, rows = [], []
    for i in range(0, len(CASES), 3):
        live = [subprocess.Popen([sys.executable, __file__, "--one", *c.split()], stdout=subprocess.PIPE, text=True) for c in CASES[i:i + 3]]
        for c, x in zip(CASES[i:i + 3], live):
            text = x.communicate(timeout=150)[0]
            if x.returncode:
                print("FAILED", c)
            else:
                rows.append(json.loads(text))
    pathlib.Path(sys.argv[1]).write_text("".join(json.dumps(r) + "\n" for r in rows))
    for r in rows:
        print(f"{r['case']} {r['size']}: {len(r['spells'])} spells, {r['inside']} in a camera step; oldest frame {r['oldest_frame_s']} s, IMU frames dropped "
              f"{r['imu_dropped']}; actions {dict(collections.Counter(a for a, *_ in r['actions']))}; {len(r['shifts'])} shifts "
              f"{dict(collections.Counter((str(x[1]), x[3]) for x in r['shifts']))}")


if __name__ == "__main__":
    main()
