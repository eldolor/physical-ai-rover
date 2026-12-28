# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""PROBE. The ROS chain (tests/ros_verb_sweep.py) with the wheel loop's vet as the server calls it (revet=True).
Paired on seeds. args: seed starts stop out"""
import cand,sys,math,random,json
from tests import ros_verb_sweep as rv, footprint_sweep as fs
from robot.safety import SafetyController
seed,n,stop,out=int(sys.argv[1]),int(sys.argv[2]),float(sys.argv[3]),sys.argv[4]
def tick(self):
    w=self.inner.get_wheel_state(); l,r=w["left"]["velocity_rad_s"],w["right"]["velocity_rad_s"]
    if l or r:
        v0=(l+r)/2*w['wheel_radius_m']; m=getattr(self.safety,'_cap_bar_v',None); ACT[0]+=bool(m and v0*m>0 and self.safety.required_clearance_cm(m)>self.safety.required_clearance_cm(v0))
        nl,nr,_=self.safety.vet_wheel_velocity(l,r,revet=True)
        if (nl,nr)!=(l,r): self.inner.set_wheel_velocity(nl,nr)
        b=(self.inner.world.x,self.inner.world.y,self.inner.world.theta)
        self.inner.advance(rv.LOOP_S); self.on_advance(b)
    else: self.safety.forget_cap_bar()
rv.SafeChain._tick=tick; ACT=[0]
real=SafetyController; rv.SafetyController=lambda r,_c: real(r,stop)
rows=[]; rng=random.Random(f"3447-ros-{seed}")
H=("starter_house","scaled_house","home_first_floor","complex_house")
# 1 verbs
for h in H:
    for x,y in fs.starts(h,n,seed):
        for a in ("FORWARD","REVERSE"):
            for sp in (17,50,100):
                k=rng.randrange(1<<16); r=rv.run(h,x,y,rng.uniform(0,2*math.pi),a,sp,k)
                rows.append(["verb",h,a,sp,ACT[0]]); ACT[0]=0; ([r["travel_cm"],r["worst_T_after_move"] if r["worst_T_after_move"]<1e9 else None,bool(r["refused"]),r["min_G"]])
# 2 nav2-like stream: 20 Hz posts with R4's measured delays; steady, or slowing to a goal `g` cm short of the wall
from sim.maps import build_world
from sim.mock_robot import MockRobot
class T:  # a stand-in request
    def __init__(s,v): s.content=json.dumps({"linear_m_s":v,"angular_rad_s":0.0}).encode()
for h in H:
    for x,y in fs.starts(h,n,seed+1):
      for d in (1,-1):
        th=rng.uniform(0,2*math.pi)
        for v in (.1,.3):
          for g in (None,8.0,12.0):
            k=rng.randrange(1<<16) if g is None else k
            w=build_world(h); w.x,w.y,w.theta=x,y,th; T0=fs.truth(w,d)[0]
            if not 12<T0<200: continue
            line=max(stop,3+100*(.25*v+v*v)); b=(T0-max(line+4,g+6 if g else 0)-6*rng.random())/30*d
            if b*d>0: w.x+=b*math.cos(th); w.y+=b*math.sin(th)
            r=MockRobot(w,render=False); s=real(r,stop); mn=[1e9]
            ch=rv.SafeChain(r,s,k,lambda b: mn.__setitem__(0,min(mn[0],fs.truth(w,d)[1]))); t0=ch.clock.now
            for i in range(120):
                if g is None: vv=v
                else:
                    left=(fs.truth(w,d)[0]-g)/100
                    vv=0 if left<=.005 else min(v,max(.03,left*1.0))
                ch.handler(T(d*vv)); ch.run_until(t0+(i+1)*.05)
            ch.run_until(ch.clock.now+.4)
            rows.append(["nav",h,d,v,g,ACT[0]]); ACT[0]=0; ([fs.truth(w,d)[0],mn[0]])
json.dump(rows,open(out,"w"))
