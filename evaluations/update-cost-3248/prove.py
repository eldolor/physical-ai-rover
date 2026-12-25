# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.248.D: the amended criterion 6 test, run by pytest 12 times per case, on
the unchanged update and on one twice as slow, quiet and under load."""
import json
import os
import pathlib
import re
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from measure import ROOT, RUNS, _wait_load, burners  # noqa: E402

TEST = "tests/test_covered_floor.py::test_criterion_6_the_update_is_cheap"


def case(slow, pin=None):
    cmd = [sys.executable, "-m", "pytest", "-q", "-s", "-p", "no:cacheprovider", TEST]
    if slow:
        cmd += ["-p", "slow_update"]
    if pin is not None:
        cmd = ["taskset", "-c", str(pin)] + cmd
    env = {**os.environ, "PYTHONPATH": str(HERE)}
    r = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
    m = re.search(r"criterion 6: ([\d.]+) ms quiet; measured ([\d.]+) ms", r.stdout)
    if r.returncode not in (0, 1) or not m:
        raise SystemExit(r.stdout + r.stderr)
    return {"passed": r.returncode == 0, "quiet_ms": float(m[1]), "measured_ms": float(m[2]),
            "load1": os.getloadavg()[0]}


def both(pin=None):
    got = {"unchanged": [], "twice": []}
    for _ in range(RUNS):
        got["unchanged"].append(case(False, pin))
        got["twice"].append(case(True, pin))
    return got


out = {}
_wait_load(lambda x: x < 1.5, 180, "fell under 1.5")
out["quiet"] = both()
with burners(["0"]):
    out["shared_core"] = both(pin=6)
with burners(["0-5"] * 8):
    _wait_load(lambda x: x >= 7.0, 200, "reached 7")
    out["gate_load"] = both()
json.dump(out, open(sys.argv[1], "w"), indent=1)
for k, v in out.items():
    for w, rows in v.items():
        q = [r["quiet_ms"] for r in rows]
        m = [r["measured_ms"] for r in rows]
        print(k, w, f"passed {sum(r['passed'] for r in rows)}/{len(rows)}",
              f"quiet_ms {min(q)}-{max(q)} measured {min(m)}-{max(m)}",
              f"load {rows[0]['load1']:.1f}-{rows[-1]['load1']:.1f}")
