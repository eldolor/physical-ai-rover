# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
PLAN-ros-alignment.md 3.360.A: the localization scorer. Pure functions, no
I/O, no ROS: the same code scores a simulator run and, in 3.360.B-E, a
session on the Rover.

Every pose here is in ROS's own convention, as the bridge's `GET /slam/pose`
answers it: x forward at the start, y left, yaw counter-clockwise in
radians. Position errors and step lengths do not depend on the frame;
heading errors are counter-clockwise positive here and are flipped to the
project's clockwise `/world/error` sign only where they are compared with it.

**A tape reading** (3.221's practice) is taken with the robot at rest near a
taped mark: `dx_m` along the taped line, `dy_m` to its left, from the mark
to the LIDAR CENTRE (`LIDAR_X_M` ahead of the body centre), and `dth_deg`
the body heading against the line, counter-clockwise positive.

**The mark's place on the map** is fixed by the first reading (check 0, at
rest before the session moves): `mark = pose_0 + lidar - tape_0`. Every
later check returns to that mark, and its error is where SLAM says the body
is against where the tape says it is:

    expected_k = mark + tape_k - lidar
    error_k    = |pose_k - expected_k| (metres), heading pose_k - expected_k

The same arithmetic on the odometry pose (`odom` in `/slam/pose`, whose
frame coincides with the map's at the start) gives criterion 5's "odometry
alone, read at the same checks".

**A jump** (3.360's metric; the reading of 2026-12-22 is in the section
file): between two samples at most `JUMP_GAP_S` apart, the map pose moved
more than `JUMP_M` beyond what odometry explains,
`|pose_b - (pose_a + (odom_b - odom_a))| > JUMP_M`, the odometry step
composed in the body frame. Every residual over `STEP_M` is listed.
`literal` marks the section's narrow case, odometry moving under `STILL_M`.

**3.38's metric**, sim only: the truth error `/world/error.position_error_m`
grows by more than `JUMP_M` between samples at most `JUMP_GAP_S` apart.
"""

import math
import random

LIDAR_X_M = 0.04          # the D500 sits 4 cm ahead of the body centre (robot/motion.py)
JUMP_M = 0.5              # 3.38's original bar, as 3.360 states it
STEP_M = 0.2              # every step over this is listed
STILL_M = 0.1             # the section's literal "odometry moved under 0.1 m"
JUMP_GAP_S = 2.0
MATCH_S = 2.0             # a detector jump and a truth jump this close are one event


# ---------- SE(2) ----------

def wrap_deg(a):
    return (a + 180.0) % 360.0 - 180.0


def compose(a, b):
    """a (+) b: b, given in a's frame, put in the world frame."""
    x, y, t = a
    c, s = math.cos(t), math.sin(t)
    return (x + c * b[0] - s * b[1], y + s * b[0] + c * b[1], t + b[2])


def inverse(a):
    x, y, t = a
    c, s = math.cos(t), math.sin(t)
    return (-c * x - s * y, s * x - c * y, -t)


def between(a, b):
    """a^-1 (+) b: b in a's frame."""
    return compose(inverse(a), b)


def pose_of(d):
    """A `/slam/pose` sub-dict {x_m, y_m, yaw_rad} as a tuple, else None."""
    if not isinstance(d, dict) or d.get("x_m") is None or d.get("yaw_rad") is None:
        return None
    return (float(d["x_m"]), float(d["y_m"]), float(d["yaw_rad"]))


def ours_to_ros(x_m, y_m, heading_deg):
    """The project's frame (x east, y south, compass heading clockwise, 0
    along -y) to ROS's: the inverse of world/ros_world.py's `_ros_to_ours`."""
    return (float(x_m), -float(y_m), math.radians(90.0 - float(heading_deg)))


LIDAR = (LIDAR_X_M, 0.0, 0.0)


def tape_pose(reading):
    """A tape reading as the lidar centre's pose in the mark's frame."""
    return (float(reading["dx_m"]), float(reading["dy_m"]), math.radians(float(reading["dth_deg"])))


# ---------- the tape ----------

def mark_from(pose0, reading0):
    """The mark's pose on the map, from check 0's pose and its reading."""
    return compose(compose(pose0, LIDAR), inverse(tape_pose(reading0)))


def expected_body(mark, reading):
    """Where the tape says the body centre is, on the map."""
    return compose(compose(mark, tape_pose(reading)), inverse(LIDAR))


def check_error(mark, pose, reading):
    """(metres, degrees CCW) of `pose` against the tape's truth."""
    e = expected_body(mark, reading)
    return (math.hypot(pose[0] - e[0], pose[1] - e[1]),
            wrap_deg(math.degrees(pose[2] - e[2])))


def simulate_tape(mark_truth, body_truth, rng, pos_noise_m=0.01, head_noise_deg=1.0):
    """A simulated reading: the true lidar centre in the TRUE mark's frame,
    plus seeded uniform noise of +/- pos_noise_m on each axis and
    +/- head_noise_deg on the heading (criterion 1's +/-1 cm, +/-1 degree)."""
    rel = between(mark_truth, compose(body_truth, LIDAR))
    return {"dx_m": round(rel[0] + rng.uniform(-pos_noise_m, pos_noise_m), 4),
            "dy_m": round(rel[1] + rng.uniform(-pos_noise_m, pos_noise_m), 4),
            "dth_deg": round(wrap_deg(math.degrees(rel[2])
                                      + rng.uniform(-head_noise_deg, head_noise_deg)), 3)}


def score_checks(checks):
    """`checks`: [{t, pose, odom, reading, ...}] in order, check 0 first,
    poses as (x, y, yaw) tuples. Each row gains `error_m`, `heading_deg`
    (SLAM) and, with an odometry pose, `odom_error_m`, `odom_heading_deg`."""
    if not checks:
        return []
    mark = mark_from(checks[0]["pose"], checks[0]["reading"])
    omark = mark_from(checks[0]["odom"], checks[0]["reading"]) if checks[0].get("odom") else None
    out = []
    for c in checks:
        e, h = check_error(mark, c["pose"], c["reading"])
        row = dict(c, error_m=round(e, 4), heading_deg=round(h, 3))
        if omark is not None and c.get("odom"):
            oe, oh = check_error(omark, c["odom"], c["reading"])
            row.update(odom_error_m=round(oe, 4), odom_heading_deg=round(oh, 3))
        out.append(row)
    return out


def slope_per_h(ts, ys):
    """Least-squares slope of ys against ts (seconds), per hour; None under
    two distinct times."""
    n = len(ts)
    if n < 2:
        return None
    mt, my = sum(ts) / n, sum(ys) / n
    den = sum((t - mt) ** 2 for t in ts)
    if den == 0:
        return None
    return sum((t - mt) * (y - my) for t, y in zip(ts, ys)) / den * 3600.0


# ---------- jumps ----------

def steps(samples, gap_s=JUMP_GAP_S, list_m=STEP_M):
    """`samples`: [(t, pose, odom)] in time order. Every residual over
    `list_m` between consecutive samples at most `gap_s` apart, as
    {t, residual_m, pose_step_m, odom_step_m, literal, x_m, y_m}."""
    out = []
    for (ta, pa, oa), (tb, pb, ob) in zip(samples, samples[1:]):
        if tb - ta > gap_s or pa is None or pb is None or oa is None or ob is None:
            continue
        pred = compose(pa, between(oa, ob))
        r = math.hypot(pb[0] - pred[0], pb[1] - pred[1])
        if r <= list_m:
            continue
        ostep = math.hypot(ob[0] - oa[0], ob[1] - oa[1])
        out.append({"t": round(tb, 2), "residual_m": round(r, 3),
                    "pose_step_m": round(math.hypot(pb[0] - pa[0], pb[1] - pa[1]), 3),
                    "odom_step_m": round(ostep, 3), "literal": ostep < STILL_M,
                    "x_m": round(pb[0], 2), "y_m": round(pb[1], 2)})
    return out


def jumps(step_list, jump_m=JUMP_M):
    return [s for s in step_list if s["residual_m"] > jump_m]


def truth_jumps(series, gap_s=JUMP_GAP_S, jump_m=JUMP_M):
    """3.38's metric on [(t, position_error_m)]: the error growing by more
    than jump_m between samples at most gap_s apart."""
    return [{"t": round(b[0], 2), "growth_m": round(b[1] - a[1], 3)}
            for a, b in zip(series, series[1:])
            if a[1] is not None and b[1] is not None
            and b[0] - a[0] <= gap_s and b[1] - a[1] > jump_m]


def match(found, truth, within_s=MATCH_S):
    """Pair each truth jump with the nearest unpaired detector jump within
    `within_s`: {matched: [(truth, found)], missed, extra}."""
    left = list(found)
    matched, missed = [], []
    for tj in truth:
        best = min(left, key=lambda f: abs(f["t"] - tj["t"]), default=None)
        if best is not None and abs(best["t"] - tj["t"]) <= within_s:
            matched.append((tj, best))
            left.remove(best)
        else:
            missed.append(tj)
    return {"matched": matched, "missed": missed, "extra": left}


# ---------- B's report (criteria 3-7) ----------

def pct(xs, q):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    k = (len(xs) - 1) * q
    lo, hi = math.floor(k), math.ceil(k)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def report(checks, samples, *, missions, distance_m, rooms, contact_samples,
           pose_delay_s=(), cpu_pct=(), cores=None, source="simulator"):
    """B's full report from a session's numbers. `checks` already scored
    (`score_checks`), `samples` as for `steps`. The bars are 3.360's
    criteria 3-6 as written 2026-12-09 (proposed, not yet confirmed by the
    user); 7 is reported, with no bar."""
    scored = checks[1:]           # check 0 is the reference: error 0 by construction
    errs = [c["error_m"] for c in scored]
    heads = [abs(c["heading_deg"]) for c in scored]
    t0 = checks[0]["t"] if checks else 0.0
    slope = slope_per_h([c["t"] - t0 for c in scored], errs)
    st = steps(samples)
    js = jumps(st)
    final = scored[-1] if scored else None
    span_min = (checks[-1]["t"] - t0) / 60.0 if checks else 0.0
    gaps = [(b["t"] - a["t"]) / 60.0 for a, b in zip(checks, checks[1:])]
    c3 = {"checks": len(scored), "span_min": round(span_min, 1),
          "max_gap_min": round(max(gaps), 1) if gaps else None,
          "max_error_m": round(max(errs), 4) if errs else None,
          "max_heading_deg": round(max(heads), 3) if heads else None,
          "slope_cm_per_h": round(slope * 100, 2) if slope is not None else None}
    # "a check at least every 10 min": 0.5 min of slack for the drive back to the mark
    c3["met"] = bool(errs and span_min >= 60 and len(scored) >= 6 and max(gaps) <= 10.5
                     and max(errs) <= 0.15 and max(heads) <= 5.0
                     and slope is not None and slope * 100 <= 5.0)
    c4 = {"jumps": js, "steps_over_0_2_m": st, "met": not js}
    odom_rows = [c["odom_error_m"] for c in scored if c.get("odom_error_m") is not None]
    if final is None or final.get("odom_error_m") is None:
        c5 = {"met": None, "why": "no odometry pose at the checks"}
    else:
        tested = max(odom_rows) > 0.15        # 3.38's rule: drift big enough to need correcting
        c5 = {"slam_final_m": final["error_m"], "odom_final_m": final["odom_error_m"],
              "odom_max_m": round(max(odom_rows), 4), "tested_correction": tested,
              "met": (final["odom_error_m"] > final["error_m"]) if tested else None}
    # contact_samples: samples in contact (1 Hz in the simulator), not events;
    # 0 is criterion 6's "0 contacts" either way.
    c6 = {"distance_m": round(distance_m, 1), "rooms": sorted(rooms), "missions": missions,
          "contact_samples": contact_samples,
          "met": bool(distance_m >= 200 and len(rooms) >= 3 and contact_samples == 0
                      and all(m.get("outcome") for m in missions))}
    c7 = {"pose_delay_p50_ms": _ms(pct(pose_delay_s, 0.5)),
          "pose_delay_p90_ms": _ms(pct(pose_delay_s, 0.9)),
          "pose_delay_windows": len(pose_delay_s),
          "ros_cpu_pct_mean": round(sum(cpu_pct) / len(cpu_pct), 1) if cpu_pct else None,
          "ros_cpu_pct_p90": round(pct(cpu_pct, 0.9), 1) if cpu_pct else None,
          "cores": cores}
    return {"source": source,
            "checks": [{k: c.get(k) for k in ("t", "error_m", "heading_deg", "odom_error_m",
                                              "odom_heading_deg", "reading", "goal")}
                       for c in checks],
            "criterion_3": c3, "criterion_4": c4, "criterion_5": c5,
            "criterion_6": c6, "criterion_7": c7}


def _ms(s):
    return None if s is None else round(s * 1000.0, 1)


def seeded(seed):
    return random.Random(seed)
