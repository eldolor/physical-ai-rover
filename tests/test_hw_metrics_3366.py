# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.366 criterion 1: the hardware metrics logger on a fake board."""

import datetime as dt
import gzip
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from tools.jetson import hw_metrics as hm


def _w(root, rel, text):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


@pytest.fixture
def board(tmp_path):
    r = str(tmp_path / "root")
    _w(r, "proc/sys/kernel/random/boot_id", "abc-123\n")
    _w(r, "proc/uptime", "1980.5 9000.0\n")
    _w(r, "proc/loadavg", "2.74 3.30 2.54 3/900 1234\n")
    _w(r, "sys/class/thermal/thermal_zone0/type", "cpu-thermal\n")
    _w(r, "sys/class/thermal/thermal_zone0/temp", "51875\n")
    _w(r, "sys/class/thermal/thermal_zone1/type", "tj-thermal\n")
    _w(r, "sys/class/thermal/thermal_zone1/temp", "52625\n")
    _w(r, "sys/class/thermal/thermal_zone2/type", "cv0-thermal\n")
    os.makedirs(os.path.join(r, "sys/class/thermal/thermal_zone2/temp"))   # unreadable: a directory
    hw = "sys/bus/i2c/drivers/ina3221/1-0040/hwmon/hwmon1"
    _w(r, f"{hw}/in1_label", "VDD_IN\n")
    _w(r, f"{hw}/in1_input", "5000\n")
    _w(r, f"{hw}/curr1_input", "1200\n")
    _w(r, f"{hw}/in2_label", "VDD_SOC\n")
    _w(r, f"{hw}/in2_input", "5000\n")
    _w(r, f"{hw}/curr2_input", "326\n")
    _w(r, f"{hw}/in7_label", "sum of shunt voltages\n")
    _w(r, "proc/stat", "cpu  1 2 3 4\ncpu0 100 0 100 800 0\ncpu1 50 0 50 900 0\n")
    _w(r, "sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq", "1497600\n")
    _w(r, "sys/devices/system/cpu/cpu1/cpufreq/scaling_cur_freq", "729600\n")
    _w(r, "sys/devices/platform/bus@0/17000000.gpu/load", "345\n")
    _w(r, "proc/meminfo", "MemTotal: 7802880 kB\nMemFree: 100 kB\nMemAvailable: 1126400 kB\n"
                          "SwapTotal: 3901440 kB\nSwapFree: 2662400 kB\n")
    _w(r, "sys/class/hwmon/hwmon0/name", "pwmfan\n")
    _w(r, "sys/class/hwmon/hwmon0/pwm1", "72\n")
    _w(r, "sys/class/hwmon/hwmon2/name", "pwm_tach\n")
    _w(r, "sys/class/hwmon/hwmon2/rpm", "1638\n")
    _w(r, "sys/class/thermal/cooling_device0/type", "cpu-throttle-alert\n")
    _w(r, "sys/class/thermal/cooling_device0/cur_state", "0\n")
    _w(r, "sys/class/thermal/cooling_device1/type", "pwm-fan\n")
    _w(r, "sys/class/thermal/cooling_device1/cur_state", "1\n")
    _w(r, "sys/class/thermal/cooling_device2/type", "cpufreq-cpu0\n")
    _w(r, "sys/class/thermal/cooling_device2/cur_state", "0\n")
    return hm.Board(r)


def test_board_fields_and_units(board):
    assert board.boot_id() == "abc-123"
    assert board.uptime_s() == 1980.5
    assert board.load() == [2.74, 3.30, 2.54]
    assert board.temps_c() == {"cpu-thermal": 51.88, "tj-thermal": 52.62, "cv0-thermal": None}
    assert board.rails() == {"VDD_IN": {"mv": 5000.0, "ma": 1200.0, "mw": 6000.0},
                             "VDD_SOC": {"mv": 5000.0, "ma": 326.0, "mw": 1630.0}}
    assert board.gpu_load_pct() == 34.5
    assert board.memory_mb() == {"total": 7620, "available": 1100, "swap_total": 3810,
                                 "swap_used": 1210}
    assert board.fan() == {"pwm": 72.0, "rpm": 1638.0}
    assert board.throttle() == {"cpu-throttle-alert": 0.0, "pwm-fan": 1.0}


