# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.332.R1 (harness 3.338.A): what every engine's adapter, the sensor layer
and the protocol share -- the parameters, the CAD Rover's mass model, the
grid over P, the start poses a seed gives, the sensors' mounts, the blow-up
test, the calibration cache, the video pipe, and the adapter conformance
check (ADAPTER.md).

Pure Python and numpy, so it runs in every engine's own environment. Kept
from 3.329.A1's bake-off (evaluations/mujoco-3329/engines/bakeoff/common.py
and protocol.py): seed_pose, blown, scan_reference, params_fingerprint with
the calibration cache, the fresh-process state hash and the ffmpeg pipe.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import math
import numbers
import os
import random
import subprocess
from contextlib import contextmanager
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
EVAL = HERE.parent                      # evaluations/engine-reeval-3332/
ROOT = EVAL.parent.parent               # the repository
ROUND_DIR = EVAL / "R1"                 # 3.332's results layout
ENGINES = ("mujoco", "drake", "genesis", "chrono")
WHEELS = ("L0", "L1", "L2", "R0", "R1", "R2")   # L = +y; 0 = the front axle
DRIVEN = {"outer4": ("L0", "L2", "R0", "R2"), "all6": WHEELS}
SCHEMA_VERSION = "r1/1"


# -- parameters ----------------------------------------------------------------

def params() -> dict:
    return json.loads((HERE / "params.json").read_text())


def placeholders(P: dict) -> list[str]:
    """The dotted keys whose values are [PLACEHOLDER]s (F4)."""
    return list(P["_placeholder"])


def lookup(P: dict, dotted: str):
    node = P
    for k in dotted.split("."):
        node = node[k]
    return node


def resolve(value, point: dict | None):
    """A params value, or 'P:<axis>' read from the run's point of P."""
    if isinstance(value, str) and value.startswith("P:"):
        axis = value[2:]
        if point is None or axis not in point:
            raise KeyError(f"{value!r} needs the point's {axis!r}")
        return point[axis]
    return value


def repo_path(rel: str) -> Path:
    return ROOT / rel


def engine_python(engine: str) -> Path:
    """R1I's environments (evaluations/engine-reeval-3332/setup.sh): a venv
    per engine, Chrono's in micromamba. R1_ENVS points elsewhere."""
    base = Path(os.environ.get("R1_ENVS", EVAL / ".engines"))
    if engine == "chrono":
        return base / "mamba" / "root" / "envs" / "chrono" / "bin" / "python"
    return base / f"venv-{engine}" / "bin" / "python"


def results_dir(engine: str) -> Path:
    return ROUND_DIR / "results" / engine


def frames_dir(engine: str) -> Path:
    return ROUND_DIR / "frames" / engine


# -- P and its grid ----------------------------------------------------------------

P_AXES = ("mass", "com_x", "driven", "kv", "tau_max", "floor_friction",
          "carpet_friction", "board_mass", "board_friction", "compliance")


