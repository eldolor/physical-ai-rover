# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.267 open work 7: the other `x-app-secret` gates and the clients.

* Bar a: the body, sensor and local VLM gates admit a non-ASCII secret in
  both forms (a browser's latin-1 bytes, a client's UTF-8) and refuse a
  different one, through an app with raw header bytes.
* Bar b: a secret with a lone surrogate (a stray non-UTF-8 byte the OS
  decodes as `\\udcXX`) is refused at start, and a gate that sees one anyway
  answers 401, never 500.
* Bar d: `RemoteRobot`, `RemoteWorld`, `SimBodyClient` and the tunnel proxy
  carry a non-ASCII secret end to end.
* Bar e: a blank (whitespace-only) secret admits no one.

The vision service's copy is tested in `service/vision_analyze/tests/`, the
bridge's in `tests/test_bridge_auth.py`.
"""

import inspect

import httpx
import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from tests.test_auth_gate import asgi_status

NON_ASCII = "pässwort-für-das-tor"
OTHER = "pässwort-für-das-tör"
SURROGATE = "geheim\udcff-geheim"     # what POSIX makes of a stray 0xff byte


def _gate(which):
    if which == "body":
        from sim.body_server import require_secret
    elif which == "sensor":
        from sim.sensor_server import require_secret
    elif which == "local_vlm":
        from service.local_vlm.server import require_secret
    elif which == "robot":
        from robot.server import require_secret    # open work 8
    else:
        from control.brain_server import require_secret
    return require_secret


def _gated_app(which):
    app = FastAPI()
    app.get("/gated", dependencies=[Depends(_gate(which))])(lambda: {"ok": True})
    return app


GATES = ["body", "sensor", "local_vlm", "brain", "robot"]   # robot: open work 8


# ---------- bar a: both forms ----------

@pytest.mark.parametrize("which", GATES)
def test_ow7_a_non_ascii_secret_in_both_forms(which, monkeypatch):
    monkeypatch.setenv("APP_SHARED_SECRET", NON_ASCII)
    app = _gated_app(which)
    assert asgi_status(app, "/gated", NON_ASCII.encode("utf-8")) == 200      # a client
    assert asgi_status(app, "/gated", NON_ASCII.encode("latin-1")) == 200    # a browser
    assert asgi_status(app, "/gated", OTHER.encode("utf-8")) == 401
    assert asgi_status(app, "/gated", OTHER.encode("latin-1")) == 401
    assert asgi_status(app, "/gated", b"") == 401


@pytest.mark.parametrize("which", GATES)
def test_ow7_ascii_unchanged(which, monkeypatch):
    monkeypatch.setenv("APP_SHARED_SECRET", "abcdefghijklmnop")
    app = _gated_app(which)
    assert asgi_status(app, "/gated", b"abcdefghijklmnop") == 200
    assert asgi_status(app, "/gated", b"abcdefghijklmnoq") == 401
    monkeypatch.delenv("APP_SHARED_SECRET")
    assert asgi_status(app, "/gated", b"") == 200                            # unset: inert
    monkeypatch.setenv("APP_SHARED_SECRET", "")
    assert asgi_status(app, "/gated", b"") == 200                            # "": inert


def test_ow7_the_shared_matcher_is_the_robots():
    """`robot/secret_gate.secret_matches` is the robot server's, the brain's
    and the walks service's `_secret_matches`, under another name."""
    import control.brain_server as brain
    import robot.server as robot
    from robot import secret_gate
    shared = inspect.getsource(secret_gate.secret_matches).replace(
        "def secret_matches(", "def _secret_matches(")
    assert shared == inspect.getsource(robot._secret_matches)
    assert shared == inspect.getsource(brain._secret_matches)


def test_ow7_no_bare_compare_left_in_the_gates():
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    for rel in ("sim/body_server.py", "sim/sensor_server.py", "service/local_vlm/server.py"):
        text = (root / rel).read_text()
        assert "compare_digest(x_app_secret.encode()" not in text, rel
        assert "gate_admits(" in text, rel


