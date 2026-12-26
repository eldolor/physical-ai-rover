# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_layering.py

3.266 / Y5 (PLAN-body-agnostic.md): the layering of the core packages,
enforced by an AST import graph with ONE table of allowed edges.

Every `import` and `from ... import` in robot/, world/, brain/, control/,
sim/ and config/ (Y2's loader, a leaf) is read from the source, TOP-LEVEL AND LAZY (inside a function) alike:
the factories import lazily on purpose, and a lazy import is exactly where
`robot/server.py` once reached into `sim.*` unseen (audit L1).

Not duplicated here, referenced:
  * `rclpy` only in service/slam/   -> tests/test_ros_containment.py (rule 3)
  * `control/` imports no backend   -> tests/test_brain_server.py   (rule 5)

Run with: pytest tests/test_layering.py -v
"""

import ast
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
PACKAGES = ("robot", "world", "brain", "control", "sim", "config")

# ---------------------------------------------------------------- the table
# 1. Package edges: src -> the packages it may import. Anything else fails.
ALLOWED_PACKAGE_EDGES = {
    "control": {"brain", "robot", "world"},
    "brain": {"robot", "world"},
    "robot": {"world", "config"},  # robot/server.py builds the world model; Y2's loader
    "world": {"config"},           # Y2 (3.269): world/factory.py reads the checked config
    "sim": {"robot", "world"},     # the simulator implements the robot's contracts
    "config": set(),               # a leaf: yaml and the standard library (Y2)
}
# brain/ and sim/ do not import config/. control/ reaches it at one file, lazily
# (below): an import-time control -> config edge would close a cycle with
# config -> control.

# 2. Edges that are allowed only from named files (the factories, by design:
#    they pick a backend, so they are the one place a core package may name sim).
FILE_ONLY_EDGES = {
    ("robot", "sim"): {"robot/factory.py"},
    ("world", "sim"): {"world/factory.py"},
    # 3.375: the mission id on the world's calls to the ROS bridge. robot/identity.py
    # is stdlib-only (no cycle); one file, so no other world module reaches robot/.
    ("world", "robot"): {"world/ros_world.py"},
    # Y2 (3.269): `load(brain=True)` hands the brain block to load_brain_config().
    # LAZY ONLY, and never in the robot server's process (tests/test_offline_mode.py
    # forbids `control` there); test_config_reaches_control_only_lazily pins it.
    ("config", "control"): {"config/schema.py"},
    # 3.267 item 3: the brain's CORS list through the schema's one parser.
    # LAZY ONLY (test_control_reaches_config_only_lazily): the walks Lambda
    # imports brain_config and ships no config/schema.py.
    ("control", "config"): {"control/brain_config.py"},
}

# 3. Driver modules: reached only by the factory (and the simulator's fake of
#    the same wire protocol), never by another driver or by core code (audit L2).
DRIVER_MODULES = ("robot.hardware_robot", "robot.lidar_ld19", "robot.ros_drive")
DRIVER_IMPORTERS = {
    "robot/factory.py",
    "sim/fake_lidar.py",   # fakes the D500's wire format: shares its constants
    # 3.329.B-2: the MuJoCo body bins its simulated D500 points with the
    # driver's own bin_scan, as the car's scan is assembled (one binning rule).
    "sim/mujoco_body/robot.py",
}

# 4. brain/ and control/ -> robot.safety: ONE edge (Y8, 3.278). brain/agent.py
#    is the permanent, named exception (D-7, decided 2026-12-01): the
#    rule-based agent runs SafetyController in process, its geometry from
#    the robot server's GET /body. Y6's and Y7's interim list (felt, dock,
#    explore) is gone: Y8 moved what they read to the body description.
SAFETY_MODULE = "robot.safety"
SAFETY_PERMANENT_EXCEPTION = {"brain/agent.py"}                      # D-7
# 3.438: its two parts, imported by robot/safety.py alone in the five packages;
# everyone else takes the names from robot.safety, brain/agent.py included.
SAFETY_PARTS = ("robot.safety_geometry", "robot.safety_hold")

# 5. robot.body (the description's loader, Y7) from brain/ and control/: only
#    control/remote_robot.py, which parses GET /body (Y8, 3.278). The brain
#    reads its body from the robot server, never by import.
BODY_MODULE = "robot.body"
BODY_IMPORTERS_BRAIN_SIDE = {"control/remote_robot.py"}
# --------------------------------------------------------------------------


def _package(rel: str) -> str:
    return rel.split("/", 1)[0]


def imports_of(source: str, rel: str):
    """Every import in `source`, nested ones included: (module, lineno, lazy).
    Relative imports are resolved against `rel`'s own package. `from robot
    import x` also yields `robot.x`, since x may be a module. Not seen:
    `importlib.import_module("...")` and `__import__` calls (a limitation; none
    exist on a layer boundary today)."""
    pkg_parts = rel[:-3].split("/")[:-1]            # the file's package, dotted
    out = []

    def walk(node, in_func):
        for child in ast.iter_child_nodes(node):
            lazy = in_func or isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
            if isinstance(child, ast.Import):
                out.extend((a.name, child.lineno, in_func) for a in child.names)
            elif isinstance(child, ast.ImportFrom):
                base = pkg_parts[:len(pkg_parts) - (child.level - 1)] if child.level else []
                mod = ".".join(base + ([child.module] if child.module else []))
                if mod:
                    out.append((mod, child.lineno, in_func))
                    if mod in PACKAGES:             # `from robot import x`
                        out.extend((f"{mod}.{a.name}", child.lineno, in_func)
                                   for a in child.names)
            walk(child, lazy)

    walk(ast.parse(source), False)
    return out


def find_violations(sources: dict) -> list:
    """`sources` maps a repo-relative path to its text. Returns sorted
    (rel, lineno, module, why) rows."""
    bad = set()
    for rel, text in sources.items():
        src_pkg = _package(rel)
        for mod, line, _lazy in imports_of(text, rel):
            dst_pkg = mod.split(".")[0]
            if dst_pkg in PACKAGES and dst_pkg != src_pkg:
                if rel in FILE_ONLY_EDGES.get((src_pkg, dst_pkg), ()):
                    pass
                elif dst_pkg not in ALLOWED_PACKAGE_EDGES[src_pkg]:
                    bad.add((rel, line, mod, f"{src_pkg} -> {dst_pkg} is not an allowed edge"))
            if mod in DRIVER_MODULES and rel not in DRIVER_IMPORTERS \
                    and rel != mod.replace(".", "/") + ".py":
                bad.add((rel, line, mod, "a driver module is imported outside the factory"))
            if (mod == SAFETY_MODULE and src_pkg in ("brain", "control")
                    and rel not in SAFETY_PERMANENT_EXCEPTION):
                bad.add((rel, line, mod, "robot.safety from brain/control: not on the table"))
            if mod in SAFETY_PARTS and rel != "robot/safety.py":
                bad.add((rel, line, mod, "a part of robot.safety: import robot.safety"))
            if (mod == BODY_MODULE and src_pkg in ("brain", "control")
                    and rel not in BODY_IMPORTERS_BRAIN_SIDE):
                bad.add((rel, line, mod, "robot.body from brain/control: read GET /body instead"))
    return sorted(bad)


def _sources() -> dict:
    return {str(p.relative_to(REPO_ROOT)): p.read_text(encoding="utf-8")
            for pkg in PACKAGES for p in sorted((REPO_ROOT / pkg).rglob("*.py"))}


def test_the_core_packages_respect_the_layering():
    bad = find_violations(_sources())
    assert not bad, "layering violations (edit the table only with a plan step):\n" + \
        "\n".join(f"  {r}:{ln} imports {m}: {why}" for r, ln, m, why in bad)


def test_lazy_imports_are_checked_as_well_as_top_level():          # criterion (c)
    lazy = "def f():\n    from sim.mock_robot import MockRobot\n"
    top = "from sim.mock_robot import MockRobot\n"
    for text in (lazy, top):
        rows = find_violations({"robot/server.py": text})
        assert [r[2] for r in rows] == ["sim.mock_robot"], rows
    assert find_violations({"robot/factory.py": lazy}) == []       # the factory may


def test_driver_to_driver_and_core_to_driver_edges_fail():          # audit L2
    assert find_violations({"robot/lidar_ld19.py":
                            "from robot.hardware_robot import open_serial\n"})
    assert find_violations({"robot/mover_tracker.py":
                            "from robot.lidar_ld19 import LIDAR_YAW_DEG\n"})
    assert find_violations({"robot/server.py": "from robot import ros_drive\n"})


def test_relative_imports_are_resolved():
    assert find_violations({"robot/lidar_ld19.py": "from .hardware_robot import open_serial\n"})
    assert find_violations({"robot/lidar_ld19.py": "from . import hardware_robot\n"})
    assert find_violations({"robot/hardware_robot.py": "from robot.ros_drive import X\n"})
    assert find_violations({"robot/ros_drive.py": "from robot.hardware_robot import X\n"})
    assert find_violations({"robot/hardware_robot.py": "from robot.lidar_ld19 import X\n"})


def test_brain_to_safety_is_one_named_edge():                         # Y8 (b), D-7
    assert SAFETY_PERMANENT_EXCEPTION == {"brain/agent.py"}            # D-7
    for rel in ("brain/new_thing.py", "brain/felt.py", "brain/dock.py", "brain/explore.py",
                "control/mission_runner.py"):
        assert find_violations({rel: "from robot.safety import X\n"}), rel
        assert find_violations({rel: "def f():\n    from robot.safety import X\n"}), rel
    assert find_violations({"brain/agent.py": "from robot.safety import X\n"}) == []
    for part in SAFETY_PARTS:                                           # 3.438
        for rel in ("brain/agent.py", "control/mission_runner.py", "robot/safety_hold.py"):
            assert find_violations({rel: f"from {part} import X\n"}), (rel, part)
            assert find_violations({rel: f"from robot import {part.split('.')[1]}\n"}), (rel, part)
        assert find_violations({"robot/safety.py": f"from {part} import X\n"}) == []
    # The edge is real: brain/agent.py still imports it.
    src = _sources()
    assert any(m == SAFETY_MODULE for m, _l, _z in imports_of(src["brain/agent.py"], "brain/agent.py"))
    # And it is the only one in brain/ and control/.
    users = sorted({rel for rel, text in src.items() if _package(rel) in ("brain", "control")
                    and any(m == SAFETY_MODULE for m, _l, _z in imports_of(text, rel))})
    assert users == ["brain/agent.py"], users


def test_the_brain_reads_its_body_over_http_never_by_import():          # Y8 (b)
    """Geometry in the brain process comes from GET /body (RemoteRobot.describe()):
    no brain/ or control/ module imports robot.body but the one that parses it."""
    assert find_violations({"brain/felt.py": "from robot.body import nominal\n"})
    assert find_violations({"control/mission_runner.py": "def f():\n    import robot.body\n"})
    assert find_violations({"control/remote_robot.py": "from robot.body import X\n"}) == []
    src = _sources()
    users = sorted({rel for rel, text in src.items() if _package(rel) in ("brain", "control")
                    and any(m == BODY_MODULE for m, _l, _z in imports_of(text, rel))})
    assert users == ["control/remote_robot.py"], users


# Y8 (3.278): functions whose geometry argument defaults to the NOMINAL Rover
# for the frozen references alone; live code must always pass its body's.
# name -> the smallest positional count that includes the geometry argument.
GEOMETRY_ARGS = {"scan_points_cm": (2, "lidar_x_m"), "_corridor_room": (3, "geom"),
                 "_corridor_rooms": (3, "geom"), "path_zone_indices": (5, "half_angle_deg"),
                 "self_box": (2, "geom"), "scan_returns": (2, "lidar_x_m")}
GEOMETRY_DEFAULT_ALLOWED = set()


def test_live_code_passes_its_body_s_geometry_to_every_nominal_default():   # Y8 (a)
    bad = []
    for rel, text in _sources().items():
        for node in ast.walk(ast.parse(text)):
            if not isinstance(node, ast.Call):
                continue
            f = node.func
            name = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else None
            recv = f.value if isinstance(f, ast.Attribute) else None
            recv_name = (recv.attr if isinstance(recv, ast.Attribute)
                         else recv.id if isinstance(recv, ast.Name) else "")
            # Inventory.observe(detections, pose, scan, pan_deg, fov_deg, room,
            # step, lidar_x_m): the offset is its 8th argument.
            if (name == "observe" and recv_name.lower() in ("inventory", "inv", "_inventory")
                    and len(node.args) < 8
                    and "lidar_x_m" not in {k.arg for k in node.keywords}):
                bad.append(f"{rel}:{node.lineno} inventory.observe() without lidar_x_m")
            if name not in GEOMETRY_ARGS or (rel, name) in GEOMETRY_DEFAULT_ALLOWED:
                continue
            n, kw = GEOMETRY_ARGS[name]
            if len(node.args) < n and kw not in {k.arg for k in node.keywords}:
                bad.append(f"{rel}:{node.lineno} {name}() without its geometry")
    assert not bad, bad


def test_config_reaches_control_only_lazily():
    """Y2 (3.269): config/ is a leaf the robot server loads, so its one edge to
    control/ must stay inside a function (`load(brain=True)`), never at import."""
    for rel, text in _sources().items():
        if _package(rel) != "config":
            continue
        for mod, line, lazy in imports_of(text, rel):
            if mod.split(".")[0] == "control":
                assert lazy, f"{rel}:{line} imports {mod} at module level"


def test_control_reaches_config_only_lazily():
    """3.267 item 3: control/brain_config.py's one edge to config/ stays inside
    load_allowed_origins(), so neither package imports the other at import."""
    seen = []
    for rel, text in _sources().items():
        if _package(rel) != "control":
            continue
        for mod, line, lazy in imports_of(text, rel):
            if mod.split(".")[0] == "config":
                assert lazy, f"{rel}:{line} imports {mod} at module level"
                seen.append(rel)
    assert set(seen) == {"control/brain_config.py"}


def test_config_names_control_by_string_nowhere():
    """The lazy check above cannot see `importlib.import_module("control...")`
    or `__import__` (imports_of's limitation): refuse them in config/ outright."""
    for rel, text in _sources().items():
        if _package(rel) != "config":
            continue
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, ast.Call) and node.args \
                    and isinstance(node.args[0], ast.Constant) \
                    and isinstance(node.args[0].value, str) \
                    and node.args[0].value.split(".")[0] == "control":
                raise AssertionError(f"{rel}:{node.lineno} names control by string")


def test_the_robot_side_never_loads_the_brain_block():
    """`load(..., brain=True)` imports control/: never from robot/, world/ or
    sim/, whose processes must not load it (tests/test_offline_mode.py, 3.49)."""
    bad = []
    for rel, text in _sources().items():
        if _package(rel) not in ("robot", "world", "sim"):
            continue
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, ast.Call) and any(
                    k.arg == "brain" and not (isinstance(k.value, ast.Constant)
                                              and k.value.value is False)
                    for k in node.keywords):
                bad.append(f"{rel}:{node.lineno}")
    assert not bad, f"brain= on the robot side: {bad}"


def test_shared_safety_types_are_one_object_re_exported():           # 3.270 / Y6 (b)
    """`except SafetyViolation` must catch the same class whichever module it
    was imported from: a re-export, never a copy."""
    import robot.motion as m
    import robot.safety as s
    for name in ("SafetyViolation", "scan_points_cm", "verb_speed_m_s",
                 "CREEP_M_S", "CREEP_MARGIN_CM"):
        assert getattr(s, name) is getattr(m, name), name


def test_brain_and_control_import_no_shared_type_from_robot_safety():  # 3.270 / Y6 (a)
    moved = {"SafetyViolation", "scan_points_cm", "verb_speed_m_s", "CREEP_M_S", "CREEP_MARGIN_CM"}
    for rel, text in _sources().items():
        if rel.split("/")[0] not in ("brain", "control"):
            continue
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, ast.ImportFrom) and node.module == "robot.safety":
                assert not moved & {a.name for a in node.names}, rel