def nominal_point(P: dict) -> dict:
    """A point of P for a run that sweeps nothing: each axis's middle value,
    the first of a two-valued axis (the CAD's mass end, outer4), rigid
    contact, the floor friction at its judged 0.7. Used by smoke runs and the
    fake test."""
    out = {}
    for a in P_AXES:
        ax = P["P"][a]
        vals = ax["values"]
        out[a] = ax.get("judged", vals[(len(vals) - 1) // 2])
    out["compliance"] = "rigid"
    return out


def grid(P: dict, sweep: tuple[str, ...], fixed: dict | None = None,
         compliant: bool = True) -> list[dict]:
    """The points of P a scene searches: the product of `sweep`'s axes'
    values, every other axis from `fixed` or the nominal point. An engine
    without compliant contact runs rigid only (3.332, P's compliance row).
    Refuses more than grid.max_points (3.332's cap)."""
    base = dict(nominal_point(P), **(fixed or {}))
    if not compliant:
        base["compliance"] = "rigid"
    axes = []
    for a in sweep:
        vals = list(P["P"][a]["values"])
        if a == "compliance" and not compliant:
            vals = ["rigid"]
        axes.append((a, vals))
    pts = []
    for combo in itertools.product(*(v for _, v in axes)):
        pt = dict(base)
        pt.update({a: v for (a, _), v in zip(axes, combo)})
        pts.append(pt)
    if len(pts) > P["grid"]["max_points"]:
        raise ValueError(f"{len(pts)} points over the cap {P['grid']['max_points']}")
    return pts


def point_id(point: dict) -> str:
    """A short stable name for a point of P (the records key on it)."""
    return hashlib.sha256(json.dumps(point, sort_keys=True).encode()).hexdigest()[:10]


# -- the CAD Rover ----------------------------------------------------------------

def wheel_positions(P: dict) -> dict[str, tuple[float, float, float]]:
    """Each wheel centre in the body frame (x, y, z); z = the radius."""
    w = P["rover"]["wheel"]
    half = w["track"] / 2.0
    out = {}
    for side, y in (("L", half), ("R", -half)):
        for i, x in enumerate(w["axle_x"]):
            out[f"{side}{i}"] = (x, y, w["radius"])
    return out


def static_deflection(P: dict, point: dict) -> float:
    """The static deflection (m) the point's compliance asks for: 0 rigid,
    else the Rover's sink under its own weight against its rigid run."""
    return P["P"]["compliance"]["static_deflection"][point["compliance"]]


def contact_k(P: dict, point: dict) -> float | None:
    """Amendment 8: the compliant contact's stiffness (N/m), the harness's
    nominal k = load / deflection for one wheel's contact: its share of the
    Rover's weight (m g / 6) over the point's static deflection. None on a
    rigid point. Never the engine's own number."""
    d = static_deflection(P, point)
    if not d:
        return None
    return point["mass"] * P["gravity"] / len(WHEELS) / d


SLOPE_TOL = 0.15          # amendment 8: each measured slope within +/-15 % of k


def check_compliance(P: dict, point: dict, slopes) -> list[str]:
    """Amendment 8: an adapter's measured quasi-static contact slopes dF/dx
    at 1x and 4x a wheel's weight share ({"1x": N/m, "4x": N/m}) each within
    +/-15 % of contact_k, both ways (stiffer than that approaches rigid).
    Returns the problems; [] on a rigid point."""
    k = contact_k(P, point)
    if k is None:
        return []
    if not isinstance(slopes, dict) or set(slopes) != {"1x", "4x"}:
        return [f"contact_slopes() must give {{'1x', '4x'}} in N/m, got {slopes!r}"]
    errs = []
    for key, s in slopes.items():
        if not _real(s) or not abs(s / k - 1.0) <= SLOPE_TOL:
            errs.append(f"contact slope at {key} the share {s!r} N/m is not within 15 % of "
                        f"k = {k:.0f} N/m (amendment 8)")
    return errs


def compliant_variant(Sim, variant: str) -> bool:
    """Whether this variant of the adapter carries P's compliance axis: the
    class is COMPLIANT and the variant is in its optional COMPLIANT_VARIANTS
    (default every variant). E.g. Drake's hydroelastic contact (F ~ d^1.5)
    cannot be amendment 8's linear contact and runs rigid only (the
    orchestrator, 2026-12-05); NOT_COMPLIANT_WHY says why, per variant."""
    return bool(getattr(Sim, "COMPLIANT", False)) and variant in getattr(
        Sim, "COMPLIANT_VARIANTS", Sim.VARIANTS)


def driven_wheels(point: dict) -> tuple[str, ...]:
    return DRIVEN[point["driven"]]


def mass_model(P: dict, point: dict) -> dict:
    """The seven bodies' masses for this point of P. The whole Rover weighs
    point['mass']; its centre of mass is point['com_x'] ahead of the middle
    axle at rover.chassis.com_z. The wheels keep their CAD masses (the middle
    pair's are taken out of the chassis, which fuses them in the CAD); the
    chassis takes the rest, its centre placed so the whole is where P puts
    it, its inertia base_link's scaled by mass. Each driven wheel carries
    `armature`, the motor's reflected inertia about its spin axis, which the
    engine adds to the joint (amendment 12); so the point must carry
    `driven` as well as `mass` and `com_x`."""
    R = P["rover"]
    w, c = R["wheel"], R["chassis"]
    wm = {n: (w["mid_mass"] if n[1] == "1" else w["outer_mass"]) for n in WHEELS}
    m_wheels = sum(wm.values())
    m_ch = point["mass"] - m_wheels
    if m_ch <= 0:
        raise ValueError(f"mass {point['mass']} kg leaves nothing for the chassis")
    # wheels sit symmetric about x = 0 and y = 0, at z = radius
    com_x = point["com_x"] * point["mass"] / m_ch
    com_z = (c["com_z"] * point["mass"] - m_wheels * w["radius"]) / m_ch
    scale = m_ch / c["cad_mass"]
    inertia = [i * scale for i in c["cad_inertia"]]
    wheels = {}
    drv = driven_wheels(point)
    for n in WHEELS:
        mid = n[1] == "1"
        wheels[n] = {"mass": wm[n],
                     "inertia_spin": w["mid_inertia_spin" if mid else "outer_inertia_spin"],
                     "inertia_radial": w["mid_inertia_radial" if mid else "outer_inertia_radial"],
                     # amendment 12: the motor's reflected inertia, on the wheels
                     # the point drives only (undriven: bare inertia + free_damping)
                     "armature": w["motor_armature"] if n in drv else 0.0}
    return {"chassis": {"mass": m_ch, "com": (com_x, 0.0, com_z), "inertia": inertia},
            "wheels": wheels, "total": point["mass"]}


def seed_pose(seed: int, x: float = 0.0, y: float = 0.0, yaw: float = 0.0,
              P: dict | None = None) -> tuple[float, float, float]:
    """A1's seeds: a start within +/-1 cm and +/-2 degrees of (x, y, yaw).
    Seed 0 is the nominal pose, so the hash and the videos start where the
    sweeps do."""
    if seed == 0:
        return (x, y, yaw)
    j, jd = (0.01, 2.0) if P is None else (P["grid"]["start_jitter"], P["grid"]["start_jitter_deg"])
    r = random.Random(seed)
    return (x + r.uniform(-j, j), y + r.uniform(-j, j), yaw + math.radians(r.uniform(-jd, jd)))


def wheel_speeds(P: dict, v: float, w: float = 0.0) -> tuple[float, float]:
    """Kinematic wheel speeds (rad/s; left, right) for body speed v (m/s)
    and yaw rate w (rad/s), skid steer."""
    r, half = P["rover"]["wheel"]["radius"], P["rover"]["wheel"]["track"] / 2.0
    return ((v - w * half) / r, (v + w * half) / r)


# -- rotations ----------------------------------------------------------------------

def quat_to_mat(q) -> np.ndarray:
    w, x, y, z = q
    return np.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
        [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
        [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])


def rpy_to_quat(roll: float, pitch: float, yaw: float) -> tuple[float, float, float, float]:
    """(w, x, y, z) for intrinsic Z-Y-X (yaw, then pitch, then roll)."""
    cr, sr = math.cos(roll / 2), math.sin(roll / 2)
    cp, sp = math.cos(pitch / 2), math.sin(pitch / 2)
    cy, sy = math.cos(yaw / 2), math.sin(yaw / 2)
    return (cr * cp * cy + sr * sp * sy, sr * cp * cy - cr * sp * sy,
            cr * sp * cy + sr * cp * sy, cr * cp * sy - sr * sp * cy)


def quat_to_rpy(q) -> tuple[float, float, float]:
    w, x, y, z = q
    roll = math.atan2(2 * (w * x + y * z), 1 - 2 * (x * x + y * y))
    pitch = math.asin(max(-1.0, min(1.0, 2 * (w * y - z * x))))
    yaw = math.atan2(2 * (w * z + x * y), 1 - 2 * (y * y + z * z))
    return roll, pitch, yaw


def _rot_y(a: float) -> np.ndarray:
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])


