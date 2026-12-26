# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.222 K8: the OAK-D driver's geometry on synthetic depth frames whose truth
is known (a ray cast of a floor, boxes and a drop through the same pinhole
model), its freshness rule, and its wiring into HardwareRobot and the
factory. No depthai: the device is a fake source."""

import math
import time

import numpy as np
import pytest

from robot.interface import ZONE_NO_TARGET, ZONE_RANGE, ZONE_UNUSABLE
from robot.oakd_depth import (COLS, DepthCamera, DepthGeometry, Intrinsics, Mount, Tuning,
                              unusable_blocks)

INTR = Intrinsics(width=640, height=480, fx=432.0, fy=432.0, cx=319.5, cy=239.5)
MOUNT = Mount(height_cm=14.0, pitch_deg=0.0, x_cm=9.5, lateral_cm=0.0)
MIN_Z_CM = 18.0


def render(boxes=(), drop_at_cm=None, drop_depth_cm=20.0, mount=MOUNT, intr=INTR,
           max_z_cm=1000.0):
    """Depth (mm) of a scene in the LENS's frame: x ahead of the lens,
    y to the right, z up from the floor. `boxes`: (x0, x1, y0, y1, height).
    `drop_at_cm`: the floor ends at that x and a lower floor lies
    `drop_depth_cm` below (a stair). Inside MinZ or beyond `max_z_cm` the
    stereo returns nothing (0)."""
    u, v = np.meshgrid(np.arange(intr.width, dtype=np.float64),
                       np.arange(intr.height, dtype=np.float64))
    xn = (u - intr.cx) / intr.fx
    yn = (v - intr.cy) / intr.fy
    th = math.radians(mount.pitch_deg)
    fwd = math.cos(th) - yn * math.sin(th)          # per unit depth
    up = -math.sin(th) - yn * math.cos(th)
    right = xn
    h0, y0 = mount.height_cm, mount.lateral_cm
    best = np.full(xn.shape, np.inf)

    def take(t, ok):
        np.minimum(best, np.where(ok & (t > 0), t, np.inf), out=best)

    with np.errstate(divide="ignore", invalid="ignore"):
        t = -h0 / up                                      # the floor, z = 0
        ok = up < 0
        if drop_at_cm is not None:
            ok &= t * fwd < drop_at_cm
            t2 = -(h0 + drop_depth_cm) / up                # the lower floor
            take(t2, (up < 0) & (t2 * fwd >= drop_at_cm))
            tw = drop_at_cm / fwd                          # the stair's riser
            zw = h0 + tw * up
            take(tw, (fwd > 0) & (zw < 0) & (zw >= -drop_depth_cm))
        take(t, ok)
        for x0, x1, ya, yb, hb in boxes:
            for tx, face_ok in ((x0 / fwd, None), ):
                yy = y0 + tx * right
                zz = h0 + tx * up
                take(tx, (fwd > 0) & (yy >= ya) & (yy <= yb) & (zz >= 0) & (zz <= hb))
            tz = (hb - h0) / up                            # the top
            xx, yy = tz * fwd, y0 + tz * right
            take(tz, (xx >= x0) & (xx <= x1) & (yy >= ya) & (yy <= yb))
            for ys in (ya, yb):                            # the sides
                ts = (ys - y0) / right
                xx, zz = ts * fwd, h0 + ts * up
                take(ts, (xx >= x0) & (xx <= x1) & (zz >= 0) & (zz <= hb))
    z = np.where(np.isfinite(best) & (best >= MIN_Z_CM) & (best <= max_z_cm), best, 0.0)
    return np.round(z * 10.0).astype(np.uint16)


GEOM = DepthGeometry(INTR, MOUNT)


def centre_zones(block, half=4):
    mid = len(block["zones"]) // 2
    return block["zones"][mid - half:mid + half]


def test_bare_floor_reads_no_target_in_both_blocks():
    b = GEOM.blocks(render())
    assert all(z["status"] == ZONE_NO_TARGET for z in b["floor"]["zones"])
    assert all(z["status"] == ZONE_NO_TARGET for z in b["drop"]["zones"])


@pytest.mark.parametrize("d", [30.0, 50.0, 80.0, 110.0, 140.0])
def test_a_5cm_box_reads_its_range_and_bearing(d):
    """K8: within +/-3 cm of the box's face, at its bearing."""
    b = GEOM.blocks(render(boxes=[(d, d + 10.0, -5.0, 5.0, 5.0)]))
    ranged = [z for z in b["floor"]["zones"] if z["status"] == ZONE_RANGE]
    assert ranged, "the box was not seen"
    nearest = min(ranged, key=lambda z: z["distance_cm"])
    assert abs(nearest["distance_cm"] - d) <= 3.0
    assert abs(nearest["bearing_deg"]) <= math.degrees(math.atan(5.0 / d)) + 0.5
    # Nothing ranged outside the box's bearings.
    for i, z in enumerate(b["floor"]["zones"]):
        centre = -36.5 + 73.0 * (i + 0.5) / COLS
        if abs(centre) > math.degrees(math.atan(6.0 / d)) + 1.0:
            assert z["status"] != ZONE_RANGE, (i, z)


def test_a_sock_3cm_reads_at_one_metre():
    b = GEOM.blocks(render(boxes=[(100.0, 112.0, -6.0, 6.0, 3.0)]))
    nearest = min((z for z in centre_zones(b["floor"]) if z["status"] == ZONE_RANGE),
                  key=lambda z: z["distance_cm"])
    assert abs(nearest["distance_cm"] - 100.0) <= 3.0


def test_a_flat_cable_is_not_seen():
    """1 cm is inside the floor tolerance: 3.74 B3 expects depth to miss it."""
    b = GEOM.blocks(render(boxes=[(60.0, 61.5, -30.0, 30.0, 1.0)]))
    assert all(z["status"] != ZONE_RANGE for z in b["floor"]["zones"])


def test_no_return_is_unusable_never_clear():
    """K5/M3: a dropout (every pixel 0) reads unusable in both blocks."""
    b = GEOM.blocks(np.zeros((480, 640), dtype=np.uint16))
    assert all(z["status"] == ZONE_UNUSABLE for z in b["floor"]["zones"])
    assert all(z["status"] == ZONE_UNUSABLE for z in b["drop"]["zones"])


def test_a_thing_inside_minz_is_unusable_not_clear():
    """A box 12 cm from the lens: the stereo returns nothing on it, so the
    columns it fills read unusable, never no-target."""
    b = GEOM.blocks(render(boxes=[(12.0, 30.0, -8.0, 8.0, 20.0)]))
    for z in centre_zones(b["floor"], half=2):
        assert z["status"] == ZONE_UNUSABLE


def test_a_half_dropped_column_is_unusable():
    depth = render()
    depth[:, 300:340] = 0
    b = GEOM.blocks(depth)
    assert all(z["status"] == ZONE_UNUSABLE for z in centre_zones(b["floor"], half=2))


@pytest.mark.parametrize("edge", [40.0, 60.0])
def test_a_stair_edge_reads_edge_within_5cm(edge):
    b = GEOM.blocks(render(drop_at_cm=edge))
    for z in centre_zones(b["drop"]):
        assert z["status"] == ZONE_RANGE and z["kind"] == "edge", z
        assert abs(z["distance_cm"] - edge) <= 5.0, z
    # The band does not call a hole a thing.
    assert all(z["status"] != ZONE_RANGE for z in centre_zones(b["floor"]))


