# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.386: the Backups tab's daily volume, S3 storage and per-root totals.

The retention pass (control/fleet_retention.py) writes each rover's
`usage.json` from the blob listing it already reads; two admin routes
(control/fleet_routes.py) serve it and a day's totals by root; the Lab
console (control/backups_lab.js) shows both. The bars are in
docs/plans/ros-alignment/3.386-backups-tab-usage.md. Everything runs on
3.380.J's versioned fake S3, given sizes and storage classes here, through
the real walks app; bars 1, 4 and 8 drive the board's own uploader
(tools/jetson/backup.py) over HTTP."""

import datetime as dt
import hashlib
import json
import os
import time

import pytest

from control import backup_routes as br
from control import fleet_retention as fret
from control import fleet_routes as fr
from tests import test_admin_console_3380 as tac
from tests import test_board_backup_3380 as tbb
from tests import test_board_restore_3380 as tbr
from tests import test_fleet_retention_3380 as tfr

DAY = 86400.0
BK = "bk"                                           # the fake cloud's bucket
EVIDENCE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "evaluations", "3386-backups-usage")


class SizedS3(tfr.VersionedS3):
    """J's versioned bucket, whose version listing also carries each
    version's Size and StorageClass, as S3's does. `classes[key]` sets a
    key's class (S3's lifecycle moves it; the default is STANDARD)."""

    def __init__(self):
        super().__init__()
        self.classes = {}

    def list_object_versions(self, Bucket, Prefix, MaxKeys=1000, KeyMarker=None, VersionIdMarker=None):
        out = super().list_object_versions(Bucket, Prefix, MaxKeys, KeyMarker, VersionIdMarker)
        for e in out["Versions"]:
            v = [v for v in self.versions[e["Key"]] if v["id"] == e["VersionId"]][0]
            e["Size"] = v["obj"]["size"]
            e["StorageClass"] = self.classes.get(e["Key"], "STANDARD")
        return out


def date_of(t: float) -> str:
    return dt.datetime.fromtimestamp(t, tz=dt.timezone.utc).date().isoformat()


def reference_days(s3, rover) -> dict:
    """Bytes stored a UTC day, counted straight from the bucket's versions."""
    out = {}
    for key, vs in s3.versions.items():
        if key.startswith(f"fleet/{rover}/blobs/"):
            for v in vs:
                if v["obj"] is not None:
                    d = date_of(v["at"])
                    out[d] = out.get(d, 0) + v["obj"]["size"]
    return out


def reference_storage(s3, rover, named: set) -> dict:
    """Bar 3's count, made apart from the code: current blobs named or not,
    every other stored version noncurrent, bytes by class."""
    out = {"named": 0, "unnamed": 0, "noncurrent": 0, "classes": {}, "all": 0}
    for key, vs in s3.versions.items():
        if not key.startswith(f"fleet/{rover}/blobs/"):
            continue
        sha = key.rsplit("/", 1)[-1]
        for i, v in enumerate(vs):
            if v["obj"] is None:
                continue
            size = v["obj"]["size"]
            out["all"] += size
            cls = s3.classes.get(key, "STANDARD")
            out["classes"][cls] = out["classes"].get(cls, 0) + size
            if i == len(vs) - 1:
                out["named" if sha in named else "unnamed"] += size
            else:
                out["noncurrent"] += size
    return out


def admin():
    """The admin secret of whichever harness set it (I's cloud or J's fleet)."""
    return {fr.ADMIN_HEADER: os.environ[fr.ADMIN_ENV]}


@pytest.fixture
def cloud(monkeypatch):
    """I's restore cloud on the sized, versioned bucket."""
    monkeypatch.setattr(tbb, "FakeS3", SizedS3)
    c = tbr.RestoreCloud(monkeypatch)
    yield c
    c.close()


@pytest.fixture
def fleet(monkeypatch):
    """J's fleet harness (blobs and snapshots through the routes, no board)
    on the sized bucket."""
    monkeypatch.setattr(tfr, "VersionedS3", SizedS3)
    f = tfr.Fleet(monkeypatch)
    real = f.blob

    def blob(rover, data):
        # The service answers `have` for a blob it holds: no board stores
        # one twice (3.380's design), so neither does this harness.
        sha = tfr._sha(data)
        return sha if f.s3.held(br.blob_key(rover, sha)) else real(rover, data)

    f.blob = blob
    return f


