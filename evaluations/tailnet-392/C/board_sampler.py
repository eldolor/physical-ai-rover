# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.392.C, ON the Jetson: the robot server's own records, for criteria 4 and 5.

Prints one JSON line per sample (`--hz`, default 5) of the robot server's
/health (`--health`, default http://127.0.0.1:8000/health): the last stop's, the
watchdog's last firing's and its last mission trip's times, and the wheel loop's
counts. The server stamps its records with time.monotonic(), which every
process on one Linux machine shares: `at` is that stamp, the same in every row
for one record, and `wall` is it turned into wall time here. `--tailscaled`
adds that process's RSS and CPU seconds.
`--clock` answers each stdin line with the wall time (the desktop's offset).
"""
import argparse
import json
import os
import subprocess
import sys
import time
import urllib.request

HEALTH = "http://127.0.0.1:8000/health"


def wall(at):
    """The wall time of a monotonic stamp, from the tightest of 5 readings of
    both clocks: a pause between the two reads would shift it."""
    best = None
    for _ in range(5):
        a, now, b = time.monotonic(), time.time(), time.monotonic()
        if best is None or b - a < best[0]:
            best = (b - a, now - (a + b) / 2)
    return at + best[1]


def tailscaled():
    pid = subprocess.run(["pidof", "tailscaled"], capture_output=True, text=True).stdout.split()
    if not pid:
        return None
    with open(f"/proc/{pid[0]}/stat") as f:
        parts = f.read().rsplit(")", 1)[1].split()
    with open(f"/proc/{pid[0]}/status") as f:
        rss = next(int(x.split()[1]) for x in f if x.startswith("VmRSS"))
    return {"pid": int(pid[0]), "rss_kb": rss,
            "cpu_s": (int(parts[11]) + int(parts[12])) / os.sysconf("SC_CLK_TCK")}


def sample(health, with_tailscaled):
    row = {"t": time.time()}
    try:
        with urllib.request.urlopen(health, timeout=3) as r:
            h = json.load(r)
        stop, fired, trip = h.get("last_stop_reason"), h["watchdog"]["last_fired"], h["watchdog"]["trip"]
        row.update(
            stop=stop and {"reason": stop["reason"], "driver": stop.get("driver"),
                           "at": stop["at"], "wall": wall(stop["at"])},
            fired=fired and {"during": fired["during"], "driver": fired["driver"],
                             "at": fired["at"], "wall": wall(fired["at"])},
            trip=trip and {"driver": trip["driver"], "at": trip["at"], "wall": wall(trip["at"])},
            refusals=h["refusal_counts"], holder=h["authority_holder"],
            wheel=h["wheel_loop"], revision=(h.get("identity") or {}).get("git_revision"))
    except Exception as e:      # a dropped sample is a row, never a silent gap
        row["error"] = f"{type(e).__name__}: {e}"
    if with_tailscaled:
        row["tailscaled"] = tailscaled()
    return row


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--health", default=HEALTH)
    ap.add_argument("--hz", type=float, default=5.0)
    ap.add_argument("--seconds", type=float, default=None)
    ap.add_argument("--tailscaled", action="store_true")
    ap.add_argument("--clock", action="store_true")
    a = ap.parse_args()
    if a.clock:
        for _ in sys.stdin:
            print(time.time(), flush=True)
        return
    t0 = time.monotonic()
    n = 0
    while a.seconds is None or time.monotonic() - t0 < a.seconds:
        print(json.dumps(sample(a.health, a.tailscaled)), flush=True)
        n += 1
        time.sleep(max(0.0, t0 + n / a.hz - time.monotonic()))


if __name__ == "__main__":
    main()
