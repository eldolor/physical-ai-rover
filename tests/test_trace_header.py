# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
Y18 (PLAN-body-agnostic.md, section 3.309): one mission ID end to end, and
logging always on. Findings O1 and O2 of the 2026-12-01 architecture audit.

* The brain names a mission at its start and sends that name as
  `x-mission-id` on every call: the robot server, the local VLM, the cloud.
* Every server logs it on every line (`mission=<id>` before the message of
  3.45's text line, or the `mission_id` field under `LOG_FORMAT=json`).
* The robot server's own int mission counter (3.171) is joined to it.
* A stderr handler at INFO is always installed (3.45 made it opt-in).
* No server module prints.

The headline test runs a real mission: an in-process brain driving a real
`uvicorn robot.server:app` subprocess over HTTP, and checks every robot
server line logged while the mission was open, and every request it
received from the brain, against the brain's ID. The cloud half of
criterion a is measured live by `evaluations/mission-trace-3309/live.py`;
criterion b's own test is `service/vision_analyze/tests/test_mission_trace.py`.
"""

import ast
import io
import json
import logging
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from robot import identity
from robot.identity import (
    MISSION_HEADER, MissionFilter, clean_mission_id, configure_logging, current_mission_id,
    mission_headers, set_mission_id,
)
from tests.conftest import free_port

ROOT = Path(__file__).resolve().parent.parent
ID_RE = r"\d{8}T\d{6}\.\d{6}Z-red_backpack"


@pytest.fixture(autouse=True)
def _no_mission_left_behind():
    """The process's mission is a module global: no test leaks one."""
    identity.clear_mission_id()
    yield
    identity.clear_mission_id()


@pytest.fixture(autouse=True)
def loggers_enabled():
    """Several sweep modules (`tests/dock_sweep.py`, `resume_sweep.py` and
    others) call `logging.disable(logging.WARNING)` and never undo it, so a
    later test in the same worker sees no WARNING-or-lower line at all; and
    an in-process uvicorn's `dictConfig` can leave loggers `disabled`. Both
    lifted for the test, put back after."""
    level = logging.root.manager.disable
    logging.disable(logging.NOTSET)
    found = [lg for lg in logging.Logger.manager.loggerDict.values()
             if isinstance(lg, logging.Logger)]
    before = [(lg, lg.disabled) for lg in found]
    for lg in found:
        lg.disabled = False
    yield
    for lg, was in before:
        lg.disabled = was
    logging.disable(level)


@pytest.fixture
def root_logging():
    """Puts the root logger back as found after a test that configures it."""
    root = logging.getLogger()
    before, level = list(root.handlers), root.level
    uv = {n: (list(logging.getLogger(n).handlers), logging.getLogger(n).propagate)
          for n in identity.UVICORN_LOGGERS}
    yield root
    root.handlers[:] = before
    root.setLevel(level)
    for n, (handlers, propagate) in uv.items():
        logging.getLogger(n).handlers[:] = handlers
        logging.getLogger(n).propagate = propagate


# ---------- the ID itself ----------

def test_an_id_is_cleaned_the_same_way_on_both_sides():
    """The vision service keeps a hand mirror of this rule
    (`service/vision_analyze/tests/test_mission_trace.py` pins the same
    cases): letters, digits and `-._:`, capped -- no brace, so a reader that
    takes an `explore {...}` line's JSON from its first `{` still finds it."""
    cases = {"20261202T221500.1Z-red backpack": "20261202T221500.1Z-red_backpack",
             "café": "caf", "  ": None, None: None, "a\nb": "a_b",
             "box {lid}": "box__lid", 'a="b"': "a__b", "ok-1.2:3": "ok-1.2:3"}
    for raw, want in cases.items():
        assert clean_mission_id(raw) == want, raw
    assert len(clean_mission_id("x" * 1000)) == identity.MISSION_ID_MAX
    # The mirror's constants agree with the original (read, not imported:
    # the service's directory is its own build context).
    src = (ROOT / "service/vision_analyze/app.py").read_text()
    assert f'MISSION_HEADER = "{MISSION_HEADER}"' in src
    assert f"MISSION_ID_MAX = {identity.MISSION_ID_MAX}" in src


def test_headers_follow_the_process_mission():
    assert mission_headers() == {}
    set_mission_id("20261202T221500.000001Z-red backpack")
    assert mission_headers() == {MISSION_HEADER: "20261202T221500.000001Z-red_backpack"}
    identity.clear_mission_id(only="someone else's")
    assert current_mission_id() == "20261202T221500.000001Z-red_backpack"
    identity.clear_mission_id(only="20261202T221500.000001Z-red backpack")
    assert mission_headers() == {}


# ---------- every brain client sends it ----------

def _recording_transport(seen: list, reply: dict):
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.path, request.headers.get(MISSION_HEADER)))
        return httpx.Response(200, json=reply)
    return httpx.MockTransport(handler)


