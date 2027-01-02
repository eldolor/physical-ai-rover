# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.461.A: the simulated sensors' server. The depth camera sees the drop only with `SEEN=1`; without it the floor looks whole,
as a glossy floor did to the real camera (3.159, 3.252)."""
import os

import room

room.patch(with_drop=os.environ.get("SEEN") == "1")
from sim.sensor_server import app  # noqa: E402, F401