# ---------- bar b: a lone surrogate ----------

@pytest.mark.parametrize("which", GATES)
def test_ow7_a_surrogate_secret_is_a_401_not_a_500(which, monkeypatch):
    """The variable changed after start: the gate refuses, it does not crash."""
    app = _gated_app(which)
    monkeypatch.setenv("APP_SHARED_SECRET", SURROGATE)
    assert asgi_status(app, "/gated", b"geheim\xff-geheim") == 401
    assert asgi_status(app, "/gated", "geheim\udcff-geheim".encode("utf-8", "surrogateescape")) == 401


def test_ow7_a_surrogate_secret_refuses_the_body_at_start(monkeypatch):
    import sim.body_server as body
    monkeypatch.setenv("APP_SHARED_SECRET", SURROGATE)
    monkeypatch.setattr(body, "build_fake_body",
                        lambda *a, **k: pytest.fail("built a body before refusing"))
    with pytest.raises(RuntimeError, match="APP_SHARED_SECRET is not valid UTF-8"):
        body.create_app()


def test_ow7_a_surrogate_secret_refuses_the_sensors_at_start(monkeypatch):
    import sim.sensor_server as sensors
    monkeypatch.setenv("APP_SHARED_SECRET", SURROGATE)
    monkeypatch.setattr(sensors, "StateReader",
                        lambda *a, **k: pytest.fail("opened the state before refusing"))
    with pytest.raises(RuntimeError, match="APP_SHARED_SECRET is not valid UTF-8"):
        sensors.create_app()


def test_ow7_a_surrogate_secret_refuses_the_local_vlm_at_start(monkeypatch):
    from service.local_vlm.server import create_app
    monkeypatch.setenv("APP_SHARED_SECRET", SURROGATE)
    with pytest.raises(RuntimeError, match="APP_SHARED_SECRET is not valid UTF-8"):
        create_app(lambda: pytest.fail("started a driver before refusing"))


def test_ow7_a_surrogate_secret_refuses_the_brain_at_start(monkeypatch):
    import control.brain_server as brain
    monkeypatch.setenv("APP_SHARED_SECRET", SURROGATE)
    monkeypatch.setattr(brain, "log_identity",
                        lambda *a, **k: pytest.fail("got past the start checks"))
    with pytest.raises(RuntimeError, match="APP_SHARED_SECRET is not valid UTF-8"):
        brain.create_app()


def test_ow7_a_usable_secret_passes_the_start_check():
    from robot.secret_gate import refuse_unusable_secret
    for ok in ({}, {"APP_SHARED_SECRET": ""}, {"APP_SHARED_SECRET": NON_ASCII},
               {"APP_SHARED_SECRET": "   "}):
        refuse_unusable_secret(ok)


# ---------- bar e: a blank secret admits no one ----------

@pytest.mark.parametrize("which", GATES)
def test_ow7_a_blank_secret_admits_no_one(which, monkeypatch):
    monkeypatch.setenv("APP_SHARED_SECRET", "   ")
    app = _gated_app(which)
    assert asgi_status(app, "/gated", b"   ") == 401
    assert asgi_status(app, "/gated", b"") == 401


# ---------- bar d: the clients ----------

def test_ow7_remote_robot_and_world_carry_a_non_ascii_secret(monkeypatch):
    """Against the real robot app: its gate admits the UTF-8 form (open work
    6); httpx refused the str header before."""
    from control.remote_robot import RemoteRobot
    from control.remote_world import RemoteWorld
    from robot.server import create_app
    from tests.conftest import ASGI_BASE_URL, asgi_client

    monkeypatch.setenv("APP_SHARED_SECRET", NON_ASCII)
    client = asgi_client(create_app())
    try:
        robot = RemoteRobot(ASGI_BASE_URL, secret=NON_ASCII, client=client)
        world = RemoteWorld(ASGI_BASE_URL, secret=NON_ASCII, client=client)
        assert robot.get_distance() is not None
        assert world.get_pose() is not None
        # And a wrong one is still refused (the robot's own client errors).
        wrong = RemoteRobot(ASGI_BASE_URL, secret=OTHER, client=client)
        with pytest.raises(Exception):
            wrong.get_distance()
    finally:
        client.close()


