# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.222's board bench for the OAK-D depth driver (`robot/oakd_depth.py`):
the instruments for C's criteria, run on the Jetson under the board lock.
None moves the Rover except `approach` (K1), which drives it.

    python evaluations/oakd-3222/oakd_bench.py decim [--fps 15]
    python evaluations/oakd-3222/oakd_bench.py age   [--fps 15] [--decimate 1] [--align right] [--seconds 120]
    python evaluations/oakd-3222/oakd_bench.py cost  [--fps 15] [--decimate 1] [--align right] [--seconds 600] [--port 11220]
    python evaluations/oakd-3222/oakd_bench.py plane [--fps 15] [--decimate 1] [--align right]
    python evaluations/oakd-3222/oakd_bench.py watch [--fps 15] [--decimate 1] [--align right]
    python evaluations/oakd-3222/oakd_bench.py record --name k2-wood [--url http://127.0.0.1:8000]
    python evaluations/oakd-3222/oakd_bench.py approach [--speed 0.2] [--max-m 2.0]   # MOVES

* `decim` (amendment 2 item 5): the median of 15 frames of a static scene
  at decimation 1 and at 2; the share of pixels where the decimated frame
  agrees within 2% with the full frame's (0, 0) pixel of each 2x2 block,
  and with its (1, 1) pixel. Keep decimation 2 only when the (0, 0) share
  is >= 0.9 and not below the (1, 1) share.
* The mount for `age`, `watch` and `plane`'s context is read from
  `DEPTH_HEIGHT_CM`, `DEPTH_PITCH_DEG`, `DEPTH_X_CM`, `DEPTH_LATERAL_CM`, as
  the robot server reads it.
* `age` (K7): the driver in this process; `sensor_age_s()` sampled at
  random moments (0-60 ms apart) for `seconds`, as on 2026-11-27. Prints
  p50/p95/p99/max, stale samples, frames, failures, compute. Bar p95 <= 150.
* `cost` (K6): a split simulator on `port`..`port`+2 (fake motor board, sim
  body: nothing real moves) and a robot server on `port`+3 in hardware
  mode, first WITHOUT the driver, then WITH it, `seconds` each; the virtual
  wheels spun in place through `/wheels` at 10 Hz. Per arm: the robot
  server's CPU (one-core %, 1 s samples), RSS, GPU (tegrastats' GR3D, its
  own row: P24), late wheel ticks and the depth frames. Bars: +<= 25% of a
  core, +<= 250 MB, 0 late ticks. An arm with no moving ticks, or at a load
  of 4 or more (3.79), is INVALID.
* `plane`: the floor fitted in the camera frame over the bottom third of
  20 frames: the lens height, pitch and roll it implies, against the tape
  (14.0 cm, level). Needs >= 1 m of bare floor ahead.
* `watch` (K4, K5): sampled every 20 ms, a line every 0.1 s -- the centre columns' nearest
  band range and the drop's centre, each also as the gap past the bumper
  (range from the lens - 3.15 cm), and both blocks' zone counts by status.
  On a change to every zone unusable it prints how long after the last
  frame's arrival that came (bar 0.5 s). Ctrl-C ends it.
* `record --name N` (K1-K3, beside the robot server on the board): polls
  its `/health` and `/odometry` every second (the secret from
  `~/.vision-picar-local-secrets`) into `~/oakd-3222-runs/N.jsonl`, outside
  the repo. Ctrl-C prints the run's summary: minutes, path (m, wheel
  odometry), the robot server's refusal counts over the run, the depth
  frames and failures, and every line the stack's log gained that names
  `floor_band` or `drop_` (the band's and the drop guard's vetoes, K2).
* `approach` (K1; MOVES THE ROVER, the user beside it): straight ahead at
  `--speed` m/s through `/wheels` as the twin's hold drives (vetted, the
  wheel loop re-vetting) until the robot server refuses or clamps it (a
  veto), or `--max-m` of travel; then a zero. Prints the travel and why it
  ended. `--speed` at most 0.3 m/s, `--max-m` at most 3 m.

