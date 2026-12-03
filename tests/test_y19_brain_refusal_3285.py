# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.285, Y19 follow-up: the brain refuses a non-loopback bind with no `APP_SHARED_SECRET` (item 1 of 3.267's "Open work")."""

import subprocess
import sys

import pytest

from tests.conftest import REPO_ROOT

SECRET = "s3cret-for-the-gate-test"

# ---------- item 1: the brain's refusal ----------

def _refuse(argv, env):
    import control.brain_server as brain
    return brain.refuse_open_lan(argv, env)


@pytest.mark.parametrize("argv", [
    ["uvicorn", "control.brain_server:app", "--host", "0.0.0.0"],
    ["uvicorn", "control.brain_server:app", "--host=0.0.0.0"],
    ["uvicorn", "control.brain_server:app", "--host", "::"],
    ["uvicorn", "control.brain_server:app", "--host", "192.168.1.20"],
    ["uvicorn", "control.brain_server:app", "--host", "picar.local"],
    ["uvicorn", "control.brain_server:app", "--host", "127.example.com"],   # a name, not 127/8
])
@pytest.mark.parametrize("secret", [None, "", "   "])
def test_item1_a_lan_bind_without_a_secret_refuses(argv, secret):
    env = {} if secret is None else {"APP_SHARED_SECRET": secret}
    with pytest.raises(RuntimeError) as e:
        _refuse(argv, env)
    assert "APP_SHARED_SECRET" in str(e.value) and "PICAR_INSECURE=1" in str(e.value)


def test_item1_the_env_host_counts_when_the_command_line_names_none():
    with pytest.raises(RuntimeError):
        _refuse(["uvicorn", "control.brain_server:app"], {"UVICORN_HOST": "0.0.0.0"})


@pytest.mark.parametrize("argv", [
    ["uvicorn", "control.brain_server:app"],                       # uvicorn's default
    ["pytest"],
    ["uvicorn", "control.brain_server:app", "--host", "127.0.0.1"],
    ["uvicorn", "control.brain_server:app", "--host", "127.0.1.1"],
    ["uvicorn", "control.brain_server:app", "--host", "::1"],
    ["uvicorn", "control.brain_server:app", "--host", "localhost"],
])
def test_item1_a_loopback_bind_starts_with_no_secret(argv):
    _refuse(argv, {})


def test_item1_a_lan_bind_with_a_secret_starts():
    _refuse(["uvicorn", "x:app", "--host", "0.0.0.0"], {"APP_SHARED_SECRET": SECRET})


def test_item1_only_exactly_1_opts_out(caplog):
    argv = ["uvicorn", "x:app", "--host", "0.0.0.0"]
    for bad in ["0", "true", "yes", " 1", ""]:
        with pytest.raises(RuntimeError):
            _refuse(argv, {"PICAR_INSECURE": bad})
    with caplog.at_level("WARNING"):
        _refuse(argv, {"PICAR_INSECURE": "1"})
    assert any("OPEN" in r.message for r in caplog.records)


def test_item1_create_app_refuses_before_building_anything(monkeypatch):
    import control.brain_server as brain
    monkeypatch.delenv("APP_SHARED_SECRET", raising=False)
    monkeypatch.delenv("PICAR_INSECURE", raising=False)
    monkeypatch.setattr(sys, "argv", ["uvicorn", "control.brain_server:app", "--host", "0.0.0.0"])
    with pytest.raises(RuntimeError, match="APP_SHARED_SECRET"):
        brain.create_app()


def test_item1_the_brain_still_imports_no_backend():
    code = ("import sys, control.brain_server;"
            "bad=[m for m in ('robot.server','sim.mock_robot','robot.hardware_robot') if m in sys.modules];"
            "sys.exit(1 if bad else 0)")
    assert subprocess.run([sys.executable, "-c", code], cwd=REPO_ROOT).returncode == 0


