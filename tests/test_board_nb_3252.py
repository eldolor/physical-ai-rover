# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.252.E (amendment 4): `evaluations/near-field-3252/board_nb.py`'s new
options on synthetic frames (`tests/drop_evidence_synth.py`'s kind) and fakes.
No device: the OAK-D is a fake source or a fake `depthai`, the board's route
is a recorder, a local HTTP server or a pty."""

import copy
import http.server
import importlib.util
import json
import os
import pathlib
import pty
import sys
import threading
import types
import urllib.parse
from unittest import mock

import numpy as np
import pytest

from robot.oakd_depth import Intrinsics
from tests import drop_evidence_synth as synth

_PATH = pathlib.Path(__file__).resolve().parents[1] / "evaluations" / "near-field-3252" / "board_nb.py"
_spec = importlib.util.spec_from_file_location("board_nb_3252", _PATH)
nb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(nb)

MOUNT = synth.mount_at(2.3)
EVENTS: list = []


def _args(*argv):
    return nb.build_parser().parse_args(list(argv))


def open_floor(n=30, seed=1, phantom=False):
    """Synthetic open-floor frames (uint16 mm). `phantom`: a patch of the bottom
    rows reads 28 cm across the corridor, the Rover's near-field garbage."""
    rng = np.random.default_rng(seed)
    z = synth.depth_cm(MOUNT)
    out = []
    for _ in range(n):
        d = synth.noisy_mm(z, rng)
        if phantom:
            d[395:420, 200:500] = 280
        out.append(d)
    return out


class FakeSource:
    """What OakdSource and _MonoSource give `run()`: intrinsics, read, close."""

    def __init__(self, frames, fail_at=None, log=None):
        self.frames, self.n, self.fail_at, self.closed = frames, 0, fail_at, False
        self.confidence, self.last_right = [], None
        self.log = EVENTS if log is None else log

    def intrinsics(self):
        return synth.BOARD

    def read(self):
        if self.fail_at is not None and self.n == self.fail_at:
            raise RuntimeError("device lost")
        self.log.append("read")
        d = self.frames[self.n % len(self.frames)]
        self.n += 1
        return d, {"exposure_us": 8000.0, "iso": 400}

    def close(self):
        self.closed = True
        self.log.append("source_closed")


class FakeLights:
    def __init__(self, fail_on=None):
        self.cmds, self.closed, self.fail_on = [], False, fail_on

    def send(self, cmd):
        if self.fail_on is not None and len(self.cmds) == self.fail_on:
            raise RuntimeError("route down")
        self.cmds.append(cmd)
        EVENTS.append(("lights", cmd["IO4"], cmd["IO5"]))

    def close(self):
        self.closed = True
        EVENTS.append("lights_closed")


@pytest.fixture(autouse=True)
def _clear():
    EVENTS.clear()


def run(argv, frames=None, **kw):
    a = _args(*argv)
    src = kw.pop("source", None) or FakeSource(frames if frames is not None else open_floor())
    lines = []
    summary = nb.run(a, make_source=lambda _a: src, out=lines.append, **kw)
    return summary, lines, src


# ---- phantom_share ----

def test_phantom_share_zero_on_clean_floor_and_high_with_a_patch():
    clean, _, _ = run(["--open-floor", "--frames", "30"], open_floor(30))
    dirty, _, _ = run(["--open-floor", "--frames", "30"], open_floor(30, phantom=True))
    assert clean["phantom_share"] is not None and clean["phantom_share"] < 0.02
    assert dirty["phantom_share"] > 0.2, dirty["phantom_share"]


def test_phantom_share_counts_frames_ten_on_only():
    rows = [{"frame": 1, "band_cols": 10, "phantom_cols": 10},
            {"frame": 9, "band_cols": 10, "phantom_cols": 10},
            {"frame": 10, "band_cols": 10, "phantom_cols": 1},
            {"frame": 11, "band_cols": 10, "phantom_cols": 3}]
    assert nb.phantom_share(rows) == 0.2
    assert nb.phantom_share(rows[:2]) is None


def test_phantom_band_is_twenty_to_thirty_five():
    band = {"zones": [{"status": "range", "distance_cm": d} for d in (19.9, 20.0, 34.9, 35.0)]
            + [{"status": "unusable", "distance_cm": 25.0}]}
    assert nb._phantom_cols(band) == 2


# ---- lights ----

def test_lights_sent_before_first_frame_and_zero_after_last():
    summary, _, src = run(["--open-floor", "--frames", "5", "--lights", "255,0"],
                          make_lights=lambda: FakeLights())
    assert EVENTS[0] == ("lights", 255, 0)
    assert EVENTS.index("read") > 0
    assert [e for e in EVENTS if e == "read"] == ["read"] * 5
    last_read = max(i for i, e in enumerate(EVENTS) if e == "read")
    assert EVENTS[last_read + 1] == ("lights", 0, 0)
    assert EVENTS.index("lights_closed") > last_read
    assert src.closed
    assert summary["by_lights"]["on"]["frames"] == 5 - nb.LIGHT_SETTLE and "off" not in summary["by_lights"]


def test_lights_command_is_t132():
    assert nb.light_cmd(255, 7) == {"T": 132, "IO4": 255, "IO5": 7}


def test_lights_off_after_a_device_failure():
    fl = FakeLights()
    a = _args("--open-floor", "--frames", "10", "--lights", "255,255")
    src = FakeSource(open_floor(), fail_at=3)
    with pytest.raises(RuntimeError, match="device lost"):
        nb.run(a, make_source=lambda _a: src, make_lights=lambda: fl, out=lambda s: None)
    assert fl.cmds[0] == {"T": 132, "IO4": 255, "IO5": 255}
    assert fl.cmds[-1] == {"T": 132, "IO4": 0, "IO5": 0}
    assert fl.closed and src.closed


def test_lights_off_after_the_five_second_stall():
    class Dead(FakeSource):
        def read(self):
            self.n += 1
            return None
    fl = FakeLights()
    a = _args("--open-floor", "--frames", "3", "--lights", "255,0")
    clock = [0.0]

    def fake_sleep(s):
        clock[0] += 3.0                  # each stalled read costs 3 s on this private clock

    fake_time = types.SimpleNamespace(monotonic=lambda: clock[0], sleep=fake_sleep)
    with mock.patch.object(nb, "time", fake_time):       # nb's own `time`, no other thread sees it
        with pytest.raises(SystemExit, match="no frame"):
            nb.run(a, make_source=lambda _a: Dead([]), make_lights=lambda: fl, out=lambda s: None)
    assert fl.cmds[-1] == {"T": 132, "IO4": 0, "IO5": 0} and fl.closed


def test_lights_off_when_the_first_send_fails_and_source_still_closes():
    fl = FakeLights(fail_on=0)
    a = _args("--open-floor", "--frames", "3", "--lights", "255,0")
    src = FakeSource(open_floor())
    with pytest.raises(RuntimeError, match="route down"):
        nb.run(a, make_source=lambda _a: src, make_lights=lambda: fl, out=lambda s: None)
    assert fl.closed and src.closed


def test_blocks_alternate_every_n_frames():
    summary, lines, _ = run(["--open-floor", "--frames", "60", "--lights", "255,0", "--blocks", "15"],
                            make_lights=lambda: FakeLights())
    sent = [e for e in EVENTS if isinstance(e, tuple)]
    assert sent == [("lights", 255, 0), ("lights", 0, 0), ("lights", 255, 0), ("lights", 0, 0),
                    ("lights", 0, 0)]       # four blocks, then the closing 0,0
    rows = [json.loads(x) for x in lines[:-1]]
    assert [r["lights_on"] for r in rows[:16]] == [True] * 15 + [False]
    # the first LIGHT_SETTLE frames after each toggle may predate it: printed, not counted
    assert [r["settling"] for r in rows[:6]] == [True] * 4 + [False] * 2
    assert [r["settling"] for r in rows[14:21]] == [False] + [True] * 4 + [False] * 2
    assert summary["by_lights"]["on"]["frames"] == 22 == summary["by_lights"]["off"]["frames"]
    assert set(summary["by_lights"]["on"]) == {"frames", "return_share", "phantom_share",
                                               "floor_return_share"}


def test_lights_arms_report_phantom_share_per_arm():
    frames = open_floor(30) + open_floor(30, phantom=True)
    class Alt(FakeSource):
        def read(self):                  # lit blocks clean, dark blocks phantom
            on = EVENTS and [e for e in EVENTS if isinstance(e, tuple)][-1][1] > 0
            self.frames = open_floor(2, seed=self.n) if on else open_floor(2, seed=self.n, phantom=True)
            return super().read()
    summary, _, _ = run(["--open-floor", "--frames", "60", "--lights", "255,0", "--blocks", "15"],
                        source=Alt([]), make_lights=lambda: FakeLights())
    arms = summary["by_lights"]
    assert arms["on"]["phantom_share"] < arms["off"]["phantom_share"]


def test_lights_arg_validation():
    for bad in ("255", "a,b", "300,0", "0,-1", "1,2,3"):
        with pytest.raises(SystemExit):
            nb.parse_lights(bad)
    assert nb.parse_lights("255,0") == (255, 0)
    with pytest.raises(SystemExit, match="blocks"):
        nb.check_args(_args("--open-floor", "--blocks", "5"))
    for n in ("0", str(nb.LIGHT_SETTLE)):
        with pytest.raises(SystemExit, match="blocks"):
            nb.check_args(_args("--open-floor", "--lights", "1,1", "--blocks", n))


def test_lights_route_picks_http_then_serial_else_refuses():
    with mock.patch.object(nb, "_HttpLights") as h, mock.patch.object(nb, "_SerialLights") as s:
        nb.open_lights({"ROBOT_COMMAND_URL": "http://10.0.0.5", "ROBOT_SERIAL": "/dev/x"})
        assert h.called and not s.called
        nb.open_lights({"ROBOT_SERIAL": "/dev/x"})
        assert s.called
    with pytest.raises(SystemExit, match="ROBOT_COMMAND_URL or ROBOT_SERIAL"):
        nb.open_lights({})


def test_http_route_delivers_t132_to_the_board_route():
    got = []

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            q = urllib.parse.urlsplit(self.path)
            got.append((q.path, json.loads(urllib.parse.parse_qs(q.query)["json"][0])))
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        lights = nb.open_lights({"ROBOT_COMMAND_URL": f"http://127.0.0.1:{srv.server_port}"})
        lights.send(nb.light_cmd(255, 0))
        lights.send(nb.light_cmd(0, 0))
        lights.close()
    finally:
        srv.shutdown()
    assert [c for _, c in got] == [{"T": 132, "IO4": 255, "IO5": 0}, {"T": 132, "IO4": 0, "IO5": 0}]
    assert all(p == "/js" for p, _ in got)


def test_serial_route_writes_a_json_line():
    master, slave = pty.openpty()
    try:
        lights = nb.open_lights({"ROBOT_SERIAL": os.ttyname(slave)})
        lights.send(nb.light_cmd(255, 0))
        lights.close()
        line = os.read(master, 200).decode()
    finally:
        os.close(master)
        os.close(slave)
    assert json.loads(line) == {"T": 132, "IO4": 255, "IO5": 0} and line.endswith("\n")


# ---- the pipeline options, on a fake depthai ----

def _fake_dai():
    dai = mock.MagicMock()
    dai.CameraBoardSocket.CAM_A, dai.CameraBoardSocket.CAM_B, dai.CameraBoardSocket.CAM_C = "A", "B", "C"
    dai.MedianFilter.KERNEL_7x7 = "7x7"
    dai.node.StereoDepth.PresetMode.HIGH_DENSITY = "high_density"
    dai.Device.return_value.readCalibration.return_value.getCameraIntrinsics.return_value = [
        [459.6, 0, 348.5], [0, 459.3, 230.2], [0, 0, 1]]
    return dai


def _build(**kw):
    dai = _fake_dai()
    with mock.patch.dict(sys.modules, {"depthai": dai}):
        nb._MonoSource("high_density", **kw)
    return dai


def _stereo(dai):
    return dai.Pipeline.return_value.create.return_value


def test_confidence_reaches_the_stereo_config():
    dai = _build(confidence=150)
    _stereo(dai).initialConfig.setConfidenceThreshold.assert_called_once_with(150)
    dai = _build()
    _stereo(dai).initialConfig.setConfidenceThreshold.assert_not_called()


def test_manual_exposure_reaches_both_mono_cameras():
    dai = _build(exposure_us=8000, iso=400)
    _stereo(dai).initialControl.setManualExposure.assert_called_with(8000, 400)
    assert _stereo(dai).initialControl.setManualExposure.call_count == 2
    dai = _build()
    _stereo(dai).initialControl.setManualExposure.assert_not_called()


def test_align_cam_a_aligns_to_the_centre_camera_and_reads_its_intrinsics():
    dai = _build(align="cam_a")
    _stereo(dai).setDepthAlign.assert_called_once_with("A")
    _stereo(dai).setOutputSize.assert_called_once_with(640, 480)
    dai.Device.return_value.readCalibration.return_value.getCameraIntrinsics.assert_called_with("A", 640, 480)
    dai = _build()
    _stereo(dai).setDepthAlign.assert_called_once_with("C")
    _stereo(dai).setOutputSize.assert_not_called()


def test_make_source_builds_its_own_pipeline_only_when_an_option_needs_it():
    with mock.patch.object(nb, "_MonoSource") as mono, mock.patch.object(nb, "OakdSource") as plain:
        nb._make_source(_args("--open-floor"))
        assert plain.called and not mono.called
        nb._make_source(_args("--open-floor", "--confidence", "100", "--exposure-us", "5000",
                              "--iso", "200", "--align", "cam_a"))
        mono.assert_called_once_with("high_density", confidence=100, exposure_us=5000, iso=200,
                                     align="cam_a")


# ---- crop, argument checks ----

def test_crop_bottom_removes_the_phantom_patch(tmp_path):
    f = tmp_path / "ph.npz"
    np.savez(f, depth=np.stack(open_floor(30, phantom=True)))
    full, _, _ = run(["--replay", str(f)], source=FakeSource([]))
    cut, _, _ = run(["--replay", str(f), "--crop-bottom", "90"], source=FakeSource([]))
    assert full["phantom_share"] > 0.2 and cut["phantom_share"] < 0.02
    assert cut["options"] == {"crop_bottom": 90}
    zero, _, _ = run(["--replay", str(f), "--crop-bottom", "0"], source=FakeSource([]))
    assert zero["phantom_share"] == full["phantom_share"]


def test_crop_does_not_touch_the_saved_frames(tmp_path):
    frames = np.stack(open_floor(3, phantom=True))
    f = tmp_path / "ph.npz"
    np.savez(f, depth=frames)
    run(["--replay", str(f), "--crop-bottom", "40"], source=FakeSource([]))
    assert (np.load(f)["depth"] == frames).all()


@pytest.mark.parametrize("argv,msg", [
    (["--open-floor", "--crop-bottom", "20"], "replay only"),
    (["--replay", "x.npz", "--crop-bottom", "-1"], "rows"),
    (["--replay", "x.npz", "--crop-bottom", "481"], "rows"),
    (["--open-floor", "--exposure-us", "200000", "--iso", "400"], "66000"),
    (["--open-floor", "--exposure-us", "5000", "--iso", "3200"], "66000"),
    (["--replay", "x.npz", "--preset", "high_accuracy"], "need the device"),
    (["--replay", "x.npz", "--save", "o.npz"], "need the device"),
    (["--replay", "x.npz", "--still", "o.png"], "need the device"),
    (["--replay", "x.npz", "--exposure"], "need the device"),
    (["--open-floor", "--exposure-us", "5000"], "go together"),
    (["--open-floor", "--iso", "400"], "go together"),
    (["--open-floor", "--confidence", "300"], "0-255"),
    (["--replay", "x.npz", "--lights", "255,0"], "need the device"),
    (["--replay", "x.npz", "--confidence", "100"], "need the device"),
    (["--replay", "x.npz", "--align", "cam_a"], "need the device"),
])
def test_refused_combinations(argv, msg):
    with pytest.raises(SystemExit, match=msg):
        nb.check_args(_args(*argv))


# ---- the run-book, end to end on a fake source and a saved .npz ----

def test_runbook_end_to_end(tmp_path):
    """Steps 1-4 of the run-book plus F1-F4's options: open floor saved, replayed,
    the sock run, the lights arm, the cropped replay."""
    saved = tmp_path / "nb-open.npz"
    s2, lines, _ = run(["--open-floor", "--frames", "60", "--exposure", "--save", str(saved)],
                       open_floor(60))
    assert s2["frames"] == 60 and saved.exists()
    row = json.loads(lines[0])
    assert {"exposure_us", "iso", "return_share", "phantom_cols", "band_cols"} <= set(row)
    assert np.load(saved)["depth"].shape[0] == 60

    s1, _, _ = run(["--replay", str(saved)], source=FakeSource([]))          # step 1
    assert s1["frames"] == 60 and s1["phantom_share"] == s2["phantom_share"]
    assert s1["near_share_under_35"] == s2["near_share_under_35"]

    s3, _, _ = run(["--open-floor", "--frames", "60", "--preset", "high_accuracy"], open_floor(60, 2))
    assert s3["preset"] == "high_accuracy"                                   # step 3

    for cm in (40, 60, 100):                                                  # step 4
        s4, _, _ = run(["--sock-cm", str(cm), "--frames", "60"], open_floor(60, cm))
        assert "sock_marked_share" in s4 and s4["frames"] == 60

    f1, _, _ = run(["--open-floor", "--frames", "90", "--lights", "255,0", "--blocks", "15",
                    "--confidence", "150", "--exposure-us", "8000", "--iso", "400"],
                   open_floor(90, 3), make_lights=lambda: FakeLights())      # F1-F3's arms
    assert set(f1["by_lights"]) == {"on", "off"}
    assert f1["options"]["confidence"] == 150

    f4, _, _ = run(["--replay", str(saved), "--crop-bottom", "40"], source=FakeSource([]))
    assert f4["frames"] == 60                                                 # F4


def test_crop_larger_than_the_frame_clears_every_row(tmp_path):
    f = tmp_path / "ph.npz"
    np.savez(f, depth=np.stack(open_floor(12, phantom=True)))
    s, _, _ = run(["--replay", str(f), "--crop-bottom", "480"], source=FakeSource([]))
    assert s["phantom_share"] == 0.0 and s["band_zones_total"] == 0


class _Flaky(FakeLights):
    """Takes the lamps-on command, then the route goes down."""

    def send(self, cmd):
        if cmd["IO4"] == 0 and getattr(self, "down", False):
            self.attempts = getattr(self, "attempts", 0) + 1
            raise RuntimeError("route down")
        super().send(cmd)
        self.down = True


def test_zero_is_retried_and_a_failed_zero_is_loud_not_masking(capsys):
    fl = _Flaky()
    a = _args("--open-floor", "--frames", "10", "--lights", "255,0")
    src = FakeSource(open_floor(), fail_at=3)
    with pytest.raises(RuntimeError, match="device lost"):         # the original error survives
        nb.run(a, make_source=lambda _a: src, make_lights=lambda: fl, out=lambda s: None)
    assert fl.attempts == 3 and fl.closed and src.closed
    assert "LAMPS MAY STILL BE ON" in capsys.readouterr().err


def test_http_close_flushes_before_dropping_the_queue():
    h = nb._HttpLights.__new__(nb._HttpLights)
    h._h = mock.MagicMock()
    h.close()
    assert [c[0] for c in h._h.method_calls] == ["flush", "close"]


class _Q:
    """A depthai output queue's tryGet over a scripted list of frames."""

    def __init__(self, seqs, tag):
        self.items = [_F(q, tag) for q in seqs]

    def tryGet(self):
        return self.items.pop(0) if self.items else None


class _F:
    def __init__(self, seq, tag):
        self.seq, self.tag = seq, tag

    def getSequenceNum(self):
        return self.seq

    def getFrame(self):
        return np.full((4, 4), self.seq, np.uint16)

    def getExposureTime(self):
        return types.SimpleNamespace(total_seconds=lambda: 0.008)

    def getSensitivity(self):
        return 400


def _mono(depth, right, conf):
    dai = _fake_dai()
    with mock.patch.dict(sys.modules, {"depthai": dai}):
        src = nb._MonoSource("high_density")
    src._qd, src._qr, src._qc = _Q(depth, "d"), _Q(right, "r"), _Q(conf, "c")
    return src


def test_mono_read_returns_none_on_a_stall_so_the_guard_can_fire():
    assert _mono([], [], []).read() is None
    assert _mono([1], [1], []).read() is None            # a partner missing: not a set


def test_frames_are_matched_by_sequence_number_not_arrival_order():
    # right is one frame ahead, conf one behind: arrival order would pair 1 with 2 with 0
    src = _mono(depth=[1, 2, 3], right=[0, 1, 2, 3], conf=[1, 2, 3])
    got = [src.read() for _ in range(3)]
    assert all(g is not None for g in got)
    assert [int(g[0][0, 0]) for g in got] == [1, 2, 3]
    assert [int(c[0, 0]) for c in src.confidence] == [1, 2, 3]       # each conf is its depth's
    assert src.last_right.seq == 3
    assert src.unmatched_dropped == 1                    # right 0 never had partners


def test_a_frame_missing_a_partner_is_dropped_and_counted():
    src = _mono(depth=[1, 2, 3], right=[1, 3], conf=[1, 2, 3])        # right 2 never came
    seen = [src.read() for _ in range(3)]
    assert [int(g[0][0, 0]) for g in seen if g is not None] == [1, 3]
    assert [int(c[0, 0]) for c in src.confidence] == [1, 3]
    assert src.unmatched_dropped == 1


def test_matcher_buffer_is_capped():
    m = nb.SeqMatcher(("a", "b"))
    for q in range(nb.SeqMatcher.MAX_PENDING + 5):
        m.push("a", q, object())
    assert m.dropped == 5 and m.pop() is None


def test_summary_reports_the_dropped_count():
    src = FakeSource(open_floor(3))
    src.unmatched_dropped = 7
    s, lines, _ = run(["--open-floor", "--frames", "3"], source=src)
    assert s["unmatched_seqs_dropped"] == 7 and json.loads(lines[-1])["unmatched_seqs_dropped"] == 7
    s2, _, _ = run(["--open-floor", "--frames", "3"], open_floor(3))
    assert "unmatched_seqs_dropped" not in s2


def test_rows_are_flushed_by_default(capsys):
    a = _args("--open-floor", "--frames", "2")
    with mock.patch("builtins.print") as pr:
        nb.run(a, make_source=lambda _a: FakeSource(open_floor(2)))
    assert pr.call_args.kwargs.get("flush") is True


def test_a_late_partner_of_a_dropped_seq_is_not_counted_again():
    m = nb.SeqMatcher(("a", "b"))
    m.push("a", 2, 1)
    m.push("a", 3, 1)
    m.push("b", 3, 1)
    assert m.pop() is not None and m.dropped == 1      # 3 given, 2 abandoned
    m.push("b", 2, 1)                                  # the straggler
    assert m.pending() == 0 and m.pop() is None and m.dropped == 1


def test_matcher_backlog_widens_the_settle_window():
    class Backlogged(FakeSource):
        backlog = 3
    s, lines, _ = run(["--open-floor", "--frames", "12", "--lights", "255,0", "--blocks", "20"],
                      source=Backlogged(open_floor()), make_lights=lambda: FakeLights())
    rows = [json.loads(x) for x in lines[:-1]]
    assert [r["settling"] for r in rows[:9]] == [True] * 7 + [False] * 2     # 3 + 4


def test_stall_message_names_unmatched_seqs():
    class Dead(FakeSource):
        unmatched_dropped = 9

        def read(self):
            return None
    clock = [0.0]
    fake_time = types.SimpleNamespace(monotonic=lambda: clock[0],
                                      sleep=lambda s: clock.__setitem__(0, clock[0] + 3.0))
    with mock.patch.object(nb, "time", fake_time):
        with pytest.raises(SystemExit, match="9 sequence numbers dropped"):
            nb.run(_args("--open-floor", "--frames", "3"), make_source=lambda _a: Dead([]),
                   out=lambda s: None)


# ---- 3.252.K: the stereo filter flags, on a fake depthai whose config holds state ----

def _raw_config():
    """depthai 2.33's RawStereoDepthConfig as far as these flags and the two
    pipelines touch it, with that version's HIGH_DENSITY values (K1)."""
    ns = types.SimpleNamespace
    return ns(
        costMatching=ns(confidenceThreshold=245),
        algorithmControl=ns(enableLeftRightCheck=False, enableExtended=False, enableSubpixel=False,
                            leftRightCheckThreshold=10),
        postProcessing=ns(
            median=None,
            spatialFilter=ns(enable=False, holeFillingRadius=2, alpha=0.5, delta=0, numIterations=1),
            temporalFilter=ns(enable=False, alpha=0.4, delta=0),
            speckleFilter=ns(enable=False, speckleRange=50, differenceThreshold=2),
            thresholdFilter=ns(minRange=0, maxRange=65535),
            brightnessFilter=ns(minBrightness=0, maxBrightness=256)))


class _Config:
    """`initialConfig`: get() hands out a copy, set() replaces, as depthai does,
    so a change that is never set() back does not reach the pipeline."""

    def __init__(self):
        self.raw, self.sets = _raw_config(), 0

    def get(self):
        return copy.deepcopy(self.raw)

    def set(self, cfg):
        self.raw, self.sets = copy.deepcopy(cfg), self.sets + 1

    def setConfidenceThreshold(self, v):
        self.raw.costMatching.confidenceThreshold = v

    def setMedianFilter(self, v):
        self.raw.postProcessing.median = v


def _stateful_dai():
    dai = _fake_dai()
    stereo = mock.MagicMock()
    stereo.initialConfig = _Config()
    a = lambda: stereo.initialConfig.raw.algorithmControl
    stereo.setExtendedDisparity.side_effect = lambda v: setattr(a(), "enableExtended", v)
    stereo.setLeftRightCheck.side_effect = lambda v: setattr(a(), "enableLeftRightCheck", v)
    stereo.setSubpixel.side_effect = lambda v: setattr(a(), "enableSubpixel", v)
    other = mock.MagicMock()
    other.getResolutionWidth.return_value, other.getResolutionHeight.return_value = 640, 480
    dai.Pipeline.return_value.create.side_effect = (
        lambda kind: stereo if kind is dai.node.StereoDepth else other)
    return dai, stereo


def _config_from(*argv):
    """The stereo config `_make_source` builds for this command line."""
    dai, stereo = _stateful_dai()
    with mock.patch.dict(sys.modules, {"depthai": dai}), \
            mock.patch("robot.oakd_depth.OakdSource._baseline_cm", return_value=7.5):
        nb._make_source(_args(*argv))
    return stereo


def _flat(o, prefix=""):
    if isinstance(o, types.SimpleNamespace):
        return {k2: v2 for k, v in vars(o).items() for k2, v2 in _flat(v, f"{prefix}{k}.").items()}
    return {prefix[:-1]: o}


def _changed(*argv):
    """What these flags change from today's config (the driver's, OakdSource)."""
    today = _flat(_config_from("--open-floor").initialConfig.raw)
    got = _flat(_config_from("--open-floor", *argv).initialConfig.raw)
    assert got.keys() == today.keys()
    return {k: v for k, v in got.items() if v != today[k]}


def test_with_no_flag_the_config_is_the_drivers_field_for_field():
    plain, script = _config_from("--open-floor"), _config_from("--open-floor", "--exposure")
    for name in ("setDefaultProfilePreset", "setDepthAlign", "setOutputSize"):
        assert getattr(plain, name).call_args_list == getattr(script, name).call_args_list, name
    plain.setDefaultProfilePreset.assert_called_once_with("high_density")
    driver, own = plain.initialConfig, script.initialConfig
    assert driver.sets == own.sets == 0
    a, b = _flat(driver.raw), _flat(own.raw)
    assert a["postProcessing.median"] == "7x7" and a == b
    assert a["algorithmControl.enableExtended"] and a["algorithmControl.enableLeftRightCheck"]


@pytest.mark.parametrize("argv,changed", [
    (["--brightness", "10,240"], {"postProcessing.brightnessFilter.minBrightness": 10,
                                  "postProcessing.brightnessFilter.maxBrightness": 240}),
    (["--spatial", "on"], {"postProcessing.spatialFilter.enable": True}),
    (["--temporal", "on"], {"postProcessing.temporalFilter.enable": True}),
    (["--speckle", "on"], {"postProcessing.speckleFilter.enable": True}),
    (["--range-mm", "200,1500"], {"postProcessing.thresholdFilter.minRange": 200,
                                  "postProcessing.thresholdFilter.maxRange": 1500}),
    (["--spatial", "off"], {}), (["--temporal", "off"], {}), (["--speckle", "off"], {}),
])
def test_each_filter_flag_reaches_the_pipeline_config(argv, changed):
    assert _changed(*argv) == changed
    assert _config_from("--open-floor", *argv).initialConfig.sets == 1


def test_off_overrides_a_preset_that_has_the_filter_on():
    cfg = _Config()
    cfg.raw.postProcessing.spatialFilter.enable = True
    nb.apply_filters(types.SimpleNamespace(initialConfig=cfg), {"spatial": False})
    assert cfg.raw.postProcessing.spatialFilter.enable is False and cfg.sets == 1


def test_all_five_together_keep_the_confidence_threshold():
    changed = _changed("--confidence", "150", "--brightness", "0,200", "--spatial", "on",
                       "--temporal", "on", "--speckle", "on", "--range-mm", "0,1000")
    assert changed == {"costMatching.confidenceThreshold": 150,
                       "postProcessing.brightnessFilter.maxBrightness": 200,
                       "postProcessing.spatialFilter.enable": True,
                       "postProcessing.temporalFilter.enable": True,
                       "postProcessing.speckleFilter.enable": True,
                       "postProcessing.thresholdFilter.maxRange": 1000}


def test_the_scripts_pipeline_takes_the_calibrated_baseline_as_the_driver_does():
    dai = _fake_dai()
    dai.Device.return_value.readCalibration.return_value.getBaselineDistance.return_value = 7.9
    with mock.patch.dict(sys.modules, {"depthai": dai}):
        assert nb._MonoSource("high_density").intrinsics().baseline_cm == 7.9


def test_temporal_on_is_refused_with_blocks_only():
    with pytest.raises(SystemExit, match="temporal on with --blocks"):
        nb.check_args(_args("--open-floor", "--lights", "1,1", "--blocks", "15", "--temporal", "on"))
    nb.check_args(_args("--open-floor", "--lights", "1,1", "--temporal", "on"))
    nb.check_args(_args("--open-floor", "--lights", "1,1", "--blocks", "15", "--temporal", "off"))


def test_the_summary_records_the_filter_flags():
    s, _, _ = run(["--open-floor", "--frames", "3", "--spatial", "off", "--range-mm", "200,900"],
                  open_floor(3))
    assert s["options"] == {"spatial": False, "range_mm": (200, 900)}


@pytest.mark.parametrize("argv,msg", [
    (["--open-floor", "--brightness", "10"], "MIN,MAX"),
    (["--open-floor", "--brightness", "a,b"], "MIN,MAX"),
    (["--open-floor", "--brightness", "0,257"], "0 <= MIN < MAX <= 256"),
    (["--open-floor", "--brightness", "200,100"], "MIN < MAX"),
    (["--open-floor", "--range-mm=-1,500"], "MIN < MAX"),
    (["--open-floor", "--range-mm", "500,500"], "MIN < MAX"),
    (["--open-floor", "--range-mm", "0,70000"], "65535"),
    (["--replay", "x.npz", "--brightness", "0,200"], "--brightness need the device"),
    (["--replay", "x.npz", "--spatial", "off"], "--spatial need the device"),
    (["--replay", "x.npz", "--temporal", "on"], "--temporal need the device"),
    (["--replay", "x.npz", "--speckle", "on"], "--speckle need the device"),
    (["--replay", "x.npz", "--range-mm", "0,500"], "--range-mm need the device"),
])
def test_refused_filter_values(argv, msg):
    with pytest.raises(SystemExit, match=msg):
        nb.check_args(_args(*argv))


# ---- 3.252.N (amendment 7): the near floor by band, a taped lip, a flat page ----

LIP = 100.0


def _geom():
    from robot.oakd_depth import COLS, FOV_DEG, DepthGeometry
    return DepthGeometry(synth.BOARD, MOUNT, cols=COLS, fov_deg=FOV_DEG)


def lip_frames(n=20, seed=7, phantom=False, paint=0.0, lip=LIP):
    """Synthetic frames of a lip `lip` cm square ahead (3.249's scene: 18 cm down,
    a wall 90 cm past it). `phantom`: 80% of the bottom 60 rows read 30-90 cm,
    garbage both sides of the plane, the kind that put B1's nearest evidence at
    23 cm. `paint`: that share of the void's scored pixels (10-30 cm past the
    tape) reads the floor that is not there."""
    rng = np.random.default_rng(seed)
    z, flat = synth.depth_cm(MOUNT, lip_cm=lip), synth.depth_cm(MOUNT)
    sc = nb.Scorer(_geom(), lip_cm=lip)
    void = np.flatnonzero(sc.void)
    out = []
    for _ in range(n):
        d = synth.noisy_mm(z, rng)
        if phantom:
            blk = d[420:480]
            m = rng.random(blk.shape) < 0.8
            blk[m] = rng.integers(300, 900, int(m.sum()))
        if paint:
            v, f = d[::2, ::2], synth.noisy_mm(flat, rng)[::2, ::2]
            pick = rng.choice(void, int(paint * void.size), replace=False)
            r, c = np.unravel_index(pick, v.shape)
            v[r, c] = f[r, c]
        out.append(d)
    return out


def _score(frames, **kw):
    """The Scorer's summary of `frames`, numbered from PHANTOM_FROM (all scored)."""
    sc = nb.Scorer(_geom(), **kw)
    rows = []
    for i, d in enumerate(frames):
        r = sc.frame(d)
        r["frame"] = nb.PHANTOM_FROM + i
        rows.append(r)
    return sc, rows, sc.summary(rows)


def test_the_five_bands_are_rows_380_479_u_128_447_and_clear_of_the_blind_wedge():
    g, sc = _geom(), nb.Scorer(_geom())
    assert len(sc.bands) == 10
    u = np.arange(0, 640, g._s)[None, :].repeat(g._xn.shape[0], 0).ravel()
    v = g._rows[:, None].repeat(g._xn.shape[1], 1).ravel()
    assert u[sc.five].min() == 128 and u[sc.five].max() == 446
    assert v[sc.five].min() == 380 and v[sc.five].max() == 478
    assert not (g._blind.ravel() & sc.five).any()            # 13.6 cm, 2.3 deg (computed)
    assert (g._blind.ravel() & np.logical_or.reduce(sc.bands)).any()   # the wedge is there
    assert (g._floor_col.ravel()[sc.five] >= 0).all()        # every pixel inside the band's field


def test_floor_bands_read_a_glare_hole_and_phantoms_leave_the_plane():
    _, _, clean = _score(open_floor(12, seed=4))
    assert clean["floor_return_share"] > 0.95 and clean["floor_on_plane_share"] > 0.95
    glare = [d.copy() for d in open_floor(12, seed=4)]
    for d in glare:
        d[380:480, 192:256] = 0                              # band 3 returns nothing
    _, _, g = _score(glare)
    assert g["floor_bands"][3] == 0.0
    assert g["floor_return_share"] == pytest.approx(clean["floor_return_share"] - 0.2, abs=0.01)
    assert g["floor_on_plane_share"] == pytest.approx(clean["floor_on_plane_share"], abs=0.01)
    _, _, ph = _score(open_floor(12, seed=4, phantom=True))
    assert ph["floor_on_plane_share"] < clean["floor_on_plane_share"] - 0.05   # 0.915 vs 0.99
    assert ph["center_strip_share"] == pytest.approx(clean["center_strip_share"], abs=0.01)


def test_floor_scores_count_frames_ten_on_only():
    frames = open_floor(9, seed=5) + open_floor(3, seed=6)
    for d in frames[:9]:
        d[380:480] = 0
    s, _, _ = run(["--open-floor", "--frames", "12"], frames)
    assert s["scored_frames"] == 3 and s["floor_return_share"] > 0.95


def test_bar_lip_share_is_the_same_with_and_without_phantoms_and_b1s_is_not():
    """The bar: a lip at 100 cm, 20 frames, lip_share within 0.02 with and without
    phantoms in the bottom 60 rows. B1's own score (each column's nearest
    evidence) is printed beside it to show the phantoms bite."""
    sc, rows, clean = _score(lip_frames(), lip_cm=LIP)
    _, prows, ph = _score(lip_frames(phantom=True), lip_cm=LIP)
    assert len(sc.truth) == 91
    assert abs(clean["lip_share"] - ph["lip_share"]) <= 0.02
    assert clean["lip_share"] == ph["lip_share"] == 1.0      # 91 of 91, both ways
    assert clean["lip_frames"] == ph["lip_frames"] == 20
    b1 = np.median([sc.lip_columns(_geom()._strided(d), blank=False) / len(sc.truth)
                    for d in lip_frames(phantom=True)])
    assert b1 < 0.5                                          # 0.0 on these frames


def test_bar_painted_floor_over_five_percent_of_the_void_raises_false_floor_share():
    _, _, clean = _score(lip_frames(), lip_cm=LIP)
    _, _, painted = _score(lip_frames(paint=0.05), lip_cm=LIP)
    assert clean["false_floor_share"] <= 0.005               # 0.001
    assert painted["false_floor_share"] - clean["false_floor_share"] >= 0.02   # 0.050
    assert painted["lip_share"] == clean["lip_share"]


def test_one_frame_that_loses_the_lip_is_counted():
    frames = lip_frames(12)
    sc = nb.Scorer(_geom(), lip_cm=LIP)
    v = frames[5][::2, ::2].reshape(-1)
    v[sc.cross_fwd >= LIP - 5] = 0                           # nothing returns past the tape
    frames[5][::2, ::2] = v.reshape(frames[5][::2, ::2].shape)
    _, rows, s = _score(frames, lip_cm=LIP)
    assert rows[5]["lip_cols"] < nb.LIP_MIN_COLS
    assert s["lip_frames"] == 11 and s["scored_frames"] == 12


def test_blanking_only_takes_pixels_more_than_ten_cm_short_of_the_tape():
    sc = nb.Scorer(_geom(), lip_cm=LIP)
    fwd = sc.cross_fwd
    assert (fwd[sc.blank] < LIP - 10).all() and not sc.blank[fwd >= LIP - 10].any()
    assert ((fwd[sc.void] >= LIP + 10) & (fwd[sc.void] <= LIP + 30)).all()


def test_a_lip_no_column_can_see_is_refused():
    from robot.oakd_depth import DepthGeometry, Mount
    steep = DepthGeometry(synth.BOARD, Mount(height_cm=13.6, pitch_deg=40.0, x_cm=9.5))
    with pytest.raises(SystemExit, match="nothing to score"):     # its top ray meets the floor at ~57 cm
        nb.Scorer(steep, lip_cm=100.0)


def page_frames(n=12, cm=100.0, hole=0.0, seed=8):
    """Open floor with a flat page `cm` ahead filling the image's center; `hole`:
    that share of the patch's rows returns nothing."""
    out = []
    for d in open_floor(n, seed=seed):
        d[180:300, 260:380] = int(cm * 10)
        if hole:
            d[208:208 + int(64 * hole), 288:352] = 0
        out.append(d)
    return out


def test_target_patch_reads_the_page_depth_and_its_return_share():
    _, _, s = _score(page_frames(), target_cm=100.0)
    assert s["target_depth_cm"] == 100.0 and s["target_return_share"] == 1.0
    _, _, h = _score(page_frames(hole=0.5, cm=103.0), target_cm=100.0)
    assert h["target_depth_cm"] == 103.0 and h["target_return_share"] == 0.5
    sc = nb.Scorer(_geom(), target_cm=100.0)
    assert sc.target == (slice(208, 272), slice(288, 352))


@pytest.mark.parametrize("argv,changed", [
    (["--speckle", "on", "--speckle-range", "200", "--speckle-diff", "2"],
     {"postProcessing.speckleFilter.enable": True,
      "postProcessing.speckleFilter.speckleRange": 200}),
    (["--speckle", "on", "--speckle-range", "50", "--speckle-diff", "3"],
     {"postProcessing.speckleFilter.enable": True,
      "postProcessing.speckleFilter.differenceThreshold": 3}),
])
def test_speckle_values_reach_the_pipeline_config(argv, changed):
    assert _changed(*argv) == changed


def test_the_scoring_options_change_neither_the_source_nor_the_config():
    assert _changed("--lip-cm", "100") == {} and _changed("--target-cm", "100") == {}
    with mock.patch.object(nb, "_MonoSource") as mono, mock.patch.object(nb, "OakdSource") as plain:
        nb._make_source(_args("--open-floor", "--lip-cm", "100"))
        nb._make_source(_args("--open-floor", "--target-cm", "100"))
        assert plain.call_count == 2 and not mono.called


@pytest.mark.parametrize("argv,msg", [
    (["--open-floor", "--speckle-range", "50"], "needs --speckle on"),
    (["--open-floor", "--speckle", "off", "--speckle-diff", "2"], "needs --speckle on"),
    (["--open-floor", "--speckle", "on", "--speckle-range=-1"], "0-65535"),
    (["--open-floor", "--speckle", "on", "--speckle-diff", "256"], "0-255"),
    (["--replay", "x.npz", "--speckle", "on", "--speckle-range", "50"], "need the device"),
    (["--sock-cm", "60", "--lip-cm", "100"], "not with --sock-cm"),
    (["--open-floor", "--lip-cm", "100", "--target-cm", "100"], "run them apart"),
    (["--open-floor", "--lip-cm", "10"], "20-200"),
    (["--open-floor", "--target-cm", "250"], "20-200"),
])
def test_refused_scoring_values(argv, msg):
    with pytest.raises(SystemExit, match=msg):
        nb.check_args(_args(*argv))


def test_the_summary_records_the_speckle_values():
    s, _, _ = run(["--open-floor", "--frames", "3", "--speckle", "on", "--speckle-range", "50",
                   "--speckle-diff", "2"], open_floor(3))
    assert s["options"] == {"speckle": True, "speckle_range": 50, "speckle_diff": 2}


def test_save_keeps_the_right_mono_frames_beside_the_depth(tmp_path):
    src = FakeSource(open_floor(4))
    src.mono = [np.full((480, 640), k, np.uint8) for k in range(4)]
    f = tmp_path / "s.npz"
    run(["--open-floor", "--frames", "4", "--exposure", "--save", str(f)], source=src)
    got = np.load(f)
    assert got["depth"].shape == (4, 480, 640) and got["right"].shape == (4, 480, 640)
    assert [int(m[0, 0]) for m in got["right"]] == [0, 1, 2, 3]
    plain = tmp_path / "p.npz"
    run(["--open-floor", "--frames", "2", "--save", str(plain)], source=FakeSource(open_floor(2)))
    assert "right" not in np.load(plain)                     # OakdSource has no mono out


def test_the_scripts_source_keeps_each_right_frame_with_its_depth():
    src = _mono(depth=[1, 2], right=[1, 2], conf=[1, 2])
    src.read(), src.read()
    assert [int(m[0, 0]) for m in src.mono] == [1, 2]


def test_rows_print_no_internal_counts():
    _, lines, _ = run(["--open-floor", "--lip-cm", "100", "--frames", "2"], lip_frames(2))
    row = json.loads(lines[0])
    assert not [k for k in row if k.startswith("_")]
    assert {"floor_bands", "floor_return_share", "floor_on_plane_share", "center_strip_share",
            "lip_cols", "lip_share", "false_floor_share"} <= set(row)


def test_lights_arms_report_the_five_bands_mean():
    s, _, _ = run(["--open-floor", "--frames", "40", "--lights", "255,0", "--blocks", "10"],
                  open_floor(40, 9), make_lights=lambda: FakeLights())
    assert s["by_lights"]["on"]["floor_return_share"] > 0.95


def test_runbook_f7_to_f11_end_to_end(tmp_path):
    """The order in one hold, every run with --exposure, against a fake source:
    C0, F7's three, F8's two, F9, F10's two on the floor; the sock at three
    distances; the plane's page; the stairwell's edge runs, saved and the
    F4 winner scored on C0's saved edge frames."""
    c = ["--exposure", "--confidence", "245"]
    floor = [[], ["--brightness", "0,250"], ["--brightness", "0,230"], ["--brightness", "0,200"],
             ["--speckle", "on", "--speckle-range", "50", "--speckle-diff", "2"],
             ["--speckle", "on", "--speckle-range", "200", "--speckle-diff", "2"],
             ["--brightness", "0,230", "--speckle", "on", "--speckle-range", "50",
              "--speckle-diff", "2"],
             ["--spatial", "on"], ["--temporal", "on"]]
    for k, arm in enumerate(floor):                                          # step 1
        s, _, _ = run(["--open-floor", "--frames", "60", *c, *arm], open_floor(60, 20 + k))
        assert s["scored_frames"] == 51 and len(s["floor_bands"]) == 10
        assert s["phantom_share"] is not None and s["floor_on_plane_share"] > 0.9
        assert s["center_strip_share"] > 0.9
    for cm in (40, 60, 100):                                                 # step 2
        s, _, _ = run(["--sock-cm", str(cm), "--frames", "60", *c, "--brightness", "0,230"],
                      open_floor(60, cm))
        assert "sock_marked_share" in s
    s, _, _ = run(["--open-floor", "--target-cm", "100", "--frames", "40", *c],
                  page_frames(40))                                           # steps 3, 4
    assert s["target_depth_cm"] == 100.0 and s["target_return_share"] == 1.0
    edge = tmp_path / "c0-edge.npz"                                          # step 6
    c0, _, _ = run(["--open-floor", "--lip-cm", "100", "--frames", "40", *c, "--save", str(edge)],
                   lip_frames(40))
    assert c0["lip_frames"] == c0["scored_frames"] == 31 and c0["lip_share"] >= 0.5
    for arm in floor[1:4] + floor[4:5]:
        s, _, _ = run(["--open-floor", "--lip-cm", "100", "--frames", "40", *c, *arm],
                      lip_frames(40, phantom=True))
        assert s["lip_frames"] == 31 and s["lip_share"] >= c0["lip_share"] - 0.05
        assert s["false_floor_share"] <= c0["false_floor_share"] + 0.02
    f4, _, _ = run(["--replay", str(edge), "--lip-cm", "100", "--crop-bottom", "40"],
                   source=FakeSource([]))
    assert f4["lip_share"] == c0["lip_share"] and f4["frames"] == 40


def test_blanking_never_makes_a_dim_frame_read_blind():
    """Thermos: the 2% blind rule is judged on the frame as it came. A frame
    whose returns are mostly near floor (blanked) still scores its lip; a
    frame blind as it came scores none."""
    sc = nb.Scorer(_geom(), lip_cm=LIP)
    d = lip_frames(1)[0]
    v = d[::2, ::2].reshape(-1).copy()
    keep = sc.blank | ((sc.cross_fwd >= LIP - 3) & (sc.cross_fwd <= LIP + 8))
    v[~keep] = 0
    assert np.count_nonzero(v[~sc.blank]) < 0.02 * v.size <= np.count_nonzero(v)
    assert sc.lip_columns(v) >= nb.LIP_MIN_COLS
    assert sc.lip_columns(np.zeros_like(v)) == 0
    lone = lip_frames(1)[0][::2, ::2].reshape(-1).copy()
    lone[~((sc.cross_fwd >= LIP - 3) & (sc.cross_fwd <= LIP + 8))] = 0   # only the lip band
    assert 0 < np.count_nonzero(lone) < 0.02 * lone.size     # blind as it came, by the driver's rule
    assert sc.lip_columns(lone) == 0
    from robot import oakd_depth
    assert oakd_depth.BLIND_SHARE == 0.02                    # put back


def test_save_without_the_scripts_pipeline_says_no_mono_was_saved(tmp_path, capsys):
    run(["--open-floor", "--frames", "2", "--save", str(tmp_path / "p.npz")],
        source=FakeSource(open_floor(2)))
    assert "no right mono frames saved" in capsys.readouterr().err


@pytest.mark.parametrize("flag,name", [("--save", "f.npz"), ("--still", "f.png")])
def test_frames_are_refused_inside_any_checkout(flag, name, tmp_path, monkeypatch):
    """Review: a saved frame is an image of a home; inside a checkout a `git add`
    could commit it (`.gitignore` takes `*.npz`, but not every `.png`)."""
    monkeypatch.chdir(nb.REPO_ROOT)
    refused = [name,                                                   # relative: the repo root
               os.path.join(nb.REPO_ROOT, "evaluations", "new-dir", name)]
    link = tmp_path / "into-repo"
    link.symlink_to(nb.REPO_ROOT)
    refused.append(str(link / name))
    other = tmp_path / "clone"                       # another clone, or a worktree (.git a file)
    (other / "sub").mkdir(parents=True)
    (other / ".git").write_text("gitdir: /elsewhere\n")
    refused.append(str(other / "sub" / name))
    for path in refused:
        with pytest.raises(SystemExit, match="outside the checkout"):
            nb.check_args(_args("--open-floor", flag, path))
    a = _args("--open-floor", flag, str(tmp_path / name))
    nb.check_args(a)


def test_a_tilde_is_expanded_for_the_write_as_for_the_check(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    a = _args("--open-floor", "--save=~/f.npz", "--still=~/f.png")
    nb.check_args(a)
    assert a.save == str(tmp_path / "f.npz") and a.still == str(tmp_path / "f.png")


@pytest.mark.parametrize("path", ["{repo}/", "{repo}/.", "{repo}/evaluations/..", "{tmp}", ""])
def test_a_folder_is_refused_as_an_output(path, tmp_path):
    p = path.format(repo=nb.REPO_ROOT, tmp=tmp_path)
    for flag in ("--save", "--still"):
        with pytest.raises(SystemExit, match="names a folder"):
            nb.check_args(_args("--open-floor", f"{flag}={p}"))


def test_the_npz_suffix_is_added_before_the_check(tmp_path):
    """numpy writes f.npz for "f": a link at f.npz into a checkout is caught."""
    (tmp_path / "f.npz").symlink_to(os.path.join(nb.REPO_ROOT, "nb-x.npz"))
    with pytest.raises(SystemExit, match="outside the checkout"):
        nb.check_args(_args("--open-floor", "--save", str(tmp_path / "f")))
    a = _args("--open-floor", "--save", str(tmp_path / "g"))
    nb.check_args(a)
    assert a.save == str(tmp_path / "g.npz")


def test_this_scripts_tree_is_refused_without_a_git_folder(tmp_path, monkeypatch):
    tree = tmp_path / "copied-service"
    (tree / "evaluations").mkdir(parents=True)
    monkeypatch.setattr(nb, "REPO_ROOT", str(tree))
    with pytest.raises(SystemExit, match="outside the checkout"):
        nb.check_args(_args("--open-floor", "--save", str(tree / "evaluations" / "f.npz")))
    nb.check_args(_args("--open-floor", "--save", str(tmp_path / "f.npz")))


def test_repo_root_is_a_checkout():
    assert os.path.isfile(os.path.join(nb.REPO_ROOT, "CLAUDE.md"))
    assert nb.checkout_of(os.path.join(nb.REPO_ROOT, "x.npz")) == os.path.realpath(nb.REPO_ROOT)
    assert nb.checkout_of("/x.npz") is None
