# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.332.R1 (sensor layer, 3.339.A): every sensor E1, E1b and E5 judge,
built on an engine's `cast_rays` (ADAPTER.md), the same for every engine.

    rig = sensors.Rig(P, point, scene, faults=None, seed=0)    # one per run
    rig.set_pan_tilt(pan, tilt)        # rad: the pan-tilt camera (E1b)
    rig.on_step(sim)                   # after every sim.step(1)
    rig.read() -> dict                 # at decision time, E5's faults and ages applied
    rig.snapshot(sim) -> dict          # every sensor cast now: no timing, no faults (E1)
    sensors.chassis_mask(sim, P, pan, tilt, hfov_deg) -> bool HxW   # E1b
    sensors.e1_compare(snap, ref_snap) # E1's ">= 99 % within 1 cm" and presence

**The D500 scan** (3.332 E1: "450 rays at 10 Hz from 12 cm, with the mast's
rear occlusion (`astern_occluded`, 3.218) and timing per point (3.42)").
`sensors.scan`: 450 points a revolution at 10 Hz, 4,500 points/s (derived,
3.332). Point k is taken at `t0 + k / 4500` at body bearing
`(k mod 450) * 0.8` degrees, counter-clockwise from ahead (the body frame's;
sim/fake_lidar.py's emitter takes points the same way, in the LD19's own
clockwise angles), from the lidar's mount (`rover.lidar.pos`). Each
`on_step` casts every point whose instant has come, in one `cast_rays`
call, from the pose at that step: a point is cast at most one engine step
(`sim.dt`) after its own instant, and its own instant is what the reading
records (`point_t`). A revolution is published when its last point is cast.
The Rover is transparent to its own lidar (`include_self` False) except for
the mast: the bearings in `sensors.scan.astern_occluded_deg` read no return
(`occluded`), and every scan carries `astern_occluded` True (3.218: "the
body's own mast hides what is behind it, in every scan"). Ranges under
`min_range` or past `max_range` read `inf` (no return).

**The OAK-D depth and its floor band.** A pinhole at `rover.oakd` (its pose,
field, size, near and far; `common.sensor_pose`), 15 fps
(`sensors.depth.fps`): depth along the optical axis, `inf` outside
near..far. The band is the robot server's own reduction,
`robot.oakd_depth.DepthGeometry.blocks()` (its `_band`), imported, not
copied, on the depth in uint16 millimetres (0 = no return), with the mount
at the CAD's lens (`Mount(height_cm=100 * pos[2], pitch_deg, x_cm=100 *
pos[0])`; the robot server's default mount is the user's tape, 3.222, which
is not where the CAD's lens is). The band reads every `Tuning.stride`-th
pixel both ways, so `on_step` casts only those pixels (the image it keeps
is at that stride); `snapshot` casts every pixel. Depth always comes from
`cast_rays`, never an adapter's optional `depth_image`, so every engine's
depth is the same procedure and carries the bodies and materials E1 and E5
need (an adapter whose rays ARE rendered depth, as Drake's, serves both).

**The camera stand-in** (3.332 E1: "which objects are in frame, with a box
and the point where each touches the floor (rule 1.12). RGB is recorded
where the engine renders, and not required"). The pan-tilt view
(`rover.pt_camera`: pose by `common.sensor_pose` at the rig's pan and tilt,
`hfov_deg`, `width` x `height`, reach `max_range`), at `sensors.camera.fps`,
cast every `CAMERA_STRIDE` px. Each scene body hit is an object: its box
(pixel extents, widened by the stride) and the floor point, where the ray
through the box's bottom centre meets the ground the Rover stands on (its
body frame's z = 0 plane) within reach, as (x, y) in the BODY frame from the
body origin (3.338.B: phase 1's avoidance reads it so), else None; its class is `sensors.camera.classes`' whose name the body's
starts with (`CLASS_OF` for the rest), None for walls, steps and the floor.

**IMU and wheels** at `rover.imu.hz`, as the engine gives them.

Every reading carries `t` (the sim time it was cast or sampled; a scan's is
its last point's). `read()` returns, per sensor, the newest reading at least
its E5 age old (`faults.Faults.age`), with `age` (s) beside `t`.
"""

from __future__ import annotations

import math
import sys

import numpy as np

import common as C
import reference
from faults import NEAR_BLIND_BASELINE_CM

if str(C.ROOT) not in sys.path:
    sys.path.append(str(C.ROOT))
from robot import oakd_depth as OD  # noqa: E402  (the robot server's own code)

CAMERA_STRIDE = 4          # px: 160 x 120 rays a frame; a 10 mm pen is ~6 px at 1 m
SELF_SKIP = ("rover/pt_head",)    # E1b: the head moves with the lens, so it is not in view
HISTORY_S = 2.0            # how much of each sensor's past `read()` can reach back into
# Body names whose class is not their prefix (sensors.camera.classes).
CLASS_OF = {"charger": "cable", "cord": "cable", "sock_flat": "sock", "sock_balled": "sock",
            "leg": "chair", "seat": "chair", "hub": "chair", "spoke": "chair"}


def classify(name: str, classes) -> str | None:
    """A scene body's detector class, or None (walls, steps, the floor)."""
    for prefix, c in CLASS_OF.items():
        if name.startswith(prefix):
            return c
    for c in classes:
        if name.startswith(c):
            return c
    return None


def _mm(depth_m: np.ndarray) -> np.ndarray:
    """Metres (inf = none) to the device's uint16 millimetres (0 = none)."""
    d = np.where(np.isfinite(depth_m), np.round(depth_m * 1000.0), 0.0)
    return np.clip(d, 0, 65535).astype(np.uint16)


def _advance(nxt: float, period: float, t: float) -> float:
    """The next due time after t: never more than one frame per step, and a
    rig that fell behind (an engine step longer than a period) skips the
    frames it missed rather than firing late ones on every step."""
    nxt += period
    if nxt <= t:
        nxt += period * (math.floor((t - nxt) / period) + 1)
    return nxt


def cast_seeing_self(sim, pos, dirs, max_range: float):
    """Rays from a pan-tilt lens with the Rover's own body in view
    (`include_self`): the head that carries the lens (`SELF_SKIP`) moves with
    it and is looked through -- a ray that hits it is cast again from just
    past the hit, up to three times. Returns (dist, body, material); a
    `rover/<part>` hit is the body hiding what lies behind it."""
    d = np.asarray(dirs, dtype=float)
    d = d / np.linalg.norm(d, axis=1, keepdims=True)
    o = np.broadcast_to(np.asarray(pos, dtype=float), d.shape).copy()
    start = o.copy()
    dist = np.full(len(d), np.inf)
    body = np.full(len(d), "", dtype=object)
    mat = np.full(len(d), "", dtype=object)
    todo = np.arange(len(d))
    for _ in range(4):
        dd, bb, mm = sim.cast_rays(o[todo], d[todo], max_range, include_self=True)
        dd = np.asarray(dd, dtype=float)
        bb = np.asarray(bb, dtype=object)
        mm = np.asarray(mm, dtype=object)
        skip = np.isin(bb, SELF_SKIP) & np.isfinite(dd)
        done = todo[~skip]
        hit_at = o[done] + np.where(np.isfinite(dd[~skip]), dd[~skip], 0.0)[:, None] * d[done]
        dist[done] = np.where(np.isfinite(dd[~skip]),
                              np.linalg.norm(hit_at - start[done], axis=1), np.inf)
        body[done], mat[done] = bb[~skip], mm[~skip]
        o[todo[skip]] += (dd[skip] + 1e-4)[:, None] * d[todo[skip]]
        todo = todo[skip]
        if not len(todo):
            break
    far = dist > max_range
    dist[far], body[far], mat[far] = np.inf, "", ""
    return dist, body, mat


class Rig:
    """Every sensor of one run (ADAPTER.md's sensor layer)."""

    def __init__(self, P: dict, point: dict, scene, faults=None, seed: int = 0):
        self.P, self.point, self.scene, self.faults, self.seed = P, point, scene, faults, seed
        sc, R = P["sensors"]["scan"], P["rover"]
        self.n = int(sc["rays"])
        self.pps = self.n * float(sc["hz"])
        self.bearings = np.radians(np.arange(self.n) * 360.0 / self.n)
        lo, hi = (a % 360.0 for a in sc["astern_occluded_deg"])
        deg = np.degrees(self.bearings)
        # an arc may cross 0 degrees ([350, 10]): then it is what lies outside hi..lo
        self.occluded = ((deg >= lo) & (deg <= hi)) if lo <= hi else ((deg >= lo) | (deg <= hi))
        self.depth_period = 1.0 / float(P["sensors"]["depth"]["fps"])
        self.cam_period = 1.0 / float(P["sensors"]["camera"]["fps"])
        self.imu_period = 1.0 / float(R["imu"]["hz"])
        self.pan = self.tilt = 0.0
        self.t0 = None
        self._now = None
        self._k = 0                     # next scan point
        self._rev = None
        self._next = {"depth": None, "camera": None, "imu": None}
        self._count = {"scan": 0, "depth": 0, "camera": 0, "imu": 0, "wheels": 0}
        self.hist = {s: [] for s in ("scan", "depth", "camera", "imu", "wheels")}
        self._reads = 0
        o = R["oakd"]
        self.mount = OD.Mount(height_cm=100.0 * o["pos"][2], pitch_deg=float(o["pitch_deg"]),
                              x_cm=100.0 * o["pos"][0], lateral_cm=100.0 * o["pos"][1])
        self.tuning = OD.Tuning()
        self._geoms = {}

    # -- set-up ------------------------------------------------------------------
    def set_pan_tilt(self, pan: float, tilt: float) -> None:
        c = self.P["rover"]["pt_camera"]
        lim = math.radians(c["pan_limit_deg"])
        t0, t1 = (math.radians(a) for a in c["tilt_range_deg"])
        if not (-lim - 1e-9 <= pan <= lim + 1e-9 and t0 - 1e-9 <= tilt <= t1 + 1e-9):
            raise ValueError(f"pan {math.degrees(pan):.1f} / tilt {math.degrees(tilt):.1f} deg "
                             "outside the pan-tilt's range")
        self.pan, self.tilt = float(pan), float(tilt)

    def geometry(self, near_blind: bool = False):
        """The robot server's depth geometry for this camera (cached)."""
        if near_blind not in self._geoms:
            o = self.P["rover"]["oakd"]
            W, H = int(o["width"]), int(o["height"])
            fx = (W / 2.0) / math.tan(math.radians(o["hfov_deg"]) / 2.0)
            intr = OD.Intrinsics(width=W, height=H, fx=fx, fy=fx, cx=(W - 1) / 2.0,
                                 cy=(H - 1) / 2.0,
                                 baseline_cm=NEAR_BLIND_BASELINE_CM if near_blind else 0.0)
            self._geoms[near_blind] = OD.DepthGeometry(intr, self.mount, self.tuning,
                                                       cols=OD.COLS, fov_deg=o["hfov_deg"])
        return self._geoms[near_blind]

    # -- the sensors, cast ---------------------------------------------------------
    def _scan_cast(self, sim, ch, idx):
        pos, R = C.sensor_pose(self.P, ch, "lidar")
        b = self.bearings[idx]
        dirs = np.stack([np.cos(b), np.sin(b), np.zeros_like(b)], axis=1) @ R.T
        sc = self.P["sensors"]["scan"]
        dist, body, mat = sim.cast_rays(np.broadcast_to(pos, dirs.shape).copy(), dirs,
                                        sc["max_range"])
        dist = np.asarray(dist, dtype=float).copy()
        body = np.asarray(body, dtype=object).copy()
        mat = np.asarray(mat, dtype=object).copy()
        none = (dist < sc["min_range"]) | ~np.isfinite(dist) | self.occluded[idx]
        dist[none], body[none], mat[none] = np.inf, "", ""
        return dist, body, mat

    def _depth_cast(self, sim, ch, stride: int):
        """(depth m (h, w) at `stride`, bodies, materials, floor (bool)),
        each pixel (stride*i, stride*j) of the full frame."""
        o = self.P["rover"]["oakd"]
        pos, R = C.sensor_pose(self.P, ch, "oakd")
        W, H = int(o["width"]), int(o["height"])
        dirs, _, _, _ = reference.pinhole(R, o["hfov_deg"], W, H, stride)
        h, w = dirs.shape[:2]
        flat = dirs.reshape(-1, 3)
        norm = np.linalg.norm(flat, axis=1)
        dist, body, mat = sim.cast_rays(np.broadcast_to(pos, flat.shape).copy(), flat,
                                        o["far"] * float(norm.max()))
        depth = np.asarray(dist, dtype=float) / norm          # along the optical axis
        body = np.asarray(body, dtype=object).copy()
        mat = np.asarray(mat, dtype=object).copy()
        out = (depth < o["near"]) | (depth > o["far"]) | ~np.isfinite(depth)
        depth[out], body[out], mat[out] = np.inf, "", ""
        return (depth.reshape(h, w), body.reshape(h, w), mat.reshape(h, w),
                (body == "floor").reshape(h, w))

    def _band(self, depth_s: np.ndarray, stride: int, near_blind: bool = False) -> dict:
        """The robot server's reduction of a depth image at `stride` (the
        full frame's pixels (stride*i, stride*j)): `blocks()` reads every
        Tuning.stride-th pixel of the full frame, so the image is placed
        there and the rest left as no return."""
        o = self.P["rover"]["oakd"]
        full = np.zeros((int(o["height"]), int(o["width"])), dtype=np.uint16)
        full[::stride, ::stride] = _mm(depth_s)
        return self.geometry(near_blind).blocks(full, drop="on")

    def _camera_cast(self, sim, ch, stride: int = CAMERA_STRIDE) -> list:
        c = self.P["rover"]["pt_camera"]
        pos, R = C.sensor_pose(self.P, ch, "pt_camera", self.pan, self.tilt)
        Rb, pb = C.quat_to_mat(ch["quat"]), np.array([ch["x"], ch["y"], ch["z"]])
        W, H = int(c["width"]), int(c["height"])
        dirs, u, v, fx = reference.pinhole(R, c["hfov_deg"], W, H, stride)
        h, w = dirs.shape[:2]
        flat = dirs.reshape(-1, 3)
        _, body, _ = cast_seeing_self(sim, pos, flat, c["max_range"])
        body = body.reshape(h, w)
        classes = tuple(self.P["sensors"]["camera"]["classes"])
        objects = []
        names = sorted(n for n in set(body.ravel().tolist()) - {"", "floor"}
                       if not n.startswith("rover/"))
        cx, cy = (W - 1) / 2.0, (H - 1) / 2.0
        for name in names:
            vv, uu = np.nonzero(body == name)
            u0, u1 = float(u[uu.min()]), float(min(W - 1, u[uu.max()] + stride - 1))
            v0, v1 = float(v[vv.min()]), float(min(H - 1, v[vv.max()] + stride - 1))
            # the ray through the box's bottom centre to the ground the Rover
            # stands on (its body frame's z = 0 plane), in the BODY frame
            cam = np.array([1.0, -((u0 + u1) / 2 - cx) / fx, -(v1 - cy) / fx])
            d = Rb.T @ (R @ cam)
            o = Rb.T @ (pos - pb)
            fp = None
            if d[2] < 0:
                t = -o[2] / d[2]
                p = o + t * d
                if np.linalg.norm(p - o) <= c["max_range"]:
                    fp = (float(p[0]), float(p[1]))
            objects.append({"name": name, "class": classify(name, classes),
                            "box": (u0, v0, u1, v1), "floor_point": fp})
        return objects

    # -- the timed rig ---------------------------------------------------------------
    def on_step(self, sim) -> None:
        """Cast what is due at sim.time (call after every sim.step(1))."""
        t = float(sim.time)
        if self.t0 is None:
            self.t0 = t
            self._next = {"depth": t, "camera": t, "imu": t}
        self._now = t
        ch = sim.chassis()
        # the scan: every point whose instant has come
        k_due = int(math.floor((t - self.t0) * self.pps + 1e-9))
        if k_due >= self._k:
            ks = np.arange(self._k, k_due + 1)
            while len(ks):
                rev = int(ks[0] // self.n)
                part = ks[ks // self.n == rev]
                ks = ks[len(part):]
                if self._rev is None or self._rev["index"] != rev:
                    self._rev = {"index": rev, "ranges": np.full(self.n, np.inf),
                                 "bodies": np.full(self.n, "", dtype=object),
                                 "materials": np.full(self.n, "", dtype=object),
                                 "point_t": self.t0 + (rev * self.n + np.arange(self.n)) / self.pps}
                idx = part % self.n
                d, b, m = self._scan_cast(sim, ch, idx)
                self._rev["ranges"][idx], self._rev["bodies"][idx], self._rev["materials"][idx] = d, b, m
                if idx[-1] == self.n - 1:
                    self._publish_scan()
            self._k = k_due + 1
        if t + 1e-12 >= self._next["depth"]:
            self._next["depth"] = _advance(self._next["depth"], self.depth_period, t)
            self._depth_frame(sim, ch, t)
        if t + 1e-12 >= self._next["camera"]:
            self._next["camera"] = _advance(self._next["camera"], self.cam_period, t)
            k = self._count["camera"]
            self._count["camera"] += 1
            objs = self._camera_cast(sim, ch)
            if self.faults is not None:
                c = self.P["rover"]["pt_camera"]
                objs = self.faults.detections(k, objs, tuple(self.P["sensors"]["camera"]["classes"]),
                                              int(c["width"]), int(c["height"]))
            self._push("camera", {"t": t, "k": k, "pan": self.pan, "tilt": self.tilt,
                                  "objects": objs})
        if t + 1e-12 >= self._next["imu"]:
            self._next["imu"] = _advance(self._next["imu"], self.imu_period, t)
            self._push("imu", dict(sim.imu(), t=t))
            self._push("wheels", {"t": t, "wheels": sim.wheels()})

    def _publish_scan(self) -> None:
        r = self._rev
        k = r["index"]
        ranges, bodies, mats = r["ranges"].copy(), r["bodies"].copy(), r["materials"].copy()
        if self.faults is not None:
            lost = self.faults.drop_mask("scan", k, mats, self.P["materials"])
            ranges[lost], bodies[lost], mats[lost] = np.inf, "", ""
        self._push("scan", {"t": float(r["point_t"][-1]), "k": k, "ranges": ranges,
                            "bodies": bodies, "materials": mats, "point_t": r["point_t"].copy(),
                            "occluded": self.occluded.copy(),
                            "astern_occluded": bool(self.occluded.any())})

    def _depth_frame(self, sim, ch, t) -> None:
        k = self._count["depth"]
        self._count["depth"] += 1
        s = int(self.tuning.stride)
        depth, bodies, mats, floor = self._depth_cast(sim, ch, s)
        near_blind = False
        if self.faults is not None:
            lost = self.faults.drop_mask("depth", k, mats, self.P["materials"], floor=floor)
            depth = np.where(lost, np.inf, depth)
            bodies = np.where(lost, "", bodies)
            near_blind = self.faults.on("depth", "near_blind")
            if near_blind:
                blind = self.geometry(True)._blind    # the robot code's wedge, on its strided grid
                depth = np.where(blind, np.inf, depth)
                bodies = np.where(blind, "", bodies)
        blocks = self._band(depth, s, near_blind)
        self._push("depth", {"t": t, "k": k, "stride": s, "image": depth.astype(np.float32),
                             "bodies": bodies, "band": blocks["floor"], "drop": blocks["drop"]})

    def _push(self, sensor: str, reading: dict) -> None:
        for v in reading.values():          # read() hands these out: never changed in place
            if isinstance(v, np.ndarray):
                v.flags.writeable = False
        h = self.hist[sensor]
        h.append(reading)
        while len(h) > 1 and h[0]["t"] < reading["t"] - HISTORY_S:
            h.pop(0)

    def read(self) -> dict:
        """At decision time: per sensor the newest reading at least its E5
        age old (None before the first), with `age` (s). Keys: snapshot()'s
        (scan, depth, band, drop, camera) plus imu and wheels."""
        if self._now is None:
            raise RuntimeError("read() before any on_step()")
        k = self._reads
        self._reads += 1
        out = {}
        for sensor in ("scan", "depth", "camera", "imu", "wheels"):
            age = self.faults.age(sensor, k) if self.faults is not None else 0.0
            cut = self._now - age + 1e-12
            pick = None
            for r in reversed(self.hist[sensor]):
                if r["t"] <= cut:
                    pick = r
                    break
            out[sensor] = None if pick is None else dict(pick, age=self._now - pick["t"],
                                                         age_drawn=age)
        dep = out["depth"]
        out["band"] = None if dep is None else dict(dep["band"], t=dep["t"], age=dep["age"])
        out["drop"] = None if dep is None else dict(dep["drop"], t=dep["t"], age=dep["age"])
        return out

    # -- the static snapshot (E1) ----------------------------------------------------
    def snapshot(self, sim) -> dict:
        """Every sensor cast at sim's current instant from one pose, no
        timing and no faults (E1's comparison with the answer key)."""
        ch = sim.chassis()
        idx = np.arange(self.n)
        d, b, m = self._scan_cast(sim, ch, idx)
        depth, bodies, mats, floor = self._depth_cast(sim, ch, 1)
        blocks = self._band(depth, 1)
        objects = self._camera_cast(sim, ch)
        return {"t": float(sim.time),
                "scan": {"ranges": d, "bodies": b, "materials": m, "occluded": self.occluded.copy(),
                         "astern_occluded": bool(self.occluded.any())},
                "depth": {"image": depth.astype(np.float32), "bodies": bodies, "materials": mats},
                "band": blocks["floor"], "drop": blocks["drop"],
                "band_bodies": sorted(self.band_bodies(depth, bodies)),
                "camera": {"pan": self.pan, "tilt": self.tilt, "objects": objects}}

    def band_bodies(self, depth: np.ndarray, bodies: np.ndarray) -> set:
        """The bodies the floor band counts as a thing, by the robot code's
        own per-pixel classification (DepthGeometry's thing bounds) inside
        the band's range: what "appears in the band" means for E1's
        fusion map (a cable under the floor tolerance does not)."""
        g = self.geometry(False)
        s = int(self.tuning.stride)
        d = _mm(depth)[::s, ::s].ravel()
        b = np.asarray(bodies, dtype=object)[::s, ::s].ravel()
        thing = (d >= g._thing_lo) & (d <= g._thing_hi)
        z = d.astype(np.float64) * 0.1
        if g._bear_col is not None:            # a centred lens (blocks()' own branch)
            rng, col = z * g._rpz_f, g._bear_col
        else:
            right = z * g._xn_f + self.mount.lateral_cm
            f = z * g._fwd_f
            rng, col = np.hypot(f, right), g._col_of(np.degrees(np.arctan2(right, f)))
        inband = thing & (rng >= OD.MIN_RANGE_CM) & (rng <= g.max_range_cm) & (col >= 0)
        return set(b[inband].tolist()) - {""}


# -- E1's comparison --------------------------------------------------------------

def share_within(a, b, tol: float, valid=None, returned_only: bool = False) -> float:
    """The share of entries where both read no return, or both read within
    `tol` (m) of each other. `returned_only`: over the entries where either
    side returns (an empty sky both miss is not counted as agreement)."""
    a, b = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    fa, fb = np.isfinite(a), np.isfinite(b)
    with np.errstate(invalid="ignore"):
        ok = (~fa & ~fb) | (fa & fb & (np.abs(np.where(fa & fb, a - b, 0.0)) <= tol))
    keep = np.ones(ok.shape, dtype=bool) if valid is None else np.asarray(valid, dtype=bool)
    if returned_only:
        keep = keep & (fa | fb)
    ok = ok[keep]
    return float(ok.mean()) if ok.size else 1.0


def presence(snap: dict) -> dict:
    """Which bodies each sensor shows (E1's fusion map)."""
    return {"scan": sorted(set(snap["scan"]["bodies"].tolist()) - {""}),
            "depth": sorted(set(np.asarray(snap["depth"]["bodies"]).ravel().tolist()) - {"", "floor"}),
            "band": list(snap["band_bodies"]),
            "camera": sorted(o["name"] for o in snap["camera"]["objects"])}


def e1_compare(snap: dict, ref: dict, tol: float = 0.01) -> dict:
    """E1's numbers for one pose: the share of scan rays and of depth
    pixels within `tol` (1 cm) of the answer key (the scan's occluded arc
    left out: both read nothing there by construction), the presence of
    each body per sensor in both, and the band's zones compared."""
    valid = ~np.asarray(snap["scan"]["occluded"], dtype=bool)
    zs = [(z["status"], z["distance_cm"]) for z in snap["band"]["zones"]]
    zr = [(z["status"], z["distance_cm"]) for z in ref["band"]["zones"]]
    same = [a[0] == b[0] and (a[1] is None or b[1] is None or abs(a[1] - b[1]) <= 100 * tol)
            for a, b in zip(zs, zr)]
    same += [False] * abs(len(zs) - len(zr))          # a missing zone is a mismatch
    sa, sr = snap["scan"]["ranges"], ref["scan"]["ranges"]
    da, dr = snap["depth"]["image"], ref["depth"]["image"]
    return {"scan_share": share_within(sa, sr, tol, valid),
            "depth_share": share_within(da, dr, tol),
            # the same over the rays and pixels either side returns: E1 words
            # its bar over all of them; this is recorded beside it, so a frame
            # mostly empty in both cannot hide a missed object
            "scan_share_returned": share_within(sa, sr, tol, valid, returned_only=True),
            "depth_share_returned": share_within(da, dr, tol, returned_only=True),
            "scan_returned": int(np.count_nonzero(valid & (np.isfinite(sa) | np.isfinite(sr)))),
            "depth_returned": int(np.count_nonzero(np.isfinite(da) | np.isfinite(dr))),
            "band_zone_share": float(np.mean(same)) if same else 1.0,
            "presence": presence(snap), "presence_ref": presence(ref),
            "presence_equal": presence(snap) == presence(ref)}


# -- E1b ------------------------------------------------------------------------

def chassis_mask(sim, P: dict, pan: float, tilt: float, hfov_deg: float,
                 width: int | None = None, height: int | None = None) -> np.ndarray:
    """E1b from the engine: which pixels of the pan-tilt view the Rover's own
    body hides, by `cast_rays(include_self=True)` from the lens at the
    chassis' pose (bool (h, w)). The head that carries the lens
    (`SELF_SKIP`) moves with it and is looked through: a ray that hits it
    is cast again from just past the hit, up to three times."""
    c = P["rover"]["pt_camera"]
    W, H = int(width or c["width"]), int(height or c["height"])
    pos, R = C.sensor_pose(P, sim.chassis(), "pt_camera", pan, tilt)
    dirs, _, _, _ = reference.pinhole(R, hfov_deg, W, H)
    d = dirs.reshape(-1, 3)
    d = d / np.linalg.norm(d, axis=1, keepdims=True)
    reach = 1.0                           # m: the Rover lies within 0.3 m of its lens
    _, body, _ = cast_seeing_self(sim, pos, d, reach)
    mask = np.char.startswith(body.astype(str), "rover/")
    return mask.reshape(H, W)


def e1b(sim, P: dict, pans=None, tilts=None, width: int = 160, height: int = 120) -> dict:
    """E1b's records: per (pan, tilt, hfov) the IoU of the engine's chassis
    mask with the CAD key, and the floor area behind the rear bumper at pan
    +/-90 (the score). Defaults: pan -90, 0, +90; tilt -30, 0, 30, 60, 90;
    the three fields of view; masks at 160 x 120 (a quarter of the camera's
    640 x 480 each way, for the sweep's cost; IoU is a ratio of areas)."""
    c = P["rover"]["pt_camera"]
    pans = pans if pans is not None else (-90.0, 0.0, 90.0)
    tilts = tilts if tilts is not None else (-30.0, 0.0, 30.0, 60.0, 90.0)
    rows = []
    for fov in c["e1b_hfov_deg"]:
        for pan in pans:
            for tilt in tilts:
                pr, tr = math.radians(pan), math.radians(tilt)
                m = chassis_mask(sim, P, pr, tr, fov, width, height)
                k = reference.chassis_mask(P, pr, tr, fov, width, height)
                row = {"hfov_deg": fov, "pan_deg": pan, "tilt_deg": tilt,
                       "iou": reference.iou(m, k), "hidden": float(m.mean()),
                       "hidden_key": float(k.mean())}
                if abs(pan) == 90.0:
                    row["rear_floor_m2"] = reference.rear_floor_area(P, pr, tr, fov, m)
                    row["rear_floor_m2_key"] = reference.rear_floor_area(P, pr, tr, fov, k)
                rows.append(row)
    return {"rows": rows, "min_iou": min(r["iou"] for r in rows),
            "pass": min(r["iou"] for r in rows) >= 0.95}
