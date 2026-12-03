# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
# 3.307.N: arm R over tests/planner_sweep.missions(), three ways. Run from the repo root:
#   python evaluations/planner-3307-n/sweep.py fix|won|lost > rows.jsonl
"""mode: fix (as committed) | won / lost (the pre-fix meter, end thread forced to win / lose)"""
import sys, os, json, threading
sys.path.insert(0, os.getcwd())
import tests.planner_sweep as ps
import harness
import control.mission_runner as mr
mode = sys.argv[1]
if mode in ("won", "lost"):
    harness.END_THREAD = "-- the pre-fix meter --"
    real = threading.Thread
    class T(real):
        def start(self):
            if self.name != "mission-goal-end":
                return super().start()
            if mode == "won":
                super().start(); self.join()
    mr.threading.Thread = T
for house, target in ps.missions():
    print(json.dumps(ps.run(house, target, "R")), flush=True)
