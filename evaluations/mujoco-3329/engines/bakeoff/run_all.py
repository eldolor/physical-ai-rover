# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.329.A1: the recorded run. One engine at a time, one test at a time,
nothing else running (amendment 4), each in its own environment's Python.

    python3 run_all.py [engine ...] [--tests k1,k2,...] [--videos]

Results go to ../results/<engine>/<test>.json; videos to out/<engine>/.
Envs are A0's scratch environments (ENVS); the machine's load is recorded
beside each result so a run made beside other work can be seen.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROUND = os.environ.get("BAKEOFF_ROUND", "1")
RESULTS = HERE.parent / "results" / ("" if ROUND == "1" else f"round{ROUND}")
# A0's scratch environments (SETUP.md has each install command); another
# session points BAKEOFF_ENVS at its own.
A0 = Path(os.environ.get("BAKEOFF_ENVS", "/tmp/claude-0/s/070118539966/scratchpad/a0"))
ENVS = {
    "mujoco": A0 / "v-mujoco/bin/python",
    "chrono": A0 / "env-chrono/bin/python",
    "drake": A0 / "v-drake/bin/python",
    "genesis": A0 / "v-genesis/bin/python",
}
ROUNDED = {"mujoco", "genesis"}   # the adapters that read BAKEOFF_ROUND
TESTS = ["calib", "k1", "k2", "k3", "k4a", "k4b", "k4c", "k4d", "k5", "k6"]
TIMEOUT_S = 4 * 3600


def run(engine: str, test: str, extra=()) -> dict:
    out = RESULTS / engine / (f"{test}{'-' + '-'.join(extra[1::2]) if extra else ''}.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    load0 = os.getloadavg()
    t0 = time.time()
    try:
        p = subprocess.run([str(ENVS[engine]), str(HERE / "protocol.py"), engine, test,
                            "--out", str(out), *extra], cwd=HERE, capture_output=True,
                           text=True, timeout=TIMEOUT_S)
    except subprocess.TimeoutExpired:
        p = subprocess.CompletedProcess([], 1, "", f"timed out after {TIMEOUT_S} s")
    if p.returncode != 0:
        # never over a good result: the failure goes beside it
        out = out.with_name(out.stem + ".error.json")
        res = {"test": test, "engine": engine, "error": p.stderr[-3000:], "pass": False}
    else:
        res = json.loads(out.read_text())
        stale = out.with_name(out.stem + ".error.json")
        if stale.exists():
            stale.unlink()
    res["load_before"] = load0
    res["load_after"] = os.getloadavg()
    res["run_wall_s"] = time.time() - t0
    out.write_text(json.dumps(res, default=float) + "\n")
    verdict = res.get("pass", "--")
    print(f"{engine:8} {test:6} pass={verdict} {res['run_wall_s']:.0f}s"
          f" load {load0[0]:.1f}->{res['load_after'][0]:.1f}"
          + (f"  ERROR {res['error'][-200:]!r}" if "error" in res else ""), flush=True)
    return res


def lip_speed(engine: str):
    """K8's lip video: the lowest threshold friction's first crossing speed."""
    f = RESULTS / engine / "k4b.json"
    if f.exists():
        th = json.loads(f.read_text()).get("thresholds") or {}
        if th:
            mu = min(th, key=float)
            return float(mu), th[mu]["crosses_at"]
    return None, 0.2


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("engines", nargs="*", default=list(ENVS))
    ap.add_argument("--tests", default=",".join(TESTS))
    ap.add_argument("--videos", action="store_true")
    a = ap.parse_args(argv)
    if ROUND != "1":
        wrong = [e for e in a.engines if e not in ROUNDED]
        if wrong:
            ap.error(f"BAKEOFF_ROUND={ROUND}: {wrong} have no round-{ROUND} settings "
                     f"(only {sorted(ROUNDED)} read it; amendment 6)")
    for e in a.engines:
        for t in [t for t in a.tests.split(",") if t]:
            run(e, t)
        if a.videos:
            run(e, "k8", ("--scene", "board"))
            mu, v = lip_speed(e)
            extra = ["--scene", "lip", "--speed", str(v)]
            if mu is not None:
                extra += ["--friction", str(mu)]
            run(e, "k8", tuple(extra))


if __name__ == "__main__":
    sys.exit(main())