def usage(client, rover="jetson", headers=None):
    return client.get("/metrics/fleet/usage", params={"rover": rover},
                      headers=admin() if headers is None else headers)


def summary(client, date, rover="jetson", headers=None):
    return client.get("/metrics/fleet/snapshot-summary", params={"rover": rover, "date": date},
                      headers=admin() if headers is None else headers)


# ---------- bar 1: the 12-15 re-send ----------

RESENDS = 20


def resend_days(monkeypatch, tmp_path, cloud) -> tuple:
    """The board over three service days: a few files on day 0; on day 1 one
    file grown and sent again 20 times; one small file on day 2. Answers
    (the Days, the dates, the 20 versions' bytes)."""
    d = tac.Days(monkeypatch, tmp_path, cloud)
    for i in range(4):
        d.write(f"recordings/m0/f{i}.bin", b"day zero %d " % i * 200)
    d.write("maps/home/map.db", b"map " * 500)
    d.run()
    dates = [d.date()]
    d.step()
    grown = []
    for i in range(RESENDS):
        data = b"".join(b'{"t": %d, "cpu": 0.5}\n' % n for n in range(2000 * (i + 1)))
        grown.append(data)
        d.board[0] += 120                              # two minutes a pass on the board's clock
        tbr.put(os.path.join(d.base, "recordings/hw/hw-open.jsonl"), data,
                int((d.board[0] - 60) * 1e9))
        d.run()
    dates.append(d.date())
    d.step()
    d.write("recordings/m1/late.bin", b"late")
    d.run()
    dates.append(d.date())
    return d, dates, grown


def test_bar_1_a_file_sent_again_20_times_in_a_day_shows_as_that_days_volume(monkeypatch, tmp_path, cloud):
    d, dates, grown = resend_days(monkeypatch, tmp_path, cloud)
    for data in grown:                                 # each version reached S3 as its own blob
        assert cloud.s3.held(br.blob_key("jetson", hashlib.sha256(data).hexdigest()))
    out = fret.run(cloud.s3, BK, now=d.svc[0])
    assert out["passed"] == ["jetson"] and out["usage"] == ["jetson"], out
    r = usage(cloud.app)
    assert r.status_code == 200, r.text
    days = r.json()["usage"]["days"]
    ref = reference_days(cloud.s3, "jetson")
    assert {k: v["bytes"] for k, v in days.items()} == ref
    assert days[dates[1]]["bytes"] >= sum(len(g) for g in grown)
    assert days[dates[1]]["blobs"] >= RESENDS
    assert days[dates[0]]["bytes"] < sum(len(g) for g in grown) / 10
    assert days[dates[2]]["bytes"] < sum(len(g) for g in grown) / 10
    # Recorded for the section's Log.
    print(f"\nbar 1: {dates[1]} {days[dates[1]]['bytes']} bytes in {days[dates[1]]['blobs']} blobs; "
          f"20 versions {sum(len(g) for g in grown)} bytes; the largest {len(grown[-1])}; "
          f"{dates[0]} {days[dates[0]]['bytes']}; {dates[2]} {days[dates[2]]['bytes']}")


# ---------- bar 2: the volume outlives the freeing ----------

