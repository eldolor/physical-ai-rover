# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""Animate the CAD Rover in MuJoCo: cross a 6 mm rug, stop 18 cm short of a
balance board, look to each side with the pan-tilt camera, reverse along its track,
turn 90 degrees closed loop, drive on. The D500's 450 rays are drawn at 12 cm;
an inset shows the pan-tilt camera's own view. Ground truth drives the script:
this shows the model and its dimensions, not the brain."""
import math
import subprocess
from pathlib import Path

import mujoco
import numpy as np
from PIL import Image, ImageDraw, ImageFont

import os
import build_rover as B

STALL = os.environ.get("STALL") == "1"
if STALL:                          # the rug's far edge right behind the stop: reversing climbs onto it
    B.RUG_X = (0.70, 1.50)

HERE = Path(__file__).resolve().parent
OUT = HERE / "out"
OUT.mkdir(exist_ok=True)
W, H, FPS = 1280, 720, 30
FONT = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 22)
SMALL = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 16)

m = B.build().compile()
d = mujoco.MjData(m)
base = m.body("base_link").id
lidar = m.site("lidar").id
TR = 0.17452                       # the wheels' track (2 x 87.26 mm)


def yaw():
    q = d.qpos[3:7]
    return math.atan2(2 * (q[0] * q[3] + q[1] * q[2]), 1 - 2 * (q[2] ** 2 + q[3] ** 2))


def drive(v, w=0.0):
    vl, vr = v - w * TR / 2, v + w * TR / 2
    for n, val in (("m_left_up", vl), ("m_left_down", vl), ("m_right_up", vr), ("m_right_down", vr)):
        d.ctrl[m.actuator(n).id] = val / 0.04


def look(pan_deg, tilt_deg=0.0):
    d.ctrl[m.actuator("servo_pan").id] = math.radians(pan_deg)
    d.ctrl[m.actuator("servo_tilt").id] = math.radians(tilt_deg)


# the script: (label, until-condition, action)
NOSE = 0.1226
board_near = 2.35 - 0.30
stop_x = board_near - 0.18 - NOSE
state = {"phase": 0, "t0": 0.0, "x0": 0.0, "yaw0": 0.0}


def phase_logic(t):
    p = state["phase"]
    x = d.qpos[0]
    if p == 0:                                  # settle
        drive(0); look(0)
        if t > 1.0:
            nxt()
    elif p == 1:                                # forward over the rug
        drive(0.2); look(0)
        if x >= stop_x:
            nxt()
    elif p == 2:                                # stopped short
        drive(0); look(0)
        if t - state["t0"] > 1.2:
            nxt()
    elif p == 3:                                # look to each side: pan +90 is right (axis 0 0 -1), then left
        drive(0)
        s = t - state["t0"]
        look(90 if s < 1.4 else -90)
        if s > 2.8:
            nxt()
    elif p == 4:                                # reverse along the track, camera sweeping
        s = t - state["t0"]
        look(90 * math.sin(s * 1.6))
        drive(-0.1)
        if state["x0"] - x >= 0.30:
            nxt()
    elif p == 5:                                # turn left 90 degrees, closed loop on heading
        look(0)
        err = (state["yaw0"] + math.pi / 2) - yaw()
        err = (err + math.pi) % (2 * math.pi) - math.pi
        drive(0, max(-1.6, min(1.6, 4.0 * err)))
        if abs(err) < math.radians(2) and abs(d.qvel[5]) < 0.05:
            nxt()
    elif p == 6:                                # drive on
        drive(0.2); look(0)
        if t - state["t0"] > 2.5:
            nxt()
    else:
        drive(0)


LABELS = ["Settling on its six wheels", "Forward at 0.2 m/s over a 6 mm rug",
          "Stopped 18 cm short of the balance board", "Pan-tilt camera looks to each side: right, then left",
          "Reversing 0.30 m along its own track, camera sweeping", "Turning 90 degrees in place (closed loop on heading)",
          "Driving on", "Done"]


def nxt():
    state["phase"] += 1
    state["t0"] = d.time
    state["x0"] = d.qpos[0]
    state["yaw0"] = yaw()


# rendering
r = mujoco.Renderer(m, H, W)
ri = mujoco.Renderer(m, 216, 384)
opt = mujoco.MjvOption()
opt.geomgroup[:] = [1, 1, 1, 0, 0, 0]          # collision shapes (group 3) hidden
cam = mujoco.MjvCamera()
cam.type = mujoco.mjtCamera.mjCAMERA_TRACKING
cam.trackbodyid = base
cam.distance, cam.elevation, cam.azimuth = 1.15, -26, 35
geomgroup = np.array([1, 0, 0, 0, 0, 0], np.uint8)   # rays see the room (group 0), not the Rover
N = 450


def scan():
    p = d.site_xpos[lidar].copy()
    p[2] = 0.120
    yw = yaw()
    ang = yw + np.linspace(0, 2 * np.pi, N, endpoint=False)
    vec = np.stack([np.cos(ang), np.sin(ang), np.zeros(N)], 1).ravel()
    dist = np.zeros(N); gid = np.zeros(N, np.int32)
    mujoco.mj_multiRay(m, d, p, vec, geomgroup, 1, -1, gid, dist, None, N, 8.0)
    return p, ang, dist


def add_rays(scene, p, ang, dist):
    for i in range(0, N, 5):
        if scene.ngeom >= scene.maxgeom:
            break
        L = dist[i] if dist[i] > 0 else 3.0
        q = p + L * np.array([math.cos(ang[i]), math.sin(ang[i]), 0])
        g = scene.geoms[scene.ngeom]
        hit = dist[i] > 0
        mujoco.mjv_initGeom(g, mujoco.mjtGeom.mjGEOM_LINE, np.zeros(3), np.zeros(3), np.zeros(9),
                            np.array([1, 0.2, 0.15, 0.30] if hit else [1, 0.6, 0.5, 0.10], np.float32))
        mujoco.mjv_connector(g, mujoco.mjtGeom.mjGEOM_LINE, 1.0, p, q)
        scene.ngeom += 1


def overlay(img, inset, t):
    im = Image.fromarray(img)
    im.paste(Image.fromarray(inset), (W - 384 - 16, 16))
    dr = ImageDraw.Draw(im)
    dr.rectangle([W - 384 - 16, 16, W - 16, 16 + 216], outline=(255, 255, 255), width=2)
    dr.text((W - 384 - 10, 16 + 220), "pan-tilt camera view", font=SMALL, fill=(255, 255, 255))
    dr.rectangle([0, 0, 760, 92], fill=(16, 32, 29))
    lab = LABELS[min(state["phase"], len(LABELS) - 1)]
    if STALL and state["phase"] == 4 and d.time - state["t0"] > 3.0:
        lab = "Stuck: middle wheels on the rug edge, driven wheels unloaded"
    dr.text((18, 12), lab, font=FONT, fill=(255, 255, 255))
    pan = math.degrees(d.qpos[m.jnt_qposadr[m.joint("pt_base_link_to_pt_link1").id]])
    dr.text((18, 50), f"t {t:4.1f} s   x {d.qpos[0]:.2f} m   speed {math.hypot(*d.qvel[:2]):.2f} m/s   "
            f"camera pan {pan:+.0f} deg", font=SMALL, fill=(200, 215, 210))
    dr.rectangle([0, H - 40, W, H], fill=(16, 32, 29))
    dr.text((18, H - 32), "Waveshare UGV Rover, CAD meshes (ugv_ws): 245 x 230 x 121 mm shell, "
            "six 80 mm wheels, belly 23 mm up, lidar 12 cm (red rays), 4.02 kg. MuJoCo 4.1.",
            font=SMALL, fill=(200, 215, 210))
    return np.asarray(im)


def main():
    mp4 = OUT / ("mujoco_rover_stall.mp4" if STALL else "mujoco_rover.mp4")
    ff = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                           "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-pix_fmt",
                           "yuv420p", "-movflags", "+faststart", "-crf", "22", str(mp4)], stdin=subprocess.PIPE)
    try:
        frame = run(ff)
    finally:
        if ff.stdin and not ff.stdin.closed:
            ff.stdin.close()
        ff.wait()
        r.close(); ri.close()
    print("frames", frame, "sim s", round(d.time, 2), "->", mp4)
    print("final x %.3f y %.3f yaw %.1f" % (d.qpos[0], d.qpos[1], math.degrees(yaw())))
    if not STALL and state["phase"] < 7:
        print(f"WARNING: the script ended in phase {state['phase']} of 7 (time limit), not done")


def run(ff):
    mujoco.mj_forward(m, d)
    steps_per_frame = int(round(1.0 / FPS / m.opt.timestep))
    frame = 0
    stills = {}
    while state["phase"] < 7 and d.time < (24 if STALL else 60):
        for _ in range(steps_per_frame):
            phase_logic(d.time)
            mujoco.mj_step(m, d)
        cam.azimuth = 35 + 30 * math.sin(d.time * 0.15)
        r.update_scene(d, cam, opt)
        p, ang, dist = scan()
        add_rays(r.scene, p, ang, dist)
        img = r.render()
        ri.update_scene(d, "pt_cam", opt)
        inset = ri.render()
        out = overlay(img, inset, d.time)
        ff.stdin.write(out.tobytes())
        if state["phase"] not in stills:
            stills[state["phase"]] = frame
            Image.fromarray(out).save(OUT / f"{'stall_' if STALL else ''}still_phase{state['phase']}.jpg", quality=88)
        frame += 1
    return frame


if __name__ == "__main__":
    main()
