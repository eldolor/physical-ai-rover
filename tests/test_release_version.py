# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_release_version.py

Y20 part B (section 3.310, `PLAN-body-agnostic.md`): a `VERSION` file
carrying the release tag, reported in `/health`, and the twin published
under a versioned prefix with the root `index.html` flipped to it last.

Criteria 1-6 of `docs/plans/ros-alignment/3.310-y20b-version.md`; criterion
7 (a browser loads the published layout) is `tests/test_ui_versioned_prefix.py`.

The `sync.sh` tests run the real script, in a throwaway git repository
holding a copy of the site's files, against a fake `aws` that records every
call: no network, no AWS, and nothing depends on the working tree being
clean.

Run with: pytest tests/test_release_version.py -v
"""

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from control import health
from robot import identity
from tests.conftest import REPO_ROOT

sys.path.insert(0, str(REPO_ROOT / "service" / "static"))
import release  # noqa: E402  (service/static is not a package)

ASSETS = REPO_ROOT / "service" / "static" / "assets.json"


def the_tag() -> str:
    return (REPO_ROOT / "VERSION").read_text(encoding="utf-8").strip()


# ---------- criterion 2: the VERSION file ----------


def test_the_version_file_is_one_calver_tag():
    text = (REPO_ROOT / "VERSION").read_text(encoding="utf-8")
    assert text.count("\n") <= 1, "VERSION is one line"
    assert re.fullmatch(r"\d{4}\.(?:[1-9]|1[0-2])\.\d+", text.strip()), text


def test_identity_and_the_release_script_agree_on_the_tag_format():
    """release.py runs without the repo on sys.path, so it keeps its own copy."""
    assert identity.VERSION_PATTERN.pattern == release.VERSION_PATTERN.pattern
    assert identity.release_version() == release.read_version() == the_tag()


@pytest.mark.parametrize("content", [None, "", "v1.0\n", "2026.12\n", "2026.12.0 beta\n",
                                     "2026.13.0\n", "2026.0.1\n", b"\xff\xfe"])
def test_a_missing_or_malformed_version_reads_unknown_and_never_raises(tmp_path, content):
    path = tmp_path / "VERSION"
    if isinstance(content, bytes):
        path.write_bytes(content)
    elif content is not None:
        path.write_text(content)
    assert identity.release_version(path) == identity.UNKNOWN_VERSION


def test_a_server_with_no_version_file_still_starts_and_says_unknown(monkeypatch, tmp_path):
    from robot.server import create_app
    monkeypatch.setattr(identity, "VERSION_FILE", tmp_path / "absent")
    with TestClient(create_app()) as client:
        assert client.get("/health").json()["identity"]["version"] == "unknown"


# ---------- criterion 1 (the plan's b): /health reports the tag ----------


def test_the_robot_servers_health_reports_the_tag():
    from robot.server import create_app
    with TestClient(create_app()) as client:
        body = client.get("/health").json()
    assert body["identity"]["version"] == the_tag()


def test_the_brain_servers_health_reports_the_tag():
    from control.brain_server import create_app
    from tests.conftest import RecordingRobot, fresh_mock_robot
    with TestClient(create_app(robot_factory=lambda: RecordingRobot(fresh_mock_robot()))) as client:
        body = client.get("/health").json()
    assert body["identity"]["version"] == the_tag()


def test_the_start_up_identity_line_names_the_tag(caplog):
    with caplog.at_level("WARNING", logger="identity"):
        identity.log_identity("test service")
    assert f"version={the_tag()}" in caplog.text


# ---------- criterion 3: description, never a verdict ----------


def _stub(robot_version, brain_version, monkeypatch):
    def body(version):
        ident = {"git_revision": "abc1234", "executable": "/usr/bin/python3"}
        if version is not None:
            ident["version"] = version
        return {"status": "ok", "seconds_since_watchdog_poll": 0.05,
                "watchdog_poll_interval_s": 0.1, "mission_running": False,
                "identity": ident}

    def handler(request):
        return httpx.Response(200, json=body(robot_version if "8000" in str(request.url)
                                             else brain_version))
    client = httpx.Client(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(health.httpx, "get", client.get)


@pytest.mark.parametrize("robot_v,brain_v", [
    ("2026.12.0", "2026.12.0"),
    ("2026.12.0", "2026.11.3"),   # a person may run a brain from another release
    ("unknown", "2026.12.0"),
    (None, None),                 # a server older than 3.310 publishes no version
])
def test_the_version_is_printed_and_never_changes_the_exit_code(robot_v, brain_v,
                                                                monkeypatch, capsys):
    _stub(robot_v, brain_v, monkeypatch)
    assert health.main([]) == 0
    out = capsys.readouterr().out
    assert out.startswith("OK")
    assert f"version={robot_v or '(not reported)'}" in out
    assert f"version={brain_v or '(not reported)'}" in out


# ---------- criteria 4-6: sync.sh, against a fake aws ----------

FAKE_AWS = r"""#!/usr/bin/env bash
# Records each call, one JSON line; keeps a copy of each put body by key.
python3 - "$@" <<'PY'
import json, os, sys, shutil
args = sys.argv[1:]
log = os.environ["FAKE_AWS_LOG"]
with open(log, "a") as f:
    f.write(json.dumps(args) + "\n")
