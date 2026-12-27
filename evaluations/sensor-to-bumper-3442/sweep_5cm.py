# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.442.A evidence 5: the footprint sweep's ground truth, forward, at a 5 cm stop, one offset and
one house a run (96 runs).

Run from the repo root: python evaluations/sensor-to-bumper-3442/sweep_5cm.py <offset_cm> <house>
"""
import sys, json, hashlib, logging
sys.path.insert(0,'.'); logging.disable(logging.CRITICAL)
from tests import footprint_sweep as fs
import robot.safety as S
off,h=float(sys.argv[1]),sys.argv[2]; real=S.SafetyController
fs.SafetyController=lambda r,_c: real(r,5.0,sensor_to_bumper_cm=off)
r=fs.sweep((h,),4,0,directions=(+1,))
sha=hashlib.sha256(json.dumps(r,sort_keys=True,default=repr).encode()).hexdigest()[:12]
m=[x for x in r if x['T_after_move']<1e9]
print(f"{h} off {off} runs {len(r)} sha {sha} contacts {sum(x['min_G']<min(x['G0'],fs.G_BAR_CM)-1e-6 for x in r)} moved {len(m)} least room after a move {min(x['T_after_move'] for x in m):.2f} mean travel {sum(x['travel'] for x in r)/len(r):.2f}")
