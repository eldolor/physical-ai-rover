# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.446.B, why bar 5 missed: 3.422 criterion 1 live, the true room and the vetted speed around the stop. Run from the root of a tree."""
import sys; sys.path.insert(0,".")
import time,math,logging
import robot.server as server, robot.safety as sf
from fastapi.testclient import TestClient
import tests.test_wheels_command as t
from tests import footprint_sweep as fs
log=[]
real=sf.SafetyController.vet_wheel_velocity
def vet(self,l,r,*a,**k):
    o=real(self,l,r,*a,**k); w=getattr(self.robot,"world",None)
    if l>0 and r>0 and w is not None: log.append((time.monotonic(),fs.truth(w,1)[0],o[0]))
    return o
sf.SafetyController.vet_wheel_velocity=vet
rg,b=server.get_robot,{}
def keep(*a,**k): b["r"]=rg(*a,**k); return b["r"]
server.get_robot=keep
with TestClient(server.create_app()) as c:
    r=t._criterion_1((c,b["r"].world))
t0=log[0][0]; i=next(i for i,x in enumerate(log) if x[2]==0)
for x in log[i-4:i+4]: print(round(x[0]-t0,3),"truth",round(x[1],2),"vetted",round(x[2],2))
print("end",r["end"],"late", r["health"]["wheel_loop"].get("late_ticks"))
