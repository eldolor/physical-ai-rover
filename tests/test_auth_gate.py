# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""Y19 (3.267): the access gates, pinned.

One test group per finding in `docs-review/architecture-audit-2026-12-01.md`
section 4f, each shown red against the fork point before its fix landed
(the section file has the runs):

* S1: both servers' `require_secret` compare through `hmac.compare_digest`.
* S2: `mode: hardware` refuses to start without `APP_SHARED_SECRET`
  unless `PICAR_INSECURE=1`.
* S3: the brain's CORS origins come from config (`server.allowed_origins`,
  the list the robot server already reads).
* S4: `bedrock:InvokeModel` is scoped to inference-profile and
  foundation-model ARNs, in every region.
* S5: `service/tunnel/run.sh` refuses a secrets file readable by others.
"""

import hmac
import re
import subprocess

import pytest
import yaml
from fastapi import HTTPException
from fastapi.testclient import TestClient

from tests.conftest import REPO_ROOT

SECRET = "s3cret-for-the-gate-test"


# ---------- S1: a constant-time compare on both gates ----------

def _gates():
    import control.brain_server as brain
    import robot.server as robot
    return [("robot", robot.require_secret), ("brain", brain.require_secret)]


@pytest.fixture
def compare_spy(monkeypatch):
    calls = []
    real = hmac.compare_digest

    def spy(a, b):
        calls.append((a, b))
        return real(a, b)

    monkeypatch.setattr(hmac, "compare_digest", spy)
    return calls


@pytest.mark.parametrize("which", ["robot", "brain"])
def test_s1_a_wrong_secret_is_compared_in_constant_time(which, monkeypatch, compare_spy):
    monkeypatch.setenv("APP_SHARED_SECRET", SECRET)
    gate = dict(_gates())[which]
    with pytest.raises(HTTPException) as e:
        gate("not-the-secret")
    assert e.value.status_code == 401
    assert compare_spy, f"{which}'s require_secret did not use hmac.compare_digest"


@pytest.mark.parametrize("which", ["robot", "brain"])
def test_s1_the_right_secret_passes_and_a_missing_one_does_not(which, monkeypatch):
    monkeypatch.setenv("APP_SHARED_SECRET", SECRET)
    gate = dict(_gates())[which]
    gate(SECRET)                                   # no raise
    for wrong in ("", SECRET[:-1], SECRET + "x", "é" * 4):   # a non-ASCII header is a 401, not a 500
        with pytest.raises(HTTPException) as e:
            gate(wrong)
        assert e.value.status_code == 401


@pytest.mark.parametrize("which", ["robot", "brain"])
def test_s1_no_secret_set_stays_open_for_local_dev(which, monkeypatch):
    monkeypatch.delenv("APP_SHARED_SECRET", raising=False)
    dict(_gates())[which]("")                      # inert: local dev and the suite


def test_s1_the_loop_gate_is_the_same_gate(monkeypatch, compare_spy):
    import asyncio

    import robot.server as robot
    monkeypatch.setenv("APP_SHARED_SECRET", SECRET)
    with pytest.raises(HTTPException):
        asyncio.run(robot.require_secret_on_loop("nope"))
    assert compare_spy


# ---------- S2: a hardware robot never starts open by accident ----------

class _Built(Exception):
    """Raised by the stand-in backend: create_app got as far as building it."""


@pytest.fixture
def no_backend(monkeypatch):
    """create_app() stops at get_robot(): the refusal must come before any
    backend (a serial port, a lidar) is opened."""
    import robot.server as server

    def built(*a, **k):
        raise _Built()

    monkeypatch.setattr(server, "get_robot", built)
    monkeypatch.delenv("PICAR_INSECURE", raising=False)
    monkeypatch.delenv("APP_SHARED_SECRET", raising=False)
    return server


@pytest.mark.parametrize("secret", [None, "", "   "])
def test_s2_hardware_without_a_secret_refuses_before_any_backend(no_backend, monkeypatch, secret):
    monkeypatch.setenv("ROBOT_MODE", "hardware")
    if secret is not None:
        monkeypatch.setenv("APP_SHARED_SECRET", secret)
    with pytest.raises(RuntimeError, match="APP_SHARED_SECRET") as e:
        no_backend.create_app()
    assert "PICAR_INSECURE=1" in str(e.value)


@pytest.mark.parametrize("env", [{"PICAR_INSECURE": "1"}, {"APP_SHARED_SECRET": SECRET}])
def test_s2_hardware_starts_with_a_secret_or_the_explicit_opt_out(no_backend, monkeypatch, env):
    monkeypatch.setenv("ROBOT_MODE", "hardware")
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    with pytest.raises(_Built):
        no_backend.create_app()


@pytest.mark.parametrize("insecure", ["0", "true", "yes", " 1"])
def test_s2_only_the_exact_opt_out_counts(no_backend, monkeypatch, insecure):
    monkeypatch.setenv("ROBOT_MODE", "hardware")
    monkeypatch.setenv("PICAR_INSECURE", insecure)
    with pytest.raises(RuntimeError, match="APP_SHARED_SECRET"):
        no_backend.create_app()


@pytest.mark.parametrize("mode", ["sim", "teleop", "replay"])
def test_s2_other_modes_start_without_a_secret(no_backend, monkeypatch, mode):
    monkeypatch.setenv("ROBOT_MODE", mode)
    with pytest.raises(_Built):
        no_backend.create_app()


def test_s2_the_yaml_mode_counts_too(no_backend, tmp_path, monkeypatch):
    monkeypatch.delenv("ROBOT_MODE", raising=False)
    cfg = tmp_path / "robot.yaml"
    cfg.write_text("mode: hardware\n")
    with pytest.raises(RuntimeError, match="APP_SHARED_SECRET"):
        no_backend.create_app(str(cfg))


# ---------- S3: the brain's CORS origins come from config ----------

def _brain_preflight(config_path, origin):
    from control.brain_server import create_app
    client = TestClient(create_app(config_path=str(config_path)))   # no lifespan: no robot
    return client.options("/health", headers={"Origin": origin,
                                              "Access-Control-Request-Method": "GET"})


def test_s3_the_brain_refuses_an_origin_its_config_does_not_list(tmp_path):
    cfg = tmp_path / "robot.yaml"
    cfg.write_text('server:\n  allowed_origins:\n    - "https://twin.example"\n')
    r = _brain_preflight(cfg, "https://evil.example")
    assert "access-control-allow-origin" not in r.headers
    r = _brain_preflight(cfg, "https://twin.example")
    assert r.headers.get("access-control-allow-origin") == "https://twin.example"


def test_s3_the_shipped_config_still_allows_any_origin():
    r = _brain_preflight(REPO_ROOT / "config" / "robot.yaml", "https://anything.example")
    assert r.headers.get("access-control-allow-origin") in ("*", "https://anything.example")


def test_s3_no_server_block_means_the_old_default(tmp_path):
    cfg = tmp_path / "robot.yaml"
    cfg.write_text("brain: {}\n")
    r = _brain_preflight(cfg, "https://anything.example")
    assert r.headers.get("access-control-allow-origin") in ("*", "https://anything.example")


@pytest.mark.parametrize("bad", ['"*"', "[]", "[1]", '[""]'])
def test_s3_a_malformed_origin_list_is_refused(tmp_path, bad):
    """A bare string would be iterated a character at a time by the
    middleware's `in` check; refuse it at start rather than guess."""
    from control.brain_config import load_allowed_origins
    cfg = tmp_path / "robot.yaml"
    cfg.write_text(f"server:\n  allowed_origins: {bad}\n")
    with pytest.raises(ValueError, match="allowed_origins"):
        load_allowed_origins(cfg)