def test_cpu_busy_is_a_delta(board):
    first = board.cpu()
    assert first == {"busy_pct": {"0": None, "1": None}, "mhz": {"0": 1498, "1": 730}}
    _w(board.root, "proc/stat", "cpu0 150 0 150 900 0\ncpu1 50 0 50 1000 0\n")
    # core 0: total +200, idle +100 -> 50 %; core 1: total +100, idle +100 -> 0 %
    assert board.cpu()["busy_pct"] == {"0": 50.0, "1": 0.0}


def test_cpu_an_offline_core_does_not_shift_the_rest(board):
    board.cpu()
    _w(board.root, "proc/stat", "cpu1 50 0 50 1000 0\n")    # cpu0 gone
    assert board.cpu()["busy_pct"] == {"1": 0.0}


class _Fetch:
    def __init__(self, robot=None, brain=None, status=None):
        self.robot, self.brain, self.status = robot, brain, status
        self.calls = []

    def __call__(self, url, headers=None):
        self.calls.append((url, headers))
        for suffix, answer in (("/mission/status", self.status), ("/brain/health", self.brain),
                               (":8000/health", self.robot)):
            if url.endswith(suffix):
                return (answer, None) if answer is not None else (None, "URLError: refused")
        raise AssertionError(url)


def _sampler(board, fetch, secret=None):
    return hm.Sampler(board, "http://127.0.0.1:8000", "http://127.0.0.1:8001/brain",
                      secret=secret, fetch=fetch)


def test_row_with_both_servers_up(board):
    robot = {"status": "ok", "mode": "hardware", "lidar": {"usable": True}}
    brain = {"status": "ok", "mission_running": False, "seconds_since_last_tick": None,
             "identity": {"git_revision": "2837edec9b"}, "lots": "more"}
    row = _sampler(board, _Fetch(robot, brain)).row()
    assert row["kind"] == "sample" and row["schema"] == hm.SCHEMA
    assert row["robot"] == robot                              # the whole /health
    assert row["brain"] == {"status": "ok", "mission_running": False,
                            "seconds_since_last_tick": None, "git_revision": "2837edec9b"}
    assert "mission" not in row
    assert row["temp_c"]["tj-thermal"] == 52.62
    json.dumps(row, allow_nan=False)


def test_servers_down_still_give_a_row(board):
    row = _sampler(board, _Fetch()).row()
    assert row["robot"] == {"error": "URLError: refused"}
    assert row["brain"] == {"error": "URLError: refused"}
    assert row["temp_c"]["cpu-thermal"] == 51.88


def test_mission_id_only_with_a_secret_and_a_running_mission(board):
    brain = {"status": "ok", "mission_running": True, "identity": {}}
    status = {"mission_id": "20261210T024355Z-Running_shoes", "running": True, "job": "find",
              "outcome": None, "report": {"big": 1},
              "budget": {"elapsed_s": 42.5, "cloud_calls": 3, "time_limit_s": 1200}}
    f = _Fetch({"status": "ok"}, brain, status)
    # No secret: never asked, and said, so it never reads as "no mission".
    assert _sampler(board, f).row()["mission"] == {"error": "no secret: mission id not read"}
    assert not any(u.endswith("/mission/status") for u, _ in f.calls)
    row = _sampler(board, f, secret="s" * 20).row()
    assert row["mission"] == {"mission_id": "20261210T024355Z-Running_shoes", "job": "find",
                              "running": True, "outcome": None, "elapsed_s": 42.5,
                              "cloud_calls": 3}
    assert f.calls[-1] == ("http://127.0.0.1:8001/brain/mission/status",
                           {"x-app-secret": "s" * 20})
    idle = _Fetch({"status": "ok"}, {"status": "ok", "mission_running": False}, status)
    assert "mission" not in _sampler(board, idle, secret="s" * 20).row()


@pytest.mark.parametrize("text,want", [
    ("LOCAL_SECRET=abcdefghijklmnop\n", "abcdefghijklmnop"),
    ('export LOCAL_SECRET="abc def ghi jklmn"\nOTHER=1\n', "abc def ghi jklmn"),
    ("LOCAL_SECRET='q'\n", "q"),
    ("OTHER=1\n", None),
    ("LOCAL_SECRET=\n", None),
    ("LOCAL_SECRET=oldoldoldoldold1\nLOCAL_SECRET=newnewnewnewnew2\n", "newnewnewnewnew2"),
])
def test_read_secret(tmp_path, text, want):
    p = tmp_path / "s"
    p.write_text(text)
    p.chmod(0o600)
    assert hm.read_secret(str(p)) == want