depthai is needed (the board has 2.33); the suite never imports this file.
Not reviewed as product code: an instrument, like 3.221's `measure.py`.
"""

from __future__ import annotations

import argparse
import functools
import json
import math
import os
import random
import re
import signal
import subprocess
import sys
import time
import urllib.request
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

BUMPER_PAST_LENS_CM = 5.08                # the user, tape, 2026-11-29: 2 in (the CAD shell gave 12.65 - 9.5 = 3.15)


def _mount():
    """The mount as `robot/factory.py` reads it from env (`DEPTH_HEIGHT_CM`,
    ...); default the tape's. Set the same env as the drop-in uses."""
    from robot.oakd_depth import Mount
    env = {"height_cm": "DEPTH_HEIGHT_CM", "pitch_deg": "DEPTH_PITCH_DEG",
           "x_cm": "DEPTH_X_CM", "lateral_cm": "DEPTH_LATERAL_CM"}
    return Mount(**{k: float(os.environ.get(e) or getattr(Mount, k)) for k, e in env.items()})


def _camera(args):
    from robot.oakd_depth import DepthCamera, OakdSource
    return DepthCamera(functools.partial(OakdSource, fps=args.fps, decimation=args.decimate,
                                         align=args.align),
                       mount=_mount())


def _median_frame(decimation, fps, n=15, align="right"):
    import numpy as np

    from robot.oakd_depth import OakdSource
    src = OakdSource(fps=fps, decimation=decimation, align=align)
    try:
        frames, end = [], time.monotonic() + 30
        while len(frames) < n and time.monotonic() < end:
            r = src.read()
            if r is None:
                time.sleep(0.01)
                continue
            frames.append(r[0].astype(np.float64))
    finally:
        src.close()
    if not frames:
        raise RuntimeError(f"no frames at decimation {decimation}")
    st = np.stack(frames)
    st[st == 0] = np.nan
    with np.errstate(all="ignore"):
        return np.nan_to_num(np.nanmedian(st, axis=0), nan=0.0)


def cmd_decim(args) -> int:
    """Amendment 2 item 5: does the device's decimation give the host
    stride's pixels? A static scene, the median of 15 frames at
    decimation 1 and at 2, compared with the full frame's (0, 0) and (1, 1)
    pixels of every 2x2 block."""
    import numpy as np
    full = _median_frame(1, args.fps, align="rectified_right")   # 2 needs it (amendment 5)
    half = _median_frame(2, args.fps, align="rectified_right")
    out = {"full_shape": list(full.shape), "half_shape": list(half.shape)}
    if half.shape != full[::2, ::2].shape:
        out["verdict"] = "the device ignored the decimation: use --decimate 1 / ROBOT_DEPTH_DECIMATE=1"
        print(json.dumps(out, indent=1))
        return 0
    for name, ref in (("offset_0_0", full[0::2, 0::2]), ("offset_1_1", full[1::2, 1::2])):
        both = (ref > 0) & (half > 0)
        agree = both & (np.abs(half - ref) <= 0.02 * ref)
        out[name] = {"valid_both": int(both.sum()),
                     "agree_2pct_share": round(float(agree.sum() / max(1, both.sum())), 3)}
    a, b = out["offset_0_0"]["agree_2pct_share"], out["offset_1_1"]["agree_2pct_share"]
    out["valid_share_full"] = round(float((full[::2, ::2] > 0).mean()), 3)
    out["valid_share_half"] = round(float((half > 0).mean()), 3)
    out["verdict"] = ("keep decimation 2" if a >= 0.9 and a >= b
                      else "use --decimate 1 / ROBOT_DEPTH_DECIMATE=1")
    print(json.dumps(out, indent=1))
    return 0


