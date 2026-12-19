# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_video_track_3331.py

3.331.V -- the video reader (`evaluations/mujoco-3329/rover/video_track.py`),
proved on synthetic clips with known truth. The bars are the section file's
(V1-V9), written before any of this was measured.

The OpenCV-dependent half skips as a whole where `cv2` is absent (the
project's suite never needs it: `pip install -r
evaluations/mujoco-3329/rover/requirements.txt`). The numpy half (sync,
run numbers, the frame-log reader) always runs.

Run with: pytest tests/test_video_track_3331.py -v
"""

import importlib.util
import json
import math
import os
import sys

import numpy as np
import pytest

_P = os.path.join(os.path.dirname(__file__), "..", "evaluations", "mujoco-3329", "rover", "video_track.py")
_spec = importlib.util.spec_from_file_location("video_track", _P)
vt = importlib.util.module_from_spec(_spec)
sys.modules["video_track"] = vt
_spec.loader.exec_module(vt)

FPS = 60.0
CAM_H = 1.9
RM = vt.RoverMarkers()
# floor markers as seen from above: the lane frame (+x right, +y up in the picture)
LAYOUT = {0: (-0.9, 0.5), 1: (0.9, 0.5), 2: (0.9, -0.5), 3: (-0.9, -0.5)}


# ---------------------------------------------------------------- truth

def stop_run_truth(v=0.3, decel=0.5, cruise=1.2, rest=0.5, fps=FPS, yaw=0.0, start=(-0.5, 0.0)):
    """Rest, 0.2 s ramp up, cruise, a stop command, decelerate at `decel`
    m/s^2, rest. Returns t, s (travel along +x), t_stop_cmd. Truth for the
    stop distance is v^2/(2 decel) plus the 1 command-to-brake dead time."""
    t_up, dead = 0.2, 0.05
    t0 = rest
    t1 = t0 + t_up
    t2 = t1 + cruise
    t3 = t2 + dead + v / decel
    t_end = t3 + rest
    t = np.arange(0, t_end, 1 / fps)
    s = np.zeros_like(t)
    for i, ti in enumerate(t):
        if ti < t0:
            s[i] = 0
        elif ti < t1:
            s[i] = 0.5 * v / t_up * (ti - t0) ** 2
        elif ti < t2 + dead:
            s[i] = 0.5 * v * t_up + v * (ti - t1)
        elif ti < t3:
            tt = ti - (t2 + dead)
            s[i] = 0.5 * v * t_up + v * (t2 + dead - t1) + v * tt - 0.5 * decel * tt ** 2
        else:
            tt = v / decel
            s[i] = 0.5 * v * t_up + v * (t2 + dead - t1) + v * tt - 0.5 * decel * tt ** 2
    s_stop = np.interp(t2, t, s)
    return t, s, t2, float(s[-1] - s_stop)


def synth_track(t, xy, yaw, noise_m=0.002, noise_deg=0.25, seed=0):
    rng = np.random.default_rng(seed)
    n = len(t)
    return vt.Track(t=np.asarray(t, float),
                    xy=np.asarray(xy, float) + rng.normal(0, noise_m, (n, 2)),
                    yaw=np.asarray(yaw, float) + np.radians(rng.normal(0, noise_deg, n)),
                    found=np.ones(n, bool), n_frames=n)


def wheel_rows(t, s, dt, rng, stop_t_mono, zero_dl=None):
    """Frame-log rows for a run: rx frames carrying the fork's odometers
    (0.1 mm), a tx for a speed, a zero tx at the stop, and its `dl`."""
    rows, seq = [], 0
    for ti, si in zip(t, s):
        tenth = int(round((si + rng.normal(0, 0.0001)) * 10000))
        rows.append({"seq": seq, "dir": "rx", "mono": float(ti + dt), "wall": 0.0, "frame": True,
                     "raw": json.dumps({"T": 1001, "L": 0, "R": 0, "odlt": tenth, "odrt": tenth})})
        seq += 1
    rows.append({"seq": seq, "dir": "tx", "route": "http", "mono": float(t[0] + dt + 0.4), "id": 1,
                 "cmd": {"T": 1, "L": 0.3, "R": 0.3}, "ok": True}); seq += 1
    rows.append({"seq": seq, "dir": "tx", "route": "http", "mono": float(stop_t_mono - 0.012), "id": 2,
                 "cmd": {"T": 1, "L": 0, "R": 0}, "ok": True}); seq += 1
    rows.append({"seq": seq, "dir": "dl", "mono": float(stop_t_mono - 0.01), "id": 2, "status": 200,
                 "queued": float(stop_t_mono - 0.012), "sent": float(stop_t_mono - 0.01),
                 "answered": float(stop_t_mono + 0.01), "cmd": {"T": 1, "L": 0, "R": 0}})
    return rows


# -------------------------------------------- numpy half: always runs

def test_a_rest_survives_the_readers_own_noise():
    """3.385.E fix11: the end-to-end clip's 0.35 s rests, read with V5's
    noise (2.5 mm, heading sigma 0.5 degree), are found in every seed. The
    two-point speed and yaw rate lost one in 14 of these 100 seeds; the
    board's end-to-end run (OpenCV) failed on it."""
    t, s, _, _ = stop_run_truth(v=0.5, decel=0.8, cruise=0.5, rest=0.35)
    xy = np.c_[-0.4 + s, np.zeros_like(s)]
    lost = []
    for seed in range(100):
        tr = synth_track(t, xy, np.zeros_like(t), noise_m=0.0025, noise_deg=0.5, seed=seed)
        try:
            vt.rest_stretches(tr)
        except ValueError:
            lost.append(seed)
    assert lost == [], f"{len(lost)} of 100 seeds lost a rest"


def test_wheel_track_reads_fork_and_stock_odometers():
    rows = [{"dir": "rx", "frame": True, "mono": 1.0, "raw": json.dumps({"T": 1001, "odlt": 10000, "odrt": 10000})},
            {"dir": "rx", "frame": True, "mono": 2.0, "raw": json.dumps({"T": 1001, "odl": 150, "odr": 150})},
            {"dir": "rx", "frame": False, "mono": 3.0, "raw": "not json"},
            {"dir": "tx", "mono": 4.0}]
    t, s = vt.wheel_track(rows)
    assert list(t) == [1.0, 2.0] and np.allclose(s, [1.0, 1.5])


def test_stop_time_uses_midpoint_of_sent_and_answered_and_carries_the_half_width():
    rows = [{"dir": "tx", "route": "http", "mono": 1.0, "id": 1, "cmd": {"T": 1, "L": 0.3, "R": 0.3}},
            {"dir": "tx", "route": "http", "mono": 5.00, "id": 2, "cmd": {"T": 1, "L": 0, "R": 0}},
            {"dir": "dl", "id": 2, "status": 200, "queued": 5.0, "sent": 5.020, "answered": 5.060}]
    t, hw = vt.stop_time(rows)
    assert t == pytest.approx(5.040) and hw == pytest.approx(0.020)


def test_stop_time_serial_brackets_the_write_and_falls_back_to_queue_time():
    rows = [{"dir": "tx", "route": "http", "mono": 1.0, "id": 1, "cmd": {"T": 1, "L": 0.3, "R": 0.3}},
            {"dir": "tx", "route": "serial", "mono": 5.0, "written": 5.002, "id": 2, "cmd": {"T": 1, "L": 0, "R": 0}}]
    assert vt.stop_time(rows) == pytest.approx((5.001, 0.001))
    rows[1] = {"dir": "tx", "route": "http", "mono": 5.0, "id": 2, "cmd": {"T": 1, "L": 0, "R": 0}}
    assert vt.stop_time(rows) == (5.0, vt.UNSENT_HALFWIDTH_S)   # no dl: queue time, a WIDE width, never 0
    assert vt.stop_time(rows[:1]) is None             # no zero at all


@pytest.mark.parametrize("seed", range(20))
def test_V6_sync_error_within_one_frame_after_the_fit(seed):
    """V6: random true offset within +-200 ms, 0.1 mm odometer noise: the fit
    is within 17 ms on every run; the coarse onset alone is only reported."""
    rng = np.random.default_rng(seed)
    v = float(rng.choice([0.2, 0.3, 0.4, 0.5]))
    t, s, t_stop, _ = stop_run_truth(v=v, cruise=1.6)
    dt_true = float(rng.uniform(-0.2, 0.2)) + 1000.0
    rows = wheel_rows(t, s, dt_true, rng, t_stop + dt_true)
    wt, ws = vt.wheel_track(rows)
    video_s = s + rng.normal(0, 0.002, len(s))         # the video's own noise, 2 mm
    # the video's clock starts at a different moment: its t is the same truth
    coarse, fine, res = vt.sync_offset(t, video_s, wt, ws)
    assert abs(fine - dt_true) <= 0.017, (fine - dt_true, coarse - dt_true)
    assert res < 0.01


def test_V6_slip_reads_as_slip_over_speed_and_is_not_barred():
    """A body 5 mm behind its wheels at steady speed: the fit reads about
    slip / v (recorded in the section, not barred)."""
    rng = np.random.default_rng(1)
    v = 0.3
    t, s, t_stop, _ = stop_run_truth(v=v, cruise=1.6)
    shifted = s - 0.005 * np.clip(s / 0.1, 0, 1)        # 5 mm slip appearing in the first 10 cm
    rows = wheel_rows(t, s, 1000.0, rng, t_stop + 1000.0)
    wt, ws = vt.wheel_track(rows)
    _, fine, _ = vt.sync_offset(t, shifted, wt, ws)
    assert abs((fine - 1000.0) - (-0.005 / v)) < 0.012   # the body lags its wheels: the video reads late


def test_stop_time_follows_a_coalesced_zero_to_the_command_that_was_sent():
    """Review: the first zero is often replaced (coalesced) before it is sent."""
    rows = [{"dir": "tx", "route": "http", "mono": 1.0, "id": 1, "cmd": {"T": 1, "L": 0.3, "R": 0.3}, "ok": True},
            {"dir": "tx", "route": "http", "mono": 5.000, "id": 2, "cmd": {"T": 1, "L": 0, "R": 0}, "ok": True},
            {"dir": "tx", "route": "http", "mono": 5.050, "id": 3, "cmd": {"T": 1, "L": 0, "R": 0}, "ok": True},
            {"dir": "gone", "mono": 5.050, "id": 2, "why": "coalesced", "by": 3},
            {"dir": "dl", "id": 3, "status": 200, "queued": 5.05, "sent": 5.09, "answered": 5.13}]
    t, hw = vt.stop_time(rows)
    assert t == pytest.approx(5.11) and hw == pytest.approx(0.02)


def test_stop_time_ignores_idle_zeros_before_the_run_and_refused_commands():
    rows = [{"dir": "tx", "route": "http", "mono": 0.5, "id": 1, "cmd": {"T": 1, "L": 0, "R": 0}, "ok": True},
            {"dir": "tx", "route": "http", "mono": 1.0, "id": 2, "cmd": {"T": 1, "L": 0.3, "R": 0.3}, "ok": True},
            {"dir": "tx", "route": "http", "mono": 3.0, "id": 3, "cmd": {"T": 1, "L": 0, "R": 0}, "ok": False,
             "requested": {"T": 1, "L": 0.3, "R": 0.3}},      # substituted by the stale-command rule
            {"dir": "tx", "route": "http", "mono": 4.0, "id": 4, "cmd": {"T": 1, "L": 0, "R": 0}, "ok": True},
            {"dir": "dl", "id": 4, "status": 200, "queued": 4.0, "sent": 4.01, "answered": 4.03}]
    assert vt.stop_time(rows, after=0.0)[0] == pytest.approx(4.02)
    assert vt.stop_time(rows, after=0.4)[0] == pytest.approx(4.02)   # the idle zero at 0.5 is not the stop


def test_slice_rows_cuts_one_run_out_of_a_days_log():
    rows = [{"dir": "tx", "mono": 1.0}, {"dir": "tx", "mono": 50.0}, {"dir": "dl", "queued": 49.9, "mono": 50.0},
            {"dir": "rx", "mono": 99.0}]
    assert len(vt.slice_rows(rows, 40.0, 60.0)) == 2


@pytest.mark.parametrize("seed", range(5))
def test_sync_a_reversing_run(seed):
    """Review: reverse passes have negative wheel travel; the projected video
    travel is positive."""
    rng = np.random.default_rng(seed)
    t, s, t_stop, _ = stop_run_truth(v=0.3, cruise=1.6)
    dt = 321.0 + float(rng.uniform(-0.2, 0.2))
    rows = wheel_rows(t, -s, dt, rng, t_stop + dt)
    wt, ws = vt.wheel_track(rows)
    xy = np.c_[0.8 - s, np.zeros_like(s)]
    tr = synth_track(t, xy, np.zeros_like(t), seed=seed)
    _, fine, _ = vt.sync_offset(tr.t, vt._path_s(tr)[1], wt, ws)
    assert abs(fine - dt) <= 0.017


def test_sync_with_bunched_equal_stamps_and_stock_centimetre_odometers():
    """Review: rx rows read in one chunk share a `mono`; the stock odometer
    moves in whole centimetres."""
    rng = np.random.default_rng(2)
    t, s, t_stop, _ = stop_run_truth(v=0.3, cruise=1.6)
    dt = 99.0 + 0.07
    wt = np.round((t + dt) / 0.05) * 0.05            # frames bunched onto 50 ms ticks
    ws = np.round(s * 100) / 100                     # centimetres
    rows = [{"dir": "rx", "frame": True, "mono": float(a), "raw": json.dumps({"T": 1001, "odl": int(round(b * 100)), "odr": int(round(b * 100))})}
            for a, b in zip(wt, ws)]
    w_t, w_s = vt.wheel_track(rows)
    _, fine, _ = vt.sync_offset(t, s + rng.normal(0, 0.002, len(s)), w_t, w_s)
    assert abs(fine - dt) <= 0.02


def test_sync_refuses_without_motion():
    t = np.arange(0, 2, 1 / FPS)
    with pytest.raises(ValueError):
        vt.sync_offset(t, np.zeros_like(t), t + 5, np.zeros_like(t))


@pytest.mark.parametrize("seed", range(20))
def test_V4_stop_distance_pivot_lateral_held_crossed(seed):
    rng = np.random.default_rng(100 + seed)
    # ---- a stop run along a (slightly turned) lane
    lane = math.radians(float(rng.uniform(-15, 15)))
    d = np.array([math.cos(lane), math.sin(lane)])
    nrm = np.array([-d[1], d[0]])
    v = float(rng.choice([0.2, 0.3, 0.4, 0.5]))
    t, s, t_stop, true_stop = stop_run_truth(v=v, decel=float(rng.uniform(0.4, 1.0)), cruise=1.0)
    lat_true = float(rng.uniform(-0.06, 0.06))
    drift = lat_true * np.clip((s - s[0]) / s[-1], 0, 1)        # slow drift to the end
    xy = np.array([-0.3, 0.1]) + np.outer(s, d) + np.outer(drift, nrm)
    yaw_true = lane + math.radians(float(rng.uniform(-3, 3))) * np.clip(s / s[-1], 0, 1)
    tr = synth_track(t, xy, yaw_true, seed=seed)
    dt = 777.0 + float(rng.uniform(-0.2, 0.2))
    stop_dl = t_stop + dt
    rows = wheel_rows(t, s, dt, rng, stop_dl)
    wt, ws = vt.wheel_track(rows)
    _, fine, _ = vt.sync_offset(tr.t, vt._path_s(tr)[1], wt, ws)
    st, hw = vt.stop_time(rows)
    nums = vt.run_numbers(tr, fine, stop_mono=st, stop_halfwidth_s=hw, lane_dir=tuple(d))
    # the stop time read from the board's answer window is within 10 ms of the true stop
    assert abs(nums.stop_distance_m - true_stop) <= 0.010, (nums.stop_distance_m, true_stop)
    assert abs(nums.lateral_offset_m - lat_true) <= 0.007
    assert abs(nums.heading_change_deg - math.degrees(yaw_true[-1] - yaw_true[0])) <= 1.0
    assert nums.stop_halfwidth_m == pytest.approx(v * 0.01, rel=0.5)

    # ---- a pivot: 45..180 degrees, the position held
    tp = np.arange(0, 3.0, 1 / FPS)
    ang = math.radians(float(rng.choice([45, 90, 180]))) * np.clip((tp - 0.8) / 1.0, 0, 1) ** 1.0
    trp = synth_track(tp, np.tile([0.2, -0.1], (len(tp), 1)), ang, seed=seed + 500)
    npv = vt.run_numbers(trp, 0.0)
    assert abs(npv.pivot_deg - math.degrees(ang[-1])) <= 1.0


@pytest.mark.parametrize("seed", range(20))
def test_V4_held_and_crossed(seed):
    rng = np.random.default_rng(900 + seed)
    t = np.arange(0, 8.0, 1 / FPS)
    held_true = 0.0 if seed % 2 else float(rng.uniform(0.3, 1.2))
    x = np.zeros_like(t)
    t_edge = 2.0
    for i, ti in enumerate(t):
        if ti < 0.5:
            x[i] = 0
        elif ti < t_edge:
            x[i] = 0.1 * (ti - 0.5)
        elif ti < t_edge + held_true:
            x[i] = 0.1 * (t_edge - 0.5)
        else:
            x[i] = 0.1 * (t_edge - 0.5) + 0.1 * (ti - t_edge - held_true)
    x = np.minimum(x, 0.45)
    tr = synth_track(t, np.c_[x, np.zeros_like(x)], np.zeros_like(t), noise_m=0.0008, seed=seed)
    # the 'wheels' command is active from 0.4 s to 5.0 s (mono = video t + 50)
    nums = vt.run_numbers(tr, 50.0, cmd_active=(50.4, 55.0 + held_true),
                          edge={"point": (0.14, 0.0), "normal": (1.0, 0.0), "rear_x": 0.12})
    assert abs(nums.held_s - held_true) <= 0.033, (nums.held_s, held_true)
    assert nums.crossed is True                         # rear axle: 0.45 - 0.12 = 0.33 > 0.14
    short = vt.run_numbers(tr, 50.0, edge={"point": (0.40, 0.0), "normal": (1.0, 0.0), "rear_x": 0.12})
    assert short.crossed is False


# ---------------------------------------- cv2 half: skips without it

cv2 = vt.cv2
needs_cv2 = pytest.mark.skipif(cv2 is None, reason="OpenCV is the video reader's own dependency")


class Synth:
    """A pinhole camera over the floor. Truth world: lane frame, z up."""

    def __init__(self, w=1920, h=1080, cam_h=CAM_H, f=None, tilt_deg=0.0, tilt_dir=0.0, cam_xy=(0.0, 0.0)):
        self.w, self.h, self.H = w, h, cam_h
        self.f = f or w / 2.4 * cam_h
        t = math.radians(tilt_deg)
        a = math.radians(tilt_dir)
        axis = np.array([math.cos(a), math.sin(a), 0.0])
        K = np.array([[0, -axis[2], axis[1]], [axis[2], 0, -axis[0]], [-axis[1], axis[0], 0]])
        self.Rt = np.eye(3) + math.sin(t) * K + (1 - math.cos(t)) * (K @ K)
        self.c = np.array([cam_xy[0], cam_xy[1], cam_h])

    def project(self, pts_xyz):
        p = np.asarray(pts_xyz, float).reshape(-1, 3) - self.c
        p = p @ self.Rt.T
        xc, yc, zc = p[:, 0], -p[:, 1], -p[:, 2]              # looking down: depth = -z
        return np.c_[self.f * xc / zc + self.w / 2, self.f * yc / zc + self.h / 2]

    def blank(self, level=150, rng=None):
        img = np.full((self.h, self.w), level, np.uint8)
        return img

    def paste(self, img, marker_id, corners_world, z):
        m = vt.marker_image(marker_id, px=240, border=1)
        pad = 240 // 6
        src = np.float32([[pad, pad], [240 + pad, pad], [240 + pad, 240 + pad], [pad, 240 + pad]])
        # the quiet zone: extend the outline by one module (1/6 of the marker)
        c = np.asarray(corners_world, float)
        ctr = c.mean(0)
        ext = ctr + (c - ctr) * (8 / 6)
        full = np.float32([[0, 0], [m.shape[1], 0], [m.shape[1], m.shape[0]], [0, m.shape[0]]])
        dst = self.project(np.c_[ext, np.full(4, z)]).astype(np.float32)
        Hm = cv2.getPerspectiveTransform(full, dst)
        a = cv2.warpPerspective(m, Hm, (self.w, self.h), flags=cv2.INTER_LINEAR)
        mask = cv2.warpPerspective(np.full(m.shape, 255, np.uint8), Hm, (self.w, self.h), flags=cv2.INTER_LINEAR)
        al = mask.astype(np.float32) / 255.0
        img[:] = (img * (1 - al) + a * al).astype(np.uint8)
        return img

    def frame(self, base_xy, yaw, layout=LAYOUT, rover=True, level=150):
        img = self.blank(level)
        for i, (cx, cy) in layout.items():
            self.paste(img, i, vt.marker_square(cx, cy, vt.FLOOR_MM / 1000), 0.0)
        if rover:
            c, s = math.cos(yaw), math.sin(yaw)
            fwd = np.array([c, s])
            left = np.array([-s, c])
            h = vt.ROVER_MM / 2000
            for i, off in ((vt.FRONT_ID, RM.front_x), (vt.REAR_ID, RM.rear_x)):
                ctr = np.asarray(base_xy) + off * fwd
                # the run-book's mounting, built here from first principles
                # (not through the reader's marker_square): the picture's UP
                # toward the Rover's front, TL up-left as seen from above
                corners = [ctr + h * fwd + h * left, ctr + h * fwd - h * left,
                           ctr - h * fwd - h * left, ctr - h * fwd + h * left]
                self.paste(img, i, corners, RM.height)
        return img


def degrade(img, rng, blur=1.5, motion=9, gain=1.0, noise=3.0):
    out = img.astype(np.float32) * gain
    if blur:
        out = cv2.GaussianBlur(out, (0, 0), blur)
    if motion:
        k = np.zeros((motion, motion), np.float32); k[motion // 2, :] = 1.0 / motion
        out = cv2.filter2D(out, -1, k)
    out += rng.normal(0, noise, out.shape)
    return np.clip(out, 0, 255).astype(np.uint8)


def reading_error(cam, synth, poses):
    det = vt.aruco_detector()
    err_xy, err_yaw, miss = [], [], 0
    for (xy, yaw, img) in poses:
        pose = vt.pose_from_markers(cam, RM, vt.detect(img, det))
        if pose is None:
            miss += 1
            continue
        err_xy.append(np.hypot(pose[0] - xy[0], pose[1] - xy[1]))
        err_yaw.append(abs(math.degrees(float(vt.wrap(pose[2] - yaw)))))
    return np.array(err_xy), np.array(err_yaw), miss


def make_camera(synth, cam_h=CAM_H):
    img = synth.frame((0, 0), 0.0, rover=False)
    return vt.Camera.from_floor_markers(vt.detect(img), LAYOUT, cam_h, (synth.w, synth.h))


@needs_cv2
def test_V1_positions_within_half_a_cm_and_heading_half_a_degree_under_tilt_and_height():
    """V1 on a clean clip: markers 0.12 m up, camera 1.9 m, 1 degree of tilt,
    poses over the frame."""
    synth = Synth(tilt_deg=1.0, tilt_dir=30.0, cam_xy=(0.05, -0.03))
    cam = make_camera(synth)
    rng = np.random.default_rng(3)
    poses = []
    for _ in range(40):
        xy = (rng.uniform(-0.8, 0.8), rng.uniform(-0.3, 0.3))
        yaw = rng.uniform(-math.pi, math.pi)
        poses.append((xy, yaw, synth.frame(xy, yaw)))
    exy, eyaw, miss = reading_error(cam, synth, poses)
    assert miss == 0
    assert exy.max() <= 0.005, exy.max()
    assert eyaw.max() <= 0.5, eyaw.max()


@needs_cv2
def test_V7_scale_at_marker_height_is_what_makes_a_metre_a_metre():
    synth = Synth(tilt_deg=0.8, tilt_dir=200.0, cam_xy=(0.0, 0.0))
    cam = make_camera(synth)
    a, b = (-0.5, 0.2), (0.5, 0.2)                    # the 1.000 m tape marks
    det = vt.aruco_detector()

    def read(xy, cam_):
        d = vt.detect(synth.frame(xy, 0.0), det)
        return vt.pose_from_markers(cam_, RM, d)[:2]
    pa, pb = read(a, cam), read(b, cam)
    corrected = math.hypot(pb[0] - pa[0], pb[1] - pa[1])
    assert abs(corrected - 1.0) <= 0.005, corrected
    # without the correction (the floor plane's reading of the markers)
    raw = vt.Camera(cam.H, 1e9, cam.nadir, cam.image_size)   # cam_h huge: to_height is the identity
    ra, rb = read(a, raw), read(b, raw)
    uncorrected = math.hypot(rb[0] - ra[0], rb[1] - ra[1])
    assert uncorrected >= 1.06, uncorrected
    # the camera height wrong by 2 cm
    wrong = vt.Camera(cam.H, CAM_H + 0.02, cam.nadir, cam.image_size)
    wa, wb = read(a, wrong), read(b, wrong)
    assert abs(math.hypot(wb[0] - wa[0], wb[1] - wa[1]) - 1.0) <= 0.010


@needs_cv2
def test_V5_blur_and_light_still_read_to_the_bars():
    synth = Synth(tilt_deg=1.0, tilt_dir=75.0)
    cam = make_camera(synth)
    rng = np.random.default_rng(5)
    poses, n = [], 90
    for k in range(n):
        gain = 0.5 + 0.8 * k / (n - 1)                  # a lighting ramp 0.5 -> 1.3
        xy = (-0.7 + 1.4 * k / (n - 1), 0.1 * math.sin(k / 10))
        yaw = 0.3 * math.sin(k / 15)
        poses.append((xy, yaw, degrade(synth.frame(xy, yaw), rng, gain=gain)))
    exy, eyaw, miss = reading_error(cam, synth, poses)
    assert 1 - miss / n >= 0.90, miss
    assert np.median(exy) <= 0.005 and np.percentile(exy, 95) <= 0.010, (np.median(exy), np.percentile(exy, 95))
    assert np.percentile(eyaw, 95) <= 1.0, np.percentile(eyaw, 95)


@needs_cv2
def test_end_to_end_a_rendered_stop_run_through_track_rover_sync_and_numbers():
    """The whole chain on a rendered 60 fps clip: markers -> track -> sync to
    synthetic frame-log rows -> the stop distance, 1.0 cm."""
    synth = Synth(w=1280, h=720, tilt_deg=0.7, tilt_dir=120.0)
    cam = make_camera(synth)
    rng = np.random.default_rng(11)
    t, s, t_stop, true_stop = stop_run_truth(v=0.5, decel=0.8, cruise=0.5, rest=0.35)
    xy = np.c_[-0.4 + s, np.zeros_like(s)]
    frames = [degrade(synth.frame(p, 0.0), rng, blur=1.0, motion=5, noise=2.0) for p in xy]
    tr = vt.track_rover(iter(frames), FPS, cam, RM)
    assert tr.found.mean() >= 0.95
    dt = 4242.0 + 0.087
    rows = wheel_rows(t, s, dt, rng, t_stop + dt)
    wt, ws = vt.wheel_track(rows)
    ts, ss = vt._path_s(tr)
    coarse, fine, _ = vt.sync_offset(ts, ss, wt, ws)
    assert abs(fine - dt) <= 0.017, (fine - dt, coarse - dt)
    st, hw = vt.stop_time(rows)
    n = vt.run_numbers(tr, fine, stop_mono=st, stop_halfwidth_s=hw)
    assert abs(n.stop_distance_m - true_stop) <= 0.010, (n.stop_distance_m, true_stop)


@needs_cv2
def test_a_marker_mounted_per_the_runbook_reads_the_true_heading_not_ninety_off():
    """Review: the mounting convention is pinned by an independent render
    (UP toward the front); a heading of 0, 90 and -135 degrees reads back."""
    synth = Synth()
    cam = make_camera(synth)
    for deg in (0.0, 90.0, -135.0):
        yaw = math.radians(deg)
        pose = vt.pose_from_markers(cam, RM, vt.detect(synth.frame((0.1, 0.0), yaw)))
        assert abs(math.degrees(float(vt.wrap(pose[2] - yaw)))) < 0.5
        # one marker alone (the rear one hidden) gives the same heading
        d = vt.detect(synth.frame((0.1, 0.0), yaw))
        d.pop(vt.REAR_ID)
        one = vt.pose_from_markers(cam, RM, d)
        assert abs(math.degrees(float(vt.wrap(one[2] - yaw)))) < 1.5


@needs_cv2
def test_markers_pdf_is_well_formed_and_prints_the_right_sizes(tmp_path):
    p = vt.make_markers_pdf(str(tmp_path / "m.pdf"))
    raw = open(p, "rb").read()
    assert raw.startswith(b"%PDF-1.4") and raw.rstrip().endswith(b"%%EOF")
    assert raw.count(b"/Type /Page ") == 5
    # 15 cm and 6 cm squares in points
    assert f"{15 * 72 / 2.54:.3f}".encode() in raw and f"{6 * 72 / 2.54:.3f}".encode() in raw
    # each marker's module image is itself readable
    for i in (0, 3, 10, 11):
        img = cv2.resize(vt.marker_image(i, 240, border=1), None, fx=2, fy=2)
        assert i in vt.detect(img)


def test_a_sparse_track_is_not_read_as_rest():
    """Review 2026-12-19: a sample with no neighbor inside the +-0.15 s window
    (a track under ~7 fps, or detections after a tracking loss) took slope 0,
    so a moving robot read as at rest. It falls back to the secant through
    its nearest neighbors."""
    t = np.arange(0.0, 4.0, 0.4)
    y = 0.5 * t
    w = vt._slope(t, y, 0.15)
    assert np.allclose(w, 0.5), w
