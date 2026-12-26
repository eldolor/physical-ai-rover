# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
# FAULT (3.260.L, 2026-12-26), NOT FIXED: do not reuse the planner cases as they are. A disc more than about 0.5 m
# from the start may never be drawn on the global costmap (likely cause: the mask is published with no scan and no new
# map). 8 of L7's 96 marked routes ran through one. evaluations/lip-mark-3260l/disc_check.py finds such routes.
"""service/slam/probe/lip_probe.py -- 3.260.K: nav2's own planner_server asked
for the way out of a spot at a stairwell's lip, with and without keepout discs.

Runs INSIDE the ROS container (rclpy: CLAUDE.md rule 3). No robot, no SLAM, no
controller: this node publishes a map, the map -> base_footprint transform and
the keepout mask (the bridge's own `picar_bridge.keepout.mask()`), and starts
nav2's planner_server on the image's nav2.yaml.

    python3 lip_probe.py CASES.json OUT.json
    python3 lip_probe.py watch OUT.jsonl      # 3.260.L: beside the live stack, read-only

CASES: {"maps": {name: {w, h, res, data}}, "cases": [{id, map, start, goal,
spots}]}, metres with y up.
"""
import importlib.util
import json
import math
import subprocess
import sys
import time

import rclpy
from geometry_msgs.msg import PoseStamped, TransformStamped
from lifecycle_msgs.srv import ChangeState
from nav2_msgs.action import ComputePathToPose
from nav2_msgs.msg import CostmapFilterInfo
from nav_msgs.msg import OccupancyGrid
from picar_bridge import keepout
from rclpy.action import ActionClient
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from tf2_ros import TransformBroadcaster

LAUNCH = "/ws/src/picar_bringup/launch/picar.launch.py"


def nav2_yaml():
    """nav2.yaml as the launch file hands it to planner_server (Jazzy's names)."""
    s = importlib.util.spec_from_file_location("picar_launch", LAUNCH)
    m = importlib.util.module_from_spec(s)
    s.loader.exec_module(m)
    return m._config("nav2.yaml")


SETTLE_S = 2.5                    # the global costmap updates at 2 Hz


def main(cases_path, out_path):
    spec = json.load(open(cases_path))
    rclpy.init()
    n = Node("lip_probe")
    latched = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL,
                         reliability=ReliabilityPolicy.RELIABLE)
    maps, masks = (n.create_publisher(OccupancyGrid, t, latched) for t in ("/map", "/keepout_mask"))
    infos = n.create_publisher(CostmapFilterInfo, "/costmap_filter_info", latched)
    tf, at = TransformBroadcaster(n), [spec["cases"][0]["start"]]

    def beat():
        t = TransformStamped()
        t.header.stamp, t.header.frame_id, t.child_frame_id = n.get_clock().now().to_msg(), "map", "base_footprint"
        t.transform.translation.x, t.transform.translation.y = float(at[0][0]), float(at[0][1])
        t.transform.rotation.w = 1.0
        tf.sendTransform(t)
    n.create_timer(0.05, beat)

    def grid(pub, w, h, res, x0, y0, data):
        m = OccupancyGrid()
        m.header.frame_id, m.header.stamp = "map", n.get_clock().now().to_msg()
        m.info.resolution, m.info.width, m.info.height = float(res), int(w), int(h)
        m.info.origin.position.x, m.info.origin.position.y = float(x0), float(y0)
        m.info.origin.orientation.w = 1.0
        m.data = [int(v) for v in data]
        pub.publish(m)

    def spin(s):
        end = time.time() + s
        while time.time() < end:
            rclpy.spin_once(n, timeout_sec=0.02)

    def wait(f, s=30.0):
        rclpy.spin_until_future_complete(n, f, timeout_sec=s)
        if f.result() is None:
            raise SystemExit("no answer from planner_server")
        return f.result()

    def put_map(name):
        m = spec["maps"][name]
        grid(maps, m["w"], m["h"], m["res"], 0.0, 0.0, m["data"])

    def put_mask(spots):
        k = keepout.mask([{**s, "until": math.inf} for s in spots])
        grid(masks, k["width"], k["height"], k["resolution_m"], k["origin_x_m"], k["origin_y_m"], k["data"])

    info = CostmapFilterInfo()
    info.header.frame_id, info.filter_mask_topic, info.multiplier = "map", "/keepout_mask", 1.0
    infos.publish(info)
    last = spec["cases"][0]["map"]
    put_map(last)
    put_mask([])
    server = subprocess.Popen(["ros2", "run", "nav2_planner", "planner_server", "--ros-args", "--params-file", nav2_yaml()],
                              stdout=open(out_path + ".log", "w"), stderr=subprocess.STDOUT)
    try:
        change = n.create_client(ChangeState, "/planner_server/change_state")
        if not change.wait_for_service(timeout_sec=30):
            raise SystemExit("planner_server did not start")
        for tid in (1, 3):                       # configure, activate
            req = ChangeState.Request()
            req.transition.id = tid
            if not wait(change.call_async(req), 60).success:
                raise SystemExit(f"transition {tid} failed")
        ask = ActionClient(n, ComputePathToPose, "compute_path_to_pose")
        ask.wait_for_server(timeout_sec=30)
        spin(4.0)
        rows = []
        for c in spec["cases"]:
            if c["map"] != last:
                last = c["map"]
                put_map(last)
                spin(1.0)
            at[0] = c["start"]
            put_mask(c["spots"])
            spin(SETTLE_S)
            g = ComputePathToPose.Goal()
            g.use_start, g.planner_id = True, "GridBased"
            for p, (x, y) in ((g.start, c["start"]), (g.goal, c["goal"])):
                p.header.frame_id, p.pose.position.x, p.pose.position.y = "map", float(x), float(y)
                p.pose.orientation.w = 1.0
            h = wait(ask.send_goal_async(g))
            r = wait(h.get_result_async())
            path = [(round(q.pose.position.x, 3), round(q.pose.position.y, 3)) for q in r.result.path.poses]
            rows.append({"id": c["id"], "status": r.status, "error": getattr(r.result, "error_code", None), "path": path})
            json.dump(rows, open(out_path, "w"))
    finally:
        server.terminate()


