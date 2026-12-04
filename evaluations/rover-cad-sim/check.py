# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""Settle, drive and pivot checks of build_rover.py's model (prints, no bars)."""
import math, mujoco, numpy as np, build_rover as B
m=B.build().compile(); d=mujoco.MjData(m)
def yaw(): q=d.qpos[3:7]; return math.degrees(math.atan2(2*(q[0]*q[3]+q[1]*q[2]),1-2*(q[2]**2+q[3]**2)))
def drive(v,w=0.0):
    tr=0.17452; vl=v-w*tr/2; vr=v+w*tr/2
    for n,val in (("m_left_up",vl),("m_left_down",vl),("m_right_up",vr),("m_right_down",vr)):
        d.ctrl[m.actuator(n).id]=val/0.04
mujoco.mj_forward(m,d)
for _ in range(1000): mujoco.mj_step(m,d)
print("settled: base z %.4f (CAD 0.0800 for base_link; footprint z %.4f)"%(d.xpos[m.body('base_link').id][2], d.qpos[2]))
x0=d.qpos[0]; drive(0.2)
for _ in range(2000): mujoco.mj_step(m,d)
print("2 s at 0.2 m/s: moved %.3f m, speed %.3f"%(d.qpos[0]-x0, d.qvel[0]))
drive(0, 0.1/0.0872); y0=yaw()
for _ in range(2000): mujoco.mj_step(m,d)
print("2 s pivot asked %.0f deg (kinematic), turned %.1f"%(math.degrees(2*0.1/0.0872), yaw()-y0))