def test_the_cloud_client_sends_it():
    from brain import navigate
    seen = []
    client = httpx.Client(transport=_recording_transport(seen, {"room": "kitchen"}))
    set_mission_id("M-1")
    navigate.room_name({"image_base64": "aGk="}, "http://cloud.invalid", client=client)
    assert seen == [("/room", "M-1")]


def test_the_local_vlm_client_sends_it():
    import base64
    from PIL import Image
    from brain.local_vlm import LocalVLMClient
    seen = []
    vlm = LocalVLMClient("http://vlm.invalid", "red backpack", client=httpx.Client(
        transport=_recording_transport(seen, {"status": "answered"})))
    buf = io.BytesIO()
    Image.new("RGB", (8, 8)).save(buf, format="JPEG")
    set_mission_id("M-2")
    vlm.ask({"image_base64": base64.b64encode(buf.getvalue()).decode()})
    assert seen == [("/identity", "M-2")]


def test_the_robot_and_world_clients_send_it():
    from control.remote_robot import RemoteRobot
    from control.remote_world import RemoteWorld
    seen = []
    t = _recording_transport(seen, {"result": {}, "x_cm": 0})
    robot = RemoteRobot("http://robot.invalid", client=httpx.Client(transport=t))
    world = RemoteWorld("http://robot.invalid", client=httpx.Client(transport=t))
    robot.stop()                      # before a mission: no header
    set_mission_id("M-3")
    robot.stop()
    try:
        world.get_pose()
    except Exception:  # noqa: BLE001 -- only the request is under test
        pass
    assert [h for _, h in seen] == [None, "M-3", "M-3"]


def test_every_outbound_brain_client_merges_the_header():
    """A source check, so a new client of the brain cannot forget it: every
    module of the brain that builds `x-app-secret` headers for a call made
    during a mission also merges `mission_headers()`. Named exceptions are
    calls no mission makes."""
    not_mission_calls = {
        "control/health.py",          # a CLI, run by a person
        "control/reconfirm.py",       # a free /health probe of the cloud
        "control/admin_server.py",    # the walks service (Lambda), not the brain
        "robot/ros_drive.py",         # the robot server to the ROS bridge (inside the wall)
        "world/ros_world.py",         # likewise
    }
    missing = []
    for d in ("brain", "control", "robot", "world"):
        for p in sorted((ROOT / d).glob("*.py")):
            rel = p.relative_to(ROOT).as_posix()
            src = p.read_text()
            if '"x-app-secret"' in src and "mission_headers()" not in src \
                    and rel not in not_mission_calls:
                missing.append(rel)
    assert not missing, f"outbound clients without x-mission-id: {missing}"
    # The brain server's own outbound call that IS a mission's (model check).
    assert "mission_headers()" in (ROOT / "control/brain_server.py").read_text()


# ---------- logging always on (O2) ----------

