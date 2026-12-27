# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
schema.py

One strict, typed loader for config/robot.yaml (PLAN-body-agnostic.md Y2,
PLAN-ros-alignment.md 3.269; the audit's finding C1).

Before it, only the `brain:` block was strict: every other block was read
with `dict.get(key, default)`, so a misspelled `safety.min_distance_cm` was
ignored and the 20 cm code default ran. Now:

* an unknown key in ANY block, or at the top level, raises at load, naming
  the key (`ConfigError`, a `ValueError`);
* every value is type-checked, and three safety numbers are range-checked (the
  two the plan names, and 3.442's; bounds below, written into the section
  files first);
* the blocks read typed (`mode`, `drive`, `world`, `safety`, `server`) have
  their defaults HERE and nowhere else; the blocks their consumers still
  read as dicts (`sim`, `teleop`, `hardware`, `battery`, `sim_map`) are
  checked for names and types, and keep their defaults in that consumer.

A leaf on purpose: yaml and the standard library only. robot/ and world/
import it (the simulator's programs through robot.factory); brain/ does not.
control/ reaches it at ONE place, lazily: `control.brain_config.
load_allowed_origins()` calls `allowed_origins()` below (3.267 item 3), so
`server.allowed_origins` has one parser for both servers. Lazy on both sides,
so neither package imports the other at import time. The walks service
reaches it through the same function (3.417), so the walks Lambda ships
this file and `__init__.py` (`service/lambda/build.sh`).

The `brain:` block is delegated to `control.brain_config.load_brain_config()`
(which keeps its own validation) only with `load(..., brain=True)`. The robot
server never asks: no `control` module may load in its process
(tests/test_offline_mode.py, 3.49), and it reads one brain key,
`tick_timeout_s`, whose default is `BRAIN_TICK_TIMEOUT_S` below -- pinned
equal to the brain's own DEFAULTS by tests/test_config_schema.py.

`python -m config.schema [path]` checks a file, the brain block included.
"""

from __future__ import annotations

import math
import sys
from dataclasses import dataclass, fields
from pathlib import Path
from types import MappingProxyType
from typing import Mapping, Optional

import yaml

DEFAULT_PATH = Path(__file__).resolve().parent / "robot.yaml"


class ConfigError(ValueError):
    """config/robot.yaml is not acceptable. A ValueError, so every caller that
    already refused a bad config by ValueError still does."""


# --- criterion b's bounds (3.269's section file, written before the code) ---
MIN_DISTANCE_CM_BOUNDS = (5.0, 100.0)        # [5, 100]
WATCHDOG_TIMEOUT_S_BOUNDS = (0.0, 5.0)       # (0, 5]
SENSOR_TO_BUMPER_CM_MIN = 0.0                # 3.442: under 0 adds room to a reading

# The brain's `tick_timeout_s` default, which the robot server reads for its
# 3.164 trip (TRIP_FRACTION of it). The robot server may not import control/,
# so it cannot read brain_config.DEFAULTS; pinned equal to it by
# tests/test_config_schema.py and tests/test_config_parity.py. Y3 (3.273) kept
# it two, and 3.267 item 3's lazy edge does not change that: brain_config's
# DEFAULTS are built at import, so one definition needs a MODULE-LEVEL
# control -> config import (a cycle with the brain delegation below) and puts
# config/schema.py in the walks Lambda, which imports brain_config.
BRAIN_TICK_TIMEOUT_S = 30.0


# --- value types -------------------------------------------------------------
class _Kind:
    """A named check on one value: `ok(value)`, and its name for messages."""

    def __init__(self, name: str, ok):
        self.name, self.ok = name, ok

    def __or__(self, other: "_Kind") -> "_Kind":
        return _Kind(f"{self.name} or {other.name}", lambda v: self.ok(v) or other.ok(v))


def _is_number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


NUMBER = _Kind("a finite number", _is_number)
INT = _Kind("a whole number", lambda v: isinstance(v, int) and not isinstance(v, bool))
BOOL = _Kind("true or false", lambda v: isinstance(v, bool))
TEXT = _Kind("a string", lambda v: isinstance(v, str))
URL = _Kind("a non-empty string", lambda v: isinstance(v, str) and bool(v.strip()))
NULL = _Kind("empty", lambda v: v is None)
ANY = _Kind("anything", lambda v: True)
LIST = _Kind("a list", lambda v: isinstance(v, list))
# Y19 (3.267): one parser for both servers (allowed_origins() below; the brain
# calls it from control/brain_config.load_allowed_origins, 3.267 item 3):
# a bare string is read a character at a time, an empty list refuses the twin,
# and an origin with spaces around it never matches a browser's Origin (3.273).
ORIGINS = _Kind("a non-empty list of origins, none blank or with spaces around it",
                lambda v: isinstance(v, list) and bool(v)
                and all(isinstance(s, str) and s.strip() and s == s.strip() for s in v))


# --- the typed blocks (their defaults are the only ones) -----------------------
@dataclass(frozen=True)
class SafetyConfig:
    min_distance_cm: float = 20.0
    watchdog_timeout_s: float = 1.0
    sensor_to_bumper_cm: float = 0.0
    blind_strip_memory: bool = False      # 3.431; ROBOT_BLIND_STRIP_MEMORY overrides
    # (3.218's lidar_self_box_cm moved to the unit's calibration file, Y7)


@dataclass(frozen=True)
class DriveConfig:
    mode: str = "direct"
    bridge_url: str = "http://127.0.0.1:8090"


@dataclass(frozen=True)
class WorldConfig:
    mode: str = "none"
    bridge_url: Optional[str] = None      # unset: drive.bridge_url (3.76 N1)


@dataclass(frozen=True)
class ServerConfig:
    allowed_origins: tuple = ("*",)


_TYPED_KINDS = {
    SafetyConfig: {"min_distance_cm": NUMBER, "watchdog_timeout_s": NUMBER,
                   "sensor_to_bumper_cm": NUMBER, "blind_strip_memory": BOOL},
    DriveConfig: {"mode": TEXT, "bridge_url": URL},
    WorldConfig: {"mode": TEXT, "bridge_url": URL | NULL},
    ServerConfig: {"allowed_origins": ORIGINS},
}

# --- the blocks still read as dicts: names and types only ----------------------
# A key left empty in the yaml (None) is refused unless its kind says `| NULL`:
# allowed only where the consumer reads None as unset. An empty value with a
# default would be the silent default C1 is about (review).
_DEPTH_MOUNT = {"height_cm": NUMBER | NULL, "pitch_deg": NUMBER | NULL,
                "x_cm": NUMBER | NULL, "lateral_cm": NUMBER | NULL}
_PLAIN_BLOCKS = {
    "sim": {
        "realtime": BOOL,
        "sensor_noise": {"enabled": BOOL, "stddev_cm": NUMBER, "dropout_rate": NUMBER,
                         "min_range_cm": NUMBER, "max_range_cm": NUMBER,
                         "read_latency_s": NUMBER},
        "odom_drift": {"enabled": BOOL, "left_scale": NUMBER, "right_scale": NUMBER},
    },
    "teleop": {"stall_timeout_s": NUMBER},
    "hardware": {
        "serial_port": TEXT | NULL, "lidar_port": TEXT | NULL,
        "camera_device": TEXT | INT | NULL, "command_url": TEXT | NULL,
        "unit": TEXT | NULL, "gimbal": BOOL | INT | TEXT | NULL,
        "camera_tilt_deg": NUMBER | TEXT | NULL, "depth": TEXT | NULL,
        "depth_mount": _DEPTH_MOUNT, "depth_fps": NUMBER | TEXT | NULL,
        "depth_decimate": INT | TEXT | NULL, "depth_align": TEXT | NULL,
    },
    "battery": {"low_v": NUMBER, "reserve_v": NUMBER, "poweroff_v": NUMBER,
                "reserve_max_s": NUMBER, "reserve_speed": NUMBER,     # int() by the ladder
                "shutdown_steps": LIST | NULL, "poweroff_cmd": TEXT | NULL},
    # 3.335.B: robot/demo_recorder.py, which keeps the defaults and the bounds.
    "demo": {"record": BOOL, "dir": TEXT, "rate_hz": NUMBER, "pause_s": NUMBER,
             "lead_in_s": NUMBER, "min_free_mb": NUMBER},
}
_TYPED_BLOCKS = {"safety": SafetyConfig, "drive": DriveConfig, "world": WorldConfig,
                 "server": ServerConfig}
_TOP_SCALARS = {"mode": TEXT, "sim_map": TEXT | NULL}
TOP_LEVEL_KEYS = frozenset({*_TOP_SCALARS, *_TYPED_BLOCKS, *_PLAIN_BLOCKS, "brain"})


@dataclass(frozen=True, eq=False)
class RobotConfig:
    """config/robot.yaml, checked. `raw` is the file as read (read-only), for
    the consumers that still take a dict; the typed fields are the rest."""
    raw: Mapping
    path: Optional[Path] = None
    mode: str = "sim"
    sim_map: Optional[str] = None
    safety: SafetyConfig = SafetyConfig()
    drive: DriveConfig = DriveConfig()
    world: WorldConfig = WorldConfig()
    server: ServerConfig = ServerConfig()
    # The `brain:` block: as written, or with `brain=True` the merged,
    # validated dict load_brain_config() returns.
    brain: Mapping = MappingProxyType({})
    brain_validated: bool = False

    @property
    def brain_tick_timeout_s(self) -> float:
        """The brain's hung-tick deadline (B3.3), which the robot server's
        3.164 trip is a fraction of."""
        return self.brain.get("tick_timeout_s", BRAIN_TICK_TIMEOUT_S)


# --- checking -----------------------------------------------------------------
def _where(path: Optional[Path]) -> str:
    return str(path) if path else "config"


def _block(data: Mapping, name: str, where: str) -> Mapping:
    """A block's mapping; an empty block (`sim:` with nothing under it) is {},
    and `raw` carries it as {} too, so no consumer meets a None block."""
    got = data.get(name)
    if got is None:
        return {}
    if not isinstance(got, Mapping):
        raise ConfigError(f"{where}: `{name}` must be a mapping of keys, got {got!r}")
    return got


# Y7 (3.277, D-5): keys that moved to a unit's calibration file. Refused by
# name, with where they went, so an old yaml is told rather than half-read.
MOVED_TO_CALIBRATION = {
    "hardware.track_scrub": "track_scrub",
    "safety.lidar_self_box_cm": "lidar_self_box_cm",
}


def _check_keys(given: Mapping, known, dotted: str, where: str) -> None:
    for k in given:
        moved = MOVED_TO_CALIBRATION.get(f"{dotted}{k}")
        if moved:
            raise ConfigError(f"{where}: `{dotted}{k}` moved to the unit's calibration file, "
                              f"bodies/rover/calibration/<unit>.yaml `{moved}:` (D-5, "
                              "PLAN-body-agnostic.md Y7); its env variable still wins")
    unknown = sorted(str(k) for k in given if k not in known)
    if unknown:
        names = ", ".join(f"'{dotted}{k}'" for k in unknown)
        raise ConfigError(f"{where}: unknown key{'s' if len(unknown) > 1 else ''} {names} "
                          f"(known under {dotted.rstrip('.') or 'the top level'}: "
                          f"{', '.join(sorted(map(str, known)))})")


def _check_value(value, kind: _Kind, dotted: str, where: str) -> None:
    if not kind.ok(value):
        raise ConfigError(f"{where}: `{dotted}` must be {kind.name}, got {value!r}")


def _check_plain(given: Mapping, spec: Mapping, dotted: str, where: str) -> None:
    _check_keys(given, spec, dotted, where)
    for key, value in given.items():
        kind = spec[key]
        if isinstance(kind, Mapping):
            if value is None:
                continue                   # an empty sub-block: its consumer reads `or {}`
            if not isinstance(value, Mapping):
                raise ConfigError(f"{where}: `{dotted}{key}` must be a mapping of keys, "
                                  f"got {value!r}")
            _check_plain(value, kind, f"{dotted}{key}.", where)
        else:
            _check_value(value, kind, f"{dotted}{key}", where)


def _typed(cls, given: Mapping, name: str, where: str):
    kinds = _TYPED_KINDS[cls]
    _check_keys(given, kinds, f"{name}.", where)
    values = {}
    for f in fields(cls):
        if f.name not in given:
            continue                       # left out: the default
        value = given[f.name]              # left EMPTY is refused unless `| NULL` (review)
        _check_value(value, kinds[f.name], f"{name}.{f.name}", where)
        values[f.name] = tuple(value) if f.name == "allowed_origins" else value
    return cls(**values)


def _check_bounds(safety: SafetyConfig, where: str) -> None:
    lo, hi = MIN_DISTANCE_CM_BOUNDS
    if not lo <= safety.min_distance_cm <= hi:
        raise ConfigError(f"{where}: `safety.min_distance_cm` must be in [{lo:g}, {hi:g}] cm, "
                          f"got {safety.min_distance_cm!r}")
    lo, hi = WATCHDOG_TIMEOUT_S_BOUNDS
    if not lo < safety.watchdog_timeout_s <= hi:
        raise ConfigError(f"{where}: `safety.watchdog_timeout_s` must be in ({lo:g}, {hi:g}] s, "
                          f"got {safety.watchdog_timeout_s!r}")
    if safety.sensor_to_bumper_cm < SENSOR_TO_BUMPER_CM_MIN:
        raise ConfigError(f"{where}: `safety.sensor_to_bumper_cm` must be {SENSOR_TO_BUMPER_CM_MIN:g} "
                          "cm or more (a negative one adds room to a safety reading; every body "
                          f"today needs 0.0), got {safety.sensor_to_bumper_cm!r}")


def allowed_origins(data: Optional[Mapping], *, path: Optional[Path] = None) -> list:
    """`server.allowed_origins` from an already-parsed file: the ONE parser of
    the CORS list both servers answer (3.267 item 3). The robot server reaches
    it through from_dict(); the brain through
    control.brain_config.load_allowed_origins(). Same checks, same message."""
    where = _where(path)
    data = {} if data is None else data
    if not isinstance(data, Mapping):
        raise ConfigError(f"{where}: the top level must be a mapping of keys, got {data!r}")
    return list(_server(data, where).allowed_origins)


def _server(data: Mapping, where: str) -> ServerConfig:
    """The `server:` block: from_dict() and allowed_origins() both build it
    here and nowhere else, so a check added to it binds both servers."""
    return _typed(ServerConfig, _block(data, "server", where), "server", where)


def from_dict(data: Optional[Mapping], *, path: Optional[Path] = None) -> RobotConfig:
    """Check an already-parsed config (a test's dict, or the yaml as read)."""
    where = _where(path)
    data = {} if data is None else data
    if not isinstance(data, Mapping):
        raise ConfigError(f"{where}: the top level must be a mapping of keys, got {data!r}")
    _check_keys(data, TOP_LEVEL_KEYS, "", where)
    for key, kind in _TOP_SCALARS.items():
        if key in data:
            _check_value(data[key], kind, key, where)
    for name, spec in _PLAIN_BLOCKS.items():
        _check_plain(_block(data, name, where), spec, f"{name}.", where)
    typed = {name: (_server(data, where) if cls is ServerConfig
                    else _typed(cls, _block(data, name, where), name, where))
             for name, cls in _TYPED_BLOCKS.items()}
    _check_bounds(typed["safety"], where)
    brain = _block(data, "brain", where)
    if "tick_timeout_s" in brain and not (_is_number(brain["tick_timeout_s"])
                                          and brain["tick_timeout_s"] > 0):
        # The brain refuses it too, at its own start; the robot server reads
        # it as well, and must not start on it either.
        raise ConfigError(f"{where}: `brain.tick_timeout_s` must be a positive number, "
                          f"got {brain['tick_timeout_s']!r}")
    top = {k: data[k] for k in _TOP_SCALARS if data.get(k) is not None}
    blocks = {*_PLAIN_BLOCKS, *_TYPED_BLOCKS, "brain"}
    raw = {k: ({} if k in blocks and v is None else v) for k, v in data.items()}
    return RobotConfig(raw=MappingProxyType(raw), path=path, brain=MappingProxyType(dict(brain)),
                       **top, **typed)


def load(path: str | Path | None = None, *, brain: bool = False) -> RobotConfig:
    """Read and check config/robot.yaml (or `path`). With `brain=True` the
    `brain:` block is also handed to load_brain_config() -- never in the robot
    server's process (module docstring)."""
    path = Path(path) if path else DEFAULT_PATH
    with open(path) as f:
        data = yaml.safe_load(f)
    cfg = from_dict(data, path=path)
    if not brain:
        return cfg
    from control.brain_config import load_brain_config   # lazy: see the docstring

    merged = load_brain_config(path)
    return RobotConfig(**{**{f.name: getattr(cfg, f.name) for f in fields(cfg)},
                          "brain": MappingProxyType(merged), "brain_validated": True})


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    path = argv[0] if argv else None
    try:
        cfg = load(path, brain=True)
    except (ValueError, OSError) as exc:
        print(f"config: REFUSED -- {exc}", file=sys.stderr)
        return 1
    print(f"config: OK -- {cfg.path} (mode {cfg.mode}, safety {cfg.safety})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