def test_ow7_the_body_client_carries_a_non_ascii_secret(monkeypatch):
    """The robot server's client of the body and sensor programs: the gates'
    real rule answers each request, from the bytes on the wire."""
    from robot.secret_gate import gate_admits
    from sim import body_client
    seen = []

    def handler(request):
        raw = request.headers.raw
        sent = dict(raw).get(b"x-app-secret", b"").decode("latin-1")
        seen.append(sent)
        if not gate_admits(sent, NON_ASCII):
            return httpx.Response(401)
        return httpx.Response(200, json={"board_path": "/dev/null", "sim_map": None})

    real = httpx.Client
    monkeypatch.setattr(body_client.httpx, "Client",
                        lambda *a, **k: real(*a, transport=httpx.MockTransport(handler), **k))
    body_client.SimBodyClient("http://body", "http://sensors", secret=NON_ASCII, poll=False,
                              start_timeout_s=1.0)
    assert len(seen) == 2 and set(seen) == {NON_ASCII.encode("utf-8").decode("latin-1")}


def test_ow7_the_tunnel_forwards_the_secrets_bytes_untouched(monkeypatch):
    """A browser's latin-1 form and a client's UTF-8 both reach a gated
    upstream as sent, and both are admitted; a str dict made httpx refuse
    either."""
    from service.tunnel import proxy

    monkeypatch.setenv("APP_SHARED_SECRET", NON_ASCII)
    upstream = _gated_app("brain")
    monkeypatch.setattr(proxy, "client", httpx.AsyncClient(
        transport=httpx.ASGITransport(app=upstream), base_url="http://up"))
    monkeypatch.setattr(proxy, "ROBOT", "http://up")
    for sent, want in ((NON_ASCII.encode("utf-8"), 200), (NON_ASCII.encode("latin-1"), 200),
                       (OTHER.encode("utf-8"), 401)):
        assert asgi_status(proxy.app, "/gated", sent) == want, sent


def test_ow7_every_copy_is_pinned():
    """Review (both reviewers): the walks service's and the vision service's
    matchers, and the brain's `_encodable`, are this module's (the bridge's is
    pinned in tests/test_bridge_auth.py)."""
    import ast
    from pathlib import Path
    import control.admin_server as admin
    import control.brain_server as brain
    from robot import secret_gate

    def body(src: str) -> str:
        fn = ast.parse(src).body[0]
        fn.name = "_"
        if fn.body and isinstance(fn.body[0], ast.Expr):
            fn.body = fn.body[1:]                # the docstring may differ
        return ast.dump(fn)

    want = body(inspect.getsource(secret_gate.secret_matches))
    assert body(inspect.getsource(admin._secret_matches)) == want
    vision = Path(__file__).resolve().parent.parent / "service/vision_analyze/app.py"
    tree = ast.parse(vision.read_text())
    fns = {n.name: ast.get_source_segment(vision.read_text(), n) for n in tree.body
           if isinstance(n, ast.FunctionDef)}
    assert body(fns["_secret_matches"]) == want
    assert body(fns["_encodable"]) == body(inspect.getsource(secret_gate.encodable))
    assert body(inspect.getsource(brain._encodable)) == body(inspect.getsource(secret_gate.encodable))
    import robot.server as robot_server           # open work 8
    assert body(inspect.getsource(robot_server._secret_matches)) == want


def test_ow7_a_blank_secret_is_said_at_start(monkeypatch, caplog):
    import logging
    from robot.secret_gate import refuse_unusable_secret
    with caplog.at_level(logging.WARNING):
        refuse_unusable_secret({"APP_SHARED_SECRET": "   "})
    assert "blank" in caplog.text


