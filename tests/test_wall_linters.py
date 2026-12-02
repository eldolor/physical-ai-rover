# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_wall_linters.py

The two costs of the ROS wall, measured so they cannot grow unnoticed.

`tests/test_ros_containment.py` keeps ROS *inside* service/slam/. It says
nothing about the price of that: things that must now exist on both sides
of the wall, and a bridge that could quietly grow into a second ROS. Both
were named as the wall's costs on 2026-09-27; this file is their linter.

**1. Things that exist twice.** Every concept that has a definition on
BOTH sides is listed in `DUPLICATES`, with a check that the two agree.
Three rules:

  * a listed duplicate must AGREE across the wall (a check per entry --
    drift between two copies is the actual failure a duplicate causes);
  * an UNLISTED one is detected where it can be: a non-round number that
    appears as a literal in ROS config and as a constant in the project's
    Python is almost always a hand-copied physical constant (wheel radius,
    track width), so it must be listed or it fails;
  * the list has a budget. Raising `MAX_DUPLICATES` is allowed, in a
    commit that says why -- it is meant to be a decision, never drift.

**2. The bridge becoming a thin copy of ROS.** `picar_bridge` is the only
door through the wall, so it is where (b+) would turn into (c):

  * a route budget (`MAX_BRIDGE_ROUTES`), same rule as above;
  * NO generic routes -- a route that takes a topic, service, action,
    node or parameter NAME from the caller is ROS re-exported over HTTP,
    which is exactly "a thin copy", so it is banned outright;
  * every route has a consumer outside the container -- a route nothing
    calls is growth with no reason;
  * every route is listed in the bridge's own docstring, so the door's
    inventory is readable in one place.