def test_a_handler_is_always_installed_at_info(monkeypatch, root_logging):
    monkeypatch.delenv("PICAR_LOG_LEVEL", raising=False)
    monkeypatch.delenv("LOG_FORMAT", raising=False)
    before = len(root_logging.handlers)
    assert configure_logging() == logging.INFO
    assert configure_logging() == logging.INFO          # idempotent
    ours = [h for h in root_logging.handlers if getattr(h, identity._HANDLER_MARK, False)]
    assert len(ours) == 1 and len(root_logging.handlers) <= before + 1
    assert root_logging.level == logging.INFO
    monkeypatch.setenv("PICAR_LOG_LEVEL", "warning")
    assert configure_logging() == logging.WARNING
    monkeypatch.setenv("PICAR_LOG_LEVEL", "LOUD")
    assert configure_logging() == logging.INFO          # a typo warns; never stops a server


def _format_one(handler, msg="hello"):
    record = logging.LogRecord("server", logging.INFO, __file__, 1, msg, None, None)
    for f in handler.filters:
        f.filter(record)
    return handler.format(record)


def test_the_text_line_keeps_its_message_tail_and_carries_the_id(monkeypatch, root_logging):
    monkeypatch.delenv("LOG_FORMAT", raising=False)
    configure_logging()
    h = next(h for h in root_logging.handlers if getattr(h, identity._HANDLER_MARK, False))
    assert re.fullmatch(r"\d+\.\d{3} INFO server mission=- hello", _format_one(h))
    set_mission_id("M-4")
    line = _format_one(h, "explore {\"a\": 1}")
    assert " mission=M-4 explore {" in line
    # The eleven readers that take a message's tail still parse it.
    assert json.loads(line[line.index("explore {") + 8:]) == {"a": 1}
    # The four that anchor on `<LEVEL> <logger> <message>`, as Y18 left them.
    import importlib.util
    for name in ("walls", "stretches"):
        spec = importlib.util.spec_from_file_location(
            f"y18_{name}", ROOT / "evaluations/nav2-cancel-3260" / f"{name}.py")
        src = spec.loader.get_source(spec.name)
        pattern = re.search(r'EVENT = re.compile\(r"(.*)"\)', src).group(1)
        line_e = line.replace(" server ", " explore ", 1)
        assert re.match(pattern, line_e).group(2) == '{"a": 1}', name
    for p in ("evaluations/slam-345/judge.py", "evaluations/slam-345/tour_goals.py"):
        assert r"WARNING server (?:mission=\S+ )?refused" in (ROOT / p).read_text(), p


def test_log_format_json(monkeypatch, root_logging):
    monkeypatch.setenv("LOG_FORMAT", "json")
    configure_logging()
    h = next(h for h in root_logging.handlers if getattr(h, identity._HANDLER_MARK, False))
    set_mission_id("M-5")
    got = json.loads(_format_one(h))
    assert got["mission_id"] == "M-5" and got["msg"] == "hello" and got["level"] == "INFO"
    assert got["logger"] == "server" and isinstance(got["t"], float)


def test_the_handler_writes_to_the_stderr_of_now(monkeypatch, root_logging, loggers_enabled):
    """A handler bound to the stderr it was built with writes into a closed
    stream once a test's capture or a harness's redirect replaced it."""
    monkeypatch.delenv("LOG_FORMAT", raising=False)
    configure_logging()
    swapped = io.StringIO()
    monkeypatch.setattr(sys, "stderr", swapped)
    logging.getLogger("server").warning("after the swap")
    assert "after the swap" in swapped.getvalue()


def test_uvicorns_lines_go_through_the_handler_unless_disabled(root_logging):
    up, access = logging.getLogger("uvicorn"), logging.getLogger("uvicorn.access")
    up.handlers[:] = [logging.StreamHandler(io.StringIO())]
    up.propagate = False
    access.handlers[:] = []          # `--no-access-log`
    access.propagate = False
    configure_logging()
    assert up.handlers == [] and up.propagate is True
    assert access.propagate is False  # stays off