def test_bar_2_a_days_volume_outlives_the_freeing_and_the_noncurrent_expiry(fleet):
    fleet.enrol("jetson")
    orphan = b"o" * 50_000
    sha = fleet.blob("jetson", orphan)                 # never named by a snapshot
    day0 = fleet.today()
    key = br.blob_key("jetson", sha)
    seen, freed_on, expired_on = [], None, None
    for n in range(62):
        fleet.snapshot("jetson", {"recordings/a.bin": b"a"})
        out = fret.run(fleet.s3, tfr.BUCKET, now=fleet.svc[0])
        assert out["usage"] == ["jetson"], out
        u = json.loads(fleet.s3.objects[fret.usage_key("jetson")]["data"])
        if freed_on is None and not fleet.s3.held(key):
            freed_on = n
        if n == 20:                                    # the bucket's 90-day rule, simulated
            for v in list(fleet.s3.versions[key]):
                if v["obj"] is not None:
                    fleet.s3.delete_object(tfr.BUCKET, key, v["id"])
            expired_on = n
            assert reference_days(fleet.s3, "jetson").get(day0, 0) < len(orphan)
        if n < fret.USAGE_DAYS:
            seen.append(u["days"][day0]["bytes"])
        else:
            assert day0 not in u["days"]               # past 60 days: dropped
        assert all(fret.dt.date.fromisoformat(fleet.today()).toordinal()
                   - fret.dt.date.fromisoformat(k).toordinal() < fret.USAGE_DAYS for k in u["days"])
        fleet.step()
    assert freed_on is not None and freed_on >= fret.GRACE_DAYS, freed_on
    assert expired_on == 20
    assert seen[0] >= len(orphan)
    assert seen == [seen[0]] * len(seen), "day 0's bytes fell"


# ---------- bar 3: storage ----------

def test_bar_3_storage_named_unnamed_noncurrent_and_classes_match_the_bucket(fleet):
    fleet.enrol("jetson")
    files = {"recordings/a.bin": b"A" * 70_000, "maps/m.db": b"M" * 30_000}
    fleet.snapshot("jetson", files)
    old = fleet.blob("jetson", b"O" * 40_000)          # unnamed: freed after 7 days
    fleet.s3.classes[br.blob_key("jetson", old)] = "GLACIER_IR"
    a_key = br.blob_key("jetson", tfr._sha(files["recordings/a.bin"]))
    fleet.s3.classes[a_key] = "GLACIER_IR"
    for _ in range(8):
        fleet.step()
        fleet.snapshot("jetson", files)
    new = fleet.blob("jetson", b"N" * 9_000)           # since the newest snapshot: the next may name it
    out = fret.run(fleet.s3, tfr.BUCKET, now=fleet.svc[0])
    assert out["passed"] == ["jetson"] and out["usage"] == ["jetson"]
    assert not fleet.s3.held(br.blob_key("jetson", old))   # freed by this pass: noncurrent now
    body = usage(fleet.app).json()["usage"]
    ref = reference_storage(fleet.s3, "jetson", fleet.named("jetson"))
    st, sp = body["storage"], body["split"]
    assert sp["named"]["bytes"] == ref["named"]
    assert sp["unnamed"]["bytes"] == ref["unnamed"] == 9_000
    assert sp["unnamed_new"]["bytes"] == 9_000 and sp["unnamed_new"]["blobs"] == 1
    assert st["noncurrent"]["bytes"] == ref["noncurrent"] == 40_000
    assert st["current"]["bytes"] == ref["named"] + ref["unnamed"]
    assert st["classes"] == ref["classes"]
    assert st["classes"]["GLACIER_IR"] == 110_000
    assert sp["named"]["bytes"] + sp["unnamed"]["bytes"] + st["noncurrent"]["bytes"] == ref["all"]
    assert sum(st["classes"].values()) == ref["all"]
    assert body["grace_days"] == fret.GRACE_DAYS and sp["at"] == fleet.svc[0]
    # A second run the same date refreshes from a listing of its own and
    # keeps the pass's split with its time.
    fleet.svc[0] += 3600
    out = fret.run(fleet.s3, tfr.BUCKET, now=fleet.svc[0])
    assert out["passed"] == [] and out["usage"] == ["jetson"]
    again = usage(fleet.app).json()["usage"]
    assert again["split"] == sp and again["at"] == fleet.svc[0]
    assert again["storage"] == st


# ---------- bar 4: totals by root, and the change ----------