def watch(out_path):
    """3.260.L's diagnosis: every plan nav2 follows, the global costmap 1.5 m
    round the robot at that instant, the behavior tree's steps and the pose.
    It publishes nothing. Map frame throughout; `t` is the wall clock."""
    from nav2_msgs.msg import BehaviorTreeLog
    from nav_msgs.msg import Path
    from tf2_ros import Buffer, TransformListener
    rclpy.init()
    n, out = Node("lip_watch"), open(out_path, "w", buffering=1)
    buf, cost = Buffer(), [None]
    TransformListener(buf, n)

    def put(kind, **kw):
        out.write(json.dumps({"t": round(time.time(), 2), "kind": kind, **kw}) + "\n")

    def pose():
        try:
            t = buf.lookup_transform("map", "base_footprint", rclpy.time.Time()).transform
        except Exception:  # noqa: BLE001 -- no transform yet
            return None
        yaw = 2 * math.atan2(t.rotation.z, t.rotation.w)
        return [round(t.translation.x, 3), round(t.translation.y, 3), round(yaw, 3)]

    def on_plan(m):
        at, g = pose(), cost[0]
        row = {"pose": at, "path": [(round(q.pose.position.x, 3), round(q.pose.position.y, 3)) for q in m.poses]}
        if g is not None:
            i = g.info
            row["costmap"] = {"w": i.width, "h": i.height, "res": i.resolution,
                              "x0": i.origin.position.x, "y0": i.origin.position.y, "data": list(g.data)}
        put("plan", **row)
    n.create_subscription(OccupancyGrid, "/global_costmap/costmap", lambda m: cost.__setitem__(0, m),
                          QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL,
                                     reliability=ReliabilityPolicy.RELIABLE))
    n.create_subscription(Path, "/plan", on_plan, 10)
    n.create_subscription(BehaviorTreeLog, "/behavior_tree_log",
                          lambda m: put("bt", events=[[e.node_name, e.current_status] for e in m.event_log]), 50)
    n.create_timer(0.2, lambda: put("pose", at=pose()))
    rclpy.spin(n)


if __name__ == "__main__":
    watch(sys.argv[2]) if sys.argv[1] == "watch" else main(*sys.argv[1:3])
