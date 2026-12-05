# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.332.R1 (harness 3.338.A): a fake engine for the adapter contract.

Pure Python and numpy, no physics engine: a kinematic Rover on the base
floor whose wheels follow a velocity servo (kv, tau_max) and whose body
follows its wheels, stopping at any scene box taller than it can climb.
Its ray cast is analytic (boxes as oriented boxes; cylinders, spheres and
convex shapes by their bounding boxes, so it disagrees with the analytic
answer key on curved and convex shapes, by design; cloth and cables are hit
at their rest shape). Its wheels have no slip model: blocked, the body
stops while the driven wheels still reach their command with little torque,
so a stall's torque and slip are not physical in the fake). It exists to pin
ADAPTER.md's
interface (tests/test_engine_reeval_harness.py) and to run protocol.py
end to end without an engine. Its numbers mean nothing about any engine.
"""

from __future__ import annotations

import math
import struct

import numpy as np

import common as C
import scenes as S

CLIMB_M = 0.008          # the fake crosses edges up to this height and stops at taller ones


class Sim:
    ENGINE = "fake"
    VARIANTS = ("default",)
    COMPLIANT = False
    CAN_RENDER = True
    CAN_DEPTH = False
    RAYS = "cast"

    def __init__(self, P, scene, point, *, variant="default", pose=(0.0, 0.0, 0.0), seed=0,
                 render=False):
        if variant not in self.VARIANTS:
            raise ValueError(f"variant {variant!r} not in {self.VARIANTS}")
        self.P, self.scene, self.point, self.variant = P, scene, point, variant
        self.dt = 0.002
        self.static_deflection = 0.0     # rigid only (COMPLIANT False)
        self.time = 0.0
        self.x, self.y, self.yaw = (float(v) for v in pose)
        self.z = float(scene.start_z)
        self.v = self.wz = 0.0
        self._v_prev = (0.0, 0.0)
        self.cmd = {n: 0.0 for n in C.WHEELS}
        self.w = {n: 0.0 for n in C.WHEELS}
        self.ang = {n: 0.0 for n in C.WHEELS}
        self.tau = {n: 0.0 for n in C.WHEELS}
        self.driven = C.driven_wheels(point)
        mm = C.mass_model(P, point)
        self.mass = mm["total"]
        # a driven wheel's spin inertia with its motor's armature (amendment 12)
        self.inertia = {n: mm["wheels"][n]["inertia_spin"] + mm["wheels"][n]["armature"]
                        for n in C.WHEELS}
        self._touch: list[dict] = []
        self._free = {b.name: [list(b.pos), list(b.quat)] for b in scene.bodies if b.kind == "free"}
        self._boxes = self._scene_boxes()
        self._self_boxes = [(p["name"], self._part_box(p)) for p in P["rover"]["collision"]]

    # -- the scene as oriented boxes, for the fake's contacts and rays --------
    def _scene_boxes(self):
        """What the fake's contact sees: every body but cloth and cable (it
        drives over those)."""
        return [(b, sh) for b in self.scene.bodies if b.kind not in ("cloth", "cable")
                for sh in b.shapes]

    def _deform_boxes(self):
        """What the fake's rays also hit (ADAPTER.md: 'a cloth or cable is hit
        at its current shape'; the fake's never moves): a cloth's rest shape,
        and a cable as a box per path segment, in world coordinates."""
        out = []
        for b in self.scene.bodies:
            if b.kind == "cloth":
                for sh in b.shapes:
                    c, R, size = self._shape_box(sh)
                    Rb = C.quat_to_mat(b.quat)
                    out.append((b, np.asarray(b.pos) + Rb @ c, Rb @ R, size))
            elif b.kind == "cable":
                p = np.asarray(b.deform["path"], dtype=float)
                d = b.deform["diameter"]
                for a, e in zip(p[:-1], p[1:]):
                    v = e - a
                    L = float(np.linalg.norm(v))
                    if L <= 0:
                        continue
                    yaw = math.atan2(v[1], v[0])
                    pitch = -math.atan2(v[2], math.hypot(v[0], v[1]))
                    R = C.quat_to_mat(C.rpy_to_quat(0.0, pitch, yaw))
                    out.append((b, (a + e) / 2, R, np.array([L, d, d])))
        return out

    @staticmethod
    def _part_box(p):
        if p["type"] == "box":
            lo, hi = np.array(p["min"]), np.array(p["max"])
        else:
            c, r, h = np.array(p["centre"]), p["radius"], p["length"]
            lo, hi = c - [r, r, h / 2], c + [r, r, h / 2]
        return (lo + hi) / 2, hi - lo

    def _body_pose(self, b, t):
        if b.kind == "kinematic":
            pos, quat, _, _ = S.kinematic_pose(b, t)
            return np.array(pos), quat
        if b.kind == "free":
            pos, quat = self._free[b.name]
            return np.array(pos), tuple(quat)
        return np.array(b.pos), b.quat

    @staticmethod
    def _shape_box(sh):
        """(centre in the body frame, rotation, full size) of a shape's box."""
        R = C.quat_to_mat(sh.quat)
        if sh.kind == "box":
            size = np.array(sh.size)
        elif sh.kind in ("cylinder", "capsule"):
            r, L = sh.size
            size = np.array([2 * r, 2 * r, L + (2 * r if sh.kind == "capsule" else 0)])
        elif sh.kind == "sphere":
            size = np.full(3, 2 * sh.size[0])
        else:
            v = np.asarray(sh.vertices)
            c = (v.max(0) + v.min(0)) / 2
            return np.asarray(sh.pos) + R @ c, R, v.max(0) - v.min(0)
        return np.asarray(sh.pos), R, size

    def _world_boxes(self):
        for b, sh in self._boxes:
            bp, bq = self._body_pose(b, self.time)
            Rb = C.quat_to_mat(bq)
            c, R, size = self._shape_box(sh)
            yield b, bp + Rb @ c, Rb @ R, size

    # -- ADAPTER.md -------------------------------------------------------------
    def set_wheels(self, w_left, w_right):
        for n in C.WHEELS:
            self.cmd[n] = float(w_left if n[0] == "L" else w_right) if n in self.driven else 0.0

    def step(self, n=1):
        r = self.P["rover"]["wheel"]["radius"]
        half = self.P["rover"]["wheel"]["track"] / 2
        kv, tmax = self.point["kv"], self.point["tau_max"]
        for _ in range(int(n)):
            for k in self.driven:
                # the servo stepped implicitly (stable at any kv), then clamped,
                # as a native velocity servo is (F2)
                I = self.inertia[k]
                w_new = (self.w[k] + self.dt * kv * self.cmd[k] / I) / (1.0 + self.dt * kv / I)
                tq = max(-tmax, min(tmax, (w_new - self.w[k]) * I / self.dt))
                self.tau[k] = tq
                self.w[k] += tq / I * self.dt
            wl = np.mean([self.w[k] for k in self.driven if k[0] == "L"])
            wr = np.mean([self.w[k] for k in self.driven if k[0] == "R"])
            # a skid-steer pivot turns less than kinematics; less at low kv
            eff = min(1.0, 0.4 + kv / 50.0)
            v, wz = r * (wl + wr) / 2, eff * r * (wr - wl) / (2 * half)
            nx = self.x + v * math.cos(self.yaw) * self.dt
            ny = self.y + v * math.sin(self.yaw) * self.dt
            nyaw = self.yaw + wz * self.dt
            hit = self._blocked(nx, ny, nyaw)
            self._v_prev = (self.v, self.wz)
            if hit:
                self.v = self.wz = 0.0
            else:
                self.x, self.y, self.yaw, self.v, self.wz = nx, ny, nyaw, v, wz
            for k in C.WHEELS:
                if k not in self.driven:   # free wheels roll with the body
                    side = 1.0 if k[0] == "R" else -1.0
                    self.w[k] = (self.v + side * self.wz * half) / r
                self.ang[k] += self.w[k] * self.dt
            self.time += self.dt

    def _blocked(self, x, y, yaw):
        """The fake's contact: the Rover's footprint against every box taller
        than CLIMB_M above the floor it stands on (free bodies are pushed)."""
        self._touch = []
        fp = np.array([[0.1226, 0.1152], [0.1226, -0.1152], [-0.1226, 0.1152], [-0.1226, -0.1152],
                       [0.1226, 0.0]])
        c, s = math.cos(yaw), math.sin(yaw)
        pts = fp @ np.array([[c, s], [-s, c]]) + [x, y]
        blocked = False
        for b, ctr, R, size in self._world_boxes():
            top = ctr[2] + abs(R[2]) @ size / 2
            bottom = ctr[2] - abs(R[2]) @ size / 2
            if top - self.z <= CLIMB_M or bottom > self.z + 0.12:
                continue
            local = (pts - ctr[:2]) @ R[:2, :2]
            inside = np.all(np.abs(local) <= size[:2] / 2, axis=1)
            if inside.any():
                k = int(np.argmax(inside))
                self._touch.append({"a": "rover/" + ("nose" if k == 4 else "deck"), "b": b.name,
                                    "a_part": "nose" if k == 4 else "deck", "b_part": "box",
                                    "pos": (float(pts[k, 0]), float(pts[k, 1]), self.z + 0.04),
                                    "normal": (-math.cos(yaw), -math.sin(yaw), 0.0),
                                    "depth": 0.0, "force": self.mass * 9.81 * 0.5, "rigid": True})
                if b.kind == "free":
                    p = self._free[b.name][0]
                    p[0] += x - self.x
                    p[1] += y - self.y
                else:
                    blocked = True
        return blocked

    def chassis(self):
        q = C.rpy_to_quat(0.0, 0.0, self.yaw)
        return {"x": self.x, "y": self.y, "z": self.z, "roll": 0.0, "pitch": 0.0, "yaw": self.yaw,
                "quat": q, "vx": self.v * math.cos(self.yaw), "vy": self.v * math.sin(self.yaw),
                "vz": 0.0, "wx": 0.0, "wy": 0.0, "wz": self.wz}

    def wheels(self):
        share = self.mass * self.P["gravity"] / 6.0
        return {n: {"angle": self.ang[n], "speed": self.w[n], "torque": self.tau[n] if n in self.driven else 0.0,
                    "normal": share, "driven": n in self.driven} for n in C.WHEELS}

    def imu(self):
        ax = (self.v - self._v_prev[0]) / self.dt
        ay = self.v * self.wz
        return {"acc": (ax, ay, self.P["gravity"]), "gyro": (0.0, 0.0, self.wz)}

    def contacts(self):
        return list(self._touch)

    def max_penetration(self):
        return max((c["depth"] for c in self._touch if c["rigid"]), default=0.0)

    def body(self, name):
        b = self.scene.body(name)
        pos, quat = self._body_pose(b, self.time)
        r, p, y = C.quat_to_rpy(quat)
        return {"x": float(pos[0]), "y": float(pos[1]), "z": float(pos[2]), "roll": r, "pitch": p,
                "yaw": y, "quat": tuple(quat)}

    def points(self, name):
        b = self.scene.body(name)
        if b.kind == "cable":
            return np.asarray(b.deform["path"], dtype=float)
        return np.asarray([b.pos], dtype=float)

    def deform_info(self, name):
        b = self.scene.body(name)
        return {"model": "rest pose only (the fake does not deform)",
                "resolution": self.P["scenes"]["H6"]["model"]["path_step"] if b.kind == "cable"
                else self.P["scenes"]["H5"]["model"]["max_resolution"]}

    def cast_rays(self, origins, dirs, max_range, include_self=False):
        o = np.asarray(origins, dtype=float)
        d = np.asarray(dirs, dtype=float)
        d = d / np.linalg.norm(d, axis=1, keepdims=True)
        n = len(o)
        dist = np.full(n, np.inf)
        body = np.array([""] * n, dtype=object)
        mat = np.array([""] * n, dtype=object)
        with np.errstate(divide="ignore", invalid="ignore"):
            t = np.where(d[:, 2] < 0, -o[:, 2] / d[:, 2], np.inf)
        hit = (t > 0) & (t < dist)
        dist[hit], body[hit], mat[hit] = t[hit], "floor", self.scene.floor.name
        boxes = [(b.name, b.material.name, ctr, R, size) for b, ctr, R, size in self._world_boxes()]
        boxes += [(b.name, b.material.name, ctr, R, size) for b, ctr, R, size in self._deform_boxes()]
        if include_self:
            Rb = C.quat_to_mat(self.chassis()["quat"])
            pb = np.array([self.x, self.y, self.z])
            for name, (c, size) in self._self_boxes:
                boxes.append((f"rover/{name}", "rover", pb + Rb @ c, Rb, size))
        for name, mname, ctr, R, size in boxes:
            lo, ld = (o - ctr) @ R, d @ R
            with np.errstate(divide="ignore", invalid="ignore"):
                t1, t2 = (-size / 2 - lo) / ld, (size / 2 - lo) / ld
            tmin = np.nanmax(np.minimum(t1, t2), axis=1)
            tmax = np.nanmin(np.maximum(t1, t2), axis=1)
            ok = (tmax >= tmin) & (tmin > 0) & (tmin < dist)
            dist[ok], body[ok], mat[ok] = tmin[ok], name, mname
        far = dist > max_range
        dist[far], body[far], mat[far] = np.inf, "", ""
        return dist, body, mat

    def render(self, cam):
        h, w = cam["height"], cam["width"]
        img = np.zeros((h, w, 3), dtype=np.uint8)
        img[:, :, 0] = int(self.time * 50) % 256
        return img

    def state_bytes(self):
        vals = [self.time, self.x, self.y, self.z, self.yaw, self.v, self.wz]
        vals += [self.w[n] for n in C.WHEELS] + [self.ang[n] for n in C.WHEELS]
        for name in sorted(self._free):
            vals += self._free[name][0]
        return struct.pack(f"<{len(vals)}d", *vals)

    def settings(self):
        return {"engine": self.ENGINE, "variant": self.variant, "dt": self.dt,
                "contact": "kinematic footprint vs boxes", "climb_m": CLIMB_M,
                "servo": "implicit velocity servo, then the torque clamp",
                "armature": self.P["rover"]["wheel"]["motor_armature"],
                "armature_on": list(self.driven)}

    def close(self):
        pass
