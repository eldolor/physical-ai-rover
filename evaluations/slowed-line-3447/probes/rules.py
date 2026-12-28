# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""PROBE: the memory's rules, unit cases, dev or candidate."""
import cand,math
from robot.safety import SafetyController
from sim.maps import build_world
from sim.mock_robot import MockRobot,WHEEL_RADIUS_M as R
def mk(room,src="test",stop=5.):
    s=SafetyController(MockRobot(build_world("scaled_house"),render=False),stop); b={"f":room,"r":room,"src":src}
    s.forward_clearance=lambda *a,**k:(b["f"],b["src"]); s.reverse_clearance=lambda *a,**k:(b["r"],b["src"]); return s,b
V=lambda s,v,re=False:(lambda o:(round((o[0]+o[1])/2*R,4),bool(o[2])))(s.vet_wheel_velocity(v/R,v/R,revet=re))
n="cand" if cand.ON else "dev "
# lookahead-slowed then below asked line
s,b=mk(19.8); v,_=V(s,.3); b["f"]=19.0; print(n,"slowed .3 ->",v,"re-vet at 19.0:",V(s,v,True))
s.forget_cap_bar(); print(n,"  after rest, same speed re-vet:",V(s,v,True))
V(s,.3); print(n,"  new slower command .05 at 7:",(b.update(f=7.),V(s,.05),V(s,.05,True))[1:])
s,b=mk(19.8); V(s,.3); b["f"]=7.; b["r"]=7.; print(n,"direction change, reverse .05:",V(s,-.05),V(s,-.05,True))
# retrace
s,b=mk(25.,"retrace"); v,_=V(s,-.3); b["r"]=15.; print(n,"retrace -.3 ->",v,"re-vet at 15:",V(s,v,True))
# cap+lookahead
s,b=mk(19.7); s.speed_cap=lambda:.1; v,_=V(s,.3); b["f"]=19.3; print(n,"cap .1, asked .3 at 19.7 ->",v,"re-vet 19.3:",V(s,v,True))
# asked under cap: own look-ahead
s,b=mk(6.7); s.speed_cap=lambda:.1; v,_=V(s,.09); b["f"]=5.9; print(n,"cap .1, asked .09 at 6.7 ->",v,"re-vet 5.9:",V(s,v,True))
# tilt
class Tilt:
    st="watching"
    def update(s,d):pass
    def limit(s,v,o): return (v,o,None) if s.st=="watching" else (max(-.1,min(.1,v)),0.,"tilt: backing away")
    def confirm(s,v): return None
s,b=mk(30.); s.tilt=Tilt(); V(s,-.3); s.tilt.st="backing"; b["r"]=10.
print(n,"back-off astern after a -.3 command, 10 cm:",V(s,-.1,True))
# verb twists under drive: ros
s,b=mk(15.)
with s._asking(.3): print(n,"ros verb asked .3, twist .1 at 15:",V(s,.1),V(s,.1,True))