# ---------- S4: bedrock:InvokeModel scoped by ARN ----------

class _CfnLoader(yaml.SafeLoader):
    """Reads CloudFormation's short-form tags as their long form."""


def _tag(loader, suffix, node):
    name = "Ref" if suffix == "Ref" else f"Fn::{suffix}"
    if isinstance(node, yaml.ScalarNode):
        value = loader.construct_scalar(node)
    elif isinstance(node, yaml.SequenceNode):
        value = loader.construct_sequence(node, deep=True)
    else:
        value = loader.construct_mapping(node, deep=True)
    return {name: value}


_CfnLoader.add_multi_constructor("!", _tag)

PROFILE_ARN = "arn:${AWS::Partition}:bedrock:*:${AWS::AccountId}:inference-profile/*"
MODEL_ARN = "arn:${AWS::Partition}:bedrock:*::foundation-model/*"


def _bedrock_statements():
    tpl = yaml.load((REPO_ROOT / "cloudformation" / "serverless.yaml").read_text(),
                    Loader=_CfnLoader)
    found = []
    for name, res in tpl["Resources"].items():
        if res.get("Type") != "AWS::IAM::Role":
            continue
        for pol in res["Properties"].get("Policies", []):
            for st in pol["PolicyDocument"]["Statement"]:
                actions = st.get("Action")
                actions = [actions] if isinstance(actions, str) else actions
                if any(a.startswith("bedrock:") for a in actions):
                    found.append((name, st))
    return found


def _resource_strings(st):
    res = st["Resource"]
    res = res if isinstance(res, list) else [res]
    out = []
    for r in res:
        out.append(r["Fn::Sub"] if isinstance(r, dict) and "Fn::Sub" in r else r)
    return out