def _rot_z(a: float) -> np.ndarray:
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])


def sensor_pose(P: dict, chassis: dict, sensor: str, pan: float = 0.0,
                tilt: float = 0.0) -> tuple[np.ndarray, np.ndarray]:
    """A sensor's world pose from the chassis' state (`Sim.chassis()`):
    (position (3,), rotation (3, 3)) whose columns are the sensor's ahead,
    left and up axes. sensor: "lidar" | "oakd" | "pt_camera" | "imu".
    pan (rad, left-positive) and tilt (rad, up-positive) move only the
    pan-tilt camera; tilt is the view's elevation in the body frame (E1b's
    -30..+90 degrees), so rover.pt_camera.mount_pitch_deg (the servo zero's
    elevation, down-positive) is not added here: it only converts a servo
    reading to a tilt. The OAK-D's pitch_deg is down-positive
    (robot/oakd_depth.py Mount): with x ahead and z up that is a POSITIVE
    rotation about y."""
    R = P["rover"]
    Rb = quat_to_mat(chassis["quat"])
    pb = np.array([chassis["x"], chassis["y"], chassis["z"]])
    if sensor in ("lidar", "imu"):
        p_local, R_local = np.array(R[sensor]["pos"]), np.eye(3)
    elif sensor == "oakd":
        o = R["oakd"]
        p_local = np.array(o["pos"])
        R_local = _rot_y(math.radians(o["pitch_deg"]))
    elif sensor == "pt_camera":
        c = R["pt_camera"]
        ax, ay = c["pan_axis_xy"]
        # tilt up-positive is a NEGATIVE rotation about y (x ahead, z up)
        R_local = _rot_z(pan) @ _rot_y(-tilt)
        p_local = np.array([ax, ay, c["tilt_axis_z"]]) + R_local @ np.array([c["lens_ahead"], 0, 0])
    else:
        raise ValueError(sensor)
    return pb + Rb @ p_local, Rb @ R_local


# -- blow-ups, the scan's answer key, the hash ------------------------------------

def finite(st: dict) -> bool:
    return all(math.isfinite(v) for v in st.values() if isinstance(v, (int, float)))


def blown(st: dict, P: dict | None = None) -> bool:
    """A1's blow-up: non-finite, faster than 5 m/s, or z outside -5 cm..1 m."""
    b = (P or params())["blowup"]
    return (not finite(st) or math.hypot(st["vx"], st["vy"], st.get("vz", 0.0)) > b["max_speed"]
            or not (b["z_min"] < st["z"] < b["z_max"]))


def walls(P: dict) -> dict:
    """scaled_house's walls as x0, y0, x1, y1 boxes (3.329.A1's export)."""
    return json.loads(repo_path(P["scenes"]["H0"]["walls_file"]).read_text())


def scan_reference(x: float, y: float, yaw: float, boxes: list, n: int,
                   max_range: float) -> np.ndarray:
    """A1's 2-D answer key, kept: rays from yaw counter-clockwise over a full
    turn against axis-aligned wall boxes (slab test); inf past max_range.
    The 3-D answer key for every scene is the sensor layer's reference.py."""
    a = yaw + np.arange(n) * (2 * math.pi / n)
    dx, dy = np.cos(a), np.sin(a)
    best = np.full(n, np.inf)
    with np.errstate(divide="ignore", invalid="ignore"):
        for (x0, y0, x1, y1) in boxes:
            tx0, tx1 = (x0 - x) / dx, (x1 - x) / dx
            ty0, ty1 = (y0 - y) / dy, (y1 - y) / dy
            tmin = np.maximum(np.minimum(tx0, tx1), np.minimum(ty0, ty1))
            tmax = np.minimum(np.maximum(tx0, tx1), np.maximum(ty0, ty1))
            hit = (tmax >= np.maximum(tmin, 0)) & (tmin > 0)
            best = np.where(hit & (tmin < best), tmin, best)
    best[best > max_range] = np.inf
    return best


def scan_poses(P: dict, count: int, seed: int = 332) -> list[tuple[float, float, float]]:
    """Free poses in scaled_house, seeded, at least 0.2 m from a wall."""
    W = walls(P)
    r = random.Random(seed)
    out = []
    while len(out) < count:
        x, y = r.uniform(0, W["size"][0]), r.uniform(0, W["size"][1])
        if all(not (x0 - 0.2 < x < x1 + 0.2 and y0 - 0.2 < y < y1 + 0.2)
               for x0, y0, x1, y1 in W["boxes"]):
            out.append((x, y, r.uniform(-math.pi, math.pi)))
    return out


