# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""brain/model_config.py -- config/models.json, read once (Y17, 3.284).

The cloud model IDs, region pins and prices live in config/models.json and
nowhere else in code (tests/test_models_parity.py greps for strays). The
brain's readers (brain/vision.py, brain/room_prior.py) and the tools
(tools/inventory_label.py) take their values from here.

Two other readers keep their own few lines, on purpose: control/admin_prices.py
(the walks Lambda ships control/ and config/ but not brain/) and
service/vision_analyze/vision_core.py (its own build context).

A missing or unreadable file raises at import, naming the path: there is no
default in code to fall back to, because a silent default is the drift the
file exists to remove.
"""

import json
from pathlib import Path

MODELS_PATH = Path(__file__).resolve().parents[1] / "config" / "models.json"


def load(path: Path = MODELS_PATH) -> dict:
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError) as e:
        raise RuntimeError(f"cannot read the model config {path}: {e}") from e


MODELS = load()