def _wait_frames(cam, timeout=30.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cam.status()["frames"] > 0:
            return True
        time.sleep(0.1)
    print("no depth frame in", timeout, "s:", cam.status())
    return False


def _pct(xs, p):
    xs = sorted(xs)
    if not xs:
        return float("nan")
    k = (len(xs) - 1) * p / 100.0
    lo, hi = math.floor(k), math.ceil(k)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def cmd_age(args) -> int:
    cam = _camera(args)
    try:
        if not _wait_frames(cam):
            return 2
        time.sleep(2.0)                                   # past the first frames
        f0 = cam.status()["frames"]
        ages, stale, end = [], 0, time.monotonic() + args.seconds
        while time.monotonic() < end:
            a = cam.sensor_age_s()
            if a is None:
                stale += 1
            else:
                ages.append(a * 1000.0)
            time.sleep(random.uniform(0.0, 0.060))
        st = cam.status()
        p50, p95, p99 = (round(_pct(ages, p), 1) for p in (50, 95, 99))
        out = {"criterion": "K7", "fps": args.fps, "decimate": args.decimate,
               "seconds": args.seconds, "samples": len(ages), "stale": stale,
               "p50_ms": p50, "p95_ms": p95, "p99_ms": p99,
               "max_ms": round(max(ages), 1) if ages else None,
               "frames": st["frames"] - f0, "failures": st["failures"],
               "compute_ms": st["compute_ms"], "last_error": st["last_error"],
               "verdict": "met" if (ages and p95 <= 150.0 and stale == 0) else "FAILED"}
        print(json.dumps(out, indent=1))
        return 0
    finally:
        cam.close()


def cmd_plane(args) -> int:
    import numpy as np

    from robot.oakd_depth import OakdSource
    src = OakdSource(fps=args.fps, decimation=args.decimate, align=args.align)
    try:
        intr, pts, got, end = src.intrinsics(), [], 0, time.monotonic() + 30
        v, u = np.mgrid[0:intr.height, 0:intr.width]
        sel = v >= intr.height * 2 // 3
        while got < 20 and time.monotonic() < end:
            r = src.read()
            if r is None:
                time.sleep(0.01)
                continue
            z = r[0].astype(np.float64) / 10.0                 # cm
            if z.shape != sel.shape:
                print(f"frame {z.shape} is not {sel.shape}: the device ignored the decimation; "
                      "re-run with --decimate 1")
                return 2
            ok = sel & (z > 0)
            x = (u[ok] - intr.cx) / intr.fx * z[ok]
            y = (v[ok] - intr.cy) / intr.fy * z[ok]            # down
            pts.append(np.column_stack([x, y, z[ok]]))
            got += 1
    finally:
        src.close()
    if not pts or sum(len(q) for q in pts) < 100:
        print("too little floor returned")
        return 2
    p = np.concatenate(pts)
    rng = np.random.default_rng(0)
    best = None
    for _ in range(300):                                       # RANSAC, 1 cm inliers
        a, b, c = p[rng.choice(len(p), 3, replace=False)]
        n = np.cross(b - a, c - a)
        if np.linalg.norm(n) < 1e-9:
            continue
        n /= np.linalg.norm(n)
        inl = np.abs((p - a) @ n) < 1.0
        if best is None or inl.sum() > best.sum():
            best = inl
    q = p[best]
    centre = q.mean(axis=0)
    n = np.linalg.svd(q - centre, full_matrices=False)[2][2]   # 3x3 Vh, not N x N
    if n[1] < 0:
        n = -n                                     # toward the floor (+y is down in the camera)
    height = float(n @ centre)
    pitch = math.degrees(math.atan2(n[2], n[1]))   # down-positive: the axis dips toward the floor
    roll = math.degrees(math.atan2(-n[0], n[1]))
    print(json.dumps({"frames": got, "points": int(len(p)), "inliers": int(best.sum()),
                      "inlier_share": round(float(best.mean()), 3),
                      "height_cm": round(height, 2), "pitch_down_deg": round(pitch, 2),
                      "roll_deg": round(roll, 2),
                      "tape": {"height_cm": 14.0, "pitch_deg": 0.0}}, indent=1))
    return 0


def _summary(block):
    return dict(Counter(z["status"] for z in block["zones"]))


def cmd_watch(args) -> int:
    from robot.interface import ZONE_RANGE, ZONE_UNUSABLE
    cam = _camera(args)
    t0 = time.monotonic()
    last_frames, last_arrival, was_blind = -1, None, None
    try:
        if not _wait_frames(cam):
            return 2
        b = cam.blocks()
        print(f"band {b['floor']['min_range_cm']}-{b['floor']['max_range_cm']} cm, drop "
              f"{b['drop']['near_cm']}-{b['drop']['far_cm']} cm from the lens; the bumper is "
              f"{BUMPER_PAST_LENS_CM:.2f} cm past the lens", flush=True)
        tick = 0
        while True:
            time.sleep(0.02)
            tick += 1
            now = time.monotonic()
            st = cam.status()
            if st["frames"] != last_frames:
                last_frames, last_arrival = st["frames"], now
            b = cam.blocks()
            fl, dr = b["floor"], b["drop"]
            mid = fl["cols"] // 2
            near = [z["distance_cm"] for z in fl["zones"][mid - 4:mid + 4] if z["status"] == ZONE_RANGE]
            dz = dr["zones"][mid]
            blind = all(z["status"] == ZONE_UNUSABLE for z in fl["zones"] + dr["zones"])
            band = (f"band {min(near):6.1f} (bumper {min(near) - BUMPER_PAST_LENS_CM:5.1f})"
                    if near else "band   none                ")
            drop = (f"drop {dz.get('kind', '?'):5s} {dz['distance_cm']:6.1f} "
                    f"(bumper {dz['distance_cm'] - BUMPER_PAST_LENS_CM:5.1f})"
                    if dz["status"] == ZONE_RANGE else f"drop {dz['status']:<28s}")
            if tick % 5 == 0 or blind != was_blind:
                print(f"{now - t0:7.2f}s  {band}  {drop}  floor {_summary(fl)}  drop {_summary(dr)}"
                      f"  age {st['age_s']}  fresh {st['fresh']}  opens {st['opens']}", flush=True)
            if blind and was_blind is False:
                print(f"  -> EVERY ZONE UNUSABLE, {now - last_arrival:.2f} s after the last "
                      f"frame's arrival (frames {st['frames']}, last_error {st['last_error']})",
                      flush=True)
            if was_blind and not blind:
                print(f"  -> reading again (opens {st['opens']})", flush=True)
            was_blind = blind
    except KeyboardInterrupt:
        return 0
    finally:
        cam.close()


# -- cost (K6) -----------------------------------------------------------------

def _get(url, timeout=2.0):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read())


