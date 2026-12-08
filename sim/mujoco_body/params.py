# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""`params.yaml`, loaded: the MuJoCo body's physical values (3.329 A.1)."""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
PARAMS = HERE / "params.yaml"
SECTIONS = ("mass", "suspension", "tyre", "motor", "solver", "house", "sensors")


@dataclass(frozen=True)
class Params:
    mass: dict
    suspension: dict
    tyre: dict
    motor: dict
    solver: dict
    house: dict
    sensors: dict


def load_params(path: Path = PARAMS, **overrides) -> Params:
    """The file's values; `overrides` replaces whole entries by
    `section__key=value` (e.g. `tyre__friction=1.0`), for a run that states it."""
    raw = yaml.safe_load(Path(path).read_text())
    missing = [s for s in SECTIONS if s not in raw]
    extra = [s for s in raw if s not in SECTIONS]
    if missing or extra:
        raise ValueError(f"params: missing {missing}, unknown {extra}")
    data = {s: dict(raw[s]) for s in SECTIONS}
    for k, v in overrides.items():
        sec, _, key = k.partition("__")
        if sec not in data or key not in data[sec]:
            raise ValueError(f"params: no {k}")
        data[sec][key] = v
    return Params(**data)


# -- named fitted sets (3.354) --------------------------------------------------
# A fitted set is a file in `fits/` that a run loads explicitly by name: its
# `overrides` replace entries of params.yaml (whose defaults never change for
# a fit), and its `harness` holds values that belong to the run's command
# route, not the body (e.g. the latency from a stop's send to the board).

FITS = HERE / "fits"
HARNESS_KEYS = ("route_latency_s",)


@dataclass(frozen=True)
class Fit:
    name: str
    params: Params
    harness: dict
    overrides: dict


def load_fit(name: str, path: Path = PARAMS) -> Fit:
    """The fitted set `fits/<name>.yaml` over `path`'s values. An unknown
    section, key or harness value is refused, never ignored."""
    if not name.replace("_", "").isalnum():
        raise ValueError(f"fit: bad name {name!r}")
    raw = yaml.safe_load((FITS / f"{name}.yaml").read_text())
    if not isinstance(raw, dict):
        raise ValueError(f"fit {name}: not a mapping")
    extra = sorted(set(raw) - {"fit", "section", "overrides", "harness"})
    if extra or raw.get("fit") != name:
        raise ValueError(f"fit {name}: unknown {extra} or a 'fit:' that is not its name")
    overrides = raw.get("overrides") or {}
    harness = raw.get("harness") or {}
    if not isinstance(overrides, dict) or not isinstance(harness, dict):
        raise ValueError(f"fit {name}: overrides and harness must be mappings")
    flat = {}
    for sec, vals in overrides.items():
        if not isinstance(vals, dict) or not vals:
            raise ValueError(f"fit {name}: section {sec} must map keys to values")
        for key, v in vals.items():
            if isinstance(v, bool) or not isinstance(v, (int, float, str)) \
                    or (isinstance(v, float) and not math.isfinite(v)):
                raise ValueError(f"fit {name}: {sec}.{key} is not a finite value")
            flat[f"{sec}__{key}"] = v
    harness = dict(harness)
    unknown = [k for k in harness if k not in HARNESS_KEYS]
    bad = [k for k, v in harness.items() if isinstance(v, bool) or not isinstance(v, (int, float))
           or not 0 <= v < math.inf]
    if unknown or bad:
        raise ValueError(f"fit {name}: unknown harness {unknown}, not a number >= 0 {bad}")
    return Fit(name=name, params=load_params(path, **flat), harness=harness, overrides=flat)
