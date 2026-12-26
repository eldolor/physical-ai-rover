# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.438: `robot/safety.py` re-exports the names of `robot/safety_geometry.py`
and `robot/safety_hold.py`. A re-export is a second binding: setting
`robot.safety.X` does not reach a function in the module X lives in, and a
test that patches it there passes while it checks nothing. So no tracked file
may set, on `robot.safety`, a name that a function of the other two reads.

The scan reads source, so it misses a patch made through `sys.modules[...]`,
`import_module()`, the module passed to a function, `__dict__`,
`patch.multiple()`, `setitem(vars(...))`, a `setattr` with keyword arguments,
or a name that comes from a loop."""

import ast
import re
import subprocess
from pathlib import Path

import pytest

import robot.safety as safety
import robot.safety_geometry as geometry
import robot.safety_hold as hold

ROOT = Path(__file__).resolve().parents[1]
PARTS = (geometry, hold)

# The controller's clock is replaced; `_BandHold` keeps the real one, which it
# reads only to pace an INFO log line. The hold is off by default in all four;
# with ROBOT_BAND_HOLD=1 the last two build holds and give the same results. The
# bar named the first two; this scan found the others (3.438's log, bar 3c).
ALLOWED = {("evaluations/reverse-refused-376/sweep.py", "time"),
           ("tests/verb_budget_sweep.py", "time"),
           ("tests/test_verb_budget_3410.py", "time"),
           ("evaluations/verb-budget-3410/paired_sweep.py", "time")}


def _read_by_the_parts() -> set:
    """Every module-level name a function or class of the two parts loads."""
    names = set()
    for mod in PARTS:
        for top in ast.parse(Path(mod.__file__).read_text()).body:
            if isinstance(top, (ast.FunctionDef, ast.ClassDef)):
                names |= {n.id for n in ast.walk(top) if isinstance(n, ast.Name)
                          and isinstance(n.ctx, ast.Load) and hasattr(mod, n.id)}
    return names


def sets_on_safety(text: str) -> set:
    """(line, name) for every name `text` sets on the robot.safety module:
    `alias.X = `, setattr / patch.object(alias, "X"), a "robot.safety.X"
    string given to a patch, and each through a loop over a tuple of modules.
    A name built at run time is not seen (evaluations/safety-split-3438/
    patchwatch.py sees those)."""
    tree, aliases, groups, out = ast.parse(text), set(), {}, set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            aliases |= {a.asname or a.name for a in n.names if a.name == "robot.safety"}
        elif isinstance(n, ast.ImportFrom) and n.module == "robot":
            aliases |= {a.asname or a.name for a in n.names if a.name == "safety"}

    def holds(node):
        return (ast.unparse(node) in aliases or ast.unparse(node) in groups
                or isinstance(node, (ast.Tuple, ast.List)) and any(holds(e) for e in node.elts)
                or isinstance(node, ast.Call) and any(holds(a) for a in node.args))
    for _ in range(3):                  # an alias of an alias, a tuple, then its loop
        for n in ast.walk(tree):
            if isinstance(n, ast.Assign) and holds(n.value):
                for t in n.targets:
                    if isinstance(t, ast.Name):
                        groups[t.id] = True
            elif isinstance(n, (ast.For, ast.comprehension)) and holds(n.iter):
                for t in ast.walk(n.target):
                    if isinstance(t, ast.Name):
                        groups[t.id] = True
    for n in ast.walk(tree):
        if isinstance(n, ast.Attribute) and isinstance(n.ctx, (ast.Store, ast.Del)) and holds(n.value):
            out.add((n.lineno, n.attr))
        elif isinstance(n, ast.Call) and n.args:
            first = n.args[0]
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                m = re.fullmatch(r"robot\.safety\.(\w+)", first.value)     # X itself, not X.attr
                if m:
                    out.add((n.lineno, m.group(1)))
            elif holds(first) and re.search(r"(setattr|delattr|patch\.object)$", ast.unparse(n.func)) \
                    and len(n.args) > 1 and isinstance(n.args[1], ast.Constant):
                out.add((n.lineno, n.args[1].value))
    return out


def test_no_patch_of_robot_safety_misses_a_function_that_moved():
    moved = _read_by_the_parts()
    assert {"scan_points_cm", "_warned_missing_fov", "PIVOT_MARGIN_CM", "time"} <= moved
    files = subprocess.check_output(["git", "ls-files", "*.py"], cwd=ROOT, text=True).split()
    seen, bad = set(), []
    for rel in files:
        text = (ROOT / rel).read_text(encoding="utf-8")
        if "safety" not in text or rel == "robot/safety.py":
            continue
        for line, name in sets_on_safety(text):
            seen.add((rel, name))
            if name in moved and (rel, name) not in ALLOWED:
                bad.append(f"{rel}:{line} sets robot.safety.{name}, which a part reads: "
                           "set it on robot.safety_geometry or robot.safety_hold, "
                           "or, if the controller reads it too, on both, and name the file in ALLOWED")
    assert not bad, bad
    assert ALLOWED <= seen, ALLOWED - seen            # the scan still finds the known ones
    assert {("tests/test_pivot_3141.py", "_PivotRows"),
            ("tests/test_speed_clearance.py", "CREEP_MARGIN_CM"),
            ("tests/test_cov_safety.py", "SETTLE_WAIT_S")} <= seen


@pytest.mark.parametrize("text", [
    "import robot.safety as s\ns.PIVOT_MARGIN_CM = 0\n",
    "from robot import safety\nsafety.PIVOT_MARGIN_CM = 0\n",
    "import robot.safety\nrobot.safety.PIVOT_MARGIN_CM = 0\n",
    "import robot.safety as s\ndef t(monkeypatch):\n    monkeypatch.setattr(s, 'PIVOT_MARGIN_CM', 0)\n",
    "def t(monkeypatch):\n    monkeypatch.setattr('robot.safety.PIVOT_MARGIN_CM', 0)\n",
    "from unittest import mock\nwith mock.patch('robot.safety.PIVOT_MARGIN_CM', 0):\n    pass\n",
    "from unittest import mock\nimport robot.safety as s\nmock.patch.object(s, 'PIVOT_MARGIN_CM', 0)\n",
    "import robot.safety as s\nfor m in (1, s):\n    m.PIVOT_MARGIN_CM = 0\n",
    "import robot.safety as s\nmods = (1, s)\nfor m, r in zip(mods, x):\n    m.PIVOT_MARGIN_CM = r\n",
])
def test_the_scan_sees_each_way_of_patching(text):
    assert {name for _line, name in sets_on_safety(text)} == {"PIVOT_MARGIN_CM"}


def test_a_name_of_a_part_is_one_object_in_both():
    """`_warned_missing_fov` is left out: `path_zone_indices()` rebinds it on its
    own module at the first warning, so the re-export keeps the False it had at
    import. Nothing reads it from robot.safety (tests/test_depth_veto.py resets
    it on robot.safety_geometry)."""
    for mod in PARTS:
        for top in ast.parse(Path(mod.__file__).read_text()).body:
            names = [top.name] if isinstance(top, (ast.FunctionDef, ast.ClassDef)) else \
                [t.id for t in top.targets] if isinstance(top, ast.Assign) else []
            for name in set(names) - {"_warned_missing_fov"}:
                assert getattr(safety, name) is getattr(mod, name), name
