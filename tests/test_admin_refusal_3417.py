# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.417: the walks service (control/admin_server.py) reads its CORS origins
through the brain's loader and refuses to start without its secret in Lambda
or on a bind that is not loopback. The criteria are numbered as in
docs/plans/ros-alignment/3.417-admin-origins-secret.md."""

import ast
import glob
import inspect
import logging
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from tests.conftest import REPO_ROOT

import control.admin_server as admin

SECRET = "abcdefghijklmnop"
SURROGATE = "geheim\udcff-geheim"
LOOPBACK_ARGV = ["uvicorn", "control.admin_server:app"]
LAN_ARGV = ["uvicorn", "control.admin_server:app", "--host", "0.0.0.0"]


@pytest.fixture
def config(tmp_path):
    (tmp_path / "recordings").mkdir()
    path = tmp_path / "robot.yaml"
    path.write_text(f"brain:\n  recording_dir: {tmp_path / 'recordings'}\n")
    return path


@pytest.fixture
def env(monkeypatch):
    """A clean slate: no secret, not Lambda, no escape, a loopback argv."""
    for name in ("APP_SHARED_SECRET", "AWS_LAMBDA_FUNCTION_NAME", "PICAR_INSECURE",
                 "UVICORN_HOST"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(sys, "argv", list(LOOPBACK_ARGV))
    return monkeypatch


def _no_store(monkeypatch):
    """Fail the test if create_app gets as far as building a store."""
    def boom(_config):
        raise AssertionError("a store was built before the refusal")
    monkeypatch.setattr(admin, "walk_store_from_config", boom)


# ---------- criterion 1: Lambda without the secret ----------

@pytest.mark.parametrize("secret", [None, "", "   "])
@pytest.mark.parametrize("insecure", [False, True])
def test_c1_lambda_without_a_secret_refuses_before_building(env, config, secret, insecure):
    env.setenv("AWS_LAMBDA_FUNCTION_NAME", "walks")
    if secret is not None:
        env.setenv("APP_SHARED_SECRET", secret)
    if insecure:
        env.setenv("PICAR_INSECURE", "1")       # no escape in Lambda
    _no_store(env)
    with pytest.raises(RuntimeError, match="APP_SHARED_SECRET") as e:
        admin.create_app(config_path=str(config))
    assert "Lambda" in str(e.value)


# ---------- criterion 2: Lambda with the secret ----------

def test_c2_lambda_with_a_secret_starts_and_gates(env, config):
    env.setenv("AWS_LAMBDA_FUNCTION_NAME", "walks")
    env.setenv("APP_SHARED_SECRET", SECRET)
    c = TestClient(admin.create_app(config_path=str(config)))
    assert c.get("/recording/walks").status_code == 401
    assert c.get("/recording/walks", headers={"x-app-secret": "wrong-wrong-wrong"}).status_code == 401
    assert c.get("/recording/walks", headers={"x-app-secret": SECRET}).status_code == 200


# ---------- criterion 3: off Lambda, the brain's rule ----------

@pytest.mark.parametrize("argv,uvicorn_host", [
    (LAN_ARGV, None),
    (["uvicorn", "control.admin_server:app", "--host=192.168.1.20"], None),
    (LOOPBACK_ARGV, "0.0.0.0"),
])
def test_c3_a_lan_bind_without_a_secret_refuses(env, config, argv, uvicorn_host):
    env.setattr(sys, "argv", list(argv))
    if uvicorn_host:
        env.setenv("UVICORN_HOST", uvicorn_host)
    _no_store(env)
    with pytest.raises(RuntimeError, match="PICAR_INSECURE=1"):
        admin.create_app(config_path=str(config))


def test_c3_a_lan_bind_with_a_blank_secret_refuses(env, config):
    env.setattr(sys, "argv", list(LAN_ARGV))
    env.setenv("APP_SHARED_SECRET", "  ")
    with pytest.raises(RuntimeError, match="APP_SHARED_SECRET"):
        admin.create_app(config_path=str(config))


def test_c3_picar_insecure_starts_and_warns(env, config, caplog):
    env.setattr(sys, "argv", list(LAN_ARGV))
    env.setenv("PICAR_INSECURE", "1")
    with caplog.at_level(logging.WARNING, logger="admin_server"):
        c = TestClient(admin.create_app(config_path=str(config)))
    assert "OPEN" in caplog.text and "0.0.0.0" in caplog.text
    assert c.get("/recording/walks").status_code == 200


@pytest.mark.parametrize("insecure", ["0", "true", "yes", " 1"])
def test_c3_only_exactly_1_is_the_escape(env, config, insecure):
    env.setattr(sys, "argv", list(LAN_ARGV))
    env.setenv("PICAR_INSECURE", insecure)
    with pytest.raises(RuntimeError):
        admin.create_app(config_path=str(config))


def test_c3_a_lan_bind_with_a_secret_starts(env, config):
    env.setattr(sys, "argv", list(LAN_ARGV))
    env.setenv("APP_SHARED_SECRET", SECRET)
    c = TestClient(admin.create_app(config_path=str(config)))
    assert c.get("/recording/walks").status_code == 401


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "::1", "[::1]", "127.0.0.2"])
def test_c3_a_loopback_bind_without_a_secret_starts_open(env, config, host):
    env.setattr(sys, "argv", ["uvicorn", "control.admin_server:app", "--host", host])
    c = TestClient(admin.create_app(config_path=str(config)))
    assert c.get("/recording/walks").status_code == 200


def test_c3_a_hostname_is_not_loopback(env, config):
    env.setattr(sys, "argv", ["uvicorn", "x:app", "--host", "127.example.com"])
    with pytest.raises(RuntimeError):
        admin.create_app(config_path=str(config))


# ---------- criterion 4: a secret with no UTF-8 bytes ----------

def test_c4_a_surrogate_secret_refuses_at_start(env, config):
    env.setenv("APP_SHARED_SECRET", SURROGATE)
    _no_store(env)
    with pytest.raises(RuntimeError, match="not valid UTF-8"):
        admin.create_app(config_path=str(config))


def test_c4_a_surrogate_secret_after_start_is_a_401(env, config):
    from tests.test_auth_gate import asgi_status
    env.setenv("APP_SHARED_SECRET", SECRET)
    app = admin.create_app(config_path=str(config))
    env.setenv("APP_SHARED_SECRET", SURROGATE)
    assert asgi_status(app, "/recording/walks", b"geheim\xff-geheim") == 401
    assert asgi_status(app, "/recording/walks",
                       SURROGATE.encode("utf-8", "surrogateescape")) == 401


# ---------- criterion 5: the configured origins ----------

def _with_origins(config, origins):
    data = yaml.safe_load(config.read_text())
    data["server"] = {"allowed_origins": origins}
    config.write_text(yaml.safe_dump(data))
    return str(config)


def _preflight(c, origin):
    return c.options("/recording/walks", headers={
        "origin": origin, "access-control-request-method": "GET",
        "access-control-request-headers": "x-app-secret"})


def test_c5_one_configured_origin_is_answered_and_another_is_not(env, config):
    c = TestClient(admin.create_app(config_path=_with_origins(config, ["https://a.example"])))
    ok = _preflight(c, "https://a.example")
    assert ok.status_code == 200
    assert ok.headers["access-control-allow-origin"] == "https://a.example"
    other = _preflight(c, "https://b.example")
    assert "access-control-allow-origin" not in other.headers
    got = c.get("/recording/walks", headers={"origin": "https://b.example"})
    assert "access-control-allow-origin" not in got.headers


@pytest.mark.parametrize("bad", [[42], [], [" https://a.example"], "https://a.example"])
def test_c5_a_malformed_list_stops_the_service(env, config, bad):
    from config.schema import ConfigError
    _no_store(env)
    with pytest.raises(ConfigError, match="allowed_origins"):
        admin.create_app(config_path=_with_origins(config, bad))


def test_c5_the_repo_yaml_answers_every_origin(env, config):
    repo = yaml.safe_load((REPO_ROOT / "config" / "robot.yaml").read_text())
    assert repo["server"]["allowed_origins"] == ["*"]
    repo["brain"]["recording_dir"] = str(config.parent / "recordings")   # off the repo
    config.write_text(yaml.safe_dump(repo))
    c = TestClient(admin.create_app(config_path=str(config)))
    r = _preflight(c, "https://anywhere.example")
    assert r.headers["access-control-allow-origin"] == "*"


def test_c5_the_service_uses_the_brains_loader():
    """The same function, so the same parser (3.267 item 3)."""
    from control import brain_config
    assert admin.load_allowed_origins is brain_config.load_allowed_origins
    src = inspect.getsource(admin.create_app)
    assert "load_allowed_origins(config_path)" in src
    assert 'allow_origins=["*"]' not in src


# ---------- criterion 6: the walks zip's layout imports ----------

def _walks_copy_lines():
    """build.sh's copy lines for the walks zip, continuations joined."""
    text = (REPO_ROOT / "service/lambda/build.sh").read_text()
    section = text.split('echo "==> walks"', 1)[1].split("for name in vision walks", 1)[0]
    section = section.replace("\\\n", " ")
    return [line.strip() for line in section.splitlines()
            if line.strip().startswith(("cp ", "mkdir "))]


