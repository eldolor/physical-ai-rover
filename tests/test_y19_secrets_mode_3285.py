# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.285, Y19 follow-up: the Jetson scripts refuse a secrets file others can read (item 5)."""
import subprocess


import pytest

from tests.conftest import REPO_ROOT


# ---------- item 5: the Jetson scripts check the secrets file's mode ----------

def _run_script(tmp_path, script, mode, *args):
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    f = home / ".vision-picar-local-secrets"
    f.write_text("LOCAL_SECRET=abcdefghijklmnop\n")
    f.chmod(mode)
    return subprocess.run(["bash", str(REPO_ROOT / "tools" / "jetson" / script), *args],
                          capture_output=True, text=True, cwd=REPO_ROOT, timeout=60,
                          env={"HOME": str(home), "PATH": "/usr/bin:/bin",
                               "PICAR_BOARD_LOCK_DIR": str(home)})


@pytest.mark.parametrize("script,args", [("install_services.sh", ()),
                                         ("bench_local_vlm.sh", ("out",))])
@pytest.mark.parametrize("mode", [0o644, 0o640, 0o604, 0o660])
def test_item5_a_secrets_file_others_can_read_refuses(tmp_path, script, args, mode):
    r = _run_script(tmp_path, script, mode, *args)
    out = r.stdout + r.stderr
    assert r.returncode != 0
    assert ".vision-picar-local-secrets" in out and "chmod 600" in out, out
    assert not (tmp_path / "home" / ".picar-board.lock").exists(), "took the board before checking"


def test_item5_an_owner_only_file_gets_past_the_check(tmp_path):
    r = _run_script(tmp_path, "install_services.sh", 0o600)
    out = r.stdout + r.stderr
    assert "chmod 600" not in out
    assert "ngrok is not installed" in out        # the next check, with PATH bare


def test_item5_a_symlink_is_judged_by_its_target(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    real = tmp_path / "real"
    real.write_text("LOCAL_SECRET=abcdefghijklmnop\n")
    real.chmod(0o644)
    (home / ".vision-picar-local-secrets").symlink_to(real)
    r = subprocess.run(["bash", str(REPO_ROOT / "tools/jetson/install_services.sh")],
                       capture_output=True, text=True, timeout=60,
                       env={"HOME": str(home), "PATH": "/usr/bin:/bin"})
    assert r.returncode != 0 and "chmod 600" in r.stdout + r.stderr


def test_item5_the_readme_run_block_checks_the_mode():
    text = (REPO_ROOT / "tools/jetson/README.md").read_text()
    i = text.index("set -a; source ~/.vision-picar-local-secrets")
    assert "chmod 600" in text[max(0, i - 400):i + 400] or "secrets_mode.sh" in text[max(0, i - 400):i]
