# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.329.A1: K1-K6 and K8, written once and run against every engine.

    <engine-python> protocol.py <engine> <test> [--quick] [--out FILE]

<engine> names adapter_<engine>.py beside this file; <test> is one of
k1 k2 k3 k3one k4a k4b k4c k4d k5 k6 k8 calib. Each prints one JSON object
(and writes it to --out). The adapter API is ADAPTER.md's; the procedures
and bars are the plan's A1 with amendment 4 (written before measuring).
Nothing here knows which engine it drives.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import math
import os
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import common as C  # noqa: E402

P = C.params()
CRUISE = 0.3          # m/s, K1/K2/K3's drive speed
SETTLE_S = 1.0        # s at rest before any drive: the Rover drops onto its wheels


def load(engine: str):
    return importlib.import_module(f"adapter_{engine}").Sim


def settle(sim, seconds: float = SETTLE_S) -> None:
    sim.set_wheels(0.0, 0.0)
    run_for(sim, seconds)


def run_for(sim, seconds: float, watch=None) -> None:
    n = max(1, int(round(seconds / sim.dt)))
    for _ in range(n):
        sim.step(1)
        if watch is not None:
            watch(sim)


def drive(sim, v: float, w: float = 0.0) -> None:
    sim.set_wheels(*C.wheel_speeds(P, v, w))


def finite(st: dict) -> bool:
    return all(math.isfinite(v) for v in st.values() if isinstance(v, (int, float)))


def blown(st: dict) -> bool:
    """No blow-up (amendment 4): finite, under 5 m/s, z within -5 cm..1 m."""
    return (not finite(st) or math.hypot(st["vx"], st["vy"]) > 5.0
            or not (-0.05 < st["z"] < 1.0))


# -- K1 speed ---------------------------------------------------------------

def k1(Sim, quick=False):
    """Real-time factor, 10 s of sim at 0.3 m/s in each scene, rendering off.
    Build and the 1 s settle are outside the timer. Bar: >= 5 in every scene."""
    out = {}
    secs = 2.0 if quick else 10.0
    for scene in ("flat", "lip", "patch", "board"):
        sim = Sim(P, scene, friction=P["floor"]["friction"])
        settle(sim)
        drive(sim, CRUISE)
        t0 = time.perf_counter()
        run_for(sim, secs)
        wall = time.perf_counter() - t0
        out[scene] = {"rtf": secs / wall, "sim_s": secs, "wall_s": wall,
                      "blowup": blown(sim.chassis())}
    rtfs = [v["rtf"] for v in out.values()]
    sane = not any(v["blowup"] for v in out.values())
    return {"test": "k1", "scenes": out, "dt": Sim(P, "flat", friction=0.7).dt,
            "threads": os.environ.get("OMP_NUM_THREADS"), "min_rtf": min(rtfs),
            "pass": min(rtfs) >= 5.0 and sane}


# -- K2 stable --------------------------------------------------------------

def k2(Sim, quick=False):
    """(i) parked 60 s on the flat floor: horizontal drift <= 1 mm, measured
    from the end of the settle. (ii) 2 m at 0.3 m/s over each scene, 10 seeds:
    no blow-up, rigid interpenetration <= 2 mm (the patch's own compliant
    sinkage excluded: the adapter reports rigid contacts only)."""
    park_s = 5.0 if quick else 60.0
    sim = Sim(P, "flat", friction=P["floor"]["friction"])
    settle(sim)
    s0 = sim.chassis()
    run_for(sim, park_s)
    s1 = sim.chassis()
    drift = math.hypot(s1["x"] - s0["x"], s1["y"] - s0["y"])
    runs, ok = [], True
    seeds = range(2) if quick else range(10)
    for scene in ("flat", "lip", "patch", "board"):
        for seed in seeds:
            sim = Sim(P, scene, friction=P["floor"]["friction"], pose=C.seed_pose(seed))
            pen, bad = [0.0], [False]

            def watch(s):
                pen[0] = max(pen[0], s.max_penetration())
                if blown(s.chassis()):
                    bad[0] = True
            settle(sim)
            drive(sim, CRUISE)
            run_for(sim, 2.0 / CRUISE, watch)
            good = (not bad[0]) and pen[0] <= 0.002
            ok &= good
            runs.append({"scene": scene, "seed": seed, "blowup": bad[0],
                         "max_pen_mm": pen[0] * 1000, "x_end": sim.chassis()["x"],
                         "pass": good})
    return {"test": "k2", "park_s": park_s, "drift_mm": drift * 1000,
            "park_pass": drift <= 0.001, "runs": runs,
            "pass": ok and drift <= 0.001}