if args[:2] == ["s3api", "put-object"]:
    key = args[args.index("--key") + 1]
    dest = os.path.join(os.environ["FAKE_AWS_BUCKET"], key)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    shutil.copyfile(args[args.index("--body") + 1], dest)
    print('"etag"')
elif args[:2] == ["cloudfront", "create-invalidation"]:
    print("I123")
PY
"""


def _site_files():
    srcs = {a["src"] for a in json.loads(ASSETS.read_text())["assets"]}
    return sorted(srcs | {"VERSION", "service/static/assets.json",
                          "service/static/sync.sh", "service/static/release.py"})


def _git(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                   env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                        "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"})


@pytest.fixture
def site(tmp_path):
    """A git repo holding a copy of the site, one commit, and a fake aws."""
    repo = tmp_path / "repo"
    for rel in _site_files():
        dest = repo / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(REPO_ROOT / rel, dest)
    _git(repo, "init", "-q")
    _git(repo, "add", "-A")
    _git(repo, "-c", "core.hooksPath=/dev/null", "commit", "-q", "-m", "site")
    bindir = tmp_path / "bin"
    bindir.mkdir()
    (bindir / "aws").write_text(FAKE_AWS)
    (bindir / "aws").chmod(0o755)

    class Site:
        root = repo

        def sync(self, run_name="run"):
            log = tmp_path / f"{run_name}.jsonl"
            bucket = tmp_path / "bucket"
            env = {**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}",
                   "FAKE_AWS_LOG": str(log), "FAKE_AWS_BUCKET": str(bucket)}
            proc = subprocess.run(["bash", str(repo / "service/static/sync.sh"),
                                   "bucket", "DIST"], env=env, capture_output=True,
                                  text=True, timeout=120)
            calls = ([json.loads(l) for l in log.read_text().splitlines()]
                     if log.exists() else [])
            return proc, calls, bucket

        def commit(self, msg="change"):
            _git(repo, "add", "-A")
            _git(repo, "-c", "core.hooksPath=/dev/null", "commit", "-q", "-m", msg)

        def head(self):
            return subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"],
                                  capture_output=True, text=True).stdout.strip()

    return Site()


def puts(calls):
    """(key, cache-control) of each put, in call order."""
    out = []
    for c in calls:
        if c[:2] == ["s3api", "put-object"]:
            out.append((c[c.index("--key") + 1], c[c.index("--cache-control") + 1]))
    return out


def test_sync_puts_the_twin_under_the_prefix_and_flips_the_root_index_last(site):
    proc, calls, bucket = site.sync()
    assert proc.returncode == 0, proc.stdout + proc.stderr
    pfx = f"v/{the_tag()}-{site.head()[:12]}"
    put = puts(calls)
    keys = [k for k, _ in put]
    assets = json.loads(ASSETS.read_text())["assets"]
    twin = [a["key"] for a in assets if a["publish"] in ("versioned", "both")]
    root = [a["key"] for a in assets if a["publish"] in ("root", "both")]

    # Every twin asset is in the prefix, immutable, and all of it before any root put.
    versioned = [(k, cc) for k, cc in put if k.startswith("v/")]
    assert [k for k, _ in versioned] == [f"{pfx}/{k}" for k in twin]
    assert all("immutable" in cc for _, cc in versioned)
    first_root = next(i for i, k in enumerate(keys) if not k.startswith("v/"))
    assert all(not k.startswith("v/") for k in keys[first_root:])

    # The flip: the root index.html is the last put, before the invalidation.
    assert keys[-1] == "index.html" and keys.count("index.html") == 1
    assert put[-1][1] == "no-cache, must-revalidate"
    last_put = max(i for i, c in enumerate(calls) if c[:2] == ["s3api", "put-object"])
    inval = next(i for i, c in enumerate(calls) if c[:2] == ["cloudfront", "create-invalidation"])
    assert last_put < inval

    # It is the twin's index.html, with one <base> into the prefix, first in <head>.
    flipped = (bucket / "index.html").read_text()
    original = (REPO_ROOT / "web-twin/index.html").read_text()
    assert flipped.count("<base ") == 1
    assert f'<head>\n<base href="/{pfx}/">' in flipped
    assert flipped.replace(f'\n<base href="/{pfx}/">', "", 1) == original
    assert (bucket / pfx / "index.html").read_text() == original

    # No root twin key but index.html, ui.css (the lab's), the manifest and icons.
    assert set(keys[first_root:]) == set(root) | {"index.html"}
    assert "app.js" not in keys and not any(k.startswith("js/") for k in keys)


def test_two_deploys_write_disjoint_prefixes_so_old_pages_keep_their_files(site):
    _, first, bucket = site.sync("one")
    first_prefix = {k.split("/")[1] for k, _ in puts(first) if k.startswith("v/")}
    before = (bucket / f"v/{first_prefix.pop()}" / "app.js").read_bytes()

    app = site.root / "web-twin/app.js"
    app.write_text(app.read_text() + "\n// a later release\n")
    site.commit()
    proc, second, bucket = site.sync("two")
    assert proc.returncode == 0, proc.stdout + proc.stderr

    v1 = {k for k, _ in puts(first) if k.startswith("v/")}
    v2 = {k for k, _ in puts(second) if k.startswith("v/")}
    assert v1 and v2 and not (v1 & v2)
    old = next(iter(v1)).split("/")[1]
    assert not any(k.startswith(f"v/{old}/") for k in v2)
    assert (bucket / f"v/{old}/app.js").read_bytes() == before
    assert f'<base href="/v/{the_tag()}-{site.head()[:12]}/">' in (bucket / "index.html").read_text()


@pytest.mark.parametrize("damage", ["modified", "untracked", "version",
                                    "version uncommitted", "manifest uncommitted"])
def test_sync_refuses_and_puts_nothing_when_the_release_cannot_be_named(site, damage):
    if damage == "modified":
        (site.root / "web-twin/app.js").write_text("// not committed\n")
    elif damage == "untracked":
        assets = json.loads((site.root / "service/static/assets.json").read_text())
        assets["assets"].insert(0, {"src": "web-twin/js/new.js", "key": "js/new.js",
                                    "type": "application/javascript", "cache": "none",
                                    "publish": "versioned"})
        (site.root / "service/static/assets.json").write_text(json.dumps(assets))
        (site.root / "web-twin/js/new.js").write_text("export {};\n")
    elif damage == "version":
        (site.root / "VERSION").write_text("next\n")
    elif damage == "version uncommitted":
        (site.root / "VERSION").write_text("2026.12.1\n")
    else:
        manifest = site.root / "service/static/assets.json"
        manifest.write_text(manifest.read_text().replace('"text/css; charset=utf-8"',
                                                         '"text/css"', 1))
    proc, calls, _ = site.sync()
    assert proc.returncode != 0
    assert puts(calls) == [] and calls == [], calls
    assert "release.py" in proc.stdout + proc.stderr


def test_no_git_is_a_refusal_not_a_traceback(monkeypatch):
    def missing(*a, **k):
        raise FileNotFoundError("git")
    monkeypatch.setattr(release.subprocess, "run", missing)
    with pytest.raises(release.ReleaseError):
        release.head_sha()


def test_the_root_index_refuses_a_page_that_already_has_a_base():
    with pytest.raises(release.ReleaseError):
        release.root_index('<html><head><base href="/"></head></html>', "v/x")
    with pytest.raises(release.ReleaseError):
        release.root_index("<html><head></head><head></head></html>", "v/x")


def test_every_asset_names_how_it_is_published():
    for a in json.loads(ASSETS.read_text())["assets"]:
        assert a.get("publish") in release.PUBLISH, a
        assert not a["key"].startswith("v/"), "the prefix is release.py's, not the manifest's"
