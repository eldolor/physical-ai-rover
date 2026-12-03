# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.310 criterion 7, in a real browser: the twin as `sync.sh` publishes it.

`service/static/release.py` puts the twin under `v/<VERSION>-<sha>/` and a
root `index.html` carrying `<base href="/v/<prefix>/">`. That layout is
staged here into a directory -- the same keys and bytes the bucket gets --
and served by a plain static server standing in for CloudFront, with no
robot routes of its own. The page is pointed at a real robot server, as the
deployed twin is (through the tunnel), and loads at a 390 px phone viewport.

What is checked: the page runs with no page error and no console error;
every asset it fetches from the static origin is answered 200 and comes
from the prefix (none from the root but the page itself); and a second,
older prefix left in the bucket is never touched.

The screenshot is the evidence CLAUDE.md section 7 asks for, at
`$PICAR_SCREENSHOT_DIR` when set.
"""

import functools
import json
import os
import shutil
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import pytest

pytest.importorskip("playwright")

from tests.conftest import REPO_ROOT  # noqa: E402
from tests.test_ui import PHONE, browser, twin_server  # noqa: F401,E402

import sys  # noqa: E402
sys.path.insert(0, str(REPO_ROOT / "service" / "static"))
import release  # noqa: E402

PREFIX = "v/2026.12.0-0123456789ab"
OLD_PREFIX = "v/2026.11.0-ba9876543210"
ASSET_TYPES = {"script", "stylesheet", "image", "manifest", "font", "fetch", "xhr"}


def stage(bucket: Path) -> None:
    """The bucket's keys as release.plan() puts them, without its git check
    (which tests/test_release_version.py covers): the prefix, the root
    objects, the flipped root index.html."""
    assets = release.load_assets()
    for a in assets:
        keys = []
        if a["publish"] in ("versioned", "both"):
            keys.append(f"{PREFIX}/{a['key']}")
            keys.append(f"{OLD_PREFIX}/{a['key']}")
        if a["publish"] in ("root", "both"):
            keys.append(a["key"])
        for key in keys:
            dest = bucket / key
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(REPO_ROOT / a["src"], dest)
    html = (REPO_ROOT / release.TWIN_INDEX_SRC).read_text(encoding="utf-8")
    (bucket / "index.html").write_text(release.root_index(html, PREFIX), encoding="utf-8")
    # Poisoned on purpose: a page that fetched the old prefix would fail loudly.
    (bucket / OLD_PREFIX / "app.js").write_text("throw new Error('old prefix loaded');\n")


class _Bucket(SimpleHTTPRequestHandler):
    """S3 behind CloudFront: a key or a 403 (S3 answers 403 for a missing
    key without ListBucket), `/` is the DefaultRootObject. Requests logged."""

    extensions_map = {**SimpleHTTPRequestHandler.extensions_map,
                      ".js": "application/javascript", ".json": "application/json"}

    def do_GET(self):
        path = urlparse(self.path).path
        self.server.paths.append(path)
        if path == "/":
            self.path = "/index.html"
        target = Path(self.translate_path(self.path))
        if not target.is_file():
            self.send_error(403)
            return
        super().do_GET()

    def log_message(self, *args):
        pass


@pytest.fixture
def bucket_server(tmp_path):
    bucket = tmp_path / "bucket"
    stage(bucket)
    server = ThreadingHTTPServer(("127.0.0.1", 0),
                                 functools.partial(_Bucket, directory=str(bucket)))
    server.paths = []
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}", server
    finally:
        server.shutdown()


def test_the_published_twin_loads_from_its_prefix_at_phone_size(browser, twin_server,
                                                                bucket_server):
    url, server = bucket_server
    context = browser.new_context(viewport=PHONE, legacy_tab=None, first_run=True)
    seed = {"vp_server_url": twin_server, "vp_active_tab": "home"}
    context.add_init_script(
        "(() => { const s = %s; try { for (const k in s) localStorage.setItem(k, s[k]); }"
        " catch (e) {} })();" % json.dumps(seed))
    page = context.new_page()
    errors, console_errors, responses = [], [], []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: console_errors.append((m.text, m.location.get("url", "")))
            if m.type == "error" else None)
    page.on("response", lambda r: responses.append((r.url, r.status, r.request.resource_type)))

    page.goto(url + "/", wait_until="load")
    page.wait_for_function("() => !!document.body.dataset.tab")
    page.wait_for_timeout(1500)

    shots = os.environ.get("PICAR_SCREENSHOT_DIR")
    if shots:
        Path(shots).mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(Path(shots) / "3.310-versioned-twin-390.png"))

    assert errors == [], errors
    # The static origin has no /health (the deployed one routes it to the
    # API): the env banner's probe of it fails silent by design. No brain
    # runs here, so the page's probes of one are refused. Neither is about
    # where the twin's files come from; every error from the static origin
    # but that probe must be absent.
    from_static = [(t, u) for t, u in console_errors
                   if u.startswith(url) and urlparse(u).path != "/health"]
    assert from_static == [], from_static

    ours = [(urlparse(u).path, s, t) for u, s, t in responses if u.startswith(url)]
    assets = [(p, s) for p, s, t in ours if t in ASSET_TYPES and p != "/health"]
    assert len(assets) >= 10, ours          # app.js, strings.js, the modules, the css
    assert all(s == 200 for _, s in assets), [a for a in assets if a[1] != 200]
    assert all(p.startswith(f"/{PREFIX}/") for p, _ in assets), assets
    assert f"/{PREFIX}/app.js" in {p for p, _ in assets}
    # The page itself is the only root object; no request touched the old prefix.
    assert not any(p.startswith(f"/{OLD_PREFIX}/") for p in server.paths)
    assert {p for p in server.paths if not p.startswith("/v/")} <= {"/", "/health"}
    # The base is what the page resolved against.
    assert page.evaluate("document.baseURI") == f"{url}/{PREFIX}/"
    # And it is the twin, connected to the robot: the tab bar rendered.
    assert page.evaluate("document.body.dataset.tab") == "home"
    context.close()
