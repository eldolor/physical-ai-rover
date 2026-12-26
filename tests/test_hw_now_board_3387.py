# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.387 criterion 1: the board's logger posts its newest row every 30 s
(`tools/jetson/hw_metrics.py` NowPoster), one try each, off the row
writer's path; the payload from a real row is small and carries only the
listed fields, which the walks API takes as they are."""

import json
import pathlib
import threading
import time

import pytest

from control import hw_rollup_routes as hrr
from tools.jetson import hw_metrics as hm

FIXTURE = pathlib.Path(__file__).parent / "fixtures" / "hw_row_3387.json"


def _row():
    row = json.loads(FIXTURE.read_text())
    row.pop("_note", None)
    return row


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def test_the_first_post_is_a_full_period_after_the_first_row_then_every_30_s():
    clock, sent = Clock(), []
    p = hm.NowPoster(lambda body: sent.append((clock.t, body)), 30.0, clock)
    assert p.tick() is False                      # no row yet
    times = []
    for s in range(0, 121):                       # a row a second for 2 minutes
        clock.t = 1000.0 + s
        p.offer({**_row(), "wall": 5000.0 + s})
        p.tick()
    times = [t - 1000.0 for t, _ in sent]
    assert times == [30.0, 60.0, 90.0, 120.0]
    assert all(b - a >= 29.0 for a, b in zip(times, times[1:]))
    assert sent[-1][1]["wall"] == 5120.0          # the newest row, not the one it was due on


def test_a_failed_post_is_dropped_and_the_next_goes_a_period_later():
    clock, calls, logs = Clock(), [], []

    def send(body):
        calls.append(clock.t)
        if len(calls) == 1:
            raise OSError("no route")
    p = hm.NowPoster(send, 30.0, clock, log=logs.append)
    for s in range(0, 61):
        clock.t = 1000.0 + s
        p.offer(_row())
        p.tick()
    assert calls == [1030.0, 1060.0]              # no retry at 1031
    assert p.failed == 1 and p.sent == 1
    assert len(logs) == 1 and "OSError" in logs[0]


def _hung_post():
    """A poster whose one post is hanging in its own thread."""
    release = threading.Event()
    p = hm.NowPoster(lambda body: release.wait(10), every=0.05)
    p.offer(_row())
    time.sleep(0.06)
    t = threading.Thread(target=p.tick, daemon=True)
    t.start()
    time.sleep(0.05)
    assert t.is_alive()                           # the post is hanging
    return p, t, release


def test_rows_keep_landing_while_a_post_hangs_10_s():
    """The poster's thread holds the hang; the post ends once released."""
    p, t, release = _hung_post()
    for _ in range(200):
        p.offer(_row())
    assert t.is_alive()                           # the offers did not wait it out
    release.set()
    t.join(2)
    assert not t.is_alive()


@pytest.mark.timing      # 3.255: a wall-clock bar; in ready's serial pass
def test_offers_never_wait_on_a_hanging_post():
    p, t, release = _hung_post()
    row = _row()                                  # built before the clock: only offer() is timed
    started = time.monotonic()
    for _ in range(200):
        p.offer(row)
    assert time.monotonic() - started < 0.05      # 200 offers, no wait
    release.set()
    t.join(2)


def test_the_payload_from_a_real_row_is_at_most_2_kb_and_holds_only_the_listed_fields():
    row = _row()
    # The worst case: the full stack running, as on 2026-12-19 (robot,
    # brain, ROS and proxy beside the logger), and a mission id.
    row["procs"] = {**row.get("procs", {}),
                    **{svc: {"cpu_pct": 103.0, "rss_mb": 1959.0, "pids": 13}
                       for svc in ("robot", "brain", "ros", "proxy", "local_vlm")}}
    row["mission"] = {"mission_id": "20261219t160000.000000z-blue-running-shoes", "running": True,
                      "elapsed_s": 50.0, "cloud_calls": 3}
    row["robot"] = {"wheel_loop": {"late_ticks": 4}, "battery": {"v": 11.9}}
    body = hm.snapshot(row)
    raw = json.dumps(body, separators=(",", ":"))
    assert len(raw) <= 2048, len(raw)
    assert set(body) == {"schema", "wall", "uptime_s", "boot_id", "mission_id", "metrics"}
    assert body["metrics"] and all(k.startswith(hm.NOW_FAMILIES) for k in body["metrics"])
    assert "robot.wheel.late_ticks" not in body["metrics"]        # not a listed family
    assert body["metrics"]["temp.tj"][1] == "C"
    assert body["mission_id"].endswith("blue-running-shoes")
    # The route takes it whole: nothing of it is dropped there.
    snap = hrr.HwNow.model_validate(body)
    assert set(snap.metrics) == set(body["metrics"])


