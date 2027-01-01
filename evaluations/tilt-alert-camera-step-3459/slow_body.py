# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.459.A: the simulated body's server, with the fake board's pan servo at `SERVO_DPS` degrees a second (the
firmware's is 270), so that a camera step is as long as the case wants."""
import os

from sim import fake_esp32

fake_esp32.GIMBAL_DEG_PER_S = float(os.environ.get("SERVO_DPS") or fake_esp32.GIMBAL_DEG_PER_S)
from sim.body_server import app  # noqa: E402, F401