All static: nothing here needs ROS or the container.
Run with: pytest tests/test_wall_linters.py -v
"""

import math
import re
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
SLAM = ROOT / "service/slam"
CONFIG = SLAM / "src/picar_bringup/config"
XACRO = SLAM / "src/picar_description/urdf/picar.urdf.xacro"
BRIDGE = SLAM / "src/picar_bridge/picar_bridge/bridge.py"
# Y7 (3.277): the project's side of the body's physical numbers is ONE file,
# the Rover's description; robot/safety.py, robot/motion.py and
# robot/hardware_robot.py read their constants from it (aliases until Y8).
BODY_YAML = ROOT / "bodies/rover/body.yaml"

# Where the project's side of a duplicate may live (and where a bridge
# route's consumer may be). tests/ counts as a consumer: R3's /tf and /pan
# are measurement hooks and exist for the tests that use them.
PROJECT_DIRS = ("robot", "sim", "world", "control", "brain")
CONSUMER_DIRS = PROJECT_DIRS + ("tests", "web-twin")

# ---------- budgets: raise deliberately, never to make a test pass ----------

# 2026-09-27: ten concepts, all listed below. An eleventh is a decision.
# 2026-10-01 (3.27): eleven -- the lidar's mounting offset. The URDF must
# carry it (TF places every scan with it) and robot/safety.py must too (it
# judges distance to the chassis off the scan BEFORE ROS, by design, 3.16),
# so it cannot live on one side only.
# 2026-10-03 (3.35): twelve -- the skid-steer track scrub. The robot server
# needs it for direct-mode turns and odometry (which never pass through ROS)
# and diff_drive_controller needs it for twists, so it exists on both sides;
# both read one env var at start-up, and this pins their defaults.
# 2026-11-21 (3.199): thirteen -- the no-go margin. The bridge draws each zone
# grown (keepout.GROW_M, 3.195) and the robot server refuses a person's goal
# within world/nogo.py GOAL_CLEAR_M of a zone, which must cover the cells the
# bridge draws; the refusal is the robot server's (a person's goal, before
# arbitration), the drawing the bridge's, so the margin exists on both sides.
# 2026-11-28 (3.237.A): fourteen -- the pan-tilt camera's mounting. The sim
# decides which low things the camera's picture holds from the lens's place,
# height and pitch (`sim/grid_world.py` CAMERA_*), which TF places from the
# xacro; one concept, four numbers, checked together.
MAX_DUPLICATES = 14
# 2026-09-27: thirteen method+path pairs (R4-R6). A fourteenth is a decision.
# 14 since 3.68: POST /nav/keepout, the one way the robot server's refusals
# reach nav2's planner (a wedge it cannot otherwise hear of).
# 15 since 3.50.D4: POST /slam/remap, a person's "re-map now" -- the one
# trigger the bridge cannot see for itself (the user's choice, 2026-10-23).
# 16 since 3.161: POST /nav/zones, a person's no-go zones -- the one way a
# person's drawing reaches nav2's planner (3.161.A D2 registers it here).
MAX_BRIDGE_ROUTES = 16


# ---------- reading both sides ----------

def _yaml(name):
    return yaml.safe_load((CONFIG / name).read_text())


def _params(name, node):
    return _yaml(name)[node]["ros__parameters"]


def _xacro(name):
    m = re.search(rf'<xacro:property name="{name}"\s+value="([^"]+)"', XACRO.read_text())
    assert m, f"xacro property {name} is gone"
    return float(m.group(1))


def _body():
    """bodies/rover/body.yaml as written (read here, not through
    robot/body.py, so the linter judges the file itself)."""
    return yaml.safe_load(BODY_YAML.read_text())


def _body_lidar_x():
    return next(s for s in _body()["sensors"] if s["kind"] == "lidar2d")["mount"]["x_m"]


def _footprint_xy(text):
    """A nav2 footprint string, or collision_monitor's flat point list, as
    (half_length, half_width)."""
    nums = [abs(float(v)) for v in re.findall(r"-?\d+\.\d+", str(text))]
    return max(nums[0::2]), max(nums[1::2])


# ---------- the registry: every concept that exists on both sides ----------

def _wheel_radius():
    from sim.mock_robot import WHEEL_RADIUS_M
    values = {
        "xacro": _xacro("wheel_radius"),
        "controllers.yaml": _params("controllers.yaml", "diff_drive_controller")["wheel_radius"],
        "sim/mock_robot.py": WHEEL_RADIUS_M,
        "bodies/rover/body.yaml": _body()["drive"]["diff"]["wheel_radius_m"],
    }
    return len(set(values.values())) == 1, values


def _wheel_separation():
    from sim.mock_robot import TRACK_WIDTH_M
    values = {
        "xacro": _xacro("wheel_separation"),
        "controllers.yaml": _params("controllers.yaml", "diff_drive_controller")["wheel_separation"],
        "sim/mock_robot.py": TRACK_WIDTH_M,
        "bodies/rover/body.yaml": _body()["drive"]["diff"]["track_m"],
    }
    return len(set(values.values())) == 1, values


def _track_scrub():
    """3.35: skid steer's effective/geometric track. Every DEFAULT must be
    1.0-and-equal: body.yaml's nominal (Y7; it was config/robot.yaml's until
    the measurement moved to a unit's calibration file, D-5), HardwareRobot's,
    controllers.yaml's and the launch file's. On the car one env var,
    TRACK_SCRUB, sets both sides."""
    import inspect
    from robot import hardware_robot
    launch = (SLAM / "src/picar_bringup/launch/picar.launch.py").read_text()
    m = re.search(r'TRACK_SCRUB_DEFAULT = "([^"]+)"', launch)
    assert m, "picar.launch.py no longer names its TRACK_SCRUB default"
    values = {
        "bodies/rover/body.yaml calibration.track_scrub": float(_body()["calibration"]["track_scrub"]),
        "HardwareRobot(track_scrub=)": float(inspect.signature(
            hardware_robot.HardwareRobot.__init__).parameters["track_scrub"].default),
        "controllers.yaml wheel_separation_multiplier": float(
            _params("controllers.yaml", "diff_drive_controller")["wheel_separation_multiplier"]),
        "picar.launch.py TRACK_SCRUB_DEFAULT": float(m.group(1)),
    }
    return len(set(values.values())) == 1, values


def _driver_order():
    """twist_mux's priorities must RANK the drivers the way robot/server.py's
    M4 arbitration does: a person above every autonomous source, and the
    brain and nav2 level (two layers, not rivals)."""
    from robot.interface import DRIVER_PRIORITY
    mux = _params("twist_mux.yaml", "twist_mux")["topics"]
    ros = {"twin-dpad": mux["teleop"]["priority"], "brain": mux["brain"]["priority"],
           "ros": mux["nav"]["priority"]}
    ours = {d: DRIVER_PRIORITY[d] for d in ros}
    def order(p):
        return sorted(p, key=lambda d: (-p[d], d)), {(a, b): p[a] > p[b] for a in p for b in p}
    agree = order(ros)[1] == order(ours)[1]
    return agree, {"twist_mux": ros, "robot/interface.py": ours}


def _control_rate():
    from robot.ros_drive import CONTROL_HZ
    from robot.server import WHEEL_LOOP_INTERVAL_S
    values = {
        "controllers.yaml update_rate": float(_params("controllers.yaml", "controller_manager")["update_rate"]),
        "nav2.yaml controller_frequency": float(_params("nav2.yaml", "controller_server")["controller_frequency"]),
        "robot/server.py wheel loop": round(1.0 / WHEEL_LOOP_INTERVAL_S, 6),
        "robot/ros_drive.py CONTROL_HZ": float(CONTROL_HZ),
    }
    return len(set(values.values())) == 1, values


def _silence_stops():
    """R4 criterion 6: silence stops the wheels within 0.5 s. twist_mux holds
    a silent input for its timeout and diff_drive_controller then waits its
    own, so the two ADD. And each must outlast a couple of periods of the
    20 Hz stream, or ordinary jitter stops a moving robot."""
    from robot.ros_drive import CONTROL_HZ
    mux = max(t["timeout"] for t in _params("twist_mux.yaml", "twist_mux")["topics"].values())
    ddc = _params("controllers.yaml", "diff_drive_controller")["cmd_vel_timeout"]
    period = 1.0 / CONTROL_HZ
    ok = mux + ddc <= 0.5 and min(mux, ddc) >= 2 * period
    return ok, {"twist_mux timeout": mux, "cmd_vel_timeout": ddc, "sum": mux + ddc,
                "stream period": period}


def _lidar_range():
    from sim.mock_robot import LIDAR_RANGE_M
    values = {"slam.yaml max_laser_range": _params("slam.yaml", "slam_toolbox")["max_laser_range"],
              "sim/mock_robot.py LIDAR_RANGE_M": LIDAR_RANGE_M}
    return len(set(values.values())) == 1, values


def _max_speed():
    from sim.mock_robot import WHEEL_MAX_RAD_S, WHEEL_RADIUS_M
    ddc = _params("controllers.yaml", "diff_drive_controller")
    values = {"controllers.yaml linear max": ddc["linear.x.max_velocity"],
              "sim wheel ceiling": round(WHEEL_MAX_RAD_S * WHEEL_RADIUS_M, 6),
              "bodies/rover/body.yaml drive.max_v_m_s": _body()["drive"]["max_v_m_s"]}
    first = values["controllers.yaml linear max"]
    return all(abs(v - first) < 1e-6 for v in values.values()), values


def _footprint():
    """nav2 plans with, and collision_monitor checks, a rectangle that must be
    the URDF's body: its outer length by its outer width. Since 3.18
    robot/safety.py vets with the same rectangle (and sim/grid_world.py
    collides with it); since Y7 (3.277) it reads it from body.yaml, which is
    the copy checked here."""
    nav = _yaml("nav2.yaml")
    fp = _body()["footprint"]
    shapes = {
        "local_costmap": _footprint_xy(nav["local_costmap"]["local_costmap"]["ros__parameters"]["footprint"]),
        "global_costmap": _footprint_xy(nav["global_costmap"]["global_costmap"]["ros__parameters"]["footprint"]),
        "collision_monitor": _footprint_xy(nav["collision_monitor"]["ros__parameters"]["FootprintApproach"]["points"]),
        "bodies/rover/body.yaml": (round(fp["length_m"] / 2, 6), round(fp["width_m"] / 2, 6)),
    }
    urdf = (round(_xacro("body_length") / 2, 6), round(_xacro("body_width") / 2, 6))
    ok = all(abs(s[0] - urdf[0]) < 1e-6 and abs(s[1] - urdf[1]) < 1e-6 for s in shapes.values())
    return ok, {**shapes, "urdf (half length, half width)": urdf}


def _collision_veto():
    """Deliberately two collars in SERIES, safety.py last (R6). What must
    hold: both still exist, and robot/safety.py is still the one that sees
    every path -- the only thing a static check can see is that it is not
    gone."""
    safety = (ROOT / "robot/safety.py").read_text()
    nav = _yaml("nav2.yaml")
    ok = "def vet_wheel_velocity" in safety and "collision_monitor" in nav
    return ok, {"robot/safety.py vet_wheel_velocity": "def vet_wheel_velocity" in safety,
                "nav2.yaml collision_monitor": "collision_monitor" in nav}


def _map_thresholds():
    """ROS's 0-100 occupancy becomes our tri-state in ONE place. A second
    copy of the thresholds anywhere else is the drift this entry exists to
    catch."""
    offenders = []
    for d in PROJECT_DIRS:
        for f in (ROOT / d).rglob("*.py"):
            if f.name == "ros_world.py":
                continue
            if re.search(r"\b(OCCUPIED_AT|FREE_BELOW)\b", f.read_text()):
                offenders.append(str(f.relative_to(ROOT)))
    return not offenders, {"thresholds outside world/ros_world.py": offenders}


def _lidar_offset():
    """The lidar sits ahead of base_link (3.27). TF places every beam with
    the xacro's laser_x; robot/safety.py moves returns into the body frame
    with LIDAR_X_M (body.yaml's lidar mount since Y7), and the sim casts
    from it."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "convert_wall", SLAM / "src/picar_bridge/picar_bridge/convert.py")
    convert = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(convert)
    values = {"xacro laser_x": _xacro("laser_x"), "bodies/rover/body.yaml lidar mount x_m": _body_lidar_x(),
              # 3.221: the bridge masks the self box off the scan with it
              "convert.py LASER_X_M": convert.LASER_X_M}
    return len(set(values.values())) == 1, values


def _nogo_goal_margin():
    """3.199: a person's goal is refused within GOAL_CLEAR_M of a zone, and
    the bridge's drawn cells reach GROW_M (its corner arcs' polygon) plus a
    cell's diagonal from the zone: the refusal must cover that reach, and by
    no more than 5 mm (a wider band would refuse taps nav2 could reach)."""
    import importlib.util
    from world.nogo import GOAL_CLEAR_M
    spec = importlib.util.spec_from_file_location(
        "keepout_wall", SLAM / "src/picar_bridge/picar_bridge/keepout.py")
    keepout = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(keepout)
    square = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]
    arc = max(max(-x, x - 1.0, -y, y - 1.0, math.hypot(max(-x, 0, x - 1), max(-y, 0, y - 1)))
              for x, y in keepout.grown(square))
    reach = arc + math.hypot(keepout.RES_M, keepout.RES_M)
    values = {"world/nogo.py GOAL_CLEAR_M": GOAL_CLEAR_M,
              "keepout drawn reach (grown + a cell's diagonal)": round(reach, 6)}
    return reach <= GOAL_CLEAR_M <= reach + 0.005, values


