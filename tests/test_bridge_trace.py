# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.375: the mission id through the ROS bridge (Y18 follow-up).

C1: `picar_bridge/trace.py` (pure Python, run here under a real
`http.server`); `bridge.py` imports rclpy, so its wiring is checked as text.
C2: the robot server's two bridge clients send `x-mission-id`.
"""

import http.client
import http.server
import re
import sys
import threading
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "service/slam/src/picar_bridge"
sys.path.insert(0, str(PKG))
from picar_bridge import auth, trace  # noqa: E402

from robot import identity  # noqa: E402
from robot.ros_drive import RosDriveRobot  # noqa: E402
from world.ros_world import RosWorld  # noqa: E402

BRIDGE_PY = (PKG / "picar_bridge/bridge.py").read_text()


# ---------------- C1: the bridge side ----------------

class _Rig:
    def __init__(self, every_s=30.0, clock=None, secret=""):
        self.lines = []
        self.seen = []
        rig = self
        rlog = trace.RequestLog(every_s, clock) if clock else trace.RequestLog(every_s)
        self.rlog = rlog
        admits = lambda h: auth.gate_admits(h.get("x-app-secret"), secret)  # as bridge.py
        traced = trace.traced(lambda text: rig.lines.append(trace.tag(text)), admits, rlog)

        class H(http.server.BaseHTTPRequestHandler):
            def _ok(self):
                # the bridge's routes check after the decorator ran; /health never does
                if self.path != "/health" and not admits(self.headers):
                    self.send_response(401)
                    self.send_header("content-length", "0")
                    self.end_headers()
                    return
                rig.seen.append(trace.current())
                rig.lines.append(trace.tag("inside the route"))   # a bridge log call
                self.send_response(200)
                self.send_header("content-length", "2")
                self.end_headers()
                self.wfile.write(b"ok")

            @traced
            def do_GET(self):  # noqa: N802
                self._ok()

            @traced
            def do_POST(self):  # noqa: N802
                self.rfile.read(int(self.headers.get("content-length") or 0))
                self._ok()

            def log_message(self, *a):
                pass

        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def call(self, method, path, mission=None, body=b"", secret=None):
        c = http.client.HTTPConnection("127.0.0.1", self.srv.server_port, timeout=5)
        headers = {"x-mission-id": mission} if mission is not None else {}
        if secret is not None:
            headers["x-app-secret"] = secret
        c.request(method, path, body=body, headers=headers)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, data

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


@pytest.fixture
def rig():
    r = _Rig()
    yield r
    r.close()


def test_a_request_with_an_id_logs_the_id_on_its_line_and_every_line_inside(rig):
    assert rig.call("POST", "/goal", "20261212T0900-red_backpack") == (200, b"ok")
    assert rig.lines == ["mission=20261212T0900-red_backpack POST /goal",
                         "mission=20261212T0900-red_backpack inside the route"]


def test_a_request_without_an_id_logs_a_dash_and_no_request_line(rig):
    rig.call("GET", "/odom")
    assert rig.lines == ["mission=- inside the route"]


def test_the_id_is_held_for_the_request_only(rig):
    rig.call("GET", "/odom", "m1")
    rig.call("GET", "/odom")
    assert rig.seen == ["m1", "-"]
    assert trace.current() == "-"                       # this thread never held one
    assert trace.tag("later") == "mission=- later"


def test_a_hostile_id_is_cleaned_like_the_robots(rig):
    rig.call("GET", "/x", "a b{c}=d")
    assert rig.seen == ["a_b_c__d"]
    assert trace.clean_mission_id("x" * 400) == "x" * 160
    for raw in ("a b{c}=d", "  ", "-._:", "red backpack", "é"):
        assert trace.clean_mission_id(raw) == identity.clean_mission_id(raw)


def test_a_twenty_hertz_stream_leaves_one_line_per_id_and_window():
    now = [0.0]
    rig = _Rig(every_s=30.0, clock=lambda: now[0])
    try:
        for i in range(100):
            now[0] = i * 0.05
            rig.call("POST", "/cmd_vel", "m1", b"{}")
        assert [ln for ln in rig.lines if ln.endswith("POST /cmd_vel")] == [
            "mission=m1 POST /cmd_vel"]
        now[0] = 31.0
        rig.call("POST", "/cmd_vel", "m1", b"{}")
        rig.call("POST", "/cmd_vel", "m2", b"{}")
        assert sum(ln.endswith("POST /cmd_vel") for ln in rig.lines) == 3
    finally:
        rig.close()


def test_a_request_that_fails_the_secret_check_leaves_no_line_and_no_key():
    rig = _Rig(secret="s3cret")
    try:
        for i, bad in enumerate((None, "", "wrong")):
            assert rig.call("POST", "/cmd_vel", f"junk{i}", b"{}", secret=bad)[0] == 401
            rig.call("GET", "/health", f"junk-health{i}", secret=bad)   # open route
        assert not any(ln.split()[1] in ("GET", "POST") for ln in rig.lines), rig.lines
        assert len(rig.rlog._last) == 0
        # a refused call under a live id does not spend that id's window
        rig.call("POST", "/goal", "m1", secret="wrong")
        rig.lines.clear()
        assert rig.call("POST", "/goal", "m1", secret="s3cret") == (200, b"ok")
        assert rig.lines == ["mission=m1 POST /goal", "mission=m1 inside the route"]
    finally:
        rig.close()


def test_a_query_string_stays_out_of_the_line(rig):
    rig.call("GET", "/tf?target=a&source=b", "m1")
    assert rig.lines[0] == "mission=m1 GET /tf"


def test_the_bridge_uses_it_on_every_log_call_and_every_route():
    # every ROS log call site is tagged; a wrapper would share one call site
    # and trip rclpy's "severity cannot be changed between calls".
    calls = re.findall(r"get_logger\(\)\s*\.\s*(?:info|warn|warning|error|debug|fatal)\(\s*(\S+)",
                       BRIDGE_PY)
    assert len(calls) >= 30
    bare = [c for c in calls if not c.startswith("mission_trace.tag(")]
    assert bare == [], bare
    for do in ("do_GET", "do_POST", "do_DELETE"):
        assert re.search(rf"@traced\s+def {do}\(", BRIDGE_PY), do
    assert "def get_logger" not in BRIDGE_PY
    # 3.412: the request log and the routes ask the same secret check
    assert re.search(r"mission_trace\.traced\([^\n]*\n\s*admits\)", BRIDGE_PY)
    assert re.search(r"def admits\(headers\):\s+return auth_rules\.gate_admits\("
                     r"headers\.get\(\"x-app-secret\"\), bridge\.secret\)", BRIDGE_PY)
    assert "if not admits(self.headers):" in BRIDGE_PY


# ---------------- C2: the robot server's clients ----------------

class _Recorder:
    def __init__(self):
        self.requests = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        body = {"usable": False}
        if request.url.path == "/cmd_vel":
            body = {"accepted": True}
        return httpx.Response(200, json=body)


@pytest.fixture(autouse=True)
def _no_mission():
    identity.clear_mission_id()
    yield
    identity.clear_mission_id()


def _drive():
    rec = _Recorder()
    robot = RosDriveRobot(object(), "http://bridge")
    # the real client's own hooks, a recording transport underneath
    robot._http = httpx.Client(base_url="http://bridge", event_hooks=robot._http.event_hooks,
                               transport=httpx.MockTransport(rec.handler))
    return robot, rec


def test_the_drive_sends_the_current_mission_on_each_cmd_vel():
    robot, rec = _drive()
    identity.set_mission_id("20261212T0900-red backpack")
    robot._send(0.1, 0.0)
    identity.set_mission_id("second")                  # read at send time, not at build
    robot._send(0.0, 0.0)
    assert [r.headers.get("x-mission-id") for r in rec.requests] == [
        "20261212T0900-red_backpack", "second"]


def test_the_drive_sends_none_outside_a_mission():
    robot, rec = _drive()
    robot._send(0.1, 0.0)
    assert "x-mission-id" not in rec.requests[0].headers


def test_the_drives_secret_still_goes_with_it():
    rec = _Recorder()
    robot = RosDriveRobot(object(), "http://bridge", secret="s3cret")
    robot._http = httpx.Client(base_url="http://bridge", headers=dict(robot._http.headers),
                               event_hooks=robot._http.event_hooks,
                               transport=httpx.MockTransport(rec.handler))
    identity.set_mission_id("m1")
    robot._send(0.0, 0.0)
    assert rec.requests[0].headers["x-app-secret"] == "s3cret"
    assert rec.requests[0].headers["x-mission-id"] == "m1"


def _world():
    rec = _Recorder()
    client = httpx.Client(base_url="http://bridge", transport=httpx.MockTransport(rec.handler))
    return RosWorld("http://bridge", client=client), rec


def test_the_world_sends_the_current_mission_on_reads_and_writes():
    world, rec = _world()
    identity.set_mission_id("m7")
    world.get_pose()
    world.cancel_goal()
    world.set_goal(1.0, 1.0)
    assert rec.requests, "no call reached the bridge"
    assert {r.headers.get("x-mission-id") for r in rec.requests} == {"m7"}
    assert {r.method for r in rec.requests} >= {"GET", "DELETE"}


def test_the_world_sends_none_outside_a_mission():
    world, rec = _world()
    world.get_pose()
    assert rec.requests
    assert all("x-mission-id" not in r.headers for r in rec.requests)


def test_a_world_built_without_a_client_gets_the_hook_too():
    world = RosWorld("http://bridge")
    assert world._http.event_hooks["request"]


def test_a_flood_of_ids_does_not_reset_a_live_streams_window():
    now = [0.0]
    rlog = trace.RequestLog(30.0, lambda: now[0])
    assert rlog.due("live", "POST", "/cmd_vel")
    for i in range(2000):
        now[0] += 0.001
        rlog.due(f"junk{i}", "GET", "/odom")
        assert not rlog.due("live", "POST", "/cmd_vel")     # the stream keeps its window
    assert len(rlog._last) <= trace.RequestLog.MAX_KEYS


def test_an_id_of_a_single_dash_is_still_an_id():
    rlog = trace.RequestLog()
    assert rlog.due("-", "GET", "/x")           # not "no mission": that is None
    assert not rlog.due(None, "GET", "/x")


def test_the_drives_background_threads_carry_the_process_mission():
    # `stop()`'s zeroing thread and the probe thread have no request context:
    # they fall back to the mission the robot adopted at /autonomy/resume.
    robot, rec = _drive()
    identity.set_mission_id("m9")
    t = threading.Thread(target=robot._send, args=(0.0, 0.0))
    t.start()
    t.join()
    assert rec.requests[0].headers["x-mission-id"] == "m9"


def test_a_failing_log_call_never_stops_the_request():
    class H(http.server.BaseHTTPRequestHandler):
        @trace.traced(lambda text: 1 / 0, lambda headers: True)
        def do_GET(self):  # noqa: N802
            self.send_response(200)
            self.send_header("content-length", "2")
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        c = http.client.HTTPConnection("127.0.0.1", srv.server_port, timeout=5)
        c.request("GET", "/x", headers={"x-mission-id": "m1"})
        assert c.getresponse().read() == b"ok"
    finally:
        srv.shutdown()
        srv.server_close()
