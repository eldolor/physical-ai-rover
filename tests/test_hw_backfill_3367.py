# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.367.E criterion 6: tools/jetson/hw_backfill.py rebuilds rollups from a
mission's report, the frame logs, a tegrastats log and hand readings, and
marks every one as reconstructed."""

import json

from control import hw_trends
from control.hw_rollup_routes import HwRollup
from tools.jetson import hw_backfill as bf

MID = "20261210t020000.500000z-running-shoes"
START = 1796868000.5           # 2026-12-10 02:00:00.5 UTC


def _mission(tmp_path, ended=START + 100):
    d = tmp_path / "missions" / MID
    d.mkdir(parents=True)
    (d / "report.json").write_text(json.dumps({"outcome": "cancelled", "job": "find", "ended": ended}))
    return tmp_path / "missions"


def _frames(tmp_path, rows, name="frames-a.jsonl"):
    p = tmp_path / name
    p.write_text("".join(json.dumps(r) + "\n" for r in rows) + "not json\n")
    return str(p)


def _rows(t0):
    return [
        {"dir": "tx", "wall": t0 + 1, "cmd": {"T": 1, "L": 0.1, "R": 0.1}, "refused": False},
        {"dir": "tx", "wall": t0 + 2, "cmd": {"T": 1, "L": 0.0, "R": 0.0}, "refused": True},
        {"dir": "tx", "wall": t0 + 3, "cmd": {"T": 136, "cmd": 200}, "refused": False},   # not a wheel
        {"dir": "dl", "wall": t0 + 4, "sent": 10.0, "answered": 10.05, "error": None},
        {"dir": "dl", "wall": t0 + 5, "sent": 11.0, "answered": 11.1, "error": "TimeoutError"},
        {"dir": "rx", "wall": t0 + 6},
        {"dir": "rx", "wall": t0 + 6.08},
        {"dir": "tx", "wall": t0 + 500, "cmd": {"T": 1}, "refused": True},                # after the end
    ]


def test_a_mission_from_its_report_and_the_frame_log(tmp_path):
    files = bf.read_frames([_frames(tmp_path, _rows(START))])
    (r,) = bf.missions(str(_mission(tmp_path)), files, [], ["frames-a.jsonl sha256 x"])
    HwRollup.model_validate(r)
    assert r["source"] == "reconstructed" and r["outcome"] == "cancelled"
    assert r["start_wall"] == round(START, 3) and r["end_wall"] == START + 100
    m = r["metrics"]
    assert m["robot.link.wheel_cmds"]["hi"] == 2 and m["robot.link.stale_stops"]["hi"] == 1
    assert m["robot.link.cmd_errors"]["hi"] == 1
    assert m["robot.link.cmd_rtt"]["hi"] == 50.0 and m["robot.link.cmd_rtt"]["n"] == 1
    assert abs(m["robot.link.rx_gap"]["hi"] - 80.0) < 0.01
    # A count is one value, so the late-ticks rule's `rise` never reads it as growth.
    c = hw_trends.combine([r], "mission", MID)["metrics"]["robot.link.wheel_cmds"]
    assert c["rise"] == 0
    assert "mem.available" not in m


def test_a_gap_between_two_files_is_not_an_rx_gap(tmp_path):
    a = _frames(tmp_path, [{"dir": "rx", "wall": START + 1}, {"dir": "rx", "wall": START + 1.05}], "a.jsonl")
    b = _frames(tmp_path, [{"dir": "rx", "wall": START + 60}, {"dir": "rx", "wall": START + 60.05}], "b.jsonl")
    (r,) = bf.missions(str(_mission(tmp_path)), bf.read_frames([a, b]), [], [])
    assert r["metrics"]["robot.link.rx_gap"]["hi"] < 100                  # never the 59 s restart
    assert r["provenance"]["frame_coverage"] < 0.01


def test_a_hand_reading_lands_in_its_mission(tmp_path):
    spot = [{"wall": START + 50, "source": "by hand", "metrics": {"temp.tj": [52.6, "C"]}}]
    (r,) = bf.missions(str(_mission(tmp_path)), [], spot, [])
    assert r["metrics"]["temp.tj"] == {"unit": "C", "lo": 52.6, "lo_at": START + 50, "hi": 52.6,
                                       "hi_at": START + 50, "mean": 52.6, "n": 1}
    assert r["provenance"]["spot"] == ["by hand"]


LINE = ("12-09-2026 21:07:47 RAM 6610/7620MB (lfb 7x1MB) SWAP 1328/3810MB (cached 0MB) "
        "CPU [34%@729,33%@729,37%@729,33%@729,37%@729,39%@1497] EMC_FREQ 1%@2133 GR3D_FREQ 5%@[305] "
        "cpu@49.531C soc2@49.75C soc0@49.187C gpu@51.093C tj@51.093C soc1@50.125C "
        "VDD_IN 4973mW/4896mW VDD_CPU_GPU_CV 814mW/696mW VDD_SOC 1508mW/1512mW\n")


def test_a_tegrastats_log_is_a_day_part_in_utc(tmp_path):
    p = tmp_path / "t.log"
    p.write_text(LINE + LINE.replace("21:07:47", "21:07:48").replace("tj@51.093C", "tj@52.0C"))
    (d,) = bf.tegrastats_day(str(p), "America/Chicago", 900)
    HwRollup.model_validate(d)
    assert d["id"] == "20261210" and d["part"] == 900 and d["rows"] == 2     # 21:07 CST is 03:07 UTC
    m = d["metrics"]
    assert (m["temp.tj"]["lo"], m["temp.tj"]["hi"]) == (51.093, 52.0)
    assert m["mem.ram_used"]["hi"] == 6610 and "mem.available" not in m
    assert m["power.VDD_IN"]["hi"] == 4973 and m["gpu.load"]["hi"] == 5
    assert abs(m["cpu.busy_avg"]["mean"] - 35.5) < 0.01 and m["cpu.mhz_max"]["hi"] == 1497


def test_written_files_are_the_route_s_names_and_byte_stable(tmp_path):
    files = bf.read_frames([_frames(tmp_path, _rows(START))])
    rollups = bf.missions(str(_mission(tmp_path)), files, [], [])
    (p1,) = bf.write(str(tmp_path / "o1"), rollups)
    (p2,) = bf.write(str(tmp_path / "o2"), rollups)
    assert p1.endswith(f"metrics-hw-mission/{MID}.json")
    assert open(p1).read() == open(p2).read()