# -- K3 deterministic -------------------------------------------------------

def k3one(Sim, quick=False):
    """One run: the lip scene, seed 0, 2 m at 0.3 m/s then a 2 s pivot; the
    sha256 of the full state every 0.1 s."""
    sim = Sim(P, "lip", friction=P["floor"]["friction"], pose=C.seed_pose(0))
    h = hashlib.sha256()
    every = max(1, int(round(0.1 / sim.dt)))
    k = [0]

    def watch(s):
        k[0] += 1
        if k[0] % every == 0:
            h.update(s.state_bytes())
    settle(sim)
    drive(sim, CRUISE)
    run_for(sim, 2.0 / CRUISE, watch)
    drive(sim, 0.0, 1.0)
    run_for(sim, 2.0, watch)
    return {"test": "k3one", "digest": h.hexdigest()}


def k3(Sim, quick=False, engine=None):
    """10 runs, each in a fresh process; every digest identical. Bar 10 of 10."""
    n = 3 if quick else 10
    digests = []
    for _ in range(n):
        r = subprocess.run([sys.executable, str(HERE / "protocol.py"), engine, "k3one"],
                           capture_output=True, text=True, check=True)
        digests.append(json.loads(r.stdout.strip().splitlines()[-1])["digest"])
    same = sum(d == digests[0] for d in digests)
    return {"test": "k3", "runs": n, "identical": same, "digests": digests,
            "pass": same == n}


# -- K4 the physics responds the right way ------------------------------------

TOL_MM = 0.5          # amendment 4: a "tie" in a monotone check
TOL_DEG = 0.5


def stopped_travel(sim, timeout=5.0):
    """Travel from now until the chassis' speed falls under 1 mm/s."""
    s0 = sim.chassis()
    n = int(round(timeout / sim.dt))
    for _ in range(n):
        sim.step(1)
        s = sim.chassis()
        if math.hypot(s["vx"], s["vy"]) < 0.001:
            break
    return math.hypot(s["x"] - s0["x"], s["y"] - s0["y"])


def k4a(Sim, quick=False):
    """Braking: drive at v for 2 s on the flat floor, then command zero; the
    distance to a stop. Grows with v (each friction) and shrinks with
    friction (each v), within 0.5 mm; d(0.5, 0.3) > d(0.5, 1.0) + 1 mm."""
    fr = P["sweep"]["friction"]
    sp = P["sweep"]["speed"]
    if quick:
        fr, sp = [fr[0], fr[-1]], [sp[0], sp[-1]]
    d = {}
    for mu in fr:
        for v in sp:
            sim = Sim(P, "flat", friction=mu)
            settle(sim)
            drive(sim, v)
            run_for(sim, 2.0)
            drive(sim, 0.0)
            d[(mu, v)] = stopped_travel(sim) * 1000
    grows = all(d[(mu, b)] + TOL_MM >= d[(mu, a)] for mu in fr for a, b in zip(sp, sp[1:]))
    shrinks = all(d[(b, v)] <= d[(a, v)] + TOL_MM for v in sp for a, b in zip(fr, fr[1:]))
    strict = d[(fr[0], sp[-1])] > d[(fr[-1], sp[-1])] + 1.0
    return {"test": "k4a", "brake_mm": {f"{mu}|{v}": x for (mu, v), x in d.items()},
            "grows_with_speed": grows, "shrinks_with_friction": shrinks,
            "strict_end": strict, "pass": grows and shrinks and strict}


