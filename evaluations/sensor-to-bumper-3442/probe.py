# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.442.A evidence 5: path_clearance() and forward_clearance() over 480 poses at six offsets,
on the simulator and on Rover-shaped stand-ins (5 cm stop).

Run from the repo root: python evaluations/sensor-to-bumper-3442/probe.py
"""
import sys, logging, math, collections
sys.path.insert(0,'.'); logging.disable(logging.CRITICAL)
from robot.safety import SafetyController
from robot.interface import unusable_grid
from sim.maps import build_world
from sim.mock_robot import MockRobot
from tests import footprint_sweep as fs
OFF=(-10.0,-3.0,0.0,3.15,8.65,12.0)
class Car:
    "What HardwareRobot answers on the car: no level row, scalar 0.0, a scan, the floor and drop blocks."
    def __init__(s,r,scan=True): s.r,s.scan=r,scan
    def get_depth_grid(s):
        g=s.r.get_depth_grid(); return {**unusable_grid(),**{k:g[k] for k in('floor','drop') if k in g}}
    def get_distance(s): return 0.0
    def get_scan(s,max_range_m=None):
        if s.scan: return s.r.get_scan(max_range_m=max_range_m)
        from robot.interface import unusable_scan; return unusable_scan()
    def __getattr__(s,n): return getattr(s.r,n)
def table(wrap,label):
    ans=collections.defaultdict(list); src=collections.Counter()
    for h in ('starter_house','scaled_house','home_first_floor'):
        for x,y in fs.starts(h,20,0):
            for d in range(0,360,45):
                w=build_world(h); w.x,w.y,w.theta=x,y,math.radians(d)
                r=wrap(MockRobot(w,render=False))
                for o in OFF:
                    s=SafetyController(r,5.0,sensor_to_bumper_cm=o)
                    p=s.path_clearance(); f=s.forward_clearance()
                    ans[o].append((p,f,f[0] is None or f[0]>=5.0))
                    if o==0: src[p[1]]+=1
    b=ans[0.0]; print(label,len(b),dict(src))
    for o in OFF:
        a=ans[o]
        print(f"  off {o:6}: path differs {sum(i[0]!=j[0] for i,j in zip(a,b))}, forward differs {sum(i[1]!=j[1] for i,j in zip(a,b))}, newly allowed {sum(i[2] and not j[2] for i,j in zip(a,b))}, newly refused {sum(j[2] and not i[2] for i,j in zip(a,b))}")
table(lambda r:r,'MockRobot'); table(lambda r:Car(r),'car-shaped'); table(lambda r:Car(r,False),'car, no scan')
class NoWheels(Car):
    def __getattr__(s,n):
        if n=='get_wheel_state': raise AttributeError(n)
        return getattr(s.r,n)
table(lambda r:NoWheels(r,False),'no wheels, no scan')
