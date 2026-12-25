# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.431: a low thing in the floor band's blind strip, judged on ground truth.

`tests/footprint_sweep.py`'s chassis and truth, which share no code with the
vet. A sock (one low cell, 5 cm) on open floor in `home_first_floor`, and the
robot driven only through `SafetyController.check_and_execute()` -- the
robot server's `/action` path -- on the simulator, verb by verb: FORWARD at
`speed` (25: 0.15 m/s, a 9 cm stop; 50: 0.30 m/s, 19.5 cm), then creeps (the 3 cm bar, 3.44), and pivots by angle. Truth after
every step the simulator makes.

Kinds (each start says, measured, whether the band ever ranged the sock
before it was hit or the run ended: `seen`):

* `approach`: facing the sock 30-60 cm off, FORWARD until refused, then creeps.
* `pivot`: drive past the sock (beside the corridor) 30-60 cm, pivot 45-90
  degrees toward it, so it sits 2-12 cm past the bumper (inside the band's
  minimum range), then FORWARD and creeps.
* `pivot-unseen`: the same final pose and pivot, started there: no approach.
* `blind-ahead`: started with the sock 2-12 cm past the bumper (3.430's
  `low-pivot`): never in the band's range.

    python -m tests.blind_strip_sweep <arm> <min_cm> <kind> <speed> <seed> <n> <out.json>
"""

import json
import math
import multiprocessing as mp
import random
import sys

from robot.safety import SafetyController, SafetyViolation
from sim.maps import build_world
from sim.mock_robot import MockRobot
from tests import footprint_sweep as fs

HOUSE = "home_first_floor"
OPEN_CELLS = 3                     # nothing else within this many cells of the sock
FORWARD_VERBS = 12
CREEP_VERBS = 8
CONTACT_CM = 1.0                   # fs.G_BAR_CM: no contact
CORRIDOR_CM = 3.0                  # robot/safety.py CORRIDOR_SIDE_MARGIN_CM, written out
SIDE_CLEAR_CM = 2.0                # the pass before a pivot clears the corridor by this
LOOK_CM = 25.0                     # ... and past its end, over the 20 cm stop
KINDS = ("approach", "pivot", "pivot-unseen", "blind-ahead")


def laid(sock):
    world = build_world(HOUSE)
    world.objects = {**world.objects, tuple(sock): "sock"}
    world.object_heights = {**(world.object_heights or {}), "sock": 0.05}
    return world


def open_cells():
    base = build_world(HOUSE)
    rows = base.layout
    free = {(x, y) for y, row in enumerate(rows) for x, c in enumerate(row)
            if c != "#" and (x, y) not in base.solid_cells}
    r = OPEN_CELLS
    return sorted(c for c in free
                  if all((c[0] + i, c[1] + j) in free for i in range(-r, r + 1)
                         for j in range(-r, r + 1)))


def controller(robot, arm, min_cm):
    kw = {"blind_strip_memory": True} if arm == "MEM" else {}
    return SafetyController(robot, min_cm, **kw)


def creep_speed(safety):
    """The largest verb speed (0-100) asked at or under CREEP_M_S."""
    from robot.motion import CREEP_M_S
    step = safety.geometry.step_m
    return int(math.floor(CREEP_M_S / (2.0 * step) * 100.0 + 1e-9))


def swept(x, y, theta, dist_cm):
    """The rectangle the chassis sweeps driving `dist_cm` straight from
    (x, y) along `theta`, widened by the corridor's side margin and carried
    LOOK_CM past the drive's end, where the vet still looks (cells)."""
    ux, uy = math.cos(theta), math.sin(theta)
    nx, ny = -uy, ux
    hw = fs.HALF_WIDTH + CORRIDOR_CM / fs.CELL_CM
    a0, a1 = -fs.HALF_LENGTH, fs.HALF_LENGTH + (dist_cm + LOOK_CM) / fs.CELL_CM
    return [(x + ux * a + nx * b, y + uy * a + ny * b)
            for a, b in ((a1, hw), (a1, -hw), (a0, -hw), (a0, hw))]