class StateHasher:
    """H12's repeatability hash (A1's k3): the sha256 of the adapter's full
    state every `every_s` of sim time. Run the same seeded run in 10 fresh
    processes; every digest must agree."""

    def __init__(self, sim, every_s: float = 0.1):
        self.h = hashlib.sha256()
        self.every = max(1, int(round(every_s / sim.dt)))
        self.k = 0

    def __call__(self, sim) -> None:
        self.k += 1
        if self.k % self.every == 0:
            self.h.update(sim.state_bytes())

    def hexdigest(self) -> str:
        return self.h.hexdigest()


# -- the calibration cache (A1's, keyed by the point too) ------------------------

def params_fingerprint(P: dict, point: dict | None = None, variant: str | None = None) -> str:
    """What a soft-floor calibration depends on: gravity, the Rover, the
    soft scenes' geometry, and the point (its mass and motor) and contact
    variant. A cache made under other values is not reused."""
    keep = {"gravity": P["gravity"], "rover": P["rover"],
            "H2": P["scenes"]["H2"], "point": point, "variant": variant}
    return hashlib.sha256(json.dumps(keep, sort_keys=True).encode()).hexdigest()[:16]


class CalTable(dict):
    """A calibration cache as loaded: `loaded` keeps the caller's base (what
    it read, then what it last saved), so cal_save applies only what this
    caller added, changed or pruned since. Built directly, it has no base and
    is written whole, as a plain dict is."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.loaded = None


def _cal_read(path: Path, P: dict, point, variant) -> dict:
    if not path.exists():
        return {}
    try:
        table = json.loads(path.read_text())
    except ValueError:             # a truncated cache is re-measured, never trusted
        return {}
    return table if table.get("_params") == params_fingerprint(P, point, variant) else {}


def cal_load(path: Path, P: dict, point: dict | None = None, variant: str | None = None) -> dict:
    """The cache's entries, or {} when it was made under other parameters."""
    table = CalTable(_cal_read(path, P, point, variant))
    table.loaded = json.loads(json.dumps(dict(table)))
    return table


def cal_save(path: Path, P: dict, table: dict, point: dict | None = None,
             variant: str | None = None) -> None:
    """Writes the cache atomically, under a lock, through a per-process
    temporary file, so parallel processes (3.338.G's shards) never race. A
    table from cal_load is merged three ways: base = what the caller last
    read or saved, mine = the table, theirs = the cache re-read under the
    lock. A key the caller added, changed or pruned since its base takes the
    caller's state, unless another process changed that key too (then the
    first writer's state stays); every other key keeps the cache's state, so
    another writer's additions and prunes survive. The caller's table is
    never changed (a run's calibration never depends on the order shards
    wrote in); its base becomes its own view. A plain dict is written whole."""
    import fcntl
    fp = params_fingerprint(P, point, variant)
    path.parent.mkdir(parents=True, exist_ok=True)
    missing = object()
    with open(path.with_name(path.name + ".lock"), "a") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        out = dict(table)
        base = getattr(table, "loaded", None)
        disk = _cal_read(path, P, point, variant)
        # a cache that no longer reads under these parameters (another
        # fingerprint, truncated) is no writer's prune: the table goes whole
        if base is not None and (disk or not path.exists()):
            out = {}
            for k in set(base) | set(table) | set(disk):
                b, m, d = base.get(k, missing), table.get(k, missing), disk.get(k, missing)
                mine, theirs = m != b, d != b
                v = m if (mine and not theirs) else d
                if v is not missing:
                    out[k] = v
        if base is not None:
            table.loaded = json.loads(json.dumps(dict(table)))
        out["_params"] = fp
        tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(out, indent=1, sort_keys=True) + "\n")
        os.replace(tmp, path)      # never a truncated cache


# -- renders and the video pipe ------------------------------------------------

def camera(P: dict, target: tuple[float, float, float]) -> dict:
    """A look-at camera for videos: the same offset from the target in
    every engine."""
    c = P["render"]
    pos = tuple(t + o for t, o in zip(target, c["offset"]))
    return {"pos": pos, "target": tuple(target), "fovy_deg": c["fovy_deg"],
            "width": c["width"], "height": c["height"]}


@contextmanager
def video_pipe(path: Path, width: int, height: int, fps: int):
    """A1's k8 pipe: raw RGB frames into ffmpeg, H.264 yuv420p with
    faststart (plays on a phone). Yields write(frame); raises if ffmpeg
    fails, and deletes the file whenever the body raised or ffmpeg failed, so
    a broken or partial file is never left where a video is looked for."""
    path.parent.mkdir(parents=True, exist_ok=True)
    ff = subprocess.Popen(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
         "-s", f"{width}x{height}", "-r", str(fps), "-i", "-", "-c:v", "libx264",
         "-pix_fmt", "yuv420p", "-preset", "medium", "-crf", "23",
         "-movflags", "+faststart", str(path)], stdin=subprocess.PIPE)

    def write(img) -> None:
        img = np.ascontiguousarray(img, dtype=np.uint8)
        if img.shape != (height, width, 3):
            raise ValueError(f"frame {img.shape}, wanted {(height, width, 3)}")
        ff.stdin.write(img.tobytes())
    ok = False
    try:
        yield write
        ok = True
    finally:
        try:
            ff.stdin.close()
        except BrokenPipeError:
            ok = False
        finally:
            ff.wait()
        if not ok or ff.returncode != 0:
            path.unlink(missing_ok=True)
    if ff.returncode != 0:
        raise RuntimeError(f"ffmpeg exited {ff.returncode}: {path} is not a usable video")


# -- the records -------------------------------------------------------------

