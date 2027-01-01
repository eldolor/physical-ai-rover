# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/manual_contact_runs_3331.py

PLAN-ros-alignment.md 3.331.C, run by hand: the scripted driver
(`tools/rover/contact_runs.py`) against the real robot server on the fakes
(`SIM_MOTOR_BOARD=fake`, `SIM_LIDAR=fake`, the frame log on), the way the
run-book's day runs it, a person's carrying-back replaced by `--return`.

    python tests/manual_contact_runs_3331.py all --firmware fork      # C1: every condition once
    python tests/manual_contact_runs_3331.py all --firmware stock     # C1: the fallback
    python tests/manual_contact_runs_3331.py first                    # C7: each block's first run
    python tests/manual_contact_runs_3331.py press                    # the press's travel on the fakes

Prints one line per block and writes the run logs and the frame log under
`--out` (default: a new temporary directory). Run under the desktop lock,
shared (`python tools/desktop_lock.py shared --why 3.331.C -- python ...`).

`FakeStack` is also what `tests/test_contact_runs_3331.py` drives.
"""

import argparse
import glob
import json
import os
import secrets
import signal
import subprocess
import sys
import tempfile
import time

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO_ROOT)

from tests.ports import free_port              # noqa: E402 (3.426: kept until its server binds)
from tools.rover import contact_runs as cr      # noqa: E402

# scaled_house's start faces east along row 4: 5.8 m of open floor through
# two 90 cm doors, the open lane the criteria name.
LANE_MAP = "scaled_house"
START_TIMEOUT_S = 90


class FakeStack:
    """The body, two sensor programs, the fake D500 on a pty and the robot
    server (`ROBOT_DRIVE=direct`, `WORLD_MODE=none`, the frame log on), each
    its own program, as `test_day rehearse` starts them."""

    def __init__(self, run_dir=None, firmware="fork", sim_map=LANE_MAP, **extra):
        self.dir = run_dir or tempfile.mkdtemp(prefix="picar-3331c-")
        os.makedirs(self.dir, exist_ok=True)
        self.secret = secrets.token_hex(16)
        ports = {k: free_port() for k in ("robot", "body", "s1", "s2")}
        self.url = f"http://127.0.0.1:{ports['robot']}"
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("SIM_", "ROBOT_", "WORLD_", "APP_SHARED"))}
        env.update({
            "ROBOT_MODE": "hardware", "SIM_MOTOR_BOARD": "fake", "SIM_LIDAR": "fake",
            "SIM_BOARD_FIRMWARE": firmware, "SIM_MAP": sim_map,
            "SIM_BODY_URL": f"http://127.0.0.1:{ports['body']}",
            "SIM_SENSORS_URL": f"http://127.0.0.1:{ports['s1']},http://127.0.0.1:{ports['s2']}",
            "SIM_BODY_SHM": f"picar_3331c_{os.getpid()}_{ports['body']}",
            "ROBOT_LIDAR": os.path.join(self.dir, "lidar"),
            "ROBOT_DRIVE": "direct", "WORLD_MODE": "none",
            "ROBOT_FRAME_LOG": os.path.join(self.dir, "frames"),
            "APP_SHARED_SECRET": self.secret, "EXPLORE_LOGDIR": self.dir,
            "ROBOT_STOP_FILE": "off",     # 3.448.B: never the checkout's own, a real stack's
        })
        env.update({k: str(v) for k, v in extra.items()})
        self.env = env
        self.procs = []
        try:
            self._uv("sim.body_server:app", ports["body"], "body")
            self._up(f"{env['SIM_BODY_URL']}/health")
            self._uv("sim.sensor_server:app", ports["s1"], "sensors0")
            self._up(f"http://127.0.0.1:{ports['s1']}/health")
            self._uv("sim.sensor_server:app", ports["s2"], "sensors1")
            self._up(f"http://127.0.0.1:{ports['s2']}/health")
            self._start("lidar", ["-m", "sim.fake_lidar", "--link", env["ROBOT_LIDAR"]])
            deadline = time.monotonic() + 10
            while not os.path.exists(env["ROBOT_LIDAR"]) and time.monotonic() < deadline:
                time.sleep(0.1)
            self._uv("robot.server:app", ports["robot"], "robot")
            self._up(f"{self.url}/health")
            self._ready()
        except BaseException:
            self.close()
            raise

    def _start(self, name, args):
        log = open(os.path.join(self.dir, f"{name}.log"), "w")
        p = subprocess.Popen([sys.executable, *args], cwd=REPO_ROOT, env=self.env, stdout=log,
                             stderr=subprocess.STDOUT, start_new_session=True)
        self.procs.append(p)
        return p

    def _uv(self, app, port, name):
        return self._start(name, ["-m", "uvicorn", app, "--host", "127.0.0.1", "--port", str(port),
                                  "--log-level", "warning"])

    def _up(self, url):
        import httpx
        deadline = time.monotonic() + START_TIMEOUT_S
        while time.monotonic() < deadline:
            for p in self.procs:
                if p.poll() is not None:
                    raise RuntimeError(f"a program exited early: {p.args[-7:]}; logs in {self.dir}")
            try:
                if httpx.get(url, timeout=2).status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.2)
        raise RuntimeError(f"{url} not up in {START_TIMEOUT_S} s; logs in {self.dir}")

    def server(self) -> "cr.Server":
        return cr.Server(self.url, self.secret)

    def _ready(self):
        """Feedback fresh, the scan usable, the frame log growing."""
        s = self.server()
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            h = s.get("/health", timeout=3) or {}
            fb = h.get("motor_board") or {}
            if (fb.get("fresh") and (s.get("/scan") or {}).get("usable")
                    and (fb.get("frame_log") or {}).get("rows")):
                return
            time.sleep(0.3)
        raise RuntimeError(f"the fake stack never became ready; logs in {self.dir}")

    def post(self, path, driver="twin-dpad", body=None):
        import httpx
        return httpx.post(self.url + path, json=body, timeout=3,
                          headers={"x-driver": driver, "x-app-secret": self.secret}).json()

    def frame_rows(self):
        rows = []
        for path in sorted(glob.glob(os.path.join(self.dir, "frames", "*.jsonl"))):
            with open(path) as f:
                for line in f:
                    try:
                        rows.append(json.loads(line))
                    except ValueError:
                        pass
        return rows

    def driver_env(self) -> dict:
        env = {k: v for k, v in os.environ.items() if k not in ("APP_SHARED_SECRET", "LOCAL_SECRET")}
        env["APP_SHARED_SECRET"] = self.secret
        return env

    def close(self):
        for p in reversed(self.procs):
            if p.poll() is None:
                try:
                    os.killpg(p.pid, signal.SIGTERM)
                    p.wait(timeout=10)
                except (subprocess.TimeoutExpired, ProcessLookupError):
                    try:
                        os.killpg(p.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def drive_blocks(stack, out, blocks, *, once, first_run, heldout="S"):
    doc = cr.load_conditions()
    results = {}
    for name in blocks:
        b = doc["blocks"][name]
        conds = cr.select(b, heldout if cr.needs_heldout(b) else None)
        log = cr.RunLog(os.path.join(out, f"{name}.jsonl"))
        drv = cr.Driver(stack.server(), log, doc["meta"], auto=True, rehearse_return=True,
                        ask=lambda _p: "yes", say=lambda _m: None)
        drv.session(name, {"rehearsal": True})
        t0 = time.monotonic()
        rows = cr.run_block(drv, name, conds, once=once, first_run=first_run)
        log.close()
        results[name] = {"rows": rows, "s": time.monotonic() - t0, "conditions": len(conds)}
    return results


def main():
    # A SIGTERM (a killed lock holder) unwinds the stack's `with`, so no
    # program is left serving.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=("all", "first", "press"))
    ap.add_argument("--firmware", choices=("fork", "stock"), default="fork")
    ap.add_argument("--blocks", default=None, help="comma-separated (default: all)")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    out = args.out or tempfile.mkdtemp(prefix="picar-3331c-out-")
    doc = cr.load_conditions()
    blocks = args.blocks.split(",") if args.blocks else list(doc["blocks"])
    est = doc["meta"]["estimates_s"]
    with FakeStack(os.path.join(out, "stack"), firmware=args.firmware) as stack:
        print(f"stack {stack.dir}; logs {out}; firmware {args.firmware}")
        if args.what == "press":
            blocks = ["B2"]
        res = drive_blocks(stack, out, blocks, once=args.what in ("all", "press"),
                           first_run=args.what == "first")
    summary = {}
    for name, r in res.items():
        rows = [x for x in r["rows"] if x.get("kind") == "run"]
        outcomes = {}
        for x in rows:
            outcomes[x["outcome"]] = outcomes.get(x["outcome"], 0) + 1
        line = {"conditions": r["conditions"], "runs": len(rows), "outcomes": outcomes,
                "wall_s": round(r["s"], 1)}
        if args.what == "first" and rows:
            c = rows[0]
            key = "board" if c["run_type"] == "press" and (c["params"].get("approach")) else c["run_type"]
            line.update({"first": c["name"], "drive_s": c.get("drive_s"), "estimate_s": est.get(key)})
        if args.what == "press":
            line["presses"] = [(x["name"], x.get("press", {}).get("travel_m"), x.get("travel_m"))
                               for x in rows if x["run_type"] == "press"]
        summary[name] = line
        print(name, json.dumps(line))
    with open(os.path.join(out, "summary.json"), "w") as f:
        json.dump(summary, f, indent=1)


if __name__ == "__main__":
    main()
