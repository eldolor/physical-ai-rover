# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.380.J, criteria 12 and 15: retention keeps the last 30 days, the first
of each of the last 12 months and the newest, and frees only what no kept
snapshot names; forget erases a mission from every snapshot of a rover and
keeps it out. The bars are in docs/plans/ros-alignment/3.380-board-backup.md
(step J's bars). Run against the real walks app on H's fake S3, given
object versions and ages here, with a fake service clock
(`backup_routes.utc_now`); 15.1-15.3 drive the board's own uploader over
HTTP (F's harness)."""

import calendar
import datetime as dt
import gzip
import hashlib
import importlib.util
import itertools
import json
import sys
import time
import types

import pytest
import yaml
from fastapi.testclient import TestClient

from control import backup_routes as br
from control import fleet_retention as fret
from control import fleet_routes as fr
from control.walk_store import S3WalkStore
from tests import test_board_backup_3380 as tbb
from tests.conftest import REPO_ROOT

DAY = 86400.0
D0 = calendar.timegm((2027, 1, 4, 12, 0, 0))       # the service's clock, noon UTC
BUCKET = "bk"
ADMIN = "the-owners-fleet-admin-secret-3380"


# ---------- the bucket, with versions and ages ----------

class _Objects(dict):
    """`FakeS3.objects`, which records a version for every write and a
    delete marker for every pop, as a versioned bucket does."""

    def __init__(self, owner):
        super().__init__()
        self.owner = owner

    def __setitem__(self, key, value):
        super().__setitem__(key, value)
        self.owner._version(key, value)

    def pop(self, key, *default):
        if key in self:
            self.owner._version(key, None)
        return super().pop(key, *default)


class VersionedS3(tbb.FakeS3):
    """H's fake bucket plus versions, delete markers, LastModified on the
    service clock, list_object_versions and delete_objects. `writes` keeps
    every key written or deleted, for the isolation bar."""

    def __init__(self):
        super().__init__()
        self.objects = _Objects(self)
        self.versions = {}                          # key -> [{"id", "obj" (None: a marker), "at"}]
        self.vids = itertools.count(1)
        self.writes = []
        self.version_lists = 0

    def _version(self, key, obj):
        self.versions.setdefault(key, []).append({"id": f"v{next(self.vids)}", "obj": obj,
                                                  "at": br.utc_now()})
        self.writes.append(key)

    def _at(self, key) -> dt.datetime:
        return dt.datetime.fromtimestamp(self.versions[key][-1]["at"], tz=dt.timezone.utc)

    def list_objects_v2(self, Bucket, Prefix, MaxKeys=1000, ContinuationToken=None):
        out = super().list_objects_v2(Bucket, Prefix, MaxKeys, ContinuationToken)
        for o in out["Contents"]:
            o["LastModified"] = self._at(o["Key"])
        return out

    def get_object(self, Bucket, Key, VersionId=None):
        if VersionId is None:
            return super().get_object(Bucket, Key)
        v = [v for v in self.versions.get(Key, []) if v["id"] == VersionId]
        if not v or v[0]["obj"] is None:
            raise tbb._NotFound(Key)
        data = v[0]["obj"]["data"]

        class _Body:
            def read(self, n=-1):
                return data if n is None or n < 0 else data[:n]
        return {"Body": _Body()}

    def list_object_versions(self, Bucket, Prefix, MaxKeys=1000, KeyMarker=None, VersionIdMarker=None):
        self.version_lists += 1
        rows = []
        for k in sorted(k for k in self.versions if k.startswith(Prefix)):
            vs = self.versions[k]
            for i, v in reversed(list(enumerate(vs))):
                rows.append((k, v, i == len(vs) - 1))
        start = int(KeyMarker or 0)
        page = rows[start:start + MaxKeys]
        out = {"Versions": [], "DeleteMarkers": [], "IsTruncated": start + MaxKeys < len(rows)}
        for k, v, latest in page:
            e = {"Key": k, "VersionId": v["id"], "IsLatest": latest,
                 "LastModified": dt.datetime.fromtimestamp(v["at"], tz=dt.timezone.utc)}
            out["DeleteMarkers" if v["obj"] is None else "Versions"].append(e)
        if out["IsTruncated"]:
            out["NextKeyMarker"], out["NextVersionIdMarker"] = str(start + MaxKeys), "x"
        return out

    def delete_objects(self, Bucket, Delete):
        for o in Delete["Objects"]:
            self.delete_object(Bucket, o["Key"], o.get("VersionId"))
        return {}

    def delete_object(self, Bucket, Key, VersionId=None):
        if VersionId is None:
            self.objects.pop(Key, None)
            return
        vs = self.versions.get(Key, [])
        self.versions[Key] = [v for v in vs if v["id"] != VersionId]
        self.writes.append(Key)
        rest = self.versions[Key]
        if rest and rest[-1]["obj"] is not None:
            dict.__setitem__(self.objects, Key, rest[-1]["obj"])
        else:
            dict.pop(self.objects, Key, None)
        if not rest:
            del self.versions[Key]

    # ---- reading back ----

    def held(self, key) -> bool:
        return key in self.objects

    def any_version(self, key) -> bool:
        return bool(self.versions.get(key))


def _gz(lines) -> bytes:
    raw = json.dumps({"format": 1, "git": None, "unsent": {"files": 0, "bytes": 0}}).encode() + b"\n"
    raw += b"".join(json.dumps(l).encode() + b"\n" for l in lines)
    return gzip.compress(raw, mtime=0)


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


class Fleet:
    """The real walks app on a VersionedS3, a fake service clock, and
    rovers that store blobs and snapshots through the routes."""

    def __init__(self, monkeypatch):
        monkeypatch.setenv("APP_SHARED_SECRET", "walks-s3cret-for-the-board-backup")
        monkeypatch.setenv(fr.ADMIN_ENV, ADMIN)
        self.svc = [D0]
        monkeypatch.setattr(br, "utc_now", lambda: self.svc[0])
        self.s3 = VersionedS3()
        monkeypatch.setattr(br, "signing_client", lambda: self.s3)
        from control.admin_server import create_app
        self.store = S3WalkStore(BUCKET, client=self.s3)
        self.app = TestClient(create_app(store=self.store))
        self.tokens = {}

    def enrol(self, rover):
        self.tokens[rover] = fr.enrol(fr.registry_for(self.store), rover)

    def today(self) -> str:
        return fret.today_of(self.svc[0])

    def step(self, days=1):
        self.svc[0] += DAY * days

    def blob(self, rover, data: bytes) -> str:
        sha = _sha(data)
        self.s3.put_object(Bucket=BUCKET, Key=br.blob_key(rover, sha), Body=data)
        return sha

    def snapshot(self, rover, files: dict):
        """files: path -> bytes. Stores the blobs and a manifest, records it."""
        self.svc[0] -= 1                           # the board stores its blobs, then records the snapshot
        lines = [[p, self.blob(rover, b), len(b), 1, 0o644] for p, b in sorted(files.items())]
        gz = _gz(lines)
        sha = self.blob(rover, gz)
        self.svc[0] += 1
        r = self.app.post("/metrics/board-backup/snapshot", json={"sha256": sha, "size": len(gz)},
                          headers={"x-rover-token": self.tokens[rover]})
        assert r.status_code == 200, r.text
        return r.json()

    def pointers(self, rover) -> dict:
        return {d: json.loads(self.s3.objects[k]["data"]) for d, k in fret.pointers(self.s3, BUCKET, rover).items()}

    def manifest(self, rover, ptr) -> list:
        return fret.entries(self.s3.objects[br.blob_key(rover, ptr["manifest_sha256"])]["data"])

    def named(self, rover) -> set:
        out = set()
        for ptr in self.pointers(rover).values():
            out.add(ptr["manifest_sha256"])
            out.update(e[1] for e in self.manifest(rover, ptr))
        return out

    def forget(self, rover, paths, **kw):
        return self.app.post("/metrics/fleet/forget", json={"rover": rover, "paths": paths, **kw},
                             headers={fr.ADMIN_HEADER: ADMIN})


@pytest.fixture
def fleet(monkeypatch):
    return Fleet(monkeypatch)


def _reference(history, today) -> set:
    """Criterion 12's kept set, worked out apart from kept_dates: day
    distances by ordinal, months by a running month number."""
    t = dt.date.fromisoformat(today)
    ds = [dt.date.fromisoformat(d) for d in history]
    keep = {d for d in ds if 0 <= t.toordinal() - d.toordinal() < 30}
    now_month = t.year * 12 + t.month
    firsts = {}
    for d in sorted(ds):
        firsts.setdefault(d.year * 12 + d.month, d)
    keep |= {d for m, d in firsts.items() if now_month - 12 < m <= now_month}
    keep.add(max(ds))
    return {d.isoformat() for d in keep}


# ---------- criterion 12: retention ----------

def test_12_1_and_12_2_four_hundred_days_keep_exactly_the_set_and_never_a_named_blob(fleet):
    fleet.enrol("jetson")
    history, freed_on, uploaded_on = [], {}, {}
    common = b"the file every day shares"
    for day in range(400):
        today = fleet.today()
        data = b"day %d" % day
        uploaded_on[_sha(data)] = day
        fleet.snapshot("jetson", {"recordings/common.bin": common, f"recordings/day-{day}.bin": data,
                                  "recordings/yesterday.bin": b"day %d" % max(day - 1, 0)})
        history.append(today)
        rep = fret.run(fleet.s3, BUCKET)
        assert rep["passed"] == ["jetson"] and not rep["errors"], rep
        ptrs = fleet.pointers("jetson")
        assert set(ptrs) == _reference(history, today), (day, sorted(set(ptrs) ^ _reference(history, today)))
        named = fleet.named("jetson")
        for sha in named:                              # 12.2: every named blob, manifests too, held
            assert fleet.s3.held(br.blob_key("jetson", sha)), (day, sha)
        for key in list(fleet.s3.versions):
            if not key.startswith("fleet/jetson/blobs/"):
                continue
            sha = key.rsplit("/", 1)[-1]
            if sha not in named and sha not in freed_on and not fleet.s3.held(key):
                freed_on[sha] = day
        fleet.step()
    kept_days = {d for d in _reference(history, history[-1])}
    print(f"\n12.1: 400 days; the last day keeps {len(kept_days)} snapshots: "
          f"{sorted(kept_days)[:3]}...{sorted(kept_days)[-2:]}; {len(freed_on)} blobs freed")
    assert len(kept_days) == 30 + 11                   # this month's first is inside the 30 days
    # Every freed day-blob went once no kept snapshot named it, and never
    # while one did (checked each day above); none was freed young.
    assert all(day - uploaded_on.get(sha, day) >= fret.GRACE_DAYS for sha, day in freed_on.items()
               if sha in uploaded_on)


def test_12_2_an_unnamed_blob_waits_seven_days_then_goes(fleet):
    fleet.enrol("jetson")
    fleet.snapshot("jetson", {"recordings/a.bin": b"a"})
    orphan = fleet.blob("jetson", b"sent between two snapshots")
    key = br.blob_key("jetson", orphan)
    for day in range(1, 9):
        fleet.step()
        fleet.snapshot("jetson", {"recordings/a.bin": b"a"})
        fret.run(fleet.s3, BUCKET)
        assert fleet.s3.held(key) == (day < 7), day
    # A collection is a delete marker: the bytes stay a noncurrent version.
    assert fleet.s3.any_version(key) and fleet.s3.versions[key][-1]["obj"] is None


def test_12_3_the_newest_snapshot_stays_whatever_its_age(fleet):
    fleet.enrol("jetson")
    history = []
    for day in range(501):
        if day <= 100:
            fleet.snapshot("jetson", {"recordings/a.bin": b"day %d" % day})
            history.append(fleet.today())
        fret.run(fleet.s3, BUCKET)
        ptrs = fleet.pointers("jetson")
        assert history[-1] in ptrs, day
        assert set(ptrs) == _reference(history, fleet.today()), day
        if day < 500:
            fleet.step()
    assert set(fleet.pointers("jetson")) == {history[-1]}
    for sha in fleet.named("jetson"):
        assert fleet.s3.held(br.blob_key("jetson", sha))
    print(f"\n12.3: snapshots stopped on day 100 ({history[-1]}); on day 500 only it is kept")


@pytest.mark.parametrize("damage", ["missing", "damaged"])
def test_12_4_a_kept_manifest_that_cannot_be_read_frees_nothing(fleet, damage):
    fleet.enrol("jetson")
    for day in range(40):
        fleet.snapshot("jetson", {f"recordings/day-{day}.bin": b"day %d" % day})
        fleet.step()
    ptrs = fleet.pointers("jetson")
    victim = br.blob_key("jetson", ptrs[max(ptrs)]["manifest_sha256"])
    if damage == "missing":
        fleet.s3.delete_object(Bucket=BUCKET, Key=victim)
    else:
        dict.__setitem__(fleet.s3.objects, victim, dict(fleet.s3.objects[victim], data=b"not it"))
    blobs_before = {k for k in fleet.s3.objects if k.startswith("fleet/jetson/blobs/")}
    rep = fret.pass_rover(fleet.s3, BUCKET, "jetson")
    assert not rep["done"] and "unreadable" in rep["error"]
    assert rep["freed"] == rep["erased"] == 0
    assert {k for k in fleet.s3.objects if k.startswith("fleet/jetson/blobs/")} == blobs_before
    # The run records the error and passes it again on the next run.
    out = fret.run(fleet.s3, BUCKET)
    assert "jetson" in out["errors"]
    assert fret.run(fleet.s3, BUCKET)["errors"]


def test_12_5_a_hundred_rovers_each_pass_touches_only_its_own_and_a_cut_run_resumes(fleet, monkeypatch):
    rovers = [f"r{i}" for i in range(100)]
    for r in rovers:
        fleet.enrol(r)
    for day in range(35):
        for r in rovers:
            # every rover shares one file's bytes with its neighbour: the
            # same hash under two prefixes, which neither pass may touch twice
            fleet.snapshot(r, {"recordings/shared.bin": b"one for all",
                               f"recordings/{r}-{day}.bin": f"{r} {day}".encode()})
        fleet.step()
    clock = [0.0]
    monkeypatch.setattr(fret.time, "monotonic", lambda: clock[0])
    real = fret.pass_rover
    touched = {}

    def watched(client, bucket, rover, **kw):
        start = len(fleet.s3.writes)
        rep = real(client, bucket, rover, **kw)
        touched.setdefault(rover, []).extend(fleet.s3.writes[start:])
        clock[0] += 1.0                               # each pass costs one fake second
        return rep

    monkeypatch.setattr(fret, "pass_rover", watched)
    first = fret.run(fleet.s3, BUCKET, budget_s=29.5)
    assert 0 < len(first["passed"]) < 100 and first["left"] == 100 - len(first["passed"]), first
    second = fret.run(fleet.s3, BUCKET, budget_s=1000)
    assert set(first["passed"]).isdisjoint(second["passed"])
    assert set(first["passed"]) | set(second["passed"]) == set(rovers)
    assert fret.run(fleet.s3, BUCKET, budget_s=1000)["passed"] == []       # no rover twice a date
    for r, keys in touched.items():
        assert keys and all(k.startswith(f"fleet/{r}/") for k in keys), r
    for r in rovers:                                   # each kept its shared blob
        assert fleet.s3.held(br.blob_key(r, _sha(b"one for all")))
    fleet.step()
    assert len(fret.run(fleet.s3, BUCKET, budget_s=1000)["passed"]) == 100
    print(f"\n12.5: 100 rovers; a cut run passed {len(first['passed'])}, the next the other "
          f"{len(second['passed'])}, a third none; every write under the rover's own prefix")


# ---------- 12.6: the schedule and the templates ----------

def _walks_handler(monkeypatch):
    calls = []

    class Mangum:
        def __init__(self, app, lifespan="auto"):
            self.app = app

        def __call__(self, event, context):
            calls.append(event)
            return {"statusCode": 200}

    monkeypatch.setitem(sys.modules, "mangum", types.SimpleNamespace(Mangum=Mangum))
    spec = importlib.util.spec_from_file_location(
        "walks_handler_3380j", REPO_ROOT / "service" / "lambda" / "walks_handler.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod, calls


def test_12_6_the_scheduled_event_runs_retention_and_an_api_event_reaches_the_app(monkeypatch):
    mod, calls = _walks_handler(monkeypatch)
    ran = []
    monkeypatch.setenv("RECORDING_BUCKET", "the-walks-bucket")
    monkeypatch.setattr(fret, "run_scheduled", lambda bucket: ran.append(bucket) or {"passed": []})
    assert mod.handler({"picar": "fleet-retention"}, None) == {"passed": []}
    assert ran == ["the-walks-bucket"] and calls == []
    api = {"version": "2.0", "routeKey": "GET /health", "rawPath": "/health"}
    assert mod.handler(api, None) == {"statusCode": 200}
    assert calls == [api] and ran == ["the-walks-bucket"]


class _Cfn(yaml.SafeLoader):
    pass


def _tag(loader, suffix, node):
    name = "Ref" if suffix == "Ref" else f"Fn::{suffix}"
    if isinstance(node, yaml.ScalarNode):
        return {name: loader.construct_scalar(node)}
    if isinstance(node, yaml.SequenceNode):
        return {name: loader.construct_sequence(node, deep=True)}
    return {name: loader.construct_mapping(node, deep=True)}


_Cfn.add_multi_constructor("!", _tag)


def _template(name) -> dict:
    return yaml.load((REPO_ROOT / "cloudformation" / name).read_text(), Loader=_Cfn)


def test_12_6_the_walks_template_carries_the_schedule_the_admin_secret_and_the_erase():
    t = _template("serverless.yaml")
    p = t["Parameters"]["FleetAdminSecret"]
    assert p["NoEcho"] is True and p["Default"] == ""
    res = t["Resources"]
    env = res["WalksFunction"]["Properties"]["Environment"]["Variables"]
    assert env["FLEET_ADMIN_SECRET"] == {"Fn::If": ["HasFleetAdminSecret", {"Ref": "FleetAdminSecret"},
                                                    {"Ref": "AWS::NoValue"}]}
    sched = res["RetentionSchedule"]
    assert sched["Type"] == "AWS::Scheduler::Schedule"
    sp = sched["Properties"]
    assert sp["ScheduleExpression"] == "rate(6 hours)" and sp["State"] == "ENABLED"
    assert sp["Target"]["Arn"] == {"Fn::GetAtt": "WalksFunction.Arn"}
    assert json.loads(sp["Target"]["Input"]) == {"picar": fret.SCHEDULE_EVENT}
    assert sp["Target"]["RoleArn"] == {"Fn::GetAtt": "RetentionScheduleRole.Arn"}
    role = res["RetentionScheduleRole"]["Properties"]
    assert role["AssumeRolePolicyDocument"]["Statement"][0]["Principal"] == {"Service": "scheduler.amazonaws.com"}
    stmt = role["Policies"][0]["PolicyDocument"]["Statement"]
    assert stmt == [{"Effect": "Allow", "Action": "lambda:InvokeFunction",
                     "Resource": {"Fn::GetAtt": "WalksFunction.Arn"}}]
    # The header's rule: no resource policy on a function, ever.
    assert not [r for r in res.values() if r["Type"] in ("AWS::Lambda::Permission", "AWS::Events::Rule")]
    erase = [p for p in res["WalksRole"]["Properties"]["Policies"] if p["PolicyName"] == "fleet-erase"][0]
    s = erase["PolicyDocument"]["Statement"]
    assert s[0]["Action"] == ["s3:ListBucketVersions"]
    assert s[0]["Condition"] == {"StringLike": {"s3:prefix": ["fleet/*"]}}
    assert s[1]["Action"] == ["s3:GetObjectVersion", "s3:DeleteObjectVersion"]
    assert s[1]["Resource"]["Fn::Sub"][0] == "${Arn}/fleet/*"


def test_12_6_the_bucket_gains_the_glacier_rule_and_keeps_everything_else():
    b = _template("recordings-s3.yaml")["Resources"]["RecordingsBucket"]
    assert b["DeletionPolicy"] == "Retain" and b["UpdateReplacePolicy"] == "Retain"
    pr = b["Properties"]
    assert pr["VersioningConfiguration"] == {"Status": "Enabled"}
    assert pr["BucketEncryption"]["ServerSideEncryptionConfiguration"][0][
        "ServerSideEncryptionByDefault"] == {"SSEAlgorithm": "AES256"}
    assert all(pr["PublicAccessBlockConfiguration"].values()) and len(pr["PublicAccessBlockConfiguration"]) == 4
    rules = {r["Id"]: r for r in pr["LifecycleConfiguration"]["Rules"]}
    assert set(rules) == {"current-to-infrequent-access", "expire-noncurrent-versions",
                          "abort-incomplete-uploads", "expire-exports", "fleet-blobs-to-glacier-ir",
                          "expire-hw-now-old-versions"}     # 3.387
    assert rules["current-to-infrequent-access"]["Transitions"] == [{"StorageClass": "STANDARD_IA",
                                                                    "TransitionInDays": 30}]
    assert rules["expire-noncurrent-versions"]["NoncurrentVersionExpirationInDays"] == 90
    g = rules["fleet-blobs-to-glacier-ir"]
    assert g["Status"] == "Enabled" and g["Prefix"] == "fleet/" and g["ObjectSizeGreaterThan"] == "131072"
    assert g["Transitions"] == [{"StorageClass": "GLACIER_IR", "TransitionInDays": 90}]
    assert "ExpirationInDays" not in g


# ---------- the kept-set rule on its own ----------

def test_kept_dates_keeps_dates_ahead_of_today_and_the_newest():
    assert fret.kept_dates([], "2027-05-01") == set()
    assert fret.kept_dates(["2020-01-05"], "2027-05-01") == {"2020-01-05"}
    assert "2027-06-01" in fret.kept_dates(["2027-06-01", "2027-01-01"], "2027-05-01")
    # a month's first is the earliest snapshot in it, not the 1st
    assert fret.kept_dates(["2026-07-09", "2026-07-20", "2027-05-01"], "2027-05-01") == {
        "2026-07-09", "2027-05-01"}
    # the 12th month back is in, the 13th out
    assert fret.kept_dates(["2026-05-03", "2026-06-03", "2027-05-01"], "2027-05-01") == {
        "2026-06-03", "2027-05-01"}


# ---------- criterion 15: forget ----------

def test_15_4_only_the_owner_may_forget_and_a_bad_path_is_refused(fleet, monkeypatch):
    fleet.enrol("jetson")
    fleet.snapshot("jetson", {"recordings/walk-a/f.bin": b"a", "recordings/walk-b/g.bin": b"b"})
    body = {"rover": "jetson", "paths": ["recordings/walk-a"]}
    r = fleet.app.post("/metrics/fleet/forget", json=body, headers={"x-rover-token": fleet.tokens["jetson"]})
    assert r.status_code == 401
    assert fleet.app.post("/metrics/fleet/forget", json=body).status_code == 401
    for bad in (["../x/y"], ["/abs/x"], ["recordings"], ["recordings/.hidden"], ["recordings/a//b"],
                ["recordings/my-secret"], [], [f"recordings/x{i}" for i in range(101)]):
        assert fleet.forget("jetson", bad).status_code == 422, bad
    assert fleet.app.post("/metrics/fleet/forget", json={**body, "extra": 1},
                          headers={fr.ADMIN_HEADER: ADMIN}).status_code == 422
    assert fleet.forget("BAD ID", ["recordings/walk-a"]).status_code == 422
    before = {k: list(v) for k, v in fleet.s3.versions.items()}
    r = fleet.forget("jetson", ["recordings/walk-a/"], dry_run=True)
    assert r.status_code == 200 and r.json()["files"] == 1 and r.json()["snapshots"] == 1
    assert {k: list(v) for k, v in fleet.s3.versions.items()} == before        # a dry run writes nothing
    r = fleet.forget("nobody", ["recordings/walk-a"])
    assert r.status_code == 200 and r.json()["files"] == 0
    monkeypatch.delenv(fr.ADMIN_ENV)
    assert fleet.forget("jetson", ["recordings/walk-a"]).status_code == 503


def test_15_the_snapshot_route_drops_a_forgotten_pair_and_keeps_a_new_one(fleet):
    fleet.enrol("jetson")
    fleet.snapshot("jetson", {"recordings/walk-a/f.bin": b"old", "recordings/keep.bin": b"k"})
    assert fleet.forget("jetson", ["recordings/walk-a"]).json()["files"] == 1
    # The board still names the file (an archived row): no 409, not named.
    fleet.step()
    out = fleet.snapshot("jetson", {"recordings/walk-a/f.bin": b"old", "recordings/keep.bin": b"k"})
    assert out["files"] == 1
    ptr = fleet.pointers("jetson")[fleet.today()]
    assert ptr["forgotten"] == 1
    assert [e[0] for e in fleet.manifest("jetson", ptr)] == ["recordings/keep.bin"]
    # The board's own manifest is marked and erased by the next pass.
    marks = [k for k in fleet.s3.objects if k.startswith("fleet/jetson/erase/")]
    assert len(marks) == 1
    board_manifest = br.blob_key("jetson", marks[0].rsplit("/", 1)[-1])
    fret.run(fleet.s3, BUCKET)
    assert not fleet.s3.any_version(board_manifest)
    assert not [k for k in fleet.s3.objects if k.startswith("fleet/jetson/erase/")]
    # 15.3: the same path with other bytes is a new file, backed up as usual.
    fleet.step()
    fleet.snapshot("jetson", {"recordings/walk-a/f.bin": b"new bytes", "recordings/keep.bin": b"k"})
    ptr = fleet.pointers("jetson")[fleet.today()]
    assert {e[0]: e[1] for e in fleet.manifest("jetson", ptr)}["recordings/walk-a/f.bin"] == _sha(b"new bytes")


# ---------- 15.1, 15.2, 15.3 and 15.5 with the board's own uploader ----------

@pytest.fixture
def vcloud(monkeypatch):
    monkeypatch.setattr(tbb, "FakeS3", VersionedS3)
    monkeypatch.setenv(fr.ADMIN_ENV, ADMIN)
    c = tbb.FakeCloud(monkeypatch)
    yield c
    c.close()


def _board(monkeypatch, tmp_path, cloud):
    from tests.test_board_free_3380 import Days
    return Days(monkeypatch, tmp_path, cloud)


def _ptrs(cloud) -> dict:
    return {d: json.loads(cloud.s3.objects[k]["data"])
            for d, k in fret.pointers(cloud.s3, BUCKET, "jetson").items()}


def _entries(cloud, ptr) -> list:
    return fret.entries(cloud.s3.objects[br.blob_key("jetson", ptr["manifest_sha256"])]["data"])


def _forty_days(monkeypatch, tmp_path, cloud):
    """Three missions written on day 0, B's last two files rewritten on day
    10, a pass a day and retention after it, to day 35: A and C and B's day-0
    files freed (archived), B's day-10 files still on the board."""
    d = _board(monkeypatch, tmp_path, cloud)
    written = {}                                      # (path, sha) -> bytes

    def w(rel, data):
        d.write(rel, data)
        written[(rel, _sha(data))] = data

    for m in "abc":
        for i in range(5):
            w(f"recordings/walk-{m}/f{i}.bin", f"mission {m} file {i}".encode() * 50)
    w("recordings/walk-b/same-as-a.bin", "mission a file 0".encode() * 50)    # one blob, two missions
    d.run()
    fret.run(cloud.s3, BUCKET)
    for _ in range(35):
        d.step()
        if d.day == 1:                                # named only by days 1 and 2, which retention collects
            w("recordings/walk-b/early.bin", b"on the board two days" * 50)
        if d.day == 3:
            (d.tmp / "recordings/walk-b/early.bin").unlink()
        if d.day == 10:
            for i in (3, 4):
                w(f"recordings/walk-b/f{i}.bin", f"mission b file {i}, day 10".encode() * 50)
        d.run()
        fret.run(cloud.s3, BUCKET)
    return d, written


def _check_forgotten(cloud, forgotten, b_only, dirty_manifests, written, shared):
    """15.1's end state."""
    for ptr in _ptrs(cloud).values():
        for e in _entries(cloud, ptr):
            assert (e[0], e[1]) not in forgotten, e
            assert not e[0].startswith("recordings/walk-b/") or (e[0], e[1]) not in forgotten
            o = cloud.s3.objects.get(br.blob_key("jetson", e[1]))
            assert o is not None and o["sha"] == e[1] and o["size"] == e[2], e
            assert o["data"] == written[(e[0], e[1])], e         # the bytes the board wrote
    for sha in b_only:
        assert not cloud.s3.any_version(br.blob_key("jetson", sha)), sha
    for sha in dirty_manifests:
        assert not cloud.s3.any_version(br.blob_key("jetson", sha)), sha
    assert cloud.s3.held(br.blob_key("jetson", shared))


def _all_versions(cloud):
    """Every (pointer version, its manifest's rows) the fake bucket still
    holds, current or not: read from the fake's own versions, not through
    the code under test."""
    out = []
    for key, vs in cloud.s3.versions.items():
        if not key.startswith("fleet/jetson/snapshots/"):
            continue
        for v in vs:
            if v["obj"] is None:
                continue
            ptr = json.loads(v["obj"]["data"])
            mkey = br.blob_key("jetson", ptr["manifest_sha256"])
            data = [m["obj"]["data"] for m in cloud.s3.versions.get(mkey, []) if m["obj"] is not None]
            if data:
                out.append((v is vs[-1], ptr["manifest_sha256"], fret.entries(data[-1])))
    return out


def _forget_setup(cloud):
    pairs, dirty, others = set(), set(), set()
    for current, msha, rows in _all_versions(cloud):
        for e in rows:
            if e[0].startswith("recordings/walk-b/"):
                pairs.add((e[0], e[1]))
                dirty.add(msha)
            elif current:
                others.add(e[1])
    b_only = {s for _, s in pairs} - others
    return pairs, dirty, b_only


def test_15_1_to_15_3_forget_a_mission_with_the_boards_uploader(monkeypatch, tmp_path, vcloud):
    d, written = _forty_days(monkeypatch, tmp_path, vcloud)
    rows = d.rows()
    archived = [r for r, v in rows.items() if v[0] == "archived"]
    live_b = [r for r, v in rows.items() if r.startswith("recordings/walk-b/") and v[0] == "sent"]
    assert archived and live_b, (len(archived), live_b)
    forgotten, dirty, b_only = _forget_setup(vcloud)
    shared = _sha("mission a file 0".encode() * 50)
    assert b_only and dirty and shared not in b_only
    early = _sha(b"on the board two days" * 50)
    assert early in b_only and not vcloud.s3.held(br.blob_key("jetson", early))
    assert vcloud.s3.any_version(br.blob_key("jetson", early))     # collected: its bytes still kept
    r = vcloud.app.post("/metrics/fleet/forget", json={"rover": "jetson", "paths": ["recordings/walk-b"]},
                        headers={fr.ADMIN_HEADER: ADMIN})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["files"] == len(forgotten) and not out["pending"] and out["error"] is None
    _check_forgotten(vcloud, forgotten, b_only, dirty, written, shared)
    print(f"\n15.1: forgot {out['files']} (path, blob) pairs from {out['snapshots']} snapshots "
          f"and {out['older']} collected ones "
          f"({len(archived)} files archived on the board, {len(live_b)} of B's still on it); "
          f"{out['rewritten']} snapshots rewritten, {out['erased']} blobs erased, every version")

    # 15.2: ten more days. B's day-10 files are still on the board; one new
    # live file holds an archived B file's bytes (3.380.F's "for good" case).
    b_archived = sorted(r for r in archived if r.startswith("recordings/walk-b/"))
    copy_of = b_archived[0]
    copy_bytes = written[(copy_of, rows[copy_of][1])]
    first_409 = len(vcloud.snapshots)
    for _ in range(10):
        d.step()
        if d.day == 36:
            d.write("recordings/walk-c/copy.bin", copy_bytes)
            written[("recordings/walk-c/copy.bin", _sha(copy_bytes))] = copy_bytes
        if d.day == 37:                               # 15.3: the forgotten path, other bytes
            d.write("recordings/walk-b/f4.bin", b"a new file at a forgotten path")
            written[("recordings/walk-b/f4.bin", _sha(b"a new file at a forgotten path"))] = \
                b"a new file at a forgotten path"
        d.run()
        fret.run(vcloud.s3, BUCKET)
        assert d.date() in _ptrs(vcloud), d.day      # the day's snapshot is recorded
    codes = [c for c, _ in vcloud.snapshots[first_409:]]
    assert codes.count(409) <= 1 and codes.count(200) >= 10, codes
    _check_forgotten(vcloud, forgotten, b_only - {_sha(copy_bytes)}, dirty, written, shared)
    latest = {e[0]: e[1] for e in _entries(vcloud, _ptrs(vcloud)[d.date()])}
    assert latest["recordings/walk-c/copy.bin"] == _sha(copy_bytes)             # held under its new path
    assert latest["recordings/walk-b/f4.bin"] == _sha(b"a new file at a forgotten path")
    assert copy_of not in latest
    print(f"15.2: ten more snapshots, answers {codes}; no forgotten pair named, a live copy kept "
          f"under its own path; 15.3: the new file at a forgotten path backed up")


def test_15_5_a_forget_cut_short_is_finished_by_the_next_pass(monkeypatch, tmp_path, vcloud):
    d, written = _forty_days(monkeypatch, tmp_path, vcloud)
    forgotten, dirty, b_only = _forget_setup(vcloud)
    shared = _sha("mission a file 0".encode() * 50)
    monkeypatch.setattr(fret, "FORGET_BUDGET_S", -1.0)
    r = vcloud.app.post("/metrics/fleet/forget", json={"rover": "jetson", "paths": ["recordings/walk-b"]},
                        headers={fr.ADMIN_HEADER: ADMIN})
    assert r.status_code == 202 and r.json()["pending"] is True, r.text
    assert [k for k in vcloud.s3.objects if k.startswith("fleet/jetson/forget/")]
    # The same service date: the run passes the rover again, since the cut pass did not count.
    out = fret.run(vcloud.s3, BUCKET)
    assert out["passed"] == ["jetson"], out
    _check_forgotten(vcloud, forgotten, b_only, dirty, written, shared)


def test_15_a_forget_stores_hashes_and_never_a_path(fleet):
    fleet.enrol("jetson")
    fleet.snapshot("jetson", {"recordings/walk-private/f.bin": b"x", "recordings/keep.bin": b"k"})
    fleet.forget("jetson", ["recordings/walk-private"])
    for k in fleet.s3.objects:
        if k.startswith("fleet/jetson/forget/"):
            raw = fleet.s3.objects[k]["data"]
            assert b"walk-private" not in raw
            assert json.loads(raw)["pairs"] == [[fret.path_sha("recordings/walk-private/f.bin"), _sha(b"x")]]


# ---------- review of J ----------

def test_review_a_forget_of_nine_thousand_files_is_stored_in_parts_and_backups_go_on(fleet):
    fleet.enrol("jetson")
    files = {f"recordings/walk-big/frame-{i:05d}.jpg": b"frame %d" % i for i in range(9000)}
    files["recordings/keep.bin"] = b"k"
    fleet.snapshot("jetson", files)
    r = fleet.forget("jetson", ["recordings/walk-big"])
    assert r.status_code == 200 and r.json()["files"] == 9000, r.text
    parts = [k for k in fleet.s3.objects if k.startswith("fleet/jetson/forget/")]
    assert len(parts) == 3
    assert all(fleet.s3.objects[k]["size"] < fret.FORGET_READ_LIMIT for k in parts)
    fleet.step()
    out = fleet.snapshot("jetson", files)          # the board still names them all
    assert out["files"] == 1
    assert fret.run(fleet.s3, BUCKET)["passed"] == ["jetson"]


def _inject(monkeypatch, action):
    real = fret._blob_versions
    done = []

    def mid(client, bucket, rover):
        if not done:
            done.append(1)
            action()
        return real(client, bucket, rover)

    monkeypatch.setattr(fret, "_blob_versions", mid)


@pytest.mark.parametrize("what", ["a snapshot", "a forget"])
def test_review_a_snapshot_or_a_forget_landing_mid_pass_stops_its_collection(fleet, monkeypatch, what):
    fleet.enrol("jetson")
    for day in range(40):
        fleet.snapshot("jetson", {"recordings/a.bin": b"a", f"recordings/d{day}.bin": b"day %d" % day})
        fleet.step()
    held = {k for k in fleet.s3.objects if k.startswith("fleet/jetson/blobs/")}
    if what == "a snapshot":
        _inject(monkeypatch, lambda: fleet.snapshot("jetson", {"recordings/a.bin": b"a"}))
    else:
        _inject(monkeypatch, lambda: fleet.s3.put_object(
            Bucket=BUCKET, Key="fleet/jetson/forget/x-0000.json",
            Body=json.dumps({"at": fleet.svc[0], "pairs": [[fret.path_sha("recordings/a.bin"), _sha(b"a")]]})))
    rep = fret.pass_rover(fleet.s3, BUCKET, "jetson")
    assert not rep["done"] and "changed during the pass" in rep["error"]
    assert held <= {k for k in fleet.s3.objects if k.startswith("fleet/jetson/blobs/")}
    monkeypatch.undo()
    assert fret.pass_rover(fleet.s3, BUCKET, "jetson")["done"]


def test_review_a_copy_of_forgotten_bytes_under_another_path_survives_its_wait(fleet):
    fleet.enrol("jetson")
    fleet.snapshot("jetson", {"recordings/walk-a/f.bin": b"the bytes", "recordings/k.bin": b"k"})
    fleet.forget("jetson", ["recordings/walk-a"])
    key = br.blob_key("jetson", _sha(b"the bytes"))
    assert not fleet.s3.any_version(key)
    fleet.step()
    fleet.blob("jetson", b"the bytes")             # sent again as recordings/copy.bin, not yet named
    fret.run(fleet.s3, BUCKET)
    assert fleet.s3.held(key)                      # stored after the newest snapshot: it waits
    fleet.snapshot("jetson", {"recordings/copy.bin": b"the bytes", "recordings/k.bin": b"k"})
    fleet.step()
    fleet.snapshot("jetson", {"recordings/copy.bin": b"the bytes", "recordings/k.bin": b"k"})
    fret.run(fleet.s3, BUCKET)
    assert fleet.s3.held(key)                      # named under its own path
    # A forgotten file sent again and named by no snapshot is 15.2's case.


def test_review_no_snapshot_means_nothing_is_collected(fleet):
    fleet.enrol("jetson")
    key = br.blob_key("jetson", fleet.blob("jetson", b"sent, no snapshot yet"))
    for _ in range(30):
        fleet.step()
        assert fret.run(fleet.s3, BUCKET)["passed"] == ["jetson"]
    assert fleet.s3.held(key)
    # And one stored after the newest snapshot waits however old it is.
    fleet.snapshot("jetson", {"recordings/a.bin": b"a"})
    late = br.blob_key("jetson", fleet.blob("jetson", b"after the newest snapshot"))
    for _ in range(30):
        fleet.step()
        fret.run(fleet.s3, BUCKET)
    assert fleet.s3.held(late)


def test_review_a_pointer_name_that_is_no_date_stops_collection_and_is_left_alone(fleet):
    fleet.enrol("jetson")
    fleet.snapshot("jetson", {"recordings/a.bin": b"a"})
    orphan = br.blob_key("jetson", fleet.blob("jetson", b"named only by the odd pointer"))
    odd = "fleet/jetson/snapshots/2026-13-45.json"
    fleet.s3.put_object(Bucket=BUCKET, Key=odd, Body=b"{}")
    for _ in range(10):
        fleet.step()
        fleet.snapshot("jetson", {"recordings/a.bin": b"a"})
        rep = fret.pass_rover(fleet.s3, BUCKET, "jetson")
        assert not rep["done"] and "no date" in rep["error"]
    assert fleet.s3.held(odd) and fleet.s3.held(orphan)


def test_review_a_snapshot_replacing_a_pointer_the_pass_rewrites_is_never_written_over(fleet, monkeypatch):
    fleet.enrol("jetson")
    fleet.snapshot("jetson", {"recordings/walk-a/f.bin": b"x", "recordings/k.bin": b"k"})
    fleet.s3.put_object(Bucket=BUCKET, Key="fleet/jetson/forget/x-0000.json", Body=json.dumps(
        {"at": fleet.svc[0], "pairs": [[fret.path_sha("recordings/walk-a/f.bin"), _sha(b"x")]]}))
    real = fret._filtered

    def racing(*a, **k):
        out = real(*a, **k)
        fleet.snapshot("jetson", {"recordings/k.bin": b"k", "recordings/new.bin": b"n"})   # the day's second
        return out

    monkeypatch.setattr(fret, "_filtered", racing)
    rep = fret.pass_rover(fleet.s3, BUCKET, "jetson")
    assert not rep["done"] and "changed" in rep["error"]
    ptr = fleet.pointers("jetson")[fleet.today()]
    assert sorted(e[0] for e in fleet.manifest("jetson", ptr)) == ["recordings/k.bin", "recordings/new.bin"]


def test_review_a_forget_whose_parts_fail_part_way_leaves_none(fleet, monkeypatch):
    fleet.enrol("jetson")
    fleet.snapshot("jetson", {f"recordings/walk-a/f{i}.bin": b"%d" % i for i in range(30)})
    monkeypatch.setattr(fret, "PAIRS_PER_OBJECT", 10)
    real, n = fleet.s3.put_object, []

    def flaky(Bucket, Key, Body, **kw):
        if "/forget/" in Key:
            n.append(Key)
            if len(n) == 2:
                raise RuntimeError("SlowDown")
        return real(Bucket=Bucket, Key=Key, Body=Body, **kw)

    monkeypatch.setattr(fleet.s3, "put_object", flaky)
    assert fleet.forget("jetson", ["recordings/walk-a"]).status_code == 503
    assert not [k for k in fleet.s3.objects if k.startswith("fleet/jetson/forget/")]


def test_review_a_forget_whose_scan_runs_long_stores_nothing(fleet, monkeypatch):
    fleet.enrol("jetson")
    fleet.snapshot("jetson", {"recordings/walk-a/f.bin": b"x"})
    monkeypatch.setattr(fret, "FORGET_SCAN_S", -1.0)
    before = {k: list(v) for k, v in fleet.s3.versions.items()}
    r = fleet.forget("jetson", ["recordings/walk-a"])
    assert r.status_code == 503 and "nothing was stored" in r.text
    assert {k: list(v) for k, v in fleet.s3.versions.items()} == before


def test_review_rows_dropped_count_once_a_manifest(fleet):
    fleet.enrol("jetson")
    for _ in range(3):                             # an unchanged board: one manifest, three pointers
        fleet.snapshot("jetson", {"recordings/walk-a/f.bin": b"x", "recordings/k.bin": b"k"})
        fleet.step()
    out = fleet.forget("jetson", ["recordings/walk-a"]).json()
    assert (out["files"], out["rewritten"], out["forgotten"]) == (1, 3, 1)


def test_review_an_error_after_the_forget_is_stored_answers_pending(fleet, monkeypatch):
    fleet.enrol("jetson")
    fleet.snapshot("jetson", {"recordings/walk-a/f.bin": b"x", "recordings/k.bin": b"k"})

    def broken(*a, **k):
        raise fret.Unreadable("SlowDown")

    monkeypatch.setattr(fret, "_blob_versions", broken)
    r = fleet.forget("jetson", ["recordings/walk-a"])
    assert r.status_code == 202 and r.json()["pending"] and "SlowDown" in r.json()["error"]
    monkeypatch.undo()
    assert fret.run(fleet.s3, BUCKET)["passed"] == ["jetson"]
    assert not fleet.s3.any_version(br.blob_key("jetson", _sha(b"x")))


def test_review_a_rover_silent_after_a_forget_loses_what_it_saw_after_seven_days(fleet):
    fleet.enrol("jetson")
    fleet.snapshot("jetson", {"recordings/k.bin": b"k"})
    fleet.step()
    key = br.blob_key("jetson", fleet.blob("jetson", b"sent for tomorrow"))   # after the newest snapshot
    fleet.s3.put_object(Bucket=BUCKET, Key="fleet/jetson/forget/x-0000.json", Body=json.dumps(
        {"at": fleet.svc[0], "pairs": [[fret.path_sha("recordings/a.bin"), _sha(b"sent for tomorrow")]]}))
    for day in range(1, 9):                        # no snapshot ever again (a revoked rover)
        fleet.step()
        fret.run(fleet.s3, BUCKET)
        assert fleet.s3.any_version(key) == (day < 7), day


def test_review_round_four_regressions(fleet, monkeypatch):
    """The third round's fixes: a pointer replaced before its rewrite is
    never written over, an odd key seen on the second read stops the
    collection, and the forgets still apply beside one."""
    fleet.enrol("jetson")
    fleet.snapshot("jetson", {"recordings/walk-a/f.bin": b"x", "recordings/k.bin": b"k"})
    # (1) the day's snapshot recorded again between the pass's read and its rewrite
    fleet.s3.put_object(Bucket=BUCKET, Key="fleet/jetson/forget/x-0000.json", Body=json.dumps(
        {"at": fleet.svc[0], "pairs": [[fret.path_sha("recordings/walk-a/f.bin"), _sha(b"x")]]}))
    real = fret._filtered

    def resend(*a, **k):
        out = real(*a, **k)
        fleet.svc[0] += 5
        fleet.snapshot("jetson", {"recordings/walk-a/f.bin": b"x", "recordings/k.bin": b"k"})
        return out

    monkeypatch.setattr(fret, "_filtered", resend)
    rep = fret.pass_rover(fleet.s3, BUCKET, "jetson")
    assert not rep["done"] and "changed" in rep["error"]
    monkeypatch.setattr(fret, "_filtered", real)
    # (2) an odd key appearing mid-pass
    real_versions = fret._blob_versions
    _inject(monkeypatch, lambda: fleet.s3.put_object(
        Bucket=BUCKET, Key="fleet/jetson/snapshots/zzz.json", Body=b"{}"))
    rep = fret.pass_rover(fleet.s3, BUCKET, "jetson")
    assert not rep["done"]
    # (3) with the odd key there, the forgets still apply; nothing is deleted
    monkeypatch.setattr(fret, "_blob_versions", real_versions)
    rep = fret.pass_rover(fleet.s3, BUCKET, "jetson")
    assert "no date" in rep["error"]
    assert all("recordings/walk-a/f.bin" not in [e[0] for e in fleet.manifest("jetson", p)]
               for p in fleet.pointers("jetson").values())


def test_review_the_part_whose_put_raised_is_rolled_back(fleet, monkeypatch):
    fleet.enrol("jetson")
    fleet.snapshot("jetson", {f"recordings/walk-a/f{i}.bin": b"%d" % i for i in range(30)})
    monkeypatch.setattr(fret, "PAIRS_PER_OBJECT", 10)
    real, n = fleet.s3.put_object, []

    def kept_then_raised(Bucket, Key, Body, **kw):
        out = real(Bucket=Bucket, Key=Key, Body=Body, **kw)
        if "/forget/" in Key:
            n.append(Key)
            if len(n) == 2:
                raise RuntimeError("read timeout after S3 kept it")
        return out

    monkeypatch.setattr(fleet.s3, "put_object", kept_then_raised)
    assert fleet.forget("jetson", ["recordings/walk-a"]).status_code == 503
    assert not [k for k in fleet.s3.objects if k.startswith("fleet/jetson/forget/")]
    assert not [k for k in fleet.s3.objects if k.startswith("fleet/jetson/erase/")]   # no marks left either


def test_review_a_same_manifest_resent_mid_pass_stops_the_collection(fleet, monkeypatch):
    fleet.enrol("jetson")
    files = {"recordings/k.bin": b"k"}
    fleet.snapshot("jetson", files)

    def resend():
        fleet.svc[0] += 5                          # the same manifest, a newer received_at
        fleet.snapshot("jetson", files)

    _inject(monkeypatch, resend)
    rep = fret.pass_rover(fleet.s3, BUCKET, "jetson")
    assert not rep["done"] and "changed" in rep["error"]


def test_review_a_pass_stopped_after_a_rewrite_still_erases_the_old_manifest(fleet):
    fleet.enrol("jetson")
    fleet.snapshot("jetson", {"recordings/walk-a/f.bin": b"x", "recordings/k.bin": b"k"})
    old = br.blob_key("jetson", fleet.pointers("jetson")[fleet.today()]["manifest_sha256"])
    fleet.s3.put_object(Bucket=BUCKET, Key="fleet/jetson/forget/x-0000.json", Body=json.dumps(
        {"at": fleet.svc[0], "pairs": [[fret.path_sha("recordings/walk-a/f.bin"), _sha(b"x")]]}))
    odd = "fleet/jetson/snapshots/zzz.json"
    fleet.s3.put_object(Bucket=BUCKET, Key=odd, Body=b"{}")
    rep = fret.pass_rover(fleet.s3, BUCKET, "jetson")     # rewrites, then stops at the odd key
    assert rep["rewritten"] == 1 and not rep["done"]
    fleet.s3.delete_object(Bucket=BUCKET, Key=odd)
    assert fret.pass_rover(fleet.s3, BUCKET, "jetson")["done"]
    assert not fleet.s3.any_version(old)
