# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
Makes app.py, vision_core.py, rooms.py and vision_text.py importable as the
flat modules they are (`from vision_core import ...`, matching the
Dockerfile's one flat /app WORKDIR -- see app.py's own docstring). The last
two are symlinks to brain/ (3.440). Run from anywhere with:

    pytest service/vision_analyze/tests/ -q

Deliberately not under tests/ at the repo root: the service
ships as a flat directory of its own, and two `tests` packages would
collide (CLAUDE.md section 6).
"""

import sys
from pathlib import Path

_SERVICE_DIR = Path(__file__).resolve().parent.parent
if str(_SERVICE_DIR) not in sys.path:
    sys.path.insert(0, str(_SERVICE_DIR))
