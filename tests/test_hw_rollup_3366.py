# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.366 criterion 4: water-mark rollups, latest.json, the outbox and the
per-service process readings."""

import json
import os
import threading

import pytest

from tools.jetson import hw_metrics as hm
from tools.jetson import hw_rollup as hr

DEC9 = 1796774400.0             # 2026-12-09 00:00:00 UTC


def _row(wall, tj=50.0, avail=1000, mission=None, late=0, **extra):
    row = {"kind": "sample", "schema": 1, "wall": wall, "boot_id": "b1",
           "temp_c": {"tj-thermal": tj, "cv0-thermal": None},
           "rails": {"VDD_IN": {"mv": 5000.0, "ma": 1000.0, "mw": 5000.0}},
           "cpu": {"busy_pct": {"0": 10.0, "1": 30.0}, "mhz": {"0": 730, "1": 1500}},
           "gpu_load_pct": 0.0, "mem_mb": {"available": avail, "swap_used": 100},
           "fan": {"pwm": 70.0, "rpm": 1500.0}, "load": [1.0, 1.0, 1.0],
           "throttle": {"cpu-throttle-alert": 0.0, "pwm-fan": 2.0},
           "procs": {"robot": {"cpu_pct": 12.5, "rss_mb": 300.0, "pids": 1}},
           "robot": {"wheel_loop": {"late_ticks": late, "max_dt_s": 0.051},
                     "battery": {"v": 11.2}, "identity": {"git_revision": "abc"},
                     "depth": None},
           "brain": {"status": "ok", "seconds_since_last_tick": 0.2}}
    if mission is not None:
        row["mission"] = mission
    row.update(extra)
    return row


def test_metrics_of_names_values_and_units():
    m = hr.metrics_of(_row(DEC9, mission={"mission_id": "m1", "running": True,
                                         "elapsed_s": 5.0, "cloud_calls": 2}))
    assert m["temp.tj"] == (50.0, "C")
    assert "temp.cv0" not in m                                   # unreadable: left out, not 0
    assert m["power.VDD_IN"] == (5000.0, "mW")
    assert m["cpu.busy_avg"] == (20.0, "%") and m["cpu.busy_max"] == (30.0, "%")
    assert m["cpu.mhz_max"] == (1500.0, "MHz")
    assert m["mem.available"] == (1000.0, "MB")
    assert m["throttle.max"] == (0.0, "state")                   # the fan's state is not a throttle
    assert m["proc.robot.cpu"] == (12.5, "%") and m["proc.robot.rss"] == (300.0, "MB")
    assert m["robot.wheel.max_dt"] == (51.0, "ms")
    assert m["robot.battery"] == (11.2, "V")
    assert "robot.depth.age" not in m                            # depth off: None, left out
    assert m["mission.cloud_calls"] == (2.0, "count")


def test_metrics_of_survives_errors_and_junk():
    m = hr.metrics_of({"kind": "sample", "wall": DEC9, "robot": {"error": "URLError"},
                       "temp_c": {"error": "TypeError"}, "cpu": {"busy_pct": [1, 2]},
                       "gpu_load_pct": float("nan"), "load": "x", "procs": None})
    assert m == {}


def test_a_rollups_marks_times_mean_and_count(tmp_path):
    r = hr.Rollups(str(tmp_path))
    for i, tj in enumerate([50.0, 55.5, 48.0, 52.0]):
        r.add(_row(DEC9 + 10 + i, tj=tj))
    d = r.day.to_dict()
    s = d["metrics"]["temp.tj"]
    assert (s["lo"], s["lo_at"], s["hi"], s["hi_at"]) == (48.0, DEC9 + 12, 55.5, DEC9 + 11)
    assert s["mean"] == pytest.approx(51.375) and s["n"] == 4 and s["unit"] == "C"
    assert d["rows"] == 4 and d["start_wall"] == DEC9 + 10 and d["end_wall"] == DEC9 + 13
    assert d["boot_ids"] == ["b1"] and d["revisions"] == ["abc"]


def test_a_mission_rollup_opens_and_closes_with_its_id(tmp_path):
    r = hr.Rollups(str(tmp_path))
    run = {"mission_id": "20261210T024355.81Z-Running shoes", "job": "find", "running": True}
    assert r.add(_row(DEC9 + 1)) == []                           # no mission
    assert r.add(_row(DEC9 + 2, tj=60.0, mission=run)) == []
    assert r.add(_row(DEC9 + 3, tj=58.0, mission=run)) == []
    closed = r.add(_row(DEC9 + 4))                               # the mission is over
    assert [c["kind"] for c in closed] == ["mission"]
    c = closed[0]
    assert c["id"] == run["mission_id"] and c["job"] == "find" and c["rows"] == 2
    assert c["metrics"]["temp.tj"]["hi"] == 60.0 and c["metrics"]["temp.tj"]["lo"] == 58.0
    name = "mission-20261210T024355.81Z-Running_shoes.json"
    for sub in ("rollups", "outbox"):
        with open(tmp_path / sub / name) as f:
            assert json.load(f) == c


def test_a_new_mission_id_closes_the_last_one(tmp_path):
    r = hr.Rollups(str(tmp_path))
    r.add(_row(DEC9 + 1, mission={"mission_id": "a", "running": True}))
    closed = r.add(_row(DEC9 + 2, mission={"mission_id": "b", "running": True, "job": "survey"}))
    assert [c["id"] for c in closed] == ["a"]
    assert r.mission.id == "b" and r.mission.job == "survey"


def test_a_finished_mission_still_reported_is_closed(tmp_path):
    r = hr.Rollups(str(tmp_path))
    r.add(_row(DEC9 + 1, mission={"mission_id": "a", "running": True}))
    closed = r.add(_row(DEC9 + 2, mission={"mission_id": "a", "running": False,
                                           "outcome": "found"}))
    assert [c["id"] for c in closed] == ["a"] and r.mission is None


def test_the_day_rollup_closes_at_utc_midnight(tmp_path):
    r = hr.Rollups(str(tmp_path))
    r.add(_row(DEC9 + 86399, tj=51.0))
    closed = r.add(_row(DEC9 + 86400, tj=40.0))
    assert [(c["kind"], c["id"]) for c in closed] == [("day", "20261209")]
    assert closed[0]["metrics"]["temp.tj"]["hi"] == 51.0
    assert r.day.id == "20261210"
    assert (tmp_path / "outbox" / "day-20261209.json").exists()


def test_open_rollups_carry_over_a_restart(tmp_path):
    r = hr.Rollups(str(tmp_path), save_every=1)
    run = {"mission_id": "m", "running": True}
    r.add(_row(DEC9 + 1, tj=70.0, mission=run))
    r2 = hr.Rollups(str(tmp_path))                               # the logger restarted
    r2.add(_row(DEC9 + 9, tj=40.0, mission=run))
    s = r2.mission.to_dict()["metrics"]["temp.tj"]
    assert (s["hi"], s["lo"], s["n"]) == (70.0, 40.0, 2)
    assert r2.day.to_dict()["rows"] == 2


def test_latest_json_holds_now_and_both_rollups(tmp_path):
    r = hr.Rollups(str(tmp_path))
    run = {"mission_id": "m", "running": True, "job": "find"}
    r.add(_row(DEC9 + 1, tj=61.0, mission=run))
    r.add(_row(DEC9 + 2, tj=59.0, mission=run))
    with open(tmp_path / "latest.json") as f:
        latest = json.load(f)
    assert latest["wall"] == DEC9 + 2 and latest["now"]["temp.tj"] == 59.0
    assert latest["units"]["temp.tj"] == "C"
    assert latest["mission"]["id"] == "m" and latest["mission"]["job"] == "find"
    assert latest["mission"]["metrics"]["temp.tj"] == {"lo": 59.0, "hi": 61.0,
                                                       "lo_at": DEC9 + 2, "hi_at": DEC9 + 1}
    assert latest["day"]["id"] == "20261209"
    assert latest["robot_error"] is None


def test_latest_json_is_replaced_whole(tmp_path):
    """A reader polling as fast as it can never sees a partial file."""
    r = hr.Rollups(str(tmp_path))
    r.add(_row(DEC9))
    stop = threading.Event()
    bad = []

    def reader():
        while not stop.is_set():
            try:
                with open(tmp_path / "latest.json") as f:
                    json.load(f)
            except ValueError as e:
                bad.append(e)

    t = threading.Thread(target=reader)
    t.start()
    try:
        for i in range(300):
            r.add(_row(DEC9 + i, tj=40.0 + i % 20))
    finally:
        stop.set()
        t.join()
    assert bad == []
    assert not [n for n in os.listdir(tmp_path) if n.startswith(".tmp-")]


class _Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def test_outbox_keeps_a_failed_send_and_sends_it_later(tmp_path):
    (tmp_path / "outbox").mkdir()
    (tmp_path / "outbox" / "day-20261209.json").write_text('{"kind": "day"}')
    sent, fail = [], {"on": True}

    def send(name, body):
        if fail["on"]:
            raise OSError("no network")
        sent.append((name, body))

    clock = _Clock()
    ob = hr.Outbox(str(tmp_path), send, backoff=30, max_backoff=100, clock=clock)
    assert ob.tick() == 0 and ob.pending() == ["day-20261209.json"]
    assert ob.last_error == "OSError: no network" and ob.wait == 30
    fail["on"] = False
    clock.t = 29
    assert ob.tick() == 0 and sent == []                          # still waiting out the backoff
    clock.t = 31
    assert ob.tick() == 1
    assert sent == [("day-20261209.json", {"kind": "day"})] and ob.pending() == []
    assert ob.last_error is None


def test_outbox_backoff_doubles_to_its_cap(tmp_path):
    (tmp_path / "outbox").mkdir()
    (tmp_path / "outbox" / "x.json").write_text("{}")
    clock = _Clock()

    def send(name, body):
        raise OSError("down")

    ob = hr.Outbox(str(tmp_path), send, backoff=30, max_backoff=100, clock=clock)
    waits = []
    for _ in range(4):
        ob.tick()
        waits.append(ob.wait)
        clock.t = ob.next_try
    assert waits == [30, 60, 100, 100]


def test_outbox_without_a_sender_keeps_everything(tmp_path):
    (tmp_path / "outbox").mkdir()
    (tmp_path / "outbox" / "x.json").write_text("{}")
    assert hr.Outbox(str(tmp_path), None).tick() == 0
    assert (tmp_path / "outbox" / "x.json").exists()


def test_outbox_sets_aside_an_unreadable_file(tmp_path):
    (tmp_path / "outbox").mkdir()
    (tmp_path / "outbox" / "x.json").write_text("{cut")
    ob = hr.Outbox(str(tmp_path), lambda n, b: None)
    assert ob.tick() == 0
    assert os.listdir(tmp_path / "outbox") == ["x.json.bad"]


def _proc(root, pid, cmd, utime, stime, rss_pages, start=100, cgroup="0::/user.slice\n"):
    d = os.path.join(root, "proc", str(pid))
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "cmdline"), "w") as f:
        f.write(cmd.replace(" ", "\0") + "\0")
    with open(os.path.join(d, "cgroup"), "w") as f:
        f.write(cgroup)
    fields = ["S", "1"] + ["0"] * 9 + [str(utime), str(stime)] + ["0"] * 6 + [str(start)]
    with open(os.path.join(d, "stat"), "w") as f:
        f.write(f"{pid} (py thon) " + " ".join(fields) + " 0 0\n")
    with open(os.path.join(d, "statm"), "w") as f:
        f.write(f"9999 {rss_pages} 0 0 0 0 0\n")


def test_procs_cpu_and_rss_per_service(tmp_path):
    root = str(tmp_path)
    page_mb = hm.PAGE / 1048576.0
    _proc(root, 10, "python -m robot.locked_serve uvicorn robot.server:app --port 8000", 100, 50, 1000)
    _proc(root, 11, "python -m uvicorn control.brain_server:app --port 8001", 300, 0, 2000)
    _proc(root, 20, "/opt/ros/humble/lib/nav2_planner/planner_server", 10, 0, 100,
          cgroup="0::/system.slice/docker-" + "a" * 64 + ".scope\n")
    _proc(root, 21, "/opt/ros/humble/lib/twist_mux/twist_mux", 10, 0, 100,
          cgroup="0::/system.slice/docker-" + "a" * 64 + ".scope\n")
    _proc(root, 30, "/usr/bin/dockerd -H fd://", 5, 0, 50,
          cgroup="0::/system.slice/docker.service\n")                    # not the container
    _proc(root, 40, "/usr/bin/bash", 5, 0, 50)
    os.makedirs(os.path.join(root, "proc", "self"), exist_ok=True)       # non-numeric: skipped
    b = hm.Board(root, self_pid=99)
    t = {"now": 1000.0}
    b.clock = lambda: t["now"]
    first = b.procs()
    assert set(first) == {"robot", "brain", "ros"}
    assert first["robot"]["cpu_pct"] is None                             # one reading: no rate
    assert first["ros"]["pids"] == 2
    assert first["ros"]["rss_mb"] == round(200 * page_mb, 1)
    tck = hm.CLK_TCK
    _proc(root, 10, "python -m robot.locked_serve uvicorn robot.server:app --port 8000",
          100 + tck // 2, 50, 1000)                                      # half a core for 1 s
    _proc(root, 11, "python -m uvicorn control.brain_server:app --port 8001", 300, 0, 2000,
          start=555)                                                     # restarted: no rate
    t["now"] = 1001.0
    second = b.procs()
    assert second["robot"]["cpu_pct"] == pytest.approx(round(100.0 * (tck // 2) / tck, 1))
    assert second["brain"]["cpu_pct"] is None
    assert second["robot"]["rss_mb"] == round(1000 * page_mb, 1)


def test_procs_names_the_logger_itself(tmp_path):
    root = str(tmp_path)
    _proc(root, 77, "python3 -m tools.jetson.hw_metrics", 1, 1, 10)
    assert set(hm.Board(root, self_pid=77).procs()) == {"metrics"}


def test_main_writes_latest_and_rollups(tmp_path):
    root = tmp_path / "root"
    (root / "proc").mkdir(parents=True)
    out = tmp_path / "out"
    assert hm.main(["--dir", str(out), "--interval", "0.02", "--count", "3", "--root", str(root),
                    "--robot-url", "http://127.0.0.1:9",
                    "--brain-url", "http://127.0.0.1:9/brain"]) == 0
    with open(out / "latest.json") as f:
        latest = json.load(f)
    assert latest["robot_error"] and latest["day"]["rows"] == 3
    with open(out / "rollups" / "open.json") as f:
        assert json.load(f)["day"]["rows"] == 3


def test_procs_classifies_a_pid_once_until_the_cache_expires(tmp_path, monkeypatch):
    root = str(tmp_path)
    _proc(root, 10, "python -m uvicorn control.brain_server:app", 1, 1, 10)
    b = hm.Board(root, self_pid=99)
    t = {"now": 0.0}
    b.clock = lambda: t["now"]
    calls = []
    real = b._service
    monkeypatch.setattr(b, "_service", lambda pid: calls.append(pid) or real(pid))
    b.procs()
    t["now"] = 1.0
    b.procs()
    assert calls == [10]
    t["now"] = 1.0 + hm.Board.CLASSIFY_EVERY_S
    b.procs()
    assert calls == [10, 10]


def test_a_missed_brain_poll_keeps_the_mission_open(tmp_path):
    """Review (both reviewers): a row where the brain did not answer, or
    its status could not be read, is unknown; the mission stays open, and
    its peak survives."""
    r = hr.Rollups(str(tmp_path))
    run = {"mission_id": "m1", "job": "find", "running": True}
    assert r.add(_row(DEC9 + 1, tj=60.0, mission=run)) == []
    assert r.add(_row(DEC9 + 2, tj=58.0, brain={"error": "timed out"})) == []
    assert r.add(_row(DEC9 + 3, tj=57.0, mission={"error": "HTTP 401"})) == []
    assert r.add(_row(DEC9 + 4, tj=51.0, mission=run)) == []
    (closed,) = r.add(_row(DEC9 + 5))                 # the brain says no mission
    assert closed["metrics"]["temp.tj"]["hi"] == 60.0 and closed["rows"] == 4
    assert closed["part"] == 1
    assert sorted(os.listdir(tmp_path / "outbox")) == ["mission-m1.json"]


def test_a_long_silence_closes_and_a_reopen_is_part_two(tmp_path):
    r = hr.Rollups(str(tmp_path))
    run = {"mission_id": "m1", "job": "find", "running": True}
    r.add(_row(DEC9 + 1, tj=60.0, mission=run))
    assert r.add(_row(DEC9 + 2, brain={"error": "down"})) == []
    (closed,) = r.add(_row(DEC9 + 2 + hr.UNKNOWN_CLOSE_S + 1, brain={"error": "down"}))
    assert closed["metrics"]["temp.tj"]["hi"] == 60.0
    r.add(_row(DEC9 + 300, tj=40.0, mission=run))     # the brain is back, same mission
    (again,) = r.add(_row(DEC9 + 301))
    assert again["part"] == 2 and again["metrics"]["temp.tj"]["hi"] == 40.0
    assert sorted(os.listdir(tmp_path / "rollups")) == [
        "mission-m1.json", "mission-m1.p2.json", "open.json"]


def test_the_outbox_never_removes_a_newer_copy_than_it_sent(tmp_path):
    (tmp_path / "outbox").mkdir()
    path = tmp_path / "outbox" / "x.json"
    path.write_text('{"v": 1}')

    def send(name, body):                             # the main thread replaces it meanwhile
        hr.write_atomic(str(path), {"v": 2})
    assert hr.Outbox(str(tmp_path), send).tick() == 1
    assert json.loads(path.read_text()) == {"v": 2}


# --- 3.367.G: the open day and mission, posted every 10 minutes ------------

def _outbox(tmp_path):
    return sorted(os.listdir(tmp_path / "outbox"))


def _read(tmp_path, name):
    with open(tmp_path / "outbox" / name) as f:
        return json.load(f)


def test_open_rollups_are_posted_after_ten_minutes_not_before(tmp_path):
    r = hr.Rollups(str(tmp_path))
    run = {"mission_id": "m1", "job": "find", "running": True}
    t0 = 1796900000.0                                   # 2026-12-10, mid-day UTC
    for i in range(0, 600, 10):
        r.add(_row(t0 + i, mission=run))
    assert _outbox(tmp_path) == []                      # 590 s: nothing yet
    r.add(_row(t0 + 600, mission=run))
    day, mission = "open-" + hr.file_name("day", "20261210", 1), "open-" + hr.file_name("mission", "m1", 1)
    assert _outbox(tmp_path) == sorted([day, mission])
    assert _read(tmp_path, day)["open"] is True and _read(tmp_path, mission)["open"] is True
    assert sorted(os.listdir(tmp_path / "rollups")) == ["open.json"]   # parts count closed copies only
    for i in range(610, 1200, 10):
        r.add(_row(t0 + i, mission=run))
    assert _read(tmp_path, mission)["rows"] == 61       # not rewritten before 1200 s
    r.add(_row(t0 + 1200, mission=run))
    assert _read(tmp_path, mission)["rows"] == 121


def test_a_closed_copy_never_shares_a_name_with_a_snapshot(tmp_path):
    """Review of G: one name for both let the outbox thread delete or set
    aside a closed copy that replaced the snapshot it had just sent."""
    r = hr.Rollups(str(tmp_path), open_every_s=30)
    run = {"mission_id": "m1", "job": "find", "running": True}
    t0 = 1796900000.0
    for i in range(0, 40, 10):
        r.add(_row(t0 + i, mission=run))
    name = hr.file_name("mission", "m1", 1)
    assert "open-" + name in _outbox(tmp_path) and name not in _outbox(tmp_path)
    (closed,) = r.add(_row(t0 + 40))                    # the mission ends
    assert name in _outbox(tmp_path) and "open-" + name not in _outbox(tmp_path)
    assert "open" not in _read(tmp_path, name) and closed["rows"] == 4
    for i in range(50, 200, 10):
        r.add(_row(t0 + i))                             # later snapshots: the day only
    assert "open-" + name not in _outbox(tmp_path)
    r.add(_row(t0 + 210, mission=run))                  # the same id again: part 2, as before
    assert r.mission.part == 2


def test_a_sent_snapshot_s_removal_cannot_touch_the_closed_copy(tmp_path):
    """The outbox sends a snapshot; the mission closes while the send is in flight."""
    r = hr.Rollups(str(tmp_path), open_every_s=30)
    run = {"mission_id": "m1", "job": "find", "running": True}
    t0 = 1796900000.0
    for i in range(0, 40, 10):
        r.add(_row(t0 + i, mission=run))
    sent = []

    def send(name, body):
        sent.append((name, body.get("open")))
        if body.get("open") and body["kind"] == "mission":
            r.add(_row(t0 + 40))                        # closes m1 mid-send
    box = hr.Outbox(str(tmp_path), send=send)
    box.tick()
    box.tick()
    assert (hr.file_name("mission", "m1", 1), None) in sent           # the closed copy went too
    assert hr.file_name("mission", "m1", 1) not in _outbox(tmp_path)   # sent, then removed
    assert not [n for n in _outbox(tmp_path) if n.endswith(".rejected") or n.endswith(".bad")]