def test_a_wall_ends_the_floor_as_a_thing():
    b = GEOM.blocks(render(boxes=[(50.0, 90.0, -200.0, 200.0, 40.0)]))
    for z in centre_zones(b["drop"]):
        assert z["status"] == ZONE_RANGE and z["kind"] == "thing"
        assert abs(z["distance_cm"] - 50.0) <= 5.0


def test_near_cm_is_where_the_floor_is_first_seen_in_the_worst_column():
    """A level lens 14 cm up whose half field down is atan(239.5/432) first
    sees floor 25.25 cm ahead; a column at the field's edge (inner edge
    ~35.7 deg) only at 25.25 / cos 35.7 deg, and memory marks from near_cm
    along every column (review)."""
    f = 14.0 * 432.0 / 239.5
    assert GEOM.near_cm == pytest.approx(f / math.cos(math.radians(36.5 - 73.0 / 96)), abs=0.6)
    assert GEOM.blocks(render())["drop"]["near_cm"] == pytest.approx(GEOM.near_cm, abs=0.1)


def test_a_lone_unseen_last_row_is_not_an_edge():
    """Review: the grazing far end often returns nothing; one row there
    must not paint a sticky edge into the drop memory."""
    depth = render()
    walk = GEOM._order[COLS // 2]
    row = GEOM._rows[walk[walk < GEOM._nrows][-1]]          # the centre's farthest row
    depth[row:row + GEOM._s, :] = 0
    b = GEOM.blocks(depth)
    assert all(z["status"] == ZONE_NO_TARGET for z in centre_zones(b["drop"]))


def test_a_steep_mount_claims_no_floor_past_its_top_ray():
    """Review: pitched 40 deg down, the top ray meets the floor well short of
    100 cm; neither block may claim floor or clear past it."""
    m = Mount(height_cm=14.0, pitch_deg=40.0, x_cm=9.5)
    g = DepthGeometry(INTR, m)
    # The centre's top ray: 40 - atan(239.5/432) = 11.0 deg below level.
    top = 14.0 / math.tan(math.radians(40.0 - math.degrees(math.atan(239.5 / 432.0))))
    # The edge columns lose the top rows to the field, so see less far still:
    # the drop's reach is theirs; the band's the top-limited columns'
    # (amendment 4), which never passes the centre's top ray.
    assert g.near_cm < g.far_cm <= g.max_range_cm <= top + 0.5
    b = g.blocks(render(mount=m))
    assert b["drop"]["far_cm"] == pytest.approx(g.far_cm, abs=0.1)
    assert b["floor"]["max_range_cm"] == pytest.approx(g.max_range_cm, abs=0.1)


def _reference_walk(geom, label, px, n_thing, thing_rng, end_cm=4.0, end_floor=0.2):
    """Amendment 7's walk as a plain loop per column: rows outward; floor
    ends at a run of >= 2 non-floor rows covering >= `end_cm`, whose returned
    pixels read floor at most `end_floor`; the run judged on its pixels
    (mostly unreturned: unseen, floor to the row before; else below or
    thing); short runs are speckle; near / far from the floor rows before
    the end. `px`: floor, below, returned, all pixels per (column, row)."""
    from robot import oakd_depth as od

    out = []
    for k in range(geom.cols):
        rows = np.nonzero(geom._walk_total[k] > 0)[0][::-1]
        if rows.size == 0:
            out.append(("unusable", None, None, geom.col_near[k], geom.col_far[k]))
            continue
        lab, rng = label[k, rows], geom._order_range[k, :rows.size]
        fl, be, va, al = (p[k, rows] for p in px)
        end = None
        i = 0
        while i < len(rows) and end is None:
            if lab[i] == od._FLOOR:
                i += 1
                continue
            j = i
            while j < len(rows) and lab[j] != od._FLOOR:
                j += 1
            f, v = fl[i:j].sum(), va[i:j].sum()
            if j - i >= 2 and rng[j - 1] - rng[i] >= end_cm - 1e-6:
                kind = (od._NONE if v * 2 < al[i:j].sum() or f > end_floor * v else
                        od._BELOW if be[i:j].sum() * 2 >= v - f else od._THING)
                end = (i, kind, round(float(rng[j - 1]), 1))
            i = j
        stop = end[0] if end else len(rows)
        floors = [m for m in range(stop) if lab[m] == od._FLOOR]
        near, far = ((round(float(rng[floors[0]]), 1), round(float(rng[floors[-1]]), 1))
                     if floors else (geom.col_near[k], geom.col_far[k]))
        if end and end[1] != od._NONE:
            r = rows[end[0]]
            thing = end[1] == od._THING
            d = (thing_rng[k, r] / n_thing[k, r] if thing and n_thing[k, r] > 0
                 else rng[end[0]])
            out.append(("range", "thing" if thing else "edge", round(float(d), 1), near, far))
        elif floors:
            out.append(("no_target", None, None, near, far, end[2] if end else None))
        else:
            out.append(("unusable", None, None, near, far))
    return out


def test_the_padded_walk_matches_a_plain_loop():
    """Review: the gather must give the per-column loop's answers on mixed
    columns -- floor, things, edges, unseen rows, every column length, every
    pixel mix (amendment 7's ends)."""
    rng = np.random.default_rng(3222)
    from robot import oakd_depth as od

    for geom in (GEOM, DepthGeometry(INTR, Mount(height_cm=14.0, pitch_deg=25.0)),
                 DepthGeometry(BOARD_INTR, FITTED, Tuning(stride=1))):
        shape = geom._walk_total.shape
        for _ in range(20):
            label = rng.choice([od._FLOOR] * 4 + [od._THING, od._BELOW, od._NONE],
                               size=shape).astype(np.int8)
            total = rng.integers(1, 6, size=shape)
            valid = rng.integers(0, total + 1)
            floor = rng.integers(0, valid + 1)
            below = rng.integers(0, valid - floor + 1)
            px = np.stack([floor, below, valid, total])
            n_thing = rng.integers(0, 3, size=shape).astype(float)
            thing_rng = n_thing * rng.uniform(20, 70, size=shape)
            got = geom._walk_labels(geom._outward(label, od._FLOOR), geom._outward(n_thing, 0.0),
                                    geom._outward(thing_rng, 0.0),
                                    np.stack([geom._outward(p, 0) for p in px]))["zones"]
            want = _reference_walk(geom, label, px, n_thing, thing_rng)
            assert [(z["status"], z.get("kind"), z["distance_cm"], z["near_cm"], z["far_cm"])
                    + ((z.get("unseen_to_cm"),) if z["status"] == "no_target" else ())
                    for z in got] == want


def test_a_walk_of_one_row_is_answered_not_raised():
    """Review: a mount whose walk has one row per column left nothing to
    pair; every frame raised and the camera reopened for ever."""
    m = Mount(height_cm=14.0, pitch_deg=-40.0)
    g = DepthGeometry(INTR, m)
    b = g.blocks(render(mount=m))
    assert len(b["drop"]["zones"]) == COLS


def test_the_tolerance_grows_with_range_at_the_edges():
    """Review: a 1 cm platform 45-60 cm ahead at ~31 deg off the axis lies
    54-72 cm away. Under 2 cm per metre of RANGE it is inside the floor
    tolerance (1.08-1.44 cm); per metre of forward distance (0.9-1.2 cm) the
    near half would read as a thing."""
    from robot.oakd_depth import Tuning

    g = DepthGeometry(INTR, MOUNT, Tuning(floor_tol_cm=0.0, tol_per_m_cm=2.0, min_points=1))
    b = g.blocks(render(boxes=[(45.0, 60.0, 25.0, 45.0, 1.0)]))
    assert all(z["status"] != ZONE_RANGE for z in b["floor"]["zones"])


def test_pitched_mount_still_reads_true_ranges():
    m = Mount(height_cm=14.0, pitch_deg=10.0, x_cm=9.5)
    g = DepthGeometry(INTR, m)
    b = g.blocks(render(boxes=[(60.0, 70.0, -5.0, 5.0, 5.0)], mount=m))
    nearest = min((z for z in b["floor"]["zones"] if z["status"] == ZONE_RANGE),
                  key=lambda z: z["distance_cm"])
    assert abs(nearest["distance_cm"] - 60.0) <= 3.0
    assert all(z["status"] == ZONE_NO_TARGET
               for z in g.blocks(render(mount=m))["drop"]["zones"])


def test_blocks_have_the_simulators_shape():
    from sim import mock_robot

    b = GEOM.blocks(render())
    assert b["floor"]["cols"] == mock_robot.FLOOR_BAND_COLS
    assert b["floor"]["fov_deg"] == mock_robot.FLOOR_BAND_FOV_DEG
    assert b["floor"]["min_range_cm"] == mock_robot.FLOOR_BAND_MIN_CM
    assert b["floor"]["max_range_cm"] == mock_robot.FLOOR_BAND_MAX_CM
    assert b["floor"]["pan_deg"] == 0.0 and b["drop"]["pan_deg"] == 0.0
    assert b["floor"]["origin_x_cm"] == MOUNT.x_cm
    # Amendment 7: the car's drop columns are walked to 70, not the sim's 100.
    from robot.oakd_depth import DROP_WALK_CM
    assert b["drop"]["far_cm"] == DROP_WALK_CM <= mock_robot.DROP_FAR_CM
    assert set(unusable_blocks(MOUNT)) == {"floor", "drop"}


def test_the_safety_layer_stops_on_the_band():
    """End to end through floor_clearance(): a 5 cm box 60 cm ahead of the
    lens leaves 60 + 9.5 - 12.65 cm of room before the bumper."""
    from robot.safety import SafetyController

    grid = {"rows": 1, "cols": 1, "zones": [{"status": ZONE_UNUSABLE, "distance_cm": None}],
            **GEOM.blocks(render(boxes=[(60.0, 70.0, -5.0, 5.0, 5.0)]))}
    room, why = SafetyController(robot=object()).floor_clearance(grid)
    assert why == "floor_band"
    assert room == pytest.approx(60.0 + 9.5 - 25.3 / 2.0, abs=3.0)


# -- the device side ----------------------------------------------------------

class FakeSource:
    def __init__(self, frames, intr=INTR, fail_read_after=None):
        self.frames, self.intr = list(frames), intr
        self.reads = 0
        self.closed = False
        self.fail_read_after = fail_read_after

    def intrinsics(self):
        return self.intr

    def read(self):
        self.reads += 1
        if self.fail_read_after is not None and self.reads > self.fail_read_after:
            raise RuntimeError("unplugged")
        if not self.frames:
            return None
        return self.frames.pop(0), time.monotonic()

    def close(self):
        self.closed = True


def _wait(pred, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.01)
    return False


def test_fresh_frames_are_published_and_aged():
    cam = DepthCamera(lambda: FakeSource([render()]), mount=MOUNT, stale_s=0.5)
    try:
        assert _wait(lambda: cam.status()["frames"] == 1)
        b = cam.blocks()
        assert b["floor"]["zones"][COLS // 2]["status"] == ZONE_NO_TARGET
        assert 0.0 <= cam.sensor_age_s() < 0.5
    finally:
        cam.close()


def test_a_stale_camera_publishes_unusable_blocks_and_no_age():
    """K5: never omitted (the drop guard stays on), never clear, and its age
    does not shrink the other sensors' clearances."""
    cam = DepthCamera(lambda: FakeSource([render()]), mount=MOUNT, stale_s=0.2)
    try:
        assert _wait(lambda: cam.status()["frames"] == 1)
        assert _wait(lambda: cam.sensor_age_s() is None, timeout=1.0)
        b = cam.blocks()
        assert set(b) == {"floor", "drop"}
        assert all(z["status"] == ZONE_UNUSABLE for blk in b.values() for z in blk["zones"])
        assert b["drop"]["near_cm"] == pytest.approx(GEOM.near_cm, abs=0.1)
    finally:
        cam.close()


def test_never_opened_is_unusable():
    def broken():
        raise RuntimeError("no device")

    cam = DepthCamera(broken, mount=MOUNT, reopen_s=0.05)
    try:
        assert _wait(lambda: cam.status()["failures"] >= 2)
        b = cam.blocks()
        assert all(z["status"] == ZONE_UNUSABLE for blk in b.values() for z in blk["zones"])
        assert cam.status()["last_error"].startswith("open:")
    finally:
        cam.close()


def test_an_unplugged_camera_reconnects():
    sources = []

    def opener():
        src = FakeSource([render()] * 3, fail_read_after=2 if not sources else None)
        sources.append(src)
        return src

    cam = DepthCamera(opener, mount=MOUNT, reopen_s=0.05)
    try:
        assert _wait(lambda: cam.status()["opens"] >= 2)
        assert sources[0].closed
        assert _wait(lambda: cam.status()["frames"] >= 3)
    finally:
        cam.close()


def test_a_bad_frame_is_skipped_not_fatal():
    cam = DepthCamera(lambda: FakeSource([np.zeros((10, 10), np.uint16), render()]),
                      mount=MOUNT)
    try:
        assert _wait(lambda: cam.status()["frames"] == 1)
        assert cam.status()["failures"] == 1
    finally:
        cam.close()


def test_a_device_clock_ahead_does_not_make_a_frame_younger():
    class Ahead(FakeSource):
        def read(self):
            got = super().read()
            return None if got is None else (got[0], got[1] + 5.0)

    cam = DepthCamera(lambda: Ahead([render()]), mount=MOUNT)
    try:
        assert _wait(lambda: cam.status()["frames"] == 1)
        assert cam.sensor_age_s() >= 0.0
    finally:
        cam.close()


def test_a_bad_mount_is_refused_where_it_is_built():
    for bad in ({"height_cm": 0.0}, {"pitch_deg": float("nan")}, {"x_cm": float("inf")},
                {"pitch_deg": 85.0}):
        with pytest.raises(ValueError):
            Mount(**bad)


def test_a_stalled_stream_is_reopened():
    """Review: a device that stays open and sends nothing recovers."""
    cam = DepthCamera(lambda: FakeSource([]), mount=MOUNT, reopen_s=0.05, stall_s=0.1)
    try:
        assert _wait(lambda: cam.status()["opens"] >= 2)
        assert "no frame" in cam.status()["last_error"]
    finally:
        cam.close()


def test_frames_it_cannot_use_in_a_row_reopen_the_source():
    bad = np.zeros((10, 10), np.uint16)
    cam = DepthCamera(lambda: FakeSource([bad] * 20), mount=MOUNT, reopen_s=0.05)
    try:
        assert _wait(lambda: cam.status()["opens"] >= 2)
    finally:
        cam.close()


def test_freshness_is_arrival_and_age_is_capped():
    """Review: a device clock 10 s behind ours neither reads stale for good
    nor ages an on-time frame by seconds."""
    class Behind(FakeSource):
        def read(self):
            got = super().read()
            return None if got is None else (got[0], got[1] - 10.0)

    cam = DepthCamera(lambda: Behind([render()]), mount=MOUNT, stale_s=0.5)
    try:
        assert _wait(lambda: cam.status()["frames"] == 1)
        age = cam.sensor_age_s()
        assert age is not None and age <= 1.0
        assert cam.blocks()["floor"]["zones"][COLS // 2]["status"] == ZONE_NO_TARGET
    finally:
        cam.close()


# -- the wiring ---------------------------------------------------------------

class StubDepth:
    def __init__(self, age=0.07):
        self.age, self.closed = age, False

    def blocks(self):
        return unusable_blocks(MOUNT)

    def sensor_age_s(self):
        return self.age

    def status(self):
        return {"frames": 0}

    def close(self):
        self.closed = True


def _car(**kw):
    from robot.hardware_robot import HardwareRobot
    from sim.fake_esp32 import FakeEsp32
    from sim.maps.scaled_house import build_scaled_world
    from sim.mock_robot import MockRobot

    board = FakeEsp32(MockRobot(build_scaled_world(), render=False))
    return HardwareRobot(board.path, **kw), board


def test_hardware_robot_adds_the_blocks_and_their_age():
    depth = StubDepth()
    robot, board = _car(depth=depth)
    try:
        grid = robot.get_depth_grid()
        assert set(grid) >= {"zones", "floor", "drop"}
        assert robot.sensor_age_s() == pytest.approx(0.07)
        assert robot.depth_status() == {"frames": 0}
    finally:
        robot.close()
        board.close()
    assert depth.closed


def test_hardware_robot_without_depth_is_unchanged():
    from robot.interface import unusable_grid

    robot, board = _car()
    try:
        assert robot.get_depth_grid() == unusable_grid()
        assert robot.depth_status() is None
    finally:
        robot.close()
        board.close()


def test_factory_has_no_depth_unless_asked(monkeypatch):
    from robot import factory

    monkeypatch.delenv("ROBOT_DEPTH", raising=False)
    assert factory._depth({"hardware": {}}) is None
    monkeypatch.setenv("ROBOT_DEPTH", "kinect")
    with pytest.raises(ValueError):
        factory._depth({"hardware": {}})


def test_factory_reads_the_mount(monkeypatch):
    from robot import factory, oakd_depth

    made = {}

    class Cam:
        def __init__(self, source, mount, drop=True):
            made["mount"] = mount

    monkeypatch.setattr(oakd_depth, "DepthCamera", Cam)
    monkeypatch.setenv("ROBOT_DEPTH", "oakd")
    monkeypatch.setenv("DEPTH_X_CM", "11")
    monkeypatch.delenv("DEPTH_HEIGHT_CM", raising=False)
    factory._depth({"hardware": {"depth_mount": {"height_cm": 14.0, "pitch_deg": 0.0}}})
    assert made["mount"] == Mount(height_cm=14.0, pitch_deg=0.0, x_cm=11.0, lateral_cm=0.0)


def test_a_bad_depth_setting_closes_the_lidar_and_camera(monkeypatch):
    """Review: _depth() raising must not leave the other readers holding
    their devices."""
    from robot import factory

    closed = []

    class Dev:
        def __init__(self, name):
            self.name = name

        def close(self):
            closed.append(self.name)

    monkeypatch.setattr(factory, "_lidar", lambda c, body: Dev("lidar"))   # Y7: (config, body)
    monkeypatch.setattr(factory, "_camera", lambda c: Dev("camera"))
    monkeypatch.setenv("ROBOT_SERIAL", "/dev/null-board")
    monkeypatch.setenv("ROBOT_DEPTH", "kinect")
    monkeypatch.delenv("SIM_MOTOR_BOARD", raising=False)
    monkeypatch.delenv("ROBOT_COMMAND_URL", raising=False)
    monkeypatch.delenv("PICAR_UNIT", raising=False)
    with pytest.raises(ValueError, match="kinect"):
        # Y7: a real board names its unit (its calibration file), else it
        # refuses before any device opens.
        factory._backend({"mode": "hardware", "hardware": {"unit": "rover-1"}})
    assert sorted(closed) == ["camera", "lidar"]


def test_an_empty_yaml_mount_key_is_unset(monkeypatch):
    from robot import factory, oakd_depth

    made = {}
    monkeypatch.setattr(oakd_depth, "DepthCamera", lambda source, mount, drop=True: made.setdefault("m", mount))
    monkeypatch.setenv("ROBOT_DEPTH", "oakd")
    for env in ("DEPTH_HEIGHT_CM", "DEPTH_PITCH_DEG", "DEPTH_X_CM", "DEPTH_LATERAL_CM"):
        monkeypatch.delenv(env, raising=False)
    factory._depth({"hardware": {"depth_mount": {"height_cm": None}}})
    assert made["m"] == Mount()


def test_the_default_mount_is_the_measured_one():
    """The user's tape, 2026-11-26: config/robot.yaml is 3.140.B's, so the
    measured mount is the default, and `hardware.depth_mount` only overrides."""
    assert Mount() == Mount(height_cm=14.0, pitch_deg=0.0, x_cm=9.5, lateral_cm=0.0)


# -- amendment 2 (2026-11-29): cheaper per frame, decimated, 15 fps ------------

BOARD_INTR = Intrinsics(width=640, height=480, fx=459.6, fy=459.3, cx=348.5, cy=230.2)


def _scenes(intr, mount, n, seed):
    """Random rooms: boxes, a stair now and then, speckle and dead columns."""
    rng = np.random.default_rng(seed)
    for sc in range(n):
        boxes = []
        for _ in range(int(rng.integers(0, 4))):
            x, y = rng.uniform(25, 140), rng.uniform(-40, 20)
            boxes.append((x, x + rng.uniform(3, 30), y, y + rng.uniform(5, 30), rng.uniform(1, 30)))
        drop = rng.uniform(40, 120) if sc % 3 == 0 else None
        f = render(boxes=boxes, drop_at_cm=drop, intr=intr, mount=mount,
                   max_z_cm=float(rng.choice([300.0, 1000.0]))).copy()
        f[rng.random(f.shape) < rng.choice([0.0, 0.05, 0.3])] = 0
        if sc % 4 == 1:
            f[:, :int(rng.integers(0, 300))] = 0
        yield f


@pytest.mark.parametrize("mount", [
    Mount(), Mount(pitch_deg=15.0), Mount(lateral_cm=3.0),
    Mount(height_cm=20.0, pitch_deg=-5.0, lateral_cm=-2.0)])
def test_the_geometry_gives_the_frozen_references_blocks(mount):
    """Amendment 2: the integer-bound geometry answers as the one K6/K7 were
    measured with, zone for zone, on these scenes (tests/oakd_geometry_reference.py).
    Not bit-exact in general (review): the reference compares in float32, so
    a pixel within float32 rounding of a threshold, or a bearing on a column
    edge to the last ulp, can fall the other way; and off an offset lens the
    tolerance's range is the lens's (within 0.01 x lateral_cm cm)."""
    from tests.oakd_geometry_reference import ReferenceGeometry

    new, ref = DepthGeometry(BOARD_INTR, mount), ReferenceGeometry(BOARD_INTR, mount)
    for f in _scenes(BOARD_INTR, mount, 8, seed=int(mount.height_cm * 10 + mount.pitch_deg)):
        # Amendment 7 changed the drop walk's reach and ends: the band is
        # held whole, the drop to the reference's labels on its walk rows.
        # 3.431 added `floor_from_cm` (the geometry's `near_cm`), which the
        # frozen reference predates; every other key is held whole.
        floor = dict(new.blocks(f)["floor"])
        assert floor.pop("floor_from_cm") == round(new.near_cm, 1)
        assert floor == ref.blocks(f)["floor"]
        # A row the reference's far cuts holds more pixels in the new walk.
        both = (ref._walk_total > 0) & (new._walk_total > 0)
        on = both & (new._walk_total == ref._walk_total)
        assert on.sum() >= 0.9 * both.sum()
        assert (new.row_labels(f)[on] == ref.row_labels(f)[on]).all()


def test_the_class_bounds_are_the_float_rules_at_every_millimetre():
    """Each pixel's integer bounds hold exactly where the float rule does,
    for every depth the device can report, on a sample of rays."""
    g = DepthGeometry(BOARD_INTR, Mount(pitch_deg=10.0, lateral_cm=0.0))
    tn, H = g.tuning, g.mount.height_cm
    d = np.arange(1, 65536, dtype=np.float64)
    z = d / 10.0
    flat_up, flat_rpz, flat_fwd = g._up.ravel(), g._rng_per_z.ravel(), g._fwd.ravel()
    (flo, fhi), (tlo, thi), (blo, bhi) = g._wb
    pick = np.random.default_rng(3).choice(g._walk_idx.size, 40, replace=False)
    for j in pick:
        i = g._walk_idx[j]
        u, r, fw = float(flat_up[i]), float(flat_rpz[i]), float(flat_fwd[i])
        h = H + z * u
        tol = tn.floor_tol_cm + tn.tol_per_m_cm * 0.01 * z * r
        want = {"floor": np.abs(h) <= tol,
                "thing": (h > tol) & (h <= tn.max_height_cm) & (fw > 0),
                "below": h < -tn.drop_cm}
        for name, lo, hi in (("floor", flo, fhi), ("thing", tlo, thi), ("below", blo, bhi)):
            got = (d >= lo[j]) & (d <= hi[j])
            assert (got == want[name]).all(), (name, i)
    # And the band's thing bounds over the whole frame, on a few pixels.
    for i in np.random.default_rng(4).choice(g._thing_lo.size, 40, replace=False):
        u, r, fw = float(flat_up[i]), float(flat_rpz[i]), float(flat_fwd[i])
        h = H + z * u
        tol = tn.floor_tol_cm + tn.tol_per_m_cm * 0.01 * z * r
        want = (h > tol) & (h <= tn.max_height_cm) & (fw > 0)
        assert (((d >= g._thing_lo[i]) & (d <= g._thing_hi[i])) == want).all(), i


def _best_ms(fn, frame, reps=7, n=15):
    best = math.inf
    for _ in range(reps):
        t0 = time.thread_time()
        for _ in range(n):
            fn(frame)
        best = min(best, (time.thread_time() - t0) / n)
    return best * 1000.0


def test_the_geometry_costs_at_most_150_percent_of_the_reference():
    """Amendment 2's bar was 60% of the reference (x86, 2026-11-29: ~0.48).
    Amendment 7 walks each drop column to 70 cm, not the worst column's
    ~32-40 (about 5x the rows): x86 ~1.05 of the reference here; on the
    board 3.04 ms a frame against amendment 2's 12.3 ms budget (A7.3)."""
    from tests.oakd_geometry_reference import ReferenceGeometry

    f = render(boxes=[(60, 75, -10, 10, 5), (100, 110, 20, 40, 3)], intr=BOARD_INTR,
               max_z_cm=400.0).copy()
    f[np.random.default_rng(0).random(f.shape) < 0.05] = 0
    new, ref = DepthGeometry(BOARD_INTR, MOUNT), ReferenceGeometry(BOARD_INTR, MOUNT)
    new.blocks(f), ref.blocks(f)
    ratio = min(_best_ms(new.blocks, f) / _best_ms(ref.blocks, f) for _ in range(3))
    assert ratio <= 1.50, ratio


def test_a_decimated_frame_reads_as_the_host_strided_one():
    """The device's pixel skipping (every 2nd pixel from (0, 0)) with the
    intrinsics halved and the host stride 1 gives the blocks the full
    frame gives at stride 2."""
    from robot.oakd_depth import decimated

    small = decimated(BOARD_INTR, 2)
    assert (small.width, small.height) == (320, 240)
    assert (small.fx, small.cx) == (BOARD_INTR.fx / 2, BOARD_INTR.cx / 2)
    full = DepthGeometry(BOARD_INTR, MOUNT)
    half = DepthGeometry(small, MOUNT, Tuning(stride=1))
    for f in _scenes(BOARD_INTR, MOUNT, 6, seed=11):
        assert half.blocks(np.ascontiguousarray(f[::2, ::2])) == full.blocks(f)


def test_a_decimating_source_is_strided_once():
    """DepthCamera takes a source's `decimation` off the host stride."""
    from robot.oakd_depth import decimated

    class Decimating(FakeSource):
        decimation = 2

    frame = render(intr=BOARD_INTR)
    src = Decimating([np.ascontiguousarray(frame[::2, ::2])], intr=decimated(BOARD_INTR, 2))
    cam = DepthCamera(lambda: src, mount=MOUNT, stale_s=0.5)
    try:
        assert _wait(lambda: cam.status()["frames"] == 1)
        assert cam.status()["failures"] == 0
        got = cam.blocks()
        # 3.431: the reader stamps the floor block with its frame and age.
        assert got["floor"].pop("frame") == 1 and got["floor"].pop("age_s") >= 0.0
        assert got == DepthGeometry(BOARD_INTR, MOUNT).blocks(frame)
    finally:
        cam.close()


def test_factory_passes_the_rate_and_decimation(monkeypatch):
    from robot import factory, oakd_depth

    made = {}
    monkeypatch.setattr(oakd_depth, "DepthCamera",
                        lambda source, mount, drop=True: made.setdefault("source", source))
    monkeypatch.setenv("ROBOT_DEPTH", "oakd")
    monkeypatch.delenv("ROBOT_DEPTH_FPS", raising=False)
    monkeypatch.delenv("ROBOT_DEPTH_DECIMATE", raising=False)
    monkeypatch.delenv("ROBOT_DEPTH_ALIGN", raising=False)
    factory._depth({"hardware": {}})
    assert made.pop("source").keywords == {"fps": 15.0, "decimation": 1, "align": "right"}
    monkeypatch.setenv("ROBOT_DEPTH_FPS", "12")
    monkeypatch.setenv("ROBOT_DEPTH_DECIMATE", "1")
    factory._depth({"hardware": {"depth_fps": 10}})
    assert made.pop("source").keywords == {"fps": 12.0, "decimation": 1, "align": "right"}
    monkeypatch.delenv("ROBOT_DEPTH_FPS")
    factory._depth({"hardware": {"depth_fps": 10}})
    assert made.pop("source").keywords["fps"] == 10.0
    for env, bad in (("ROBOT_DEPTH_FPS", "0"), ("ROBOT_DEPTH_FPS", "nan"),
                     ("ROBOT_DEPTH_DECIMATE", "4"), ("ROBOT_DEPTH_DECIMATE", "2")):
        monkeypatch.setenv(env, bad)
        with pytest.raises(ValueError):
            factory._depth({"hardware": {}})
        monkeypatch.delenv(env)


def test_a_frame_that_is_not_uint16_is_refused_not_cast():
    """Review: a cast would wrap -1 to 65535 mm, or truncate fractions."""
    f = render(intr=BOARD_INTR)
    g = DepthGeometry(BOARD_INTR, MOUNT)
    for bad in (f.astype(np.int32), f.astype(np.float32)):
        with pytest.raises(ValueError):
            g.blocks(bad)


def test_a_stride_the_decimation_does_not_divide_is_refused():
    from robot.oakd_depth import decimated

    class Decimating(FakeSource):
        decimation = 2

    cam = DepthCamera(lambda: Decimating([], intr=decimated(BOARD_INTR, 2)), mount=MOUNT,
                      tuning=Tuning(stride=3), reopen_s=0.05)
    try:
        assert _wait(lambda: cam.status()["failures"] > 0)
        assert "not a multiple" in cam.status()["last_error"]
        assert cam.status()["opens"] == 0
    finally:
        cam.close()


@pytest.mark.parametrize("key,value", [("depth_decimate", 2.5), ("depth_decimate", True),
                                       ("depth_decimate", 1.9), ("depth_fps", True),
                                       ("depth_fps", "fast")])
def test_factory_refuses_a_rate_it_would_have_to_guess(monkeypatch, key, value):
    from robot import factory, oakd_depth

    monkeypatch.setattr(oakd_depth, "DepthCamera", lambda source, mount, drop=True: source)
    monkeypatch.setenv("ROBOT_DEPTH", "oakd")
    monkeypatch.delenv("ROBOT_DEPTH_FPS", raising=False)
    monkeypatch.delenv("ROBOT_DEPTH_DECIMATE", raising=False)
    with pytest.raises(ValueError, match="unusable depth rate"):
        factory._depth({"hardware": {key: value}})


# -- amendment 4: the band's reach under a pitched mount on the board's camera

FITTED = Mount(height_cm=13.7, pitch_deg=2.9)       # amendment 3's floor fit
SHORT_ON_BOARD = [91, 92, 93, 94, 95]               # past the camera's 32.4 deg right half-field


def test_a_pitched_board_camera_keeps_the_bands_full_reach():
    """K4 (2026-11-29): the board's camera (69.7 deg, off-centre) pitched
    2.9 deg down gave the band a 40.1 cm reach, set by its outer columns,
    which meet floor only in the image's bottom corners. The drop's reach
    is deliberately unchanged (the worst column's: its memory, review)."""
    g = DepthGeometry(BOARD_INTR, FITTED)
    assert g.max_range_cm == 150.0
    assert g.far_cm == pytest.approx(40.13, abs=0.05)
    b = g.blocks(render(mount=FITTED, intr=BOARD_INTR))
    assert b["floor"]["max_range_cm"] == 150.0 and b["drop"]["far_cm"] == pytest.approx(40.1)
    assert all(z["status"] == ZONE_NO_TARGET for z in centre_zones(b["floor"]))
    assert all(z["status"] == ZONE_NO_TARGET for z in centre_zones(b["drop"]))


def test_a_box_at_120cm_reads_under_the_pitched_board_camera():
    g = DepthGeometry(BOARD_INTR, FITTED)
    b = g.blocks(render(boxes=[(120.0, 130.0, -5.0, 5.0, 5.0)], mount=FITTED, intr=BOARD_INTR))
    near = [z["distance_cm"] for z in centre_zones(b["floor"]) if z["status"] == ZONE_RANGE]
    assert near and abs(min(near) - 120.0) <= 3.0


@pytest.mark.parametrize("mount", [FITTED, Mount(pitch_deg=5.0), Mount(pitch_deg=15.0), Mount()])
def test_only_the_columns_past_the_image_are_short_and_never_clear(mount):
    """Pinned, not recomputed: on the board's camera the band's reach is 150
    at every pitch here and the short columns are the five past its right
    half-field; on bare floor they read unusable, never no_target."""
    g = DepthGeometry(BOARD_INTR, mount)
    assert g.max_range_cm == 150.0
    assert list(np.flatnonzero(~g._band_full)) == SHORT_ON_BOARD
    zones = g.blocks(render(mount=mount, intr=BOARD_INTR))["floor"]["zones"]
    assert all(zones[i]["status"] == ZONE_UNUSABLE for i in SHORT_ON_BOARD)
    assert all(z["status"] == ZONE_NO_TARGET for i, z in enumerate(zones)
               if i not in SHORT_ON_BOARD and g._region_count[i])


@pytest.mark.parametrize("mount", [FITTED, Mount(pitch_deg=5.0), Mount(pitch_deg=15.0)])
def test_the_drop_still_clears_every_column_it_walks(mount):
    """Review (both reviewers): the drop guard counts an unusable corridor
    column as unseen, so the drop block keeps calling every walked column
    on bare floor clear, as before amendment 4."""
    g = DepthGeometry(BOARD_INTR, mount)
    zones = g.blocks(render(mount=mount, intr=BOARD_INTR))["drop"]["zones"]
    assert all(z["status"] == ZONE_NO_TARGET for k, z in enumerate(zones) if g._has_rows[k])


def test_a_level_mount_reaches_the_cap_on_every_column_with_floor():
    g = DepthGeometry(BOARD_INTR, Mount())
    assert g.max_range_cm == 150.0 and g.far_cm == 70.0     # amendment 7's walk
    assert (g._band_full == (g._region_count > 0)).all()


@pytest.mark.parametrize("intr,stride", [(BOARD_INTR, 1), (BOARD_INTR, 2), (None, 1)])
def test_the_reach_does_not_depend_on_the_stride(intr, stride):
    from robot.oakd_depth import decimated

    g = DepthGeometry(intr or decimated(BOARD_INTR, 2), FITTED, Tuning(stride=stride))
    assert g.max_range_cm == 150.0


def test_factory_passes_the_align_and_refuses_an_unknown_one(monkeypatch):
    """Amendment 5: `right` (CAM_C) stays the default; `rectified_right`
    only when asked; anything else refused at start, never guessed."""
    from robot import factory, oakd_depth

    made = {}
    monkeypatch.setattr(oakd_depth, "DepthCamera",
                        lambda source, mount, drop=True: made.setdefault("source", source))
    monkeypatch.setenv("ROBOT_DEPTH", "oakd")
    monkeypatch.delenv("ROBOT_DEPTH_ALIGN", raising=False)
    factory._depth({"hardware": {"depth_align": "rectified_right"}})
    assert made.pop("source").keywords["align"] == "rectified_right"
    monkeypatch.setenv("ROBOT_DEPTH_ALIGN", "right")
    factory._depth({"hardware": {"depth_align": "rectified_right"}})
    assert made.pop("source").keywords["align"] == "right"
    for bad in ("CAM_C", "rectified", "left"):
        monkeypatch.setenv("ROBOT_DEPTH_ALIGN", bad)
        with pytest.raises(ValueError):
            factory._depth({"hardware": {}})


def test_decimation_2_needs_rectified_right_and_is_refused_before_any_device(monkeypatch):
    """Amendment 5's review (both reviewers): decimation 2 with `right` was the
    default, and depthai sends full-size frames there against halved
    intrinsics, so every frame was refused. Now refused at build; no depthai
    needed to refuse it."""
    from robot import factory, oakd_depth
    from robot.oakd_depth import OakdSource, check_depth_setting

    with pytest.raises(ValueError, match="rectified_right"):
        OakdSource(decimation=2, align="right")
    with pytest.raises(ValueError):
        OakdSource(align="CAM_C")
    check_depth_setting(2, "rectified_right")
    check_depth_setting(1, "right")
    made = {}
    monkeypatch.setattr(oakd_depth, "DepthCamera",
                        lambda source, mount, drop=True: made.setdefault("source", source))
    monkeypatch.setenv("ROBOT_DEPTH", "oakd")
    monkeypatch.delenv("ROBOT_DEPTH_FPS", raising=False)
    monkeypatch.setenv("ROBOT_DEPTH_DECIMATE", "2")
    monkeypatch.setenv("ROBOT_DEPTH_ALIGN", "rectified_right")
    factory._depth({"hardware": {}})
    assert made["source"].keywords == {"fps": 15.0, "decimation": 2, "align": "rectified_right"}


# -- amendment 7: the drop's reach per column, the stereo's wedge, ends need evidence

WEDGE_INTR = Intrinsics(width=640, height=480, fx=459.6, fy=459.3, cx=348.5, cy=230.2,
                        baseline_cm=7.5)
K1_MOUNT = Mount(height_cm=13.6, pitch_deg=2.3)      # amendment 6's first spot


def _blind_px(intr, depth_mm, slack_px=20.0):
    """Where the stereo returns nothing: the match in the left image, at
    u + fx B / z, within `slack_px` of that image's right edge or past it
    (measured on the board's frames, 2026-11-29: 0.00 returns under 20 px)."""
    u = np.arange(intr.width, dtype=np.float64)[None, :]
    with np.errstate(divide="ignore"):
        disparity = np.where(depth_mm > 0, intr.fx * intr.baseline_cm / (depth_mm / 10.0), 0.0)
    return (depth_mm > 0) & (u + disparity > intr.width - 1 - slack_px)


def stereo(depth_mm, intr=WEDGE_INTR):
    """A rendered frame as the OAK-D returns it: nothing on the wedge."""
    out = depth_mm.copy()
    out[_blind_px(intr, depth_mm)] = 0
    return out


def _bearing(k):
    return -36.5 + 73.0 * (k + 0.5) / COLS


def test_the_wedge_reads_unseen_never_edge_and_the_right_columns_start_past_it():
    """(b): bare floor with the wedge cut out. Without the baseline the right
    side's near rows read 'no return where floor should be'; with it no
    column reads an edge, and the right side's columns start past the wedge."""
    f = stereo(render(mount=K1_MOUNT, intr=WEDGE_INTR))
    blind = DepthGeometry(replace_intr(WEDGE_INTR, baseline_cm=0.0), K1_MOUNT)
    seen = DepthGeometry(WEDGE_INTR, K1_MOUNT)
    old = blind.blocks(f)["drop"]["zones"]
    assert sum(z["status"] != ZONE_NO_TARGET for k, z in enumerate(old)
               if blind._has_rows[k] and _bearing(k) > 10) >= 10
    zones = seen.blocks(f)["drop"]["zones"]
    assert not [z for z in zones if z.get("kind") == "edge"]
    walked = [k for k in range(COLS) if seen._has_rows[k]]
    assert all(zones[k]["status"] == ZONE_NO_TARGET for k in walked)
    near = seen.near_cm
    right = [zones[k]["near_cm"] for k in walked if _bearing(k) > 20]
    assert right and min(right) > near + 2.0, right
    assert all(zones[k]["near_cm"] == pytest.approx(near, abs=1.0)
               for k in walked if _bearing(k) < 0)


def replace_intr(intr, **kw):
    from dataclasses import replace
    return replace(intr, **kw)


def test_every_column_walks_to_its_own_far():
    """(a): the block keeps the worst column's far (its meaning for the
    simulator's blocks); each zone carries its own, 70 on the centreline."""
    from robot.oakd_depth import DROP_WALK_CM

    g = DepthGeometry(BOARD_INTR, FITTED)
    b = g.blocks(render(mount=FITTED, intr=BOARD_INTR))["drop"]
    assert b["far_cm"] == pytest.approx(40.1)
    mid = b["zones"][COLS // 2]
    assert mid["status"] == ZONE_NO_TARGET
    assert mid["far_cm"] == pytest.approx(DROP_WALK_CM, abs=1.5)
    assert all(z["far_cm"] >= b["far_cm"] - 0.1 for k, z in enumerate(b["zones"]) if g._has_rows[k])


def test_a_lip_past_the_walk_is_not_claimed_as_floor_to_it():
    """A lip past `DROP_WALK_CM` is not seen yet: floor to the walk's end,
    never an edge read on a row or two a centimetre."""
    b = GEOM.blocks(render(drop_at_cm=90.0))
    for z in centre_zones(b["drop"]):
        assert z["status"] == ZONE_NO_TARGET and z["far_cm"] <= 70.0 + 0.5


@pytest.mark.parametrize("lip", [50.0, 60.0])
def test_a_lip_on_the_right_past_the_wedge_reads_edge(lip):
    f = stereo(render(drop_at_cm=lip, mount=K1_MOUNT, intr=WEDGE_INTR))
    g = DepthGeometry(WEDGE_INTR, K1_MOUNT)
    zones = g.blocks(f)["drop"]["zones"]
    right = [k for k in range(COLS) if 12.0 <= _bearing(k) <= 22.0]
    for k in right:
        z, want = zones[k], lip / math.cos(math.radians(_bearing(k)))
        assert z["status"] == ZONE_RANGE and z["kind"] == "edge", (k, z)
        assert abs(z["distance_cm"] - want) <= 5.0, (k, z, want)


def test_a_lip_that_returns_nothing_ends_the_floor_unseen():
    """M3: past it nothing returns, so it is unseen floor -- floor to the lip
    and nothing claimed past it -- not a sticky edge."""
    lip = 50.0
    f = render(drop_at_cm=lip)
    flat = render()
    f[f != flat] = 0                       # past the lip: no return
    for z in centre_zones(GEOM.blocks(f)["drop"]):
        assert z["status"] == ZONE_NO_TARGET, z
        assert lip - 5.0 <= z["far_cm"] <= lip + 0.5, z


def test_a_two_row_dropout_does_not_end_the_floor():
    depth = render()
    walk = GEOM._order[COLS // 2]
    rows = walk[walk < GEOM._nrows]
    row = GEOM._rows[rows[len(rows) // 2]]
    depth[row:row + 2 * GEOM._s, :] = 0
    for z in centre_zones(GEOM.blocks(depth)["drop"]):
        assert z["status"] == ZONE_NO_TARGET and z["far_cm"] >= 69.0, z


def test_a_reflection_beside_the_floor_is_unseen_never_an_edge():
    """(d)'s half that is fixed: two pixels in three of a mirrored wall
    ~100 cm below, the third the floor it is seen in. Not a lip (no sticky
    edge), and not walked through either (review: a lip crossing a column at
    a slant looks the same): floor to the row before it, then unseen."""
    g, m = GEOM, MOUNT
    depth = render()
    up = -np.sin(np.radians(m.pitch_deg)) - (np.arange(INTR.height)[:, None] - INTR.cy) / INTR.fy
    t = np.where(up < 0, m.height_cm / np.where(up < 0, -up, 1.0), 0.0) * np.ones((1, INTR.width))
    band = (t * 10 > 0) & (depth > 0) & (np.abs(depth / 10.0 - t) < 0.5)
    rngs = t / np.cos(np.arctan((np.arange(INTR.width)[None, :] - INTR.cx) / INTR.fx))
    sel = band & (rngs > 45) & (rngs < 55) & (np.arange(INTR.width)[None, :] % 3 != 0)
    depth[sel] = np.round(t[sel] * (m.height_cm + 100.0) / m.height_cm * 10).astype(np.uint16)
    zones = centre_zones(g.blocks(depth)["drop"])
    assert all(z["status"] == ZONE_NO_TARGET for z in zones), zones
    # A column two pixels wide ties one floor, one below: floor, walked on.
    cut = [z for z in zones if z["far_cm"] <= 46.0]
    assert len(cut) >= 6 and all(z["unseen_to_cm"] >= 50.0 for z in cut), zones
    # The same rows all below: a lip's signature, an edge.
    depth2 = render()
    sel2 = band & (rngs > 45) & (rngs < 55)
    depth2[sel2] = np.round(t[sel2] * (m.height_cm + 100.0) / m.height_cm * 10).astype(np.uint16)
    for z in centre_zones(g.blocks(depth2)["drop"]):
        assert z["status"] == ZONE_RANGE and z["kind"] == "edge", z


def test_the_baseline_survives_decimation():
    from robot.oakd_depth import decimated

    assert decimated(WEDGE_INTR, 2).baseline_cm == 7.5


def test_a_drop_starting_inside_the_wedge_stops_the_guard():
    """Both reviewers: a lip on the right inside the wedge's band. The
    lower floor past it may return where the floor would not; the first
    rows the column can see read it, so the column's own near is no floor
    and its blind segment is not filled; the guard keeps the robot back."""
    from robot.drop_guard import DropGuard

    class Body:
        def get_wheel_state(self):
            return {"usable": True, "left": {"position_rad": 0.0},
                    "right": {"position_rad": 0.0}, "wheel_radius_m": 0.04}

        def get_odometry(self):
            return {"usable": True, "heading_deg": 0.0}

    g = DepthGeometry(WEDGE_INTR, K1_MOUNT)
    lip = 30.0                                           # cm ahead of the lens
    f = render(drop_at_cm=lip, mount=K1_MOUNT, intr=WEDGE_INTR)
    f = stereo(f)
    guard = DropGuard(12.65, 11.55, 3.0)
    guard.update(Body(), {"drop": g.blocks(f)["drop"]})
    room, why = guard.clearance(+1, 17.0)
    gap = K1_MOUNT.x_cm + lip - 12.65
    assert room is not None and room <= max(0.5, gap - 17.0 + 2.5), (room, why)


# -- amendment 8: the drop block off for attended K1-K3 runs

def test_drop_off_publishes_the_band_and_no_drop_block_fresh_and_stale():
    t = [0.0]
    cam = DepthCamera(lambda: FakeSource([render()] * 3), monotonic=lambda: t[0], drop=False)
    try:
        assert _wait(lambda: cam.status()["frames"] >= 1)
        fresh = cam.blocks()
        assert set(fresh) == {"floor"} and cam.status()["drop"] == "off"
        t[0] = 10.0                                   # stale
        stale = cam.blocks()
        assert set(stale) == {"floor"}
        assert all(z["status"] == ZONE_UNUSABLE for z in stale["floor"]["zones"])
    finally:
        cam.close()


def test_drop_off_switches_the_guard_off():
    from robot.drop_guard import DropGuard

    cam = DepthCamera(lambda: FakeSource([render()] * 3), drop=False)
    try:
        assert _wait(lambda: cam.status()["frames"] >= 1)
        g = DropGuard(12.65, 11.55, 3.0)
        assert g.update(object(), cam.blocks()) == "no_drop_sensor"
        assert g.clearance(+1, 17.0) == (None, "no_drop_sensor")
    finally:
        cam.close()


@pytest.mark.parametrize("value,drop", [(None, True), ("", True), ("on", True), ("OFF", False)])
def test_factory_reads_robot_depth_drop_from_the_env_only(monkeypatch, value, drop):
    from robot import factory, oakd_depth

    made = {}

    class Cam:
        def __init__(self, source, mount, drop=True):
            made["drop"] = drop

    monkeypatch.setattr(oakd_depth, "DepthCamera", Cam)
    monkeypatch.setenv("ROBOT_DEPTH", "oakd")
    if value is None:
        monkeypatch.delenv("ROBOT_DEPTH_DROP", raising=False)
    else:
        monkeypatch.setenv("ROBOT_DEPTH_DROP", value)
    factory._depth({"hardware": {"depth_drop": "off"}})          # yaml never switches it
    assert made["drop"] is drop


def test_factory_refuses_an_unknown_robot_depth_drop(monkeypatch):
    from robot import factory

    monkeypatch.setenv("ROBOT_DEPTH", "oakd")
    monkeypatch.setenv("ROBOT_DEPTH_DROP", "no")
    with pytest.raises(ValueError, match="ROBOT_DEPTH_DROP"):
        factory._depth({})


def test_drop_on_is_todays_blocks():
    cam = DepthCamera(lambda: FakeSource([render()] * 3))
    try:
        assert _wait(lambda: cam.status()["frames"] >= 1)
        assert set(cam.blocks()) == {"floor", "drop"} and cam.status()["drop"] == "on"
    finally:
        cam.close()


def test_drop_off_removes_a_bodys_own_drop_block():
    """Review: the split simulator's body has a drop block of its own; off
    must mean off on the merged grid too."""
    class Sensors:
        def get_depth_grid(self):
            return {"rows": 1, "cols": 1, "zones": [], "drop": {"zones": [1]}}

    class Off:
        drop = False

        def blocks(self):
            return {"floor": {"zones": []}}

    car, board = _car()
    try:
        car.sensors, car.depth = Sensors(), Off()
        assert "drop" not in car.get_depth_grid()
        car.depth.drop = True
        assert "drop" in car.get_depth_grid()
    finally:
        car.depth = None
        car.close()
        board.close()


def test_drop_off_without_a_depth_driver_is_refused(monkeypatch):
    from robot import factory

    monkeypatch.delenv("ROBOT_DEPTH", raising=False)
    monkeypatch.setenv("ROBOT_DEPTH_DROP", "off")
    with pytest.raises(ValueError, match="does nothing"):
        factory._depth({})
    monkeypatch.setenv("ROBOT_DEPTH_DROP", "of")
    with pytest.raises(ValueError, match="ROBOT_DEPTH_DROP"):
        factory._depth({})
