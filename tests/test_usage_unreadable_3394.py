# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.394: an unreadable fleet `usage.json` is kept, then rebuilt.

Bars are in docs/plans/ros-alignment/3.394-usage-unreadable.md. They run on
3.386's sized, versioned fake bucket through the real walks app."""

import json
import logging
import os

import pytest
from botocore.exceptions import ClientError, ReadTimeoutError

from control import backup_routes as br
from control import fleet_retention as fret
from tests import test_admin_console_3380 as tac
from tests import test_backups_usage_3386 as t86
from tests.test_backups_usage_3386 import cloud, fleet, usage  # noqa: F401 -- fixtures

EVIDENCE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "evaluations", "3394-usage-unreadable")
KEY = fret.usage_key("jetson")


def _kept(s3) -> dict:
    return {k: v["data"] for k, v in s3.objects.items()
            if k.startswith("fleet/jetson/usage.unreadable-")}


def _history(fleet):
    fleet.enrol("jetson")
    for day in range(3):
        fleet.snapshot("jetson", {"recordings/a.bin": b"a", f"recordings/d{day}.bin": b"day %d" % day})
        fleet.step()
    out = fret.run(fleet.s3, t86.tfr.BUCKET, now=fleet.svc[0])
    assert out["usage"] == ["jetson"], out


def _corrupt(fleet, body: bytes):
    fleet.s3.put_object(t86.tfr.BUCKET, KEY, body)


GOOD_DAY = {"bytes": 5, "blobs": 1}
BAD = {
    "not-json": b"{not json at all \xff",
    "not-an-object": b"[1, 2]",
}


def _bad_fields(fleet) -> bytes:
    t = fleet.svc[0]
    d = [fret.today_of(t - 86400.0 * n) for n in (30, 31, 32)]
    return json.dumps({"days": {d[0]: GOOD_DAY, "yesterday": GOOD_DAY, d[1]: "x",
                                d[2]: {"bytes": -1, "blobs": "n"}}, "storage": 7}).encode()


@pytest.mark.parametrize("name", sorted(BAD) + ["bad-fields"])
def test_bar_1_a_corrupt_usage_is_kept_byte_for_byte_and_rebuilt(fleet, caplog, name):
    _history(fleet)
    body = _bad_fields(fleet) if name == "bad-fields" else BAD[name]
    _corrupt(fleet, body)
    good = fret.today_of(fleet.svc[0] - 86400.0 * 30)
    fleet.step()
    with caplog.at_level(logging.WARNING, logger="fleet_retention"):
        out = fret.run(fleet.s3, t86.tfr.BUCKET, now=fleet.svc[0])
    assert out["usage"] == ["jetson"] and out["usage_errors"] == {}, out
    kept = _kept(fleet.s3)
    assert list(kept.values()) == [body], "the copy is not the stored bytes"
    key = next(iter(kept))
    u = json.loads(fleet.s3.objects[KEY]["data"])
    assert u["rebuilt"]["kept"] == key.split("/", 2)[2]
    assert out["usage_rebuilt"] == {"jetson": key}
    assert u["days"], "the rebuild came from the listing"
    warn = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warn) == 1 and "jetson" in warn[0] and key in warn[0], warn
    if name == "bad-fields":
        assert u["days"][good] == GOOD_DAY, "a good stored day is kept"
        assert "yesterday" not in u["days"]
    # The route says so, and the next run keeps saying so without a second copy.
    r = usage(fleet.app)
    assert r.status_code == 200 and r.json()["usage"]["rebuilt"]["kept"] == u["rebuilt"]["kept"]
    fleet.step()
    out = fret.run(fleet.s3, t86.tfr.BUCKET, now=fleet.svc[0])
    assert out["usage"] == ["jetson"] and "usage_rebuilt" not in out or out["usage_rebuilt"] == {}
    assert len(_kept(fleet.s3)) == 1
    assert json.loads(fleet.s3.objects[KEY]["data"])["rebuilt"] == u["rebuilt"]


def test_review_deep_nesting_and_impossible_dates_are_damage_too(fleet):
    _history(fleet)
    for body in (b"[" * 500_000, json.dumps({"days": {"2026-02-30": GOOD_DAY}}).encode()):
        _corrupt(fleet, body)
        fleet.step()
        out = fret.run(fleet.s3, t86.tfr.BUCKET, now=fleet.svc[0])
        assert out["usage"] == ["jetson"] and out["usage_errors"] == {}, out
        assert body in _kept(fleet.s3).values()


def test_review_a_rebuild_that_keeps_failing_keeps_one_copy_and_the_notice_expires(fleet, monkeypatch):
    _history(fleet)
    _corrupt(fleet, BAD["not-json"])
    real = fleet.s3.put_object

    def put(Bucket, Key, Body, **kw):
        if Key == KEY:
            raise _boom("access-denied")
        return real(Bucket, Key, Body, **kw)

    monkeypatch.setattr(fleet.s3, "put_object", put)
    for _ in range(3):
        fleet.step()
        assert fret.run(fleet.s3, t86.tfr.BUCKET, now=fleet.svc[0])["usage_errors"]
    assert len(_kept(fleet.s3)) == 1
    monkeypatch.setattr(fleet.s3, "put_object", real)
    fleet.step()
    fret.run(fleet.s3, t86.tfr.BUCKET, now=fleet.svc[0])
    assert "rebuilt" in json.loads(fleet.s3.objects[KEY]["data"])
    fleet.step(fret.USAGE_DAYS)
    fret.run(fleet.s3, t86.tfr.BUCKET, now=fleet.svc[0])
    assert "rebuilt" not in json.loads(fleet.s3.objects[KEY]["data"])


