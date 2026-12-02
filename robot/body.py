# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
robot/body.py

PLAN-body-agnostic.md Y7 (section 3.277): `BodyDescription`, what a body IS
-- its footprint, drive, sensors, actuators and verbs -- loaded from
`bodies/<name>/body.yaml`, plus the per-unit measurements of the one in hand
from `bodies/<name>/calibration/<unit>.yaml` (D-5).

Tier 1 knows one body, the Rover (D-1: no second body yet), so `load_body()`
takes no body key from the config (D-3 deferred).

**Precedence of a calibration value** (D-5): env > the unit's file >
body.yaml's nominal value. The unit's file is read only when a unit is
named, which `robot/factory.py` does on a real board alone: the simulator,
the fake board, teleop and replay use the nominal values (criterion e).
Each env variable keeps the empty-value meaning it had before Y7:

* `LIDAR_YAW_DEG`, `TRACK_SCRUB`: "" is unset (3.76 N1);
* `ROBOT_LIDAR_SELF_BOX_CM`: "" switches a box off (3.218's review), so it
  also switches off the unit file's box.

The self box is resolved here and VALIDATED by `robot.safety`
(`SafetyController._set_body`: its shape, then inside the body's own outline)
when the robot server builds its controller with this body (the outline check
needs the footprint and the lidar's place, and this module imports nothing of
safety).

Who reads it: `robot/safety.py`, `robot/motion.py`, `robot/lidar_mount.py`
and `robot/hardware_robot.py` take their module constants from `nominal()`
(the old names are aliases until Y8, D-8); `RobotInterface.describe()` and
`GET /body` serve it; `robot/factory.py` resolves the calibrated one for a
real board. This module imports only the standard library and yaml, so the
brain (which reaches the robot only over HTTP) may build one from `GET /body`
(`BodyDescription.from_dict`).
"""

from __future__ import annotations

import functools
import math
import os
import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Mapping, Optional, Tuple

import yaml

ROOT = Path(__file__).resolve().parent.parent
BODIES_DIR = ROOT / "bodies"
DEFAULT_BODY = "rover"          # Tier 1: the one body (D-1, D-3)

DRIVE_KINDS = ("diff", "holonomic", "legged", "none")
SENSOR_KINDS = ("lidar2d", "depth", "rgb", "imu", "wheel_odom")
CALIBRATION_KEYS = ("lidar_yaw_deg", "track_scrub", "lidar_self_box_cm")
# What body.yaml's `calibration:` block holds: the lidar yaw's nominal value is
# its sensor mount's `yaw_deg` (one number, review).
NOMINAL_CALIBRATION_KEYS = ("track_scrub", "lidar_self_box_cm")
_UNIT_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")
# Where each calibration value came from, for GET /body and the logs.
NOMINAL, UNIT_FILE, ENV = "nominal", "calibration", "env"


class BodyError(ValueError):
    """A body.yaml or calibration file that does not describe a body."""


@dataclass(frozen=True)
class Footprint:
    """The chassis' outer rectangle, centred on the rotation centre (Y12
    generalises it to a polygon; until then safety vets a rectangle)."""
    length_m: float
    width_m: float

    @property
    def polygon(self) -> Tuple[Tuple[float, float], ...]:
        """The rectangle's corners, counter-clockwise from front-left."""
        hl, hw = self.length_m / 2, self.width_m / 2
        return ((hl, hw), (-hl, hw), (-hl, -hw), (hl, -hw))


@dataclass(frozen=True)
class DiffDrive:
    """`axle_x_m`: each axle's x (body frame, metres ahead of the rotation
    centre), front to rear (3.312: the tilt guard's and the simulated
    chassis' axle spacing; the Rover's three at +/-0.0855 and 0)."""
    wheel_radius_m: float
    track_m: float
    counts_per_rev: int
    axle_x_m: Tuple[float, ...]

    @property
    def front_axle_x_m(self) -> float:
        return self.axle_x_m[0]

    @property
    def rear_axle_x_m(self) -> float:
        return self.axle_x_m[-1]

    @property
    def wheelbase_m(self) -> float:
        """Front axle to rear axle, metres."""
        return self.axle_x_m[0] - self.axle_x_m[-1]


@dataclass(frozen=True)
class Drive:
    kind: str
    max_v_m_s: float
    diff: Optional[DiffDrive] = None


@dataclass(frozen=True)
class Sensor:
    kind: str
    name: str
    x_m: float
    y_m: float
    yaw_deg: float


@dataclass(frozen=True)
class Gimbal:
    pan_min_deg: float
    pan_max_deg: float
    tilt_min_deg: float
    tilt_max_deg: float


@dataclass(frozen=True)
class Verbs:
    supported: Tuple[str, ...]
    step_m: float


@dataclass(frozen=True)
class Calibration:
    """The per-unit measurements, resolved (D-5). `unit` is None when no
    unit's file was read; `sources` says, per key, `nominal`, `calibration`,
    `constructor` (a HardwareRobot built without a description)
    or `env`."""
    unit: Optional[str]
    lidar_yaw_deg: float
    track_scrub: float
    lidar_self_box_cm: Optional[Tuple[float, ...]]
    sources: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class BodyDescription:
    name: str
    footprint: Footprint
    rotation_centre_m: Tuple[float, float]
    drive: Drive
    sensors: Tuple[Sensor, ...]
    gimbal: Optional[Gimbal]
    verbs: Verbs
    cone_width_cm: float
    calibration: Calibration

    @property
    def lidar(self) -> Optional[Sensor]:
        """The first 2-D lidar the body carries, or None."""
        return next((s for s in self.sensors if s.kind == "lidar2d"), None)

    def to_dict(self) -> dict:
        """What `GET /body` serves: plain JSON types, and `from_dict()`'s
        input."""
        fp = self.footprint
        out = {
            "name": self.name,
            "footprint": {"length_m": fp.length_m, "width_m": fp.width_m,
                          "polygon_m": [list(p) for p in fp.polygon]},
            "rotation_centre_m": list(self.rotation_centre_m),
            "drive": {"kind": self.drive.kind, "max_v_m_s": self.drive.max_v_m_s,
                      "diff": None if self.drive.diff is None else {
                          "wheel_radius_m": self.drive.diff.wheel_radius_m,
                          "track_m": self.drive.diff.track_m,
                          "counts_per_rev": self.drive.diff.counts_per_rev,
                          "axle_x_m": list(self.drive.diff.axle_x_m)}},
            "sensors": [{"kind": s.kind, "name": s.name,
                         "mount": {"x_m": s.x_m, "y_m": s.y_m, "yaw_deg": s.yaw_deg}}
                        for s in self.sensors],
            "actuators": [] if self.gimbal is None else [{
                "kind": "gimbal",
                "pan_deg": [self.gimbal.pan_min_deg, self.gimbal.pan_max_deg],
                "tilt_deg": [self.gimbal.tilt_min_deg, self.gimbal.tilt_max_deg]}],
            "verbs": {"supported": list(self.verbs.supported), "step_m": self.verbs.step_m},
            "cone_width_cm": self.cone_width_cm,
            "calibration": {
                "unit": self.calibration.unit,
                "lidar_yaw_deg": self.calibration.lidar_yaw_deg,
                "track_scrub": self.calibration.track_scrub,
                "lidar_self_box_cm": (None if self.calibration.lidar_self_box_cm is None
                                      else list(self.calibration.lidar_self_box_cm)),
                "sources": dict(self.calibration.sources)},
        }
        return out

    @classmethod
    def from_dict(cls, data: Mapping) -> "BodyDescription":
        """The inverse of `to_dict()` (what the brain builds from `GET
        /body`). Raises BodyError on anything that is not one."""
        try:
            desc = _parse(data, calibration=None)
            cal = data["calibration"]
            box = cal.get("lidar_self_box_cm")
            return replace(desc, calibration=Calibration(
                unit=cal.get("unit"), lidar_yaw_deg=float(cal["lidar_yaw_deg"]),
                track_scrub=float(cal["track_scrub"]),
                lidar_self_box_cm=None if box is None else tuple(float(v) for v in box),
                sources=dict(cal.get("sources") or {})))
        except BodyError:
            raise
        except (KeyError, TypeError, ValueError) as e:
            raise BodyError(f"not a body description: {e!r}") from e


# ---- reading body.yaml ----

def _number(value, what: str, positive: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise BodyError(f"{what} must be a finite number, got {value!r}")
    if positive and value <= 0:
        raise BodyError(f"{what} must be > 0, got {value!r}")
    return float(value)


def _pair(value, what: str) -> Tuple[float, float]:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise BodyError(f"{what} must be a [low, high] pair, got {value!r}")
    lo, hi = (_number(v, what) for v in value)
    if not lo <= hi:
        raise BodyError(f"{what} must be [low, high] with low <= high, got {value!r}")
    return lo, hi


def _parse(data: Mapping, calibration: Optional[Calibration]) -> BodyDescription:
    """A body from its yaml (or `to_dict()`) mapping; the calibration is
    filled in by the caller (a placeholder of the nominal values here)."""
    if not isinstance(data, Mapping):
        raise BodyError(f"a body description is a mapping, got {type(data).__name__}")
    name = data.get("name")
    if not isinstance(name, str) or not name:
        raise BodyError("a body needs a name")
    fp = data.get("footprint") or {}
    footprint = Footprint(_number(fp.get("length_m"), "footprint.length_m", positive=True),
                          _number(fp.get("width_m"), "footprint.width_m", positive=True))
    centre = data.get("rotation_centre_m", [0.0, 0.0])
    if not isinstance(centre, (list, tuple)) or len(centre) != 2:
        raise BodyError(f"rotation_centre_m must be [x, y], got {centre!r}")
    rotation_centre = tuple(_number(v, "rotation_centre_m") for v in centre)
    if rotation_centre != (0.0, 0.0):
        # Every consumer (safety's corridor and pivots, the sim) turns about
        # base_link; an offset centre is Y12's (a polygon about any point).
        raise BodyError(f"rotation_centre_m must be [0, 0] until Y12, got {list(centre)!r}")
    dr = data.get("drive") or {}
    kind = dr.get("kind")
    if kind not in DRIVE_KINDS:
        raise BodyError(f"drive.kind must be one of {DRIVE_KINDS}, got {kind!r}")
    diff = None
    if kind == "diff":
        d = dr.get("diff") or {}
        cpr = d.get("counts_per_rev")
        if isinstance(cpr, bool) or not isinstance(cpr, int) or cpr <= 0:
            raise BodyError(f"drive.diff.counts_per_rev must be a positive integer, got {cpr!r}")
        axles = d.get("axle_x_m")
        if not isinstance(axles, (list, tuple)) or len(axles) < 2:
            raise BodyError(f"drive.diff.axle_x_m must list at least two axles' x, front to rear, "
                            f"got {axles!r}")
        axles = tuple(_number(v, "drive.diff.axle_x_m") for v in axles)
        if any(a <= b for a, b in zip(axles, axles[1:])):
            raise BodyError(f"drive.diff.axle_x_m must run front to rear (strictly decreasing), "
                            f"got {list(axles)!r}")
        if max(abs(a) for a in axles) > footprint.length_m / 2:
            raise BodyError(f"drive.diff.axle_x_m {list(axles)!r} reaches past the footprint's "
                            f"half length {footprint.length_m / 2}")
        diff = DiffDrive(_number(d.get("wheel_radius_m"), "drive.diff.wheel_radius_m", True),
                         _number(d.get("track_m"), "drive.diff.track_m", True), cpr, axles)
    drive = Drive(kind, _number(dr.get("max_v_m_s"), "drive.max_v_m_s", positive=True), diff)
    sensors = []
    for i, s in enumerate(data.get("sensors") or []):
        if not isinstance(s, Mapping) or s.get("kind") not in SENSOR_KINDS:
            raise BodyError(f"sensors[{i}].kind must be one of {SENSOR_KINDS}, got {s!r}")
        mount = s.get("mount") or {}
        sensors.append(Sensor(s["kind"], str(s.get("name") or s["kind"]),
                              _number(mount.get("x_m"), f"sensors[{i}].mount.x_m"),
                              _number(mount.get("y_m", 0.0), f"sensors[{i}].mount.y_m"),
                              _number(mount.get("yaw_deg", 0.0), f"sensors[{i}].mount.yaw_deg")))
    gimbal = None
    for i, a in enumerate(data.get("actuators") or []):
        if not isinstance(a, Mapping) or a.get("kind") != "gimbal":
            raise BodyError(f"actuators[{i}].kind must be 'gimbal' (the one kind so far), got {a!r}")
        if gimbal is not None:
            raise BodyError("a body has at most one gimbal")
        pan, tilt = _pair(a.get("pan_deg"), "gimbal pan_deg"), _pair(a.get("tilt_deg"), "gimbal tilt_deg")
        gimbal = Gimbal(pan[0], pan[1], tilt[0], tilt[1])
    vb = data.get("verbs") or {}
    supported = vb.get("supported")
    if not isinstance(supported, (list, tuple)) or not all(isinstance(v, str) for v in supported):
        raise BodyError(f"verbs.supported must be a list of verb names, got {supported!r}")
    verbs = Verbs(tuple(supported), _number(vb.get("step_m"), "verbs.step_m", positive=True))
    cone = _number(data.get("cone_width_cm"), "cone_width_cm", positive=True)
    if calibration is None:
        calibration = Calibration(None, -90.0, 1.0, None, {})     # replaced by every caller
    return BodyDescription(name, footprint, rotation_centre, drive, tuple(sensors), gimbal,
                           verbs, cone, calibration)


def _box(value, what: str) -> Optional[Tuple[float, ...]]:
    """A self box from yaml (a list) or env (a string): None, or four floats.
    Whether it is a valid box (inside the outline, behind the lidar) is
    `robot.safety`'s to say: `SafetyController._set_body` checks it against the body's outline, at the controller's start or, when the body cannot be read then, on its first use."""
    if value is None or value == "":
        return None
    parts = value.split(",") if isinstance(value, str) else value
    if not isinstance(parts, (list, tuple)) or len(parts) != 4:
        raise BodyError(f"{what} is x_min,x_max,y_min,y_max in cm, got {value!r}")
    try:
        return tuple(float(v) for v in parts)
    except (TypeError, ValueError) as e:
        raise BodyError(f"{what} is x_min,x_max,y_min,y_max in cm, got {value!r}") from e


def _env_number(name: str, raw: str, positive: bool = False) -> float:
    """An env override, held to the file's checks (finite; > 0 for a scrub)."""
    try:
        value = float(raw)
    except ValueError as e:
        raise BodyError(f"{name} must be a number, got {raw!r}") from e
    return _number(value, name, positive)


def body_dir(name: str = DEFAULT_BODY) -> Path:
    return BODIES_DIR / name


def calibration_path(unit: str, name: str = DEFAULT_BODY) -> Path:
    """`bodies/<name>/calibration/<unit>.yaml`. A unit is a plain name
    (letters, digits, `_ . -`, no `..`): never a path (review)."""
    if unit != "<unit>" and (not _UNIT_NAME.fullmatch(unit) or ".." in unit):
        raise BodyError(f"a unit is a plain name (letters, digits, _ . -), got {unit!r}")
    return body_dir(name) / "calibration" / f"{unit}.yaml"


@functools.lru_cache(maxsize=None)
def _yaml_of(path: Path) -> dict:
    with open(path) as f:
        data = yaml.safe_load(f)
    if not isinstance(data, dict):
        raise BodyError(f"{path} does not hold a mapping")
    return data


def _nominal_calibration(data: Mapping, path: Path, lidar) -> dict:
    cal = data.get("calibration") or {}
    unknown = set(cal) - set(NOMINAL_CALIBRATION_KEYS)
    if unknown:
        raise BodyError(f"{path}: unknown calibration keys {sorted(unknown)} "
                        f"(the lidar yaw's nominal value is its mount's yaw_deg)")
    return {"lidar_yaw_deg": lidar.yaw_deg if lidar is not None else 0.0,
            "track_scrub": _number(cal.get("track_scrub"), "calibration.track_scrub", True),
            "lidar_self_box_cm": _box(cal.get("lidar_self_box_cm"), "calibration.lidar_self_box_cm")}


@functools.lru_cache(maxsize=None)
def nominal(name: str = DEFAULT_BODY) -> BodyDescription:
    """The body as body.yaml describes it: nominal calibration, no env, no
    unit. What the module constants (the aliases until Y8) are read from."""
    path = body_dir(name) / "body.yaml"
    data = _yaml_of(path)
    if data.get("name") != name:
        raise BodyError(f"{path} names the body {data.get('name')!r}, not {name!r}")
    return describe_file(path)


@functools.lru_cache(maxsize=None)
def describe_file(path) -> BodyDescription:
    """A body.yaml read from any path, with its nominal calibration: what
    `nominal()` reads for `bodies/<name>/`, and what Y9's conformance suite
    (3.294) reads a test body's description from (`tests/fixtures/bodies/`:
    no body registry exists, D-1). Parsed once per path."""
    path = Path(path)
    data = _yaml_of(path)
    parsed = _parse(data, calibration=None)
    cal = _nominal_calibration(data, path, parsed.lidar)
    return replace(parsed, calibration=Calibration(
        None, cal["lidar_yaw_deg"], cal["track_scrub"], cal["lidar_self_box_cm"],
        {k: NOMINAL for k in CALIBRATION_KEYS}))


def read_unit_file(unit: str, name: str = DEFAULT_BODY) -> dict:
    """A unit's calibration file, checked: only CALIBRATION_KEYS (and its own
    `unit:`, which must match). Raises FileNotFoundError naming the path when
    the unit has no file (criterion e)."""
    path = calibration_path(unit, name)
    if not path.is_file():
        raise FileNotFoundError(
            f"no calibration file for unit {unit!r} of body {name!r}: {path} "
            f"(PICAR_UNIT / hardware.unit name it; D-5, PLAN-body-agnostic.md Y7)")
    data = dict(_yaml_of(path))
    said = data.pop("unit", unit)
    if said != unit:
        raise BodyError(f"{path} says it is unit {said!r}, not {unit!r}")
    unknown = set(data) - set(CALIBRATION_KEYS)
    if unknown:
        raise BodyError(f"{path}: unknown calibration keys {sorted(unknown)}")
    out = {}
    # A yaw or scrub line left empty is refused, not read as nominal: an
    # operator who wrote the key believes it set (review). Delete the line
    # for the nominal value. (An empty self box is a value: no box.)
    if "lidar_yaw_deg" in data:
        out["lidar_yaw_deg"] = _number(data["lidar_yaw_deg"], f"{path}: lidar_yaw_deg")
    if "track_scrub" in data:
        out["track_scrub"] = _number(data["track_scrub"], f"{path}: track_scrub", True)
    if "lidar_self_box_cm" in data:                 # null is a value: no box on this unit
        out["lidar_self_box_cm"] = _box(data["lidar_self_box_cm"], f"{path}: lidar_self_box_cm")
    return out


def unit_from(hardware: Optional[Mapping]) -> Optional[str]:
    """The unit named for this robot: PICAR_UNIT, else `hardware.unit`; None
    when neither names one ("" is unset)."""
    unit = os.environ.get("PICAR_UNIT") or (hardware or {}).get("unit") or None
    return None if unit is None else str(unit)


def load_body(name: str = DEFAULT_BODY, unit: Optional[str] = None) -> BodyDescription:
    """The body with its calibration resolved: env > `unit`'s file (read only
    when `unit` is given; missing raises FileNotFoundError naming the path)
    > body.yaml's nominal values. Reads the environment on every call (a
    test's monkeypatch is seen); the files are parsed once."""
    base = nominal(name)
    cal = {"lidar_yaw_deg": base.calibration.lidar_yaw_deg,
           "track_scrub": base.calibration.track_scrub,
           "lidar_self_box_cm": base.calibration.lidar_self_box_cm}
    sources = {k: NOMINAL for k in CALIBRATION_KEYS}
    if unit is not None:
        for key, value in read_unit_file(unit, name).items():
            cal[key], sources[key] = value, UNIT_FILE
    yaw = os.environ.get("LIDAR_YAW_DEG") or None          # "" is unset (3.76 N1)
    if yaw is not None:
        cal["lidar_yaw_deg"], sources["lidar_yaw_deg"] = _env_number("LIDAR_YAW_DEG", yaw), ENV
    scrub = os.environ.get("TRACK_SCRUB") or None           # "" is unset (3.76 N1)
    if scrub is not None:
        cal["track_scrub"], sources["track_scrub"] = _env_number("TRACK_SCRUB", scrub, True), ENV
    box = os.environ.get("ROBOT_LIDAR_SELF_BOX_CM")
    if box is not None:                                     # "" switches a box off (3.218)
        cal["lidar_self_box_cm"], sources["lidar_self_box_cm"] = (
            _box(box, "ROBOT_LIDAR_SELF_BOX_CM"), ENV)
    return replace(base, calibration=Calibration(unit, cal["lidar_yaw_deg"], cal["track_scrub"],
                                                 cal["lidar_self_box_cm"], sources))


def sim_body() -> BodyDescription:
    """The body a simulated chassis runs as -- the simulator, the fake board,
    teleop, replay: no unit file, the env overrides applied, but track scrub
    nominal whatever TRACK_SCRUB says: the sim body does not scrub, so the
    car's correction would make it turn wrong (3.35), and GET /body must not
    describe a correction the body does not have (review)."""
    body = load_body()
    cal = body.calibration
    if cal.sources["track_scrub"] == NOMINAL:
        return body
    base = nominal(body.name).calibration
    return replace(body, calibration=replace(
        cal, track_scrub=base.track_scrub, sources={**cal.sources, "track_scrub": NOMINAL}))


def description_of(robot) -> BodyDescription:
    """`robot.describe()`, or the simulated body (`sim_body()`) for a duck-typed
    double that has no `describe()` (not a RobotInterface). An error from a
    body that has one propagates: a description is not guessed."""
    ask = getattr(robot, "describe", None)
    if not callable(ask):
        return sim_body()
    return ask()