def reference_summary(cloud, rover, date, prev) -> dict:
    """Per root and in total, from the stored manifests (not the route)."""
    cur = tac.stored_manifest(cloud, rover, date)
    old = {r[0]: r for r in tac.stored_manifest(cloud, rover, prev)} if prev else None
    roots = {}

    def root(p):
        return roots.setdefault(p.split("/", 1)[0], {
            "files": 0, "bytes": 0, "archived": 0, "archived_bytes": 0,
            **{k: (0 if old is not None else None) for k in fr.SUMMARY_CHANGE}})

    for row in cur:
        r = root(row[0])
        r["files"] += 1
        r["bytes"] += row[2]
        if len(row) == 6:
            r["archived"] += 1
            r["archived_bytes"] += row[2]
        if old is not None:
            o = old.pop(row[0], None)
            if o is None:
                r["added"] += 1
                r["added_bytes"] += row[2]
            else:
                r["bytes_before"] += o[2]
                if o[1] != row[1]:
                    r["changed"] += 1
                    r["changed_bytes"] += row[2]
    for p, o in (old or {}).items():
        r = root(p)
        r["removed"] += 1
        r["removed_bytes"] += o[2]
        r["bytes_before"] += o[2]
    return roots


def four_days(monkeypatch, tmp_path, cloud) -> tuple:
    d, dates = tac.three_days(monkeypatch, tmp_path, cloud)
    d.step()
    for i in (1, 4, 7):
        os.remove(os.path.join(d.base, f"recordings/m1/f{i:02d}.bin"))
    d.run()
    dates.append(d.date())
    return d, dates


def test_bar_4_each_days_totals_by_root_and_change_match_the_manifests(monkeypatch, tmp_path, cloud):
    d, dates = four_days(monkeypatch, tmp_path, cloud)
    for i, date in enumerate(dates):
        r = summary(cloud.app, date)
        assert r.status_code == 200, r.text
        body = r.json()
        prev = dates[i - 1] if i else None
        ref = reference_summary(cloud, "jetson", date, prev)
        got = {x["root"]: {k: v for k, v in x.items() if k != "root"} for x in body["roots"]}
        assert got == ref, (date, got, ref)
        for k in fr.SUMMARY_BASE:
            assert body["total"][k] == sum(v[k] for v in ref.values())
        if prev is None:
            assert body["previous"] is None
            assert all(body["total"][k] is None for k in fr.SUMMARY_CHANGE)
        else:
            assert body["previous"]["date"] == prev
            for k in fr.SUMMARY_CHANGE:
                assert body["total"][k] == sum(v[k] for v in ref.values())
    # What the fixture did, read back from the route.
    by = lambda date: {x["root"]: x for x in summary(cloud.app, date).json()["roots"]}
    assert by(dates[1])["recordings"]["changed"] == 5 and by(dates[1])["maps"]["added"] == 5
    assert by(dates[3])["recordings"]["removed"] == 3
    assert by(dates[3])["recordings"]["bytes"] - by(dates[3])["recordings"]["bytes_before"] \
        == -by(dates[3])["recordings"]["removed_bytes"]


def test_bar_4_a_day_before_that_cannot_be_read_is_named_and_the_day_still_answers(
        monkeypatch, tmp_path, cloud):
    d, dates = tac.three_days(monkeypatch, tmp_path, cloud)
    cloud.s3.objects[f"fleet/jetson/snapshots/{dates[1]}.json"] = {"sha": "", "size": 0, "b64": "",
                                                                   "data": b"not json"}
    body = summary(cloud.app, dates[2]).json()
    assert body["previous"]["date"] == dates[1] and body["previous_error"]
    assert body["total"]["files"] == 40 and body["total"]["added"] is None


# ---------- bar 5: the routes refuse what they should ----------

