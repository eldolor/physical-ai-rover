# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.339: Genesis's calibration cache pinned
(evaluations/engine-reeval-3332/genesis/adapter_genesis.py).

A compliance calibration whose drop check or slope measurement failed is used
for that run and never cached. It used to be put in the table anyway, so when
a soft layer's new key in the same call saved the table (H2's shag), the
failed entry reached the shared calib-<variant>.json (found 2026-12-05 by
3.338.G's worker). A soft layer bisected on that failed call's Rover is not
cached either, and a failed entry an older run left in the file is dropped.
The check runs `_calibrate` with both measurements stubbed, in Genesis's own
venv (R1I's setup.sh), and skips where it is not installed.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

EVAL = Path(__file__).resolve().parents[1] / "evaluations" / "engine-reeval-3332"
PY = EVAL / ".engines" / "venv-genesis" / "bin" / "python"

CHECK = r'''
import json, sys
from pathlib import Path
sys.path[:0] = ["harness", "genesis"]
import common as C, scenes as S, adapter_genesis as A
P = C.params()
pt = dict(C.nominal_point(P), driven="all6", compliance="compliant_1.5mm")
scene = S.build("H2", P, pt, {"kind": "shag", "sink_mm": 10.0})
assert any(b.kind == "soft" for b in scene.bodies)
tmp = Path(sys.argv[1])
A.C.results_dir = lambda engine: tmp
f = tmp / "calib-default.json"
bad = {"impedance": A.IMPEDANCE, "slopes": {"error": "stub"}, "drop": {"peak_mm": 1.0},
       "timeconst": 0.04, "measured_m": 0.0015}
good = dict(bad, slopes={"k": 1.0})
calls = []

def make(entry):
    sim = A.Sim.__new__(A.Sim)
    sim.P, sim.point, sim.scene_def, sim.variant = P, pt, scene, "default"
    sim._timeconst_soft = {}
    sim._calibrate_compliance = lambda target: (calls.append("compliance"), dict(entry))[1]
    sim._bisect = lambda fn, target: (calls.append("soft"), {"timeconst": 0.05, "measured_m": target})[1]
    return sim

def keys():
    return sorted(k for k in json.loads(f.read_text()) if not k.startswith("_")) if f.exists() else []

# 1. a failed compliance and a new soft layer: both used this run, neither cached
sim = make(bad)
sim._calibrate()
assert calls == ["compliance", "soft"], calls
assert sim._slopes == {"error": "stub"} and sim._timeconst_soft["shag"] == 0.05
assert keys() == [], keys()

# 2. a failed compliance entry already in the file (an older run's) is dropped
#    when it is measured again and fails again
ck = (f"compliance:{A.COMPLIANCE_CAL_VERSION}:d={A.IMPEDANCE!r}:"
      f"compliant_1.5mm:mass={pt['mass']!r}:com_x={pt['com_x']!r}")
C.cal_save(f, P, {ck: dict(bad)}, None, "default")
assert keys() == [ck]
calls.clear()
make(bad)._calibrate()
assert calls == ["compliance", "soft"], calls
assert keys() == [], keys()

# 3. a good compliance: it and the soft layer bisected on it are cached
calls.clear()
make(good)._calibrate()
assert calls == ["compliance", "soft"], calls
ks = keys()
assert len(ks) == 2 and ks[0] == ck and ks[1].startswith("soft:"), ks

# 4. both read from the cache, neither measured
calls.clear()
sim = make(bad)
sim._calibrate()
assert calls == [] and sim._slopes == {"k": 1.0}, calls
print("ok")
'''


@pytest.mark.skipif(not PY.exists(), reason="Genesis's venv is not installed (setup.sh genesis)")
def test_failed_compliance_calibration_is_never_cached(tmp_path):
    p = subprocess.run([str(PY), "-I", "-c", CHECK, str(tmp_path)], cwd=EVAL, capture_output=True,
                       text=True,
                       timeout=300)
    assert p.returncode == 0 and p.stdout.strip().endswith("ok"), (p.stdout[-2000:], p.stderr[-4000:])
