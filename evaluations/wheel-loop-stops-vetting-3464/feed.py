# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.464.A: does a thread of ours feed the board's heartbeat once nobody re-sends the wheel command? `HardwareRobot` over the
fake motor board, in this process: no robot server, so nothing but its own threads (the serial reader, the web route's sender)
is left after the last send. Simulator, uncounted.

    python evaluations/wheel-loop-stops-vetting-3464/feed.py ROWS.jsonl [--n 15]

`serial`; `web`, every answer 30 ms late; `web-lossy`, one answer in six 150 ms late, past the sender's 100 ms patience, so
that it sends the newest command again (a rate of this file's own, far above the Rover's 2.3% of 3.353); `web-one`, only the
answer to the last send 150 ms late. One run: 0.2 m/s sent every 50 ms for 0.6 to 0.8 s, until the board turns the wheels, then nothing. The row: seconds
from the last send to the board's zero, what caused it, and the wheel commands that reached the board after the last send.
"""
import json
import random
import statistics
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
ROUTES = ("serial", "web", "web-one", "web-lossy")


def one(route, seed):
    from robot.hardware_robot import HardwareRobot
    from sim.fake_esp32 import FakeEsp32, FakeEsp32Http
    from sim.maps.scaled_house import build_scaled_world
    from sim.mock_robot import MockRobot
    rng = random.Random(seed)
    body = MockRobot(build_scaled_world(), render=False)
    board = FakeEsp32(body)
    at, touch = [], board._touch
    board._touch = lambda: (at.append(time.monotonic()), touch())[1]
    lose = {"n": 0}

    def delay():
        if route == "web-lossy":
            return rng.choice((0.03,) * 5 + (0.15,))
        lose["n"] -= 1
        return 0.15 if lose["n"] == 0 else 0.03
    face = None if route == "serial" else FakeEsp32Http(board, delay_s=delay)
    robot = HardwareRobot(board.path, sensors=body, command_url=face and face.url)
    try:
        while not robot.get_wheel_state()["usable"]:
            time.sleep(0.01)
        w, end = 0.2 / robot.wheel_radius_m, time.monotonic() + rng.uniform(0.6, 0.8)
        while time.monotonic() < end or board.setpoint[0] == 0:      # driving at the last send
            try:
                robot.set_wheel_velocity(w, w)
            except RuntimeError:                 # the route went stale: the body zeroed itself
                pass
            time.sleep(0.05)
        lose["n"] = 1 if route == "web-one" else 0
        robot.advance(0.05)
        last = time.monotonic()
        time.sleep(1.5)
        seq = board.setpoint_history()[-1]
        return {"route": route, "seed": seed, "stop_s": round(seq[1] - last, 3), "cause": seq[3], "zero": seq[2] == (0.0, 0.0),
                "after": sum(t > last for t in at)}
    finally:
        robot.close()
        if face:
            face.close()
        board.close()


def main():
    if sys.argv[1] == "--one":
        for i in range(int(sys.argv[3])):
            print(json.dumps(one(sys.argv[2], i)), flush=True)
        return
    n = sys.argv[sys.argv.index("--n") + 1] if "--n" in sys.argv else "15"
    ps = [subprocess.Popen([sys.executable, __file__, "--one", r, n], stdout=subprocess.PIPE, text=True) for r in ROUTES]
    rows = [json.loads(x) for p in ps for x in p.communicate()[0].splitlines()]
    if any(p.returncode for p in ps) or len(rows) != len(ROUTES) * int(n):
        raise SystemExit(f"only {len(rows)} of {len(ROUTES) * int(n)} runs came back")
    Path(sys.argv[1]).write_text("".join(json.dumps(r) + "\n" for r in rows))
    for route in ROUTES:
        rs = [r for r in rows if r["route"] == route]
        x = [r["stop_s"] for r in rs]
        print(f"{route}: {len(rs)} runs, stop {min(x)} to {max(x)} s, median {statistics.median(x)}; wheel commands after the last send: "
              f"{min(r['after'] for r in rs)} to {max(r['after'] for r in rs)}; causes {sorted({r['cause'] for r in rs})}; zero at the end {sum(r['zero'] for r in rs)}")


if __name__ == "__main__":
    main()