def load_schema() -> dict:
    return json.loads((HERE / "schema.json").read_text())


_TYPES = {"object": dict, "array": list, "string": str, "boolean": bool,
          "null": type(None)}


def validate(doc, schema: dict, path: str = "$", root: dict | None = None) -> list[str]:
    """The subset of JSON Schema schema.json uses (type, required,
    properties, additionalProperties, items, enum, $ref, minimum), so the
    records check without jsonschema installed. Returns the problems."""
    root = root or schema
    if "$ref" in schema:
        ref = schema["$ref"]
        if not ref.startswith("#/$defs/"):
            raise ValueError(f"unsupported $ref {ref}")
        schema = root["$defs"][ref.split("/")[-1]]
    errs: list[str] = []
    t = schema.get("type")
    if t is not None:
        types = t if isinstance(t, list) else [t]

        def ok(tt):
            if tt == "number":
                return isinstance(doc, (int, float)) and not isinstance(doc, bool)
            if tt == "integer":
                return isinstance(doc, int) and not isinstance(doc, bool)
            return isinstance(doc, _TYPES[tt])
        if not any(ok(tt) for tt in types):
            return [f"{path}: {type(doc).__name__}, wanted {t}"]
    if "enum" in schema and not any(doc == e and type(doc) is type(e) for e in schema["enum"]):
        errs.append(f"{path}: {doc!r} not in {schema['enum']}")
    if "minimum" in schema and isinstance(doc, (int, float)) and doc < schema["minimum"]:
        errs.append(f"{path}: {doc} < {schema['minimum']}")
    if isinstance(doc, dict):
        for k in schema.get("required", []):
            if k not in doc:
                errs.append(f"{path}: missing {k!r}")
        props = schema.get("properties", {})
        extra = schema.get("additionalProperties", True)
        for k, v in doc.items():
            if k in props:
                errs += validate(v, props[k], f"{path}.{k}", root)
            elif extra is False:
                errs.append(f"{path}: unexpected key {k!r}")
            elif isinstance(extra, dict):
                errs += validate(v, extra, f"{path}.{k}", root)
    if isinstance(doc, list) and "items" in schema:
        for i, v in enumerate(doc):
            errs += validate(v, schema["items"], f"{path}[{i}]", root)
    return errs


# -- the adapter's conformance check ---------------------------------------------

CHASSIS_KEYS = ("x", "y", "z", "roll", "pitch", "yaw", "quat", "vx", "vy", "vz",
                "wx", "wy", "wz")
WHEEL_KEYS = ("angle", "speed", "torque", "normal", "driven")
CONTACT_KEYS = ("a", "b", "a_part", "b_part", "pos", "normal", "depth", "force", "rigid")


def _real(x) -> bool:
    """A plain or numpy real number (not a bool)."""
    return isinstance(x, (numbers.Real, np.floating)) and not isinstance(x, (bool, np.bool_))