def test_s4_bedrock_is_granted_on_the_two_arn_patterns_only():
    statements = _bedrock_statements()
    assert {name for name, _ in statements} == {"VisionRole", "WalksRole"}
    for name, st in statements:
        assert st["Effect"] == "Allow"
        assert st["Action"] == ["bedrock:InvokeModel"], (name, st["Action"])
        assert sorted(_resource_strings(st)) == sorted([PROFILE_ARN, MODEL_ARN]), (name, st)


def test_s4_the_arns_cover_every_region_the_code_calls(monkeypatch):
    """The region field is a wildcard: a cross-region profile routes to
    foundation models in other regions (a global one to an ARN with an
    EMPTY region, which `*` matches), and vision_core pins Fable's client
    to us-east-1 while the stack runs in us-east-2."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "_vc_for_y19", REPO_ROOT / "service" / "vision_analyze" / "vision_core.py")
    vc = importlib.util.module_from_spec(spec)
    # Its flat import of vision_text.py (3.440) resolves in its own directory.
    monkeypatch.syspath_prepend(str(REPO_ROOT / "service" / "vision_analyze"))
    spec.loader.exec_module(vc)
    assert vc._DEFAULT_MODEL_REGIONS, "the pinned-region list moved; re-check the IAM scope"
    for _, st in _bedrock_statements():
        for arn in _resource_strings(st):
            plain = arn.replace("${AWS::Partition}", "aws").replace("${AWS::AccountId}", "1")
            assert plain.split(":")[3] == "*", arn


# ---------- S5: run.sh refuses a secrets file others can read ----------

def _run_secrets_block(tmp_path, mode, serverless_mode=None):
    """run.sh's own secrets block, against a stand-in HOME."""
    text = (REPO_ROOT / "service" / "tunnel" / "run.sh").read_text()
    block = re.search(r"^# --- secrets ---$.*?^# --- end secrets ---$",
                      text, re.S | re.M).group(0)
    home = tmp_path / "home"
    home.mkdir()
    local = home / ".vision-picar-local-secrets"
    local.write_text("LOCAL_SECRET=abcdefghijklmnop\n")
    local.chmod(mode)
    if serverless_mode is not None:
        deployed = home / ".vision-picar-serverless-secrets"
        deployed.write_text("WALKS_SECRET=w\n")
        deployed.chmod(serverless_mode)
    script = "set -euo pipefail\n" + block + "\necho \"APP=$APP_SHARED_SECRET\"\n"
    return subprocess.run(["bash", "-c", script], capture_output=True, text=True,
                          env={"HOME": str(home), "PATH": "/usr/bin:/bin"})


@pytest.mark.parametrize("mode", [0o644, 0o640, 0o604, 0o660, 0o666])
def test_s5_a_secrets_file_others_can_read_refuses_to_start(tmp_path, mode):
    r = _run_secrets_block(tmp_path, mode)
    assert r.returncode != 0
    out = r.stdout + r.stderr
    assert ".vision-picar-local-secrets" in out and "chmod 600" in out, out
    assert "APP=" not in r.stdout, "it got past the check"


@pytest.mark.parametrize("mode", [0o600, 0o400])
def test_s5_an_owner_only_secrets_file_starts(tmp_path, mode):
    r = _run_secrets_block(tmp_path, mode)
    assert r.returncode == 0, r.stderr
    assert "APP=abcdefghijklmnop" in r.stdout


def test_s5_the_deployed_secrets_file_is_checked_too(tmp_path):
    r = _run_secrets_block(tmp_path, 0o600, serverless_mode=0o644)
    assert r.returncode != 0
    assert ".vision-picar-serverless-secrets" in r.stdout + r.stderr
    (tmp_path / "ok").mkdir()
    assert _run_secrets_block(tmp_path / "ok", 0o600, serverless_mode=0o600).returncode == 0


def test_s5_a_symlinked_secrets_file_is_judged_by_its_target(tmp_path):
    """`chmod` follows a link; the check must too, or a link to a 600 file
    reads 777 and `chmod 600` never clears the refusal (review)."""
    text = (REPO_ROOT / "service" / "tunnel" / "run.sh").read_text()
    block = re.search(r"^# --- secrets ---$.*?^# --- end secrets ---$",
                      text, re.S | re.M).group(0)
    home = tmp_path / "home"
    home.mkdir()
    target = tmp_path / "vault"
    target.write_text("LOCAL_SECRET=abcdefghijklmnop\n")
    target.chmod(0o600)
    (home / ".vision-picar-local-secrets").symlink_to(target)
    r = subprocess.run(["bash", "-c", "set -euo pipefail\n" + block], capture_output=True,
                       text=True, env={"HOME": str(home), "PATH": "/usr/bin:/bin"})
    assert r.returncode == 0, r.stderr