def test_the_board_and_the_route_name_the_same_families():
    assert hm.NOW_FAMILIES == hrr.NOW_FAMILIES


def test_the_snapshot_url_sits_beside_the_rollup_url():
    assert hm.now_url_for("https://x.example/metrics/hw-rollups") == "https://x.example/metrics/hw-now"
    assert hm.now_url_for("https://x.example/metrics/hw-rollups/") == "https://x.example/metrics/hw-now"
    with pytest.raises(ValueError):
        hm.now_url_for("https://x.example/metrics/other")


def test_the_sender_posts_json_with_the_rover_token(monkeypatch):
    seen = {}

    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b"{}"

    def urlopen(req, timeout):
        seen.update(url=req.full_url, data=req.data, token=req.get_header("X-rover-token"),
                    timeout=timeout)
        return Resp()
    monkeypatch.setattr(hm.urllib.request, "urlopen", urlopen)
    hm.now_sender("https://x.example/metrics/hw-now", "tok")({"schema": 1, "wall": 1.0, "metrics": {}})
    assert seen["url"].endswith("/hw-now") and seen["token"] == "tok" and seen["timeout"] == 10.0
    assert json.loads(seen["data"]) == {"schema": 1, "wall": 1.0, "metrics": {}}


def test_main_runs_the_poster_beside_the_rows(tmp_path, monkeypatch):
    """The logger's own loop: rows land, and a snapshot goes once due."""
    posted = []
    monkeypatch.setattr(hm, "now_sender", lambda url, token: (lambda body: posted.append((url, body))))
    monkeypatch.setattr(hm, "rollup_sender", lambda url, token: (lambda name, body: None))
    tok = tmp_path / "tok"
    tok.write_text("ROVER_TOKEN=abc\n")
    tok.chmod(0o600)
    rc = hm.main(["--dir", str(tmp_path / "m"), "--interval", "0.05", "--count", "30",
                  "--robot-url", "http://127.0.0.1:9", "--brain-url", "http://127.0.0.1:9/brain",
                  "--rollup-url", "https://x.example/metrics/hw-rollups",
                  "--rover-token", str(tok), "--now-every", "0.5", "--no-rollups"])
    assert rc == 0
    rows = [json.loads(line) for f in (tmp_path / "m").glob("hw-*.jsonl") for line in f.read_text().splitlines()]
    assert sum(1 for r in rows if r.get("kind") == "sample") == 30
    time.sleep(0.2)
    assert posted and posted[0][0] == "https://x.example/metrics/hw-now"
    assert posted[0][1]["schema"] == 1


def test_a_mission_id_too_long_for_the_route_is_left_out():
    row = {**_row(), "mission": {"mission_id": "m" * 161}}
    assert hm.snapshot(row)["mission_id"] is None
    row["mission"]["mission_id"] = "m" * 160
    assert hm.snapshot(row)["mission_id"] == "m" * 160
    hrr.HwNow.model_validate(hm.snapshot(row))


def test_now_every_refuses_nan_and_negatives(tmp_path):
    for bad in ("nan", "-1"):
        with pytest.raises(SystemExit):
            hm.main(["--dir", str(tmp_path), "--now-every", bad, "--count", "1"])


def test_each_outage_is_logged_once_at_its_start():
    clock, logs, fail = Clock(), [], {"on": True}

    def send(body):
        if fail["on"]:
            raise OSError("down")
    p = hm.NowPoster(send, 30.0, clock, log=logs.append)
    p.offer(_row())
    for k in range(5):                            # an outage of 5
        clock.t += 30
        p.tick()
    fail["on"] = False
    clock.t += 30
    p.tick()                                      # back
    fail["on"] = True
    clock.t += 30
    p.tick()                                      # a second outage
    assert len(logs) == 2 and "(1 in a row)" in logs[1]