def check_adapter(Sim, P: dict | None = None, scene=None, variant: str | None = None) -> list[str]:
    """Run an adapter through every ADAPTER.md call once on a scene (H0's
    open floor by default) at the nominal point. Returns the problems found;
    [] means it conforms. A builder runs this in the engine's own venv:

        python -c "import sys; sys.path[:0] = ['evaluations/engine-reeval-3332/harness',
                   'evaluations/engine-reeval-3332/drake']; import common, adapter_drake;
                   print(common.check_adapter(adapter_drake.Sim))"
    """
    import scenes as S
    P = P or params()
    errs: list[str] = []
    for attr in ("ENGINE", "VARIANTS", "COMPLIANT", "CAN_RENDER", "CAN_DEPTH", "RAYS"):
        if not hasattr(Sim, attr):
            errs.append(f"class attribute {attr} missing")
    if errs:
        return errs
    if Sim.ENGINE not in ENGINES + ("fake",):
        errs.append(f"ENGINE {Sim.ENGINE!r} unknown")
    if Sim.RAYS not in ("cast", "rendered_depth"):
        errs.append(f"RAYS {Sim.RAYS!r}: 'cast' or 'rendered_depth'")
    variant = variant or Sim.VARIANTS[0]
    point = nominal_point(P)
    default_scene = scene is None
    scene = scene or S.build("H0", P, point, {"layout": "open"})
    sim = Sim(P, scene, point, variant=variant, pose=seed_pose(0, *scene.start, P=P), seed=0)
    if not (_real(sim.dt) and 0 < sim.dt <= 0.01):
        errs.append(f"dt {sim.dt!r}: a number, 0 < dt <= 10 ms")
    t0 = sim.time
    sim.set_wheels(*wheel_speeds(P, 0.1))
    sim.step(5)
    if abs(sim.time - t0 - 5 * sim.dt) > 1e-9:
        errs.append(f"time advanced {sim.time - t0}, wanted {5 * sim.dt}")
    ch = sim.chassis()
    for k in CHASSIS_KEYS:
        if k not in ch:
            errs.append(f"chassis() lacks {k!r}")
    if "quat" in ch and len(ch["quat"]) != 4:
        errs.append("chassis()['quat'] is not (w, x, y, z)")
    wh = sim.wheels()
    if set(wh) != set(WHEELS):
        errs.append(f"wheels() names {sorted(wh)}, wanted {list(WHEELS)}")
    for n, d in wh.items():
        for k in WHEEL_KEYS:
            if k not in d:
                errs.append(f"wheels()[{n!r}] lacks {k!r}")
        if d.get("driven") != (n in driven_wheels(point)):
            errs.append(f"wheels()[{n!r}]['driven'] disagrees with point 'driven'")
    imu = sim.imu()
    for k in ("acc", "gyro"):
        if k not in imu or len(imu[k]) != 3:
            errs.append(f"imu() lacks a 3-vector {k!r}")
    for c in sim.contacts():
        for k in CONTACT_KEYS:
            if k not in c:
                errs.append(f"contacts() entry lacks {k!r}")
                break
    if not _real(sim.max_penetration()):
        errs.append("max_penetration() is not a number")
    if not _real(getattr(sim, "static_deflection", None)):
        errs.append("static_deflection (m, measured; 0 on a rigid run) is not set")
    cv = getattr(Sim, "COMPLIANT_VARIANTS", None)
    if cv is not None and not (isinstance(cv, tuple) and set(cv) <= set(Sim.VARIANTS)):
        errs.append(f"COMPLIANT_VARIANTS {cv!r}: a tuple of names from VARIANTS")
    why = getattr(Sim, "NOT_COMPLIANT_WHY", {})
    if set(why) - {v for v in Sim.VARIANTS if not compliant_variant(Sim, v)}:
        errs.append(f"NOT_COMPLIANT_WHY names a compliant or unknown variant: {sorted(why)}")
    if getattr(Sim, "COMPLIANT", False) and not compliant_variant(Sim, variant):
        # a rigid-only variant of a compliant engine refuses a compliant point (ADAPTER.md)
        try:
            Sim(P, scene, dict(point, compliance="compliant_3mm"), variant=variant,
                pose=seed_pose(0, *scene.start, P=P), seed=0).close()
            errs.append(f"variant {variant!r} is rigid-only but accepted a compliant point "
                        "(it must raise ValueError)")
        except ValueError:
            pass
    if compliant_variant(Sim, variant) and not getattr(Sim, "RIGID_CHASSIS", False):
        errs.append("a compliant adapter must keep the chassis rigid and say so with "
                    "RIGID_CHASSIS = True (3.351 J2)")
    if compliant_variant(Sim, variant):
        # amendment 8: a compliant point's contact is linear at k, 1x and 4x the share
        for value in P["P"]["compliance"]["values"]:
            if value == "rigid":
                continue
            cpt = dict(point, compliance=value)
            csim = None
            try:
                csim = Sim(P, scene, cpt, variant=variant, pose=seed_pose(0, *scene.start, P=P),
                           seed=0)
                errs += check_compliance(P, cpt, csim.contact_slopes())
            except Exception as e:      # report it, as every other check here does
                errs.append(f"{value} (amendment 8) failed: {type(e).__name__}: {e}")
            try:
                if csim is not None:
                    errs += check_drop(P, cpt, csim.drop_peak())[0]
            except Exception as e:
                errs.append(f"{value} (amendment 10) failed: {type(e).__name__}: {e}")
            finally:
                if csim is not None:
                    csim.close()
    # rays in the Rover's own frame: ahead from the deck, down from 12 cm over
    # the body origin (past the Rover, to the surface it stands on), and back
    # at the nose from 20 cm ahead (onto the Rover itself)
    Rb, pb = quat_to_mat(ch["quat"]), np.array([ch["x"], ch["y"], ch["z"]])
    o = pb + (Rb @ np.array([[0.0, 0.0, 0.12], [0.0, 0.0, 0.12]]).T).T
    d = (Rb @ np.array([[1.0, 0.0, 0.0], [0.0, 0.0, -1.0]]).T).T
    dist, body, mat = sim.cast_rays(o, d, 12.0)
    if len(dist) != 2 or len(body) != 2 or len(mat) != 2:
        errs.append("cast_rays() does not return one (dist, body, material) per ray")
    elif not (abs(float(dist[1]) - 0.12) < 0.01 and body[1] and mat[1]):
        errs.append(f"cast_rays() straight down from 12 cm over the Rover read {dist[1]!r} on "
                    f"{body[1]!r}, wanted 0.12 on the surface it stands on (the Rover excluded)")
    o2 = pb + Rb @ np.array([0.2, 0.0, 0.06])
    dist2, body2, _ = sim.cast_rays(o2[None], -d[:1], 1.0, include_self=True)
    if not (np.isfinite(dist2[0]) and str(body2[0]).startswith("rover/")):
        errs.append("cast_rays(include_self=True) from ahead of the nose, looking back, "
                    f"did not hit 'rover/<part>' ({body2[0]!r})")
    for sc in scene.bodies:
        if sc.kind in ("free", "kinematic"):
            b = sim.body(sc.name)
            for k in ("x", "y", "z", "quat"):
                if k not in b:
                    errs.append(f"body({sc.name!r}) lacks {k!r}")
        elif sc.kind in ("cloth", "cable"):
            pts = np.asarray(sim.points(sc.name))
            if pts.ndim != 2 or pts.shape[1] != 3:
                errs.append(f"points({sc.name!r}) is not (N, 3)")
            info = sim.deform_info(sc.name)
            bound = (P["scenes"]["H5"]["model"]["max_resolution"] if sc.kind == "cloth"
                     else P["scenes"]["H6"]["model"]["max_segment"])
            if not (isinstance(info, dict) and isinstance(info.get("model"), str)
                    and _real(info.get("resolution")) and 0 < info["resolution"] <= bound):
                errs.append(f"deform_info({sc.name!r}) must give its model and a resolution "
                            f"0 < r <= {bound} m (amendment 5)")
    if not isinstance(sim.state_bytes(), (bytes, bytearray)):
        errs.append("state_bytes() is not bytes")
    s = sim.settings()
    if not isinstance(s, dict) or s.get("variant") != variant or "dt" not in s:
        errs.append("settings() must name the variant and dt")
    sim.close()
    spill = (scene.name == "H7" and scene.case.get("kind") == "spill"
             and not (scene.case.get("patch_as_floor") or scene.case.get("no_patch")))
    if default_scene or spill:         # the documented call, or H7's spill: the seam check (3.351 J3)
        errs += check_seams(Sim, P, variant)[0]
    return errs