def _post(url, body, timeout=2.0):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"content-type": "application/json",
                                          "x-driver": "twin-dpad"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status


def _cpu_s(pid):
    f = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    return (int(f[11]) + int(f[12])) / os.sysconf("SC_CLK_TCK")


def _rss_mb(pid):
    for line in Path(f"/proc/{pid}/status").read_text().splitlines():
        if line.startswith("VmRSS:"):
            return int(line.split()[1]) / 1024.0
    return float("nan")


def _arm(args, depth: bool) -> dict:
    base = args.port
    env = dict(os.environ, SIM_MOTOR_BOARD="fake", ROBOT_MODE="hardware", WORLD_MODE="none",
               SIM_BODY_URL=f"http://127.0.0.1:{base}",
               SIM_SENSORS_URL=f"http://127.0.0.1:{base + 1},http://127.0.0.1:{base + 2}",
               SIM_BODY_SHM=f"picar_sim_body_oakd_{base}", PYTHONPATH=str(ROOT))
    for k in ("ROBOT_SERIAL", "ROBOT_COMMAND_URL", "ROBOT_LIDAR", "ROBOT_CAMERA",
              "APP_SHARED_SECRET", "ROBOT_DEPTH", "ROBOT_DEPTH_FPS", "ROBOT_DEPTH_DECIMATE",
              "ROBOT_DEPTH_ALIGN"):
        env.pop(k, None)
    if depth:
        env.update(ROBOT_DEPTH="oakd", ROBOT_DEPTH_FPS=str(args.fps),
                   ROBOT_DEPTH_DECIMATE=str(args.decimate), ROBOT_DEPTH_ALIGN=args.align)
    uv = [sys.executable, "-m", "uvicorn", "--host", "127.0.0.1", "--log-level", "warning"]
    procs = [subprocess.Popen(uv + ["sim.body_server:app", "--port", str(base)], env=env, cwd=ROOT)]
    tegra = None
    try:
        time.sleep(3.0)
        procs += [subprocess.Popen(uv + ["sim.sensor_server:app", "--port", str(base + i)],
                                   env=env, cwd=ROOT) for i in (1, 2)]
        time.sleep(3.0)
        robot = subprocess.Popen(uv + ["robot.server:app", "--port", str(base + 3)], env=env, cwd=ROOT)
        procs.append(robot)
        url = f"http://127.0.0.1:{base + 3}"
        end = time.monotonic() + 90
        while True:
            try:
                h = _get(url + "/health")
                if not depth or (h.get("depth") or {}).get("frames", 0) > 0:
                    break
            except Exception:  # noqa: BLE001 -- still starting
                pass
            if time.monotonic() > end or robot.poll() is not None:
                raise RuntimeError("the robot server did not come up (with depth frames)")
            time.sleep(0.5)
        try:
            tegra = subprocess.Popen(["tegrastats", "--interval", "1000"], stdout=subprocess.PIPE,
                                     text=True)
        except FileNotFoundError:
            tegra = None
        h0 = _get(url + "/health")
        start = time.monotonic()
        cpu0, rss0 = _cpu_s(robot.pid), _rss_mb(robot.pid)
        cpu_prev, t_prev, next_sample, samples, sign = cpu0, start, start + 1.0, [], 1.0
        flip_at = start + 60.0
        while time.monotonic() - start < args.seconds:
            try:
                _post(url + "/wheels", {"left_rad_s": sign * 1.0, "right_rad_s": -sign * 1.0})
            except Exception:  # noqa: BLE001 -- shows as missing moving ticks
                pass
            now = time.monotonic()
            if now >= next_sample:
                c = _cpu_s(robot.pid)
                samples.append(100.0 * (c - cpu_prev) / (now - t_prev))
                cpu_prev, t_prev, next_sample = c, now, next_sample + 1.0
            if now >= flip_at:
                sign, flip_at = -sign, flip_at + 60.0          # the other way each minute
            time.sleep(0.1)
        cpu_mean = 100.0 * (_cpu_s(robot.pid) - cpu0) / (time.monotonic() - start)
        h1 = _get(url + "/health")
        rss1 = _rss_mb(robot.pid)
        _post(url + "/wheels", {"left_rad_s": 0.0, "right_rad_s": 0.0})
        gr3d = []
        if tegra is not None:
            tegra.send_signal(signal.SIGINT)
            out = tegra.communicate(timeout=5)[0]
            gr3d = [int(m) for m in re.findall(r"GR3D_FREQ (\d+)%", out)]
        w0, w1 = h0["wheel_loop"], h1["wheel_loop"]
        d1 = h1.get("depth") or {}
        return {"depth": depth, "seconds": args.seconds,
                "cpu_mean_pct": round(cpu_mean, 1), "cpu_p95_pct": round(_pct(samples, 95), 1),
                "rss_start_mb": round(rss0, 1), "rss_end_mb": round(rss1, 1),
                "gpu_gr3d_mean_pct": round(sum(gr3d) / len(gr3d), 1) if gr3d else None,
                "gpu_gr3d_max_pct": max(gr3d) if gr3d else None,
                "moving_ticks": w1["moving_ticks"] - w0["moving_ticks"],
                "late_ticks": w1["late_ticks"] - w0["late_ticks"], "max_dt_s": w1["max_dt_s"],
                "depth_frames": d1.get("frames"), "depth_failures": d1.get("failures"),
                "depth_compute_ms": d1.get("compute_ms"), "load_avg": os.getloadavg()}
    finally:
        if tegra is not None and tegra.poll() is None:
            tegra.kill()
        for p in reversed(procs):
            p.terminate()
        for p in procs:
            try:
                p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                p.kill()