def k4b(Sim, quick=False):
    """The lip: from rest, 0.6 m before the edge, drive at v for 10 s;
    crossed when the chassis centre is 0.2 m past the edge. Passes when for
    some friction there are held and crossing speeds, every held one below
    every crossing one."""
    fr = P["sweep"]["friction"]
    sp = P["sweep"]["speed"]
    if quick:
        fr, sp = [fr[0], fr[-1]], [sp[0], sp[-1]]
    edge = P["lip"]["x0"]
    res, thresholds, blowups = {}, {}, []
    for mu in fr:
        crossed = {}
        for v in sp:
            sim = Sim(P, "lip", friction=mu)
            settle(sim)
            drive(sim, v)
            bad = [False]

            def watch(s):
                if blown(s.chassis()):
                    bad[0] = True
            run_for(sim, 10.0, watch)
            if bad[0]:
                blowups.append(f"{mu}|{v}")
            crossed[v] = (not bad[0]) and sim.chassis()["x"] > edge + 0.2
            res[f"{mu}|{v}"] = {"crossed": crossed[v], "x_end": sim.chassis()["x"]}
        held = [v for v in sp if not crossed[v]]
        over = [v for v in sp if crossed[v]]
        if held and over and max(held) < min(over):
            thresholds[str(mu)] = {"held_below": max(held), "crosses_at": min(over)}
    return {"test": "k4b", "runs": res, "thresholds": thresholds, "blowups": blowups,
            "pass": bool(thresholds) and not blowups}


def k4c(Sim, quick=False):
    """A commanded pivot of 90 degrees by kinematics (wheel rims at
    +/-0.1 m/s for the time that gives 90 degrees), then 1 s at rest. Every
    friction turns less than 90; the deficit grows with friction within
    0.5 degrees, and deficit(1.0) > deficit(0.3) + 0.5 degrees."""
    fr = P["sweep"]["friction"]
    if quick:
        fr = [fr[0], fr[-1]]
    half = P["wheel"]["track"] / 2.0
    rate = 0.1 / half
    t = (math.pi / 2) / rate
    turned = {}
    for mu in fr:
        sim = Sim(P, "flat", friction=mu)
        settle(sim)
        y0 = sim.chassis()["yaw"]
        drive(sim, 0.0, rate)
        yaw_acc, last = [0.0], [y0]

        def watch(s):
            y = s.chassis()["yaw"]
            dy = (y - last[0] + math.pi) % (2 * math.pi) - math.pi
            yaw_acc[0] += dy
            last[0] = y
        run_for(sim, t, watch)
        drive(sim, 0.0)
        run_for(sim, 1.0, watch)
        turned[mu] = math.degrees(yaw_acc[0])
    deficit = {mu: 90.0 - turned[mu] for mu in fr}
    less = all(turned[mu] < 90.0 for mu in fr)
    grows = all(deficit[b] + TOL_DEG >= deficit[a] for a, b in zip(fr, fr[1:]))
    strict = deficit[fr[-1]] > deficit[fr[0]] + 0.5
    return {"test": "k4c", "turned_deg": {str(k): v for k, v in turned.items()},
            "less_than_kinematic": less, "deficit_grows": grows, "strict_end": strict,
            "pass": less and grows and strict}


def k4d(Sim, quick=False):
    """The patch: 0.2 m/s across it at each compliance (the Rover's rest
    sinkage), starting ON the patch (amendment 5: from the floor, the 20 mm
    edge is a step the Rover may not climb, and K4b already judges steps);
    slip = 1 - body travel / wheel-rim travel while the chassis centre goes
    from 1.2 to 2.0 m. Grows with compliance within 0.005, and
    slip(15 mm) > slip(2 mm) + 0.01."""
    sinks = P["sweep"]["sink_mm"]
    if quick:
        sinks = [sinks[0], sinks[-1]]
    r = P["wheel"]["radius"]
    slip, sinkage = {}, {}
    for sk in sinks:
        sim = Sim(P, "patch", friction=P["floor"]["friction"], sink_mm=sk,
                  pose=(P["patch"]["x0"] + 0.4, 0.0, 0.0))
        settle(sim)
        drive(sim, 0.2)
        a0 = b0 = None
        t_end = 30.0
        n = int(round(t_end / sim.dt))
        for _ in range(n):
            sim.step(1)
            s = sim.chassis()
            if a0 is None and s["x"] >= 1.2:
                a0, b0 = sim.wheel_angle_sum(), s["x"]
            if a0 is not None and s["x"] >= 2.0:
                a1 = sim.wheel_angle_sum()
                rim = r * ((a1[0] - a0[0]) + (a1[1] - a0[1])) / 2.0
                slip[sk] = 1.0 - (s["x"] - b0) / rim if rim > 0 else float("nan")
                break
        else:
            slip[sk] = float("nan")
        sinkage[sk] = getattr(sim, "calibrated_sink_mm", None)
    vals = [slip[s] for s in sinks]
    ok_all = all(math.isfinite(v) for v in vals)
    grows = ok_all and all(b + 0.005 >= a for a, b in zip(vals, vals[1:]))
    strict = ok_all and vals[-1] > vals[0] + 0.01
    return {"test": "k4d", "slip": {str(k): v for k, v in slip.items()},
            "measured_sink_mm": {str(k): v for k, v in sinkage.items()},
            "grows": grows, "strict_end": strict, "pass": grows and strict}