def _camera_mount():
    """3.237.A: the sim's camera view (which low things a frame holds) and
    TF's camera frame come from the same mounting: the pan axis `pan_x`
    behind base_link, the lens `camera_x` ahead of it, the lens off the
    floor (base_link at `wheel_radius`, then `pan_z` + `camera_up`: the
    xacro's own "0.210 m off the floor"), the wedge `camera_pitch`."""
    from sim import grid_world as g
    xacro = (_xacro("pan_x"), _xacro("camera_x"), round(_xacro("wheel_radius") + _xacro("pan_z") + _xacro("camera_up"), 6),
             round(math.degrees(_xacro("camera_pitch")), 1))
    sim = (g.CAMERA_PAN_X_M, g.CAMERA_LENS_X_M, g.CAMERA_Z_M, g.CAMERA_MOUNT_PITCH_DEG)
    return xacro == sim, {"xacro pan_x, camera_x, wheel_radius + pan_z + camera_up, camera_pitch (deg)": xacro,
                          "sim/grid_world.py CAMERA_*": sim}


DUPLICATES = {
    "pan-tilt camera mounting (sim view vs TF)": _camera_mount,
    "no-go goal margin (D5 vs the drawn mask)": _nogo_goal_margin,
    "lidar mounting offset": _lidar_offset,
    "wheel radius": _wheel_radius,
    "wheel separation": _wheel_separation,
    "skid-steer track scrub (default)": _track_scrub,
    "driver priority order (M4 vs twist_mux)": _driver_order,
    "control rate (20 Hz)": _control_rate,
    "silence stops the wheels (timeouts)": _silence_stops,
    "lidar range": _lidar_range,
    "linear speed ceiling": _max_speed,
    "chassis footprint": _footprint,
    "collision veto (safety.py + collision_monitor)": _collision_veto,
    "occupancy thresholds (map format)": _map_thresholds,
}