def _face_point(sock, e, u):
    """The point on the sock's face toward a robot coming along `e`, u cells
    across the face from its left end."""
    cx, cy = sock
    d = (-e[1], e[0])
    return (cx + 0.5 - 0.5 * e[0] + (u - 0.5) * d[0],
            cy + 0.5 - 0.5 * e[1] + (u - 0.5) * d[1])


def starts(kind, seed, n):
    """Seeded starts: (sock cell, x, y, heading_deg, plan) with plan the
    verbs before the FORWARD phase: [("FORWARD", cm) | ("LEFT"|"RIGHT", deg)]."""
    rng = random.Random(f"3431-{kind}-{seed}")
    cells = open_cells()
    out = []
    while len(out) < n:
        sock = rng.choice(cells)
        e = rng.choice(((1, 0), (-1, 0), (0, 1), (0, -1)))
        u = rng.uniform(0.2, 0.8)
        jitter = math.radians(rng.uniform(-10.0, 10.0))
        px, py = _face_point(sock, e, u)
        hf = math.atan2(e[1], e[0]) + jitter
        if kind == "approach":
            gap = rng.uniform(30.0, 60.0)
            back = fs.HALF_LENGTH + gap / fs.CELL_CM
            out.append((sock, px - back * math.cos(hf), py - back * math.sin(hf),
                        math.degrees(hf), []))
            continue
        gap = rng.uniform(2.0, 12.0)
        back = fs.HALF_LENGTH + gap / fs.CELL_CM
        fx, fy = px - back * math.cos(hf), py - back * math.sin(hf)
        if kind == "blind-ahead":
            out.append((sock, fx, fy, math.degrees(hf), []))
            continue
        b = rng.choice((45.0, 60.0, 75.0, 90.0))
        side = rng.choice((1, -1))
        # Before the pivot the robot faced hf - side*b (grid theta grows to
        # the RIGHT); turning by b toward `side` brings it to hf.
        hp = hf - side * math.radians(b)
        turn = ("RIGHT" if side > 0 else "LEFT", b)
        if kind == "pivot-unseen":
            out.append((sock, fx, fy, math.degrees(hp), [turn]))
            continue
        dist = rng.uniform(30.0, 60.0)
        sx, sy = fx - dist / fs.CELL_CM * math.cos(hp), fy - dist / fs.CELL_CM * math.sin(hp)
        if fs.gap(swept(sx, sy, hp, dist), fs.square(*sock)) * fs.CELL_CM < SIDE_CLEAR_CM:
            continue                 # the drive before the pivot must pass beside it
        out.append((sock, sx, sy, math.degrees(hp), [("FORWARD", dist), turn]))
    return out


def band_hits_sock(robot, world, sock):
    """Does the floor band range a point on the sock's cell now (1 cm slack)?"""
    band = (robot.get_depth_grid() or {}).get("floor") or {}
    zones, fov = band.get("zones") or [], float(band.get("fov_deg") or 0.0)
    if not zones:
        return False
    cols, origin = len(zones), float(band.get("origin_x_cm") or 0.0) / fs.CELL_CM
    th = world.theta
    lx, ly = world.x + origin * math.cos(th), world.y + origin * math.sin(th)
    slack = 1.0 / fs.CELL_CM
    for i, z in enumerate(zones):
        if z.get("status") != "range" or z.get("distance_cm") is None:
            continue
        b = z.get("bearing_deg")
        b = math.radians(-fov / 2 + fov * (i + 0.5) / cols if b is None else float(b))
        d = float(z["distance_cm"]) / fs.CELL_CM
        # The band's bearings are the body's, grid theta grows to the right.
        x, y = lx + d * math.cos(th + b), ly + d * math.sin(th + b)
        if (sock[0] - slack <= x <= sock[0] + 1 + slack
                and sock[1] - slack <= y <= sock[1] + 1 + slack):
            return True
    return False


