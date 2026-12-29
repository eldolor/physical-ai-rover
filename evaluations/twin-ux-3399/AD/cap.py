# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.399.AD, stage 1: how many motion requests must a page be let have open, so that six quick taps all run?
HTTP posts at the taps' times, no page and no page code. The rule is in the section ("How N is measured").

    python evaluations/twin-ux-3399/AD/cap.py ROWS.jsonl [--runs 10] [--only direct,ros] [--caps 2,3,0]

`foreign.py`'s stack, the bridge healthy. Six LEFT 15 as `twin-dpad`, 250 ms apart by the clock. A tap that finds
`cap` requests open is not sent, ever (0: no cap, as today's page). The 100 ms round trip is the client's: it sleeps
50 ms before each post and 50 ms after each answer, and a request is open from its tap until after the second sleep.
Times are ms from the first tap.
"""
import argparse
import json
import threading
import time

from foreign import Stack, turned
from probe import now

TAPS, GAP_S, TRIP_S, TURN = 6, 0.25, 0.1, {"action": "LEFT", "angle": 15}


def one(s, drive, cap, run):
    s.well()
    time.sleep(1.0)
    before, open_, lock = s.heading(), [0], threading.Lock()
    taps, jobs = [], []

    def send(tap):
        time.sleep(TRIP_S / 2)
        got = s.http.post("/action", json=TURN).json()
        time.sleep(TRIP_S / 2)
        with lock:
            open_[0] -= 1
            tap.update(answered=round(1000 * (now() - t0)), executed=got.get("executed"), reason=got.get("reason"),
                       **{k: v for k, v in (got.get("result") or {}).items() if k in ("turned_deg", "superseded", "stopped_short")})
    t0 = now() + 0.05
    for i in range(TAPS):
        time.sleep(max(0.0, t0 + i * GAP_S - now()))
        with lock:
            tap = {"at": round(1000 * (now() - t0)), "open": open_[0], "sent": not cap or open_[0] < cap}
            open_[0] += tap["sent"]
        taps.append(tap)
        if tap["sent"]:
            jobs.append(threading.Thread(target=send, args=(tap,)))
            jobs[-1].start()
    for j in jobs:
        j.join()
    time.sleep(0.6)
    return {"drive": drive, "cap": cap, "run": run, "counted": False, "sent": sum(t["sent"] for t in taps),
            "turned_deg": turned(before, s.heading()), "taps": taps}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("rows")
    ap.add_argument("--runs", type=int, default=10)
    ap.add_argument("--only", default="direct,ros")
    ap.add_argument("--caps", default="2,3,0")
    a = ap.parse_args()
    for drive in a.only.split(","):             # one stack at a time: what is judged is time
        s = Stack(drive)
        try:
            for run in range(a.runs):
                for cap in map(int, a.caps.split(",")):
                    try:
                        row = one(s, drive, cap, run)
                    except Exception as e:  # noqa: BLE001 -- a run that breaks is a row too
                        row = {"drive": drive, "cap": cap, "run": run, "counted": False, "broke": repr(e)[:300]}
                    with open(a.rows, "a") as f:
                        f.write(json.dumps(row) + "\n")
        finally:
            s.done.set()
            s.close()