def test_the_filter_stamps_records_outside_any_request():
    set_mission_id("M-6")
    record = logging.LogRecord("wheels", logging.INFO, __file__, 1, "tick", None, None)
    MissionFilter().filter(record)
    assert record.mission_id == "M-6"


# ---------- no server module prints ----------

# The launcher line `robot/locked_serve.py` prints BEFORE the app (and its
# logging) exists, parsed with `startswith` by 3.155's tools
# (evaluations/jetson-fmea-3135/stack.py); the rest are command-line tools
# whose stdout is their report.
PRINT_ALLOWED = {
    "robot/locked_serve.py", "brain/text_encoder.py", "sim/fake_lidar.py",
    "control/target_probe.py", "control/drills.py", "control/label_assist.py",
    "control/stairs_eval.py", "control/health.py", "control/perception_eval.py",
    "control/identity_eval.py", "control/intervention_report.py",
    "control/mission_replay.py",
}


def test_no_server_module_prints():
    found = []
    paths = [p for d in ("robot", "control", "brain", "world", "sim") for p in (ROOT / d).glob("*.py")]
    paths += list((ROOT / "service/local_vlm").glob("*.py"))
    paths += [ROOT / "service/vision_analyze" / n for n in ("app.py", "vision_core.py", "rooms.py", "vision_text.py")]
    for p in paths:
        rel = p.relative_to(ROOT).as_posix()
        for node in ast.walk(ast.parse(p.read_text())):
            if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "print" \
                    and rel not in PRINT_ALLOWED:
                found.append(f"{rel}:{node.lineno}")
    assert not found, f"print( in server code (log instead): {found}"


# ---------- the robot server joins its counter to it ----------

def test_the_robot_server_joins_its_mission_counter_to_the_brains_id(monkeypatch, caplog):
    from robot.server import create_app
    app = create_app()
    with TestClient(app) as client, caplog.at_level(logging.INFO, logger="server"):
        h = {"x-driver": "brain", MISSION_HEADER: "M-7"}
        opened = client.post("/autonomy/resume", headers=h).json()["mission_id"]
        assert isinstance(opened, int)
        assert f"robot mission {opened} opened by brain is brain mission M-7" in caplog.text
        # A late close for another mission never clears this one's.
        client.post("/autonomy/mission-closed", headers={"x-driver": "brain"},
                    json={"mission_id": opened + 99})
        assert current_mission_id() == "M-7"
        client.post("/autonomy/mission-closed", headers=h, json={"mission_id": opened})
        assert f"robot mission {opened} closed by brain (brain mission M-7)" in caplog.text
        assert current_mission_id() is None
        # A request that merely carries a header -- the brain's calls after
        # its mission ended, an unauthenticated /health -- never sets what
        # the server stamps on its background lines (review).
        client.get("/health", headers={MISSION_HEADER: "bogus"})
        client.post("/action", headers=h, json={"action": "STOP"})
        assert current_mission_id() is None
        # A Start with no header joins nothing, and stamps nothing, even
        # after a mission whose ID was heard.
        nxt = client.post("/autonomy/resume", headers={"x-driver": "brain"}).json()["mission_id"]
        assert f"robot mission {nxt} opened by brain is brain mission (none sent)" in caplog.text
        assert current_mission_id() is None


def test_a_refused_start_puts_the_last_missions_id_back(tmp_path):
    """The start names its mission first (so the robot's resume carries it);
    refused, the process's ID is the last mission's again -- its late
    confirmation may still be asking the cloud."""
    from control.brain_server import create_app
    from tests.conftest import RecordingRobot, fresh_mock_robot
    config = tmp_path / "robot.yaml"
    config.write_text('brain:\n  vision_url: ""\n')
    app = create_app(config_path=str(config),
                     robot_factory=lambda: RecordingRobot(fresh_mock_robot()))
    set_mission_id("20261202T000000.000001Z-old")
    with TestClient(app) as client:
        r = client.post("/mission/start", json={"target_object": "red backpack", "policy": "vision"})
        assert r.status_code == 400
    assert current_mission_id() == "20261202T000000.000001Z-old"


