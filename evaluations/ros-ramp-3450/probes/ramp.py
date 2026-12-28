# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""THROWAWAY PROBE (8l). ROS verbs through 3.24's chain with the server's loop (revet), 5 cm stop.
Paired arms on the same start and the same delays: dev; fix = the verb's asked line on every twist in its direction;
direct = drive: direct's guarded verb. body: ideal, or slow (chassis brakes/speeds up at 0.5 m/s2; the vet reads the setpoint)."""
import sys,json,math,random
from pathlib import Path; sys.path.insert(0,str(Path(__file__).resolve().parents[3]))
import logging; logging.disable(50)
import httpx
import robot.safety as rs
from tests import footprint_sweep as fs, ros_verb_sweep as rv
from sim.maps import build_world
from sim.mock_robot import MockRobot
import threading
import os; DUR=float(os.environ.get("DUR",".5")); LINGER=os.environ.get("LINGER"); STOP=5.0; H=("starter_house","scaled_house","home_first_floor","complex_house")
V={17:.102,50:.3,100:.6}
class Fix(rs.SafetyController):
    way=0; kept=None
    def _line_v(self,v,capped,revet):
        r=super()._line_v(v,capped,revet)
        if self._asked_v_m_s is not None: self.kept=self._asked_v_m_s
        a=self._asked_v_m_s or (self.kept if LINGER else None)
        if a is not None and self.way*v>0:
            r=math.copysign(max(abs(r),a),v); self._cap_bar_v=r
        return r
class Chain(rv.SafeChain):
    slow=0; act=0; minread=1e9
    def _tick(s):
        w=s.inner.get_wheel_state(); l,r=w["left"]["velocity_rad_s"],w["right"]["velocity_rad_s"]; R=w["wheel_radius_m"]
        if l or r:
            nl,nr,_=s.safety.vet_wheel_velocity(l,r,revet=True)
            if (nl,nr)!=(l,r): s.inner.set_wheel_velocity(nl,nr)
            l,r=nl,nr
        else: s.safety.forget_cap_bar()
        b=(s.inner.world.x,s.inner.world.y,s.inner.world.theta)
        if not s.slow:
            if l or r: s.inner.advance(rv.LOOP_S); s.on_advance(b)
            return
        t=(l+r)/2*R; a=getattr(s,"real",0.0); a+=max(-s.slow*.05,min(s.slow*.05,t-a)); s.real=a
        if a:
            s.inner.set_wheel_velocity(a/R,a/R); s.inner.advance(rv.LOOP_S); s.inner.set_wheel_velocity(l,r); s.on_advance(b)
class Body(rv.ros_drive.RosDriveRobot):
    def stop(self):
        o=super().stop()
        for t in threading.enumerate():
            if t.name=="ros-stop-zero" and t is not threading.current_thread(): t.join(10)
        return o
def go(cls,h,x,y,th,act,sp,seed,slow):
    w=build_world(h); w.x,w.y,w.theta=x,y,th; d=1 if act=="FORWARD" else -1
    inner=MockRobot(w,render=False); bot=Body(inner,"http://b"); s=cls(bot,STOP); s.way=d
    g=[1e9]
    c=Chain(inner,s,seed,lambda b:g.__setitem__(0,min(g[0],fs.truth(w,d)[1]))); c.slow=slow
    bot._http=httpx.Client(base_url="http://b",transport=httpx.MockTransport(c.handler)); ref=None; t0=c.clock.now; res={}
    with rv._virtual_time(c.clock):
        try: res=s.check_and_execute(act,speed=sp,duration=DUR)
        except rs.SafetyViolation as e: ref=str(e)
        t=c.clock.now-t0; c.run_until(c.clock.now+1.5)
    return dict(room=fs.truth(w,d)[0],gap=min(g[0],99),travel=math.hypot(w.x-x,w.y-y)*fs.CELL_CM,ref=bool(ref),t=t)
def direct(h,x,y,th,act,sp):
    w=build_world(h); w.x,w.y,w.theta=x,y,th; d=1 if act=="FORWARD" else -1
    ref=False
    try: rs.SafetyController(MockRobot(w,render=False),STOP).check_and_execute(act,speed=sp,duration=DUR)
    except rs.SafetyViolation: ref=True
    return dict(room=fs.truth(w,d)[0],travel=math.hypot(w.x-x,w.y-y)*fs.CELL_CM,ref=ref)
if __name__=="__main__":
    seed,n,mode,slow,out=int(sys.argv[1]),int(sys.argv[2]),sys.argv[3],float(sys.argv[4]),sys.argv[5]
    import os; H=os.environ.get("HS",",".join(H)).split(","); V={int(k):.006*int(k) for k in os.environ.get("SP","17,50,100").split(",")}; rng=random.Random(f"8l-{seed}-{mode}-{H}"); rows=[]
    for h in H:
        for x,y in fs.starts(h,n,f"8l-{seed}-{mode}"):
            th0=rng.uniform(0,2*math.pi)
            for a,d in (("FORWARD",1),("REVERSE",-1)):
                for sp,v in V.items():
                    k=rng.randrange(1<<30); th=th0; u=rng.random(); X,Y=x,y; w=build_world(h); w.x,w.y,w.theta=x,y,th; T=fs.truth(w,d)[0]
                    if mode=="near":      # slid toward the wall: line .. line+32 cm of room at the start
                        line=max(STOP,3+100*(.25*v+v*v)); want=line+.5+u*(32 if v<.5 else 18)
                        if T<want or T>=74.9: continue
                        on=(T-want)/fs.CELL_CM*d; X+=on*math.cos(th); Y+=on*math.sin(th); T=want
                    rows.append(dict(h=h,a=a,sp=sp,T0=T,dev=go(rs.SafetyController,h,X,Y,th,a,sp,k,slow),fix=go(Fix,h,X,Y,th,a,sp,k,slow),direct=direct(h,X,Y,th,a,sp)))
    json.dump(rows,open(out,"w"))
