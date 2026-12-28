# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""PROBE. Held /wheels in process: the server's two vets on an exact clock, truth from footprint_sweep.
args: seed starts"""
import cand,sys,math,random,json
from concurrent.futures import ProcessPoolExecutor
from robot.safety import SafetyController
from tests import footprint_sweep as fs
from sim.maps import build_world
from sim.mock_robot import MockRobot,WHEEL_RADIUS_M as R
H=("starter_house","scaled_house","home_first_floor","complex_house")
def run(job):
    house,x,y,deg,d,stop,v,every,phase=job
    w=build_world(house); w.x,w.y,w.theta=x,y,math.radians(deg)
    r=MockRobot(w,render=False); s=SafetyController(r,stop); c=d*v/R
    T0,G0,_=fs.truth(w,d); line=max(stop,3+100*(.25*v+v*v))
    if 200>T0>line+3:   # start 2 to 12 cm short of the line, on the same track
        b=(T0-line-2-10*((phase*7.3)%1))/30*d
        if b*d>0: w.x+=b*math.cos(w.theta); w.y+=b*math.sin(w.theta); x,y=w.x,w.y; T0,G0,_=fs.truth(w,d)
    need=s.required_clearance_cm(v)
    first=(s.forward_clearance() if d>0 else s.reverse_clearance())[0]
    refused0=first is not None and first<=need
    ts=[]; t=0; nxt=0.0; minG=G0; still=0; past=0
    for k in range(1,int(8/.05)+1):
        tick=k*50.0+phase
        while nxt is not None and nxt<tick:
            l,rr,_=s.vet_wheel_velocity(c,c); r.set_wheel_velocity(l,rr)
            nxt=nxt+every if every else None
        ws=r.get_wheel_state(); a=ws["left"]["velocity_rad_s"]; b=ws["right"]["velocity_rad_s"]
        if not a and not b:
            s.forget_cap_bar(); still+=1
            if still>8: break
            continue
        still=0
        l,rr,_=s.vet_wheel_velocity(a,b,revet=True)
        if (l,rr)!=(a,b): r.set_wheel_velocity(l,rr)
        x1,y1=w.x,w.y; r.advance(.05)
        if math.hypot(w.x-x1,w.y-y1)>1e-9: minG=min(minG,fs.truth(w,d)[1])
    T,G,_=fs.truth(w,d)
    clr=(s.forward_clearance() if d>0 else s.reverse_clearance())[0]
    return dict(house=house,T0=T0,T=T,G0=G0,minG=minG,need=need,clr=clr,refused0=refused0,
                travel=math.hypot(w.x-x,w.y-y)*30, stopped=still>8)
if __name__=="__main__":
    seed,n=int(sys.argv[1]),int(sys.argv[2]); rng=random.Random(f"3447-{seed}")
    S=[(h,x,y,rng.uniform(0,360),rng.uniform(1,49)) for h in H for x,y in fs.starts(h,n,seed) for _ in range(6)]
    with ProcessPoolExecutor(int(sys.argv[3])) as p:
      for stop in [float(sys.argv[4])]:
       for v in (.1,.3):
        for d in (1,-1):
         for every in (0,20,50,250,300):
          rs=list(p.map(run,[(h,x,y,g,d,stop,v,every,ph) for h,x,y,g,ph in S],chunksize=8))
          m=[r for r in rs if r["travel"]>.01 and r["stopped"] and r["clr"] is not None and r["T"]<200]
          # how far the vet's own final reading sits under the asked line
          under=[r["need"]-r["clr"] for r in m]; g=sum(u>.15 for u in under)
          open(sys.argv[5],"a").write(json.dumps([stop,v,d,every,rs])+"\n")
          print(f"{'cand' if cand.ON else 'dev '} stop{stop:g} v{v} {'ahead ' if d>0 else 'astern'} every{every:3d}: n{len(rs)} moved+stopped {len(m)} past-line {g} worst-past {max(under,default=0):.2f} minT {min((r['T'] for r in m),default=0):.2f} minG {min(r['minG'] for r in rs):.2f} refused0 {sum(r['refused0'] for r in rs)} travel {sum(r['travel'] for r in rs)/len(rs):.2f}",flush=True)
