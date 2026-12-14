# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.380.L: backup and restore in the Lab console's Backups tab
(control/lab.html, control/backups_lab.js) and the day-contents route
(`GET /metrics/fleet/snapshot-files`, control/fleet_routes.py).

Everything runs through the real walks app (`control/admin_server.py`) on
J's versioned fake S3, with snapshots made by the real uploader
(`tools/jetson/backup.py`) through I's fake cloud. The browser tests serve
that same app from a live uvicorn in this process and drive the page in
Chromium at the 390 px phone viewport: no route is stubbed. The bars are in
docs/plans/ros-alignment/3.380-board-backup.md (step L's bars)."""

import gzip
import io
import json
import os
import threading
import time

import pytest

from control import backup_routes as br
from control import fleet_routes as fr
from tests import test_board_backup_3380 as tbb
from tests import test_board_restore_3380 as tbr
from tests.test_board_restore_3380 import ADMIN, DAY, D0, GIT, put
from tools.jetson import backup as bk

WALKS = tbb.WALKS
PHONE = {"width": 390, "height": 844}
EVIDENCE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "evaluations", "3380-admin-console")
HOSTILE_BOARD = "<img src=x onerror=window.__pwned=1>"
HOSTILE_ERROR = '<script>window.__pwned=2</script><img src=x onerror="window.__pwned=3"><b>bold</b>'


@pytest.fixture
def cloud(monkeypatch):
    """I's restore cloud on J's versioned bucket (forget needs versions)."""
    from tests.test_fleet_retention_3380 import VersionedS3
    monkeypatch.setattr(tbb, "FakeS3", VersionedS3)
    c = tbr.RestoreCloud(monkeypatch)
    yield c
    c.close()


def admin(**extra):
    return {"x-fleet-admin-secret": ADMIN, **extra}


def files_page(cloud, headers=None, **params):
    return cloud.app.get("/metrics/fleet/snapshot-files", params=params,
                         headers=admin() if headers is None else headers)


def stored_manifest(cloud, rover, date) -> list:
    """Every file row of the day's stored manifest, in its order, read
    straight from the bucket."""
    ptr = json.loads(cloud.s3.objects[f"fleet/{rover}/snapshots/{date}.json"]["data"])
    gz = cloud.s3.objects[f"fleet/{rover}/blobs/{ptr['manifest_sha256']}"]["data"]
    rows = [json.loads(ln) for ln in gzip.decompress(gz).splitlines() if ln.strip()]
    return rows[1:]


class Days:
    """A board and a service whose clocks move a day at a time (I's Board)."""

    def __init__(self, monkeypatch, tmp_path, cloud, token=None, name="board"):
        self.svc, self.board = [D0], [time.time()]
        monkeypatch.setattr(br, "utc_now", lambda: self.svc[0])
        self.base, self.cloud, self.token = str(tmp_path / name), cloud, token or cloud.token
        self.specs = [f"recordings={self.base}/recordings", f"maps={self.base}/maps"]

    def write(self, rel, data):
        put(os.path.join(self.base, rel), data, int((self.board[0] - 3600) * 1e9), 0o644)

    def run(self):
        b = bk.Backup("jetson-board", [bk.Root(s) for s in self.specs], os.path.join(self.base, "state"),
                      self.cloud.url, self.token, rate_bps=0, git=lambda wt: GIT,
                      clock=lambda: self.board[0])
        b.run(once=True)
        b.ledger.db.close()

    def step(self):
        self.svc[0] += DAY
        self.board[0] += DAY

    def date(self):
        return time.strftime("%Y-%m-%d", time.gmtime(self.svc[0]))


def three_days(monkeypatch, tmp_path, cloud) -> tuple:
    """The Jetson's board over three days: 30 files, then 5 changed and 5
    added a day. Answers (the Days, the dates oldest first)."""
    d = Days(monkeypatch, tmp_path, cloud)
    for i in range(30):
        d.write(f"recordings/m{i % 3}/f{i:02d}.bin", f"file {i} day 0".encode() * (i + 1))
    d.run()
    dates = [d.date()]
    for day in (1, 2):
        d.step()
        for i in range(5):
            d.write(f"recordings/m0/f{i * 3:02d}.bin", f"file {i} day {day}".encode())
            d.write(f"maps/v{day}/g{i}.db", f"map {i} day {day}".encode())
        d.run()
        dates.append(d.date())
    return d, dates


def hostile_status(cloud):
    """The Jetson's status post carrying markup in its free text (K's note:
    a rover's `board` and `last_error` reach the owner's list unescaped)."""
    counts = {s: {"files": 0, "bytes": 0} for s in fr.STATES}
    counts["pending"] = {"files": 3, "bytes": 3 * 1024 * 1024}
    counts["rejected"] = {"files": 1, "bytes": 7}
    body = {"board": HOSTILE_BOARD, "at": D0, "counts": counts, "last_ok": D0 - 60,
            "last_error": HOSTILE_ERROR, "snapshot": {"at": D0, "date": "2027-01-04", "error": None}}
    r = cloud.app.post("/metrics/board-backup/status", json=body, headers={"x-rover-token": cloud.token})
    assert r.status_code == 200, r.text


# ---------- bar 3: the day-contents route ----------