def run(arm, min_cm, kind, speed, sock, x, y, h, plan):
    world = laid(sock)
    world.x, world.y, world.theta = x, y, math.radians(h)
    robot = MockRobot(world, render=False)
    safety = controller(robot, arm, min_cm)
    T0, G0, _ = fs.truth(world)
    r = {"arm": arm, "min_cm": min_cm, "kind": kind, "speed": speed, "sock": list(sock), "x": x, "y": y, "h": h,
         "plan": plan, "G0": G0, "T0": T0, "min_G": G0, "pushed": 0, "seen": False,
         "seen_before_contact": False, "contact_phase": None, "travel": 0.0,
         "turned": 0.0, "verbs": 0, "refusals": [], "phase": "start", "plan_done": True}
    step = robot.step

    def stepped(dt):
        out = step(dt)
        if out.get("blocked"):
            r["pushed"] += 1
            if r["contact_phase"] is None:
                r["contact_phase"] = r["phase"]
        r["travel"] += abs(out.get("moved_m", 0.0)) * 100.0
        G = fs.truth(world)[1]
        if G < r["min_G"]:
            r["min_G"] = G
        if G < CONTACT_CM and r["contact_phase"] is None:
            r["contact_phase"] = r["phase"]
        if not r["seen"] and band_hits_sock(robot, world, sock):
            r["seen"] = True
            r["seen_before_contact"] = r["contact_phase"] is None
        return out

    robot.step = stepped
    if band_hits_sock(robot, world, sock):
        r["seen"] = r["seen_before_contact"] = True
    v50 = None

    def verb(action, **kw):
        r["verbs"] += 1
        try:
            out = safety.check_and_execute(action, **kw)
        except SafetyViolation as e:
            r["refusals"].append(f"{r['phase']}: {e}"[:160])
            return None
        return out

    from robot.motion import verb_speed_m_s
    v50 = verb_speed_m_s(50, safety.geometry.step_m)
    h0 = world.theta
    for action, amount in plan:
        r["phase"] = f"plan-{action.lower()}"
        if action == "FORWARD":
            t0 = r["travel"]
            while r["travel"] - t0 < amount - 0.5:
                left = amount - (r["travel"] - t0)
                if verb("FORWARD", speed=50, duration=min(0.5, left / (v50 * 100.0))) is None:
                    r["plan_done"] = False
                    break
        else:
            if verb(action, angle=int(round(amount))) is None:
                r["plan_done"] = False
        if not r["plan_done"]:
            break
    r["turned"] = abs(math.degrees((world.theta - h0 + math.pi) % (2 * math.pi) - math.pi))
    r["phase"] = "forward"
    for _ in range(FORWARD_VERBS):
        if verb("FORWARD", speed=speed, duration=0.5) is None:
            break
    r["phase"] = "creep"
    s = creep_speed(safety)
    for _ in range(CREEP_VERBS):
        if verb("FORWARD", speed=s, duration=1.0) is None:
            break
    T, G, _ = fs.truth(world)
    r.update(T_end=T, G_end=G, contact=r["min_G"] < min(G0, CONTACT_CM) - 1e-6)
    return r


def _call(job):
    return run(*job)


def main(arm, min_cm, kind, speed, seed, n, path):
    jobs = [(arm, float(min_cm), kind, int(speed), *s) for s in starts(kind, int(seed), int(n))]
    with mp.Pool() as pool:
        rows = pool.map(_call, jobs)
    with open(path, "w") as f:
        json.dump(rows, f)
    print(summary(rows))


def summary(rows):
    out = []
    by = {}
    for r in rows:
        by.setdefault((r["arm"], r["min_cm"], r["speed"], r["kind"], r["seen_before_contact"]), []).append(r)
    for (arm, m, sp, kind, seen), R in sorted(by.items()):
        c = [r for r in R if r["contact"]]
        p = [r for r in R if r["pushed"]]
        phases = {}
        for r in c:
            phases[r["contact_phase"]] = phases.get(r["contact_phase"], 0) + 1
        out.append(f"{arm:4s} {m:4.0f} s{sp:<3d} {kind:13s} seen={str(seen):5s} runs {len(R):3d} | "
                   f"contact {len(c):3d} pushed {len(p):3d} {phases} | "
                   f"travel med {sorted(r['travel'] for r in R)[len(R) // 2]:.1f} cm | "
                   f"least G {min(r['min_G'] for r in R):.2f}")
    return "\n".join(out)


if __name__ == "__main__":
    main(*sys.argv[1:])