# -- K5 the board rocks ------------------------------------------------------

def k5(Sim, quick=False):
    """The board scene, 10 seeds: 0.2 m/s for 8 s into the board's near edge.
    Each seed passes when the board tilts >= 2 deg or moves >= 10 mm (never
    a wall), and its highest deck corner rises >= 5 mm over its rest height."""
    runs, ok = [], True
    seeds = range(2) if quick else range(10)
    for seed in seeds:
        sim = Sim(P, "board", friction=P["floor"]["friction"], pose=C.seed_pose(seed))
        settle(sim)
        b0 = sim.board()
        peak = {"tilt": 0.0, "move": 0.0, "rise": 0.0, "blowup": False}

        def watch(s):
            b = s.board()
            if blown(s.chassis()) or not finite(b) or not (-0.05 < b["z"] < 1.0):
                peak["blowup"] = True
            tilt = math.degrees(max(abs(b["roll"] - b0["roll"]), abs(b["pitch"] - b0["pitch"])))
            peak["tilt"] = max(peak["tilt"], tilt)
            peak["move"] = max(peak["move"], math.hypot(b["x"] - b0["x"], b["y"] - b0["y"]))
            peak["rise"] = max(peak["rise"], b["deck_top_max_z"] - b0["deck_top_max_z"])
        drive(sim, 0.2)
        run_for(sim, 8.0, watch)
        moved = peak["tilt"] >= 2.0 or peak["move"] >= 0.010
        rose = peak["rise"] >= 0.005
        sane = not peak["blowup"]
        ok &= moved and rose and sane
        runs.append({"seed": seed, "tilt_deg": peak["tilt"], "move_mm": peak["move"] * 1000,
                     "rise_mm": peak["rise"] * 1000, "rover_x_end": sim.chassis()["x"],
                     "blowup": peak["blowup"], "pass": moved and rose and sane})
    return {"test": "k5", "runs": runs, "pass": ok}


# -- K6 ray casting ----------------------------------------------------------

def k6(Sim, quick=False):
    """450 rays at 12 cm in scaled_house's walls: the median time a scan over
    100 seeded poses (5 warm-ups first). Bar: <= 2 ms. Checked against the
    reference: rays within 1 cm (recorded; a wrong scan is reported)."""
    S = P["scan"]
    sim = Sim(P, "walls", friction=P["floor"]["friction"])
    W = C.walls()
    poses = C.scan_poses(20 if quick else 100)
    for x, y, t in poses[:5]:
        sim.scan(x, y, t, S["z"], S["rays"], S["max_range"])
    times, agree = [], []
    for x, y, t in poses:
        t0 = time.perf_counter()
        r = np.asarray(sim.scan(x, y, t, S["z"], S["rays"], S["max_range"]), dtype=float)
        times.append(time.perf_counter() - t0)
        ref = C.scan_reference(x, y, t, W["boxes"], S["rays"], S["max_range"])
        both = np.isfinite(ref) & np.isfinite(r)
        same_inf = np.isinf(ref) & np.isinf(r)
        agree.append(float(((both & (np.abs(r - ref) <= 0.01)) | same_inf).mean()))
    med = float(np.median(times)) * 1000
    return {"test": "k6", "median_ms": med, "p90_ms": float(np.percentile(times, 90)) * 1000,
            "agree_min": min(agree), "agree_mean": float(np.mean(agree)),
            "pass": med <= 2.0}


# -- the patch's calibration and K8 ---------------------------------------------

