# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""The whole ROS side, in one launch -- PLAN-ros-alignment.md R4.

    twist_mux -> diff_drive_controller -> picar_sim_hardware -> HTTP -> robot/server.py
    robot_state_publisher (URDF, R3) . joint_state_broadcaster . picar_bridge
    slam_toolbox (R5): /scan + odom -> /map and map -> odom; started, saved
        and reloaded by the bridge (3.50.D)
    nav2 (R6): planner, controller, behaviours, bt_navigator -> cmd_vel/nav
    collision_monitor (R6): twist_mux -> /cmd_vel_mux -> collision_monitor
                            -> diff_drive_controller  (the collars in series)
    foxglove_bridge (2026-09-27): a READ-ONLY window for Foxglove on :8765 --
        every topic, including the brain's (/brain/status, /diagnostics,
        /brain/markers), and no way to publish, call services or set params.
        Only with PICAR_FOXGLOVE=1 since 3.81 (14 MB the Rover does not need)
"""
import os
import tempfile

import yaml
from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import Shutdown
from launch.substitutions import Command, PathJoinSubstitution
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue
from launch_ros.substitutions import FindPackageShare


# 3.385.G: Jazzy (service/slam/Dockerfile) or Humble (Dockerfile.humble); the
# base image sets ROS_DISTRO. The yaml files are written for Humble and
# _for_jazzy() rewrites the keys Jazzy renamed, so the two share one set of
# numbers and cannot drift apart.
ROS_DISTRO = os.environ.get("ROS_DISTRO", "humble")
if ROS_DISTRO not in ("humble", "jazzy"):
    # Refused, not guessed: an empty or unknown value is a broken image.
    raise RuntimeError(f"ROS_DISTRO {ROS_DISTRO!r}: picar.launch.py knows humble and jazzy")
JAZZY = ROS_DISTRO == "jazzy"
# Where the rewritten yaml goes: one file per config name, overwritten at
# each launch, so restarts leave nothing behind.
GENERATED_DIR = os.path.join(tempfile.gettempdir(), "picar_bringup")
# Jazzy's diff_drive_controller takes only TwistStamped, on ~/cmd_vel.
JAZZY_BASE_CMD = "/diff_drive_controller/cmd_vel"


def _for_jazzy(name, params):
    """The Humble parameters in `name` (a picar_bringup/config file), with
    Jazzy's renames applied. Every change is listed here and in
    docs/engineering/ros/ENGINEERING.md."""
    if name == "controllers.yaml":
        # Gone on Jazzy: the controller is stamped only.
        params["diff_drive_controller"]["ros__parameters"].pop("use_stamped_vel", None)
    elif name == "twist_mux.yaml":
        # Inputs and output stamped, so the stamp reaches diff_drive_controller.
        params["twist_mux"]["ros__parameters"]["use_stamped"] = True
    elif name == "nav2.yaml":
        cs = params["controller_server"]["ros__parameters"]
        cs["progress_checker_plugins"] = [cs.pop("progress_checker_plugin")]
        cs["enable_stamped_cmd_vel"] = True
        grid = params["planner_server"]["ros__parameters"]["GridBased"]
        grid["plugin"] = grid["plugin"].replace("/", "::")
        bs = params["behavior_server"]["ros__parameters"]
        bs["local_costmap_topic"] = bs.pop("costmap_topic")
        bs["local_footprint_topic"] = bs.pop("footprint_topic")
        bs["global_costmap_topic"] = "global_costmap/costmap_raw"
        bs["global_footprint_topic"] = "global_costmap/published_footprint"
        # Humble's behaviours ran in `global_frame`, which we set to odom;
        # Jazzy's run in `local_frame`, with `global_frame` the map's.
        bs["local_frame"] = bs.pop("global_frame")
        bs["global_frame"] = "map"
        for b in bs["behavior_plugins"]:
            bs[b]["plugin"] = bs[b]["plugin"].replace("/", "::")
        bs["enable_stamped_cmd_vel"] = True
        cm = params["collision_monitor"]["ros__parameters"]
        cm["cmd_vel_out_topic"] = JAZZY_BASE_CMD
        cm["enable_stamped_cmd_vel"] = True
        # The bridge counts stops and slowdowns from it (GET /nav/stats);
        # Humble's monitor has no such output.
        cm["state_topic"] = "/collision_monitor_state"
        # Jazzy reads a polygon's points as a string of [x, y] pairs, the
        # costmaps' footprint format; Humble read a flat list of numbers.
        for poly in cm["polygons"]:
            pts = cm[poly].get("points")
            if isinstance(pts, list):
                pairs = [f"[{pts[i]}, {pts[i + 1]}]" for i in range(0, len(pts), 2)]
                cm[poly]["points"] = "[" + ", ".join(pairs) + "]"
            # Humble acts on more than `max_points` returns; Jazzy deprecates
            # it for `min_points`, at least that many, and reads an old
            # max_points as min = max + 1 (nav2 1.3.14 polygon.cpp). Stated
            # outright, the same trigger count.
            if "max_points" in cm[poly]:
                cm[poly]["min_points"] = cm[poly].pop("max_points") + 1
    return params


def _config(name, edit=None):
    """picar_bringup/config/<name>, or a temporary copy with `edit` and, on
    Jazzy, _for_jazzy() applied."""
    path = os.path.join(get_package_share_directory("picar_bringup"), "config", name)
    if edit is None and not JAZZY:
        return path
    with open(path) as f:
        params = yaml.safe_load(f)
    if edit is not None:
        edit(params)
    if JAZZY:
        params = _for_jazzy(name, params)
    os.makedirs(GENERATED_DIR, exist_ok=True)
    out = os.path.join(GENERATED_DIR, name)
    tmp = out + ".tmp"
    with open(tmp, "w") as f:
        yaml.safe_dump(params, f)
    os.replace(tmp, out)
    return out


# 3.35: the real chassis' skid-steer correction, from the same env var the
# robot server reads. Unset is 1.0 -- right for the simulator, whose body
# does not scrub -- and leaves controllers.yaml exactly as shipped.
TRACK_SCRUB_DEFAULT = "1.0"


def _controllers_with_scrub():
    scrub = float(os.environ.get("TRACK_SCRUB", TRACK_SCRUB_DEFAULT))
    if not scrub > 0:
        raise ValueError(f"TRACK_SCRUB must be positive, got {scrub!r}")
    if scrub == 1.0:
        return _config("controllers.yaml")

    def edit(params):
        params["diff_drive_controller"]["ros__parameters"]["wheel_separation_multiplier"] = scrub
    return _config("controllers.yaml", edit)


def generate_launch_description():
    robot_url = os.environ.get("ROBOT_URL", "http://host.docker.internal:8000")
    xacro_file = PathJoinSubstitution(
        [FindPackageShare("picar_description"), "urdf", "picar.urdf.xacro"])
    description = ParameterValue(
        Command(["xacro ", xacro_file, " robot_url:=", robot_url]), value_type=str)
    controllers = _controllers_with_scrub()
    mux = _config("twist_mux.yaml")
    nav2 = _config("nav2.yaml")
    # nav2's controller and behaviours publish cmd_vel; theirs is the `nav`
    # input of twist_mux, below a person's.
    to_nav = [("cmd_vel", "cmd_vel/nav")]
    nav_nodes = ["controller_server", "planner_server", "behavior_server", "bt_navigator"]

    foxglove = os.environ.get("PICAR_FOXGLOVE", "0") == "1"

    return LaunchDescription([
        Node(package="robot_state_publisher", executable="robot_state_publisher",
             parameters=[{"robot_description": description}]),
        # On Jazzy the controller manager reads the URDF from
        # /robot_description (robot_state_publisher's, latched), not a parameter.
        Node(package="controller_manager", executable="ros2_control_node",
             parameters=([controllers] if JAZZY
                         else [{"robot_description": description}, controllers]),
             output="both"),
        Node(package="controller_manager", executable="spawner",
             arguments=["joint_state_broadcaster"]),
        Node(package="controller_manager", executable="spawner",
             arguments=["diff_drive_controller"]),
        Node(package="twist_mux", executable="twist_mux", parameters=[mux],
             # R6: into collision_monitor, which feeds diff_drive_controller.
             remappings=[("cmd_vel_out", "/cmd_vel_mux")]),
        # R5: the map, and the robot's place on it -- slam_toolbox, which
        # the BRIDGE starts (3.50.D3, picar_bridge/slam_process.py): the async
        # node mapping from empty, or the localisation node on the saved map,
        # swapped for a fresh map if the reload does not fit. A launch file
        # cannot swap a node at run time. It reads the same slam.yaml.
        # It ends the launch if it dies (3.50.D3 review): slam_toolbox is its
        # child, and must not run on with no bridge to hold or stop it.
        Node(package="picar_bridge", executable="bridge", output="both",
             on_exit=Shutdown(reason="picar_bridge exited")),
        # R6: nav2, and collision_monitor between the mux and the base.
        Node(package="nav2_controller", executable="controller_server",
             parameters=[nav2], remappings=to_nav, output="both"),
        Node(package="nav2_planner", executable="planner_server",
             parameters=[nav2], output="both"),
        Node(package="nav2_behaviors", executable="behavior_server",
             parameters=[nav2], remappings=to_nav, output="both"),
        Node(package="nav2_bt_navigator", executable="bt_navigator",
             parameters=[nav2], output="both"),
        Node(package="nav2_lifecycle_manager", executable="lifecycle_manager",
             name="lifecycle_manager_navigation",
             parameters=[{"autostart": True, "node_names": nav_nodes}]),
        Node(package="nav2_collision_monitor", executable="collision_monitor",
             parameters=[nav2], output="both"),
        Node(package="nav2_lifecycle_manager", executable="lifecycle_manager",
             name="lifecycle_manager_collision",
             parameters=[{"autostart": True, "node_names": ["collision_monitor"]}]),
        # Read-only on purpose: foxglove_bridge's default capabilities let a
        # client PUBLISH, call services and set parameters -- a second door
        # into the wheels that skips robot/server.py's arbitration. Only the
        # connection graph is offered, so it can look and never touch.
        # Opt-in (3.81 T3): a viewer for a person at a laptop, not part of
        # the robot. PICAR_FOXGLOVE=1 on the container turns it on.
        *([Node(package="foxglove_bridge", executable="foxglove_bridge",
                parameters=[{"port": 8765, "address": "0.0.0.0",
                             "capabilities": ["connectionGraph"]}],
                output="log")] if foxglove else []),
    ])