def test_bar_3_every_page_of_a_10000_entry_manifest_gives_each_entry_once_in_order(
        monkeypatch, tmp_path, cloud):
    d = Days(monkeypatch, tmp_path, cloud)
    for i in range(10_000):                  # one content, stored once: the manifest has 10,000 rows
        d.write(f"recordings/d{i % 40:02d}/e{i:05d}.bin", b"the same bytes")
    d.run()
    date = d.date()
    rows = stored_manifest(cloud, "jetson", date)
    assert len(rows) == 10_000
    got, sha, offset, pages = [], None, 0, 0
    while offset is not None:
        r = files_page(cloud, rover="jetson", date=date, offset=offset, limit=500)
        assert r.status_code == 200, r.text
        page = r.json()
        assert len(page["entries"]) <= 500 and page["offset"] == offset
        assert sha in (None, page["manifest_sha256"])
        sha = page["manifest_sha256"]
        got += page["entries"]
        offset, pages = page["next"], pages + 1
    assert pages == 20
    assert [e["path"] for e in got] == [r[0] for r in rows]
    assert [(e["size"], e["mtime_ns"], e["mode"], e["archived"]) for e in got] == \
        [(r[2], r[3], r[4], len(r) == 6) for r in rows]
    assert sha == json.loads(cloud.s3.objects[f"fleet/jetson/snapshots/{date}.json"]["data"])["manifest_sha256"]
    # By prefix: exactly the rows under it, in order, paged the same way.
    want = [r[0] for r in rows if r[0].startswith("recordings/d07/")]
    seen, offset = [], 0
    while offset is not None:
        page = files_page(cloud, rover="jetson", date=date, prefix="recordings/d07/", offset=offset,
                          limit=100).json()
        seen += [e["path"] for e in page["entries"]]
        offset = page["next"]
    assert seen == want and len(want) == 250


def _store_manifest(cloud, rover, date, rows) -> str:
    """A hand-made manifest and its pointer, written straight to the bucket."""
    out = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=out, mtime=0) as gz:
        gz.write(json.dumps({"format": br.MANIFEST_FORMAT, "git": None,
                             "unsent": {"files": 0, "bytes": 0}}).encode() + b"\n")
        for row in rows:
            gz.write(json.dumps(row).encode() + b"\n")
    data = out.getvalue()
    sha = tbr.sha(data)
    cloud.s3.objects[f"fleet/{rover}/blobs/{sha}"] = {"sha": sha, "size": len(data), "b64": "", "data": data}
    ptr = {"date": date, "manifest_sha256": sha, "manifest_size": len(data), "files": len(rows),
           "bytes": sum(r[2] for r in rows), "archived": sum(len(r) == 6 for r in rows),
           "unsent": {"files": 0, "bytes": 0}, "git": None, "received_at": D0}
    cloud.s3.objects[f"fleet/{rover}/snapshots/{date}.json"] = {
        "sha": "", "size": 0, "b64": "", "data": json.dumps(ptr).encode()}
    return sha


def test_bar_3_a_page_of_500_longest_paths_is_under_1_mb_and_archived_filters(cloud):
    long = ["recordings/" + "/".join([f"{i:05d}" + "a" * 160] * 3)[:500 - len("recordings/")]
            for i in range(600)]
    assert all(len(p.encode()) == 500 for p in long)
    rows = [[p, "0" * 64, 2 ** 40, 2 ** 62, 0o7777] + (["archived"] if i % 3 == 0 else [])
            for i, p in enumerate(long)]
    _store_manifest(cloud, "jetson", "2027-01-01", rows)
    r = files_page(cloud, rover="jetson", date="2027-01-01", limit=500)
    assert r.status_code == 200 and len(r.json()["entries"]) == 500 and r.json()["next"] == 500
    assert len(r.content) < 1024 * 1024, len(r.content)
    arch = files_page(cloud, rover="jetson", date="2027-01-01", archived="true", limit=500).json()
    assert [e["path"] for e in arch["entries"]] == [p for i, p in enumerate(long) if i % 3 == 0]
    assert all(e["archived"] for e in arch["entries"]) and arch["next"] is None


def test_bar_3_the_contents_route_refuses_what_it_should(monkeypatch, tmp_path, cloud):
    d = Days(monkeypatch, tmp_path, cloud)
    d.write("recordings/a/b.bin", b"x")
    d.run()
    date = d.date()
    ok = dict(rover="jetson", date=date)
    assert files_page(cloud, **ok).status_code == 200
    assert files_page(cloud, headers={}, **ok).status_code == 401
    assert files_page(cloud, headers={"x-rover-token": cloud.token}, **ok).status_code == 401
    assert files_page(cloud, headers={"x-app-secret": WALKS}, **ok).status_code == 401
    assert files_page(cloud, headers={"x-fleet-admin-secret": WALKS}, **ok).status_code == 401
    assert files_page(cloud, headers={"x-fleet-admin-secret": cloud.token}, **ok).status_code == 401
    # A neighbour's rover id by a rover token (the orchestrator's condition, 2026-12-14).
    neighbour = fr.enrol(fr.registry_for(cloud.store), "r2")
    assert files_page(cloud, headers={"x-rover-token": neighbour}, **ok).status_code == 401
    assert files_page(cloud, headers={"x-rover-token": cloud.token}, rover="r2", date=date).status_code == 401
    # A path-traversal prefix filters this rover's own manifest and reads no other key:
    # no stored path can start with it, so it answers no entries.
    gets = []
    real_get = cloud.s3.get_object
    monkeypatch.setattr(cloud.s3, "get_object", lambda **kw: (gets.append(kw["Key"]), real_get(**kw))[1])
    for bad_prefix in ("../", "../r2/", "/etc/", "recordings/../../r2/blobs/"):
        r = files_page(cloud, prefix=bad_prefix, **ok)
        assert r.status_code == 200 and r.json()["entries"] == [] and r.json()["next"] is None, bad_prefix
    assert gets and all(k.startswith("fleet/jetson/") for k in gets), gets
    for bad in ({"rover": "Jet son"}, {"rover": "tokens"}, {"rover": ""}, {"date": "2027-1-4"},
                {"date": "../x"}, {"limit": 0}, {"limit": 501}, {"offset": -1}, {"limit": "x"}):
        r = files_page(cloud, **{**ok, **bad})
        assert r.status_code == 422, (bad, r.status_code, r.text)
    assert files_page(cloud, rover="jetson", date="2026-01-01").status_code == 404
    # A stored manifest whose deflate data is damaged: 503 with a reason, never a 500 (review of L).
    good = gzip.compress(b'{"format":1,"git":null,"unsent":{"files":0,"bytes":0}}\n["recordings/a/b",'
                         + b'"' + b"0" * 64 + b'",1,1,420]\n' * 50, mtime=0)
    bad = good[:12] + bytes(b ^ 0x5A for b in good[12:-8]) + good[-8:]
    sha = tbr.sha(bad)
    cloud.s3.objects[f"fleet/jetson/blobs/{sha}"] = {"sha": sha, "size": len(bad), "b64": "", "data": bad}
    cloud.s3.objects["fleet/jetson/snapshots/2026-02-02.json"] = {"sha": "", "size": 0, "b64": "", "data": json.dumps(
        {"date": "2026-02-02", "manifest_sha256": sha, "manifest_size": len(bad)}).encode()}
    r = files_page(cloud, rover="jetson", date="2026-02-02")
    assert r.status_code == 503 and "gzip" in r.json()["detail"], r.text
    assert files_page(cloud, rover="nobody", date=date).status_code == 404
    from tests.test_serverless_routes import app_routes
    assert ("GET", "/metrics/fleet/snapshot-files") in set(app_routes(cloud.app.app))