# The value each registered physical constant carries, so the unlisted-
# duplicate detector knows these are accounted for.
REGISTERED_VALUES = {0.172, 0.253, 0.231, 0.1265, 0.1155, 0.0425, 0.048, 0.009}


def test_duplicates_are_within_budget():
    assert len(DUPLICATES) <= MAX_DUPLICATES, (
        f"{len(DUPLICATES)} concepts now exist on both sides of the ROS wall "
        f"(budget {MAX_DUPLICATES}). Either remove one side, or raise "
        "MAX_DUPLICATES in a commit that says why.")


@pytest.mark.parametrize("name", sorted(DUPLICATES))
def test_each_duplicate_agrees_across_the_wall(name):
    ok, values = DUPLICATES[name]()
    assert ok, f"'{name}' disagrees across the ROS wall: {values}"


def _is_round(v):
    """0.25, 20, 0.05 -- values chosen, not measured. A hand-copied physical
    constant (0.0325, 0.172) is not round, which is what makes it findable."""
    v = abs(v)
    return v == 0 or abs(v * 20 - round(v * 20)) < 1e-9 or abs(v * 100 - round(v * 100)) < 1e-9


def _ros_literals():
    out = {}
    for f in list(CONFIG.glob("*.yaml")) + [XACRO]:
        for m in re.finditer(r"(?<![\w.])-?(\d+\.\d+)(?![\w.])", f.read_text()):
            v = float(m.group(1))
            if not _is_round(v):
                out.setdefault(round(v, 6), set()).add(f.name)
    return out


