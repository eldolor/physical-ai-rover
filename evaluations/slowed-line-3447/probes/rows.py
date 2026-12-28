# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""PROBE. rows.py line|arc|retrace seed. Per row: runs clamped, runs and ticks where the memory acted. Starts near the line, 1 s watchdog on 'once'."""
import cand,math,random,sys,json
from concurrent.futures import ProcessPoolExecutor
from robot.safety import SafetyController
from tests import footprint_sweep as fs
from sim.maps import build_world
from sim.mock_robot import MockRobot,WHEEL_RADIUS_M as R
H=("starter_house","scaled_house","home_first_floor","complex_house"); BOX=(-7.1,3.2,-10.7,8.5)
def hold(w,r,s,v,om,every,phase,secs,out,wd=None):
    half=om*.172/2; c=((v-half)/R,(v+half)/R); nxt=0.; d=1 if v>0 else -1; need=s.required_clearance_cm(v)
    for k in range(1,int(secs/.05)+1):
        tick=k*50.+phase
        while nxt is not None and nxt<tick:
            l,q,_=s.vet_wheel_velocity(*c); r.set_wheel_velocity(l,q); nxt=nxt+every if every else None
        if wd and not every and tick>1000: r.stop()
        ws=r.get_wheel_state(); a,b=ws["left"]["velocity_rad_s"],ws["right"]["velocity_rad_s"]
        if not a and not b:
            s.forget_cap_bar(); out["rest"]=out.get("rest",0)+1
            if out["rest"]>6 : break
            continue
        out["rest"]=0; v0=(a+b)/2*R
        m=getattr(s,"_cap_bar_v",None)
        l,q,why=s.vet_wheel_velocity(a,b,revet=True); r.set_wheel_velocity(l,q)
        if m and v0*m>0 and s.required_clearance_cm(m)>s.required_clearance_cm(v0): out["act"]=out.get("act",0)+1
        if why and "clamped:" in why: out["clamp"]=1
        r.advance(.05)
def one(j):
    kind,h,x,y,th,om,ph,v,d,every,stop,fwd=j
    w=build_world(h); w.x,w.y,w.theta=x,y,th; out={}
    r=MockRobot(w,render=False); s=SafetyController(r,stop,self_box_cm=BOX) if kind=="retrace" else SafetyController(r,stop)
    if kind=="retrace":
        hold(w,r,s,.1,0.,50,0.,fwd/10.,{}); r.set_wheel_velocity(0.,0.); s.vet_wheel_velocity(0.,0.)
        out["fwd"]=math.hypot(w.x-x,w.y-y)*30; x,y=w.x,w.y; out["src"]=s.reverse_clearance()[1]
    else:
        T0=fs.truth(w,d)[0]; line=max(stop,3+100*(.25*v+v*v))
        if 200>T0>line+3:
            b=(T0-line-2-10*((ph*7.3)%1))/30*d
            if b*d>0: w.x+=b*math.cos(th); w.y+=b*math.sin(th); x,y=w.x,w.y
    hold(w,r,s,d*v,om,every,ph,5 if kind!="retrace" else 7,out,wd=kind=="retrace")
    out["back"]=math.hypot(w.x-x,w.y-y)*30; return out
if __name__=="__main__":
    kind,seed=sys.argv[1],int(sys.argv[2]); rng=random.Random(f"3447-{kind}-{seed}")
    base=[(h,x,y,rng.uniform(0,6.283),rng.choice((-1,1))*rng.uniform(.2,.8) if kind=="arc" else 0.,rng.uniform(1,49),rng.uniform(20,60)) for h in H for x,y in fs.starts(h,6 if kind=="arc" else 3,seed) for _ in range(2 if kind=="arc" else 4)]
    rows=[(v,d,e,st) for st,v in (((5.,.1),(5.,.3),(5.,.6),(20.,.6)) if kind=="line" else ((5.,.1),(5.,.3))) for d in ((1,-1) if kind!="retrace" else (-1,)) for e in ((0,20,50,250,300) if kind=="line" else (0,50,250,300))]
    pick=[tuple(map(float,q.split(","))) for q in sys.argv[3:]]; rows=[(v,d,int(e),5.) for v,d,e in pick]
    for v,d,e,st in rows:
        rs=[one((kind,h,x,y,th,om,ph,v,d,e,st,fw)) for h,x,y,th,om,ph,fw in base]
        x="cand" if cand.ON else "dev "
        if kind=="retrace":
            m=[(i,q) for i,q in enumerate(rs) if q["fwd"]>=19 and q["src"]=="retrace"]
            print(kind,x,v,"every",e,"n",len(m),"back>=15",sum(q["back"]>=15 for _,q in m),"mean back",round(sum(q["back"] for _,q in m)/len(m),1),"works",[i for i,q in m if q["back"]>=15],flush=True)
        else: print(kind,x,"stop",st,"v",v,"d",d,"every",e,"n",len(rs),"clamped",sum("clamp" in q for q in rs),"acting runs",sum("act" in q for q in rs),"acting ticks",sum(q.get("act",0) for q in rs),flush=True)