def test_bar_5_the_routes_are_the_admins_alone(monkeypatch, tmp_path, cloud):
    d, dates = tac.three_days(monkeypatch, tmp_path, cloud)
    fret.run(cloud.s3, BK, now=d.svc[0])
    other = fr.enrol(fr.registry_for(cloud.store), "r2")
    for call in (lambda h: usage(cloud.app, headers=h), lambda h: summary(cloud.app, dates[0], headers=h)):
        assert call({}).status_code == 401
        assert call({"x-rover-token": cloud.token}).status_code == 401
        assert call({"x-rover-token": other}).status_code == 401
        assert call({"x-app-secret": tbb.WALKS}).status_code == 401
        assert call({fr.ADMIN_HEADER: tbr.ADMIN + "x"}).status_code == 401
        assert call(admin()).status_code == 200
    for bad in ("", "Bad!", "a" * 40, "tokens"):
        assert usage(cloud.app, rover=bad).status_code == 422, bad
        assert summary(cloud.app, dates[0], rover=bad).status_code == 422, bad
    for bad in ("", "2027-1-4", "2027-01-04x", "../x"):
        assert summary(cloud.app, bad).status_code == 422, bad
    assert summary(cloud.app, "2026-01-01").status_code == 404
    assert usage(cloud.app, rover="r2").json() == {"rover": "r2", "usage": None}
    from tests.test_serverless_routes import app_routes
    routes = set(app_routes(cloud.app.app))
    assert ("GET", "/metrics/fleet/usage") in routes and ("GET", "/metrics/fleet/snapshot-summary") in routes


# ---------- bar 6: retention unchanged ----------

def _history(fleet):
    fleet.enrol("jetson")
    fleet.blob("jetson", b"o" * 1000)
    for day in range(40):
        fleet.snapshot("jetson", {"recordings/a.bin": b"a", f"recordings/d{day}.bin": b"day %d" % day})
        fleet.step()


def _bucket_state(s3) -> dict:
    return {k: [(v["at"], None if v["obj"] is None else v["obj"]["sha"]) for v in vs]
            for k, vs in s3.versions.items()
            if k.startswith("fleet/jetson/") and not k.endswith("/" + fret.USAGE)}


def test_bar_6_a_usage_that_fails_leaves_retention_as_it_was(monkeypatch):
    with monkeypatch.context() as m:
        a = tfr.Fleet(m)
        _history(a)
        m.setattr(fret, "write_usage", lambda *x, **k: (_ for _ in ()).throw(RuntimeError("no usage")))
        m.setattr(fret, "refresh_usage", lambda *x, **k: (_ for _ in ()).throw(RuntimeError("no usage")))
        out_a = fret.run(a.s3, tfr.BUCKET, now=a.svc[0])
        state_a = a.s3.objects[f"fleet/jetson/{fret.STATE}"]["data"]
        bucket_a = _bucket_state(a.s3)
    assert out_a["usage_errors"] == {"jetson": "RuntimeError: no usage"}
    with monkeypatch.context() as m:
        b = tfr.Fleet(m)
        _history(b)
        real = fret.pass_rover
        m.setattr(fret, "pass_rover", lambda *x, **k: real(*x, **dict(k, usage=None)))
        m.setattr(fret, "refresh_usage", lambda *x, **k: None)
        out_b = fret.run(b.s3, tfr.BUCKET, now=b.svc[0])
        state_b = b.s3.objects[f"fleet/jetson/{fret.STATE}"]["data"]
        bucket_b = _bucket_state(b.s3)
    assert out_a["passed"] == out_b["passed"] == ["jetson"] and out_a["errors"] == out_b["errors"] == {}
    assert json.loads(state_a) == json.loads(state_b)
    assert json.loads(state_a)["freed"] >= 1
    assert bucket_a == bucket_b


# ---------- bar 7: cost ----------

def test_bar_7_a_run_lists_no_more_than_before_and_none_past_its_budget(fleet, monkeypatch):
    rovers = sorted(f"r{i}" for i in range(100))
    for r in rovers:
        fleet.enrol(r)
        fleet.blob(r, b"x %s" % r.encode())
        fleet.snapshot(r, {"recordings/a.bin": r.encode()})
    in_passes, real = [0], fret.pass_rover

    def counted(*a, **k):
        before = fleet.s3.version_lists
        try:
            return real(*a, **k)
        finally:
            in_passes[0] += fleet.s3.version_lists - before

    monkeypatch.setattr(fret, "pass_rover", counted)
    before = fleet.s3.version_lists
    out = fret.run(fleet.s3, tfr.BUCKET, now=fleet.svc[0])
    assert sorted(out["passed"]) == rovers and sorted(out["usage"]) == rovers
    assert fleet.s3.version_lists - before == in_passes[0]     # the usage read the passes' listings
    # The same date again: every rover refreshed, one listing each.
    fleet.svc[0] += 3600
    before = fleet.s3.version_lists
    out = fret.run(fleet.s3, tfr.BUCKET, now=fleet.svc[0])
    assert out["passed"] == [] and sorted(out["usage"]) == rovers
    assert fleet.s3.version_lists - before == 100
    # No budget: nothing listed, every rover left.
    before = fleet.s3.version_lists
    out = fret.run(fleet.s3, tfr.BUCKET, now=fleet.svc[0], budget_s=-1)
    assert out["usage"] == [] and out["usage_left"] == 100
    assert fleet.s3.version_lists == before