def _build_walks_layout(root: Path) -> Path:
    build = root / "build"
    for line in _walks_copy_lines():
        words = shlex.split(line.split("#", 1)[0])
        words = [w.replace("$ROOT", str(REPO_ROOT)).replace("$BUILD", str(build)) for w in words]
        if words[0] == "mkdir":
            for d in words[2:]:
                os.makedirs(d, exist_ok=True)
            continue
        *sources, dest = words[1:]
        for src in sources:
            matches = glob.glob(src)
            assert matches, f"build.sh copies {src}, which does not exist"
            for m in matches:
                shutil.copy(m, dest)
    return build / "walks"


_IMPORT = """
import sys
sys.path[:0] = [sys.argv[1], sys.argv[2]]
import walks_handler
assert 'config.schema' in sys.modules, 'the origins were not read'
assert sys.modules['config.schema'].__file__.startswith(sys.argv[1]), 'imported outside the zip'
assert sys.modules['control.admin_server'].__file__.startswith(sys.argv[1])
print('ok')
"""


def _import_walks(tmp_path, secret):
    walks = _build_walks_layout(tmp_path)
    stubs = tmp_path / "stubs"                    # the zip's own deps are not in .venv
    stubs.mkdir()
    (stubs / "mangum.py").write_text(
        "class Mangum:\n    def __init__(self, app, lifespan=None):\n        self.app = app\n")
    env = {k: v for k, v in os.environ.items()
           if k not in ("APP_SHARED_SECRET", "PICAR_INSECURE", "RECORDING_BACKEND",
                        "RECORDING_BUCKET", "PYTHONPATH")}
    env["AWS_LAMBDA_FUNCTION_NAME"] = "walks"
    if secret is not None:
        env["APP_SHARED_SECRET"] = secret
    return subprocess.run([sys.executable, "-I", "-c", _IMPORT, str(walks), str(stubs)],
                          cwd=tmp_path, env=env, capture_output=True, text=True, timeout=120)