def test_ow7_no_runtime_client_sends_the_secret_as_a_str():
    """Review: every in-repo runtime client sends the secret's UTF-8 bytes
    (httpx refuses a non-ASCII str header). `control/admin_server.py` (the
    walks Lambda) is left for its own deploy: recorded in 3.267."""
    import re
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    bad = []
    for pkg in ("robot", "world", "brain", "control", "sim", "service/tunnel"):
        for f in (root / pkg).rglob("*.py"):
            rel = f.relative_to(root).as_posix()
            if rel == "control/admin_server.py":
                continue
            for n, line in enumerate(f.read_text().splitlines(), 1):
                if re.search(r'"x-app-secret"\]?\s*[:=]\s*[\w.\[\]"]+', line) \
                        and "encode(" not in line and "Header(" not in line:
                    bad.append(f"{rel}:{n}: {line.strip()}")
    assert not bad, bad


# ---------- open work 8: the robot server's gate ----------

def test_ow8_a_surrogate_secret_refuses_the_robot_at_start(monkeypatch):
    """Before any backend (serial port, lidar) is built, in any mode."""
    import robot.server as server
    monkeypatch.setenv("APP_SHARED_SECRET", SURROGATE)
    monkeypatch.setattr(server, "get_robot",
                        lambda *a, **k: pytest.fail("built a backend before refusing"))
    with pytest.raises(RuntimeError, match="APP_SHARED_SECRET is not valid UTF-8"):
        server.create_app()


def _shutdown_app(monkeypatch, secret):
    """The robot app as a car that can power off (harmless: `true`). With a
    secret set the gate's branch does not depend on it; it keeps the route as
    the Rover's would be (3.170)."""
    import robot.server as server
    monkeypatch.setenv("APP_SHARED_SECRET", "ok-at-start")
    monkeypatch.setenv("BATTERY_POWEROFF_CMD", "true")
    monkeypatch.setenv("BATTERY_SHUTDOWN_CMDS", "[]")
    monkeypatch.setattr(server, "POWEROFF_NOTICE_S", 0.0)
    app = server.create_app()
    monkeypatch.setenv("APP_SHARED_SECRET", secret)   # changed after start
    return app


@pytest.mark.parametrize("secret,sent", [("   ", "   "), (SURROGATE, "geheim\xff-geheim")])
def test_ow8_the_shutdown_gate_admits_no_one_on_a_blank_or_unusable_secret(monkeypatch, secret, sent):
    app = _shutdown_app(monkeypatch, secret)
    with TestClient(app) as client:
        r = client.post("/power/shutdown",
                        headers=[("x-driver", "twin-dpad"), ("x-app-secret", sent.encode("latin-1"))])
    assert r.status_code == 401, r.text


def test_ow8_the_robot_gate_is_the_shared_rule(monkeypatch):
    """Both reviewers: `robot/server.py`'s `_gate_closed` re-expresses
    `gate_admits`' closed rule, so the robot's whole gate is pinned to
    `gate_admits` by behaviour over the odd secrets and headers."""
    from fastapi import HTTPException
    from robot import secret_gate
    import robot.server as server
    secrets = ["", " ", "   ", "\t\n", SURROGATE, " \udcff", NON_ASCII, OTHER, " s ", "s" * 20]
    headers = ["", " ", "   ", NON_ASCII, NON_ASCII.encode("utf-8").decode("latin-1"),
               OTHER, " s ", "s", "s" * 20, "geheim\xff-geheim"]
    for expected in secrets:
        for header in headers:
            want = secret_gate.gate_admits(header, expected)
            monkeypatch.setenv("APP_SHARED_SECRET", expected)
            try:
                server.require_secret(header)
                got = True
            except HTTPException:
                got = False
            assert got == want, (expected, header)