def test_read_secret_refuses_a_file_others_can_read(tmp_path, capsys):
    p = tmp_path / "s"
    p.write_text("LOCAL_SECRET=abcdefghijklmnop\n")
    p.chmod(0o644)
    assert hm.read_secret(str(p)) is None
    assert "readable by others" in capsys.readouterr().err


def test_read_secret_missing_file(tmp_path):
    assert hm.read_secret(str(tmp_path / "nope")) is None
    assert hm.read_secret(None) is None


class _Clock:
    def __init__(self, when):
        self.when = when

    def __call__(self):
        return self.when


def _rows(path):
    opener = gzip.open if path.endswith(".gz") else open
    with opener(path, "rt") as f:
        return [json.loads(line) for line in f]


def test_writer_rolls_at_utc_midnight_and_gzips_the_closed_file(tmp_path):
    d = tmp_path / "m"
    clock = _Clock(dt.datetime(2026, 12, 9, 23, 59, 59, tzinfo=dt.timezone.utc))
    w = hm.Writer(str(d), 10**9, utcnow=clock)
    w.write({"n": 1})
    clock.when = dt.datetime(2026, 12, 10, 0, 0, 0, tzinfo=dt.timezone.utc)
    w.write({"n": 2})
    w.close()
    w.wait(5)
    assert sorted(os.listdir(d)) == ["hw-20261209.jsonl.gz", "hw-20261210.jsonl"]
    assert _rows(str(d / "hw-20261209.jsonl.gz")) == [{"n": 1}]
    assert _rows(str(d / "hw-20261210.jsonl")) == [{"n": 2}]


def test_writer_a_new_file_at_each_start(tmp_path):
    d = tmp_path / "m"
    clock = _Clock(dt.datetime(2026, 12, 9, 12, tzinfo=dt.timezone.utc))
    for n in range(3):
        w = hm.Writer(str(d), 10**9, utcnow=clock)
        w.write({"start": n})
        w.close()
        w.wait(5)
    assert sorted(os.listdir(d)) == ["hw-20261209-2.jsonl.gz", "hw-20261209-3.jsonl",
                                     "hw-20261209.jsonl.gz"]


def test_writer_rows_are_flushed_as_written(tmp_path):
    d = tmp_path / "m"
    w = hm.Writer(str(d), 10**9, utcnow=_Clock(dt.datetime(2026, 12, 9, tzinfo=dt.timezone.utc)))
    w.write({"n": 1})
    assert _rows(w.path) == [{"n": 1}]                        # read while still open
    w.close()


def test_cap_deletes_oldest_closed_never_the_open_file(tmp_path):
    d = tmp_path / "m"
    d.mkdir()
    for day in ("20261201", "20261202", "20261203"):
        with gzip.open(d / f"hw-{day}.jsonl.gz", "wb", compresslevel=0) as f:
            f.write(os.urandom(4000))
    w = hm.Writer(str(d), 9000, utcnow=_Clock(dt.datetime(2026, 12, 9, tzinfo=dt.timezone.utc)))
    w.write({"n": 1})
    left = sorted(os.listdir(d))
    assert "hw-20261201.jsonl.gz" not in left                 # the oldest went first
    assert "hw-20261209.jsonl" in left
    assert sum(os.path.getsize(d / n) for n in left) <= 9000
    # A cap below the open file alone deletes every closed file and keeps the open one.
    w.close()
    w.wait(5)
    w2 = hm.Writer(str(d), 1, utcnow=_Clock(dt.datetime(2026, 12, 9, tzinfo=dt.timezone.utc)))
    w2.write({"n": 2})
    w2.wait(5)
    w2._prune()
    assert os.listdir(d) == [os.path.basename(w2.path)]
    w2.close()


