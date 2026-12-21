# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.396.E criterion 4: 20 runs with the trace and 20 without, alternating, on
an idle desktop under the exclusive lock. The tick period is the time the body
moved over the ticks it moved in. `python evaluations/push-gate-396/overhead.py OUT`"""
import json
import os
import statistics as st
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import desktop_lock as dl  # noqa: E402
import plan_section as ps  # noqa: E402

TEST = "tests/test_ros_silent_stop.py::test_a_standing_ros_command_stops_at_ros_silence"
out = os.path.abspath(sys.argv[1])
os.makedirs(out, exist_ok=True)
rows_at = os.path.join(out, "runs.jsonl")
rcs = {"with": [], "without": []}
with dl.held("exclusive", "3.396.E: the trace's overhead", queue=True) as seen, tempfile.TemporaryDirectory() as tmp:
    before = ps._load()
    for i in range(40):
        arm = ("with", "without")[i % 2]
        env = {**ps.scrubbed_env(), dl.ENV: seen, "PYTHONPATH": HERE, "PICAR_PROBE_OUT": rows_at,
               "PICAR_PROBE_ARM": arm}
        plugins = ["-p", "overhead_probe"]
        if arm == "with":
            env.update(PICAR_SILENT_STOP_DIR=tmp, PICAR_SILENT_STOP_TRY="1st", PICAR_SILENT_STOP_SHA="overhead")
            plugins += ["-p", "tools.silent_stop_trace"]
        rcs[arm].append(subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                                        *plugins, TEST], cwd=ROOT, env=env, capture_output=True).returncode)
    after = ps._load()

got = {"with": [], "without": []}
for line in open(rows_at):
    d = json.loads(line)
    pose = d["pose"]
    k = next(i for i in range(1, len(pose)) if pose[i][0] - pose[i - 1][0] >= 0.39)
    a, b = pose[k - 1], pose[k]
    moved = ((b[1] - a[1]) ** 2 + (b[2] - a[2]) ** 2) ** 0.5 * 0.30
    whole = ((pose[-1][1] - pose[0][1]) ** 2 + (pose[-1][2] - pose[0][2]) ** 2) ** 0.5 * 0.30
    got[d["arm"]].append((moved, whole / 0.30 / d["loop"]["moving_ticks"], d["loop"]["max_dt_s"]))
m = {arm: {"runs": len(r), "failed": sum(1 for x in rcs[arm] if x),
           "distance_m": st.median(x[0] for x in r), "period_s": st.median(x[1] for x in r),
           "max_dt_s": max(x[2] for x in r)} for arm, r in got.items()}
diff = {k: abs(m["with"][k] - m["without"][k]) for k in ("distance_m", "period_s", "max_dt_s")}
met = (all(v["runs"] == 20 for v in m.values()) and diff["period_s"] <= 0.001
       and diff["distance_m"] <= 0.006 and diff["max_dt_s"] <= 0.010)
text = "\n".join([f"load {before} then {after}", *(f"{k}: {json.dumps(v)}" for k, v in m.items()),
                  f"differences: {json.dumps(diff)}", "MET" if met else "NOT MET"])
print(text)
with open(os.path.join(out, "summary.txt"), "w") as f:
    f.write(text + "\n")