# ---------- bar 9: time ----------

def test_bar_9_a_10000_file_day_against_a_10000_file_day_answers_in_time(fleet):
    fleet.enrol("jetson")
    day0 = {f"recordings/m{i % 40}/f{i:05d}.bin": b"%d" % i for i in range(10_000)}
    fleet.snapshot("jetson", day0)
    fleet.step()
    day1 = dict(day0)
    for i in range(0, 10_000, 10):
        day1[f"recordings/m{i % 40}/f{i:05d}.bin"] = b"changed %d" % i
    for i in range(500):
        day1.pop(f"recordings/m{(i * 7) % 40}/f{i * 7:05d}.bin", None)
        day1[f"logs/new{i}.gz"] = b"log %d" % i
    fleet.snapshot("jetson", day1)
    t = time.monotonic()
    r = summary(fleet.app, fleet.today())
    took = time.monotonic() - t
    assert r.status_code == 200, r.text
    tot = r.json()["total"]
    assert tot["files"] == len(day1) and tot["added"] == 500
    print(f"\nbar 9: {took:.2f} s for {len(day1)} files against {len(day0)}")
    assert took < 5.0, took


# ---------- bar 8: the tab at 390 px ----------

sync_api = pytest.importorskip("playwright.sync_api")
browser = tac.browser                                  # 3.380.L's browser and live server
live = tac.live


def test_bar_8_the_tab_shows_the_resend_day_and_each_roots_change_on_a_phone(
        monkeypatch, tmp_path, cloud, live, browser):
    d, dates, grown = resend_days(monkeypatch, tmp_path, cloud)
    d.step()
    os.remove(os.path.join(d.base, "recordings/m0/f1.bin"))
    d.write("maps/home/map.db", b"map v2 " * 600)
    d.run()
    dates.append(d.date())
    assert fret.run(cloud.s3, BK, now=d.svc[0])["usage"] == ["jetson"]
    want = json.loads(cloud.s3.objects[fret.usage_key("jetson")]["data"])["days"]
    p = tac.Page(browser, live)
    p.connected()
    page = p.page
    p.card("jetson").locator(".bk-rover-pick").click()
    vols = page.locator("#bk-usage .bk-vol")
    sync_api.expect(vols).to_have_count(30)
    assert vols.nth(0).get_attribute("data-date") == dates[-1]      # newest first, ending today
    top = page.locator("#bk-usage .bk-vol-max")
    sync_api.expect(top).to_have_count(1)
    assert top.get_attribute("data-date") == dates[1]                # the re-send day
    sync_api.expect(top.locator(".bk-vol-bytes")).to_have_text("9.8 MB")
    assert 9.75 * 2**20 <= want[dates[1]]["bytes"] < 9.85 * 2**20
    widths = page.locator("#bk-usage .bk-vol-bar").evaluate_all("bs => bs.map(b => b.getBoundingClientRect().width)")
    assert widths.index(max(widths)) == [v.get_attribute("data-date") for v in vols.all()].index(dates[1])
    assert sorted(widths)[-2] < max(widths) / 5
    sync_api.expect(page.locator("#bk-usage")).to_contain_text("In S3 now")
    sync_api.expect(page.locator("#bk-usage")).to_contain_text("Named by kept days")
    sync_api.expect(page.locator("#bk-usage")).to_contain_text("S3 Standard")
    # The last day: by root, with its change from the day before.
    page.locator("#bk-days .bk-day-pick").last.click()
    roots = page.locator("#bk-roots .bk-root")
    sync_api.expect(roots).to_have_count(3)                          # maps, recordings, all
    rec = page.locator('#bk-roots .bk-root[data-root="recordings"]')
    sync_api.expect(rec.locator(".bk-root-change")).to_contain_text("0 added, 0 changed, 1 removed")
    maps = page.locator('#bk-roots .bk-root[data-root="maps"]')
    sync_api.expect(maps.locator(".bk-root-change")).to_contain_text("0 added, 1 changed, 0 removed, +")
    sync_api.expect(page.locator("#bk-roots-stats")).to_contain_text(f"Change against {dates[2]}")
    # The first day says it has none to compare.
    page.locator("#bk-days .bk-day-pick").first.click()
    sync_api.expect(page.locator("#bk-roots-stats")).to_contain_text("The first kept day")
    sync_api.expect(page.locator("#bk-roots .bk-root-change")).to_have_count(0)
    page.locator("#bk-days .bk-day-pick").last.click()
    sync_api.expect(rec.locator(".bk-root-change")).to_be_visible()
    wide = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
    assert wide <= 0, f"the page scrolls {wide} px sideways"
    if os.environ.get("BACKUPS_USAGE_EVIDENCE"):
        os.makedirs(EVIDENCE, exist_ok=True)
        page.locator("#bk-rover-panel").screenshot(path=os.path.join(EVIDENCE, "rover-usage-390.png"))
        page.locator("#bk-day-panel").screenshot(path=os.path.join(EVIDENCE, "day-roots-390.png"))
    assert p.errors == []
    tac.no_fetch_and_only_confirmed_writes(p)
    p.close()