def _project_constants():
    out = {}
    for d in PROJECT_DIRS:
        for f in (ROOT / d).rglob("*.py"):
            for m in re.finditer(r"^([A-Z][A-Z0-9_]+)\s*=\s*(-?\d+\.\d+)\s*(#.*)?$",
                                 f.read_text(), re.M):
                v = float(m.group(2))
                if not _is_round(v):
                    out.setdefault(round(abs(v), 6), set()).add(
                        f"{f.relative_to(ROOT)}:{m.group(1)}")
    return out


def test_no_unlisted_physical_constant_is_copied_across_the_wall():
    ros, ours = _ros_literals(), _project_constants()
    shared = {v: (sorted(ros[v]), sorted(ours[v])) for v in ros.keys() & ours.keys()}
    unlisted = {v: w for v, w in shared.items() if v not in REGISTERED_VALUES}
    assert not unlisted, (
        "a non-round value appears in ROS config AND as a project constant -- "
        f"almost certainly a copied physical constant: {unlisted}. Register it "
        "in DUPLICATES with a check that the copies agree (and add it to "
        "REGISTERED_VALUES), or derive one side from the other.")


# ---------- the bridge ----------

def _bridge_routes():
    """(METHOD, path) for every route picar_bridge's handler serves."""
    src = BRIDGE.read_text()
    routes = set()
    for method in ("GET", "POST", "DELETE", "PUT", "PATCH"):
        m = re.search(rf"def do_{method}\(self\).*?(?=\n        def |\n    return Handler)", src, re.S)
        if not m:
            continue
        for p in re.findall(r'path\s*==\s*"(/[^"]*)"', m.group(0)):
            routes.add((method, p))
    return routes


