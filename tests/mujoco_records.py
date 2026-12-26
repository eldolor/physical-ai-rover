# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.402: the gains the MuJoCo records were measured on.

Until 3.402 `sim/mujoco_body/params.yaml` carried B-2's placeholder speed
PID, kp 200 (ki 2000 and kd 0 are unchanged). 3.329's B and C records, and
their C2 and R1 rows, were measured on those defaults and do not store the
gains. Since 3.402 the defaults are the firmware's (kp 20), so a test that
re-runs one of those records asks for `recorded_gains`: params.yaml then
reads `motor.pid_kp` 200 for that test, unless the caller states it. The records stay as measured.
3.409 re-recorded them at kp 20 beside them, in each harness's
`results-kp20/` (the user, 2026-12-23: "Record beside, keep frozen");
`tests/test_mujoco_kp20_3409.py` re-runs those on the defaults.
"""

from __future__ import annotations

import pytest

RECORDED_PID_KP = 200.0


@pytest.fixture
def recorded_gains(monkeypatch):
    """params.yaml as the records read it: `motor.pid_kp` 200. Patched where
    the file is parsed, so every caller sees it, however it imported
    `load_params` (the C and C2 run modules load by file path, outside
    sys.modules). A stated override (a fit's kp 20) still wins."""
    from sim.mujoco_body import params as prm
    real = prm.yaml

    class _AsRecorded:
        @staticmethod
        def safe_load(text):
            raw = real.safe_load(text)
            if isinstance(raw, dict) and isinstance(raw.get("motor"), dict) and "pid_kp" in raw["motor"]:
                raw["motor"]["pid_kp"] = RECORDED_PID_KP
            return raw

    monkeypatch.setattr(prm, "yaml", _AsRecorded)
    yield RECORDED_PID_KP