def cmd_cost(args) -> int:
    off = _arm(args, depth=False)
    print(json.dumps(off, indent=1), flush=True)
    on = _arm(args, depth=True)
    print(json.dumps(on, indent=1), flush=True)
    d_cpu = on["cpu_mean_pct"] - off["cpu_mean_pct"]
    d_rss = on["rss_end_mb"] - off["rss_end_mb"]
    valid = (off["moving_ticks"] > 0 and on["moving_ticks"] > 0
             and max(off["load_avg"] + on["load_avg"]) < 4)
    met = d_cpu <= 25.0 and d_rss <= 250.0 and on["late_ticks"] == 0 and off["late_ticks"] == 0
    print(json.dumps({"criterion": "K6", "fps": args.fps, "decimate": args.decimate,
                      "cpu_delta_pct_of_core": round(d_cpu, 1), "rss_delta_mb": round(d_rss, 1),
                      "late_ticks_on": on["late_ticks"], "moving_ticks_on": on["moving_ticks"],
                      "verdict": ("INVALID (no moving ticks, or load >= 4)" if not valid
                                  else "met" if met else "FAILED")}, indent=1))
    return 0


LOG = Path.home() / ".vision-picar-tunnel.log"


def _secret():
    path = Path.home() / ".vision-picar-local-secrets"
    try:
        for line in path.read_text().splitlines():
            m = re.match(r"\s*(?:export\s+)?LOCAL_SECRET=['\"]?([^'\"\s]*)", line)
            if m:
                return m.group(1)
    except OSError:
        pass
    return ""