def test_the_route_scanner_sees_the_bridge():
    # A regex that silently matches nothing would pass every test below.
    assert ("POST", "/cmd_vel") in _bridge_routes()
    assert ("GET", "/slam/map") in _bridge_routes()


def test_bridge_routes_are_within_budget():
    routes = _bridge_routes()
    assert len(routes) <= MAX_BRIDGE_ROUTES, (
        f"picar_bridge serves {len(routes)} routes (budget {MAX_BRIDGE_ROUTES}): "
        f"{sorted(routes)}. A growing door is how the wall becomes a thin copy "
        "of ROS -- raise MAX_BRIDGE_ROUTES only in a commit that says why.")


GENERIC_NAMES = r"(topic|service|action|node|param|parameter|msg_type|type)"


def test_bridge_has_no_generic_routes():
    """A route that takes a ROS NAME from the caller re-exports ROS itself.
    Every route must mean one thing in the project's vocabulary."""
    src = BRIDGE.read_text()
    offenders = re.findall(rf'(?:q|query|body|params)\.get\(\s*["\']{GENERIC_NAMES}["\']', src)
    offenders += [p for _, p in _bridge_routes() if re.search(rf"/{GENERIC_NAMES}s?(/|$)", p)
                  and p not in ("/nav/stats",)]
    assert not offenders, f"generic ROS pass-through in picar_bridge: {offenders}"


def test_every_bridge_route_has_a_consumer_outside_the_container():
    corpus = ""
    for d in CONSUMER_DIRS:
        for f in (ROOT / d).rglob("*"):
            if f.suffix in (".py", ".js") and f.is_file():
                corpus += f.read_text(errors="ignore")
    unused = sorted(p for _, p in _bridge_routes() if f'"{p}' not in corpus and f"'{p}" not in corpus
                    and f"{p}?" not in corpus)
    assert not unused, f"bridge routes nothing outside service/slam/ calls: {unused}"


def test_every_bridge_route_is_in_its_docstring():
    doc = BRIDGE.read_text().split('"""')[1]
    missing = sorted(f"{m} {p}" for m, p in _bridge_routes() if p not in doc)
    assert not missing, f"undocumented picar_bridge routes: {missing}"


# ---------- Y7 (3.277): body.yaml is the project's side ----------

@pytest.mark.parametrize("entry, path, value", [
    ("chassis footprint", ("footprint", "length_m"), 0.254),
    ("chassis footprint", ("footprint", "width_m"), 0.230),
    ("wheel radius", ("drive", "diff", "wheel_radius_m"), 0.041),
    ("wheel separation", ("drive", "diff", "track_m"), 0.173),
    ("linear speed ceiling", ("drive", "max_v_m_s"), 0.7),
    ("lidar mounting offset", ("sensors", 0, "mount", "x_m"), 0.041),
])
def test_a_body_yaml_off_the_ros_side_fails_its_entry(entry, path, value, tmp_path, monkeypatch):
    """Criterion d: the linter reads body.yaml itself, so a description that
    drifts from the xacro / nav2.yaml / controllers.yaml by 1 mm fails."""
    assert DUPLICATES[entry]()[0], f"{entry} must agree before the plant"
    data = yaml.safe_load(BODY_YAML.read_text())
    node = data
    for key in path[:-1]:
        node = node[key]
    node[path[-1]] = value
    planted = tmp_path / "body.yaml"
    planted.write_text(yaml.safe_dump(data))
    monkeypatch.setattr(sys.modules[__name__], "BODY_YAML", planted)
    ok, values = DUPLICATES[entry]()
    assert not ok, f"{entry} did not see body.yaml's {path} = {value}: {values}"