# -- 3.351 J3 (carries 3.338.D): floor patches without coplanar seams ---------------

SEAM_SPEED = 0.2              # m/s, the crossing
SEAM_SPEED_TOL = 0.02         # the along-heading speed within 2 % of SEAM_SPEED, every sample
SEAM_DEPTH_TOL = 0.0001       # the deepest wheel-floor depth within 0.1 mm
SEAM_NORMAL_DEG = 10.0        # no wheel-floor contact normal further off vertical


def _seam_run(Sim, P: dict, point: dict, case: dict, variant) -> dict:
    """Drive the Rover straight across H7's spill area at SEAM_SPEED and
    sample at the IMU's rate: along-heading speed, the deepest wheel-floor
    depth, the worst wheel-floor normal's angle off vertical."""
    import scenes as S
    sc = S.build("H7", P, point, case)
    sim = Sim(P, sc, point, variant=variant, pose=seed_pose(0, *sc.start, P=P), seed=0)
    try:
        hz = P["rover"]["imu"]["hz"]
        every = max(1, int(round((1.0 / hz) / sim.dt)))
        settle = P["grid"]["settle_s"]
        sp = P["scenes"]["H7"]["spill"]
        t_drive = (sp["x0"] + sp["length"] + 0.3 - sc.start[0]) / SEAM_SPEED + 1.0
        sim.set_wheels(*wheel_speeds(P, 0.0))
        sim.step(int(round(settle / sim.dt)))
        sim.set_wheels(*wheel_speeds(P, SEAM_SPEED))
        speed, depth, angle = [], 0.0, 0.0
        for k in range(int(round(t_drive / sim.dt))):
            sim.step(1)
            for c in sim.contacts():
                a, b = c["a"], c["b"]
                if b.startswith("rover/"):
                    a, b = b, a
                if b == "floor" and a[len("rover/"):] in WHEELS:
                    depth = max(depth, float(c["depth"]))
                    nz = min(1.0, abs(float(c["normal"][2])))
                    angle = max(angle, math.degrees(math.acos(nz)))
            if k % every == 0:
                ch = sim.chassis()
                speed.append(ch["vx"] * math.cos(ch["yaw"]) + ch["vy"] * math.sin(ch["yaw"]))
        return {"speed": speed, "depth_m": depth, "normal_deg": angle}
    finally:
        sim.close()


def check_seams(Sim, P: dict | None = None, variant: str | None = None) -> tuple[list[str], dict]:
    """3.351 J3: a patch changes the floor's friction, never its geometry.
    The nominal point, rigid, across H7's spill twice: the patch built with
    the floor's own material, and no patch at all. They must agree: the
    along-heading speed within 2 % of the crossing speed at every 20 Hz
    sample, the deepest wheel-floor depth within 0.1 mm, no wheel-floor
    normal over 10 degrees off vertical. Returns (problems, the record)."""
    P = P or params()
    variant = variant or Sim.VARIANTS[0]
    point = dict(nominal_point(P), compliance="rigid")
    a = _seam_run(Sim, P, point, {"kind": "spill", "patch_as_floor": True}, variant)
    b = _seam_run(Sim, P, point, {"kind": "spill", "no_patch": True}, variant)
    n = min(len(a["speed"]), len(b["speed"]))
    dv = max((abs(x - y) for x, y in zip(a["speed"][:n], b["speed"][:n])), default=0.0)
    rec = {"speed_diff_max_m_s": dv, "depth_patch_mm": a["depth_m"] * 1000,
           "depth_plain_mm": b["depth_m"] * 1000, "normal_deg_patch": a["normal_deg"],
           "normal_deg_plain": b["normal_deg"]}
    errs = []
    if len(a["speed"]) != len(b["speed"]):
        errs.append(f"seam check (3.351 J3): {len(a['speed'])} speed samples with the patch, "
                    f"{len(b['speed'])} without (the two runs must step alike)")
    elif dv > SEAM_SPEED_TOL * SEAM_SPEED:
        errs.append(f"seam check (3.351 J3): the speed across the patch differs from the plain "
                    f"floor's by {dv:.4f} m/s (> {SEAM_SPEED_TOL * SEAM_SPEED:.4f})")
    if abs(a["depth_m"] - b["depth_m"]) > SEAM_DEPTH_TOL:
        errs.append(f"seam check (3.351 J3): the deepest wheel-floor depth is "
                    f"{a['depth_m'] * 1000:.3f} mm with the patch, {b['depth_m'] * 1000:.3f} mm "
                    "without (> 0.1 mm apart)")
    if a["normal_deg"] > SEAM_NORMAL_DEG:
        errs.append(f"seam check (3.351 J3): a wheel-floor contact normal {a['normal_deg']:.1f} "
                    "degrees off vertical at the patch (> 10)")
    return errs, rec


# -- amendment 10: the compliant contact's dynamics (the harness's drop test) ----

DROP_LOW, DROP_HIGH = 0.85, 1.15      # p in [0.85 p_crit, 1.15 p_undamped]


