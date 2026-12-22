# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_evaluation_shelf.py

3.330 criteria 1, 2, 3 and 7: the evaluation media under the recordings
bucket's `evaluations/` prefix, listed and opened through the walks
service (`control/evaluation_shelf.py`, `control/admin_server.py`).
Against an in-memory S3 double (`tests/test_walk_store.py`'s FakeS3) and a
temporary directory; nothing touches AWS.
"""

import datetime as dt
import os
import time
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from control import admin_server, evaluation_shelf as es
from control.walk_store import LocalWalkStore
from tests.test_walk_store import FakeS3


class FakeS3Dated(FakeS3):
    """FakeS3 with LastModified, and the presign parameters kept."""

    def __init__(self):
        super().__init__()
        self.presigned = []

    def list_objects_v2(self, **kw):
        out = super().list_objects_v2(**kw)
        for o in out["Contents"]:
            o["LastModified"] = dt.datetime(2026, 12, 3, tzinfo=dt.timezone.utc)
        return out

    def generate_presigned_url(self, op, Params, ExpiresIn):
        self.presigned.append((op, dict(Params), ExpiresIn))
        return super().generate_presigned_url(op, Params, ExpiresIn)


@pytest.fixture
def s3():
    fake = FakeS3Dated()
    for key in ["evaluations/mujoco-3329/videos/drake/board.mp4",
                "evaluations/mujoco-3329/videos/drake/meshcat-board.html",
                "evaluations/mujoco-3329/videos/mujoco/lip.mp4",
                "evaluations/inventory-namers-2026-10-10/full-res/frame1.jpg",
                "evaluations/inventory-namers-2026-10-10/README.md",
                "evaluations/odd name with spaces.mp4",
                "recordings/walk-1/frame-0000.jpg",
                "exports/walk-1.zip"]:
        fake.objects[key] = b"x" * 10
    return fake


# ---------- criterion 1: lists what is there ----------


def test_s3_lists_only_the_evaluations_prefix_across_pages(s3):
    listing = es.S3EvaluationShelf("test-bucket", client=s3).list()
    keys = [o["key"] for o in listing["objects"]]
    assert keys == sorted(k for k in s3.objects
                          if k.startswith("evaluations/") and " " not in k)
    assert s3.calls.count("list_objects_v2") > 1           # FakeS3 pages at 2
    assert listing["truncated"] is False
    assert listing["location"] == "s3://test-bucket/evaluations/"
    board = next(o for o in listing["objects"] if o["name"] == "board.mp4")
    assert board == {"key": "evaluations/mujoco-3329/videos/drake/board.mp4",
                     "folder": "evaluations/mujoco-3329/videos/drake",
                     "name": "board.mp4", "size": 10, "kind": "video",
                     "modified": dt.datetime(2026, 12, 3, tzinfo=dt.timezone.utc).timestamp()}
    kinds = {o["name"]: o["kind"] for o in listing["objects"]}
    assert kinds["meshcat-board.html"] == "page"
    assert kinds["frame1.jpg"] == "image"
    assert kinds["README.md"] == "text"


def test_s3_stops_at_the_cap_and_says_so(monkeypatch, s3):
    monkeypatch.setattr(es, "MAX_OBJECTS", 3)
    listing = es.S3EvaluationShelf("test-bucket", client=s3).list()
    assert len(listing["objects"]) == 3 and listing["truncated"] is True
    assert listing["skipped"] == 1                     # the name with spaces


def test_the_cap_keeps_the_newest_not_the_first_by_name(monkeypatch):
    """Review finding: a cap in key order hid a late-sorting new folder."""
    class Dated(FakeS3Dated):
        def list_objects_v2(self, **kw):
            out = FakeS3.list_objects_v2(self, **kw)
            for o in out["Contents"]:
                day = 20 if o["Key"].startswith("evaluations/zz-new/") else 1
                o["LastModified"] = dt.datetime(2026, 11, day, tzinfo=dt.timezone.utc)
            return out
    fake = Dated()
    for i in range(6):
        fake.objects[f"evaluations/aa-old/f{i}.png"] = b"x"
    fake.objects["evaluations/zz-new/board.mp4"] = b"x"
    monkeypatch.setattr(es, "MAX_OBJECTS", 3)
    keys = [o["key"] for o in es.S3EvaluationShelf("test-bucket", client=fake).list()["objects"]]
    assert keys[0] == "evaluations/zz-new/board.mp4" and len(keys) == 3


def test_an_s3_failure_is_a_503_not_a_500(tmp_path):
    class Refusing(FakeS3Dated):
        def list_objects_v2(self, **kw):
            raise RuntimeError("AccessDenied")

        def generate_presigned_url(self, *a, **kw):
            raise RuntimeError("NoCredentials")
    c = TestClient(admin_server.create_app(
        store=LocalWalkStore(tmp_path), shelf=es.S3EvaluationShelf("b", client=Refusing())))
    assert c.get("/recording/evaluations").status_code == 503
    assert c.get("/recording/evaluations/url",
                 params={"key": "evaluations/x/a.mp4"}).status_code == 503


def test_local_lists_the_directory_evaluations_dir_names(tmp_path, monkeypatch):
    (tmp_path / "evaluations" / "a" / "b").mkdir(parents=True)
    (tmp_path / "evaluations" / "a" / "b" / "v.mp4").write_bytes(b"123")
    (tmp_path / "evaluations" / "a" / "page.html").write_text("<p>")
    (tmp_path / "evaluations" / "a" / "odd name.mp4").write_bytes(b"1")
    os.utime(tmp_path / "evaluations" / "a" / "b" / "v.mp4", (2_000_000_000, 2_000_000_000))
    os.utime(tmp_path / "evaluations" / "a" / "page.html", (1_000_000_000, 1_000_000_000))
    (tmp_path / "recordings").mkdir()
    monkeypatch.setenv("EVALUATIONS_DIR", str(tmp_path))
    shelf = es.shelf_from_config({"recording_dir": str(tmp_path / "recordings")})
    listing = shelf.list()
    assert [(o["key"], o["size"], o["kind"]) for o in listing["objects"]] == [
        ("evaluations/a/b/v.mp4", 3, "video"), ("evaluations/a/page.html", 3, "page")]
    assert listing["skipped"] == 1
    monkeypatch.setattr(es, "MAX_OBJECTS", 1)
    assert shelf.list()["truncated"] is True


def test_local_with_no_directory_lists_nothing(tmp_path):
    assert es.LocalEvaluationShelf(tmp_path).list()["objects"] == []


def test_local_is_opt_in_and_never_reads_beside_recording_dir(tmp_path, monkeypatch):
    """Amendment 2 (Thermos): with EVALUATIONS_DIR unset a dev server lists
    and serves nothing, even with an evaluations/ folder beside recordings/
    (on a checkout, the repo's own)."""
    monkeypatch.delenv("EVALUATIONS_DIR", raising=False)
    (tmp_path / "evaluations" / "x").mkdir(parents=True)
    (tmp_path / "evaluations" / "x" / "map.png").write_bytes(b"floor plan")
    (tmp_path / "recordings").mkdir()
    config = tmp_path / "robot.yaml"
    config.write_text(f"brain:\n  recording_dir: {tmp_path / 'recordings'}\n")
    c = TestClient(admin_server.create_app(config_path=str(config)))
    assert c.get("/recording/evaluations").json()["objects"] == []
    assert c.get("/recording/evaluations/file",
                 params={"key": "evaluations/x/map.png"}).status_code == 400


def test_a_unicode_digit_token_is_a_401_not_a_500(app_client, monkeypatch):
    monkeypatch.setenv("APP_SHARED_SECRET", "right")
    assert app_client.get("/recording/evaluations/file",
                          params={"key": "evaluations/sim/board.mp4", "t": "\u00b2.ab"}).status_code == 401


def test_the_backend_follows_recording_backend():
    assert isinstance(es.shelf_from_config({"recording_backend": "s3", "recording_bucket": "b"}),
                      es.S3EvaluationShelf)
    with pytest.raises(es.EvaluationShelfError):
        es.shelf_from_config({"recording_backend": "s3", "recording_bucket": ""})


# ---------- criterion 2: a link that works, and only for what is listed ----------


@pytest.mark.parametrize("key,ct", [
    ("evaluations/x/board.mp4", "video/mp4"),
    ("evaluations/x/meshcat.html", "text/html; charset=utf-8"),
    ("evaluations/x/f.png", "image/png"),
    ("evaluations/x/r.json", "application/json"),
    ("evaluations/x/report.pdf", "application/pdf"),
])
def test_the_link_is_typed_by_extension(s3, key, ct):
    es.S3EvaluationShelf("test-bucket", client=s3).url(key)
    op, params, expires = s3.presigned[-1]
    assert (op, params["Key"], params["ResponseContentType"], expires) == \
        ("get_object", key, ct, 900)
    assert "ResponseContentDisposition" not in params


def test_an_unknown_type_is_downloaded(s3):
    es.S3EvaluationShelf("test-bucket", client=s3).url("evaluations/x/data.npz")
    params = s3.presigned[-1][1]
    assert params["ResponseContentDisposition"] == 'attachment; filename="data.npz"'
    assert "ResponseContentType" not in params


HOSTILE = [
    "", "recordings/walk-1/frame-0000.jpg", "exports/walk-1.zip", "evaluations",
    "evaluations/", "/evaluations/x.mp4", "evaluations//x.mp4", "evaluations/x/",
    "evaluations/../recordings/w/f.jpg", "evaluations/./x.mp4", "evaluations/a\\b.mp4",
    "evaluations/a\x00.mp4", "evaluations/a b.mp4", "evaluations/" + "a" * 510,
    "evaluations/" + "/".join(["d"] * 8) + "/x.mp4", "Evaluations/x.mp4",
]


@pytest.mark.parametrize("key", HOSTILE)
def test_a_hostile_key_never_reaches_s3(s3, key):
    with pytest.raises(es.EvaluationShelfError):
        es.S3EvaluationShelf("test-bucket", client=s3).url(key)
    assert s3.presigned == []


# ---------- the routes ----------


@pytest.fixture
def app_client(tmp_path, monkeypatch):
    monkeypatch.setenv("EVALUATIONS_DIR", str(tmp_path))
    (tmp_path / "recordings").mkdir()
    ev = tmp_path / "evaluations" / "sim"
    ev.mkdir(parents=True)
    (ev / "board.mp4").write_bytes(b"MP4")
    (ev / "replay.html").write_text("<script>1</script>")
    (ev / "blob.npz").write_bytes(b"NPZ")
    config = tmp_path / "robot.yaml"
    config.write_text(f"brain:\n  recording_dir: {tmp_path / 'recordings'}\n")
    return TestClient(admin_server.create_app(config_path=str(config)))


def test_the_routes_list_and_open_through_the_local_backend(app_client):
    listing = app_client.get("/recording/evaluations").json()
    assert sorted(o["name"] for o in listing["objects"]) == ["blob.npz", "board.mp4", "replay.html"]
    link = app_client.get("/recording/evaluations/url",
                          params={"key": "evaluations/sim/board.mp4"}).json()
    assert link["expires_in"] == 900
    assert link["url"].startswith("/recording/evaluations/file?key=evaluations/sim/board.mp4")
    r = app_client.get(link["url"])
    assert r.status_code == 200 and r.content == b"MP4"
    assert r.headers["content-type"] == "video/mp4"


def test_a_bad_key_is_a_400_on_both_routes(app_client):
    for key in HOSTILE:
        assert app_client.get("/recording/evaluations/url", params={"key": key}).status_code == 400
        assert app_client.get("/recording/evaluations/file", params={"key": key}).status_code == 400


def test_a_missing_object_is_a_404(app_client):
    assert app_client.get("/recording/evaluations/file",
                          params={"key": "evaluations/sim/none.mp4"}).status_code == 404


def test_the_s3_backend_answers_with_a_presigned_link(tmp_path, s3):
    store = LocalWalkStore(tmp_path)
    c = TestClient(admin_server.create_app(
        store=store, shelf=es.S3EvaluationShelf("test-bucket", client=s3)))
    assert len(c.get("/recording/evaluations").json()["objects"]) == 5
    url = c.get("/recording/evaluations/url",
                params={"key": "evaluations/mujoco-3329/videos/drake/board.mp4"}).json()["url"]
    assert url.startswith("https://presigned/evaluations/mujoco-3329/videos/drake/board.mp4")
    # The file route is the local backend's only.
    assert c.get("/recording/evaluations/file",
                 params={"key": "evaluations/mujoco-3329/videos/drake/board.mp4"}).status_code == 404


# ---------- criterion 7: a local page never runs on the console's origin ----------


def test_every_local_object_is_sandboxed(app_client):
    """Amendment 1 (review): an SVG opened as a document runs scripts too,
    so every type gets the sandbox, not only HTML."""
    for key in ["evaluations/sim/replay.html", "evaluations/sim/blob.npz",
                "evaluations/sim/board.mp4"]:
        r = app_client.get("/recording/evaluations/file", params={"key": key})
        assert r.headers["content-security-policy"] == "sandbox allow-scripts", key
        assert r.headers["x-content-type-options"] == "nosniff"
    blob = app_client.get("/recording/evaluations/file", params={"key": "evaluations/sim/blob.npz"})
    assert "attachment" in blob.headers["content-disposition"]
    assert es.kind("evaluations/x/report.pdf") == "page"


def test_a_symlinked_folder_cannot_reach_outside_the_shelf(tmp_path, monkeypatch):
    (tmp_path / "recordings").mkdir()
    (tmp_path / "evaluations").mkdir()
    secret = tmp_path / "outside"
    secret.mkdir()
    (secret / "keys.txt").write_text("secret")
    (tmp_path / "evaluations" / "out").symlink_to(secret, target_is_directory=True)
    monkeypatch.setenv("EVALUATIONS_DIR", str(tmp_path))
    config = tmp_path / "robot.yaml"
    config.write_text(f"brain:\n  recording_dir: {tmp_path / 'recordings'}\n")
    c = TestClient(admin_server.create_app(config_path=str(config)))
    assert c.get("/recording/evaluations/file",
                 params={"key": "evaluations/out/keys.txt"}).status_code == 400
    assert c.get("/recording/evaluations").json()["objects"] == []


# ---------- criterion 3: behind the secret ----------


def test_the_routes_are_behind_the_secret(app_client, monkeypatch):
    monkeypatch.setenv("APP_SHARED_SECRET", "right")
    key = {"key": "evaluations/sim/board.mp4"}
    for path, params in [("/recording/evaluations", {}),
                         ("/recording/evaluations/url", key),
                         ("/recording/evaluations/file", key)]:
        assert app_client.get(path, params=params).status_code == 401
        assert app_client.get(path, params=params,
                              headers={"x-app-secret": "wrong"}).status_code == 401
        assert app_client.get(path, params=params,
                              headers={"x-app-secret": "right"}).status_code == 200


def test_a_local_link_carries_a_token_a_video_tag_can_use(app_client, monkeypatch):
    """A <video src> sends no header: the link's token stands in for it,
    for that key and until it expires."""
    monkeypatch.setenv("APP_SHARED_SECRET", "right")
    url = app_client.get("/recording/evaluations/url", params={"key": "evaluations/sim/board.mp4"},
                         headers={"x-app-secret": "right"}).json()["url"]
    assert app_client.get(url).status_code == 200
    token = parse_qs(urlparse(url).query)["t"][0]
    # Not for another key.
    assert app_client.get("/recording/evaluations/file",
                          params={"key": "evaluations/sim/replay.html", "t": token}).status_code == 401
    # Not once expired, and not forged.
    monkeypatch.setattr(admin_server.time, "time", lambda: time.time_ns() / 1e9 + 901)
    assert app_client.get(url).status_code == 401
    assert app_client.get("/recording/evaluations/file",
                          params={"key": "evaluations/sim/board.mp4",
                                  "t": "99999999999.deadbeef"}).status_code == 401


def test_no_token_is_minted_without_a_secret(app_client):
    url = app_client.get("/recording/evaluations/url",
                         params={"key": "evaluations/sim/board.mp4"}).json()["url"]
    assert url.endswith("&t=")
    assert app_client.get(url).status_code == 200


# ---------- 3.395: an overall deadline across pages ----------


class StallingS3(FakeS3Dated):
    """Pages normally; from page `stall_from` (1-based) each call blocks."""

    def __init__(self, stall_from, stall_s=5.0):
        super().__init__()
        self.stall_from, self.stall_s, self.n = stall_from, stall_s, 0

    def list_objects_v2(self, **kw):
        self.n += 1
        if self.n >= self.stall_from:
            import time as _t
            _t.sleep(self.stall_s)
        return FakeS3.list_objects_v2(self, **kw)


def _stall_fake(stall_from):
    fake = StallingS3(stall_from)
    for i in range(7):
        fake.objects[f"evaluations/a/f{i}.png"] = b"x"
    return fake


def test_a_stalled_second_page_returns_the_first_within_the_deadline():
    import time
    fake = _stall_fake(2)
    t0 = time.monotonic()
    listing = es.S3EvaluationShelf("b", client=fake, deadline_s=0.3).list()
    took = time.monotonic() - t0
    assert took < 0.3 + 0.5
    assert listing["deadline_hit"] is True and listing["truncated"] is True
    assert len(listing["objects"]) == 2               # FakeS3 pages at 2


def test_a_stalled_first_page_is_an_error_within_the_deadline():
    import time
    fake = _stall_fake(1)
    t0 = time.monotonic()
    with pytest.raises(es.EvaluationShelfError, match="timed out"):
        es.S3EvaluationShelf("b", client=fake, deadline_s=0.3).list()
    assert time.monotonic() - t0 < 0.3 + 0.5


def test_the_worker_asks_for_no_page_after_the_deadline():
    import time
    fake = StallingS3(2, stall_s=0.6)
    for i in range(9):
        fake.objects[f"evaluations/a/f{i}.png"] = b"x"
    es.S3EvaluationShelf("b", client=fake, deadline_s=0.2).list()
    time.sleep(1.0)                                   # the stalled call ends
    assert fake.n == 2


def test_the_normal_path_is_unchanged_under_the_deadline(s3):
    listing = es.S3EvaluationShelf("test-bucket", client=s3, deadline_s=5).list()
    assert listing["deadline_hit"] is False and listing["truncated"] is False
    assert listing["skipped"] == 1 and len(listing["objects"]) >= 3


def test_a_late_worker_error_is_the_real_error_not_a_timeout(monkeypatch):
    """Review 3.395: an error landing just after the wait was reported as a timeout."""
    class Late(FakeS3Dated):
        def list_objects_v2(self, **kw):
            time.sleep(0.25)
            raise RuntimeError("AccessDenied")
    shelf = es.S3EvaluationShelf("b", client=Late(), deadline_s=0.2)
    import threading
    orig = threading.Event.wait

    def wait(self, timeout=None):
        r = orig(self, timeout)
        if not r:
            time.sleep(0.15)      # the worker ends between the wait and the lock
        return r
    monkeypatch.setattr(threading.Event, "wait", wait)
    with pytest.raises(es.EvaluationShelfError, match="RuntimeError"):
        shelf.list()


# ---------- 3.407: one listing in flight, and s3v4 ----------


class GatedS3(FakeS3Dated):
    """Every page call waits on `gate`; `pages_asked` counts them."""

    def __init__(self, fail=False):
        super().__init__()
        import threading
        self.gate, self.pages_asked, self.fail = threading.Event(), 0, fail
        for i in range(3):
            self.objects[f"evaluations/a/f{i}.png"] = b"x"

    def list_objects_v2(self, **kw):
        self.pages_asked += 1
        self.gate.wait(10)
        if self.fail:
            raise RuntimeError("AccessDenied")
        return FakeS3.list_objects_v2(self, **kw)


def _workers():
    import threading
    return [t for t in threading.enumerate() if t.name == "evaluation-shelf-list"]


def _call_together(shelf, n):
    """`n` threads calling list(); returns them and their (result, error) rows."""
    import threading
    out = []

    def call():
        try:
            out.append((shelf.list(), None))
        except es.EvaluationShelfError as e:
            out.append((None, e))

    threads = [threading.Thread(target=call) for _ in range(n)]
    for t in threads:
        t.start()
    return threads, out


@pytest.fixture
def no_leftover_workers():
    for t in _workers():                     # the stall tests above end by themselves
        t.join(10)


@pytest.mark.timing
def test_ten_concurrent_calls_share_one_worker(no_leftover_workers):
    fake = GatedS3()
    shelf = es.S3EvaluationShelf("b", client=fake, deadline_s=5)
    threads, out = _call_together(shelf, 10)
    time.sleep(0.3)
    assert fake.pages_asked == 1 and len(_workers()) == 1
    fake.gate.set()
    for t in threads:
        t.join(10)
    assert len(out) == 10 and all(e is None and r == out[0][0] for r, e in out)
    assert len(out[0][0]["objects"]) == 3 and out[0][0]["deadline_hit"] is False
    assert fake.pages_asked == 2                    # two pages, read once


@pytest.mark.timing
def test_ten_calls_on_a_stalled_page_share_the_deadline_answer(no_leftover_workers):
    fake = GatedS3()
    shelf = es.S3EvaluationShelf("b", client=fake, deadline_s=0.4)
    t0 = time.monotonic()
    threads, out = _call_together(shelf, 10)
    for t in threads:
        t.join(10)
    assert time.monotonic() - t0 < 0.4 + 0.5
    assert len(out) == 10 and all("timed out" in str(e) for _, e in out)
    # A refresh while that worker is still blocked starts no second one.
    t1 = time.monotonic()
    with pytest.raises(es.EvaluationShelfError, match="timed out"):
        shelf.list()
    assert time.monotonic() - t1 < 0.4 + 0.5
    assert fake.pages_asked == 1 and len(_workers()) == 1
    fake.gate.set()


@pytest.mark.timing
def test_a_call_after_an_expired_listing_waits_for_it_then_lists_afresh(no_leftover_workers):
    import threading
    fake = GatedS3()
    shelf = es.S3EvaluationShelf("b", client=fake, deadline_s=0.3)
    with pytest.raises(es.EvaluationShelfError):
        shelf.list()
    threading.Timer(0.1, fake.gate.set).start()
    listing = shelf.list()                    # not the old timeout
    assert len(listing["objects"]) == 3 and listing["deadline_hit"] is False


def test_nothing_is_kept_after_a_listing_ends():
    fake = GatedS3()
    fake.gate.set()
    shelf = es.S3EvaluationShelf("b", client=fake, deadline_s=5)
    assert len(shelf.list()["objects"]) == 3
    fake.objects["evaluations/a/new.png"] = b"x"
    assert len(shelf.list()["objects"]) == 4


@pytest.mark.timing
def test_a_listing_error_reaches_every_waiter_and_the_next_call_lists_again(
        no_leftover_workers):
    fake = GatedS3(fail=True)
    shelf = es.S3EvaluationShelf("b", client=fake, deadline_s=5)
    threads, out = _call_together(shelf, 10)
    time.sleep(0.3)
    fake.gate.set()
    for t in threads:
        t.join(10)
    assert fake.pages_asked == 1
    assert len(out) == 10 and all("RuntimeError" in str(e) for _, e in out)
    fake.fail = False
    assert len(shelf.list()["objects"]) == 3


def test_the_links_are_signed_with_s3v4(monkeypatch):
    for k, v in (("AWS_ACCESS_KEY_ID", "AKIDEXAMPLE"), ("AWS_SECRET_ACCESS_KEY", "x"),
                 ("AWS_DEFAULT_REGION", "us-east-1")):
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("AWS_SESSION_TOKEN", raising=False)
    shelf = es.S3EvaluationShelf("bk")
    config = shelf.client.meta.config
    assert config.signature_version == "s3v4"
    assert (config.connect_timeout, config.read_timeout) == (3, 10)
    assert "X-Amz-Algorithm=AWS4-HMAC-SHA256" in shelf.url("evaluations/a/b.png")


class PacedS3(FakeS3Dated):
    """The first page call waits on `gate`; each later one takes 0.2 s."""

    def __init__(self):
        super().__init__()
        import threading
        self.gate, self.pages_asked = threading.Event(), 0
        for i in range(3):
            self.objects[f"evaluations/a/f{i}.png"] = b"x"

    def list_objects_v2(self, **kw):
        self.pages_asked += 1
        if self.pages_asked == 1:
            self.gate.wait(10)
        else:
            time.sleep(0.2)
        return FakeS3.list_objects_v2(self, **kw)


@pytest.mark.timing
def test_a_late_refresh_with_little_time_left_does_not_cut_short_the_next(
        no_leftover_workers):
    """Review 3.407: the new listing inherited its starter's leftover time."""
    import threading
    fake = PacedS3()
    shelf = es.S3EvaluationShelf("b", client=fake, deadline_s=1.0)
    with pytest.raises(es.EvaluationShelfError):
        shelf.list()                          # t=1.0
    time.sleep(0.2)
    early, out = _call_together(shelf, 1)     # t=1.2, waits for the old worker
    time.sleep(0.8)
    fake.gate.set()                           # t=2.0: `early` has 0.2 s left
    time.sleep(0.1)
    listing = shelf.list()                    # joins the listing `early` started
    early[0].join(10)
    assert len(listing["objects"]) == 3 and listing["deadline_hit"] is False
    assert out[0][1] is not None              # its own time ran out first


@pytest.mark.timing
def test_a_listing_every_caller_left_stops_at_its_deadline(no_leftover_workers):
    """Review 3.407: a starter short of time left nobody to stop the worker."""
    import threading

    class Endless(FakeS3Dated):
        def __init__(self):
            super().__init__()
            self.gate, self.pages_asked = threading.Event(), 0
            for i in range(80):                # 40 pages
                self.objects[f"evaluations/a/f{i:02d}.png"] = b"x"

        def list_objects_v2(self, **kw):
            self.pages_asked += 1
            if self.pages_asked == 1:
                self.gate.wait(10)
            else:
                time.sleep(0.1)
            return FakeS3.list_objects_v2(self, **kw)

    fake = Endless()
    shelf = es.S3EvaluationShelf("b", client=fake, deadline_s=1.0)
    with pytest.raises(es.EvaluationShelfError):
        shelf.list()                          # t=1.0
    early, _ = _call_together(shelf, 1)       # waits for the old worker
    time.sleep(0.8)
    fake.gate.set()                           # t=1.8: `early` has 0.2 s left
    early[0].join(10)                         # and no one else calls
    for t in _workers():
        t.join(3)                             # the new listing ends by t=2.9
    assert not _workers()
    assert 1 < fake.pages_asked <= 1 + 11     # a new listing ran its own 1 s, not 40 pages

