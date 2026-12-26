# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.385.C: tools/jetson/setup.sh takes the JetPack 6 or the JetPack 7.2.1
path by the L4T release it reads, and stops on any other.

The script itself runs here, in a stand-in repo, with every command that
would install something replaced by a stub that logs its arguments.
"""
import os
import re
import shutil
import subprocess

import pytest

from tests.conftest import REPO_ROOT

SCRIPT = REPO_ROOT / "tools" / "jetson" / "setup.sh"
PREF = REPO_ROOT / "tools" / "jetson" / "apt" / "picar-jetpack-7.2.1.pref"


def _release(major, revision):
    return (f"# R{major} (release), REVISION: {revision}, GCID: 41062509, BOARD: generic, "
            "EABI: aarch64, DATE: Mon Jun 16 16:07:13 UTC 2025\n")


def _stub(path, body):
    path.write_text("#!/bin/bash\n" + body)
    path.chmod(0o755)


def _run(tmp_path, release, venv_python=None, env=None):
    """Run setup.sh against `release`; return (result, the logged commands)."""
    repo, bin_, log = tmp_path / "repo", tmp_path / "bin", tmp_path / "log"
    (repo / "brain").mkdir(parents=True)
    (repo / "requirements.txt").touch()
    (repo / "requirements-perception.txt").touch()
    bin_.mkdir()
    log.touch()
    (tmp_path / "release").write_text(release)
    say = f'echo "$(basename "$0") $*" >> {log}\n'
    _stub(bin_ / "uname", "echo aarch64\n")
    for name in ("sudo", "pip", "docker"):
        _stub(bin_ / name, say)
    # `python` answers the version question the script asks; the heredoc
    # checks (torch on cuda, the pipeline) need the board and pass here.
    _stub(bin_ / "python", say + 'case "$*" in *version_info*) cat .venv/version ;; esac\n')
    for version in ("python3.10", "python3.12"):
        _stub(bin_ / version, say + 'mkdir -p .venv/bin; : > .venv/bin/activate\n'
                                    'basename "$0" > .venv/version\n')
    if venv_python:
        (repo / ".venv" / "bin").mkdir(parents=True)
        (repo / ".venv" / "bin" / "activate").touch()
        (repo / ".venv" / "version").write_text(venv_python + "\n")
    r = subprocess.run([shutil.which("bash"), str(SCRIPT)], cwd=repo, capture_output=True, text=True,
                       timeout=60, env={"PATH": f"{bin_}:/usr/bin:/bin", "HOME": str(tmp_path),
                                        "NV_TEGRA_RELEASE": str(tmp_path / "release"),
                                        "SETUP_CONSTRAINTS": str(tmp_path / "constraints.txt"), **(env or {})})
    return r, log.read_text().splitlines()


def _installs(log):
    return [line for line in log if re.match(r"(sudo apt-get install|pip install|sudo install)", line)]


def test_jetpack_6_installs_what_it_always_did(tmp_path):
    r, log = _run(tmp_path, _release(36, "4.4"))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "JetPack 6 path (L4T 36.4.4)" in r.stdout
    assert ("sudo apt-get install -y -qq python3.10-venv python3-pip git curl libopenblas-dev "
            "libcusolver-12-6 libcusolver-dev-12-6") in log
    assert "python3.10 -m venv .venv" in log
    assert ("pip install -q torch==2.8.0 torchvision==0.23.0 numpy<2 "
            "--index-url https://pypi.jetson-ai-lab.io/jp6/cu126") in log
    assert not [line for line in log if "preferences.d" in line]
    assert not [line for line in log if "CLIP.git" in line]
    assert (tmp_path / "constraints.txt").read_text().split() == [
        "torch==2.8.0", "torchvision==0.23.0", "numpy<2"]


def test_jetpack_7_2_1_pins_apt_before_anything_is_installed(tmp_path):
    r, log = _run(tmp_path, _release(39, "2.1"))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "JetPack 7 path (L4T 39.2.1)" in r.stdout
    pin = next(i for i, line in enumerate(log) if "preferences.d/picar-jetpack-7.2.1.pref" in line)
    assert pin < min(i for i, line in enumerate(log) if "apt-get" in line), log
    assert "python3.12 -m venv .venv" in log
    assert ("pip install -q torch==2.12.0+cu132 torchvision==0.27.0+cu132 numpy<2 "
            "--index-url https://download.pytorch.org/whl/cu132") in log
    later = [line for line in log if line.startswith("pip install -q -r")]
    assert len(later) == 2 and all(f"-c {tmp_path}/constraints.txt" in line and "cu132" in line for line in later)
    assert (tmp_path / "constraints.txt").read_text().split() == [
        "torch==2.12.0+cu132", "torchvision==0.27.0+cu132", "numpy<2",
        "ultralytics==8.4.173", "open_clip_torch==3.3.0", "transformers==5.18.0"]
    assert not [line for line in log if "jp6" in line or "cusolver-12" in line or "python3.10" in line]
    clip = [line for line in log if "ultralytics/CLIP.git@a13192f8cb767260d7dfd98c843b0716593169e7" in line]
    assert len(clip) == 1 and f"-c {tmp_path}/constraints.txt" in clip[0], log


def test_another_torch_can_be_tried_without_editing_the_script(tmp_path):
    r, log = _run(tmp_path, _release(39, "2.1"),
                  env={"JP7_TORCH": "torch==2.16.0+cu132", "JP7_VISION": "torchvision==0.29.1+cu132"})
    assert r.returncode == 0, r.stdout + r.stderr
    assert [line for line in log if "torch==2.16.0+cu132 torchvision==0.29.1+cu132" in line]


@pytest.mark.parametrize("release,says", [
    (_release(39, "2.2"), "TensorRT 11"),
    (_release(39, "2.0"), "39.2.1 (JetPack 7.2.1) only"),
    (_release(39, "2.10"), "39.2.1 (JetPack 7.2.1) only"),
    (_release(38, "2.1"), "expected L4T R36"),
    (_release(35, "4.1"), "expected L4T R36"),
    ("nothing NVIDIA wrote\n", "unreadable"),
], ids=["39.2.2", "39.2.0", "39.2.10", "38.2.1", "35.4.1", "garbage"])
def test_any_other_release_stops_before_installing(tmp_path, release, says):
    r, log = _run(tmp_path, release)
    assert r.returncode != 0
    assert "STOP:" in r.stderr and says in r.stderr, r.stderr
    assert _installs(log) == []


def test_a_venv_from_the_other_jetpack_is_refused(tmp_path):
    r, log = _run(tmp_path, _release(39, "2.1"), venv_python="python3.10")
    assert r.returncode != 0
    assert "came from another JetPack" in r.stderr
    assert not [line for line in log if line.startswith("pip install")]


def test_the_pin_holds_every_release_that_must_not_move():
    """One stanza a version; apt reads fields, so a typo would pin nothing."""
    stanzas = []
    for block in PREF.read_text().strip().split("\n\n"):
        fields = dict(line.split(": ", 1) for line in block.splitlines() if not line.startswith("Explanation:"))
        assert set(fields) == {"Package", "Pin", "Pin-Priority"}, block
        assert int(fields["Pin-Priority"]) > 1000, "1000 or less would not hold a newer installed version back"
        stanzas.append((fields["Package"].split(), fields["Pin"]))
    pins = {name: pin for names, pin in stanzas for name in names}
    assert pins["nvidia-jetpack"] == pins["nvidia-tensorrt"] == "version 7.2.1-*"
    assert pins["tensorrt"] == pins["libnvinfer*"] == "version 10.16.2.10-*"
    l4t = {pin for names, pin in stanzas if "nvidia-l4t-*" in names}
    assert l4t == {"version 39.2.1-*", "version 6.8.12-tegra-39.2.1-*"}


@pytest.mark.skipif(not os.access("/usr/bin/apt-cache", os.X_OK), reason="no apt here")
def test_apt_itself_reads_the_pin(tmp_path):
    """With no sources and no other preferences: this machine's own apt setup
    may warn about itself, and that is not the pin's fault."""
    parts, empty = tmp_path / "prefs", tmp_path / "empty"
    parts.mkdir()
    empty.mkdir()
    shutil.copy(PREF, parts / PREF.name)
    r = subprocess.run(["apt-cache", "-o", f"Dir::Etc::PreferencesParts={parts}",
                        "-o", "Dir::Etc::Preferences=/dev/null", "-o", "Dir::Etc::SourceList=/dev/null",
                        "-o", f"Dir::Etc::SourceParts={empty}", "policy"],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and not re.search(r"^[EW]:", r.stderr, re.M), r.stderr
