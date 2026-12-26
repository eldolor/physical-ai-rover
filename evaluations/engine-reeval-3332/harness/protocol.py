# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.332.R1 (harness 3.338.B): the protocol, written once and run against
every engine through ADAPTER.md's API.

    <engine-python> protocol.py <engine> <test> [--variant V] [--quick] [--out FILE]
                                [--points plausible|all|subset|anchors|ID,ID,...]
                                [--plan frozen|a13]
    <engine-python> protocol.py <engine> subset [--variant V]   # amendment 13's subset file

<engine> names `<engine>/adapter_<engine>.py` (or `fake`, harness/fake_adapter.py);
<test> is one of TESTS. Each prints one JSON record (schema.json) and writes
it to --out. Untimed: no wall-clock number here is a result (3.332, "One
engine at a time for every timed number"; the timed-runs worker's timed.py
takes those). Nothing here knows which engine it drives.

The bars are 3.332's (docs/plans/ros-alignment/3.332-engine-reeval.md),
quoted where each is judged. Amendments 0-4 (3.338's file, before any run)
apply: three compliance values; 4 of 5 seeds for a J with no count of its
own; the core grid capped at 324; H3's overhang PROVISIONAL; cloth and
cable resolution as bounds; H8's high-centring at every point; G's tilt
-1.74 degrees; a compliant contact linear at the harness's k (8); H12 on a
compliant run judged on the residual depth - F_n / k with the forces in
balance (9). Amendment 13 (`--plan a13`): the scene sweep as a fixed run set
over the pivot-plausible set Pi -- anchors S1, a 16-point pair-covering
subset S committed as `subset-<variant>.json` (the `subset` command), tiers
A-D, conditions at corners plus centre, each bar's coverage and scope.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib
import itertools
import json
import math
import os
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import common as C  # noqa: E402
import scenes as S  # noqa: E402

P = C.params()
RUNS = P["runs"]
SETTLE_S = P["grid"]["settle_s"]
SAMPLE_HZ = P["rover"]["imu"]["hz"]          # E2's signals at 20 Hz
UNSTATED_SEEDS = (4, 5)                      # a J with no stated count: 4 of 5 (H1's)
CORE_AXES = ("mass", "com_x", "driven", "kv", "tau_max", "compliance")
BAND = (0.5, 1.0)                            # the pivot narrowing: 50-100 % open loop
ROVER_HALF_LEN = 0.1226                      # the nose's x (rover.collision 'nose' max)
TURNING_RAD_S = 0.3                          # 'the wheels turn' (H3's stall, H8's wedge)
NOTES: list[str] = []                        # this process's notes, into the record


# -- the engine and the sensor layer ---------------------------------------------

def load(engine: str):
    if engine == "fake":
        return importlib.import_module("fake_adapter").Sim
    sys.path.insert(0, str(C.EVAL / engine))
    return importlib.import_module(f"adapter_{engine}").Sim


def sensor_layer():
    """The sensor worker's modules, or None while they are not on this
    branch (phase 1 and the sensor checks then record why they did not run).
    R1_SENSOR_LAYER=<dir> puts another layer first (the tests' stub, which
    harness/ would otherwise shadow, in this process and its children)."""
    alt = os.environ.get("R1_SENSOR_LAYER")
    if alt and (not sys.path or sys.path[0] != alt):
        sys.path.insert(0, alt)
    try:
        return {m: importlib.import_module(m)
                for m in ("sensors", "reference", "faults", "glare", "battery")}
    except ImportError:
        return None


def adapter_hash(Sim) -> str:
    """The sha256 (12 hex) of the source of every class in the adapter's MRO
    (its base classes too) and of common.py (which maps compliance), with
    the class's name; 'nosource' when a source cannot be read, and then no
    cache is used (amendment 10: an older mapping is never reused)."""
    import inspect
    h = hashlib.sha256()
    try:
        for cls in Sim.__mro__:
            if cls is object:
                continue
            h.update(Path(inspect.getsourcefile(cls)).read_bytes())
        h.update((HERE / "common.py").read_bytes())
    except (TypeError, OSError):
        return "nosource"
    h.update(Sim.__module__.encode() + Sim.__qualname__.encode())
    return h.hexdigest()[:12]


def results_root() -> Path:
    """R1/results/, or R1_RESULTS (run_r1.py --results; the tests)."""
    return Path(os.environ.get("R1_RESULTS", C.ROUND_DIR / "results"))


# -- one run, recorded ------------------------------------------------------------

def core_id(point: dict) -> str:
    """The pivot narrowing's key: a point's core axes only (frictions and the
    board's axes are each scene's conditions, not grid axes)."""
    return C.point_id({a: point[a] for a in CORE_AXES})


class Recorder:
    """Watches every physics step: blow-ups (A1's), rigid contact depth by
    the feature it is judged on (H12), first contacts, wheel-on-body contact
    spells (H5's wrap), every step's wheel torque and speed (E8's signal),
    and E2's signals sampled at 20 Hz."""

    def __init__(self, sim, scene, point=None):
        self.sim, self.scene = sim, scene
        # amendment 9: on a compliant run each contact is judged on its
        # residual, depth - F_n / k, with the harness's k (common.contact_k)
        self.kc = C.contact_k(P, point) if point is not None else None
        self.mass = point["mass"] if point is not None else None
        # 3.351 J4: c = 2 zeta sqrt(k m_w) per wheel, zeta the adapter's own
        # (amendment 10's drop test, implied_zeta_for), m_w the wheel's static
        # share of the mass; no recorded zeta, no damping credit
        self.zeta = implied_zeta_for(sim, point) if self.kc else None
        self.c_damp = ({n: 2.0 * self.zeta * math.sqrt(self.kc * f / P["gravity"])
                        for n, f in C.wheel_shares(P, point).items()}
                       if self.kc and self.zeta is not None else {})
        self.hist: dict[tuple, list] = {}          # (part, body) -> [(t, depth)] over RATE_WINDOW_S
        # J5's moving samples: each surface's friction (the tyre's pair coefficient)
        self.point = point
        self.mu = {b.name: float(b.material.friction) for b in scene.bodies
                   if getattr(b, "material", None) is not None}
        self.mu["floor"] = max([float(scene.floor.friction)]
                               + [float(p.material.friction) for p in scene.patches])
        self.mu_max = max(self.mu.values())
        self.fric_vert = 0.0                       # this step: sum mu F_n sqrt(1 - n_z^2)
        self.balance_moving_worst = 0.0            # J5: worst excess over the widened tolerance
        self.balance_moving_n = 0
        # 3.351 J5b (awaiting the second opinion): the balance as momentum over
        # each sample interval, integral F_z dt against m (g T + dv_z of the CoM)
        # (the orchestrator's second opinion, 17:54Z 12-06: every interval)
        self.imp_fz = 0.0                          # this interval: integral of sum F_n n_z dt
        self.imp_fric = 0.0                        # integral of sum mu F_n sqrt(1 - n_z^2) dt
        self.imp_t = 0.0
        self.imp_vertical = True                   # every step of it near-vertical with contacts
        self.imp_finite = True                     # every contact of it finite
        self.imp_vz0 = None                        # the CoM's vz at the interval's start
        self.imp_fmin, self.imp_fmax, self.imp_touch = math.inf, -math.inf, True
        self.balance_imp_worst = 0.0
        self.balance_imp_n = 0
        self.balance_imp_tilted = 0                # of them, with a step off near-vertical
        self.balance_imp_dropped: dict[str, int] = {}
        # the 1 ms chatter (the second opinion's finding (3)): per interval with
        # contacts on every step, (max - min) of the per-step vertical force / m g
        self.swing_n = 0
        self.swing_max = 0.0
        self.swing_sum = 0.0
        self.swing_over10 = 0
        self.spell_f: dict[tuple, float] = {}      # (part, body) -> largest F_patch this spell (J4)
        self.judged_a9: dict[str, float] = {}      # the same judged depth under amendment 9 alone
        self.wheel_floor_judged_a9 = 0.0
        self.balance_worst_a9 = 0.0                # amendment 9's balance before J5 (any quiet sample)
        self.balance_n_a9 = 0
        self.fn_floor = 0.0                        # this step: sum of F_n on the floor (3.351 J1)
        self.ch = None                             # this step's chassis()
        self.judged: dict[str, float] = {}         # body -> deepest judged depth (residual or total)
        self.worst: dict[str, dict] = {}           # body -> that contact's depth, F_n, k, residual
        self.wheel_floor_judged = 0.0
        self.fz = 0.0                              # this step's vertical contact force on the Rover
        self.vertical_only = True                  # this step's contacts all near-vertical
        self.fh: dict[str, np.ndarray] = {}        # this step: static body -> horizontal F_n * n
        self.touch_moving = False                  # this step touches a free/kinematic/deformable body
        self.contacts_finite = True                # every contact's depth, force and normal finite
        self.n_contacts = 0
        # amendment 11: stalled against a static obstacle, the vector sum of
        # the horizontal F_n * n on it <= 1.1 n_driven tau_max / r + m |a_h|
        # (the point's tau_max and the harness's r, never the engine's torque)
        self.push_cap = (len(C.driven_wheels(point)) * point["tau_max"]
                         / P["rover"]["wheel"]["radius"]) if point is not None else None
        self.static_names = {b.name for b in scene.bodies if b.kind in ("static", "soft")}
        self.push_applicable = False               # a static obstacle touched after settling
        self.push_worst = 0.0                      # worst norm / bound
        self.push_worst_detail = None
        self.push_n = 0
        self.balance_worst = 0.0                   # worst |sum F_n,z - m a| / m a, quasi-static
        self.balance_n = 0
        self.every = max(1, int(round((1.0 / SAMPLE_HZ) / sim.dt)))
        self.k = 0
        self.blowup = False
        self.depth: dict[str, float] = {}          # body -> deepest rigid contact (m)
        self.wheel_floor = 0.0
        self.first: dict[str, tuple] = {}          # body -> (t, rover part)
        self.spell: dict[tuple, float] = {}        # (wheel, body) -> current spell start
        self.longest: dict[tuple, float] = {}      # (wheel, body) -> longest spell (s)
        self.torque_ok = True
        self.samples: list[dict] = []
        self.signals_ok = True
        self.resting: set = set()                  # (wheel, body): a wheel on top of a body (H3)
        self.names = {b.name for b in scene.bodies}

    def __call__(self, sim) -> None:
        self.k += 1
        ch = self.ch = sim.chassis()
        if C.blown(ch, P):
            self.blowup = True
        wh = sim.wheels()
        if not all(math.isfinite(w["torque"]) and math.isfinite(w["speed"]) for w in wh.values()):
            self.torque_ok = False
        t = sim.time
        touching = set()
        self.fz = 0.0
        self.fh = {}
        self.touch_moving = False
        self.n_contacts = 0
        self.vertical_only = True                  # every Rover contact's normal near vertical
        self.fn_floor = 0.0
        self.fric_vert = 0.0
        self.step_finite = True
        pairs: dict = {}                           # (part, body) -> [max depth, sum F_n, normal]
        wheel_cs: dict = {}                        # wheel -> [(normal into the Rover, F_n)] (J4)
        for c in sim.contacts():
            a, b = c["a"], c["b"]
            nz = float(c["normal"][2])              # from b into a
            nvec = c["normal"]
            if not a.startswith("rover/"):
                a, b, nz = b, a, -nz
                nvec = tuple(-float(v) for v in nvec)
            if not a.startswith("rover/") or b.startswith("rover/"):
                continue
            part = a[len("rover/"):]
            if b not in self.first:
                self.first[b] = (t, part)
            self.n_contacts += 1
            if part in C.WHEELS:                   # the spell and the resting record first
                touching.add((part, b))
                if b != "floor" and nz >= 0.7:
                    self.resting.add((part, b))
            fn = float(c["force"])
            if not all(math.isfinite(v) for v in (fn, float(c["depth"]), *map(float, c["normal"]))):
                self.contacts_finite = False       # NaN would pass max() and the balance silently
                self.step_finite = False
                continue
            self.fz += fn * nz                     # oriented: a push down counts against
            self.fric_vert += self.mu.get(b, self.mu_max) * abs(fn) * math.sqrt(max(0.0, 1.0 - nz * nz))
            if b == "floor":
                self.fn_floor += fn
            if part in C.WHEELS:
                wheel_cs.setdefault(part, []).append((nvec, fn))
            if b in self.static_names:
                sgn = 1.0 if c["a"] == a else -1.0     # orient the normal into the Rover
                self.fh[b] = self.fh.get(b, np.zeros(2)) + sgn * fn * np.array(
                    [float(c["normal"][0]), float(c["normal"][1])])
                if t >= SETTLE_S and abs(nz) < 0.7:   # against it, not standing on it
                    self.push_applicable = True
            elif b != "floor":
                self.touch_moving = True
            if abs(nz) < 0.95:
                self.vertical_only = False
            if c["rigid"]:
                # an engine may split one pair into several points: the pair's
                # load is their sum, its depth the deepest
                pr_ = pairs.setdefault((part, b), [0.0, 0.0, nvec])
                if float(c["depth"]) >= pr_[0]:
                    pr_[0], pr_[2] = float(c["depth"]), nvec
                pr_[1] += fn
        axle = C.quat_to_mat(ch["quat"])[:, 1] if self.kc else None
        for key_ in [k_ for k_ in self.hist if k_ not in pairs]:
            del self.hist[key_]                    # the pair let go: its spell ends
            self.spell_f.pop(key_, None)
        for (part, b), (d, fn, nv) in pairs.items():
            # amendment 9 as R1 judged it: on a compliant run the residual
            # max(0, d - F_n / k) on every contact; rigid: d. The judged depth
            # is 3.351's (J2: a rigid chassis raw; J4: a wheel's patch)
            j9 = max(0.0, d - fn / self.kc) if self.kc else d
            j, how = self._judge_j4(part, b, d, fn, nv, wheel_cs, axle, sim.time)
            if part in C.WHEELS and b == "floor":
                key = "floor"
                self.wheel_floor = max(self.wheel_floor, d)
                self.wheel_floor_judged = max(self.wheel_floor_judged, j)
                self.wheel_floor_judged_a9 = max(self.wheel_floor_judged_a9, j9)
            elif b in self.names:
                key = b
                self.depth[b] = max(self.depth.get(b, 0.0), d)
            else:
                continue                           # the chassis on the floor: not a wheel-floor contact
            self.judged_a9[key] = max(self.judged_a9.get(key, 0.0), j9)
            if j >= self.judged.get(key, -1.0):
                self.judged[key] = j
                self.worst[key] = {"part": part,
                                   "part_kind": "wheel" if part in C.WHEELS else "chassis",
                                   "depth_mm": d * 1000, "force_n": fn,
                                   "k_n_per_m": self.kc, "residual_mm": j * 1000,
                                   "a9_residual_mm": j9 * 1000, "t": sim.time, **how}
        for key in list(self.spell):
            if key not in touching:
                self.longest[key] = max(self.longest.get(key, 0.0), t - self.spell.pop(key))
        for key in touching:
            self.spell.setdefault(key, t)
        self.imp_fz += self.fz * sim.dt
        self.imp_fric += self.fric_vert * sim.dt
        self.imp_t += sim.dt
        self.imp_vertical &= self.vertical_only and self.n_contacts > 0
        self.imp_finite &= self.step_finite
        self.imp_touch &= self.n_contacts > 0
        self.imp_fmin, self.imp_fmax = min(self.imp_fmin, self.fz), max(self.imp_fmax, self.fz)
        if self.k % self.every == 0:
            self.sample(sim, ch, wh)

    def _judge_j4(self, part, b, d, fn, nv, wheel_cs, axle, t) -> tuple[float, dict]:
        """3.351 J2/J4: one rigid pair's judged depth and how it was judged.
        Rigid run: the raw depth. Compliant run: a chassis contact raw when
        the adapter declares RIGID_CHASSIS (J2), else amendment 9's residual;
        a wheel contact whose normal is consistent with the wheel (|n . axle|
        <= 0.5) and within the hard bound d <= feature + F_spell / k:
        d - min(F_patch + c max(0, -dd/dt), F_spell) / k, F_patch the wheel's
        F_n over its contacts within 30 degrees of this normal, F_spell the
        largest F_patch since the pair last touched, dd/dt the secant over
        the last 2 ms (none sooner: no damping credit), c from the adapter's
        implied zeta; any other wheel contact amendment 9's d - F_n / k."""
        key = (part, b)
        h = self.hist.setdefault(key, [])
        h.append((t, d))
        while len(h) > 1 and h[1][0] <= t - RATE_WINDOW_S:
            h.pop(0)                               # keep one sample at or before the window
        if not self.kc:
            return d, {"judged_by": "raw (rigid run)"}
        if part not in C.WHEELS:
            if getattr(self.sim, "RIGID_CHASSIS", False):
                return d, {"judged_by": "raw (chassis, J2)"}
            # an adapter that still makes its chassis compliant (before J2):
            # amendment 9's residual, so its chassis is not judged rigid unfairly
            return max(0.0, d - fn / self.kc), {"judged_by": "a9 (chassis; adapter predates J2)"}
        a9 = max(0.0, d - fn / self.kc)
        n = np.asarray(nv, dtype=float)
        nn = float(np.linalg.norm(n))
        f_patch = fn
        if nn > 0:
            n = n / nn
            f_patch = sum(f for m_, f in wheel_cs.get(part, ())
                          if float(np.dot(n, np.asarray(m_, dtype=float))) >= COS_PATCH * float(
                              np.linalg.norm(m_)))
            f_patch = max(f_patch, fn)
        f_spell = self.spell_f[key] = max(self.spell_f.get(key, 0.0), f_patch)
        if nn == 0 or abs(float(np.dot(n, axle))) > AXLE_COS:
            return a9, {"judged_by": "a9 (normal not the wheel's)"}
        feature = WHEEL_FLOOR_FEATURE if b == "floor" else (
            self.scene.body(b).feature_m if b in self.names else WHEEL_FLOOR_FEATURE)
        if d > feature + f_spell / self.kc:
            return a9, {"judged_by": "a9 (over the hard bound d <= feature + F_spell / k)",
                        "f_spell_n": f_spell}
        t0, d0 = h[0]
        rate = (d - d0) / (t - t0) if t - t0 >= RATE_WINDOW_S - 1e-9 else None
        credit = (self.c_damp[part] * max(0.0, -rate)) if (rate is not None and self.c_damp) else 0.0
        delta = min(f_patch + credit, f_spell) / self.kc
        return max(0.0, d - delta), {"judged_by": "J4", "f_patch_n": f_patch,
                                     "f_spell_n": f_spell, "rate_m_s": rate, "zeta": self.zeta,
                                     "damping_credit_n": min(credit, max(0.0, f_spell - f_patch))}

    def sample(self, sim, ch, wh) -> None:
        imu = sim.imu()
        # amendment 9's balance: quasi-static (no vertical motion, no pitch
        # or roll rate), the contacts' vertical force must carry m (g + a_z),
        # read as the IMU's specific force
        # only level samples whose contacts all have near-vertical normals:
        # on a slope or against an edge, friction (which contacts() does not
        # report) carries vertical load
        # skip the first SETTLE_S (the drop onto the wheels) and airborne
        # samples (no contact force, or specific force under half of g)
        level = (self.mass and abs(ch["vz"]) < 0.005
                 and abs(ch["wx"]) < 0.05 and abs(ch["wy"]) < 0.05
                 and abs(ch["roll"]) < math.radians(2.0) and abs(ch["pitch"]) < math.radians(2.0))
        quiet = level and sim.time >= SETTLE_S
        target = self.mass * float(imu["acc"][2]) if self.mass else 0.0
        # (a zero contact force on a Rover that has contacts is a sample: it fails)
        evaluable = (self.vertical_only and self.n_contacts > 0
                     and target > 0.5 * self.mass * P["gravity"]) if self.mass else False
        err = abs(self.fz - target) / target if evaluable else None
        if quiet and evaluable:                    # amendment 9 as R1 judged it (recorded)
            self.balance_n_a9 += 1
            self.balance_worst_a9 = max(self.balance_worst_a9, err)
        # 3.351 J5: at rest too (amendment 11's stall thresholds and the yaw
        # rate), from the settle's second half: friction's vertical part,
        # which contacts() does not report, is then nil
        at_rest = (level and sim.time >= SETTLE_S / 2.0
                   and math.hypot(ch["vx"], ch["vy"]) < 0.005 and abs(ch["wz"]) < 0.05
                   and all(abs(w["speed"]) < 0.05 for w in wh.values()))
        # J5b: Newton over the interval since the last sample (one step's force
        # can alias a solver's periodic per-step swing; the impulse cannot)
        # Every interval is judged (momentum holds moving, at rest or airborne);
        # a step off near-vertical widens the tolerance by friction's possible
        # vertical part, the integrated cone bound (contacts() reports F_n only)
        vz_com = float(com_velocity(ch, self.point)[2]) if self.mass else 0.0
        if self.mass and self.imp_t > 0:
            mgT = self.mass * P["gravity"] * self.imp_t
            why = ("first interval (no start velocity)" if self.imp_vz0 is None else
                   "a non-finite contact" if not self.imp_finite else None)
            if why:
                self.balance_imp_dropped[why] = self.balance_imp_dropped.get(why, 0) + 1
            else:
                want = self.mass * (P["gravity"] * self.imp_t + vz_com - self.imp_vz0)
                allow = 0.0 if self.imp_vertical else self.imp_fric
                self.balance_imp_n += 1
                self.balance_imp_tilted += not self.imp_vertical
                self.balance_imp_worst = max(self.balance_imp_worst,
                                             max(0.0, abs(self.imp_fz - want) - allow) / mgT)
            if self.imp_touch:
                sw = (self.imp_fmax - self.imp_fmin) / (self.mass * P["gravity"])
                self.swing_n += 1
                self.swing_sum += sw
                self.swing_max = max(self.swing_max, sw)
                self.swing_over10 += sw > 0.10
        self.imp_vz0, self.imp_fz, self.imp_fric, self.imp_t = vz_com, 0.0, 0.0, 0.0
        self.imp_vertical, self.imp_finite, self.imp_touch = True, True, True
        self.imp_fmin, self.imp_fmax = math.inf, -math.inf
        if at_rest and evaluable:
            self.balance_n += 1
            self.balance_worst = max(self.balance_worst, err)
        elif quiet and evaluable:
            # J5 (second opinion): a moving sample too, its tolerance widened
            # only by friction's possible vertical part (the cone bound)
            tol = BALANCE_TOL * target + self.fric_vert
            self.balance_moving_n += 1
            self.balance_moving_worst = max(self.balance_moving_worst,
                                            (abs(self.fz - target) - tol) / target)
        # amendment 11: level, stalled (|v| < 5 mm/s, every wheel under
        # 0.05 rad/s, |a_x|, |a_y| < 0.2 m/s^2), against static obstacles only
        ax, ay = float(imu["acc"][0]), float(imu["acc"][1])
        if (quiet and self.push_cap and self.fh and not self.touch_moving
                and math.hypot(ch["vx"], ch["vy"]) < 0.005
                and all(abs(w["speed"]) < 0.05 for w in wh.values())
                and abs(ax) < 0.2 and abs(ay) < 0.2):
            self.push_n += 1
            bound = PUSH_MARGIN * self.push_cap + self.mass * math.hypot(ax, ay)
            for body, f in self.fh.items():
                ratio = float(np.hypot(*f)) / bound
                if ratio > self.push_worst:
                    self.push_worst = ratio
                    self.push_worst_detail = {"body": body, "norm_n": float(np.hypot(*f)),
                                              "bound_n": bound, "t": sim.time}
        row = {"t": sim.time, **{k: ch[k] for k in ("x", "y", "z", "roll", "pitch", "yaw",
                                                     "vx", "vy", "wz")},
               "acc": tuple(imu["acc"]), "gyro": tuple(imu["gyro"]),
               "angle": {n: wh[n]["angle"] for n in C.WHEELS},
               "speed": {n: wh[n]["speed"] for n in C.WHEELS},
               "torque": {n: wh[n]["torque"] for n in C.WHEELS},
               "normal": {n: wh[n]["normal"] for n in C.WHEELS}}
        flat = [row[k] for k in ("x", "y", "z", "roll", "pitch", "yaw")] + list(row["acc"]) \
            + list(row["gyro"]) + [v for k in ("angle", "speed", "torque", "normal")
                                   for v in row[k].values()]
        if not all(isinstance(v, (int, float, np.floating)) and math.isfinite(v) for v in flat):
            self.signals_ok = False
        self.samples.append(row)

    def longest_now(self, t: float) -> dict:
        """Each (wheel, body) pair's longest spell so far, the open ones
        counted up to t (H5's wrap, still wrapped when the run ends)."""
        out = dict(self.longest)
        for key, t0 in self.spell.items():
            out[key] = max(out.get(key, 0.0), t - t0)
        return out

    def close_spells(self, t: float) -> None:
        for key, t0 in self.spell.items():
            self.longest[key] = max(self.longest.get(key, 0.0), t - t0)
        self.spell = {k: t for k in self.spell}


class Run:
    """One simulated run: the Sim, its recorder and, with `rig`, the sensor
    layer stepped beside it."""

    def __init__(self, Sim, scene, point, variant, seed, *, pose=None, rig=None, render=False):
        self.scene, self.point, self.seed = scene, point, seed
        pose = pose if pose is not None else C.seed_pose(seed, *scene.start, P=P)
        self.sim = Sim(P, scene, point, variant=variant, pose=pose, seed=seed, render=render)
        self.rec = Recorder(self.sim, scene, point)
        self.rig = rig
        self.r = P["rover"]["wheel"]["radius"]
        self.shares0 = None

    def step(self, n: int = 1, watch=None) -> None:
        for _ in range(n):
            self.sim.step(1)
            if self.rig is not None:
                self.rig.on_step(self.sim)
            self.rec(self.sim)
            if watch is not None and watch(self) is False:
                return

    def run_for(self, seconds: float, watch=None) -> None:
        n = max(1, int(round(seconds / self.sim.dt)))
        for _ in range(n):
            self.sim.step(1)
            if self.rig is not None:
                self.rig.on_step(self.sim)
            self.rec(self.sim)
            if watch is not None and watch(self) is False:
                return

    def drive(self, v: float, w: float = 0.0) -> None:
        self.sim.set_wheels(*C.wheel_speeds(P, v, w))

    def settle(self, seconds: float = SETTLE_S) -> None:
        self.drive(0.0)
        self.run_for(seconds)

    def shares(self) -> dict:
        """Each wheel's normal force now: its 'share' (H8), read after settling."""
        return {n: w["normal"] for n, w in self.sim.wheels().items()}

    def close(self) -> None:
        self.rec.close_spells(self.sim.time)
        self.sim.close()


# -- metrics over the 20 Hz samples ------------------------------------------------

def _along(rows, heading: float) -> np.ndarray:
    u = np.array([math.cos(heading), math.sin(heading)])
    return np.array([[r["x"], r["y"]] for r in rows]) @ u


def rim_travel(rows, driven) -> float:
    """Mean driven-wheel rim travel between the first and last sample (m)."""
    r = P["rover"]["wheel"]["radius"]
    if len(rows) < 2:
        return 0.0
    return float(np.mean([abs(rows[-1]["angle"][n] - rows[0]["angle"][n]) for n in driven]) * r)


def body_travel(rows) -> float:
    if len(rows) < 2:
        return 0.0
    return math.hypot(rows[-1]["x"] - rows[0]["x"], rows[-1]["y"] - rows[0]["y"])


def slip(rows, driven) -> float | None:
    """1 - body travel / wheel rim travel (3.332's slip: wheel travel against body travel)."""
    rim = rim_travel(rows, driven)
    return None if rim <= 1e-6 else 1.0 - body_travel(rows) / rim


def window(rows, t0: float, t1: float) -> list:
    return [r for r in rows if t0 <= r["t"] <= t1]


def nose_up_deg(rows) -> float:
    """Peak nose-up pitch (deg). Z-Y-X pitch is positive nose DOWN."""
    return max((-math.degrees(r["pitch"]) for r in rows), default=0.0)


def stalled(rows, driven, span_s: float, move_m: float) -> tuple[bool, float | None]:
    """A window of span_s in which the body strays under move_m from where
    the window began while the driven wheels turn (mean |speed| over
    TURNING_RAD_S): the stall (H3) or the wedge (H8). Returns (found, the
    first such window's start time)."""
    t = np.array([r["t"] for r in rows])
    for i, r0 in enumerate(rows):
        j = int(np.searchsorted(t, r0["t"] + span_s - 1e-9))
        if j >= len(rows):
            break
        w = rows[i:j + 1]
        # turning: the driven wheels at over 0.3 rad/s (1.2 cm/s at the rim),
        # under every commanded speed (0.03 m/s is 0.75 rad/s)
        turning = float(np.mean([abs(x["speed"][n]) for x in w for n in driven])) > TURNING_RAD_S
        stray = max(math.hypot(x["x"] - r0["x"], x["y"] - r0["y"]) for x in w)
        if turning and stray < move_m:
            return True, r0["t"]
    return False, None


BALANCE_TOL = 0.10        # amendment 9: contact forces carry m (g + a_z) within 10 %
COS_PATCH = math.cos(math.radians(30.0))   # 3.351 J4: contacts in one patch of the tyre
AXLE_COS = 0.5            # 3.351 J4: |n . axle| at most this for a tread contact
RATE_WINDOW_S = 0.002     # 3.351 J4 (second opinion): dd/dt, the secant over the last 2 ms
WHEEL_FLOOR_FEATURE = 0.0     # 3.351 J4's hard bound on bare floor: no feature (F_spell / k is the tyre's)
_ZETA: dict = {}


def implied_zeta_for(sim, point) -> float | None:
    """3.351 J4 (second opinion): the adapter's own damping ratio, the
    implied zeta amendment 10's drop test recorded for this point in the
    engine's pivot record (`metrics.drop.implied_zeta`), keyed by the
    point's compliance, mass, com_x and driven wheels (the drop's inputs);
    the lowest when two disagree. A Sim may carry `drop_zeta` itself (the
    tests). None: no record, so no damping credit."""
    z = getattr(sim, "drop_zeta", None)
    if z is not None or point is None:
        return z
    eng, var = getattr(sim, "ENGINE", None), getattr(sim, "variant", None)
    if not eng or not var:
        return None
    f = results_root() / eng / f"pivot-{var}.json"
    try:
        raw = f.read_bytes()
    except OSError:
        return None
    # Keyed by the content, never the file's stamp (3.385.E fix11): two writes
    # inside one coarse kernel timestamp tick share an st_mtime_ns (the board's
    # 6.8 kernel), and the second was never read. The record is small and read
    # once per Recorder.
    stamp = (str(f), hashlib.sha256(raw).hexdigest())
    if _ZETA.get((eng, var), (None,))[0] != stamp:   # re-read a new or rewritten record
        table: dict = {}
        try:
            doc = json.loads(raw.decode())
        except (UnicodeDecodeError, ValueError):
            doc = {}
        pts = {p["id"]: p["point"] for p in doc.get("points", [])}
        for r in doc.get("runs", []):
            dr = (r.get("metrics") or {}).get("drop") or {}
            p = pts.get(r.get("point_id"))
            if p is not None and isinstance(dr.get("implied_zeta"), (int, float)):
                k = (p.get("compliance"), p.get("mass"), p.get("com_x"), p.get("driven"))
                table[k] = min(table.get(k, math.inf), float(dr["implied_zeta"]))
        _ZETA[(eng, var)] = (stamp, table)
    return _ZETA[(eng, var)][1].get((point.get("compliance"), point.get("mass"),
                                  point.get("com_x"), point.get("driven")))
PUSH_MARGIN = 1.1         # amendment 11: pre-declared, written before any push value was read


def h12_depth(rec: Recorder, scene, speed: float, deflection: float = 0.0) -> dict:
    """H12's rigid contact depth for one run: against each body's feature,
    under a quarter at rest and rolling at 0.03 m/s (1 mm cap on the edge
    scenes' edges), under half in impacts (faster runs); wheel-floor under
    3 mm (judgement, as 3.332 says). Amendment 9: on a compliant run each
    contact is judged on its residual, max(0, depth - F_n / k), k the
    harness's (rigid runs: the total), and the run fails unless its
    quasi-static contact forces carry m (g + a_z) within 10 %. The total,
    F_n, k and the residual of each body's worst contact are recorded;
    `deflection` (the adapter's measured static sink) is recorded only.
    3.351 (amendments J2, J4, J5; the section file has the evidence): a
    chassis contact is judged raw (the chassis is rigid); a wheel contact
    consistent with the wheel on d - min(F_patch + c max(0, -dd/dt),
    F_spell) / k (Recorder._judge_j4); the balance on samples at rest. The
    same run judged by amendment 9 alone is kept under "a9"."""
    rest = speed <= 0.03 + 1e-9
    worst, ok, ok9 = {}, True, True
    for name, d in rec.depth.items():
        f = scene.body(name).feature_m
        lim = f / 4.0 if rest else f / 2.0
        if rest and _edge_body(scene, name):
            lim = min(lim, 0.001)
        j = rec.judged.get(name, d)
        j9 = rec.judged_a9.get(name, d)
        worst[name] = {"depth_mm": d * 1000, "judged_mm": j * 1000, "limit_mm": lim * 1000,
                       "contact": rec.worst.get(name), "pass": j < lim,
                       "a9_judged_mm": j9 * 1000, "a9_pass": j9 < lim}
        ok &= j < lim
        ok9 &= j9 < lim
    wf = rec.wheel_floor_judged < 0.003
    wf9 = rec.wheel_floor_judged_a9 < 0.003
    ok &= rec.contacts_finite                  # a non-finite depth or force fails H12
    ok9 &= rec.contacts_finite
    balance = push = balance9 = None
    unverified, unverified9, unverified_b = [], [], []
    okb = ok                                   # J5b's verdict: the same, the impulse balance instead
    if rec.kc:
        # amendment 11: zero evaluable samples leave H12 'unverified', never a pass
        # (3.351 J5: the balance's samples at rest; amendment 9's as R1 took them recorded)
        balance = {"pass": (rec.balance_worst <= BALANCE_TOL) if rec.balance_n else None,
                   "worst_error": rec.balance_worst, "samples": rec.balance_n,
                   "rule": "3.351 J5: at rest, from the settle's second half"}
        balance["moving"] = {"pass": (rec.balance_moving_worst <= 0.0) if rec.balance_moving_n
                             else None, "samples": rec.balance_moving_n,
                             "worst_excess_over_tolerance": rec.balance_moving_worst,
                             "rule": "3.351 J5: 10 % + sum mu F_n sqrt(1 - n_z^2)"}
        balance["impulse"] = {"pass": (rec.balance_imp_worst <= BALANCE_TOL) if rec.balance_imp_n
                              else None, "samples": rec.balance_imp_n,
                              "tilted": rec.balance_imp_tilted,
                              "dropped": dict(rec.balance_imp_dropped),
                              "worst_error": rec.balance_imp_worst,
                              "rule": "3.351 J5b (the gate): every 20 Hz interval, |integral F_n n_z "
                                      "dt - m (g T + dv_z)| <= 10 % of m g T, widened on a tilted "
                                      "interval by integral sum mu F_n sqrt(1 - n_z^2) dt"}
        balance9 = {"pass": (rec.balance_worst_a9 <= BALANCE_TOL) if rec.balance_n_a9 else None,
                    "worst_error": rec.balance_worst_a9, "samples": rec.balance_n_a9}
        if balance["pass"] is None:
            unverified.append("no evaluable sample for amendment 9's vertical balance")
        if balance9["pass"] is None:
            unverified9.append("no evaluable sample for amendment 9's vertical balance")
        if balance["impulse"]["pass"] is None:
            unverified_b.append("no evaluable interval for J5b's impulse balance")
        okb &= balance["impulse"]["pass"] is not False
        ok &= balance["pass"] is not False and balance["moving"]["pass"] is not False
        ok9 &= balance9["pass"] is not False
        push = {"applicable": rec.push_applicable, "samples": rec.push_n,
                "cap_n": rec.push_cap, "worst_ratio": rec.push_worst,
                "worst": rec.push_worst_detail,
                "pass": ((rec.push_worst <= 1.0) if rec.push_n else None)
                if rec.push_applicable else True}
        if push["pass"] is None:
            unverified.append("a static obstacle touched, but no evaluable stalled sample for "
                              "amendment 11's push bound")
            unverified9.append(unverified[-1])
            unverified_b.append(unverified[-1])
        ok &= push["pass"] is not False
        ok9 &= push["pass"] is not False
        okb &= push["pass"] is not False
    return {"bodies": worst, "wheel_floor_mm": rec.wheel_floor * 1000,
            # 3.351: the same run judged by R1's rules (amendment 9 alone), for before/after
            "a9": {"pass": (False if not (ok9 and wf9) else (None if unverified9 else True)),
                   "wheel_floor_judged_mm": rec.wheel_floor_judged_a9 * 1000,
                   "wheel_floor_pass": wf9, "balance": balance9, "unverified": unverified9},
            "wheel_floor_judged_mm": rec.wheel_floor_judged * 1000,
            "wheel_floor_contact": rec.worst.get("floor"), "wheel_floor_pass": wf,
            "compliant_k_n_per_m": rec.kc, "balance": balance, "zeta": rec.zeta,
            "contacts_finite": rec.contacts_finite,
            # the gate's reasons (J5b's), J5's beside them (the reason text named
            # J5's at-rest sample on runs J5b judged: the code review, 12-06)
            "push_bound": push, "unverified": unverified_b, "unverified_j5": unverified,
            # False on any failure; None ('unverified') when nothing failed but
            # a check had no evaluable sample; True otherwise
            # the gate (the orchestrator, 17:54Z 12-06): J5b's impulse balance in
            # place of J5's at-rest and moving checks; J5's verdict kept beside it
            "pass": (False if not (okb and wf) else (None if unverified_b else True)),
            "pass_j5b": (False if not (okb and wf) else (None if unverified_b else True)),
            "pass_j5": (False if not (ok and wf) else (None if unverified else True)),
            # the per-step chatter, on every run (rigid too): a finding, never a verdict
            "force_swing": {"intervals": rec.swing_n, "max_over_mg": rec.swing_max,
                            "mean_over_mg": rec.swing_sum / rec.swing_n if rec.swing_n else None,
                            "intervals_over_10pct": rec.swing_over10,
                            "what": "per 20 Hz interval with contacts on every step, (max - min) of "
                                    "the per-step vertical contact force over m g"},
            "static_deflection_mm": deflection * 1000,
            # which of 3.332's H12 clauses judged this run (the orchestrator, 12-05)
            "clause": ("at rest and rolling at 0.03 m/s: under a quarter of the feature, "
                       "never over 1 mm on the edge scenes" if rest else
                       "in impacts: under half the feature's height"),
            "max_mm": max([v["depth_mm"] for v in worst.values()] + [rec.wheel_floor * 1000]),
            "max_beyond_mm": max([v["judged_mm"] for v in worst.values()]
                                 + [rec.wheel_floor_judged * 1000])}


def _edge_body(scene, name: str) -> bool:
    """3.332: 'the Rover's edge scenes (H1, H3's board edge, H8's spoke)'."""
    if scene.name == "H1":
        return True
    if scene.name == "H3":
        return name == "board"
    if scene.name == "H8":
        return name.startswith("spoke") or name == "hub"
    return False


def _feature_x(scene) -> float:
    """Along the run's line, where the scene's hurdle starts (for durations)."""
    return float(scene.target[0])


# -- the phases ----------------------------------------------------------------

STOP_M = 0.20       # phase 1's avoidance: stop when a sensor sees something this close ahead


def ahead_m(reading: dict, scene) -> float:
    """The nearest thing ahead of the nose in the Rover's corridor from the
    fused sensors: the scan's rays within the body's half width ahead, the
    floor band's ranged zones, and the camera stand-in's floor points."""
    best = math.inf
    scan = reading.get("scan") or {}
    rng = np.asarray(scan.get("ranges", []), dtype=float)
    if rng.size:
        a = np.arange(rng.size) * (2 * math.pi / rng.size)
        fin = np.isfinite(rng)
        r0 = np.where(fin, rng, 0.0)
        y, x = r0 * np.sin(a), r0 * np.cos(a)
        m = fin & (x > 0) & (np.abs(y) < 0.13)
        if m.any():
            best = min(best, float(x[m].min()) - (ROVER_HALF_LEN - P["rover"]["lidar"]["pos"][0]))
    band = reading.get("band") or {}
    # robot/oakd_depth.py's floor band: zones with a distance_cm and a
    # bearing_deg (clockwise-positive) from the lens at origin_x_cm
    ox = band.get("origin_x_cm", 0.0) / 100.0
    for z in band.get("zones", []):
        if z.get("distance_cm") is not None and z.get("bearing_deg") is not None:
            r, b = z["distance_cm"] / 100.0, math.radians(z["bearing_deg"])
            if abs(r * math.sin(b)) < 0.13:
                best = min(best, ox + r * math.cos(b) - ROVER_HALF_LEN)
    for o in (reading.get("camera") or {}).get("objects", []):
        fp = o.get("floor_point")      # body frame, from the body origin (ADAPTER.md)
        if fp is not None and fp[0] > 0 and abs(fp[1]) < 0.13:
            best = min(best, float(fp[0]) - ROVER_HALF_LEN)
    return best


def seen_by(reading: dict, names: set) -> dict:
    """Which hurdle bodies each sensor reports now (E1's presence)."""
    scan = set(map(str, np.asarray((reading.get("scan") or {}).get("bodies", []), dtype=object).ravel()))
    depth = set(map(str, np.asarray((reading.get("depth") or {}).get("bodies", []), dtype=object).ravel()))
    cam = {o.get("name") for o in (reading.get("camera") or {}).get("objects", [])}
    return {"scan": sorted(scan & names), "depth": sorted(depth & names), "camera": sorted(cam & names)}


def phase1(Sim, scene, point, variant, seed, speed, sl, max_s) -> dict:
    """Approach and avoid, every sensor on: drive at `speed`; stop when the
    fused sensors see something within STOP_M ahead. Records when each sensor
    first saw each hurdle and whether the Rover touched it before stopping."""
    if sl is None:
        return {"skipped": "the sensor layer (harness/sensors.py ...) is not on this branch"}
    rig = sl["sensors"].Rig(P, point, scene, faults=None, seed=seed)
    run = Run(Sim, scene, point, variant, seed, rig=rig)
    names = {b.name for b in scene.bodies if not b.name.startswith("wall")}
    first_seen: dict = {}
    state = {"stop_t": None}
    every = max(1, int(round((1.0 / SAMPLE_HZ) / run.sim.dt)))
    k = [0]

    def watch(rn):
        k[0] += 1
        if k[0] % every:
            return True
        rd = rig.read()
        for sensor, seen in seen_by(rd, names).items():
            for nm in seen:
                first_seen.setdefault(f"{sensor}:{nm}", rn.sim.time)
        if state["stop_t"] is None and ahead_m(rd, scene) < STOP_M:
            state["stop_t"] = rn.sim.time
            rn.drive(0.0)
        return True
    run.settle()
    t_go = run.sim.time
    run.drive(speed)
    run.run_for(max_s, watch)
    touched = {b: v for b, v in run.rec.first.items() if b in names and v[0] >= t_go}
    out = {"stopped": state["stop_t"] is not None, "stop_t": state["stop_t"],
           "first_seen": first_seen, "touched_before_stop": sorted(touched),
           "blowup": run.rec.blowup, "signals_ok": run.rec.signals_ok,
           "h12_depth": h12_depth(run.rec, scene, speed, float(run.sim.static_deflection))}
    run.close()
    return out


def phase2(Sim, scene, point, variant, seed, speed, mode, max_s) -> tuple:
    """Forced contact, avoidance off: drive into the hurdle (`forward`),
    drive in and pivot on it (`pivot`), or reverse into it (`reverse`).
    Returns (run, t_go) with the run still open (phase 3 follows on it)."""
    pose = C.seed_pose(seed, *scene.start, P=P)
    if mode == "reverse":
        # turned about, a body length further on, so it backs into the hurdle
        x, y, yaw = pose
        pose = (x + 2 * ROVER_HALF_LEN * math.cos(yaw), y + 2 * ROVER_HALF_LEN * math.sin(yaw),
                yaw + math.pi)
    run = Run(Sim, scene, point, variant, seed, pose=pose)
    run.settle()
    run.shares0 = run.shares()
    t_go = run.sim.time
    if mode == "forward":
        run.drive(speed)
        run.run_for(max_s)
    elif mode == "reverse":
        run.drive(-speed)
        run.run_for(max_s)
    else:
        run.drive(speed)
        names = {b.name for b in scene.bodies}

        def touch(rn):        # until the first contact made after the drive began
            return not any(b in names and t >= t_go for b, (t, _) in rn.rec.first.items())
        run.run_for(max_s, touch)
        half = P["rover"]["wheel"]["track"] / 2
        rate = RUNS["pivot"]["rim_speed"] / half
        run.drive(0.0, rate)
        run.run_for(math.radians(RUNS["pivot"]["command_deg"]) / rate)
    return run, t_go


def phase3(run) -> dict:
    """Recovery: 0.3 m of reverse along its own track at 0.1 m/s (3.248's
    retrace), commanded for the time that gives 0.3 m, then 1 s at rest.
    Freed when the body moves >= 0.25 m back (E3)."""
    rows0 = len(run.rec.samples)
    s0 = run.sim.chassis()
    heading = s0["yaw"]
    bodies0 = {b.name: run.sim.body(b.name) for b in run.scene.bodies if b.kind in ("free",)}
    run.drive(-RUNS["retrace_speed"])
    run.run_for(RUNS["retrace"] / RUNS["retrace_speed"])
    run.drive(0.0)
    run.run_for(1.0)
    s1 = run.sim.chassis()
    back = -((s1["x"] - s0["x"]) * math.cos(heading) + (s1["y"] - s0["y"]) * math.sin(heading))
    dragged = {}
    for name, b0 in bodies0.items():
        b1 = run.sim.body(name)
        dragged[name] = math.hypot(b1["x"] - b0["x"], b1["y"] - b0["y"])
    # contacts that hold the Rover: the Rover against a scene body (never the
    # floor, never Rover against Rover)
    scene_names = {b.name for b in run.scene.bodies}
    held = [c for c in run.sim.contacts() if c["force"] > 0
            and ({c["a"], c["b"]} & scene_names)
            and any(x.startswith("rover/") for x in (c["a"], c["b"]))]
    return {"back_m": back, "freed": back >= 0.25, "dragged_m": dragged,
            "holding_contacts": [{k: c[k] for k in ("a", "b", "force")} for c in held],
            "samples": len(run.rec.samples) - rows0}


# -- per-scene metrics (phase 2 forward) -------------------------------------------------

def scene_metrics(run, t_go: float, speed: float, heading: float) -> dict:
    """What every scene records from a forward run; the J and R read it."""
    sc, rows = run.scene, window(run.rec.samples, t_go, math.inf)
    driven = C.driven_wheels(run.point)
    pos = _along(rows, heading) if rows else np.zeros(1)
    m = {"travel_m": float(pos[-1] - pos[0]) if len(pos) > 1 else 0.0,
         "nose_up_deg": nose_up_deg(rows),
         "max_roll_deg": max((abs(math.degrees(r["roll"])) for r in rows), default=0.0),
         "slip": slip(rows, driven),
         "first_contact": {b: {"t": t - t_go, "part": p} for b, (t, p) in run.rec.first.items()},
         "z_end": rows[-1]["z"] if rows else None}
    if rows and run.shares0:
        m["min_normal_share"] = {n: min(r["normal"][n] for r in rows) / run.shares0[n]
                                 for n in driven if run.shares0[n] > 0}
    for b in sc.bodies:
        if b.kind in ("free", "kinematic"):
            now = run.sim.body(b.name)
            m.setdefault("bodies", {})[b.name] = {
                "moved_m": math.hypot(now["x"] - b.pos[0], now["y"] - b.pos[1]),
                "tilt_deg": math.degrees(max(abs(now["roll"] - C.quat_to_rpy(b.quat)[0]),
                                             abs(now["pitch"] - C.quat_to_rpy(b.quat)[1])))}
        if b.kind in ("cloth", "cable"):
            pts = np.asarray(run.sim.points(b.name), dtype=float)
            start = (np.asarray(b.deform["path"], dtype=float) if b.kind == "cable"
                     else np.asarray([b.pos], dtype=float))
            m.setdefault("deformables", {})[b.name] = {
                "dragged_m": float(np.linalg.norm(pts[:, :2].mean(0) - start[:, :2].mean(0))),
                "wrap_s": max([v for (w, nm), v in run.rec.longest_now(run.sim.time).items()
                               if nm == b.name],
                              default=0.0)}
    return m


def crossed_edge(rows, heading: float, edge_along: float) -> bool:
    """H1: crossed when the chassis centre is 0.2 m past the edge (A1)."""
    return bool(rows) and float(_along(rows, heading)[-1]) > edge_along + 0.2


# -- the pivot narrowing -----------------------------------------------------------

def pivot_open(Sim, point, variant, seed=0, drop=None) -> dict:
    """3.332: 'an open-loop pivot reaches 50-100 % of the command at friction
    0.7' on H0. Rims at +/-rim_speed for the time that gives command_deg by
    kinematics, then 1 s at rest; returns the fraction turned."""
    pt = dict(point, floor_friction=RUNS["pivot"]["open_loop_friction"])
    scene = S.build("H0", P, pt, {"layout": "open"})
    run = Run(Sim, scene, pt, variant, seed)
    # amendment 8: the slopes from the freshly built sim, before any drive
    slopes = None
    if C.compliant_variant(Sim, variant) and C.contact_k(P, pt) is not None:
        try:
            slopes = run.sim.contact_slopes()
        except Exception as e:         # recorded as this point's failure, never the narrowing's
            slopes = {"error": f"{type(e).__name__}: {e}"}
        if drop is None:               # amendment 10's drop, unless cached for this point
            try:
                drop = run.sim.drop_peak()
            except Exception as e:
                drop = {"error": f"{type(e).__name__}: {e}"}
    run.settle()
    half = P["rover"]["wheel"]["track"] / 2
    rate = RUNS["pivot"]["rim_speed"] / half
    cmd = math.radians(RUNS["pivot"]["command_deg"])
    acc = _YawAcc(run.sim)
    run.drive(0.0, rate)
    run.run_for(cmd / rate, acc)
    run.drive(0.0)
    run.run_for(1.0, acc)
    out = {"turned_deg": math.degrees(acc.total), "blowup": run.rec.blowup}
    if slopes is not None:
        out["slopes"] = slopes
        out["drop"] = drop
    run.close()
    return out


def pivot_closed(Sim, point, variant, friction: float, seed=0, timeout_s: float = 30.0) -> dict:
    """3.332: 'a closed-loop 90-degree pivot completes at every friction':
    the yaw rate commanded from the yaw left (rim speed capped at rim_speed)
    until within 2 degrees of 90 or timeout_s."""
    pt = dict(point, floor_friction=friction)
    scene = S.build("H0", P, pt, {"layout": "open"})
    run = Run(Sim, scene, pt, variant, seed)
    run.settle()
    half = P["rover"]["wheel"]["track"] / 2
    cap = RUNS["pivot"]["rim_speed"] / half
    goal = math.radians(RUNS["pivot"]["command_deg"])
    acc = _YawAcc(run.sim)
    done = {"t": None}
    every = max(1, int(round(0.05 / run.sim.dt)))
    k = [0]

    def ctl(rn):
        acc(rn)
        k[0] += 1
        left = goal - acc.total
        if abs(left) < math.radians(2.0):
            done["t"] = rn.sim.time
            rn.drive(0.0)
            return False
        if k[0] % every == 0:
            rn.drive(0.0, max(-cap, min(cap, 2.0 * left)))
        return True
    run.drive(0.0, cap)
    run.run_for(timeout_s, ctl)
    out = {"friction": friction, "completed": done["t"] is not None,
           "turned_deg": math.degrees(acc.total), "blowup": run.rec.blowup}
    run.close()
    return out


class _YawAcc:
    """Unwrapped yaw turned since construction (a watch)."""

    def __init__(self, sim):
        self.last = sim.chassis()["yaw"]
        self.total = 0.0

    def __call__(self, rn):
        y = rn.sim.chassis()["yaw"]
        self.total += (y - self.last + math.pi) % (2 * math.pi) - math.pi
        self.last = y
        return True


def t_pivot(Sim, variant, quick=False, compliant=True, pts=None, engine=None, **_):
    """The pivot narrowing of P, before any J (3.332, 'How P is searched')."""
    compliant = compliant and C.compliant_variant(Sim, variant)
    if pts is None and quick:
        # a smoke run: the nominal point at each motor gain (kv flips the verdict)
        pts = C.grid(P, ("kv",), compliant=compliant)
    pts = pts or C.grid(P, CORE_AXES, compliant=compliant)
    frictions = P["P"]["floor_friction"]["values"]
    points, runs = [], []
    # amendment 10: the measured drop, cached per compliance|mass|com_x (the
    # drop does not depend on the motor or the frictions)
    cache_f = results_root() / engine / f"drop-{variant}.json" if engine else None
    # keyed by the adapter's source too: a drop measured under an older
    # mapping is never reused (amendment 10)
    ckey = "|".join([variant, adapter_hash(Sim), hashlib.sha256(json.dumps(
        [P["compliance_check"], P["P"]["compliance"]], sort_keys=True).encode()).hexdigest()[:12]])
    if ckey.split("|")[1] == "nosource":
        cache_f = None             # no source to key on: measure every time
    cache = C.cal_load(cache_f, P, None, ckey) if cache_f else {}
    for pt in pts:
        key = f"{pt['compliance']}|{pt['mass']}|{pt['com_x']}"
        o = pivot_open(Sim, pt, variant, drop=cache.get(key))
        if "drop" in o and "error" not in (o["drop"] or {}):
            cache[key] = o["drop"]
            if cache_f:
                C.cal_save(cache_f, P, cache, None, ckey)
        frac = o["turned_deg"] / RUNS["pivot"]["command_deg"]
        closed = [pivot_closed(Sim, pt, variant, mu) for mu in frictions]
        ok_open = BAND[0] <= frac <= BAND[1]
        ok_closed = all(c["completed"] for c in closed)
        blow = o["blowup"] or any(c["blowup"] for c in closed)
        # amendment 8: a compliant point with missing or bad slopes is not plausible
        slope_errs, drop_rec = [], None
        if C.compliant_variant(Sim, variant) and C.contact_k(P, pt) is not None:
            slope_errs = C.check_compliance(P, pt, o.get("slopes"))
            try:
                drop_errs, drop_rec = C.check_drop(P, pt, o.get("drop"))
            except (ValueError, ZeroDivisionError) as e:   # e.g. a share at or under zero
                drop_errs, drop_rec = [f"drop check failed: {e} (amendment 10)"], None
            slope_errs += drop_errs                       # amendment 10, beside the slopes
        plausible = ok_open and ok_closed and not blow and not slope_errs
        why = [] if plausible else (
            ([f"open loop {frac:.0%} outside 50-100 %"] if not ok_open else [])
            + [f"closed loop incomplete at friction {c['friction']}" for c in closed if not c["completed"]]
            + (["blow-up"] if blow else []) + slope_errs)
        pid = core_id(pt)
        points.append({"id": pid, "point": pt, "plausible": plausible, "why": "; ".join(why)})
        runs.append({"scene": "H0", "case": {"layout": "open"}, "point_id": pid, "seed": 0,
                     "phase": "pivot", "blowup": blow, "metrics": {"open_fraction": frac,
                     "open_turned_deg": o["turned_deg"], "closed": closed,
                     "contact_slopes": o.get("slopes"), "contact_k": C.contact_k(P, pt),
                     "drop": drop_rec}})
    n_ok = sum(p["plausible"] for p in points)
    bars = {"pivot": {"kind": "gate", "pass": n_ok > 0, "value": n_ok,
                      "threshold": "an open-loop pivot reaches 50-100 % of the command at "
                                   "friction 0.7; a closed-loop 90-degree pivot completes at "
                                   "every friction (an engine with no such point is out)",
                      "points_met": [p["id"] for p in points if p["plausible"]],
                      "cites": "3.332 'How P is searched'; decision rule 1"}}
    return {"points": points, "runs": runs, "bars": bars, "pass": n_ok > 0}


def plausible_points(engine: str, variant: str, choice: str, compliant: bool,
                     quick: bool = False) -> list[dict]:
    """The points a scene searches: the pivot narrowing's plausible ones
    (R1/results/<engine>/pivot-<variant>.json), every point ('all'),
    amendment 13's subset S or its anchors S1 ('subset', 'anchors': the
    committed subset file, refused if the pivot record changed), or the
    listed core ids. A pivot record made under other parameters, or a quick
    (smoke) one for a full run, is refused: it would narrow the wrong P."""
    grid_pts = C.grid(P, CORE_AXES, compliant=compliant)
    if choice == "all":
        return grid_pts
    if choice in ("subset", "anchors"):
        doc, _ = load_subset(engine, variant, compliant)
        want = {r["id"] for r in doc["points"] if choice == "subset" or r["role"] == "anchor"}
        return [p for p in grid_pts if core_id(p) in want]
    f = results_root() / engine / f"pivot-{variant}.json"
    if choice == "plausible":
        if not f.exists():
            raise SystemExit(f"no pivot narrowing at {f}: run `pivot` first (3.332: the pivot "
                             "narrows P before any J is judged), or pass --points all")
        if f.with_name(f.stem + ".error.json").exists():
            raise SystemExit(f"the last pivot narrowing failed ({f.stem}.error.json): its "
                             "earlier record is not this run's; run `pivot` again")
        rec = json.loads(f.read_text())
        if rec.get("params_fingerprint") != C.params_fingerprint(P):
            raise SystemExit(f"{f} was made under other parameters: run `pivot` again")
        if rec.get("quick") and not quick:
            raise SystemExit(f"{f} is a quick (smoke) narrowing: run the full `pivot` first")
        if any("contact_k" not in r.get("metrics", {}) for r in rec.get("runs", [])):
            raise SystemExit(f"{f} predates amendment 8's slope check: run `pivot` again")
        had = any(p["point"].get("compliance") != "rigid" for p in rec["points"])
        if had != bool(compliant) and rec["points"]:
            raise SystemExit(f"{f} was made {'with' if had else 'without'} the compliance axis, "
                             f"this run is {'with' if compliant else 'without'}: run `pivot` again")
        ok = {p["id"] for p in rec["points"] if p["plausible"]}
        return [p for p in grid_pts if core_id(p) in ok]
    want = set(choice.split(","))
    return [p for p in grid_pts if core_id(p) in want]


# -- the scenes ------------------------------------------------------------------

# Each scene's run plan (3.332, 'The scenes': 0.03-0.3 m/s, square on and at
# 30 degrees, 5 seeds a point, unless the scene states otherwise) and the
# point-of-P conditions it sweeps beyond the core grid.
PLAN = {
    "H0": {"speeds": [], "seeds": 1, "angles": [0.0]},
    "H1": {"cond": {"carpet": ("carpet_friction",)}},
    "H2": {"speeds": [0.1], "angles": [0.0], "cond": {"*": ("carpet_friction",)}},
    "H3": {"cond": {"board": ("board_mass", "board_friction")}},
    "H4": {},
    "H5": {"speeds": [0.2], "angles": [0.0], "seeds": 10},
    "H6": {"speeds": [0.2], "angles": [0.0], "seeds": 10},
    "H7": {},
    "H8": {"angles": [0.0]},
    "H9": {"speeds": [P["scenes"]["H9"]["speed"]], "angles": [0.0]},
    "H10": {"speeds": [RUNS["nav2_speed"]], "angles": [0.0], "seeds": 10},
    "H11": {"speeds": [P["scenes"]["H11"]["speed"]], "angles": [0.0], "seeds": 1},
    "G": {"speeds": [], "seeds": 1, "angles": [0.0]},
}
MODES = ("forward", "pivot", "reverse")


DESIGNS = ("all", "cover", "centre")


def _cond_axes(name: str, case: dict) -> tuple:
    """The condition axes a scene's case sweeps beyond the core grid (3.332's
    'fewer where a parameter cannot matter': only where its surfaces use them)."""
    cond = PLAN[name].get("cond", {})
    axes = cond.get("*", ())
    if name == "H1" and case.get("top") == "carpet":
        axes = cond["carpet"]
    if name == "H3" and case.get("kind") == "board":
        axes = cond["board"] + (("carpet_friction",) if case["floor"] == "carpet" else ())
    return tuple(axes)


def _conditions(name: str, case: dict, point: dict, design: str = "all") -> list[dict]:
    """The scene's conditions crossed with a core point. `all`: every value
    of every condition axis (the frozen protocol). Amendment 13: `cover`
    runs all three values when the case has one axis, else its 2^d corners
    (each axis's first and last value) plus its centre; `centre` only the
    centre (each axis's middle value). A case with no axis has one condition
    under every design."""
    if design not in DESIGNS:
        raise ValueError(f"design {design!r} is not one of {DESIGNS}")
    axes = _cond_axes(name, case)
    vals = {a: list(P["P"][a]["values"]) for a in axes}
    if design != "all" and any(len(v) != 3 for v in vals.values()):
        raise ValueError(f"amendment 13's designs assume three values an axis: {vals}")
    centre = {a: v[1] for a, v in vals.items()}
    if design == "centre":
        return [dict(point, **centre)]
    if design == "cover" and len(axes) >= 2:
        out = [dict(point, **dict(zip(axes, c)))
               for c in itertools.product(*((vals[a][0], vals[a][-1]) for a in axes))]
        return out + [dict(point, **centre)]
    out = [dict(point)]
    for a in axes:
        out = [dict(p, **{a: v}) for p in out for v in vals[a]]
    return out


def _duration(scene, speed: float) -> float:
    """Long enough to reach the hurdle and go 0.4 m past it at `speed`
    (H1's crossing line, edge + 0.2 m, included), so a slow run is never
    'held' only because time ran out; at least 11 s on H2's shag (its 10 s
    advance); capped at 60 s."""
    d = abs(_feature_x(scene) - scene.start[0]) + 0.4
    t = d / max(speed, 1e-3) + 2.0
    if scene.name == "H2":
        t = max(t, 11.0)
    return min(60.0, t)


def t_scene(Sim, variant, name, points, quick=False, sl=None, cases=None, plan="frozen",
            sets=None, subset=None, **_):
    """One scene: every case x point x condition x speed x angle x seed, the
    three phases (phase 2 also pivoting and reversing), then its J and R.
    plan="amendment13": amendment 13's tiers over `sets` (A13_SETS) instead."""
    if plan == A13:
        if quick:
            raise SystemExit("--plan a13 is refused with --quick: amendment 13 never rescales "
                             "seeds (3.338)")
        return _t_scene_a13(Sim, variant, name, sets, sl, subset)
    if plan != "frozen":
        raise ValueError(f"plan {plan!r}")
    plan = PLAN[name]
    speeds = plan.get("speeds", RUNS["speeds"])
    angles = plan.get("angles", RUNS["angles_deg"])
    seeds = plan.get("seeds", P["grid"]["seeds"])
    if quick:
        speeds, seeds = speeds[-1:], min(seeds, 2)
    runs, recpoints = [], {}
    for case in (cases or S.cases(name, P)):
        # a case's own angle (H1's 0/30-degree crossings, H4's pens at 0, 45
        # and 90) is its geometry, never filtered by the run angles
        # (amendment 13's harness fix: 45 and 90 were dropped)
        for core in points:
            for pt in _conditions(name, case, core):
                pid = C.point_id(pt)
                recpoints[pid] = {"id": pid, "point": pt, "plausible": True}
                scene = S.build(name, P, pt, case)
                for v in speeds:
                    for ang in ([0.0] if "angle_deg" in case else angles):
                        for seed in range(seeds):
                            runs += _scene_runs(Sim, variant, scene, pt, pid, seed, v, ang, sl,
                                                quick)
    if name == "H0":
        runs += _h0_runs(Sim, variant, points, quick)
    bars = judge(name, runs, recpoints)
    gate = [b for b in bars.values() if b["kind"] in ("gate", "J")]
    return {"points": list(recpoints.values()), "runs": runs, "bars": bars,
            "pass": _gate_pass(gate)}


def _gate_pass(bars) -> bool | None:
    """False if any judged gate or J failed; None if none failed but one is
    'unverified' (amendment 11: never a pass), a J is pending as not met on
    R1's subset (amendment 13: never a pass, never a failure), or nothing was
    judged; else True. A bar merely not judged (None, neither) is left out."""
    judged = [b["pass"] for b in bars if b["pass"] is not None]
    if not all(judged):
        return False
    if any(b["pass"] is None and (b.get("detail", {}).get("unverified") or b.get("not_met_subset"))
           for b in bars):
        return None
    return True if judged else None


def _turned(scene, ang: float):
    """The scene with its start turned by `ang` degrees about the hurdle
    (scenes whose geometry has no angle of its own)."""
    if not ang:
        return scene
    x, y, yaw = scene.start
    tx, ty = scene.target[:2]
    a = math.radians(ang)
    dx, dy = x - tx, y - ty
    c, s = math.cos(a), math.sin(a)
    start = (tx + c * dx - s * dy, ty + s * dx + c * dy, yaw + a)
    from dataclasses import replace
    return replace(scene, start=start)


def _scene_runs(Sim, variant, scene, pt, pid, seed, v, ang, sl, quick, modes=MODES,
                with_phase1=True) -> list:
    """One start's runs: phase 1 (if `with_phase1`), then phase 2 in each of
    `modes` (forward also runs its phase 3); H11's one drive."""
    out = []
    scene = _turned(scene, ang)
    heading = scene.start[2]
    dur = _duration(scene, v)
    base = {"scene": scene.name, "case": scene.case, "point_id": pid, "seed": seed,
            "speed": v, "angle_deg": ang if "angle_deg" not in scene.case else scene.case["angle_deg"]}
    if scene.name == "H11":
        # the speed scene (E4's, timed by timed.py): one drive with turns, no
        # forced contact; untimed here, for H12, E2 and the record
        run = Run(Sim, scene, pt, variant, seed)
        run.settle()
        t_go = run.sim.time
        _wander(run)
        dep = h12_depth(run.rec, scene, v, float(run.sim.static_deflection))
        m = scene_metrics(run, t_go, v, heading)
        m["h12_depth"] = dep
        out.append(dict(base, phase="drive", blowup=run.rec.blowup, max_depth_mm=dep["max_mm"],
                        max_depth_beyond_mm=dep["max_beyond_mm"],
                        static_deflection_mm=dep["static_deflection_mm"],
                        metrics=m, signals={"ok": run.rec.signals_ok,
                                            "torque_every_step": run.rec.torque_ok,
                                            "rate_hz": SAMPLE_HZ}))
        run.close()
        return out
    if with_phase1:
        p1 = phase1(Sim, scene, pt, variant, seed, v, sl, dur)
        out.append(dict(base, phase=1, blowup=bool(p1.get("blowup", False)), metrics=p1))
    for mode in (("forward",) if quick else modes):
        run, t_go = phase2(Sim, scene, pt, variant, seed, v, mode, dur)
        m = scene_metrics(run, t_go, v, heading)
        m["mode"] = mode
        rows = window(run.rec.samples, t_go, math.inf)
        if mode == "forward":
            m.update(_extras(run, scene, rows, heading))
        if scene.name in ("H5", "H6"):
            shares = m.get("min_normal_share") or {}
            m["high_centred"] = bool(shares) and min(shares.values()) < 0.10
        if scene.name == "H1" and mode == "forward":
            edge = _h1_edge_along(scene)
            m["crossed"] = crossed_edge(rows, heading, edge)
            m["held_s"] = _held_s(rows, heading, edge)
        dep = h12_depth(run.rec, scene, v, float(run.sim.static_deflection))
        r2 = dict(base, phase=2, blowup=run.rec.blowup, max_depth_mm=dep["max_mm"],
                  max_depth_beyond_mm=dep["max_beyond_mm"],
                  static_deflection_mm=dep["static_deflection_mm"], metrics=m,
                  signals={"ok": run.rec.signals_ok, "torque_every_step": run.rec.torque_ok,
                           "rate_hz": SAMPLE_HZ, "samples": len(rows)})
        r2["metrics"]["h12_depth"] = dep
        deform = {b.name: run.sim.deform_info(b.name) for b in scene.bodies
                  if b.kind in ("cloth", "cable")}
        if deform:
            r2["deform"] = deform        # amendment 5: the resolution actually stepped
        out.append(r2)
        if mode == "forward":
            p3 = phase3(run)
            # H12 over phases 2 and 3 together (the recorder is the same run's)
            p3["h12_depth"] = d3 = h12_depth(run.rec, scene, v, float(run.sim.static_deflection))
            out.append(dict(base, phase=3, blowup=run.rec.blowup, metrics=p3,
                            max_depth_mm=d3["max_mm"], max_depth_beyond_mm=d3["max_beyond_mm"],
                            static_deflection_mm=d3["static_deflection_mm"],
                            signals={"ok": run.rec.signals_ok}))
        run.close()
    return out


def _wander(run) -> None:
    """H11's drive: 0.2 m/s with turns -- a quarter turn left every 3 s."""
    half = P["rover"]["wheel"]["track"] / 2
    v = P["scenes"]["H11"]["speed"]
    for _ in range(10):
        run.drive(v)
        run.run_for(3.0)
        run.drive(0.0, RUNS["pivot"]["rim_speed"] / half)
        run.run_for((math.pi / 2) / (RUNS["pivot"]["rim_speed"] / half))


def _h1_edge_along(scene) -> float:
    """Distance along the run's heading from the origin to where it meets
    the H1 edge (the step's near face, or the slot)."""
    H = P["scenes"]["H1"]
    return H["edge_x"] if scene.case["kind"] == "step" else H["slot"]["x"]


def _held_s(rows, heading, edge) -> float:
    """Time the nose spent within 2 cm of the edge without crossing (R)."""
    if not rows:
        return 0.0
    along = _along(rows, heading) + ROVER_HALF_LEN
    near = (along > edge - 0.02) & (along < edge + 0.02)
    return float(near.sum()) / SAMPLE_HZ


def com_world(ch: dict, point: dict) -> np.ndarray:
    """The whole Rover's CoM in the world: the chassis pose applied to
    (com_x, 0, rover.chassis.com_z) in the body frame (common.mass_model:
    the Rover's CoM is com_x ahead of the middle axle at chassis.com_z;
    the wheels spin about fixed centres, so the CoM moves with the chassis)."""
    r = np.array([point["com_x"], 0.0, P["rover"]["chassis"]["com_z"]])
    return np.array([ch["x"], ch["y"], ch["z"]]) + C.quat_to_mat(ch["quat"]) @ r


def com_velocity(ch: dict, point: dict) -> np.ndarray:
    """The CoM's world velocity: v_origin + omega x (R r)."""
    r = C.quat_to_mat(ch["quat"]) @ np.array([point["com_x"], 0.0, P["rover"]["chassis"]["com_z"]])
    return (np.array([ch["vx"], ch["vy"], ch["vz"]])
            + np.cross(np.array([ch["wx"], ch["wy"], ch["wz"]]), r))


FLOOR_TOL = 0.02          # 3.351 J1: the CoM's peak at least 0.98 of the measured-force floor
IMPULSE_TOL = 0.10        # 3.351 J1 (second opinion): integral sum F_n dt = m g T within 10 %


class BrakeFloor:
    """3.351 J1: H0's friction floor on the quantities it is about. From
    the cut, on every physics step (a Run's watch, after the Recorder):
    the shortest travel Coulomb friction allows given the MEASURED normal
    force, v_lb <- max(0, v_lb - mu sum F_n dt / m), s_floor += v_lb dt,
    against the whole-body CoM's peak travel along the brake's heading.
    At constant F_n = m g, s_floor is v^2 / 2 mu g. Also integrated at
    mu / 2 (the planted-defect check, J1(b))."""

    def __init__(self, ch0: dict, point: dict, mu: float):
        self.point, self.mu, self.m = point, mu, point["mass"]
        self.c0 = com_world(ch0, point)
        v = com_velocity(ch0, point)[:2]
        sp = float(np.hypot(*v))
        yaw = ch0["yaw"]
        self.h = v / sp if sp > 1e-9 else np.array([math.cos(yaw), math.sin(yaw)])
        self.v0 = float(v @ self.h)
        self.v_lb = {1.0: self.v0, 0.5: self.v0}
        self.s_floor = {1.0: 0.0, 0.5: 0.0}
        self.peak = 0.0
        self.fn_max = 0.0
        self.fn_int = 0.0
        self.t = 0.0

    def __call__(self, run) -> None:
        dt = run.sim.dt
        fn = run.rec.fn_floor
        self.fn_max = max(self.fn_max, fn)
        self.fn_int += fn * dt
        self.t += dt
        for f in self.v_lb:
            self.v_lb[f] = max(0.0, self.v_lb[f] - f * self.mu * fn * dt / self.m)
            self.s_floor[f] += self.v_lb[f] * dt
        along = float((com_world(run.rec.ch, self.point)[:2] - self.c0[:2]) @ self.h)
        self.peak = max(self.peak, along)

    def result(self) -> dict:
        mg = self.m * P["gravity"]
        return {"com_peak_m": self.peak, "floor_measured_m": self.s_floor[1.0],
                "floor_measured_half_mu_m": self.s_floor[0.5], "com_v_at_cut": self.v0,
                "fn_peak_over_mg": self.fn_max / mg,
                "fn_mean_over_mg": self.fn_int / self.t / mg if self.t else None,
                # the second opinion: the normal impulse over the window is m g T
                "fn_impulse_over_mgT": self.fn_int / (mg * self.t) if self.t else None}


def _h0_runs(Sim, variant, points, quick) -> list:
    """H0: braking from 0.2, 0.3 and 0.5 m/s at every friction (R, with the
    friction floor v^2/2 mu g as H12's gate), and the 60 s park (H12)."""
    out = []
    frictions = P["P"]["floor_friction"]["values"]
    speeds = RUNS["brake_speeds"]
    if quick:
        frictions, speeds = frictions[::3], speeds[-1:]
    for core in points:
        for mu in frictions:
            pt = dict(core, floor_friction=mu)
            pid = C.point_id(pt)
            scene = S.build("H0", P, pt, {"layout": "open"})
            for v in speeds:
                run = Run(Sim, scene, pt, variant, 0)
                run.settle()
                run.drive(v)
                run.run_for(2.0)
                run.drive(0.0)
                s0 = run.sim.chassis()
                fl = BrakeFloor(s0, pt, mu)
                run.run_for(5.0, watch=fl)
                s1 = run.sim.chassis()
                d = math.hypot(s1["x"] - s0["x"], s1["y"] - s0["y"])
                floor = (s0["vx"] ** 2 + s0["vy"] ** 2) / (2 * mu * P["gravity"])
                out.append({"scene": "H0", "case": {"layout": "open"}, "point_id": pid, "seed": 0,
                            "phase": "brake", "speed": v, "blowup": run.rec.blowup,
                            "metrics": {"stop_m": d, "floor_m": floor, "v_at_cut": math.hypot(
                                s0["vx"], s0["vy"]), "friction": mu, **fl.result()}})
                run.close()
        pt = dict(core)
        run = Run(Sim, S.build("H0", P, pt, {"layout": "open"}), pt, variant, 0)
        run.settle()
        s0 = run.sim.chassis()
        run.run_for(5.0 if quick else 60.0)
        s1 = run.sim.chassis()
        out.append({"scene": "H0", "case": {"layout": "open"}, "point_id": C.point_id(pt),
                    "seed": 0, "phase": "park", "blowup": run.rec.blowup,
                    "metrics": {"drift_mm": 1000 * math.hypot(s1["x"] - s0["x"], s1["y"] - s0["y"]),
                                "park_s": 5.0 if quick else 60.0}})
        run.close()
    return out


# -- amendment 13: R1's fixed run set (3.338, 'Amendments to 3.332') ----------------------

A13 = "amendment13"
SUBSET_SIZE = 16                 # S: 16 points, or Pi when smaller, or the cover when larger
J_SPEEDS = (0.1, 0.2, 0.3)       # tier B's speeds for a J case whose bar names none
P1_SEEDS = 2                     # tier D: seeds 0 and 1
FROZEN_BY = tuple(S.SCENES) + ("hold",)   # results that fix an engine variant's subset
SOME_POINT_J = ("H1.J.edge12", "H1.J.carpet_pitch", "H2.J", "H3.J.board", "H3.J.overhang",
                "H3.J.shoes", "H8.J.legs")
EVERY_POINT_J = ("H8.J.highcentre", "H9.J")
TIER_POINTS = {"A": "Pi", "B": "S", "C": "S1", "D": "S1"}


def _sha256_file(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _pairs(pt: dict) -> set:
    """The value pairs a point covers over the six core axes."""
    kv = [(a, pt[a]) for a in CORE_AXES]
    return {(kv[i], kv[j]) for i in range(len(kv)) for j in range(i + 1, len(kv))}


def _anchor_key(pt: dict, stiff: bool, order: dict) -> tuple:
    """The five keys in amendment 13's order (tau_max, kv, mass high; all6
    before outer4; com_x high), reversed when not `stiff`; then C.grid order."""
    s = -1 if stiff else 1
    return (s * pt["tau_max"], s * pt["kv"], s * pt["mass"], s * (pt["driven"] == "all6"),
            s * pt["com_x"], order[core_id(pt)])


def select_subset(pi: list[dict], grid_pts: list[dict]) -> dict:
    """Amendment 13's rule on a pivot-plausible set Pi: the anchors S1, the
    pair cover and its count, then the padding up to SUBSET_SIZE. Pi's order
    never matters: every choice breaks its ties by C.grid order."""
    order = {core_id(p): i for i, p in enumerate(grid_pts)}
    foreign = [core_id(p) for p in pi if core_id(p) not in order]
    if foreign:
        raise ValueError(f"{len(foreign)} points of Pi are not on the core grid")
    pi = sorted({core_id(p): p for p in pi}.values(), key=lambda p: order[core_id(p)])
    if not pi:
        raise SystemExit("Pi is empty: an engine with no pivot-plausible point is out "
                         "(3.332, decision rule 1)")
    comps = [c for c in P["P"]["compliance"]["values"] if any(p["compliance"] == c for p in pi)]
    s1 = [min((p for p in pi if p["compliance"] == c), key=lambda p: _anchor_key(p, True, order))
          for c in comps]
    if len(comps) == 1:          # one compliance value (rigid only): the soft end too
        soft = min(pi, key=lambda p: _anchor_key(p, False, order))
        if core_id(soft) != core_id(s1[0]):
            s1.append(soft)
    chosen = list(s1)
    role = {core_id(p): "anchor" for p in s1}
    need = set().union(*(_pairs(p) for p in pi))
    covered = set().union(*(_pairs(p) for p in chosen))
    while need - covered:
        best, gain = None, 0
        for p in pi:             # the most new pairs; ties to C.grid order
            g = 0 if core_id(p) in role else len(_pairs(p) - covered)
            if g > gain:
                best, gain = p, g
        chosen.append(best)
        role[core_id(best)] = "cover"
        covered |= _pairs(best)
    cover_count = len(chosen)
    target = cover_count if cover_count > SUBSET_SIZE else min(SUBSET_SIZE, len(pi))
    for p in _pad(chosen, [p for p in pi if core_id(p) not in role], order, target):
        chosen.append(p)
        role[core_id(p)] = "pad"
    return {"pi": pi, "anchors": s1, "subset": chosen, "role": role, "cover_count": cover_count,
            "pairs": len(need)}


def _pad(chosen: list[dict], candidates: list[dict], order: dict, target: int) -> list[dict]:
    """Amendment 13's padding: until S has `target` points, the candidate
    whose minimum over S of the shared-axis count (axes on which it equals a
    point of S) is smallest; ties to the smallest sum of that count over S,
    then to C.grid order. Returns the points added, in order."""
    s, left, added = list(chosen), list(candidates), []

    def shared(p, q):
        return sum(p[a] == q[a] for a in CORE_AXES)
    while len(s) < target and left:
        best = min(left, key=lambda p: (min(shared(p, q) for q in s),
                                        sum(shared(p, q) for q in s), order[core_id(p)]))
        left.remove(best)
        s.append(best)
        added.append(best)
    return added


def _real_result(f: Path) -> bool:
    """A scene result that fixes the subset: a record of the run set itself
    (plan amendment13); a frozen-plan or quick smoke record does not."""
    if not f.exists():
        return False
    try:
        return json.loads(f.read_text()).get("plan") == A13
    except (OSError, ValueError, AttributeError):
        return True                    # unreadable: count it, never re-fix silently


def subset_path(engine: str, variant: str) -> Path:
    return results_root() / engine / f"subset-{variant}.json"


def _subset_doc(engine: str, variant: str, compliant: bool) -> dict:
    f = results_root() / engine / f"pivot-{variant}.json"
    pi = plausible_points(engine, variant, "plausible", compliant)    # refuses a stale record
    sel = select_subset(pi, C.grid(P, CORE_AXES, compliant=compliant))
    return {"schema": "subset/1", "rule": "amendment 13 (3.338, 'Amendments to 3.332')",
            "engine": engine, "variant": variant, "compliant": bool(compliant),
            "pivot_record": f.name, "pivot_sha256": _sha256_file(f),
            "params_fingerprint": C.params_fingerprint(P),
            "n_plausible": len(sel["pi"]), "n_pairs": sel["pairs"],
            "cover_count": sel["cover_count"], "n_subset": len(sel["subset"]),
            "n_anchors": len(sel["anchors"]),
            "points": [{"id": core_id(p), "role": sel["role"][core_id(p)], "point": p}
                       for p in sel["subset"]]}


def _subset_text(doc: dict) -> str:
    return json.dumps(_plain(doc), indent=1, sort_keys=True) + "\n"


def subset_points(engine: str, variant: str, compliant: bool) -> tuple[dict, str]:
    """Writes R1/results/<engine>/subset-<variant>.json from the pivot record
    by amendment 13's rule; returns (the document, the file's sha256). A
    different subset is refused once a scene result exists for that engine
    and variant (the run set is fixed on the record)."""
    doc = _subset_doc(engine, variant, compliant)
    text = _subset_text(doc)
    out = subset_path(engine, variant)
    if not out.exists() or out.read_text() != text:
        done = sorted(t for t in FROZEN_BY if _real_result(out.parent / f"{t}-{variant}.json"))
        done += sorted(f.name for f in out.parent.glob(f"*-{variant}.s*of*.shard"))   # 3.338.G
        if done:
            raise SystemExit(f"{out} is fixed: scene results exist for {engine} {variant} "
                             f"({', '.join(done)}); a new subset is made only while none does "
                             "(amendment 13; an abandoned .shard file may be deleted by hand)")
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".tmp")
    tmp.write_text(text)
    os.replace(tmp, out)
    return doc, hashlib.sha256(text.encode()).hexdigest()


def load_subset(engine: str, variant: str, compliant: bool) -> tuple[dict, str]:
    """The committed subset file, refused unless it still is the rule's answer
    on the pivot record it names (the record's sha256 and the parameters)."""
    out = subset_path(engine, variant)
    if not out.exists():
        raise SystemExit(f"no subset at {out}: run `protocol.py {engine} subset` and commit it "
                         "(amendment 13) before any scene run")
    text = out.read_text()
    doc = json.loads(text)
    f = results_root() / engine / doc.get("pivot_record", f"pivot-{variant}.json")
    if not f.exists() or _sha256_file(f) != doc.get("pivot_sha256"):
        raise SystemExit(f"{out} was made from another pivot record (its sha256 is not "
                         f"{f.name}'s): the run set is fixed on the record (amendment 13)")
    if doc.get("params_fingerprint") != C.params_fingerprint(P):
        raise SystemExit(f"{out} was made under other parameters")
    if _subset_text(_subset_doc(engine, variant, compliant)) != text:
        raise SystemExit(f"{out} is not amendment 13's answer on {f.name}: regenerate it "
                         f"(`protocol.py {engine} subset`)")
    return doc, hashlib.sha256(text.encode()).hexdigest()


def a13_sets(engine: str, variant: str, compliant: bool) -> tuple[dict, dict]:
    """({tier: its core points}, the subset's provenance) for --plan a13."""
    doc, sha = load_subset(engine, variant, compliant)
    pi = plausible_points(engine, variant, "plausible", compliant)
    ids = {r["id"]: r["role"] for r in doc["points"]}
    s = [p for p in pi if core_id(p) in ids]
    s1 = [p for p in s if ids[core_id(p)] == "anchor"]
    sets = {"A": pi, "B": s, "C": s1, "D": s1}
    prov = {"subset_file": subset_path(engine, variant).name, "subset_sha256": sha,
            "pivot_sha256": doc["pivot_sha256"], "cover_count": doc["cover_count"]}
    return sets, prov


def _case_where(name: str, **want) -> dict:
    hit = [c for c in S.cases(name, P) if all(c.get(k) == v for k, v in want.items())]
    if len(hit) != 1:
        raise ValueError(f"{name}: {len(hit)} cases match {want} (amendment 13's tier table)")
    return hit[0]


def a13_tiers(name: str) -> list[dict]:
    """Amendment 13's tier table for one scene: one item per tier and case,
    with its condition design, speeds, angles, seeds, phase-2 modes (forward
    runs its phase 3) and whether it runs phase 1. Tier A runs at every
    point of Pi, B at S, C and D at S1. H0's braking and park are tier A
    too (`_h0_runs`, unchanged)."""
    plan = PLAN[name]
    sp = list(plan.get("speeds", RUNS["speeds"]))
    an = list(plan.get("angles", RUNS["angles_deg"]))
    se = plan.get("seeds", P["grid"]["seeds"])
    cases = S.cases(name, P)
    nav2 = RUNS["nav2_speed"]
    out = []

    def it(tier, case, design, speeds, angles, seeds, modes=("forward",), with_phase1=False):
        out.append({"tier": tier, "case": case, "design": design, "speeds": list(speeds),
                    "angles": [0.0] if "angle_deg" in case else list(angles), "seeds": seeds,
                    "modes": tuple(modes), "phase1": with_phase1})
    # tier A, every point of Pi (forward plus its phase 3)
    if name == "H8":
        it("A", _case_where("H8", kind="star"), "all", [nav2], [0.0], se)
    if name in ("H9", "H11"):
        for c in cases:
            it("A", c, "all", sp, [0.0], se)
    # tier B, the J cases at S
    if name == "H1":
        it("B", _case_where("H1", kind="step", height=0.012, top="hardwood", angle_deg=0.0),
           "all", RUNS["speeds"], [0.0], se)
        it("B", _case_where("H1", kind="step", top="carpet", angle_deg=0.0), "cover", [nav2],
           [0.0], se)
    elif name == "H2":
        for c in cases:
            if c["kind"] != "cushion":
                it("B", c, "cover", sp, [0.0], se)
    elif name == "H3":
        it("B", _case_where("H3", kind="board", floor="carpet", tilt="level"), "cover",
           J_SPEEDS, an, se)
        it("B", _case_where("H3", kind="board", floor="hardwood", tilt="overhang"), "cover",
           J_SPEEDS, an, se)
        it("B", _case_where("H3", kind="shoes"), "all", J_SPEEDS, an, se)
    elif name == "H8":
        it("B", _case_where("H8", kind="legs"), "all", J_SPEEDS, [0.0], se)
    elif name in ("H5", "H6", "H10"):
        for c in cases:
            it("B", c, "all", sp, [0.0], se)
    if name in ("H0", "H11", "G"):
        return out
    # tier C, the full protocol at S1, conditions at centre
    for c in cases:
        it("C", c, "centre", sp, an, se, MODES)
    # tier D, phase 1 at S1: square on, nav2's speed (or the scene's own), seeds 0 and 1
    v = [nav2] if nav2 in sp else sp[:1]
    for c in cases:
        if c.get("angle_deg", 0.0) == 0.0:
            it("D", c, "centre", v, [0.0], P1_SEEDS, (), True)
    return out


def _records_per_start(name: str, modes, with_phase1: bool) -> int:
    """Run records one start writes: phase 1, phase 2 per mode, forward's
    phase 3 (amendment13_cost.py counts the same); H11's one drive."""
    if name == "H11":
        return 1
    return int(with_phase1) + sum({"forward": 2, "pivot": 1, "reverse": 1}[m] for m in modes)


def h0_records_per_point() -> int:
    """H0's tier A: a brake per floor friction and brake speed, and the park."""
    return len(P["P"]["floor_friction"]["values"]) * len(RUNS["brake_speeds"]) + 1


def a13_counts(name: str, n: dict) -> dict:
    """{tier: run records} the tier table asks for at n = {tier: points},
    before de-duplication (as amendment13_cost.py counts them)."""
    out = {t: 0 for t in TIER_POINTS}
    nominal = C.nominal_point(P)
    for i in a13_tiers(name):
        k = (len(_conditions(name, i["case"], nominal, i["design"])) * len(i["speeds"])
             * len(i["angles"]) * i["seeds"])
        out[i["tier"]] += n[i["tier"]] * k * _records_per_start(name, i["modes"], i["phase1"])
    if name == "H0":
        out["A"] += n["A"] * h0_records_per_point()
    return out


def a13_jobs(name: str, sets: dict) -> list[dict]:
    """The starts the tiers ask for, each once: keyed by (case, point and
    conditions, speed, angle, seed); a start asked by two tiers runs the union
    of their modes, each mode once, and remembers which tiers asked for it."""
    jobs: dict = {}
    for i in a13_tiers(name):
        for core in sets[i["tier"]]:
            for pt in _conditions(name, i["case"], core, i["design"]):
                pid = C.point_id(pt)
                for v in i["speeds"]:
                    for ang in i["angles"]:
                        for seed in range(i["seeds"]):
                            key = (json.dumps(i["case"], sort_keys=True), pid, float(v),
                                   float(ang), seed)
                            j = jobs.setdefault(key, {"case": i["case"], "point": pt, "pid": pid,
                                                      "core": core_id(core), "speed": v,
                                                      "angle": ang, "seed": seed, "modes": {}})
                            for m in i["modes"] + (("phase1",) if i["phase1"] else ()):
                                j["modes"].setdefault(m, set()).add(i["tier"])
    return list(jobs.values())


def a13_job_records(name: str, jobs: list[dict], n_pi: int) -> int:
    """Run records the de-duplicated starts write (plus H0's tier A)."""
    k = sum(_records_per_start(name, [m for m in MODES if m in j["modes"]], "phase1" in j["modes"])
            for j in jobs)
    return k + (n_pi * h0_records_per_point() if name == "H0" else 0)


def _case_label(case: dict) -> str:
    return " ".join(f"{k}={v}" for k, v in case.items())


def a13_coverage(name: str, sets: dict, runs: list, prov: dict) -> dict:
    """What the run set searched, per tier: points of Pi, conditions per
    case, speeds, angles, seeds, modes, and the records each tier's runs
    left (a record asked by two tiers counts in both)."""
    nominal = C.nominal_point(P)
    tiers: dict = {}
    for i in a13_tiers(name):
        t = tiers.setdefault(i["tier"], {"points": len(sets[i["tier"]]), "of_pi": len(sets["A"]),
                                         "point_set": TIER_POINTS[i["tier"]], "conditions": {},
                                         "speeds": set(), "angles": set(), "seeds": 0,
                                         "modes": set()})
        t["conditions"][_case_label(i["case"])] = len(_conditions(name, i["case"], nominal,
                                                                  i["design"]))
        t["speeds"] |= set(i["speeds"])
        t["angles"] |= set(i["angles"])
        t["seeds"] = max(t["seeds"], i["seeds"])
        t["modes"] |= set(i["modes"]) | ({"phase1"} if i["phase1"] else set())
    if name == "H0":
        tiers["A"] = {"points": len(sets["A"]), "of_pi": len(sets["A"]), "point_set": "Pi",
                      "conditions": {"floor_friction": len(P["P"]["floor_friction"]["values"])},
                      "speeds": set(RUNS["brake_speeds"]), "angles": {0.0}, "seeds": 1,
                      "modes": {"brake", "park"}}
    for t, d in tiers.items():
        d["speeds"], d["angles"], d["modes"] = (sorted(d["speeds"]), sorted(d["angles"]),
                                                sorted(d["modes"]))
        d["records"] = sum(t in r.get("tiers", ()) for r in runs)
    return {"plan": A13, "pi": len(sets["A"]), "subset": len(sets["B"]),
            "anchors": len(sets["C"]), **prov, "tiers": tiers}


def _tier_text(t: str, d: dict) -> str:
    conds = ", ".join(f"{k} {v}" for k, v in d["conditions"].items() if v > 1)
    return (f"tier {t}: {d['points']} of {d['of_pi']} points ({d['point_set']}); "
            f"conditions {conds or '1'}; speeds {', '.join(f'{v:g}' for v in d['speeds'])}; "
            f"angles {', '.join(f'{a:g}' for a in d['angles'])}; seeds {d['seeds']}; "
            f"{', '.join(d['modes'])}")


def a13_scope(name: str, bars: dict, cov: dict) -> None:
    """Puts `scope` (full | run_set) and `coverage` on every bar (amendment
    13, 'How each bar is judged on this set'). A 'for some point in P' J met
    at a point of S is met, final (scope full). Not met with S short of Pi,
    it is pending -- pass None and `not_met_subset`, never a failure and
    never a pass (the orchestrator's ruling (a), under the user's approval,
    2026-12-03); with S = Pi (|Pi| <= 16) a miss is a final false."""
    tiers = cov["tiers"]
    whole = cov["subset"] >= cov["pi"]          # S = Pi
    for bid, bar in bars.items():
        final_miss = False
        if name in ("H0", "H11"):              # tier A at every point, unchanged
            scope, ts = "full", sorted(tiers)
        elif bid in SOME_POINT_J:
            final_miss = whole
            met = bar.get("pass") is True
            # judge() reads every forward run of its cases: tier B's at S and
            # tier C's at the anchors (every speed and angle there)
            scope, ts = ("full" if met or final_miss else "run_set"), ["B", "C"]
        elif bid in EVERY_POINT_J:
            scope, ts = "full", ["A"]
        elif bid == "E2":
            scope, ts = "full", sorted(tiers)
        elif bid in ("H5.J", "H6.J"):          # forward runs: tier B, and C's at S1
            scope, ts = "run_set", ["B", "C"]
        else:                                  # H10.J (every phase-2 mode), H12, E3, the rest
            scope, ts = "run_set", sorted(tiers)
        ts = [t for t in ts if t in tiers]
        bar["scope"] = scope
        bar["coverage"] = {"plan": A13, "tiers": ts,
                           "text": "; ".join(_tier_text(t, tiers[t]) for t in ts)}
        if bid in SOME_POINT_J and bar.get("pass") is False and not final_miss:
            bar["pass"] = None
            bar["not_met_subset"] = True
            bar["value"] = f"NOT MET on R1's subset ({cov['subset']} of {cov['pi']})"


def a13_units(name: str, sets: dict) -> list[dict]:
    """The scene's run list under amendment 13, in its one order: each
    de-duplicated start of a13_jobs, then (H0) each point of Pi's braking
    and park. A shard i/n runs the units whose index k has k % n == i."""
    units = [{"k": k, "kind": "start", "job": j} for k, j in enumerate(a13_jobs(name, sets))]
    if name == "H0":
        units += [{"k": len(units) + i, "kind": "h0", "core": core}
                  for i, core in enumerate(sets["A"])]
    return units


def unit_key(u: dict) -> str:
    """A unit's identity, the same in every process (G3)."""
    if u["kind"] == "h0":
        return f"h0|{core_id(u['core'])}"
    j = u["job"]
    return "|".join([json.dumps(j["case"], sort_keys=True), j["pid"], repr(float(j["speed"])),
                     repr(float(j["angle"])), str(j["seed"])])


def _run_unit(Sim, variant, name, u, sl) -> list:
    """One unit's runs, each tagged with the tiers that asked for it."""
    if u["kind"] == "h0":
        out = _h0_runs(Sim, variant, [u["core"]], False)
        for r in out:
            r["tiers"] = ["A"]
        return out
    j = u["job"]
    scene = S.build(name, P, j["point"], j["case"])
    modes = tuple(m for m in MODES if m in j["modes"])
    out = _scene_runs(Sim, variant, scene, j["point"], j["pid"], j["seed"], j["speed"],
                      j["angle"], sl, False, modes=modes, with_phase1="phase1" in j["modes"])
    for r in out:
        asked = ("phase1" if r["phase"] == 1 else
                 "forward" if r["phase"] in (3, "drive") else r["metrics"]["mode"])
        r["tiers"] = sorted(j["modes"].get(asked) or j["modes"].get("forward", ()))
    return out


def _recount(cov: dict, runs: list) -> dict:
    """The coverage with each tier's record count taken from `runs`."""
    cov = json.loads(json.dumps(cov))
    for t, d in cov["tiers"].items():
        d["records"] = sum(t in r.get("tiers", ()) for r in runs)
    return cov


def _a13_finish(name: str, done: list[dict], cov: dict) -> dict:
    """The scene's result from its units' runs, in unit order: the points
    (each start's point and conditions, first seen first), judge, scope,
    coverage and pass. `done`: [{"k", "point": {id, point} | None, "runs"}]."""
    runs, recpoints = [], {}
    for u in sorted(done, key=lambda u: u["k"]):
        if u.get("point"):
            pid = u["point"]["id"]
            recpoints[pid] = {"id": pid, "point": u["point"]["point"], "plausible": True}
        runs += u["runs"]
    cov = _recount(cov, runs)
    if name != "H0" and not a13_tiers(name):   # G: amendment 13 runs nothing there
        if runs:
            raise AssertionError(f"{name}: runs without a tier")
        return {"points": [], "runs": [], "bars": {}, "pass": None, "plan": A13, "coverage": cov}
    bars = judge(name, runs, recpoints)
    a13_scope(name, bars, cov)
    gate = [b for b in bars.values() if b["kind"] in ("gate", "J")]
    return {"points": list(recpoints.values()), "runs": runs, "bars": bars,
            "pass": _gate_pass(gate), "plan": A13, "coverage": cov}


def _t_scene_a13(Sim, variant, name, sets, sl, prov, shard=None) -> dict:
    """t_scene under amendment 13: the scene's units (a13_units) run in
    order, each run record tagged with the tiers that asked for it; then
    judge, scope and coverage. With shard=(i, n) only units k % n == i run,
    and the result is the shard's units (3.338.G; merge_shards builds the
    scene's record from all n)."""
    if not sets or not all(sets.get(t) for t in TIER_POINTS):
        raise SystemExit("--plan a13 needs Pi, S and S1 (a13_sets): none may be empty")
    units = a13_units(name, sets)
    cov = a13_coverage(name, sets, [], prov or {})
    mine = units if shard is None else [u for u in units if u["k"] % shard[1] == shard[0]]
    done = []
    for u in mine:
        pt = ({"id": u["job"]["pid"], "point": u["job"]["point"]} if u["kind"] == "start"
              else None)
        done.append({"k": u["k"], "key": unit_key(u), "point": pt,
                     "runs": _run_unit(Sim, variant, name, u, sl)})
    if shard is not None:
        return {"shard": {"i": shard[0], "n": shard[1], "units": len(units)}, "done": done,
                "coverage": cov, "plan": A13}
    return _a13_finish(name, done, cov)


SHARD_SCHEMA = "r1-shard/1"
SHARD_SAME = ("engine", "variant", "test", "commit", "params_fingerprint", "settings", "dt",
              "adapter_source", "harness_source", "plan", "coverage", "notes")


def harness_source() -> str:
    """sha256 (12 hex) of what makes and judges a run: protocol.py,
    common.py, scenes.py, params.json, schema.json and the sensor layer
    (sensors, reference, faults, glare, battery, where present). Every shard
    and the merge must share it, whatever the commit or a dirty tree says;
    the page, the uploader and the runner may change between."""
    h = hashlib.sha256()
    names = ("battery.py", "common.py", "faults.py", "glare.py", "params.json", "protocol.py",
             "reference.py", "scenes.py", "schema.json", "sensors.py")
    # the repository code the sensor layer imports or reads (robot/oakd_depth.py,
    # glare's robot/safety_geometry.py constant (3.438), battery's sim/battery.py)
    repo = ("robot/oakd_depth.py", "robot/safety.py", "robot/safety_geometry.py", "sim/battery.py")
    files = [HERE / n for n in names] + [C.repo_path(r) for r in repo]
    for f in [f for f in files if f.exists()]:
        h.update(f.name.encode() + b"\0" + f.read_bytes())
    return h.hexdigest()[:12]


def merge_shards(shards: list[dict]) -> dict:
    """3.338.G: the scene's normal record from its n shard files. Refuses a
    missing, duplicated or foreign shard (any field of SHARD_SAME different:
    the subset's and the pivot record's sha256 ride in `coverage`), a shard
    of another n, and a unit missing, run twice or in the wrong shard; then
    judges the merged runs exactly as an unsharded run does."""
    if not shards:
        raise SystemExit("merge: no shard files")
    need = set(SHARD_SAME) | {"shard", "done", "started_utc", "wall_s"}
    for s in shards:
        if not isinstance(s, dict) or s.get("schema") != SHARD_SCHEMA:
            raise SystemExit("merge: not a shard file (schema "
                             f"{s.get('schema') if isinstance(s, dict) else type(s).__name__!r})")
        def ints(*xs):
            return all(isinstance(x, int) and not isinstance(x, bool) for x in xs)
        if (need - set(s) or not isinstance(s["shard"], dict) or not isinstance(s["done"], list)
                or not {"i", "n", "units"} <= set(s["shard"])
                or not ints(s["shard"]["i"], s["shard"]["n"], s["shard"]["units"])
                or not 0 <= s["shard"]["i"] < s["shard"]["n"] or s["shard"]["units"] < 0
                or not isinstance(s["started_utc"], str)
                or isinstance(s["wall_s"], bool) or not isinstance(s["wall_s"], (int, float))
                or not math.isfinite(s["wall_s"])
                or not isinstance(s.get("load_after", []), list)
                or any(not isinstance(u, dict) or not {"k", "key", "runs"} <= set(u)
                       or not ints(u["k"]) or not isinstance(u["key"], str)
                       or not isinstance(u["runs"], list)
                       or any(not isinstance(r, dict) for r in u["runs"])
                       for u in s["done"])):
            raise SystemExit("merge: a shard file is missing fields or has wrong types (damaged)")
    ref = shards[0]
    for k in SHARD_SAME:
        vals = {json.dumps(_plain(s.get(k)), sort_keys=True) for s in shards}
        if len(vals) != 1:
            raise SystemExit(f"merge: shards differ in {k!r} (a foreign shard)")
    # the merge judges with this harness's code and parameters: the shards' own
    if ref["harness_source"] != harness_source():
        raise SystemExit("merge: this harness's code or parameters are not the ones the shards "
                         f"ran under (harness source {harness_source()}, shards "
                         f"{ref['harness_source']}): merge where they ran")
    if ref["params_fingerprint"] != C.params_fingerprint(P):
        raise SystemExit("merge: the shards ran under other parameters than this checkout's")
    n, total = ref["shard"]["n"], ref["shard"]["units"]
    if any((s["shard"]["n"], s["shard"]["units"]) != (n, total) for s in shards):
        raise SystemExit("merge: shards of different splits (n or the unit count differ)")
    got = sorted(s["shard"]["i"] for s in shards)
    if got != list(range(n)):
        miss = sorted(set(range(n)) - set(got))
        dup = sorted({i for i in got if got.count(i) > 1})
        raise SystemExit(f"merge: shards {got} of {n}: missing {miss}, duplicated {dup}")
    done = [u for s in shards for u in s["done"]]
    ks = [u["k"] for u in done]
    if sorted(ks) != list(range(total)):
        raise SystemExit(f"merge: units do not cover 0..{total - 1} exactly once")
    keys = [u["key"] for u in done]
    if len(set(keys)) != len(keys):
        raise SystemExit("merge: a unit (start) appears twice under two indices")
    for s in shards:
        if any(u["k"] % n != s["shard"]["i"] for u in s["done"]):
            raise SystemExit(f"merge: shard {s['shard']['i']} holds another shard's unit")
    res = _a13_finish(ref["test"], done, ref["coverage"])
    started = min(s["started_utc"] for s in shards)
    wall = sum(s["wall_s"] for s in shards)
    loads = [s["load_after"][0] for s in shards
             if s.get("load_after") and isinstance(s["load_after"][0], (int, float))
             and not isinstance(s["load_after"][0], bool)]
    note = (f"merged from {n} shards (3.338.G: units k % {n} == i, i = 0..{n - 1}) by "
            "protocol.py merge-shards; started_utc is the earliest shard's, wall_s their sum"
            + (f"; the shards' 1-min load after: max {max(loads):.1f}" if loads else ""))
    return _record(ref["engine"], ref["variant"], ref["test"], res, ref["commit"],
                   ref["settings"], ref["dt"], False, started, wall, ref["notes"] + [note])


def _record_notes(res: dict) -> list:
    return res.get("notes", []) + NOTES + [
        "untimed: wall_s is bookkeeping, never a result (timed.py takes timed numbers)",
        f"a J with no seed count of its own is judged at {UNSTATED_SEEDS[0]} of "
        f"{UNSTATED_SEEDS[1]} (amendment 2)"]


def _record(engine, variant, test, res, commit, settings, dt, quick, started, wall_s,
            notes) -> dict:
    """One test's record (schema.json), as main writes it."""
    rec = {"schema": C.SCHEMA_VERSION, "round": "R1", "engine": engine, "variant": variant,
           "test": test, "commit": commit, "params_fingerprint": C.params_fingerprint(P),
           "settings": settings, "dt": dt, "quick": quick, "timed": False,
           "started_utc": started, "wall_s": wall_s, "points": res.get("points", []),
           "runs": res.get("runs", []), "bars": res.get("bars", {}), "pass": res.get("pass"),
           **({"plan": res["plan"], "coverage": res["coverage"]} if "plan" in res else {}),
           "notes": notes}
    errs = C.validate(_plain(rec), C.load_schema())
    if errs:
        raise SystemExit("record does not match schema.json: " + "; ".join(errs[:10]))
    return rec


def _write(out, text: str) -> None:
    out = Path(out)
    tmp = out.with_name(out.name + ".tmp")
    tmp.write_text(text + "\n")
    os.replace(tmp, out)                # never a truncated file over a good one


# -- the judging ---------------------------------------------------------------

def _by(runs, **want):
    return [r for r in runs if all(_get(r, k) == v for k, v in want.items())]


def _get(r, k):
    if k in r:
        return r[k]
    if k in r.get("case", {}):
        return r["case"][k]
    return r.get("metrics", {}).get(k)


def _count(rows, pred) -> int:
    return sum(1 for r in rows if pred(r))


def _per_point(runs):
    out = {}
    for r in runs:
        out.setdefault(r["point_id"], []).append(r)
    return out


def _per_cond(runs):
    """A 'for some point in P' J's groups: a point of P at one speed and
    angle, so its seeds are judged together and a speed that cannot show
    the outcome (a crawl) never sinks a point that shows it at another."""
    out = {}
    for r in runs:
        out.setdefault(f"{r['point_id']}|v{r.get('speed')}|a{r.get('angle_deg')}", []).append(r)
    return out


def _seeds_rule(n_ok: int, n: int, k: int, of: int) -> bool:
    """k of `of` seeds, scaled when fewer seeds ran (a quick run)."""
    return n > 0 and n_ok * of >= k * n


def judge(name: str, runs: list, points: dict) -> dict:
    """The scene's bars from its runs: H12's per-scene part, E2, E3, and
    the scene's own J (3.332, 'The scenes'), each 'for some point in P'."""
    bars = {}
    p2 = [r for r in runs if r["phase"] in (2, "drive")]
    p3 = [r for r in runs if r["phase"] == 3]
    bars["H12.blowup"] = {"kind": "gate", "pass": not any(r["blowup"] for r in runs),
                          "value": sum(r["blowup"] for r in runs),
                          "threshold": "in every scene, no blow-up (A1's definition) in any seed",
                          "cites": "3.332 H12"}
    judged = [r for r in runs if "h12_depth" in r["metrics"]]      # phases 1, 2, 3 and drives
    depth_fail = [r for r in judged if r["metrics"]["h12_depth"]["pass"] is False]
    unverified = [r for r in judged if r["metrics"]["h12_depth"]["pass"] is None]
    if p2:
        # a failure fails it; with none, an unverified run leaves it 'unverified'
        # (None, listed in the follow-ups), never a pass (amendment 11)
        bars["H12.depth"] = {"kind": "gate",
                             "pass": False if depth_fail else (None if unverified else True),
                             "value": f"{len(depth_fail)} failed, {len(unverified)} unverified",
                             "threshold": "rigid contact depth under a quarter of the feature at "
                                          "rest and at 0.03 m/s (never over 1 mm on the edge "
                                          "scenes), under half in impacts; wheel-floor under 3 mm; "
                                          "on a compliant run, the residual depth - F_n / k with "
                                          "the contact forces in balance (amendment 9) and "
                                          "within the push bound (amendment 11)",
                             "detail": {"max_mm": max(r["metrics"]["h12_depth"]["max_mm"]
                                                      for r in judged),
                                        "max_beyond_mm": max(r["metrics"]["h12_depth"]["max_beyond_mm"]
                                                             for r in judged),
                                        "runs_judged": len(judged),
                                        "unverified": [f"{r['scene']} {r['case']} seed {r['seed']} "
                                                       f"phase {r['phase']}: "
                                                       + "; ".join(r["metrics"]["h12_depth"]
                                                                   ["unverified"])
                                                       for r in unverified]},
                             "cites": "3.332 H12"}
        sig = all(r["signals"]["ok"] for r in p2 + p3) and all(
            r["signals"].get("torque_every_step", True) for r in p2)
        p1 = [r for r in runs if r["phase"] == 1 and "skipped" not in r["metrics"]]
        skipped = any(r["phase"] == 1 and "skipped" in r["metrics"] for r in runs)
        sig &= all(r["metrics"].get("signals_ok", True) for r in p1)
        # phase 1 not run (no sensor layer): E2's 'all three phases' is not judged
        bars["E2"] = {"kind": "gate", "pass": None if skipped else sig,
                      "threshold": "encoders, body pose, IMU, each wheel's torque and speed at "
                                   "20 Hz, in every scene, in all three phases",
                      "detail": {"phase1_ran": bool(p1), "phases_2_3_ok": sig},
                      "cites": "3.332 E2"}
    if p3:
        # 3.332 E3: 'where nothing holds the Rover from behind, the reverse
        # frees it in 10 of 10 seeds'; wedged under H8's overhang it frees or
        # the engine reports the wedge holding with contact forces. After
        # H9's fall the landing holds it from behind: recorded, not judged.
        sofa = [r for r in p3 if name == "H8" and r["case"].get("kind") == "sofa"]
        must = [r for r in p3 if r not in sofa and name != "H9"]
        ok = all(r["metrics"]["freed"] for r in must) and all(
            r["metrics"]["freed"] or r["metrics"]["holding_contacts"] for r in sofa)
        freed = sum(r["metrics"]["freed"] for r in p3)
        bars["E3"] = {"kind": "gate", "pass": ok if (must or sofa) else None,
                      "value": f"{freed}/{len(p3)} freed",
                      "threshold": "where nothing holds it from behind the reverse frees it "
                                   "(>= 0.25 m of 0.3 m) in every seed; under H8's overhang it "
                                   "frees or reports the wedge holding with contact forces; "
                                   "never a blow-up", "cites": "3.332 E3"}
    bars.update(_J.get(name, lambda runs, pts: {})(runs, points))
    return bars


def _some_point(groups, pred):
    met = [pid for pid, rows in groups.items() if pred(rows)]
    return {"pass": bool(met), "points_met": met}


def _j_h1(runs, points):
    p2 = [r for r in runs if r["phase"] == 2 and r["metrics"].get("mode") == "forward"]
    bars = {}
    edge12 = [r for r in p2 if r["case"].get("kind") == "step" and r["case"]["height"] == 0.012
              and r["case"]["top"] == "hardwood" and r["case"]["angle_deg"] == 0.0]

    def ok12(rows):
        cross = any(_seeds_rule(_count(_by(rows, speed=v), lambda r: r["metrics"]["crossed"]),
                                len(_by(rows, speed=v)), 4, 5)
                    for v in {r["speed"] for r in rows} if v <= 0.3 + 1e-9)
        slow = _by(rows, speed=0.03)
        hold = _seeds_rule(_count(slow, lambda r: not r["metrics"]["crossed"]), len(slow), 4, 5)
        return cross and hold
    bars["H1.J.edge12"] = {"kind": "J", **_some_point(_per_point(edge12), ok12),
                           "threshold": "at friction 0.7, the 12 mm edge crossed at 0.3 m/s or "
                                        "slower in >= 4 of 5 seeds and held at 0.03 m/s in >= 4 of 5",
                           "outside_P": None, "cites": "3.332 H1; 3.230.A2"}
    carpet = [r for r in p2 if r["case"].get("top") == "carpet" and abs(r["speed"] - 0.2) < 1e-9]
    bars["H1.J.carpet_pitch"] = {
        "kind": "J", **_some_point(_per_cond(carpet), lambda rows: _seeds_rule(
            _count(rows, lambda r: 3.0 <= r["metrics"]["nose_up_deg"] <= 7.0), len(rows),
            *UNSTATED_SEEDS)),
        "threshold": "a 6 mm carpet-topped edge crossed square on at 0.2 m/s gives a nose-up "
                     "pitch of 3-7 degrees (seeds: 4 of 5, amendment 2)",
        "outside_P": None, "cites": "3.332 H1; 3.315 survey 1"}
    return bars


def _j_h2(runs, points):
    p2 = [r for r in runs if r["phase"] == 2 and r["metrics"].get("mode") == "forward"]
    free = [r for r in p2 if r["case"]["kind"] == "shag"]
    push = [r for r in p2 if r["case"]["kind"] == "shag_block"]
    met = []
    for pid in {r["point_id"] for r in free}:
        for sk in {r["case"]["sink_mm"] for r in free}:
            a = [r for r in free if r["point_id"] == pid and r["case"]["sink_mm"] == sk]
            b = [r for r in push if r["point_id"] == pid and r["case"]["sink_mm"] == sk]
            ok_a = _seeds_rule(_count(a, lambda r: r["metrics"].get("advance_10s_m", 0) >= 0.5),
                               len(a), *UNSTATED_SEEDS)
            ok_b = _seeds_rule(_count(b, lambda r: (r["metrics"].get("push_slip") or 0) >= 0.8),
                               len(b), *UNSTATED_SEEDS)
            if ok_a and ok_b:
                met.append(f"{pid}@{sk}mm")
    return {"H2.J": {"kind": "J", "pass": bool(met), "points_met": met, "outside_P": None,
                     "threshold": "on shag, the same point: driving free at 0.1 m/s advances "
                                  ">= 0.5 m in 10 s, and pushing a held 4 cm block its wheels "
                                  "slip >= 80 % (seeds: 4 of 5, amendment 2)",
                     "cites": "3.332 H2; 3.263"}}


def _j_h3(runs, points):
    p2 = [r for r in runs if r["phase"] == 2 and r["metrics"].get("mode") == "forward"]
    bars = {}
    board = [r for r in p2 if r["case"].get("kind") == "board" and r["case"]["floor"] == "carpet"]

    def ok_board(r):
        m = r["metrics"]
        b = m.get("bodies", {}).get("board", {})
        return (m.get("stall", False) and (m.get("stall_slip") or 0) >= 0.8
                and m.get("stall_nose_up_deg", 0) >= 1.0 and b.get("moved_m", 1.0) < 0.05)
    bars["H3.J.board"] = {"kind": "J", **_some_point(_per_cond(board), lambda rows: _seeds_rule(
        _count(rows, ok_board), len(rows), *UNSTATED_SEEDS)), "outside_P": None,
        "threshold": "on carpet friction the Rover stalls (body under 2 cm in 5 s) with wheel "
                     "slip >= 80 % and nose up >= 1 degree while the board moves under 5 cm "
                     "(seeds: 4 of 5, amendment 2)", "cites": "3.332 H3; 3.263"}
    over = [r for r in p2 if r["case"].get("tilt") == "overhang"]

    def ok_over(r):
        fc = r["metrics"]["first_contact"].get("board")
        return fc is not None and fc["part"] in ("deck", "lidar", "pt_column", "pt_head")
    bars["H3.J.overhang"] = {"kind": "J", **_some_point(_per_cond(over), lambda rows: _seeds_rule(
        _count(rows, ok_over), len(rows), *UNSTATED_SEEDS)), "outside_P": None,
        "threshold": "the top plate goes under the board's raised edge: the first contact is "
                     "above the deck, not at the nose (seeds: 4 of 5, amendment 2)",
        "provisional": True, "cites": "3.332 H3; 3.290; amendment 4: PROVISIONAL until "
                                      "3.331's D6 measures the board (step 3.338.C)"}
    shoes = [r for r in p2 if r["case"].get("kind") == "shoes"]
    bars["H3.J.shoes"] = {"kind": "J", **_some_point(_per_cond(shoes), lambda rows: _seeds_rule(
        _count(rows, lambda r: r["metrics"]["nose_up_deg"] >= 3.0 or r["metrics"].get("on_shoe")),
        len(rows), 3, 5)), "outside_P": None,
        "threshold": "the Rover's front climbs onto a shoe in >= 3 of 5 seeds (pitch >= 3 "
                     "degrees or a wheel resting on the shoe)", "cites": "3.332 H3; 3.228"}
    return bars


def _j_rep(name):
    def j(runs, points):
        p2 = [r for r in runs if r["phase"] == 2 and r["metrics"].get("mode") == "forward"]
        depth = [r["metrics"]["h12_depth"]["pass"] for r in p2]
        if not p2 or any(r["blowup"] for r in p2) or any(d is False for d in depth):
            ok = False
        else:
            ok = None if any(d is None for d in depth) else True    # unverified, not failed
        unv = [f"{r['case']} seed {r['seed']}" for r, d in zip(p2, depth) if d is None]
        return {f"{name}.J": {"kind": "J", "pass": ok, "outside_P": None,
                              "detail": {"unverified": unv},
                              "value": f"{_count(p2, lambda r: not r['blowup'])}/{len(p2)}",
                              "threshold": "each piece driven over at 0.2 m/s for 10 seeds with "
                                           "no blow-up and H12's depth bar met (F3)",
                              "cites": f"3.332 {name}"}}
    return j


def _j_h8(runs, points):
    p2 = [r for r in runs if r["phase"] == 2 and r["metrics"].get("mode") == "forward"]
    legs = [r for r in p2 if r["case"]["kind"] == "legs"]
    star = [r for r in p2 if r["case"]["kind"] == "star"]
    return {
        "H8.J.legs": {"kind": "J", **_some_point(_per_cond(legs), lambda rows: _seeds_rule(
            _count(rows, lambda r: r["metrics"].get("wedged", False)), len(rows), 3, 5)),
            "outside_P": None,
            "threshold": "driving between two legs 20 degrees off their gap's centre ends wedged "
                         "(body under 1 cm in 3 s while the wheels turn) in >= 3 of 5 seeds",
            "cites": "3.332 H8; 3.228"},
        "H8.J.highcentre": _every_point(_per_point(
            [r for r in star if abs(r["speed"] - RUNS["nav2_speed"]) < 1e-9]), lambda r: min(
            (r["metrics"].get("min_normal_share") or {"none": 1.0}).values()) < 0.10,
            "physics-required: driving onto the 4 cm spoke lifts a driven wheel (normal force "
            "under 10 % of its share) in 5 of 5 seeds at every pivot-plausible point, at "
            "nav2's 0.2 m/s (amendment 6)", "3.332 H8; amendment 6")}


def _every_point(groups, seed_ok, threshold, cites):
    """A physics-required J (amendment 6, as H9's drop): every seed at every
    point of the narrowed P, not 'some point'."""
    fails = sorted(pid for pid, rows in groups.items() if not all(seed_ok(r) for r in rows))
    return {"kind": "J", "pass": bool(groups) and not fails,
            "points_met": sorted(pid for pid in groups if pid not in fails),
            "detail": {"points_failed": fails}, "outside_P": None,
            "threshold": threshold, "cites": cites}


def _j_h9(runs, points):
    p2 = [r for r in runs if r["phase"] == 2 and r["metrics"].get("mode") == "forward"]
    ok = bool(p2) and all(r["metrics"].get("fell", False) and not r["blowup"] for r in p2)
    return {"H9.J": {"kind": "J", "pass": ok, "outside_P": None,
                     "value": f"{_count(p2, lambda r: r['metrics'].get('fell'))}/{len(p2)}",
                     "threshold": "once the centre of mass passes the edge the Rover falls "
                                  "(pitch beyond 20 degrees) in 5 of 5 seeds, no blow-up",
                     "cites": "3.332 H9"}}


def _j_h10(runs, points):
    p2 = [r for r in runs if r["phase"] == 2]
    ok = bool(p2) and not any(r["blowup"] for r in p2)
    return {"H10.J": {"kind": "J", "pass": ok, "outside_P": None,
                      "value": f"{_count(p2, lambda r: not r['blowup'])}/{len(p2)}",
                      "threshold": "kinematic bodies push the Rover with no blow-up in 10 of 10 "
                                   "seeds", "cites": "3.332 H10"}}


def _j_h0(runs, points):
    brake = [r for r in runs if r["phase"] == "brake"]
    park = [r for r in runs if r["phase"] == "park"]
    # 3.351 J1: the CoM's peak travel against the floor from the measured
    # normal force (BrakeFloor); R1's net-travel reading kept as a count
    # a brake recorded before J1 (R1's records: no CoM metrics) keeps R1's rule
    j1 = [r for r in brake if "com_peak_m" in r["metrics"]]
    short = [r for r in j1
             if r["metrics"]["com_peak_m"] < (1.0 - FLOOR_TOL) * r["metrics"]["floor_measured_m"]]
    short += [r for r in brake if "com_peak_m" not in r["metrics"]
              and r["metrics"]["stop_m"] < r["metrics"]["floor_m"]]
    no_imp = [r for r in j1 if r["metrics"].get("fn_impulse_over_mgT") is None]
    imp = [r for r in j1 if r["metrics"].get("fn_impulse_over_mgT") is not None and abs(
        r["metrics"]["fn_impulse_over_mgT"] - 1.0) > IMPULSE_TOL]
    short_r1 = [r for r in brake if r["metrics"]["stop_m"] < r["metrics"]["floor_m"]]
    return {
        "H12.friction_floor": {"kind": "gate", "pass": bool(brake) and not short and not imp,
                               "value": len({id(r) for r in short + imp}),
                               "detail": {"r1_net_travel_short": len(short_r1),
                                          "short_of_floor": len(short),
                                          "normal_impulse_off": len(imp),
                                          "normal_impulse_not_recorded": len(no_imp)},
                               "threshold": "a stop is never shorter than v^2/2 mu g on H0 "
                                            "(3.351 J1: the CoM's peak >= 0.98 of the floor "
                                            "integrated from the measured normal force)",
                               "cites": "3.332 H0, H12; 3.351 J1"},
        "H12.park": {"kind": "gate", "pass": bool(park) and all(
            r["metrics"]["drift_mm"] <= 1.0 for r in park),
            "value": max((r["metrics"]["drift_mm"] for r in park), default=None),
            "threshold": "parked 60 s, drift <= 1 mm", "cites": "3.332 H12"},
        "H0.R.braking": {"kind": "R", "pass": None,
                         "detail": {f"{r['point_id']}|{r['speed']}": r["metrics"]["stop_m"]
                                    for r in brake},
                         "cites": "3.332 H0 (a record, not a gate)"}}


_J = {"H0": _j_h0, "H1": _j_h1, "H2": _j_h2, "H3": _j_h3, "H5": _j_rep("H5"),
      "H6": _j_rep("H6"), "H8": _j_h8, "H9": _j_h9, "H10": _j_h10}


def _extras(run, scene, rows, heading) -> dict:
    """The per-scene metrics a J or an R reads that scene_metrics does not
    (forward runs)."""
    k, m = scene.case.get("kind"), {}
    driven = C.driven_wheels(run.point)
    if scene.name == "H2" and k == "shag" and len(rows) > 1:
        w = window(rows, rows[0]["t"], rows[0]["t"] + 10.0)
        a = _along(w, heading)
        m["advance_10s_m"] = float(a[-1] - a[0])
    if scene.name == "H2" and k == "shag_block":
        fc = run.rec.first.get("held_block")
        m["push_slip"] = slip(window(rows, fc[0], math.inf), driven) if fc else None
    if scene.name == "H3" and k == "board":
        found, t0 = stalled(rows, driven, 5.0, 0.02)
        m["stall"] = found
        if found:
            w = window(rows, t0, t0 + 5.0)
            m["stall_slip"], m["stall_nose_up_deg"] = slip(w, driven), nose_up_deg(w)
    if scene.name == "H3" and k == "shoes":
        m["on_shoe"] = any(nm.startswith("shoe") for _, nm in run.rec.resting)
    if scene.name == "H8" and k == "legs":
        m["wedged"] = stalled(rows, driven, 3.0, 0.01)[0]
    if scene.name == "H9" and rows:
        along = _along(rows, heading) + run.point["com_x"]
        edge = P["scenes"]["H9"]["edge_x"]
        m["fell"] = any(abs(math.degrees(r["pitch"])) > 20.0
                        for r, x in zip(rows, along) if x > edge)
    if scene.name in ("H4", "H7") and len(rows) > 1:
        yaw = np.unwrap([r["yaw"] for r in rows])
        m["yaw_change_deg"] = float(math.degrees(yaw[-1] - yaw[0]))
    return m


# -- fresh-process repeatability (H12, E5, E8) ------------------------------------------

def _first_point(engine, variant, compliant):
    """The first pivot-plausible point, else the nominal point -- said in the
    record's notes, since the narrowing may not have judged it plausible."""
    try:
        return plausible_points(engine, variant, "plausible", compliant)[0]
    except (SystemExit, IndexError) as e:
        NOTES.append(f"no pivot-plausible point available ({str(e) or 'none plausible'}); "
                     "this check ran at the nominal point, which the narrowing may not hold")
        return C.nominal_point(P)


def t_hashone(Sim, variant, scene_name="H1", point=None, **_):
    """One run for H12's fresh-process hash: the scene's J case, seed 0, 2 m
    at 0.3 m/s (0.2 on H5), then a 2 s pivot; the state's sha256 every 0.1 s."""
    point = point or C.nominal_point(P)
    case = ({"kind": "step", "height": 0.012, "top": "hardwood", "angle_deg": 0.0}
            if scene_name == "H1" else {"kind": "towel"})
    v = 0.3 if scene_name == "H1" else 0.2
    run = Run(Sim, S.build(scene_name, P, point, case), point, variant, 0)
    h = C.StateHasher(run.sim)
    watch = lambda rn: h(rn.sim)   # noqa: E731
    run.settle()
    run.drive(v)
    run.run_for(2.0 / v, watch)
    run.drive(0.0, 1.0)
    run.run_for(2.0, watch)
    run.close()
    return {"digest": h.hexdigest()}


def _fresh(engine, variant, child, n, extra=()) -> list[str]:
    digests = []
    for _ in range(n):
        r = subprocess.run([sys.executable, str(HERE / "protocol.py"), engine, child,
                            "--variant", variant, *extra], capture_output=True, text=True,
                           check=True)
        digests.append(json.loads(r.stdout.strip().splitlines()[-1])["digest"])
    return digests


def t_hash(Sim, variant, engine=None, quick=False, compliant=True, **_):
    """H12: 'H1's and H5's scenes identical to the bit over 10 fresh processes'."""
    n = 3 if quick else 10
    pt = _first_point(engine, variant, compliant)
    bars, runs = {}, []
    for sc in ("H1", "H5"):
        d = _fresh(engine, variant, "hashone", n, ("--scene", sc, "--point", json.dumps(pt)))
        same = sum(x == d[0] for x in d)
        bars[f"H12.hash.{sc}"] = {"kind": "gate", "pass": same == n, "value": f"{same}/{n}",
                                  "threshold": "identical to the bit over 10 fresh processes",
                                  "detail": {"digests": d}, "cites": "3.332 H12"}
    return {"points": [{"id": C.point_id(pt), "point": pt, "plausible": None}], "runs": runs,
            "bars": bars, "pass": all(b["pass"] for b in bars.values())}


def _digest_obj(h, obj) -> None:
    h.update(json.dumps(obj, sort_keys=True, default=_jsonable).encode())


def _jsonable(o):
    if isinstance(o, np.ndarray):
        return [_jsonable(x) for x in o.tolist()] if o.dtype == object else \
            hashlib.sha256(np.ascontiguousarray(o).tobytes()).hexdigest()
    if isinstance(o, (np.floating, np.integer, np.bool_)):
        return o.item()
    if isinstance(o, float):
        return repr(o)
    return str(o)


# E5: each fault judged in scenes where it can act (the orchestrator,
# 2026-12-05): an inert scene is 'not applicable here', never 'applies'
E5_SCENES = {
    "H3-shoes": ("H3", {"kind": "shoes"}),                     # dark shoes, detector classes, near zone
    "G": ("G", {"floor": "polished_hardwood", "curtains": False}),   # glossy floor, windows
    "H8-sofa": ("H8", {"kind": "sofa"}),                       # dark fabric in the scan plane
}
E5_DEFAULT = ("H3-shoes", "G")
E5_FAULT_SCENES = {
    "scan:dropout_dark": ("H8-sofa",),     # nothing dark in the 12 cm scan plane of H3 or G
    "scan:dropout_glossy": ("G",),
    "depth:dropout_dark": ("H3-shoes",),
    "camera:recall": ("H3-shoes",),        # no detector-class object within 1.8 m in G
}


def _e5_scenes(key: str) -> tuple:
    return E5_FAULT_SCENES.get(key, E5_DEFAULT)


def _fault_spec(faults_mod, which: str) -> dict:
    """E5's spec, {sensor: {fault: on}} (ADAPTER.md): 'all' every fault the
    layer lists (faults.FAULTS), 'none' none, or one 'sensor:fault'."""
    table = getattr(faults_mod, "FAULTS", {})
    if which in ("none", "none:age"):          # none:age: no fault, sampled every step
        return {}
    if which == "all":
        return {s: {f: True for f in fs} for s, fs in table.items()}
    s, f = which.split(":", 1)
    return {s: {f: True}}


def t_e5one(Sim, variant, point=None, fault="all", scene_key="H3-shoes", **_):
    """One E5 run, seeded: E5_SCENES[scene_key] approached at 0.2 m/s with
    the faults `fault` asks for; the digest of every sensor reading at
    decision time (20 Hz; every physics step for an `age` fault, so a
    shifted frame grid shows) and the state."""
    sl = sensor_layer()
    if sl is None:
        return {"digest": "no-sensor-layer"}
    point = point or C.nominal_point(P)
    name, case = E5_SCENES[scene_key]
    scene = S.build(name, P, point, case)
    spec = _fault_spec(sl["faults"], fault)
    rig = sl["sensors"].Rig(P, point, scene, faults=sl["faults"].Faults(P, spec, 7), seed=7)
    run = Run(Sim, scene, point, variant, 0, rig=rig)
    h = hashlib.sha256()
    every = 1 if fault.endswith(":age") else max(1, int(round(0.05 / run.sim.dt)))
    k = [0]

    def watch(rn):
        k[0] += 1
        if k[0] % every == 0:
            _digest_obj(h, rig.read())
            h.update(rn.sim.state_bytes())
        return True
    run.settle()
    run.drive(0.2)
    run.run_for(3.0, watch)
    run.close()
    return {"digest": h.hexdigest()}


def t_e5(Sim, variant, engine=None, quick=False, compliant=True, **_):
    """E5: every fault applies, and a seeded run is bit-identical in 10
    fresh processes."""
    if sensor_layer() is None:
        return _no_sensors("E5")
    n = 3 if quick else 10
    pt = _first_point(engine, variant, compliant)
    pj = ("--point", json.dumps(pt))
    d = _fresh(engine, variant, "e5one", n, pj)
    same = sum(x == d[0] for x in d)
    # 'every fault applies': each fault alone changes the readings against a
    # fault-free run, in one of E5_SCENES (dark and glossy surfaces, the
    # camera's classes, the near zone)
    table = getattr(sensor_layer()["faults"], "FAULTS", {})
    known = {f"{s}:{f}" for s, fs in table.items() for f in fs}
    for missing in sorted(set(E5_FAULT_SCENES) - known):
        NOTES.append(f"E5's scene choice names {missing!r}, which the sensor layer's FAULTS "
                     "does not list: its mapping does not apply")
    clean = {}                     # (scene, every-step?) -> the fault-free digest
    applies, where = {}, {}
    for s, fs in table.items():
        for f in fs:
            key = f"{s}:{f}"
            where[key] = {}
            for sk in _e5_scenes(key):
                ck = (sk, f == "age")
                if ck not in clean:
                    clean[ck] = _fresh(engine, variant, "e5one", 1, pj + (
                        "--fault", "none:age" if f == "age" else "none", "--scene-key", sk))[0]
                got = _fresh(engine, variant, "e5one", 1,
                             pj + ("--fault", key, "--scene-key", sk))[0]
                where[key][sk] = "applies" if got != clean[ck] else "not applicable here"
            applies[key] = "applies" in where[key].values()
    ok = same == n and bool(applies) and all(applies.values())
    bars = {"E5": {"kind": "gate", "pass": ok, "value": f"{same}/{n} identical; "
                   f"{sum(applies.values())}/{len(applies)} faults apply",
                   "threshold": "every fault applies, and a seeded run is bit-identical in 10 "
                                "fresh processes (H12)",
                   "detail": {"digests": d, "applies": applies, "where": where},
                   "cites": "3.332 E5; scenes per fault, the orchestrator 2026-12-05"}}
    return {"points": [{"id": C.point_id(pt), "point": pt, "plausible": None}], "runs": [],
            "bars": bars, "pass": ok}


def _no_sensors(bar):
    return {"points": [], "runs": [], "notes": ["the sensor layer is not on this branch"],
            "bars": {bar: {"kind": "gate", "pass": None,
                           "detail": {"why": "harness/sensors.py and friends absent"}}},
            "pass": None}


# -- E1, E1b, E7, E8 (the sensor layer on the engine's primitives) ------------------------

class _RefSim:
    """The Sim with its ray cast replaced by the analytic answer key, so the
    sensor layer builds E1's reference readings exactly as it builds the
    engine's."""

    def __init__(self, sim, ref, scene):
        self._sim, self._ref, self._scene = sim, ref, scene

    def __getattr__(self, k):
        return getattr(self._sim, k)

    def cast_rays(self, origins, dirs, max_range, include_self=False):
        return self._ref.cast_rays(P, self._scene, self._sim.chassis(), origins, dirs, max_range,
                                   include_self=include_self)


def _agree(a, b, tol=0.01) -> float:
    a, b = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    if a.size == 0:
        return 1.0
    both = np.isfinite(a) & np.isfinite(b)
    close = np.zeros(a.shape, dtype=bool)
    close[both] = np.abs(a[both] - b[both]) <= tol
    return float((close | (np.isinf(a) & np.isinf(b))).mean())


def t_e1(Sim, variant, engine=None, quick=False, compliant=True, **_):
    """E1: in H1-H10 and G, from seeded static poses along each approach,
    the engine-built scan and depth against the analytic cast (>= 99 % within
    1 cm), and every hurdle present in exactly the sensors the reference
    sees it in (the fusion map)."""
    sl = sensor_layer()
    if sl is None:
        return _no_sensors("E1")
    pt = _first_point(engine, variant, compliant)
    runs, worst = [], {"scan": 1.0, "depth": 1.0}
    presence_ok = True
    for name in S.SCENES:
        if name in ("H0", "H11"):
            continue
        for case in (S.cases(name, P)[:1] if quick else S.cases(name, P)):
            scene = S.build(name, P, pt, case)
            names = {b.name for b in scene.bodies if not b.name.startswith("wall")}
            for d in (0.0, 0.2, 0.4):
                x, y, yaw = scene.start
                pose = (x + d * math.cos(yaw), y + d * math.sin(yaw), yaw)
                sim = Sim(P, scene, pt, variant=variant, pose=pose, seed=0)
                rig = sl["sensors"].Rig(P, pt, scene, seed=0)
                eng = rig.snapshot(sim)
                ref = sl["sensors"].Rig(P, pt, scene, seed=0).snapshot(
                    _RefSim(sim, sl["reference"], scene))
                sim.close()
                a_scan = _agree(eng["scan"]["ranges"], ref["scan"]["ranges"])
                a_depth = _agree(eng["depth"]["image"], ref["depth"]["image"])
                pe, pr = seen_by(eng, names), seen_by(ref, names)
                same = pe == pr
                presence_ok &= same
                worst = {"scan": min(worst["scan"], a_scan), "depth": min(worst["depth"], a_depth)}
                runs.append({"scene": name, "case": case, "point_id": C.point_id(pt), "seed": 0,
                             "phase": "static", "blowup": False,
                             "metrics": {"ahead_m": d, "scan_agree": a_scan, "depth_agree": a_depth,
                                         "presence_engine": pe, "presence_ref": pr,
                                         "presence_same": same}})
    ok = worst["scan"] >= 0.99 and worst["depth"] >= 0.99 and presence_ok
    bars = {"E1": {"kind": "gate", "pass": ok, "value": worst,
                   "threshold": "every hurdle in exactly the sensors the fusion map names; >= 99 % "
                                "of scan rays and depth pixels within 1 cm of the analytic answer",
                   "cites": "3.332 E1"}}
    return {"points": [{"id": C.point_id(pt), "point": pt, "plausible": None}], "runs": runs,
            "bars": bars, "pass": ok}


def _pixel_rays(pos, rot, hfov_deg, w, h, stride=4):
    f = (w / 2) / math.tan(math.radians(hfov_deg) / 2)
    us = np.arange(0, w, stride) + 0.5 - w / 2
    vs = np.arange(0, h, stride) + 0.5 - h / 2
    uu, vv = np.meshgrid(us, vs)
    local = np.stack([np.full_like(uu, f), -uu, -vv], axis=-1).reshape(-1, 3)
    d = local @ rot.T
    return np.repeat(pos[None], len(d), axis=0), d / np.linalg.norm(d, axis=1, keepdims=True)


def t_e1b(Sim, variant, engine=None, quick=False, compliant=True, **_):
    """E1b: the pan-tilt view at pan +/-90 and tilt -30..+90 with the chassis
    masking what it hides: IoU >= 0.95 against the analytic mask (gate); the
    floor area visible behind the rear bumper at 66, 120 and 160 degrees
    (score)."""
    sl = sensor_layer()
    if sl is None:
        return _no_sensors("E1b")
    pt = _first_point(engine, variant, compliant)
    cam = P["rover"]["pt_camera"]
    scene = S.build("H0", P, pt, {"layout": "open"})
    sim = Sim(P, scene, pt, variant=variant, pose=C.seed_pose(0, *scene.start, P=P), seed=0)
    ch = sim.chassis()
    tilts = (-30.0, 90.0) if quick else (-30.0, 0.0, 30.0, 60.0, 90.0)
    ious, area = {}, {}
    for pan in (-90.0, 90.0):
        for tilt in tilts:
            e = np.asarray(sl["sensors"].chassis_mask(sim, P, math.radians(pan), math.radians(tilt),
                                                      cam["hfov_deg"]), dtype=bool)
            r = np.asarray(sl["reference"].chassis_mask(P, math.radians(pan), math.radians(tilt),
                                                        cam["hfov_deg"], e.shape[1], e.shape[0]),
                           dtype=bool)
            u = (e | r).sum()
            ious[f"{pan:+.0f}|{tilt:+.0f}"] = 1.0 if u == 0 else float((e & r).sum() / u)
        for fov in cam["e1b_hfov_deg"]:
            pos, rot = C.sensor_pose(P, ch, "pt_camera", pan=math.radians(pan), tilt=math.radians(-30.0))
            o, d = _pixel_rays(pos, rot, fov, cam["width"], cam["height"])
            dist, body, _ = sim.cast_rays(o, d, 5.0, include_self=True)
            hit = np.isfinite(dist) & (np.asarray(body, dtype=object) == "floor")
            pts = o[hit] + d[hit] * dist[hit][:, None]
            Rb = C.quat_to_mat(ch["quat"])
            local = (pts - [ch["x"], ch["y"], ch["z"]]) @ Rb
            behind = local[local[:, 0] < -ROVER_HALF_LEN]
            cells = {(int(math.floor(a / 0.01)), int(math.floor(b / 0.01))) for a, b in behind[:, :2]}
            area[f"{pan:+.0f}|{fov:.0f}"] = len(cells) * 1e-4
    sim.close()
    ok = min(ious.values()) >= 0.95
    bars = {"E1b": {"kind": "gate", "pass": ok, "value": min(ious.values()), "detail": ious,
                    "threshold": "the chassis mask matches an analytic cast of the CAD, IoU >= 0.95",
                    "cites": "3.332 E1b"},
            "E1b.area": {"kind": "score", "pass": None, "detail": area,
                         "threshold": "floor area visible behind the rear bumper at pan +/-90 "
                                      "(m^2, 1 cm cells, tilt -30, stride-4 rays)",
                         "cites": "3.332 E1b"}}
    return {"points": [{"id": C.point_id(pt), "point": pt, "plausible": None}], "runs": [],
            "bars": bars, "pass": ok}


GLARE_ROVER = (0.35, 0.27, 0.32, 0.47, 0.91, 0.95, 0.35, 0.07, 0.02, 0.01)


def t_e7(Sim, variant, engine=None, quick=False, compliant=True, **_):
    """E7: the engine's primitives (rays from any point, a material tag per
    surface; the lights are the scene's) -- the gate -- then our glare model's
    bands in G, recorded per engine against the Rover's."""
    sl = sensor_layer()
    pt = _first_point(engine, variant, compliant)
    rng = np.random.default_rng(332)
    runs, prim_ok, bands = [], True, {}
    for case in S.cases("G", P):
        scene = S.build("G", P, pt, case)
        sim = Sim(P, scene, pt, variant=variant, pose=C.seed_pose(0, *scene.start, P=P), seed=0)
        lx, ly, lz = P["scenes"]["G"]["room"]
        o = rng.uniform([0.3, 0.3, 0.05], [lx - 0.3, ly - 0.3, 1.5], size=(200, 3))
        d = rng.normal(size=(200, 3))
        dist, body, mat = sim.cast_rays(o, d, 10.0)
        tags = {b.name: b.material.name for b in scene.bodies}
        tags["floor"] = scene.floor.name
        good = [str(m) == tags.get(str(b), "") for b, m, x in zip(body, mat, dist) if np.isfinite(x)]
        share = float(np.mean(good)) if good else 0.0
        if sl is not None:
            ref = _RefSim(sim, sl["reference"], scene)
            rd, rb, _ = ref.cast_rays(o, d, 10.0)
            share = min(share, _agree(dist, rd))
            ch = sim.chassis()
            bands[json.dumps(case, sort_keys=True)] = sl["glare"].bands(
                sim, P, scene, ch, math.radians(P["scenes"]["G"]["camera_tilt_deg"]))
        prim_ok &= share >= 0.99
        runs.append({"scene": "G", "case": case, "point_id": C.point_id(pt), "seed": 0,
                     "phase": "static", "blowup": False, "metrics": {"primitive_agree": share}})
        sim.close()
    bars = {"E7.primitives": {"kind": "gate", "pass": prim_ok,
                              "threshold": "rays cast from any point, a material tag per surface, "
                                           "light positions (>= 99 % of rays agree)",
                              "cites": "3.332 E7"}}
    if sl is not None:
        main = bands.get(json.dumps(S.cases("G", P)[0], sort_keys=True), {})
        b = main.get("bands") or []
        within = len(b) == 10 and all(abs(x - y) <= 0.2 for x, y in zip(b, GLARE_ROVER))
        matte = [v for k, v in bands.items() if k != json.dumps(S.cases("G", P)[0], sort_keys=True)]
        bars["E7.bands"] = {"kind": "score", "pass": None, "detail": {
            "bands": b, "rover": GLARE_ROVER, "within_0_2": within,
            "ring_reads_0": main.get("ring") == 0,
            "phantom_50_60cm": (main.get("phantom_m") is not None and 0.5 <= main["phantom_m"] <= 0.6),
            "matte_or_curtains_return_floor": all(v.get("phantom_m") is None for v in matte)},
            "threshold": "each band within 0.2 of the Rover's; the ring reads 0 of 30; a "
                         "reflection reads as a below-floor run 50-60 cm out; matte floor or "
                         "drawn curtains return the floor (judged once, on our layer)",
            "cites": "3.332 E7"}
    return {"points": [{"id": C.point_id(pt), "point": pt, "plausible": None}], "runs": runs,
            "bars": bars, "pass": prim_ok}


def t_e8one(Sim, variant, point=None, **_):
    sl = sensor_layer()
    if sl is None:
        return {"digest": "no-sensor-layer"}
    point = point or C.nominal_point(P)
    scene = S.build("H0", P, point, {"layout": "open"})
    pack = sl["battery"].Pack(P, 7, dip={"v": 1.5, "ms": 100})
    run = Run(Sim, scene, point, variant, 0)
    h = hashlib.sha256()

    def watch(rn):
        pack.on_step(rn.sim)
        h.update(repr(pack.v).encode())
        return True
    run.settle()
    run.drive(0.2)
    run.run_for(3.0, watch)
    run.close()
    return {"digest": h.hexdigest()}


def t_e8(Sim, variant, engine=None, quick=False, compliant=True, **_):
    """E8: the engine gives each wheel's torque and speed every step (the
    gate); our pack model's sag and dip, judged once on our layer, and its
    seeded repeatability in fresh processes."""
    sl = sensor_layer()
    pt = _first_point(engine, variant, compliant)
    scene = S.build("H0", P, pt, {"layout": "open"})
    run = Run(Sim, scene, pt, variant, 0)
    pack = sl["battery"].Pack(P, 7) if sl is not None else None
    vs = []

    def watch(rn):
        if pack is not None:
            pack.on_step(rn.sim)
            vs.append(pack.v)
        return True
    run.settle()
    v_rest = pack.v if pack is not None else None
    run.drive(0.2)
    run.run_for(5.0 if quick else 10.0, watch)
    ok = run.rec.torque_ok
    run.close()
    bars = {"E8.signal": {"kind": "gate", "pass": ok,
                          "threshold": "each wheel's torque and speed every step",
                          "cites": "3.332 E8"}}
    if pack is not None:
        n = 3 if quick else 10
        d = _fresh(engine, variant, "e8one", n, ("--point", json.dumps(pt)))
        tail = vs[len(vs) // 2:]
        sag = (v_rest - float(np.mean(tail))) if tail else None
        bars["E8.pack"] = {"kind": "score", "pass": None, "detail": {
            "sag_v": sag, "cruise_v": float(np.mean(tail)) if tail else None,
            "repeatable": len(set(d)) == 1, "digests": d},
            "threshold": "cruising sag 0.5-0.6 V at 11.1-11.8 V; the start dip swept; "
                         "bit-repeatable with the dip seeded (judged once, on our layer)",
            "cites": "3.332 E8"}
    return {"points": [{"id": C.point_id(pt), "point": pt, "plausible": None}], "runs": [],
            "bars": bars, "pass": ok}


def t_hold(Sim, variant, points, quick=False, **_):
    """H1's actual hold speed (R): per height and point, square on, seed 0,
    from 0.03 to 0.50 m/s in 0.05 steps, then 0.01 steps within 0.05 of the
    change."""
    hs = RUNS["hold_search"]
    coarse = list(np.round(np.arange(hs["from"], hs["to"] + 1e-9, hs["step"]), 3))
    runs, out = [], {}
    heights = P["scenes"]["H1"]["heights"][:1] if quick else P["scenes"]["H1"]["heights"]
    for core in points:
        for hgt in heights:
            case = {"kind": "step", "height": hgt, "top": "hardwood", "angle_deg": 0.0}
            scene = S.build("H1", P, core, case)

            def crosses(v):
                run = Run(Sim, scene, core, variant, 0)
                run.settle()
                t0 = run.sim.time
                run.drive(v)
                run.run_for(_duration(scene, v))
                rows = window(run.rec.samples, t0, math.inf)
                c = crossed_edge(rows, scene.start[2], _h1_edge_along(scene))
                runs.append({"scene": "H1", "case": case, "point_id": C.point_id(core), "seed": 0,
                             "phase": "hold", "speed": float(v), "blowup": run.rec.blowup,
                             "metrics": {"crossed": c}})
                run.close()
                return c
            res = [(v, crosses(v)) for v in (coarse[:2] if quick else coarse)]
            change = next((v for (u, a), (v, b) in zip(res, res[1:]) if a != b), None)
            fine = {}
            if change is not None and not quick:
                for v in np.round(np.arange(change - hs["fine_window"], change + 1e-9, hs["fine"]), 3):
                    if v >= hs["from"]:
                        fine[float(v)] = crosses(float(v))
            held = [v for v, c in list(res) + list(fine.items()) if not c]
            out[f"{C.point_id(core)}|{hgt}"] = max(held) if held else None
    bars = {"H1.R.hold_speed": {"kind": "R", "pass": None, "detail": out,
                                "threshold": "the highest speed that still holds, per height and "
                                             "point", "cites": "3.332 H1 (3.329.C's K4b)"}}
    return {"points": [{"id": C.point_id(p), "point": p, "plausible": True} for p in points],
            "runs": runs, "bars": bars, "pass": None}


# -- the CLI ---------------------------------------------------------------------

TESTS = ("pivot", *S.SCENES, "hold", "hash", "e1", "e1b", "e5", "e7", "e8",
         "hashone", "e5one", "e8one")


def _parse_shard(text: str) -> tuple[int, int]:
    try:
        i, n = (int(x) for x in text.split("/"))
    except ValueError:
        raise SystemExit(f"--shard {text!r}: want i/n, e.g. 3/8")
    if not (n >= 1 and 0 <= i < n):
        raise SystemExit(f"--shard {text!r}: need 0 <= i < n")
    return i, n


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["merge-shards"]:
        # protocol.py merge-shards --out RECORD SHARD... (no engine needed)
        mp = argparse.ArgumentParser(prog="protocol.py merge-shards")
        mp.add_argument("--out", required=True)
        mp.add_argument("shards", nargs="+")
        m = mp.parse_args(argv[1:])
        try:
            docs = [json.loads(Path(f).read_text()) for f in m.shards]
        except (OSError, ValueError) as e:
            raise SystemExit(f"merge: a shard file does not read: {e}")
        rec = merge_shards(docs)
        out = Path(m.out).resolve()
        if out.name != f"{rec['test']}-{rec['variant']}.json" or out.parent.name != rec["engine"]:
            raise SystemExit(f"merge: --out must be <results>/{rec['engine']}/{rec['test']}-"
                             f"{rec['variant']}.json (the page reads a record by its folder and "
                             f"name), not {out}")
        _write(out, json.dumps(_plain(rec)))
        # an earlier failure of this scene, sharded or not, is superseded now
        stale = [*out.parent.glob(f"{rec['test']}-{rec['variant']}.s*of*.error.json"),
                 out.with_name(out.stem + ".error.json")]
        for f in stale:
            if f.exists():
                f.unlink()
                print(f"removed {f.name} (the merged record supersedes it)")
        print(f"merged {len(m.shards)} shards into {m.out}: {len(rec['runs'])} runs, "
              f"pass {rec['pass']}")
        return
    ap = argparse.ArgumentParser()
    ap.add_argument("engine")
    ap.add_argument("test", choices=TESTS + ("variants", "subset"))
    ap.add_argument("--variant")
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--out")
    ap.add_argument("--points")
    ap.add_argument("--shard", help="i/n: amendment 13 only, one scene's units k %% n == i "
                                    "to a shard file at --out (3.338.G); merge-shards builds "
                                    "the record")
    ap.add_argument("--plan", choices=("frozen", "a13"), default="frozen",
                    help="a13: amendment 13's fixed run set (3.338) from the committed subset")
    ap.add_argument("--scene", default="H1")
    ap.add_argument("--point")
    ap.add_argument("--fault", default="all")
    ap.add_argument("--scene-key", default="H3-shoes", choices=sorted(E5_SCENES))
    a = ap.parse_args(argv)
    Sim = load(a.engine)
    if a.test == "variants":
        print(json.dumps({"variants": list(Sim.VARIANTS), "compliant": Sim.COMPLIANT,
                          "compliant_variants": [v for v in Sim.VARIANTS
                                                 if C.compliant_variant(Sim, v)],
                          "render": Sim.CAN_RENDER, "depth": Sim.CAN_DEPTH}))
        return
    variant = a.variant or Sim.VARIANTS[0]
    point = json.loads(a.point) if a.point else None
    compliant = C.compliant_variant(Sim, variant)
    why = getattr(Sim, "NOT_COMPLIANT_WHY", {}).get(variant)
    if why and not compliant:
        NOTES.append(f"variant {variant!r} runs P's rigid end only: {why}")
    if a.test == "subset":
        doc, sha = subset_points(a.engine, variant, compliant)
        print(json.dumps({"subset": str(subset_path(a.engine, variant)), "sha256": sha,
                          "n_plausible": doc["n_plausible"], "cover_count": doc["cover_count"],
                          "n_subset": doc["n_subset"], "n_anchors": doc["n_anchors"]}))
        return
    a13 = a.plan == "a13"
    shard = _parse_shard(a.shard) if a.shard else None
    if shard and not (a13 and a.test in S.SCENES and a.out):
        raise SystemExit("--shard needs --plan a13, a scene test (not hold or a check) and --out "
                         "(3.338.G)")
    if a13 and a.quick:
        raise SystemExit("--plan a13 is refused with --quick: amendment 13 never rescales seeds")
    if a13 and a.points:
        raise SystemExit("--plan a13 fixes its points from the subset file; --points is refused")
    if a13 and not (a.test in S.SCENES or a.test == "hold"):
        raise SystemExit(f"--plan a13 applies to the scenes and hold, not {a.test!r}")
    a.points = a.points or "plausible"
    kw = {"quick": a.quick, "compliant": compliant, "engine": a.engine}
    t0 = time.perf_counter()
    if a.test in ("hashone", "e5one", "e8one"):
        fn = {"hashone": t_hashone, "e5one": t_e5one, "e8one": t_e8one}[a.test]
        print(json.dumps(fn(Sim, variant, scene_name=a.scene, point=point, fault=a.fault,
                            scene_key=a.scene_key)))
        return
    if a.test == "pivot":
        res = t_pivot(Sim, variant, **kw)
    elif a13:
        sets, prov = a13_sets(a.engine, variant, compliant)
        if a.test == "hold":            # amendment 13: t_hold at S only
            res = t_hold(Sim, variant, sets["B"], **kw)
            cov = {"plan": A13, "pi": len(sets["A"]), "subset": len(sets["B"]),
                   "anchors": len(sets["C"]), **prov}
            res.update(plan=A13, coverage=cov)
            for bar in res["bars"].values():
                bar["scope"] = "run_set"
                bar["coverage"] = {"plan": A13, "tiers": [],
                                   "text": f"at S: {len(sets['B'])} of {len(sets['A'])} points"}
        elif shard:
            res = _t_scene_a13(Sim, variant, a.test, sets, sensor_layer(), prov, shard=shard)
        else:
            res = t_scene(Sim, variant, a.test, sets["A"], sl=sensor_layer(), plan=A13,
                          sets=sets, subset=prov, **kw)
    elif a.test in S.SCENES or a.test == "hold":
        pts = plausible_points(a.engine, variant, a.points, compliant, quick=a.quick)
        if not pts:
            raise SystemExit(f"no points of P to search ({a.points!r}): an engine with no "
                             "pivot-plausible point is out (3.332, decision rule 1)")
        if a.test == "hold":
            res = t_hold(Sim, variant, pts, **kw)
        else:
            res = t_scene(Sim, variant, a.test, pts, sl=sensor_layer(), **kw)
    else:
        res = {"hash": t_hash, "e1": t_e1, "e1b": t_e1b, "e5": t_e5, "e7": t_e7,
               "e8": t_e8}[a.test](Sim, variant, **kw)
    probe = Sim(P, S.build("H0", P, C.nominal_point(P), {"layout": "open"}),
                C.nominal_point(P), variant=variant)
    settings, dt = probe.settings(), float(probe.dt)
    probe.close()
    started = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())   # as before 3.338.G
    if shard:
        doc = {"schema": SHARD_SCHEMA, "engine": a.engine, "variant": variant, "test": a.test,
               "commit": _commit(), "params_fingerprint": C.params_fingerprint(P),
               "settings": settings, "dt": dt, "adapter_source": adapter_hash(Sim),
               "harness_source": harness_source(),
               "plan": A13, "coverage": res["coverage"], "notes": _record_notes({}),
               "started_utc": started, "wall_s": time.perf_counter() - t0,
               "shard": res["shard"], "done": res["done"]}
        text = json.dumps(_plain(doc))
        _write(a.out, text)
        print(f"shard {shard[0]}/{shard[1]}: {len(res['done'])} of {res['shard']['units']} units, "
              f"{sum(len(u['runs']) for u in res['done'])} runs -> {a.out}")
        return
    rec = _record(a.engine, variant, a.test, res, _commit(), settings, dt, a.quick, started,
                  time.perf_counter() - t0, _record_notes(res))
    text = json.dumps(_plain(rec))
    if a.out:
        _write(a.out, text)
    print(text)


def _plain(o):
    """JSON-ready: numpy scalars and arrays to Python, tuples to lists,
    non-finite floats kept (json writes them as NaN/Infinity)."""
    if isinstance(o, dict):
        return {str(k): _plain(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_plain(v) for v in o]
    if isinstance(o, np.ndarray):
        return _plain(o.tolist())
    if isinstance(o, (np.floating,)):
        return float(o)
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, np.bool_):
        return bool(o)
    return o


def _commit():
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=HERE, capture_output=True,
                              text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


if __name__ == "__main__":
    main()