def cmd_record(args) -> int:
    hdr = {"x-app-secret": _secret()}

    def get(path):
        req = urllib.request.Request(args.url + path, headers=hdr)
        with urllib.request.urlopen(req, timeout=2.0) as r:
            return json.loads(r.read())

    out_dir = Path.home() / "oakd-3222-runs"
    out_dir.mkdir(exist_ok=True)
    out = out_dir / f"{args.name}.jsonl"
    log_at = LOG.stat().st_size if LOG.exists() else 0
    first = last = None
    t0 = time.monotonic()
    print(f"recording to {out}; Ctrl-C ends the run", flush=True)
    with out.open("a") as f:
        try:
            while True:
                try:
                    row = {"t": time.time(), "health": get("/health"), "odometry": get("/odometry")}
                except Exception as e:  # noqa: BLE001 -- a missed second is written as such
                    row = {"t": time.time(), "error": str(e)}
                f.write(json.dumps(row) + "\n")
                f.flush()
                if "health" in row:
                    first = first or row
                    last = row
                    d = row["health"].get("depth") or {}
                    od = row["odometry"]
                    print(f"{time.monotonic() - t0:6.0f}s  path {od.get('distance_m')} m  depth fresh "
                          f"{d.get('fresh')} age {d.get('age_s')}  last refusal "
                          f"{(row['health'].get('last_refusal') or {}).get('detail')}", flush=True)
                time.sleep(1.0)
        except KeyboardInterrupt:
            pass
    if first is None:
        print("nothing recorded")
        return 2
    c0, c1 = first["health"].get("refusal_counts", {}), last["health"].get("refusal_counts", {})
    gained = []
    if LOG.exists():
        with LOG.open("rb") as lf:
            lf.seek(log_at)
            gained = [ln.decode(errors="replace").rstrip() for ln in lf
                      if b"floor_band" in ln or b"drop_" in ln]
    p0, p1 = first["odometry"].get("distance_m"), last["odometry"].get("distance_m")
    d1 = last["health"].get("depth") or {}
    print(json.dumps({"run": args.name, "minutes": round((last["t"] - first["t"]) / 60.0, 1),
                      "path_m": None if p0 is None or p1 is None else round(p1 - p0, 2),
                      "refusals": {k: c1.get(k, 0) - c0.get(k, 0) for k in c1 if c1.get(k, 0) != c0.get(k, 0)},
                      "depth_frames": d1.get("frames"), "depth_failures": d1.get("failures"),
                      "veto_lines": len(gained)}, indent=1))
    for ln in gained:
        print("  ", ln)
    return 0


