# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.396.D, criterion 9: one test 40 times alone, then 40 times beside four busy
processes, each its own pytest, under the exclusive desktop lock.
`python evaluations/push-gate-396/repeat.py OUT TEST PLUGIN`"""
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import desktop_lock as dl  # noqa: E402
import plan_section as ps  # noqa: E402

out, test, plugin = os.path.abspath(sys.argv[1]), sys.argv[2], sys.argv[3]
RUNS = 40
os.makedirs(out, exist_ok=True)
with dl.held("exclusive", f"3.396.D: {test.split('::')[-1]} repeated", queue=True) as seen:
    for arm, busy in (("idle", 0), ("load4", 4)):
        load = [subprocess.Popen([sys.executable, "-c", "while True: pass"]) for _ in range(busy)]
        try:
            time.sleep(60 if busy else 5)            # the load average follows
            failed = 0
            for i in range(RUNS):
                env = {**ps.scrubbed_env(), dl.ENV: seen, "PYTHONPATH": os.path.dirname(os.path.abspath(__file__)),
                       "PICAR_TRACE_OUT": os.path.join(out, f"{arm}.jsonl")}
                r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                                    "-p", plugin, test], cwd=ROOT, env=env, capture_output=True, text=True)
                if r.returncode:
                    failed += 1
                    with open(os.path.join(out, f"{arm}-fail-{i}.log"), "w") as f:
                        f.write(r.stdout[-8000:] + r.stderr[-2000:])
            line = f"{time.strftime('%F %T')} {arm}: {RUNS} runs, {failed} failed, load {ps._load()}"
            print(line, flush=True)
            with open(os.path.join(out, "summary.txt"), "a") as f:
                f.write(line + "\n")
        finally:
            for p in load:
                p.kill()
