# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""PROBE: held arcs, 5 cm stop, seed 15. The nearest true gap, and v driven with the reading at or under the asked line."""
import cand,math,random,sys
from robot.safety import SafetyController
from tests import footprint_sweep as fs
from sim.maps import build_world
from sim.mock_robot import MockRobot,WHEEL_RADIUS_M as R
rng=random.Random("3447-arc-15"); jobs=[(h,x,y,rng.uniform(0,6.283),rng.choice((-1,1))*rng.uniform(.2,.8)) for h in ("starter_house","scaled_house","home_first_floor","complex_house") for x,y in fs.starts(h,6,15) for _ in range(2)]
for v in(.1,.3):
 for d in(1,-1):
  for every in(0,50,250):
    past=worst=contact=0; tr=0; gaps=[]
    for h,x,y,th,om in jobs:
        w=build_world(h); w.x,w.y,w.theta=x,y,th; r=MockRobot(w,render=False); s=SafetyController(r,5.)
        need=s.required_clearance_cm(v); half=om*.172/2; c=((d*v-half)/R,(d*v+half)/R); mn=g0=fs.truth(w,d)[1]; nxt=0; bad=0
        for k in range(1,81):
            while nxt is not None and nxt<k*50-10:
                l,q,_=s.vet_wheel_velocity(*c); r.set_wheel_velocity(l,q); nxt=nxt+every if every else None
            ws=r.get_wheel_state(); a,b=ws["left"]["velocity_rad_s"],ws["right"]["velocity_rad_s"]
            if not a and not b: s.forget_cap_bar(); continue
            l,q,_=s.vet_wheel_velocity(a,b,revet=True); r.set_wheel_velocity(l,q)
            if abs(l+q)>1e-6:
                cl=(s.forward_clearance() if d>0 else s.reverse_clearance())[0]
                if cl is not None and need-cl>1e-6: bad=max(bad,need-cl)
            r.advance(.05); mn=min(mn,fs.truth(w,d)[1])
        past+=bad>0; worst=max(worst,bad); contact+=mn<min(g0,1)-1e-6; tr+=math.hypot(w.x-x,w.y-y)*30; gaps.append(mn)
    print("cand" if cand.ON else "dev ",v,d,"every",every,"n",len(jobs),"driven past line",past,"worst",round(worst,1),"under 1cm",contact,"travel",round(tr/len(jobs),1),flush=True)