def test_a_crashed_runs_open_file_is_gzipped_at_the_next_start(tmp_path):
    d = tmp_path / "m"
    d.mkdir()
    (d / "hw-20261208.jsonl").write_text('{"n": 0}\n')        # left open by a kill -9
    w = hm.Writer(str(d), 10**9, utcnow=_Clock(dt.datetime(2026, 12, 9, tzinfo=dt.timezone.utc)))
    w.write({"n": 1})
    w.close()
    w.wait(5)
    assert _rows(str(d / "hw-20261208.jsonl.gz")) == [{"n": 0}]


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps({"status": "ok", "mode": "sim"}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def test_main_end_to_end_on_a_fake_board(board, tmp_path):
    srv = HTTPServer(("127.0.0.1", 0), _Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        url = f"http://127.0.0.1:{srv.server_port}"
        out = tmp_path / "out"
        assert hm.main(["--dir", str(out), "--interval", "0.05", "--count", "3",
                        "--root", board.root, "--robot-url", url,
                        "--brain-url", "http://127.0.0.1:9/brain"]) == 0
    finally:
        srv.shutdown()
    (name,) = [n for n in os.listdir(out) if n.endswith(".jsonl")]
    rows = _rows(str(out / name))
    assert [r["kind"] for r in rows] == ["start", "sample", "sample", "sample"]
    assert rows[0]["rails"] == ["VDD_IN", "VDD_SOC"]
    assert all(r["robot"] == {"status": "ok", "mode": "sim"} for r in rows[1:])
    assert all("error" in r["brain"] for r in rows[1:])        # nothing on port 9
    assert rows[1]["cpu"]["busy_pct"] == {"0": None, "1": None}   # stat unchanged: no delta


def test_http_json_reports_an_error_string():
    answer, err = hm.http_json("http://127.0.0.1:9/health", timeout=0.2)
    assert answer is None and isinstance(err, str) and err


def test_a_failing_source_is_its_error_and_the_row_is_still_written(board, monkeypatch):
    def boom():
        raise TypeError("can't concat NoneType to bytes")
    monkeypatch.setattr(board, "temps_c", boom)
    row = _sampler(board, _Fetch()).row()
    assert row["temp_c"] == {"error": "TypeError: can't concat NoneType to bytes"}
    assert row["mem_mb"]["available"] == 1100


def test_read_survives_eagain(monkeypatch, tmp_path):
    p = tmp_path / "temp"
    p.write_text("1\n")
    real = os.read

    def eagain(fd, n):
        raise BlockingIOError(11, "Resource temporarily unavailable")
    monkeypatch.setattr(hm.os, "read", eagain)
    assert hm._read(str(p)) is None
    monkeypatch.setattr(hm.os, "read", real)
    assert hm._read(str(p)) == "1"


class _Raw(BaseHTTPRequestHandler):
    """Answers chosen per path: a list, a NaN, a cut-off body."""
    def do_GET(self):
        if self.path == "/list":
            body = b"[1, 2]"
        elif self.path == "/nan":
            body = b'{"status": "ok", "x": NaN, "y": Infinity}'
        else:                                      # /cut: promises more than it sends
            self.send_response(200)
            self.send_header("Content-Length", "1000")
            self.end_headers()
            self.wfile.write(b'{"status": ')
            self.wfile.flush()
            self.close_connection = True
            return
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


@pytest.fixture
def raw_server():
    srv = HTTPServer(("127.0.0.1", 0), _Raw)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


def test_http_json_never_raises_on_bad_answers(raw_server):
    answer, err = hm.http_json(raw_server + "/list", timeout=2)
    assert answer is None and err == "not a JSON object: list"
    answer, err = hm.http_json(raw_server + "/nan", timeout=2)
    assert err is None and answer == {"status": "ok", "x": None, "y": None}
    answer, err = hm.http_json(raw_server + "/cut", timeout=2)
    assert answer is None and "IncompleteRead" in err


def test_a_non_object_identity_does_not_break_the_row(board):
    row = _sampler(board, _Fetch({"status": "ok"}, {"status": "ok", "identity": "x"})).row()
    assert row["brain"]["git_revision"] is None


def test_a_torn_line_is_ended_before_the_next_row(tmp_path):
    d = tmp_path / "m"
    w = hm.Writer(str(d), 10**9, utcnow=_Clock(dt.datetime(2026, 12, 9, tzinfo=dt.timezone.utc)))
    w.write({"n": 1})
    real = w._f

    class Full:
        def write(self, text):
            real.write(text[:5])                  # half a line, then the disk is full
            raise OSError(28, "No space left on device")

        def flush(self):
            real.flush()

        def close(self):
            real.close()

    w._f = Full()
    with pytest.raises(OSError):
        w.write({"n": 2})
    w._f = real
    w.write({"n": 3})
    w.close()
    lines = open(w.path).read().splitlines()
    assert json.loads(lines[0]) == {"n": 1} and json.loads(lines[-1]) == {"n": 3}
    assert len(lines) == 3                         # the torn half stands alone


def test_a_stale_gzip_temp_is_removed_at_start(tmp_path):
    d = tmp_path / "m"
    d.mkdir()
    (d / "hw-20261208.jsonl.gz.tmp").write_bytes(b"partial")
    hm.Writer(str(d), 10**9)
    assert os.listdir(d) == []


def test_the_cap_is_checked_as_the_open_file_grows(tmp_path, monkeypatch):
    d = tmp_path / "m"
    d.mkdir()
    with gzip.open(d / "hw-20261201.jsonl.gz", "wb", compresslevel=0) as f:
        f.write(os.urandom(3000))
    monkeypatch.setattr(hm.Writer, "PRUNE_EVERY", 10)
    w = hm.Writer(str(d), 4000, utcnow=_Clock(dt.datetime(2026, 12, 9, tzinfo=dt.timezone.utc)))
    w.write({"pad": "x" * 10})
    assert "hw-20261201.jsonl.gz" in os.listdir(d)   # under the cap at open
    for _ in range(9):
        w.write({"pad": "x" * 200})                  # ~2 KB more: over the cap
    w.wait(5)
    assert "hw-20261201.jsonl.gz" not in os.listdir(d)
    w.close()


def test_main_survives_a_sampler_that_raises(board, tmp_path, monkeypatch, capsys):
    def boom(self):
        raise RuntimeError("bad")
    monkeypatch.setattr(hm.Sampler, "row", boom)
    out = tmp_path / "out"
    assert hm.main(["--dir", str(out), "--interval", "0.02", "--count", "3",
                    "--root", board.root, "--robot-url", "http://127.0.0.1:9",
                    "--brain-url", "http://127.0.0.1:9/brain"]) == 0
    assert capsys.readouterr().err.count("row lost: RuntimeError: bad") == 3


def test_the_file_layout_is_found_once_a_minute(board):
    """3.366.B: names and globs are read once and refreshed every
    LAYOUT_EVERY_S (the logger's CPU on the board); values every row."""
    now = [100.0]
    board.clock = lambda: now[0]
    assert board.temps_c()["tj-thermal"] == 52.62
    _w(board.root, "sys/class/thermal/thermal_zone1/temp", "60000\n")
    _w(board.root, "sys/class/thermal/thermal_zone9/type", "new-thermal\n")
    _w(board.root, "sys/class/thermal/thermal_zone9/temp", "40000\n")
    now[0] += 30
    t = board.temps_c()
    assert t["tj-thermal"] == 60.0 and "new-thermal" not in t      # a value now, a zone later
    now[0] += hm.Board.LAYOUT_EVERY_S
    assert board.temps_c()["new-thermal"] == 40.0


def test_a_name_that_could_not_be_read_is_not_kept(board):
    """Review: a layout with a failed name read is found again next row."""
    now = [100.0]
    board.clock = lambda: now[0]
    typ = os.path.join(board.root, "sys/class/thermal/thermal_zone1/type")
    os.remove(typ)
    assert "thermal_zone1" in board.temps_c()
    _w(board.root, "sys/class/thermal/thermal_zone1/type", "tj-thermal\n")
    now[0] += 1
    assert "tj-thermal" in board.temps_c()


def test_write_atomic_leaks_nothing_on_a_value_it_refuses(tmp_path):
    from tools.jetson import hw_rollup as hr
    before = len(os.listdir("/proc/self/fd"))
    for _ in range(50):
        with pytest.raises(ValueError):
            hr.write_atomic(str(tmp_path / "x.json"), {"v": float("nan")})
    assert len(os.listdir("/proc/self/fd")) <= before + 1
    assert os.listdir(tmp_path) == []