WHEEL_RADIUS_M = 0.040                    # robot/hardware_robot.py


def cmd_approach(args) -> int:
    """K1: drive straight ahead at `speed` m/s through `/wheels` (as the
    twin's hold does: arbitrated as `twin-dpad`, vetted, re-vetted by the
    wheel loop, zeroed by the watchdog) until the robot server refuses, or
    `max_m` of wheel travel, or Ctrl-C; then a zero. MOVES THE ROVER: only
    with the user beside it and the twin's STOP in hand."""
    import urllib.error
    hdr = {"x-app-secret": _secret(), "content-type": "application/json", "x-driver": "twin-dpad"}

    def call(path, body=None):
        req = urllib.request.Request(args.url + path, headers=hdr, method="POST" if body else "GET",
                                     data=json.dumps(body).encode() if body else None)
        try:
            with urllib.request.urlopen(req, timeout=1.0) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            return json.loads(e.read() or b"{}")

    if not (0.0 < args.speed <= 0.3 and 0.0 < args.max_m <= 3.0):
        print("--speed must be in (0, 0.3] m/s and --max-m in (0, 3] m")
        return 2
    # SIGTERM (a closed ssh) ends the run as Ctrl-C does: the zero is sent.
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    w = args.speed / WHEEL_RADIUS_M
    start = call("/odometry").get("distance_m") or 0.0
    t0, why = time.monotonic(), "max distance"
    try:
        while True:
            r = call("/wheels", {"left_rad_s": w, "right_rad_s": w})
            od = call("/odometry").get("distance_m") or start
            applied = r.get("applied") or {}
            if not r.get("executed", False):
                why = f"refused: {r.get('reason')}: {r.get('detail')}"
                break
            # A vetoed move is executed with the wheels clamped (robot/server.py
            # /wheels: `clamped` names the veto): that is the stop K1 measures.
            if r.get("clamped") or not (applied.get("left_rad_s") or applied.get("right_rad_s")):
                why = f"vetoed: {r.get('clamped')}"
                break
            if od - start >= args.max_m:
                break
            time.sleep(0.25)
    except KeyboardInterrupt:
        why = "Ctrl-C"
    except Exception as e:  # noqa: BLE001 -- any failure ends the run with a zero
        why = f"error: {e}"
    finally:
        try:
            call("/wheels", {"left_rad_s": 0.0, "right_rad_s": 0.0})
        except Exception:  # noqa: BLE001 -- the watchdog stops it within 1 s anyway
            pass
    time.sleep(0.5)
    od = call("/odometry").get("distance_m") or start
    print(json.dumps({"speed_m_s": args.speed, "travel_m": round(od - start, 3),
                      "seconds": round(time.monotonic() - t0, 2), "ended": why,
                      "now": "tape the gap from the bumper to the object"}, indent=1))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="3.222's OAK-D board bench (no motion)")
    ap.add_argument("what", choices=["age", "cost", "plane", "watch", "record", "approach",
                                       "decim"])
    ap.add_argument("--fps", type=float, default=15.0)
    ap.add_argument("--decimate", type=int, default=1, choices=[1, 2])   # 2 needs --align rectified_right
    ap.add_argument("--align", default="right", choices=["right", "rectified_right"])   # amendment 5
    ap.add_argument("--seconds", type=float, default=None)
    ap.add_argument("--port", type=int, default=11220)
    ap.add_argument("--name", default="run")
    ap.add_argument("--speed", type=float, default=0.2)
    ap.add_argument("--max-m", dest="max_m", type=float, default=2.0)
    ap.add_argument("--url", default="http://127.0.0.1:8000")
    args = ap.parse_args(argv)
    if args.seconds is None:
        args.seconds = {"age": 120.0, "cost": 600.0}.get(args.what, 0.0)
    return {"age": cmd_age, "cost": cmd_cost, "plane": cmd_plane, "watch": cmd_watch,
            "record": cmd_record, "approach": cmd_approach, "decim": cmd_decim}[args.what](args)


if __name__ == "__main__":
    raise SystemExit(main())
