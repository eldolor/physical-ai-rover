# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""Run the fast tier's tests, the `timing` ones and the UI ones once with
leakprobe, as the push gate runs them (suite slot, memory cap, shared lock).
`python evaluations/push-gate-396/leaks/run.py OUT`. Not run: the slow sweeps
and the live tests (`plan_section.SLOW_FILES`, `*_live.py`)."""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import desktop_lock as dl  # noqa: E402
import plan_section as ps  # noqa: E402

out = os.path.abspath(sys.argv[1])
os.makedirs(out)
os.chdir(ROOT)
skip = [a for a in ps.SLOW_TESTS if "test_ui" not in a and "test_frame_source" not in a]
with ps.run_tmp(), dl.suite_slot("3.385 leak probe") as slot, \
        dl.held("shared", "3.385: which tests leave threads behind", queue=False) as seen:
    sys.exit(ps._pytest(ps.venv_python(ROOT), ROOT,
                        ["tests/", *skip, "-p", "leakprobe", "-n", "4", "--dist", "loadfile"], seen,
                        {**({dl.SLOT_ENV: slot} if slot else {}), "LEAK_OUT": out, "PYTHONPATH": HERE},
                        capped=True))