# ---------- review of 3.386 ----------

def test_review_a_cut_short_day_before_is_named_and_the_day_still_answers(monkeypatch, tmp_path, cloud):
    d, dates = tac.three_days(monkeypatch, tmp_path, cloud)
    ptr = json.loads(cloud.s3.objects[f"fleet/jetson/snapshots/{dates[1]}.json"]["data"])
    key = br.blob_key("jetson", ptr["manifest_sha256"])
    gz = cloud.s3.objects[key]["data"]
    real = fret.read_manifest
    # The day before's manifest passes its hash check but its gzip ends
    # early: the rows fail only once they are read.
    monkeypatch.setattr(fret, "read_manifest", lambda c, b, r, s: gz[:len(gz) // 2]
                        if s == ptr["manifest_sha256"] else real(c, b, r, s))
    r = summary(cloud.app, dates[2])
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["previous"]["date"] == dates[1] and "cut short" in body["previous_error"]
    assert body["total"]["files"] == 40 and body["total"]["added"] is None


def test_review_a_pass_that_fails_after_its_deletes_counts_them_as_gone(fleet, monkeypatch):
    fleet.enrol("jetson")
    fleet.snapshot("jetson", {"recordings/a.bin": b"A" * 1000})
    old = fleet.blob("jetson", b"O" * 40_000)
    for _ in range(8):
        fleet.step()
        fleet.snapshot("jetson", {"recordings/a.bin": b"A" * 1000})
    real, calls = fret._delete, []

    def fourth_fails(client, bucket, objects):
        calls.append(len(objects))
        if len(calls) == 4:                            # pointers, erasures, marks, then the marks' cleanup
            raise fret.Unreadable("refused")
        return real(client, bucket, objects)

    monkeypatch.setattr(fret, "_delete", fourth_fails)
    out = fret.run(fleet.s3, tfr.BUCKET, now=fleet.svc[0])
    assert out["errors"] and out["usage"] == ["jetson"], out
    assert not fleet.s3.held(br.blob_key("jetson", old))
    st = usage(fleet.app).json()["usage"]["storage"]
    assert st["noncurrent"]["bytes"] == 40_000
    assert st["current"]["bytes"] == reference_storage(fleet.s3, "jetson", fleet.named("jetson"))["named"]