def _boom(kind):
    if kind == "timeout":
        return ReadTimeoutError(endpoint_url="https://s3.example/x")
    return ClientError({"Error": {"Code": "AccessDenied", "Message": "no"}}, "GetObject")


@pytest.mark.parametrize("kind", ["timeout", "access-denied"])
def test_bar_2_a_transient_read_error_writes_nothing_and_is_named(fleet, monkeypatch, kind):
    _history(fleet)
    before = {k: list(v) for k, v in fleet.s3.versions.items()}
    real = fleet.s3.get_object

    def get(Bucket, Key, VersionId=None):
        if Key == KEY:
            raise _boom(kind)
        return real(Bucket, Key, VersionId)

    monkeypatch.setattr(fleet.s3, "get_object", get)
    fleet.s3.writes.clear()
    out = fret.run(fleet.s3, t86.tfr.BUCKET, now=fleet.svc[0])
    assert "jetson" in out["usage_errors"] and out["usage"] == [], out
    assert not [k for k in fleet.s3.writes if "usage" in k], fleet.s3.writes
    assert _kept(fleet.s3) == {}
    assert fleet.s3.versions[KEY] == before[KEY]


def test_bar_2_a_copy_that_cannot_be_stored_leaves_the_stored_object_alone(fleet, monkeypatch):
    _history(fleet)
    _corrupt(fleet, BAD["not-json"])
    real = fleet.s3.put_object

    def put(Bucket, Key, Body, **kw):
        if "usage" in Key:
            raise _boom("access-denied")
        return real(Bucket, Key, Body, **kw)

    monkeypatch.setattr(fleet.s3, "put_object", put)
    out = fret.run(fleet.s3, t86.tfr.BUCKET, now=fleet.svc[0])
    assert "jetson" in out["usage_errors"], out
    assert fleet.s3.objects[KEY]["data"] == BAD["not-json"] and _kept(fleet.s3) == {}


def test_bar_3_retention_treats_the_kept_copy_as_nothing(fleet):
    _history(fleet)
    _corrupt(fleet, BAD["not-json"])
    fleet.step()
    fret.run(fleet.s3, t86.tfr.BUCKET, now=fleet.svc[0])
    (key, body), = _kept(fleet.s3).items()
    versions = list(fleet.s3.versions[key])
    for _ in range(9):                                  # passes that free and collect
        fleet.step()
        fleet.snapshot("jetson", {"recordings/a.bin": b"a"})
        out = fret.run(fleet.s3, t86.tfr.BUCKET, now=fleet.svc[0])
        assert out["errors"] == {} and out["usage"] == ["jetson"], out
    fret.forget(fleet.s3, t86.tfr.BUCKET, "jetson", ["recordings/a.bin"], now=fleet.svc[0])
    assert fleet.s3.objects[key]["data"] == body and fleet.s3.versions[key] == versions
    # It is no blob: the usage's listing counts blob versions only.
    rows = []
    fret._blob_versions(fleet.s3, t86.tfr.BUCKET, "jetson", rows)
    assert all(len(r[0]) == 64 for r in rows)


# ---------- bar 4 and 5: the route and the tab ----------

sync_api = pytest.importorskip("playwright.sync_api")
browser = tac.browser
live = tac.live


def test_bar_5_the_tab_says_the_usage_was_rebuilt_on_a_phone(monkeypatch, tmp_path, cloud, live, browser):
    d, dates = tac.three_days(monkeypatch, tmp_path, cloud)
    assert fret.run(cloud.s3, t86.BK, now=d.svc[0])["usage"] == ["jetson"]
    cloud.s3.put_object(t86.BK, KEY, BAD["not-json"])
    d.step()
    out = fret.run(cloud.s3, t86.BK, now=d.svc[0])
    assert out["usage"] == ["jetson"] and out["usage_rebuilt"], out
    p = tac.Page(browser, live)
    p.connected()
    page = p.page
    p.card("jetson").locator(".bk-rover-pick").click()
    note = page.locator("#bk-usage .bk-rebuilt")
    sync_api.expect(note).to_have_count(1)
    sync_api.expect(note).to_contain_text("could not be read")
    sync_api.expect(note).to_contain_text("usage.unreadable-")
    wide = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
    assert wide <= 0, f"the page scrolls {wide} px sideways"
    if os.environ.get("BACKUPS_USAGE_EVIDENCE"):
        os.makedirs(EVIDENCE, exist_ok=True)
        page.locator("#bk-rover-panel").screenshot(path=os.path.join(EVIDENCE, "rebuilt-390.png"))
    assert p.errors == []
    p.close()
