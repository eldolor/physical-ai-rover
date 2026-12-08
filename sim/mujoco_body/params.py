# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""`params.yaml`, loaded: the MuJoCo body's physical values (3.329 A.1)."""

from __future__ import annotations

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