def test_c6_the_walks_zip_imports_with_a_secret(tmp_path):
    r = _import_walks(tmp_path, SECRET)
    assert r.returncode == 0, r.stderr[-2000:]
    assert r.stdout.strip().endswith("ok")


def test_c6_the_walks_zip_refuses_to_import_without_one(tmp_path):
    r = _import_walks(tmp_path, None)
    assert r.returncode != 0
    assert "refuses to start in Lambda without APP_SHARED_SECRET" in r.stderr


def test_c6_build_ships_the_config_package():
    shipped = " ".join(_walks_copy_lines())
    assert "$ROOT/config/__init__.py" in shipped and "$ROOT/config/schema.py" in shipped


# ---------- criterion 7: the template ----------

class _CfnLoader(yaml.SafeLoader):
    pass


def _any_tag(loader, _suffix, node):
    if isinstance(node, yaml.ScalarNode):
        return loader.construct_scalar(node)
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node, deep=True)
    return loader.construct_mapping(node, deep=True)


_CfnLoader.add_multi_constructor("!", _any_tag)


def _template():
    return yaml.load((REPO_ROOT / "cloudformation/serverless.yaml").read_text(),
                     Loader=_CfnLoader)


def test_c7_the_walks_secret_is_required_and_never_blank():
    import re
    p = _template()["Parameters"]["WalksSharedSecret"]
    assert "Default" not in p
    assert p["NoEcho"] is True
    pattern = re.compile(p["AllowedPattern"])     # CloudFormation matches the whole value
    for bad in ("", " ", "   ", "\t", "\u00a0", "\u3000 \u00a0"):   # Python strips them all
        assert not pattern.fullmatch(bad), repr(bad)
        assert not bad.strip()
    for good in (SECRET, " a ", "x", "ab\r\n", "geheim\u00e4-geheim"):
        assert pattern.fullmatch(good), repr(good)
        assert good.strip()


def test_c7_the_function_always_gets_the_secret():
    t = _template()
    assert "HasWalksSecret" not in t.get("Conditions", {})
    env = t["Resources"]["WalksFunction"]["Properties"]["Environment"]["Variables"]
    assert env["APP_SHARED_SECRET"] == "WalksSharedSecret"     # a bare !Ref


# ---------- the copies are the brain's ----------

def _body(fn) -> str:
    node = ast.parse(inspect.getsource(fn)).body[0]
    node.name = "_"
    if node.body and isinstance(node.body[0], ast.Expr):
        node.body = node.body[1:]                 # the docstring may differ
    return ast.dump(node)


def test_the_copied_helpers_match_the_brains():
    import control.brain_server as brain
    from robot import secret_gate
    assert _body(admin._bind_host) == _body(brain._bind_host)
    assert _body(admin._is_loopback) == _body(brain._is_loopback)
    assert _body(admin._encodable) == _body(secret_gate.encodable)
