# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.438: can `same_code.py` fail? Cuts the base's text by plan.py in memory
(never written to the tree), which must compare clean, then
plants one change at a time, each of which must be reported.

    python evaluations/safety-split-3438/check_the_check.py <base commit>"""
import ast
import subprocess
import sys

import same_code as sc
import plan


def cut(base: str) -> dict:
    """Each top-level statement, with the comments above it, in its module."""
    lines, out, at = base.splitlines(keepends=True), {m: [] for m in sc.MODULES}, 0
    for n in ast.parse(base).body:
        text = "".join(lines[at:n.end_lineno])
        at = n.end_lineno
        if isinstance(n, (ast.Import, ast.ImportFrom)):
            continue
        name = getattr(n, "name", None) or (
            ast.unparse(n.targets[0]) if isinstance(n, ast.Assign) else None)
        out[plan.WHERE.get(name, plan.CONTROLLER)].append(text)
    out[plan.CONTROLLER].append("".join(lines[at:]))
    std = "import math\nimport os\nimport threading\nimport time\nimport logging\n" \
          "from typing import Optional, Tuple\nimport numpy as np\n" \
          "from robot.motion import scan_points_cm\n"
    head = {plan.GEOMETRY: std + "from robot.interface import DEPTH_COLS_DEFAULT\n"
                                 "from robot.body import nominal as _nominal_body\n"
                                 "logger = logging.getLogger('safety')\n",
            plan.HOLD: std + "from robot.interface import ZONE_NO_TARGET, ZONE_RANGE, ZONE_UNUSABLE\n"
                             "logger = logging.getLogger('safety')\n",
            plan.CONTROLLER: "".join(
                ast.unparse(n) + "\n" for n in ast.parse(base).body
                if isinstance(n, (ast.Import, ast.ImportFrom)))
            + "".join(f"from {m[:-3].replace('/', '.')} import {', '.join(names)}\n"
                      for m, names in plan.MOVES.items())}
    return {m: head[m] + "".join(t) for m, t in out.items()}


def resolve(base: str, texts: dict) -> list:
    """`same_code.resolve()` on the texts, run as modules in memory."""
    names, mods = [m[:-3].replace("/", ".") for m in sc.MODULES], {}
    kept = {n: sys.modules.get(n) for n in names}
    try:
        for m, n in zip(sc.MODULES, names):
            mods[m] = sys.modules[n] = sc.load(texts[m], n)
        return sc.resolve(sc.load(base, "safety_base"), mods, texts, base)
    finally:
        for n, mod in kept.items():
            sys.modules.pop(n, None) if mod is None else sys.modules.__setitem__(n, mod)


PLANTS = {
    "a missing import": (plan.HOLD, "from robot.motion import scan_points_cm\n", ""),
    "a wrong clock": (plan.HOLD, "import time\n", "from asyncio import tasks as time\n"),
    "a wrong library": (plan.GEOMETRY, "import numpy as np\n", "import numpy.ma as np\n"),
    "a lost re-export": (plan.CONTROLLER, "PIVOT_FILTER_SLACK_CM, ", ""),
    "a constant bound over by an import": (
        plan.HOLD, "BAND_HOLD_SLACK_CM = 10.0",
        "from robot.interface import VERB_MAX_S as BAND_HOLD_CM\nBAND_HOLD_SLACK_CM = 10.0"),
    "a wrong name at the top level": (
        plan.CONTROLLER, "from robot.interface import DEPTH_COLS_DEFAULT, REQUEST_DEADLINE, RobotInterface, VERB_MAX_REASON, VERB_MAX_S,",
        "from robot.interface import VERB_PERIOD_S as VERB_MAX_S, DEPTH_COLS_DEFAULT, REQUEST_DEADLINE, RobotInterface, VERB_MAX_REASON,"),
    "a relative import": (plan.HOLD, "import time\n", "import time\nfrom . import safety_geometry\n"),
    "a relative import of a name": (
        plan.HOLD, "import time\n", "import time\nfrom .safety_geometry import PIVOT_NEAR_CM\n"),
    "a re-export nothing loads, bound wrong": (
        plan.CONTROLLER, "scan_points_cm, verb_speed_m_s", "verb_speed_m_s as scan_points_cm, verb_speed_m_s"),
    "a lost comment": (plan.HOLD, "# per column per frame", ""),
    "a new comment": (plan.GEOMETRY, "PATH_FRACTION = 0.5", "PATH_FRACTION = 0.5  # half"),
    "a constant": (plan.GEOMETRY, "PIVOT_MARGIN_CM = 1.3", "PIVOT_MARGIN_CM = 1.2"),
    "an operator": (plan.GEOMETRY, "if along_cm > half_len and", "if along_cm >= half_len and"),
    "a docstring": (plan.HOLD, "class _BandHold:\n    \"\"\"", "class _BandHold:\n    \"\"\"X"),
    "a name": (plan.CONTROLLER, "_PivotRows(", "_safety_geometry._PivotRows("),
    "a new import": (plan.HOLD, "BAND_HOLD_ENV =", "from robot.safety import SafetyViolation\nBAND_HOLD_ENV ="),
    "a second copy": (plan.CONTROLLER, "DROP_MARGIN_CM = 10.0", "DROP_MARGIN_CM = 10.0\nPATH_FRACTION = 0.5"),
}


def main():
    base = subprocess.check_output(["git", "show", f"{sys.argv[1]}:robot/safety.py"], text=True)
    new = cut(base)
    def compare(texts):
        return [b for b in sc.compare(base, texts) + resolve(base, texts) if sc.counts(b)]
    clean = compare(new)
    print("the plain cut:", clean or "no difference")
    print({m: s.count("\n") for m, s in new.items()})
    missed = []
    for what, (m, old, repl) in PLANTS.items():
        assert new[m].count(old) >= 1, (what, old)
        bad = compare({**new, m: new[m].replace(old, repl, 1)})
        print(f"{what}: {len(bad)} reported, first: {bad[0][:110] if bad else None}")
        missed += [what] * (not bad)
    return bool(clean or missed)


if __name__ == "__main__":
    raise SystemExit(main())
