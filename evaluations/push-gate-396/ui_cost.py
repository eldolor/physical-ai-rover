# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.396 criterion 1: the UI tests' wall time and peak memory at 1, 2 and 4
workers, one run each, through the gate's own `_pytest` (its scope and memory
cap), under the exclusive desktop lock. `python evaluations/push-gate-396/ui_cost.py OUT`"""
import glob
import os
import re
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import desktop_lock as dl  # noqa: E402
import plan_section as ps  # noqa: E402

out = os.path.abspath(sys.argv[1])
os.makedirs(out, exist_ok=True)
os.chdir(ROOT)
files = sorted(glob.glob("tests/test_ui*.py")) + ["tests/test_frame_source.py"]
sha = ps.git("rev-parse", "--short=9", "HEAD", cwd=ROOT)
for n in (1, 2, 4):
    par = ["-n", str(n), "--dist", "loadfile"] if n > 1 else []
    with ps.run_tmp(), dl.suite_slot("3.396 UI cost") as slot, \
            dl.held("exclusive", "3.396: the UI tests' cost", queue=True) as seen:
        before, since, t0 = ps._load(), time.strftime("%Y-%m-%d %H:%M:%S"), time.time()
        log = os.path.join(out, f"n{n}.log")
        # _pytest writes to this process's stdout: point it at the log for the run.
        sys.stdout.flush()
        keep = os.dup(1)
        with open(log, "w") as f:
            os.dup2(f.fileno(), 1)
            try:
                rc = ps._pytest(ps.venv_python(ROOT), ROOT,
                                [*files, "--durations=15", *par], seen,
                                {dl.SLOT_ENV: slot} if slot else None, capped=True)
                sys.stdout.flush()
            finally:
                os.dup2(keep, 1)
                os.close(keep)
        wall = time.time() - t0
        after = ps._load()
    time.sleep(3)
    j = subprocess.run(["journalctl", "--user", "--since", since, "--no-pager", "-o", "cat"],
                       capture_output=True, text=True).stdout
    peak = re.findall(rf"picar-suite-{os.getpid()}-\d+\.scope: .*?([\d.]+[KMGT]) memory peak", j)
    tail = [x.strip() for x in open(log) if re.search(r"\d+ (passed|failed|error)", x)][-1:]
    line = (f"{since} {sha} workers={n} rc={rc} wall={wall:.0f}s peak={peak[-1] if peak else '?'} "
            f"load {before} then {after}: {tail[0] if tail else 'no summary'}")
    print(line, flush=True)
    with open(os.path.join(out, "summary.txt"), "a") as f:
        f.write(line + "\n")
