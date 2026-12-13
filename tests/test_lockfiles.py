"""Release hygiene (PLAN-body-agnostic.md Y20 part A, section 3.289).

Every requirements file that ships has a hash lock beside it, the lock
still matches it, and every Dockerfile base image is pinned by digest.
Regenerate a lock with the command in its own header (see
docs/engineering/platform/ENGINEERING.md, "Lockfiles").
"""
import re
import subprocess
from pathlib import Path

import pytest
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from packaging.version import Version

ROOT = Path(__file__).resolve().parent.parent

# lock -> the requirements files it must cover
LOCKS = {
    "requirements.lock": ["requirements.txt"],
    "service/lambda/requirements-vision.lock": [
        "service/vision_analyze/requirements.txt",
        "service/lambda/requirements-vision.txt"],
    "service/lambda/requirements-walks.lock": [
        "service/lambda/requirements-walks.txt"],
    "service/vision_analyze/requirements.lock": [
        "service/vision_analyze/requirements.txt"],
}


def wanted(path):
    out = []
    for ln in (ROOT / path).read_text().splitlines():
        ln = ln.split("#")[0].strip()
        if ln:
            out.append(Requirement(ln))
    return out


def locked(path):
    """name -> [[version, number of hashes], ...]: a universal lock may pin
    one name several times under different markers."""
    pins, cur = {}, None
    for ln in (ROOT / path).read_text().splitlines():
        m = re.match(r"^([A-Za-z0-9_.\-]+)==([^\s;\\]+)", ln)
        if m:
            cur = canonicalize_name(m.group(1))
            pins.setdefault(cur, []).append([m.group(2), 0])
        elif cur and "--hash=sha256:" in ln:
            pins[cur][-1][1] += 1
    return pins


@pytest.mark.parametrize("lock", sorted(LOCKS))
def test_lock_matches_its_requirements(lock):
    pins = locked(lock)
    assert pins, f"{lock} has no pins"
    for src in LOCKS[lock]:
        for req in wanted(src):
            name = canonicalize_name(req.name)
            assert name in pins, (
                f"{src} lists {req.name} but {lock} does not: regenerate it")
            assert any(req.specifier.contains(Version(v), prereleases=True)
                       for v, _ in pins[name]), (
                f"{lock} pins {req.name}=={[v for v, _ in pins[name]]}, which "
                f"{src} ({req.specifier}) rules out: regenerate it")


@pytest.mark.parametrize("lock", sorted(LOCKS))
def test_every_pin_carries_hashes(lock):
    bare = [n for n, ps in locked(lock).items() if any(h == 0 for _, h in ps)]
    assert not bare, f"{lock}: pins without a hash (--require-hashes fails): {bare}"


def test_every_requirements_file_has_a_lock_or_a_stated_exception():
    covered = {s for srcs in LOCKS.values() for s in srcs}
    # Deleted ECS stacks (kept for B5) and the optional perception install
    # (torch is a per-machine build; docs/engineering/platform) have none,
    # nor the optional MuJoCo body (3.329.B-1: one pinned package, nothing
    # shipped installs it, and its tests skip without it), nor the optional
    # demonstration export (3.335.B: pyarrow alone, desktop only, its round
    # trip skips without it).
    exempt = {"requirements-perception.txt", "requirements-mujoco.txt", "requirements-demos.txt",
              "service/admin/requirements.txt",
              "service/brain/requirements.txt", "service/twin/requirements.txt"}
    files = subprocess.run(["git", "ls-files", "*requirements*.txt"], cwd=ROOT,
                           capture_output=True, text=True, check=True
                           ).stdout.split()
    stray = [f for f in files if f not in covered | exempt
             and not f.startswith(("docs/", "evaluations/", "tools/"))]
    assert not stray, f"requirements files with no lock: {stray}"


def test_shipped_builds_install_from_the_locks():
    docker = (ROOT / "service/vision_analyze/Dockerfile").read_text()
    assert "--require-hashes -r requirements.lock" in docker
    build = "\n".join(ln for ln in (ROOT / "service/lambda/build.sh").read_text().splitlines()
                      if not ln.lstrip().startswith("#"))
    assert "--require-hashes" in build
    assert "requirements-vision.lock" in build and "requirements-walks.lock" in build


def _from_lines():
    files = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True,
                           text=True, check=True).stdout.split("\n")
    for f in files:
        p = ROOT / f
        if not f or not p.is_file():
            continue
        if (p.name.startswith("Dockerfile") or p.name.endswith(".Dockerfile")
                or p.suffix == ".sh"):
            try:
                text = p.read_text()
            except UnicodeDecodeError:
                continue
            for ln in text.splitlines():
                if re.match(r"^\s*(FROM|ARG BASE_IMAGE=)", ln) and (
                        p.suffix != ".sh" or ln.startswith("FROM ")):
                    yield f, ln.strip()


def test_every_base_image_is_pinned_by_digest():
    seen = list(_from_lines())
    assert seen, "found no FROM lines: the scan is broken"
    bad = []
    for f, ln in seen:
        ref = (ln.split("=", 1)[1] if ln.startswith("ARG") else
               [t for t in ln.split()[1:] if not t.startswith("--")][0])
        if ref.startswith("${") or ref == "scratch":
            continue  # the ARG default is checked on its own line
        if not re.search(r"@sha256:[0-9a-f]{64}$", ref):
            bad.append((f, ln))
    assert not bad, f"base images without @sha256: {bad}"


def test_the_lock_honours_its_constraints_and_playwright_matches_the_image():
    """lock-constraints.txt pins playwright to the version the cloud image
    ships (/opt/node-tools/.../playwright-core), so the locked venv can
    launch the image's Chromium. If the image moves, both move together."""
    pins = locked("requirements.lock")
    for req in wanted("lock-constraints.txt"):
        name = canonicalize_name(req.name)
        assert any(req.specifier.contains(Version(v)) for v, _ in pins[name]), (
            f"requirements.lock does not honour lock-constraints.txt: {req}")
    image = Path("/opt/node-tools/node_modules/playwright-core/package.json")
    if image.exists():
        import json
        have = json.loads(image.read_text())["version"]
        assert [v for v, _ in pins["playwright"]] == [have], (
            f"the image ships playwright {have}; update lock-constraints.txt "
            f"and regenerate requirements.lock in the same commit")
