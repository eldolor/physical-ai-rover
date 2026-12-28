# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""PROBE: the deterministic red test. A wall astern (or ahead), the server's vets by hand, no clock."""
import cand,math
from robot.safety import SafetyController
from sim.maps import build_world
from sim.mock_robot import MockRobot,WHEEL_RADIUS_M as R
def stub(v,stop,off,way):
    r=MockRobot(build_world("scaled_house"),render=False); s=SafetyController(r,stop)
    room=[s.required_clearance_cm(v)+off]
    s.forward_clearance=s.reverse_clearance=lambda *a,**k:(round(room[0],1),"test")
    w=way*v/R; l,rr,_=s.vet_wheel_velocity(w,w); 
    for i in range(400):
        room[0]-=abs(l)*R*100*.05
        l,rr,why=s.vet_wheel_velocity(l,rr,revet=True)
        if why: break
    return s.required_clearance_cm(v),room[0],i
for v in(.1,.3,.6):
  for stop in(5.,20.):
    for way in(1,-1):
      e=[stub(v,stop,k/10,way) for k in range(1,41)]
      print("cand" if cand.ON else "dev",v,stop,way,"line",e[0][0],"ends min/max",round(min(x[1] for x in e),2),round(max(x[1] for x in e),2),"past line by >0.15:",sum(x[0]-x[1]>.15 for x in e),"of 40")