def calib(Sim, quick=False):
    """The Rover at rest on the patch: its sinkage against the asked one."""
    out = {}
    for sk in P["sweep"]["sink_mm"]:
        sim = Sim(P, "patch", friction=P["floor"]["friction"], sink_mm=sk,
                  pose=(P["patch"]["x0"] + 1.0, 0.0, 0.0))
        settle(sim, 2.0)
        out[str(sk)] = {"asked_mm": sk,
                        "measured_mm": getattr(sim, "calibrated_sink_mm", None),
                        "chassis_z": sim.chassis()["z"]}
    return {"test": "calib", "patch": out}


def k8(Sim, quick=False, engine=None, scene="board", speed=None, friction=None,
       outdir=None):
    """Render one scene to an MP4 (H.264, yuv420p, faststart; plays on a
    phone): the board pushed at 0.2 m/s (K5's seed 0), or the lip square at
    the speed nearest its hold threshold. The same camera in every engine."""
    cam_cfg = P["camera"]
    fps = cam_cfg["fps"]
    mu = friction if friction is not None else P["floor"]["friction"]
    if scene == "board":
        target = (P["board"]["near_edge_x"] + P["board"]["deck_length"] / 2.0, 0.0, 0.03)
        v, secs = 0.2, 8.0
    else:
        target = (P["lip"]["x0"], 0.0, 0.02)
        v, secs = (speed or 0.2), 8.0
    if quick:
        secs = 1.0
    sim = Sim(P, scene, friction=mu, render=True)
    cam = C.camera(P, target)
    outdir = Path(outdir or HERE / "out" / engine)
    outdir.mkdir(parents=True, exist_ok=True)
    r2 = os.environ.get("BAKEOFF_ROUND", "1")
    mp4 = outdir / (f"{scene}.mp4" if r2 == "1" else f"{scene}-r{r2}.mp4")
    W, H = cam["width"], cam["height"]
    ff = subprocess.Popen(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
         "-s", f"{W}x{H}", "-r", str(fps), "-i", "-", "-c:v", "libx264",
         "-pix_fmt", "yuv420p", "-preset", "medium", "-crf", "23",
         "-movflags", "+faststart", str(mp4)], stdin=subprocess.PIPE)
    per_frame = max(1, int(round((1.0 / fps) / sim.dt)))
    t0 = time.perf_counter()
    frames = 0

    def emit():
        nonlocal frames
        img = np.ascontiguousarray(sim.render(cam), dtype=np.uint8)
        assert img.shape == (H, W, 3), img.shape
        ff.stdin.write(img.tobytes())
        frames += 1
    try:
        settle(sim)
        emit()
        drive(sim, v)
        for _ in range(int(round(secs * fps))):
            sim.step(per_frame)
            emit()
    finally:
        ff.stdin.close()
        ff.wait()
    if ff.returncode != 0:
        raise RuntimeError(f"ffmpeg exited {ff.returncode}: {mp4} is not a usable video")
    extra = {}
    if hasattr(sim, "save_extra"):
        extra = sim.save_extra(outdir, scene) or {}
    return {"test": "k8", "scene": scene, "file": str(mp4), "frames": frames,
            "speed": v, "friction": mu, "render_s": time.perf_counter() - t0,
            "bytes": mp4.stat().st_size, **extra}


TESTS = {"k1": k1, "k2": k2, "k3": k3, "k3one": k3one, "k4a": k4a, "k4b": k4b,
         "k4c": k4c, "k4d": k4d, "k5": k5, "k6": k6, "k8": k8, "calib": calib}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("engine")
    ap.add_argument("test", choices=sorted(TESTS))
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--out")
    ap.add_argument("--scene", default="board")
    ap.add_argument("--speed", type=float)
    ap.add_argument("--friction", type=float)
    ap.add_argument("--outdir")
    a = ap.parse_args(argv)
    Sim = load(a.engine)
    fn = TESTS[a.test]
    kw = {"quick": a.quick}
    if a.test == "k3":
        kw["engine"] = a.engine
    if a.test == "k8":
        kw.update(engine=a.engine, scene=a.scene, speed=a.speed, friction=a.friction,
                  outdir=a.outdir)
    t0 = time.perf_counter()
    res = fn(Sim, **kw)
    res.update(engine=a.engine, quick=a.quick, wall_s=time.perf_counter() - t0)
    text = json.dumps(res, default=float)
    if a.out:
        Path(a.out).write_text(text + "\n")
    print(text)


if __name__ == "__main__":
    main()