# ---------- criterion a, both servers, one real mission ----------

def _robot_server(log_path: Path, port: int) -> subprocess.Popen:
    env = {k: v for k, v in os.environ.items()
           if k not in ("APP_SHARED_SECRET", "PICAR_LOG_LEVEL", "LOG_FORMAT")}
    return subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "robot.server:app", "--host", "127.0.0.1",
         "--port", str(port), "--log-level", "info"],
        cwd=ROOT, env=env, stdout=open(log_path, "w"), stderr=subprocess.STDOUT)


def test_one_sim_mission_carries_one_id_on_every_robot_line_and_request(tmp_path, loggers_enabled):
    """Criterion a's two servers, in the suite: a frontier mission (no
    cloud), an in-process brain over HTTP to a real robot server whose
    logging is left at its new default (INFO, uvicorn's access lines
    included). Every robot server line from the mission's open to its close
    carries the brain's ID, and so does every brain line the mission
    logged."""
    from control.brain_server import create_app
    from control.remote_robot import RemoteRobot

    port = free_port()
    log_path = tmp_path / "robot.log"
    proc = _robot_server(log_path, port)
    url = f"http://127.0.0.1:{port}"
    brain_lines = io.StringIO()
    handler = logging.StreamHandler(brain_lines)
    handler.addFilter(MissionFilter())
    handler.setFormatter(logging.Formatter(identity.TEXT_FORMAT))
    root = logging.getLogger()
    level = root.level
    try:
        deadline = time.monotonic() + 30
        while True:
            try:
                if httpx.get(f"{url}/health", timeout=0.5).status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            assert proc.poll() is None and time.monotonic() < deadline, log_path.read_text()
            time.sleep(0.1)
        config = tmp_path / "robot.yaml"
        config.write_text("brain:\n  tick_interval_s: 0.0\n")
        app = create_app(config_path=str(config), robot_factory=lambda: RemoteRobot(url))
        root.addHandler(handler)
        root.setLevel(logging.INFO)
        with TestClient(app) as client:
            assert client.post("/mission/start", json={
                "target_object": "red backpack", "max_steps": 25}).status_code == 200
            deadline = time.monotonic() + 120
            while client.get("/mission/status").json()["running"]:
                assert time.monotonic() < deadline
                time.sleep(0.05)
        time.sleep(0.5)               # the close's line reaches the file
    finally:
        root.removeHandler(handler)
        root.setLevel(level)
        proc.terminate()
        proc.wait(timeout=10)

    text = log_path.read_text().splitlines()
    opened = [i for i, x in enumerate(text) if " is brain mission " in x]
    assert len(opened) == 1, text[-40:]
    mid = re.search(r"is brain mission (\S+)", text[opened[0]]).group(1)
    assert re.fullmatch(ID_RE, mid), mid
    closed = [i for i, x in enumerate(text) if f"(brain mission {mid})" in x]
    assert len(closed) == 1, text[-40:]
    window = text[opened[0]:closed[0] + 1]
    lines = [x for x in window if re.match(r"\d+\.\d{3} [A-Z]+ ", x)]
    access = [x for x in lines if " uvicorn.access " in x]
    assert len(lines) >= 20 and len(access) >= 10, window[:20]
    stray = [x for x in lines if f" mission={mid} " not in x]
    assert not stray, stray[:5]
    # Every line in the window parses as a log line (nothing printed bare).
    assert len(lines) == len([x for x in window if x.strip()]), window[:20]
    # And the brain's lines for this mission carry the same ID.
    ours = [x for x in brain_lines.getvalue().splitlines() if re.match(r"\d+\.\d{3} ", x)]
    started = [i for i, x in enumerate(ours) if f"starting as {mid}" in x]
    assert started, ours[:10]
    after = ours[started[0]:]
    assert len(after) >= 2 and all(f" mission={mid} " in x for x in after), after[:5]