@pytest.mark.parametrize("mode,ok", [(0o644, False), (0o600, True)])
def test_s5_restart_says_so_before_it_stops_anything(tmp_path, mode, ok):
    """restart.sh's own copy of the check, run alone (the script itself
    would stop the stack on this machine's ports)."""
    text = (REPO_ROOT / "service" / "tunnel" / "restart.sh").read_text()
    block = re.search(r"^# --- secrets mode ---$.*?^# --- end secrets mode ---$",
                      text, re.S | re.M).group(0)
    assert text.index(block) < text.index("listeners() {"), "check after the stop"
    home = tmp_path / "home"
    home.mkdir()
    f = home / ".vision-picar-local-secrets"
    f.write_text("LOCAL_SECRET=abcdefghijklmnop\n")
    f.chmod(mode)
    r = subprocess.run(["bash", "-c", "set -euo pipefail\n" + block], capture_output=True,
                       text=True, env={"HOME": str(home), "PATH": "/usr/bin:/bin"})
    assert (r.returncode == 0) == ok, r.stderr
    if not ok:
        assert "chmod 600" in r.stderr


# ---------- 3.267 open work 6: a non-ASCII secret matches its UTF-8 bytes ----------

NON_ASCII = "pässwort-für-das-tor"


def asgi_status(app, path: str, secret: bytes) -> int:
    """One GET with raw `x-app-secret` bytes, straight to the ASGI app."""
    import asyncio
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
             "method": "GET", "scheme": "http", "path": path, "raw_path": path.encode(),
             "root_path": "", "query_string": b"", "server": ("test", 80),
             "client": ("test", 1), "headers": [(b"host", b"test"), (b"x-app-secret", secret)]}
    sent = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    asyncio.run(app(scope, receive, send))
    return next(m["status"] for m in sent if m["type"] == "http.response.start")


def _wire(value: str) -> str:
    """What a FastAPI Header parameter holds for a client sending `value` as
    UTF-8: Starlette decodes the header's bytes as latin-1."""
    return value.encode("utf-8").decode("latin-1")


@pytest.mark.parametrize("which", ["robot", "brain"])
def test_ow6_a_non_ascii_secret_is_admitted_from_its_utf8_bytes(which, monkeypatch):
    monkeypatch.setenv("APP_SHARED_SECRET", NON_ASCII)
    gate = dict(_gates())[which]
    gate(_wire(NON_ASCII))                                       # no raise
    for wrong in (_wire(NON_ASCII.replace("ä", "ö")), "€" * 3, ""):
        with pytest.raises(HTTPException) as e:                 # "€" is no header: still a 401
            gate(wrong)
        assert e.value.status_code == 401


@pytest.mark.parametrize("which", ["robot", "brain"])
def test_ow6_a_browsers_latin1_form_is_admitted_too(which, monkeypatch):
    """Review: a browser's fetch sends U+0080-U+00FF as one latin-1 byte each,
    so Starlette's text IS the secret. Admitted before open work 6; still."""
    monkeypatch.setenv("APP_SHARED_SECRET", NON_ASCII)
    gate = dict(_gates())[which]
    gate(NON_ASCII.encode("latin-1").decode("latin-1"))         # no raise


def test_ow6_the_three_gates_share_one_matcher():
    """robot/, the brain and the walks service each keep a copy (the walks
    Lambda ships no robot/); the copies are the same function."""
    import inspect
    import control.admin_server as admin
    import control.brain_server as brain
    import robot.server as robot
    srcs = {inspect.getsource(m._secret_matches) for m in (robot, brain, admin)}
    assert len(srcs) == 1


@pytest.mark.parametrize("which", ["robot", "brain"])
def test_ow6_a_non_ascii_secret_over_http(which, monkeypatch, tmp_path):
    """End to end through Starlette, the real header decoding."""
    from fastapi import Depends, FastAPI
    monkeypatch.setenv("APP_SHARED_SECRET", NON_ASCII)
    app = FastAPI()
    app.get("/gated", dependencies=[Depends(dict(_gates())[which])])(lambda: {"ok": True})
    c = TestClient(app)
    assert c.get("/gated", headers={"x-app-secret": NON_ASCII.encode()}).status_code == 200
    # A browser's form, latin-1 bytes on the wire. The test client re-encodes
    # header bytes, so these go straight to the ASGI app.
    assert asgi_status(app, "/gated", NON_ASCII.encode("latin-1")) == 200
    assert asgi_status(app, "/gated", "pö".encode("latin-1")) == 401
    assert c.get("/gated", headers={"x-app-secret": "pö".encode()}).status_code == 401
    assert c.get("/gated", headers={"x-app-secret": SECRET}).status_code == 401