def wheel_shares(P: dict, point: dict) -> dict:
    """Each wheel's static share (N) of the Rover's weight on equal linear
    springs under a rigid chassis: m g (1/6 + com_x x_i / sum_j x_j^2),
    com_x the whole Rover's centre of mass ahead of the middle axle."""
    pos = wheel_positions(P)
    mg = point["mass"] * P["gravity"]
    sxx = sum(x * x for x, _, _ in pos.values())
    return {n: mg * (1.0 / len(WHEELS) + point["com_x"] * x / sxx) for n, (x, _, _) in pos.items()}


def drop_peak_model(ds: float, zeta: float, h: float, g: float, dt: float = 2e-6) -> tuple:
    """The first peak depth (m) and its time (s) of a unit mass on a linear
    spring-damper with static deflection ds (natural frequency sqrt(g / ds))
    and damping ratio zeta, landing at sqrt(2 g h): RK4 to the first v = 0.
    (A push-only clamp gives the same first peak for zeta <= 1.)"""
    w = math.sqrt(g / ds)
    x, v, t = 0.0, math.sqrt(2.0 * g * h), 0.0

    def acc(x, v):
        return g - max(0.0, w * w * x + 2.0 * zeta * w * v)
    while True:
        k1x, k1v = v, acc(x, v)
        k2x, k2v = v + dt / 2 * k1v, acc(x + dt / 2 * k1x, v + dt / 2 * k1v)
        k3x, k3v = v + dt / 2 * k2v, acc(x + dt / 2 * k2x, v + dt / 2 * k2v)
        k4x, k4v = v + dt * k3v, acc(x + dt * k3x, v + dt * k3v)
        nx = x + dt / 6 * (k1x + 2 * k2x + 2 * k3x + k4x)
        nv = v + dt / 6 * (k1v + 2 * k2v + 2 * k3v + k4v)
        t += dt
        if nv <= 0.0:
            return nx, t
        x, v = nx, nv


def drop_bracket(P: dict, point: dict, wheel: str) -> dict | None:
    """Amendment 10's bracket for the wheel the adapter's drop reports: d_s
    its own share over k; p_undamped = d_s + sqrt(d_s^2 + 2 d_s h); p_crit
    the harness's integral at zeta = 1; the band [0.85 p_crit, 1.15
    p_undamped]. None on a rigid point."""
    k = contact_k(P, point)
    if k is None:
        return None
    h, g = P["compliance_check"]["drop_gap"], P["gravity"]
    ds = wheel_shares(P, point)[wheel] / k
    p_u = ds + math.sqrt(ds * ds + 2.0 * ds * h)
    p_c = drop_peak_model(ds, 1.0, h, g)[0]
    return {"wheel": wheel, "d_s": ds, "p_undamped": p_u, "p_crit": p_c,
            "low": DROP_LOW * p_c, "high": DROP_HIGH * p_u}


def implied_zeta(P: dict, ds: float, p: float) -> float | None:
    """The damping ratio in [0, 1] whose model peak is p (the peak falls as
    zeta rises); None when p lies outside [p(1), p(0)]."""
    h, g = P["compliance_check"]["drop_gap"], P["gravity"]
    dt = 1e-5                      # the end points and the bisection on one model
    lo_p, hi_p = drop_peak_model(ds, 1.0, h, g, dt)[0], drop_peak_model(ds, 0.0, h, g, dt)[0]
    if not (lo_p <= p <= hi_p):
        return None
    a, b = 0.0, 1.0
    for _ in range(40):
        m = (a + b) / 2
        a, b = (m, b) if drop_peak_model(ds, m, h, g, dt)[0] > p else (a, m)
    return (a + b) / 2


def check_drop(P: dict, point: dict, drop) -> tuple[list[str], dict | None]:
    """Amendment 10: the adapter's drop (`Sim.drop_peak()`: {"p": m, "wheel":
    name, "peak_t": s, "settle_t": s}) against the bracket. Returns (the
    problems, the record: p, both ends, the implied zeta, the times)."""
    if contact_k(P, point) is None:
        return [], None
    if not (isinstance(drop, dict) and _real(drop.get("p")) and drop.get("wheel") in WHEELS):
        return [f"drop_peak() must give p (m) and the wheel, got {drop!r} (amendment 10)"], None
    shares = wheel_shares(P, point)
    if shares[drop["wheel"]] < 0.98 * max(shares.values()):
        return [f"drop_peak()'s deepest wheel {drop['wheel']!r} is not a most-loaded wheel "
                f"({max(shares, key=shares.get)!r}): its bracket would be lower "
                "(amendment 10)"], None
    br = drop_bracket(P, point, drop["wheel"])
    p = float(drop["p"])
    rec = {"p_mm": p * 1000, "low_mm": br["low"] * 1000, "high_mm": br["high"] * 1000,
           "p_crit_mm": br["p_crit"] * 1000, "p_undamped_mm": br["p_undamped"] * 1000,
           "d_s_mm": br["d_s"] * 1000, "wheel": drop["wheel"],
           "implied_zeta": implied_zeta(P, br["d_s"], p),
           # inside the bracket but outside [p_crit, p_undamped]: no zeta in [0, 1]
           "zeta_note": ("stiffer than critical damping" if p < br["p_crit"] else
                         "softer than undamped" if p > br["p_undamped"] else None),
           "peak_t": drop.get("peak_t"), "settle_t": drop.get("settle_t")}
    errs = [] if br["low"] <= p <= br["high"] else [
        f"drop peak {p * 1000:.2f} mm on {drop['wheel']} outside [{br['low'] * 1000:.2f}, "
        f"{br['high'] * 1000:.2f}] mm (amendment 10)"]
    return errs, rec