# ---------- the browser: the real app on a live server ----------

sync_api = pytest.importorskip("playwright.sync_api")


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


@pytest.fixture
def live(cloud):
    """The cloud's own walks app, served over HTTP for the browser."""
    import uvicorn
    server = uvicorn.Server(uvicorn.Config(cloud.app.app, host="127.0.0.1", port=0, log_level="warning",
                                           lifespan="off"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    deadline = time.monotonic() + 15
    while not server.started:
        assert time.monotonic() < deadline, "the live server did not start"
        time.sleep(0.02)
    port = server.servers[0].sockets[0].getsockname()[1]
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    t.join(10)


class Page:
    """The Lab page on the Backups tab, every request it sends recorded."""

    def __init__(self, browser, url, walks_secret=None):
        self.context = browser.new_context(viewport=PHONE)
        if walks_secret:
            self.context.add_init_script(
                '(() => { try { localStorage.setItem("vp_admin_secret", %s); } catch (e) {} })();'
                % json.dumps(walks_secret))
        self.page = self.context.new_page()
        self.requests, self.errors = [], []
        self.page.on("request", lambda r: self.requests.append(
            {"method": r.method, "url": r.url, "headers": dict(r.headers)}))
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.page.on("dialog", lambda d: (self.errors.append("dialog: " + d.message), d.dismiss()))
        self.url = url
        self.page.goto(url + "/lab#backups", wait_until="load")

    def connect(self, secret=ADMIN):
        self.page.fill("#bk-admin", secret)
        self.page.click("#bk-connect")

    def connected(self):
        self.connect()
        sync_api.expect(self.page.locator("#bk-status")).to_contain_text("Connected")

    def fleet_calls(self):
        return [r for r in self.requests if "/metrics/fleet" in r["url"] or "/metrics/board-backup" in r["url"]]

    def writes(self):
        return [(r["method"], r["url"].split("?")[0].rsplit("/", 1)[-1]) for r in self.fleet_calls()
                if r["method"] != "GET"]

    def card(self, rover):
        return self.page.locator(f'.bk-rover[data-rover="{rover}"]')

    def close(self):
        self.context.close()


def no_fetch_and_only_confirmed_writes(p, allowed=()):
    """Bar 4's second half: no fetch route, and no write but those named."""
    assert not [r for r in p.requests if r["url"].split("?")[0].endswith("/fetch")]
    assert sorted(p.writes()) == sorted(allowed), p.writes()


def test_bar_1_the_fleet_lists_every_rover_and_shows_its_free_text_as_text(
        monkeypatch, tmp_path, cloud, live, browser):
    three_days(monkeypatch, tmp_path, cloud)
    hostile_status(cloud)
    reg = fr.registry_for(cloud.store)
    fr.enrol(reg, "r2")
    fr.revoke(reg, "r2")
    fr.enrol(reg, "r3")
    p = Page(browser, live)
    p.connected()
    page = p.page
    sync_api.expect(page.locator(".bk-rover")).to_have_count(3)
    j = p.card("jetson")
    sync_api.expect(j.locator(".bk-badge")).to_have_text("active")
    sync_api.expect(j).to_contain_text("2027-01-06")              # the last snapshot's date
    sync_api.expect(j).to_contain_text("3 files, 3.0 MB")          # pending
    sync_api.expect(j).to_contain_text("1 file, 7 B")              # rejected
    sync_api.expect(j.locator(".bk-kv", has_text="Board")).to_contain_text(HOSTILE_BOARD)
    sync_api.expect(j.locator(".bk-kv", has_text="Last error")).to_contain_text(HOSTILE_ERROR)
    sync_api.expect(p.card("r2").locator(".bk-badge")).to_contain_text("revoked")
    sync_api.expect(p.card("r3").locator(".bk-badge")).to_have_text("enrolled, never posted")
    # The markup is text: no element was made from it and nothing ran.
    assert page.locator("#panel-backups img, #panel-backups script, #panel-backups b").count() == 0
    page.wait_for_timeout(300)
    assert page.evaluate("window.__pwned === undefined")
    assert p.errors == []
    no_fetch_and_only_confirmed_writes(p)
    p.close()


def test_bar_2_and_4_days_contents_and_the_restore_command(monkeypatch, tmp_path, cloud, live, browser):
    d, dates = three_days(monkeypatch, tmp_path, cloud)
    # An unreadable day: listed, never offered.
    cloud.s3.objects["fleet/jetson/snapshots/2027-01-01.json"] = {"sha": "", "size": 0, "b64": "",
                                                                  "data": b"not json"}
    p = Page(browser, live)
    p.connected()
    page = p.page
    p.card("jetson").locator(".bk-rover-pick").click()
    days = page.locator("#bk-days .bk-day")
    sync_api.expect(days).to_have_count(4)
    picks = page.locator("#bk-days .bk-day-pick")
    assert picks.all_text_contents() == dates                     # oldest first, the bad one not a button
    sync_api.expect(days.nth(0)).to_contain_text("30 files")
    sync_api.expect(days.nth(2)).to_contain_text("40 files")
    sync_api.expect(days.nth(2)).to_contain_text("git " + GIT[:9])
    sync_api.expect(page.locator("#bk-days .bk-unreadable")).to_contain_text("2027-01-01")
    sync_api.expect(page.locator("#bk-days .bk-unreadable")).to_contain_text("no restore offered")
    picks.nth(1).click()
    cmd = page.locator("#bk-cmd")
    sync_api.expect(cmd).to_have_text(f"sudo python3 -m tools.jetson.restore --snapshot {dates[1]}")
    page.check("#bk-opt-archived")
    sync_api.expect(cmd).to_have_text(f"sudo python3 -m tools.jetson.restore --snapshot {dates[1]} --archived")
    page.fill("#bk-opt-to", "/tmp/restore check")
    sync_api.expect(cmd).to_have_text(
        f"python3 -m tools.jetson.restore --snapshot {dates[1]} --to '/tmp/restore check' --archived")
    page.fill("#bk-opt-to", "/tmp/it's")
    sync_api.expect(cmd).to_have_text(
        f"python3 -m tools.jetson.restore --snapshot {dates[1]} --to '/tmp/it'\\''s' --archived")
    page.fill("#bk-opt-to", "-check")                             # never read as an option
    sync_api.expect(cmd).to_have_text(
        f"python3 -m tools.jetson.restore --snapshot {dates[1]} --to ./-check --archived")
    page.fill("#bk-opt-to", "")
    page.uncheck("#bk-opt-archived")
    page.check("#bk-opt-other")
    sync_api.expect(cmd).to_have_text(
        f"sudo python3 -m tools.jetson.restore --snapshot {dates[1]} --admin --rover jetson")
    # The day's files: every path of that day's manifest, with More.
    want = [r[0] for r in stored_manifest(cloud, "jetson", dates[1])]
    sync_api.expect(page.locator("#bk-files-stats")).to_contain_text(f"of {len(want)} files")
    assert page.locator(".bk-file-path").all_text_contents() == want
    page.fill("#bk-prefix", "maps/")
    sync_api.expect(page.locator(".bk-file-path")).to_have_count(5)
    assert page.locator(".bk-file-path").all_text_contents() == [w for w in want if w.startswith("maps/")]
    picks.nth(2).click()
    sync_api.expect(page.locator("#bk-day-title")).to_have_text(f"jetson, {dates[2]}")
    sync_api.expect(cmd).to_contain_text(f"--snapshot {dates[2]}")
    assert p.errors == []
    no_fetch_and_only_confirmed_writes(p)
    p.close()


def test_bar_4_more_pages_through_a_day_larger_than_one_page(monkeypatch, tmp_path, cloud, live, browser):
    d = Days(monkeypatch, tmp_path, cloud)
    for i in range(450):
        d.write(f"recordings/x/e{i:04d}.bin", b"same")
    d.run()
    p = Page(browser, live)
    p.connected()
    page = p.page
    p.card("jetson").locator(".bk-rover-pick").click()
    page.locator("#bk-days .bk-day-pick").first.click()
    sync_api.expect(page.locator(".bk-file-path")).to_have_count(200)
    sync_api.expect(page.locator("#bk-more")).to_be_visible()
    page.type("#bk-prefix", "r", delay=0)                       # More is gone while a new filter waits
    sync_api.expect(page.locator("#bk-more")).to_be_hidden()
    page.fill("#bk-prefix", "")
    sync_api.expect(page.locator("#bk-more")).to_be_visible()
    page.click("#bk-more")
    sync_api.expect(page.locator(".bk-file-path")).to_have_count(400)
    page.click("#bk-more")
    sync_api.expect(page.locator(".bk-file-path")).to_have_count(450)
    sync_api.expect(page.locator("#bk-more")).to_be_hidden()
    assert page.locator(".bk-file-path").all_text_contents() == \
        [r[0] for r in stored_manifest(cloud, "jetson", d.date())]
    # Review of L: a filter typed and deleted while a read is out never leaves "Loading…".
    real, slow = fr.snapshot_files, [1]

    def slow_once(*a, **k):
        if slow:
            slow.pop()
            time.sleep(1.0)
        return real(*a, **k)

    monkeypatch.setattr(fr, "snapshot_files", slow_once)
    page.locator("#bk-days .bk-day-pick").first.click()
    sync_api.expect(page.locator("#bk-files")).to_contain_text("Loading")
    page.type("#bk-prefix", "r", delay=0)
    page.press("#bk-prefix", "Backspace")
    sync_api.expect(page.locator(".bk-file-path")).to_have_count(200)
    sync_api.expect(page.locator("#bk-more")).to_be_visible()
    p.close()


def test_bar_5_enrol_shows_the_token_once_and_revoke_needs_the_id_typed(
        monkeypatch, tmp_path, cloud, live, browser):
    three_days(monkeypatch, tmp_path, cloud)
    p = Page(browser, live)
    p.connected()
    page = p.page
    page.fill("#bk-enrol-rover", "rover-2")
    page.click("#bk-enrol")
    token = page.locator("#bk-token-value")
    sync_api.expect(page.locator("#bk-token")).to_be_visible()
    value = token.text_content()
    assert fr.rover_for_token(fr.registry_for(cloud.store), value) == "rover-2"
    page.click("#bk-token-done")
    sync_api.expect(page.locator("#bk-token")).to_be_hidden()
    sync_api.expect(p.card("rover-2")).to_be_visible()
    html = page.content()
    assert value not in html
    assert value not in page.evaluate("JSON.stringify(Object.assign({}, localStorage, sessionStorage))")
    # Re-enrolling an active rover: the id typed exactly, a wrong one sends nothing.
    page.fill("#bk-enrol-rover", "jetson")
    page.click("#bk-enrol")
    sync_api.expect(page.locator("#bk-typed")).to_be_visible()
    page.fill("#bk-typed-input", "jetso")
    sync_api.expect(page.locator("#bk-typed-ok")).to_be_disabled()
    page.press("#bk-typed-input", "Enter")
    page.click("#bk-typed-cancel")
    assert p.writes() == [("POST", "enrol")]
    # Revoke the Jetson: a mistyped id sends nothing; the exact id revokes it.
    p.card("jetson").locator(".bk-rover-pick").click()
    page.click("#bk-revoke")
    page.fill("#bk-typed-input", "Jetson")
    sync_api.expect(page.locator("#bk-typed-ok")).to_be_disabled()
    page.click("#bk-typed-cancel")
    assert ("POST", "revoke") not in p.writes()
    page.click("#bk-revoke")
    page.fill("#bk-typed-input", "jetson")
    page.click("#bk-typed-ok")
    sync_api.expect(p.card("jetson").locator(".bk-badge")).to_contain_text("revoked")
    sync_api.expect(page.locator("#bk-revoke")).to_be_disabled()
    later = cloud.app.post("/metrics/board-backup/status", json={}, headers={"x-rover-token": cloud.token})
    assert later.status_code == 401, later.text
    assert sorted(p.writes()) == [("POST", "enrol"), ("POST", "revoke")]
    no_fetch_and_only_confirmed_writes(p, [("POST", "enrol"), ("POST", "revoke")])
    assert p.errors == []
    p.close()


def test_bar_6_forget_asks_a_dry_run_then_the_typed_rover_and_path(
        monkeypatch, tmp_path, cloud, live, browser):
    d, dates = three_days(monkeypatch, tmp_path, cloud)
    gone = "recordings/m1"
    before = {date: [r[0] for r in stored_manifest(cloud, "jetson", date)] for date in dates}
    assert all(any(x.startswith(gone + "/") for x in v) for v in before.values())
    p = Page(browser, live)
    p.connected()
    page = p.page
    p.card("jetson").locator(".bk-rover-pick").click()
    page.locator("#bk-days .bk-day-pick").nth(2).click()
    sync_api.expect(page.locator(".bk-file-path").first).to_be_visible()
    # A path from the list fills Forget; a directory is typed.
    page.locator(".bk-file-path", has_text="recordings/m1/").first.click()
    assert page.input_value("#bk-forget-path").startswith(gone + "/")
    page.fill("#bk-forget-path", gone + "/")
    page.click("#bk-forget")
    sync_api.expect(page.locator("#bk-typed")).to_be_visible()
    body = page.locator("#bk-typed-body")
    sync_api.expect(body).to_contain_text("10 files")
    sync_api.expect(body).to_contain_text("3 kept snapshots")
    assert p.writes() == [("POST", "forget")]                      # the dry run
    dry = [r for r in p.fleet_calls() if r["method"] == "POST"]
    assert len(dry) == 1
    words = f"jetson {gone}/"
    page.fill("#bk-typed-input", f"jetson {gone}")                 # not exactly
    sync_api.expect(page.locator("#bk-typed-ok")).to_be_disabled()
    page.click("#bk-typed-cancel")
    sync_api.expect(page.locator("#bk-forget-status")).to_have_text("Nothing forgotten.")
    assert p.writes() == [("POST", "forget")]
    assert {date: [r[0] for r in stored_manifest(cloud, "jetson", date)] for date in dates} == before
    page.click("#bk-forget")
    page.fill("#bk-typed-input", words)
    page.click("#bk-typed-ok")
    sync_api.expect(page.locator("#bk-forget-status")).to_contain_text("Forgot 10 files", timeout=20_000)
    for date in dates:
        assert [r[0] for r in stored_manifest(cloud, "jetson", date)] == \
            [x for x in before[date] if not x.startswith(gone + "/")]
    sync_api.expect(page.locator("#bk-day-title")).to_have_text(f"jetson, {dates[2]}")
    shown = page.locator(".bk-file-path").all_text_contents()
    assert shown == [x for x in before[dates[2]] if not x.startswith(gone + "/")]
    no_fetch_and_only_confirmed_writes(p, [("POST", "forget")] * 3)
    assert p.errors == []
    p.close()


def test_bar_7_the_admin_secret_stays_in_the_page_and_its_own_header(
        monkeypatch, tmp_path, cloud, live, browser):
    three_days(monkeypatch, tmp_path, cloud)
    p = Page(browser, live, walks_secret=WALKS)
    page = p.page
    # The walks secret typed here is refused before anything is sent.
    sync_api.expect(page.locator("#conn-status")).to_contain_text("Connected", timeout=10_000)
    p.connect(WALKS)
    sync_api.expect(page.locator("#bk-status")).to_contain_text("walks secret")
    assert p.fleet_calls() == []
    p.connect("not-the-admin-secret-at-all")
    sync_api.expect(page.locator("#bk-status")).to_contain_text("refused")
    p.connected()
    p.card("jetson").locator(".bk-rover-pick").click()
    page.locator("#bk-days .bk-day-pick").first.click()
    sync_api.expect(page.locator(".bk-file-path").first).to_be_visible()
    stored = page.evaluate("JSON.stringify([Object.assign({}, localStorage), Object.assign({}, sessionStorage),"
                           " document.cookie])")
    assert ADMIN not in stored
    assert all(ADMIN not in r["url"] for r in p.requests)
    for r in p.requests:
        h = r["headers"]
        assert h.get("x-app-secret") != ADMIN
        assert h.get("x-fleet-admin-secret") != WALKS
        if "/metrics/fleet" in r["url"]:
            assert "x-app-secret" not in h
    sent = [r for r in p.fleet_calls() if r["headers"].get("x-fleet-admin-secret") == ADMIN]
    assert len(sent) >= 3
    # A reload forgets it: the field is empty and nothing fleet is asked for.
    n = len(p.fleet_calls())
    page.reload(wait_until="load")
    page.wait_for_timeout(500)
    assert page.input_value("#bk-admin") == ""
    sync_api.expect(page.locator("#bk-fleet")).to_contain_text("Enter the admin secret")
    assert len(p.fleet_calls()) == n
    assert p.errors == []
    p.close()


def test_bar_8_the_backups_tab_fits_a_phone(monkeypatch, tmp_path, cloud, live, browser):
    three_days(monkeypatch, tmp_path, cloud)
    hostile_status(cloud)
    reg = fr.registry_for(cloud.store)
    fr.enrol(reg, "r2")
    fr.revoke(reg, "r2")
    fr.enrol(reg, "r3")
    p = Page(browser, live)
    p.connected()
    page = p.page
    p.card("jetson").locator(".bk-rover-pick").click()
    page.locator("#bk-days .bk-day-pick").nth(2).click()
    page.fill("#bk-opt-to", "/tmp/a-rather-long-directory-name-for-checking-a-restore")
    sync_api.expect(page.locator(".bk-file-path").first).to_be_visible()
    wide = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
    assert wide <= 0, f"the page scrolls {wide} px sideways"
    tabs = page.evaluate("Array.from(document.querySelectorAll('.tab')).map(t => t.getBoundingClientRect().right)")
    assert max(tabs) <= PHONE["width"]
    if os.environ.get("ADMIN_CONSOLE_EVIDENCE"):
        os.makedirs(EVIDENCE, exist_ok=True)
        page.screenshot(path=os.path.join(EVIDENCE, "backups-390.png"), full_page=True)
    p.close()


def test_a_record_the_list_could_not_read_is_not_shown_revoked_and_enrol_asks(
        monkeypatch, tmp_path, cloud, live, browser):
    """Review of L: a throttled or damaged record read showed an active rover
    as revoked, and enrolling it skipped the typed confirmation; a status
    post with a time no Date can hold blanked the whole list."""
    three_days(monkeypatch, tmp_path, cloud)
    counts = {s: {"files": 0, "bytes": 0} for s in fr.STATES}
    r = cloud.app.post("/metrics/board-backup/status", headers={"x-rover-token": cloud.token}, json={
        "board": "b", "at": 1e20, "counts": counts, "last_ok": 1e20, "last_error": None, "snapshot": {}})
    assert r.status_code == 200, r.text
    cloud.s3.objects["fleet/rovers/jetson.json"] = {"sha": "", "size": 0, "b64": "", "data": b"{damaged"}
    p = Page(browser, live)
    p.connected()
    page = p.page
    j = p.card("jetson")
    sync_api.expect(j.locator(".bk-badge")).to_have_text("not read")
    sync_api.expect(j.locator(".bk-kv", has_text="Last sent")).to_contain_text("100000000000000000000")
    j.locator(".bk-rover-pick").click()
    sync_api.expect(page.locator("#bk-revoke")).to_be_enabled()
    page.fill("#bk-enrol-rover", "jetson")
    page.click("#bk-enrol")
    sync_api.expect(page.locator("#bk-typed")).to_be_visible()
    sync_api.expect(page.locator("#bk-typed-body")).to_contain_text("could not read jetson")
    page.click("#bk-typed-cancel")
    assert p.writes() == []
    assert p.errors == []
    p.close()


def test_a_secret_tried_twice_keeps_the_one_that_worked(monkeypatch, tmp_path, cloud, live, browser):
    """Review of L, both reviewers: Enter then Use with a new secret, the
    first list slow, put the old secret back when the first answered stale,
    so every later call went out with a secret the service had rotated away."""
    three_days(monkeypatch, tmp_path, cloud)
    p = Page(browser, live)
    p.connected()
    page = p.page
    new = "the-rotated-admin-secret-3380-L"
    monkeypatch.setenv(fr.ADMIN_ENV, new)
    real, calls, first_done = fr.fleet_list, [], threading.Event()

    def slow_first(*a, **k):
        calls.append(1)
        if len(calls) == 1:
            time.sleep(1.5)
            try:
                return real(*a, **k)
            finally:
                first_done.set()
        return real(*a, **k)

    monkeypatch.setattr(fr, "fleet_list", slow_first)
    page.fill("#bk-admin", new)
    with page.expect_response("**/metrics/fleet/rovers", timeout=20_000):
        page.press("#bk-admin", "Enter")
        page.click("#bk-connect")
    assert first_done.wait(20)
    sync_api.expect(page.locator("#bk-status")).to_contain_text("Connected")
    page.wait_for_load_state("networkidle")                      # both Use lists answered
    n = len(p.requests)
    with page.expect_response("**/metrics/fleet/rovers") as resp:
        page.click("#bk-refresh")
    assert resp.value.status == 200
    sent = [r["headers"].get("x-fleet-admin-secret") for r in p.requests[n:] if "/metrics/fleet" in r["url"]]
    assert sent == [new], sent
    sync_api.expect(page.locator("#bk-status")).not_to_contain_text("refused")
    assert p.errors == []
    p.close()


def test_revoke_is_off_once_a_refresh_no_longer_lists_the_rover(monkeypatch, tmp_path, cloud, live, browser):
    three_days(monkeypatch, tmp_path, cloud)
    p = Page(browser, live)
    p.connected()
    page = p.page
    p.card("jetson").locator(".bk-rover-pick").click()
    sync_api.expect(page.locator("#bk-revoke")).to_be_enabled()
    for k in [k for k in cloud.s3.objects if k.startswith("fleet/rovers/")]:
        del cloud.s3.objects[k]
    page.click("#bk-refresh")
    sync_api.expect(page.locator("#bk-fleet")).to_contain_text("No rover is enrolled yet")
    sync_api.expect(page.locator("#bk-revoke")).to_be_disabled()
    p.close()


def test_a_status_the_list_did_not_read_is_never_never_posted_and_revoked_stays_revoked(
        monkeypatch, tmp_path, cloud, live, browser):
    """Reviews of L: a status read that failed, or a row cut by the list's
    budget, read as "enrolled, never posted"; and a cut row of a revoked
    rover must still read revoked, with Revoke off."""
    three_days(monkeypatch, tmp_path, cloud)
    reg = fr.registry_for(cloud.store)
    fr.enrol(reg, "r2")
    fr.revoke(reg, "r2")
    real = fr.fleet_row

    def cut(registry, rover, deadline=None):
        row = real(registry, rover, deadline)
        if rover == "jetson":                      # the status read failed
            row.update(status=None, pending=None, rejected=None)
            row["errors"]["status"] = "unreadable fleet/jetson/status.json: ValueError"
        if rover == "r2":                          # cut after the status read: revoked is still known
            row["unread"] = True
            row["errors"]["budget"] = "the list's time ran out before retention"
        return row

    monkeypatch.setattr(fr, "fleet_row", cut)
    p = Page(browser, live)
    p.connected()
    page = p.page
    sync_api.expect(p.card("jetson").locator(".bk-badge")).to_have_text("status not read")
    sync_api.expect(p.card("r2").locator(".bk-badge")).to_contain_text("revoked")
    p.card("r2").locator(".bk-rover-pick").click()
    sync_api.expect(page.locator("#bk-revoke")).to_be_disabled()
    assert p.errors == []
    p.close()


def test_a_refresh_pressed_during_a_use_waits_and_goes_out_with_the_new_secret(
        monkeypatch, tmp_path, cloud, live, browser):
    """Review of L: Use with a new secret, then Refresh before it answered:
    the Refresh went out with the rotated-away secret and the accepted one
    was dropped. Fleet reads now run one at a time."""
    three_days(monkeypatch, tmp_path, cloud)
    p = Page(browser, live)
    p.connected()
    page = p.page
    new = "the-rotated-admin-secret-3380-L2"
    monkeypatch.setenv(fr.ADMIN_ENV, new)
    real, calls, first_done = fr.fleet_list, [], threading.Event()

    def slow_first(*a, **k):
        calls.append(1)
        if len(calls) == 1:
            time.sleep(1.5)
            try:
                return real(*a, **k)
            finally:
                first_done.set()
        return real(*a, **k)

    monkeypatch.setattr(fr, "fleet_list", slow_first)
    page.fill("#bk-admin", new)
    n0 = len(p.requests)
    page.click("#bk-connect")
    page.click("#bk-refresh")                                    # waits for the Use
    assert first_done.wait(20)
    sync_api.expect(page.locator("#bk-status")).to_contain_text("Connected")
    page.wait_for_load_state("networkidle")
    sent = [r["headers"].get("x-fleet-admin-secret") for r in p.requests[n0:] if "/metrics/fleet" in r["url"]]
    assert sent == [new, new], sent
    sync_api.expect(page.locator("#bk-status")).not_to_contain_text("refused")
    n = len(p.requests)
    with page.expect_response("**/metrics/fleet/rovers") as resp:
        page.click("#bk-refresh")
    assert resp.value.status == 200
    sent = [r["headers"].get("x-fleet-admin-secret") for r in p.requests[n:] if "/metrics/fleet" in r["url"]]
    assert sent == [new], sent
    assert p.errors == []
    p.close()


@pytest.mark.timing
def test_a_fleet_read_that_never_answers_frees_the_tab(monkeypatch, tmp_path, cloud, live, browser):
    """Reviews of L: with fleet reads one at a time and no deadline, one
    stalled list held every later Use and Refresh until a reload."""
    three_days(monkeypatch, tmp_path, cloud)
    real, calls, release = fr.fleet_list, [], threading.Event()

    def hang_first(*a, **k):
        calls.append(1)
        if len(calls) == 1:
            release.wait(30)               # held until the test ends, never a fixed sleep
        return real(*a, **k)

    monkeypatch.setattr(fr, "fleet_list", hang_first)
    context = browser.new_context(viewport=PHONE)
    context.add_init_script("window.BACKUPS_API_TIMEOUT_MS = 2000;")
    page = context.new_page()
    page.goto(live + "/lab#backups", wait_until="load")
    try:
        page.fill("#bk-admin", ADMIN)
        page.click("#bk-connect")
        sync_api.expect(page.locator("#bk-error")).to_contain_text("no answer within 2 s", timeout=5000)
        page.click("#bk-connect")
        sync_api.expect(page.locator("#bk-status")).to_contain_text("Connected", timeout=5000)
        sync_api.expect(page.locator(".bk-rover")).to_have_count(1)
    finally:
        release.set()
        context.close()


@pytest.mark.timing
def test_an_enrol_that_runs_out_says_to_enrol_again_and_the_warning_stays(
        monkeypatch, tmp_path, cloud, live, browser):
    """Reviews of L: an enrol past the deadline may have run, revoking the old
    token behind a new one nobody saw; the page said only "refresh to see",
    and a later read erased the warning."""
    three_days(monkeypatch, tmp_path, cloud)
    real, release, done = fr.enrol, threading.Event(), threading.Event()

    def slow(*a, **k):
        release.wait(30)
        try:
            return real(*a, **k)
        finally:
            done.set()

    monkeypatch.setattr(fr, "enrol", slow)
    context = browser.new_context(viewport=PHONE)
    context.add_init_script("window.BACKUPS_API_TIMEOUT_MS = 2000;")
    page = context.new_page()
    page.goto(live + "/lab#backups", wait_until="load")
    page.fill("#bk-admin", ADMIN)
    page.click("#bk-connect")
    sync_api.expect(page.locator("#bk-status")).to_contain_text("Connected")
    try:
        page.fill("#bk-enrol-rover", "rover-9")
        page.click("#bk-enrol")
        warning = page.locator("#bk-warn")
        sync_api.expect(warning).to_contain_text("Enrol rover-9 again to get a token", timeout=5000)
        sync_api.expect(page.locator("#bk-token")).to_be_hidden()
        # A read never clears it; the next write does.
        page.click("#bk-refresh")
        sync_api.expect(page.locator(".bk-rover")).to_have_count(1)
        page.wait_for_load_state("networkidle")
        sync_api.expect(warning).to_contain_text("Enrol rover-9 again")
    finally:
        release.set()
    assert done.wait(10)
    # Another write does not clear it; the same write succeeding does.
    page.fill("#bk-enrol-rover", "rover-10")
    page.click("#bk-enrol")
    sync_api.expect(page.locator("#bk-token")).to_be_visible()
    page.click("#bk-token-done")
    sync_api.expect(warning).to_contain_text("Enrol rover-9 again")
    page.fill("#bk-enrol-rover", "rover-9")
    page.click("#bk-enrol")
    sync_api.expect(page.locator("#bk-typed-body")).to_contain_text("may have run unseen")
    page.fill("#bk-typed-input", "rover-9")
    page.click("#bk-typed-ok")
    sync_api.expect(page.locator("#bk-token")).to_be_visible()
    page.click("#bk-token-done")
    sync_api.expect(warning).to_be_hidden()
    context.close()



def test_a_forget_the_gateway_cut_off_warns_where_it_stays_seen(monkeypatch, tmp_path, cloud, live, browser):
    """Review of L: a gateway's 504 on a forget read as a plain failure, though
    the forget may have run; the warning must sit outside the day panel."""
    three_days(monkeypatch, tmp_path, cloud)
    p = Page(browser, live)
    p.connected()
    page = p.page
    p.card("jetson").locator(".bk-rover-pick").click()
    page.locator("#bk-days .bk-day-pick").nth(2).click()
    sync_api.expect(page.locator(".bk-file-path").first).to_be_visible()

    def gateway(route):
        if json.loads(route.request.post_data or "{}").get("dry_run"):
            return route.continue_()
        route.fulfill(status=504, content_type="application/json", body='{"message":"Endpoint request timed out"}')

    page.route("**/metrics/fleet/forget", gateway)                 # the gateway answering first
    page.fill("#bk-forget-path", "recordings/m1/")
    page.click("#bk-forget")
    page.fill("#bk-typed-input", "jetson recordings/m1/")
    page.click("#bk-typed-ok")
    sync_api.expect(page.locator("#bk-warn")).to_contain_text("may have run")
    sync_api.expect(page.locator("#bk-warn")).to_be_visible()
    page.click("#bk-refresh")
    page.wait_for_load_state("networkidle")
    sync_api.expect(page.locator("#bk-warn")).to_contain_text("may have run")
    # The forget did finish elsewhere; a dry run that then counts nothing
    # never clears the warning (an unreadable manifest counts nothing too).
    r = cloud.app.post("/metrics/fleet/forget", json={"rover": "jetson", "paths": ["recordings/m1/"]},
                       headers=admin())
    assert r.status_code == 200 and r.json()["files"] == 10, r.text
    page.click("#bk-forget")
    sync_api.expect(page.locator("#bk-forget-status")).to_contain_text("Nothing to forget")
    sync_api.expect(page.locator("#bk-warn")).to_contain_text("may have run")
    assert p.errors == []
    p.close()



def test_a_cut_answer_or_a_500_on_a_write_warns_and_dismiss_clears(monkeypatch, tmp_path, cloud, live, browser):
    """Review of L, both reviewers: a 200 whose body was cut read as an enrol
    that worked, with an empty token; a 500 after a partial revoke read as a
    revoke that did not run."""
    three_days(monkeypatch, tmp_path, cloud)
    p = Page(browser, live)
    p.connected()
    page = p.page
    page.route("**/metrics/fleet/enrol", lambda r: r.fulfill(
        status=200, content_type="application/json", body='{"rover": "rover-7", "tok'))
    page.route("**/metrics/fleet/revoke", lambda r: r.fulfill(
        status=500, content_type="application/json", body='{"message": "Internal Server Error"}'))
    page.fill("#bk-enrol-rover", "rover-7")
    page.click("#bk-enrol")
    warning = page.locator("#bk-warn")
    sync_api.expect(warning).to_contain_text("The enrol of rover-7 may have run (the answer could not be read)")
    sync_api.expect(page.locator("#bk-token")).to_be_hidden()
    p.card("jetson").locator(".bk-rover-pick").click()
    page.click("#bk-revoke")
    page.fill("#bk-typed-input", "jetson")
    page.click("#bk-typed-ok")
    sync_api.expect(warning).to_contain_text("The revoke of jetson may have run (HTTP 500)")
    sync_api.expect(warning).to_contain_text("The enrol of rover-7")
    # Each warning has its own Dismiss.
    page.locator('.bk-warn-item[data-key="revoke:jetson"] button').click()
    sync_api.expect(warning).not_to_contain_text("The revoke of jetson")
    sync_api.expect(warning).to_contain_text("The enrol of rover-7")
    # A `null` answer to a write is no answer either.
    page.unroute("**/metrics/fleet/enrol")
    page.route("**/metrics/fleet/enrol", lambda r: r.fulfill(status=200, content_type="application/json", body="null"))
    page.fill("#bk-enrol-rover", "rover-8")
    page.click("#bk-enrol")
    sync_api.expect(warning).to_contain_text("The enrol of rover-8 may have run (the answer could not be read)")
    for key in ("enrol:rover-7", "enrol:rover-8"):
        page.locator(f'.bk-warn-item[data-key="{key}"] button').click()
    sync_api.expect(warning).to_be_hidden()
    # The service's own 503 that stored nothing is a plain failure, no warning.
    p.card("jetson").locator(".bk-rover-pick").click()
    page.locator("#bk-days .bk-day-pick").first.click()

    def scan_ran_out(route):
        if json.loads(route.request.post_data or "{}").get("dry_run"):
            return route.continue_()
        route.fulfill(status=503, content_type="application/json", body=json.dumps(
            {"detail": "could not forget in time: the scan passed 12.0 s; nothing was stored"}))

    page.route("**/metrics/fleet/forget", scan_ran_out)
    page.fill("#bk-forget-path", "recordings/m1/")
    page.click("#bk-forget")
    page.fill("#bk-typed-input", "jetson recordings/m1/")
    page.click("#bk-typed-ok")
    sync_api.expect(page.locator("#bk-forget-status")).to_contain_text("nothing was stored")
    sync_api.expect(warning).to_be_hidden()
    assert p.errors == []
    p.close()
