# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.438 bar 6: what the split costs the wheel loop's vet.

    python evaluations/safety-split-3438/cost.py <base commit> [--aa]

One process, one thread. The base's `robot/safety.py` (from git, loaded under
another name) and this tree's judge the same scans and wheel commands
(tests/test_pivot_3141.py's `case()`, seed 3438, a fresh scan each so nothing
is answered from the points kept): 400 cases a block, the two sides in turn,
the first of each pair alternating, 60 pairs. Reported: the median over pairs
of (new / base) for a block's time, and each side's median time per vet.
`--aa` loads the base twice: the harness's own noise."""
import gc
import importlib.util
import random
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))
CASES, PAIRS = 400, 60


def load(text, name):
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / f"{name}.py"
        p.write_text(text)
        spec = importlib.util.spec_from_file_location(name, p)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    return mod


def main():
    import robot.safety as now
    from tests.test_pivot_3141 import Body, case
    text = subprocess.check_output(["git", "show", f"{sys.argv[1]}:robot/safety.py"], text=True)
    base = load(text, "safety_base")
    new = load(text, "safety_base_again") if "--aa" in sys.argv else now
    rng = random.Random(3438)
    cases = [case(rng) for _ in range(CASES)]

    def block(mod):
        rigs = [(mod.SafetyController(Body(r, m, lr)), lr) for r, m, _w, lr in cases]
        t0 = time.perf_counter()
        for ctl, lr in rigs:
            ctl.vet_wheel_velocity(*lr)
        return time.perf_counter() - t0
    for mod in (base, new):
        block(mod)
    gc.disable()
    times = {"base": [], "new": []}
    for k in range(PAIRS):
        for side in (("base", "new") if k % 2 else ("new", "base")):
            times[side].append(block(base if side == "base" else new))
        gc.collect()
    ratio = statistics.median(n / b for n, b in zip(times["new"], times["base"]))
    us = {s: statistics.median(t) / CASES * 1e6 for s, t in times.items()}
    print(f"{'A/A' if '--aa' in sys.argv else 'new/base'} median ratio {ratio:.4f}; "
          f"median per vet: base {us['base']:.1f} us, new {us['new']:.1f} us")


if __name__ == "__main__":
    main()
