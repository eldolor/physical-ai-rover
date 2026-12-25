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

    python -m tests.blind_strip_sweep <arm> <min_cm> <kind> <speed> <seed> <n> <out.json> [enc]

(arm: OFF or ON; enc: both encoders' scale, 1.0 exact)
"""

import json
import math
import multiprocessing as mp
import random
import sys

from robot.safety import SafetyController, SafetyViolation
from sim.maps import build_world
from sim import renderer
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
KINDS = ("approach", "pivot", "pivot-unseen", "blind-ahead", "reverse", "removed",
         "removed-behind", "approach-wheels", "pivot-wheels")
BEHIND_CM = 20.0                                 # M40 (b): something this far behind
WHEEL_FAST_M_S, WHEEL_CREEP_M_S = 0.15, 0.03     # bar 10's wheel-loop speeds
WHEEL_OMEGA = 0.5                                # rad/s
WHEEL_MAX_S = 30.0
STILL_TICKS = 24                                 # at rest 1.2 s: the phase is over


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
    """`dev`/`OFF`: the setting off; `MEM`/`ON`: on."""
    return SafetyController(robot, min_cm, blind_strip_memory=arm in ("MEM", "ON"))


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
    base = {"reverse": "approach", "removed": "approach", "removed-behind": "approach",
            "approach-wheels": "approach",
            "pivot-wheels": "pivot"}.get(kind, kind)
    if base != kind:
        return starts(base, seed, n)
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
    """The nearest lens range (cm) at which the floor band ranges a point on
    the sock's cell now (1 cm slack), or None."""
    band = (robot.get_depth_grid() or {}).get("floor") or {}
    zones, fov = band.get("zones") or [], float(band.get("fov_deg") or 0.0)
    if not zones:
        return False
    cols, origin = len(zones), float(band.get("origin_x_cm") or 0.0) / fs.CELL_CM
    th = world.theta
    lx, ly = world.x + origin * math.cos(th), world.y + origin * math.sin(th)
    slack = 1.0 / fs.CELL_CM
    best = None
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
            best = d * fs.CELL_CM if best is None else min(best, d * fs.CELL_CM)
    return best


def run(arm, min_cm, kind, speed, sock, x, y, h, plan, enc=1.0):
    world = laid(sock)
    world.x, world.y, world.theta = x, y, math.radians(h)
    robot = MockRobot(world, render=False, encoder_scale=(enc, enc))
    safety = controller(robot, arm, min_cm)
    T0, G0, _ = fs.truth(world)
    r = {"arm": arm, "min_cm": min_cm, "kind": kind, "speed": speed, "sock": list(sock), "x": x, "y": y, "h": h,
         "plan": plan, "G0": G0, "T0": T0, "min_G": G0, "pushed": 0, "seen": False,
         "seen_before_contact": False, "contact_phase": None, "travel": 0.0,
         "turned": 0.0, "verbs": 0, "refusals": [], "phase": "start", "plan_done": True,
         "enc": enc, "sock_sightings": 0, "sock_span_cm": 0.0, "after_travel": 0.0}
    sight = []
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
        if r["phase"] == "after":
            r["after_travel"] += abs(out.get("moved_m", 0.0)) * 100.0
        look(r["contact_phase"] is None)
        return out

    def look(before_contact):
        d = band_hits_sock(robot, world, sock) if r["phase"] != "after" else None
        if d is None:
            return
        if not r["seen"]:
            r["seen"] = True
            r["seen_before_contact"] = before_contact
        if before_contact:
            sight.append(d)
            r["sock_sightings"] = len(sight)
            r["sock_span_cm"] = round(max(sight) - min(sight), 2)

    robot.step = stepped
    look(True)
    if kind.endswith("-wheels"):
        return _wheels(r, world, robot, safety, kind, plan, min_cm, G0)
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
    if kind != "reverse":
        for _ in range(CREEP_VERBS):
            if verb("FORWARD", speed=s, duration=1.0) is None:
                break
    if kind == "reverse":
        # Bar 11: the sock seen ahead, then put astern by a half turn.
        r["phase"] = "pivot"
        h1 = world.theta
        r["plan_done"] = verb("RIGHT", angle=180) is not None
        r["turned"] = abs(math.degrees((world.theta - h1) % (2 * math.pi)))
        r["phase"] = "reverse"
        for _ in range(FORWARD_VERBS):
            if verb("REVERSE", speed=speed, duration=0.5) is None:
                break
        r["phase"] = "reverse-creep"
        for _ in range(CREEP_VERBS):
            if verb("REVERSE", speed=s, duration=1.0) is None:
                break
    if kind in ("removed", "removed-behind"):
        # Bar 14: the sock taken away while it sits in the strip; one
        # REVERSE, then FORWARD: does the robot drive on?
        world.objects = {c: o for c, o in world.objects.items() if c != tuple(sock)}
        if kind == "removed-behind":
            # M40 (b): and a solid cell behind it, the free cell whose true
            # gap to the chassis is nearest BEHIND_CM (cells are 30 cm).
            r["behind_cm"] = place_behind(world, tuple(sock))
        r["phase"] = "removed"
        verb("REVERSE", speed=25, duration=0.5)
        r["phase"] = "after"
        for _ in range(FORWARD_VERBS):
            if verb("FORWARD", speed=speed, duration=0.5) is None:
                break
    T, G, _ = fs.truth(world)
    r.update(T_end=T, G_end=G, contact=r["min_G"] < min(G0, CONTACT_CM) - 1e-6)
    return r


def place_behind(world, sock):
    """Put a tall box in the free cell behind the robot whose true gap to
    the chassis is nearest BEHIND_CM; its gap (cm), or None if none fits."""
    A = fs.chassis(world.x, world.y, world.theta)
    ux, uy = math.cos(world.theta), math.sin(world.theta)
    best = None
    for d in range(10, 55):
        back = fs.HALF_LENGTH + d / fs.CELL_CM
        c = (int(math.floor(world.x - ux * back)), int(math.floor(world.y - uy * back)))
        if c == sock or c in world.solid_cells or renderer._cell_at(world.layout, *c) == "#":
            continue
        g = fs.gap(A, fs.square(*c)) * fs.CELL_CM
        if g > 0.0 and (best is None or abs(g - BEHIND_CM) < abs(best[1] - BEHIND_CM)):
            best = (c, g)
    if best is None:
        return None
    world.objects = {**world.objects, best[0]: "box"}
    world.object_heights = {**(world.object_heights or {}), "box": 0.6}
    return round(best[1], 2)


def _wheels(r, world, robot, safety, kind, plan, min_cm, G0):
    """Bar 10: the wheel loop's two calls at 20 Hz (`vet_wheel_velocity()`
    then the simulator's step), as the robot server's `/wheels` and nav2
    paths drive."""
    from sim.mock_robot import TRACK_WIDTH_M, WHEEL_RADIUS_M

    def phase(name, v, omega, done=lambda: False):
        r["phase"] = name
        half = omega * TRACK_WIDTH_M / 2.0
        ask = ((v - half) / WHEEL_RADIUS_M, (v + half) / WHEEL_RADIUS_M)
        still = 0
        for _ in range(int(WHEEL_MAX_S / fs.PERIOD_S)):
            if done():
                break
            left, right, why = safety.vet_wheel_velocity(*ask)
            if why and why not in r["refusals"][-1:]:
                r["refusals"].append(f"{name}: {why}"[:160])
            robot.set_wheel_velocity(left, right)
            th = world.theta
            moved = abs(robot.step(fs.PERIOD_S).get("moved_m", 0.0)) + abs(world.theta - th)
            still = 0 if moved > 1e-9 else still + 1
            if still >= STILL_TICKS:
                break
        robot.set_wheel_velocity(0.0, 0.0)
        return still < STILL_TICKS

    h0 = world.theta
    for action, amount in plan:
        if action == "FORWARD":
            t0 = r["travel"]
            r["plan_done"] &= phase("plan-forward", WHEEL_FAST_M_S, 0.0,
                                    lambda: r["travel"] - t0 >= amount - 0.5)
        else:
            sign = -1.0 if action == "RIGHT" else 1.0          # omega CCW+; RIGHT grows theta
            h1 = world.theta
            turned = lambda: abs(math.degrees((world.theta - h1 + math.pi) % (2 * math.pi) - math.pi))
            r["plan_done"] &= phase("plan-" + action.lower(), 0.0, sign * WHEEL_OMEGA,
                                    lambda: turned() >= amount - 0.75)
    r["turned"] = abs(math.degrees((world.theta - h0 + math.pi) % (2 * math.pi) - math.pi))
    phase("forward", WHEEL_FAST_M_S, 0.0)
    phase("creep", WHEEL_CREEP_M_S, 0.0)
    T, G, _ = fs.truth(world)
    r.update(T_end=T, G_end=G, contact=r["min_G"] < min(G0, CONTACT_CM) - 1e-6)
    return r


def _call(job):
    return run(*job)


def main(arm, min_cm, kind, speed, seed, n, path, enc="1.0"):
    jobs = [(arm, float(min_cm), kind, int(speed), *s, float(enc))
            for s in starts(kind, int(seed), int(n))]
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
