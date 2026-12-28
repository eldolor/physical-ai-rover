# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""PROBE. 3.418's nook trips and dock_sweep finds, nav2's posts landing on a period with chance P_POST, else the
wheel loop's re-vet. args: what seed0 n out p_post"""
import cand,sys,json,random,time
from robot.safety import SafetyController as SC
from concurrent.futures import ProcessPoolExecutor
what,s0,n,out,P=sys.argv[1],int(sys.argv[2]),int(sys.argv[3]),sys.argv[4],float(sys.argv[5])
real=SC.vet_wheel_velocity; st={"rng":random.Random(0),"revets":0,"slowed":0,"wrap":True}
def vet(self,l,r,revet=False):
    self.min_distance_cm=5.0
    if st["rng"].random()<P: return real(self,l,r)
    w=self.robot.get_wheel_state(); a,b=w["left"]["velocity_rad_s"],w["right"]["velocity_rad_s"]
    if not a and not b: self.forget_cap_bar(); return 0.0,0.0,None
    w0=(a+b)/2*w["wheel_radius_m"]; m=self._cap_bar_v; st["revets"]+=bool(m and w0 and m*w0>0 and self.required_clearance_cm(m)>self.required_clearance_cm(w0)); return real(self,a,b,revet=True)
SC.vet_wheel_velocity=vet
def one(j):
    st["rng"]=random.Random(repr(j)+__import__("os").environ.get("SALT","")); st["revets"]=0; t=time.time()
    if what=="nook":
        from tests import wedged_bar_sweep as wb
        r=wb.nook_trip(j)
    else:
        from tests import dock_sweep as ds
        ds.LIMIT_S=200.; r=ds.run_one(j)
    r["revets"]=st["revets"]; r["wall"]=time.time()-t; return r
if __name__=="__main__":
    if what=="nook":
        from tests.tight_home_sweep import nooks
        N=nooks(s0+n)[s0:]
        jobs=[]
        for i,k in enumerate(N):
            pass
            for d in range(3): jobs.append(("fix",s0+i,d,"short",k))
    else:
        from tests import dock_sweep as ds
        jobs=[("probe",h,s,"find") for h in ("scaled_house","home_first_floor","complex_house") for s in ds.spread_starts(h,n,s0)][int(sys.argv[6])::3]
    with ProcessPoolExecutor(1) as p: rs=list(p.map(one,jobs))
    [print(r["house"],r["outcome"],r["return"],round(r["wall"],1)) for r in rs if what=="find"]
    json.dump(rs,open(out,"w"),default=str); print(what,len(rs),"wall/run",sum(r["wall"] for r in rs)/len(rs),"revets",sum(r["revets"] for r in rs))
