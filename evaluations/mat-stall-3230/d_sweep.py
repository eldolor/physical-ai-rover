# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/mat-stall-3230/d_sweep.py

3.230.D's instrument (the bars: `docs/plans/ros-alignment/3.230-mat-edge-stuck.md`,
D amendment 1): `held_baseline.py`'s survey (B's model, every board a step
that never yields, or C8's half-climbable boards; `MissionRunner` -> explore
-> `robot/safety.py` -> `MockRobot`), with nav2's stand-in made to keep

* the robot server's disc rule AT POST TIME: `PUT /world/hazards` draws the
  brain's discs from the pose it reads then (`robot/wedge_watch.py`
  `drawn_r`, the function the server calls), and the bridge holds that set
  until the next post (C's stand-in redrew every poll from the truth);
* the bridge's zone rule (3.161 D4, simplified to the stand-in's 0.30 m
  cells): each zone grown `GROW_M`, a cell lethal when its centre is in it;
  a zone the robot's centre is more than `SUSPEND_DEPTH_M` inside, or that
  arrived with the robot within `LEAVE_M`, left out until the robot is
  `LEAVE_M` clear.

Arms (each row is one mission; `--keep on|off` is 3.230.D's `held_keep`):

    python evaluations/mat-stall-3230/d_sweep.py c2 --keep on|off [out.json]
    python evaluations/mat-stall-3230/d_sweep.py c8 --keep on|off [out.json]
    python evaluations/mat-stall-3230/d_sweep.py d2 [--noise] [out.json]

`d2`: per pair, mission 1 (D on) saves its held marks to a scratch store
(a temporary directory, deleted after; never in the repo), then mission 2
from the next start of the list, on the same boards, with the saved zones
loaded (as the brain's start does: `MissionRunner.set_nogo` and the robot
server's copy) and without. `--noise`: 3.263's pose jitter (0.02 m) on both
missions (D1b ii).

24 surveys take half the cores for a few minutes; on the desktop run it under
the shared lock (CLAUDE.md 3c).
"""

import json
import math
import os
import shutil
import statistics
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import held_baseline as hb                                # noqa: E402
from sim.mock_robot import WHEEL_RADIUS_M, MockRobot      # noqa: E402
from tests import felt_sweep as fs                        # noqa: E402

GROW_M = 0.05            # the bridge's keepout.GROW_M (control/nogo_store.py BRIDGE_GROW_M)
SUSPEND_DEPTH_M = 0.05   # keepout.SUSPEND_DEPTH_M
LEAVE_M = 0.30           # keepout.LEAVE_M (world/nogo.py LEAVE_M)
FRAME = "map-3230d"


def _zone_d(z, x, y):
    """Metres from (x, y) to the rectangle; negative inside (the depth)."""
    dx = max(z["x0"] - x, 0.0, x - z["x1"])
    dy = max(z["y0"] - y, 0.0, y - z["y1"])
    if dx == 0.0 and dy == 0.0:
        return -min(x - z["x0"], z["x1"] - x, y - z["y0"], z["y1"] - y)
    return math.hypot(dx, dy)


def zone_cells(z, w, h, grow=GROW_M):
    """The stand-in's cells whose centre lies in the zone grown by `grow`."""
    out = set()
    for j in range(max(0, int((z["y0"] - grow) / fs.CELL) - 1), min(h, int((z["y1"] + grow) / fs.CELL) + 2)):
        for i in range(max(0, int((z["x0"] - grow) / fs.CELL) - 1), min(w, int((z["x1"] + grow) / fs.CELL) + 2)):
            if _zone_d(z, (i + 0.5) * fs.CELL, (j + 0.5) * fs.CELL) <= grow:
                out.add((i, j))
    return out


class KeepNav(hb.HeldNav):
    """`HeldNav` with the robot server's post-time disc rule and the
    bridge's zones (module docstring). `pose` is the world the robot server
    reads (the SLAM-like pose, as `PUT /world/hazards` reads it)."""

    def __init__(self, robot, pose):
        super().__init__(robot)
        self.pose = pose
        self.drawn = []              # [(x, y, r, until)] as the last post drew them
        self.zones = []
        self.suspended = set()
        self.posts = 0

    def set_hazards(self, spots, map_id=None):
        from robot.wedge_watch import drawn_r
        p = self.pose.get_pose()
        at = (p["x_m"], p["y_m"]) if p.get("usable") else None
        t = self.grid.sim_time
        self.hazard_spots = [dict(sp) for sp in spots]
        self.drawn = [(sp["x_m"], sp["y_m"], r, t + sp["ttl_s"]) for sp in spots
                      if (r := drawn_r(sp, at)) is not None]
        self.posts += 1
        return {"accepted": True}

    def set_zones(self, zones, frame_id=None):
        """The robot server's copy and the bridge's set: a zone arriving with
        the robot within LEAVE_M is left out (D4's fresh rule)."""
        self.zones = [dict(z) for z in zones]
        x, y = self.grid.x * fs.CELL, self.grid.y * fs.CELL
        self.suspended = {z["id"] for z in self.zones if _zone_d(z, x, y) < LEAVE_M}
        return {"accepted": True}

    def _zones_step(self):
        x, y = self.grid.x * fs.CELL, self.grid.y * fs.CELL
        for z in self.zones:
            d = _zone_d(z, x, y)
            if z["id"] in self.suspended:
                if d >= LEAVE_M:
                    self.suspended.discard(z["id"])
            elif d < -SUSPEND_DEPTH_M:
                self.suspended.add(z["id"])

    def _redraw_keepout(self):
        g = self.grid
        h, w = len(g.layout), len(g.layout[0])
        t = g.sim_time
        cells = set()
        for sx, sy, r, until in self.drawn:
            if until <= t:
                continue
            for j in range(max(0, int((sy - r) / fs.CELL) - 1), min(h, int((sy + r) / fs.CELL) + 2)):
                for i in range(max(0, int((sx - r) / fs.CELL) - 1), min(w, int((sx + r) / fs.CELL) + 2)):
                    if math.hypot((i + 0.5) * fs.CELL - sx, (j + 0.5) * fs.CELL - sy) <= r:
                        cells.add((i, j))
        self._zones_step()
        for z in self.zones:
            if z["id"] not in self.suspended:
                cells |= zone_cells(z, w, h)
        self.keepout = cells


class KeepPose(fs.SlamPose):
    """The SLAM-like pose naming a saved map (`frame_id`, as `RosWorld`'s
    pose does once slam is ready) and one session (`map_id`)."""

    def get_pose(self):
        p = super().get_pose()
        if p.get("usable"):
            p["frame_id"] = FRAME
            p["map_id"] = "slam-3230d"
        return p


def make_sink(store):
    def sink(frame_id, add=(), drop=(), **kw):
        return store.keep_held(frame_id, add=add, drop=drop, **kw)
    return sink


def reach_rooms(world, start, zones=()):
    """Rooms with a cell 4-connected to `start` on the grid of walls and tall
    things (low boards open), with `zones` drawn as the bridge draws them."""
    from collections import deque
    h, w = len(world.layout), len(world.layout[0])
    low = set(world.low_cells)
    blocked = {c for c in world.objects if c not in low}
    for z in zones:
        blocked |= zone_cells(z, w, h)
    seen, q = {start}, deque([start])
    while q:
        c = q.popleft()
        for n in ((c[0] + 1, c[1]), (c[0] - 1, c[1]), (c[0], c[1] + 1), (c[0], c[1] - 1)):
            if (n not in seen and 0 <= n[0] < w and 0 <= n[1] < h
                    and world.layout[n[1]][n[0]] in ".D" and n not in blocked):
                seen.add(n)
                q.append(n)
    return {world.room_at(*c) for c in seen} - {"unknown"}


def mission(a):
    """One survey. `a`: dict with house, start (x, y, heading), seed, lay
    (the start the boards were laid from; the start when absent), climb
    (None, True, False), keep (D on), store (a store directory or None),
    load (bool: the saved zones loaded at the start), saved (zones to judge
    episodes against: mission 1's), noise_m.
    `SIM_FLOOR_BAND=0` holds only for the survey (restored after, as 3.279
    did for felt_sweep: a leaked value fails the floor-band tests).
    """
    saved_band = os.environ.get("SIM_FLOOR_BAND")
    os.environ["SIM_FLOOR_BAND"] = "0"
    try:
        return _mission(a)
    finally:
        if saved_band is None:
            os.environ.pop("SIM_FLOOR_BAND", None)
        else:
            os.environ["SIM_FLOOR_BAND"] = saved_band


def _mission(a):
    from control.mission_runner import MissionRunner
    from control.nogo_store import NoGoStore
    from sim.maps import build_world
    house, seed = a["house"], a["seed"]
    x, y, heading = a["start"]
    lx, ly, lh = a.get("lay") or a["start"]
    world = build_world(house)
    world.x, world.y = lx, ly
    world.theta = math.radians(lh - 90)
    laid = fs.lay_boards(world, fs.BOARDS, f"{house}-{seed}")
    world.x, world.y = x, y
    world.theta = math.radians(heading - 90)
    climb = a.get("climb")
    climbable = set(laid[::2]) if climb is not None else set()
    low_steps = ({c: (hb.CLIMBABLE_M_S if c in climbable else math.inf) for c in laid}
                 if climb is not None else math.inf)
    robot = MockRobot(world, render=False, slip_low=False, low_steps=low_steps)
    holds, rooms, blocked_other = [], set(), [0.0]
    live = {"agent": None}
    step, translate = robot.step, world.translate
    now = {"calls": None}

    def translating(cells, solid=None):
        got = translate(cells, solid=solid)
        calls = now["calls"]
        if calls is not None:
            short = abs(got) < abs(cells) - 1e-12
            calls.append((world.x, world.y) if short and robot._held_by_low(cells) else short)
        return got

    def board(hx, hy):
        return min(laid, key=lambda c: math.hypot(c[0] + 0.5 - hx, c[1] + 0.5 - hy))

    def marked_at(t, at):
        agent = live["agent"]
        hz = getattr(agent, "hazards", None) if agent is not None else None
        if hz is None:
            return False
        bx, by = board(*at)
        cx, cy = (bx + 0.5) * fs.CELL, (by + 0.5) * fs.CELL
        return any(h[4] == "felt" and t - h[3] <= h[6] and math.hypot(h[1] - cx, h[2] - cy) <= hb.MARKED_M
                   for h in list(hz._items))

    def watched(dt):
        v = (robot._cmd_left_rad_s + robot._cmd_right_rad_s) / 2.0 * WHEEL_RADIUS_M
        t0, now["calls"] = world.sim_time, []
        sh0 = robot.step_hold_s
        try:
            out = step(dt)
        finally:
            calls, now["calls"] = now["calls"], None
        rooms.add(world.room_at(math.floor(world.x), math.floor(world.y)))
        counted = 0.0
        if calls and abs(v) >= hb.MIN_V_M_S:
            dt_i = dt / len(calls)
            for k, held in enumerate(calls):
                if isinstance(held, tuple):
                    t_i = t0 + (k + 1) * dt_i
                    holds.append((t_i, dt_i, held[0], held[1], marked_at(t_i, held)))
                    counted += dt_i
                elif held:
                    blocked_other[0] += dt_i
        extra = robot.step_hold_s - sh0 - counted
        if extra > 1e-9 and abs(v) >= hb.MIN_V_M_S:
            at = (world.x, world.y)
            holds.append((world.sim_time, extra, at[0], at[1], marked_at(world.sim_time, at)))
        return out
    world.translate = translating
    robot.step = watched
    pose = KeepPose(world, robot, noise_m=a.get("noise_m", 0.0), seed=seed)
    nav = KeepNav(robot, pose)
    runner = MissionRunner(robot, policy="explore", navigator=nav, world=pose, job="survey",
                           mission_time_limit_s=fs.MISSION_S, clock=lambda: world.sim_time,
                           idle=robot.pass_time, explore_felt="on", explore_held="on")
    agent = runner.agent
    live["agent"] = agent
    agent.held_keep = bool(a.get("keep"))
    store = NoGoStore(a["store"]) if a.get("store") else None
    if store is not None:
        agent.held_sink = make_sink(store)
    loaded = []
    if a.get("load") and store is not None:
        loaded = store.zones(FRAME)
        runner.nogo_sink = lambda f, z: nav.set_zones(z, f)
        runner.set_nogo(FRAME, loaded)
        nav.set_zones(runner.nogo_zones, FRAME)
    climbs = []
    if climb is not None:
        agent.climb_on = bool(climb)
        do_climb = agent._do_climb

        def recorded(item):
            x0, y0 = world.x, world.y
            out = do_climb(item)
            b = tuple(board(x0, y0))
            climbs.append({"t": round(world.sim_time, 2), "board": list(b), "climbable": b in climbable,
                           "mounted": any(b in m for m in robot._mounted),
                           "board_m": round(math.hypot((b[0] + 0.5 - x0), (b[1] + 0.5 - y0)) * fs.CELL, 3),
                           "crossed": agent._climbs[-1][3] if agent._climbs else None})
            return out
        agent._do_climb = recorded
    start_cell = (math.floor(x), math.floor(y))
    saved = a.get("saved") or []
    from world import nogo as nogo_mod
    rooms_truth = reach_rooms(world, start_cell)
    rooms_marked = reach_rooms(world, start_cell, saved) if saved else rooms_truth
    runner.start()
    ticks = 0
    while runner.tick() and ticks < hb.MAX_TICKS:
        ticks += 1
    eps = []                          # [start, end, board, marked, x, y (m)]
    for t, dt_i, hx, hy, marked in holds:
        if eps and t - dt_i - eps[-1][1] <= fs.EPISODE_GAP_S:
            eps[-1][1] = t
        else:
            eps.append([t - dt_i, t, board(hx, hy), marked, hx * fs.CELL, hy * fs.CELL])

    def saved_board(b):
        cx, cy = (b[0] + 0.5) * fs.CELL, (b[1] + 0.5) * fs.CELL
        return any(math.hypot((z["x0"] + z["x1"]) / 2 - cx, (z["y0"] + z["y1"]) / 2 - cy) <= hb.MARKED_M
                   for z in saved)
    # D2's grown zone: explore's growth (3.230.D amendment 1 named it
    # `nogo.HALF_WIDTH_M`, 0.12 m; since 3.278 `zone_grow_m` of the body, the same).
    from brain.explore import zone_grow_m
    grow = zone_grow_m(agent.body.footprint)
    in_saved = [e for e in eps if any(nogo_mod.inside(z, e[4], e[5], grow) for z in saved)]
    m = pose.get_map()
    free = sum(1 for c in m["cells"] if c == 0) * m["resolution_m"] ** 2 if m.get("usable") else 0.0
    events = list(agent.events)
    return {"house": house, "seed": seed, "start": list(a["start"]), "keep": bool(a.get("keep")),
            "load": bool(a.get("load")), "climb": climb, "noise_m": a.get("noise_m", 0.0),
            "free_m2": round(free, 2), "rooms": len(rooms - {"unknown"}),
            "goals_sent": agent.goals_sent, "goals_reached": len(agent.goals_reached),
            "episodes": [[round(e[0], 2), round(e[1] - e[0], 2), list(e[2]), bool(e[3]),
                          round(e[4], 3), round(e[5], 3)] for e in eps],
            "episode_s": round(sum(e[1] - e[0] for e in eps), 2),
            "hold_s": round(sum(h[1] for h in holds), 2),
            "returns": sum(1 for i, e in enumerate(eps) if any(e[2] == p[2] for p in eps[:i])),
            "marked_returns": sum(1 for e in eps if e[3]),
            "held_events": sum(1 for e in events if e["event"] == "felt" and e.get("cause") == "held"),
            "held_saved": agent.held_saved, "held_zones_dropped": agent.held_zones_dropped,
            "saved_after": store.zones(FRAME) if store is not None else [],
            "loaded": len(loaded),
            "in_saved_episodes": len(in_saved),
            "saved_board_hold_s": round(sum(e[1] - e[0] for e in eps if saved_board(e[2])), 2),
            "rooms_truth": sorted(rooms_truth), "rooms_cut": sorted(rooms_truth - rooms_marked),
            "climbs": climbs, "climbable": [list(c) for c in sorted(climbable)],
            "blocked_other_s": round(blocked_other[0], 2),
            "nav_posts": nav.posts,
            "truncated": ticks >= hb.MAX_TICKS, "sim_s": round(world.sim_time, 1)}


def arm_args(arm, keep, noise=False):
    out = []
    for house in fs.HOUSES:
        st = fs.starts(house, fs.STARTS, 0)
        for k, s in enumerate(st):
            a = {"house": house, "seed": k, "start": s, "keep": keep,
                 "climb": (True if arm == "c8" else None), "noise_m": fs.NOISE_M if noise else 0.0}
            if arm == "d2":
                a["next"] = st[(k + 1) % len(st)]
            out.append(a)
    return out


def d2_pair(a):
    """Mission 1 (D on, saving) then mission 2 from the next start, with the
    saved zones and without. The store lives in a temporary directory."""
    d = tempfile.mkdtemp(prefix="d3230-")
    try:
        m1 = mission(dict(a, keep=True, store=d))
        saved = m1["saved_after"]
        nxt = a["next"]
        two = dict(a, start=nxt, lay=a["start"], keep=True, saved=saved)
        with_ = mission(dict(two, store=d, load=True))
        # The "without" arm: the same mission, no zones loaded, nothing saved.
        without = mission(dict(two, store=None, load=False))
        # D1: what the file holds, read back; what explore and nav received.
        return {"m1": m1, "with": with_, "without": without}
    finally:
        shutil.rmtree(d, ignore_errors=True)


def verdict(rows):
    n = len(rows)
    eps = [e[1] for r in rows for e in r["episodes"]]
    return {"missions": n, "episodes": len(eps),
            "episode_s_total": round(sum(eps), 1),
            "episode_s_max": max(eps, default=None),
            "returns": sum(r["returns"] for r in rows),
            "marked_returns": sum(r["marked_returns"] for r in rows),
            "held_events": sum(r["held_events"] for r in rows),
            "blocked_other_s": round(sum(r["blocked_other_s"] for r in rows), 2),
            "free_m2_mean": round(sum(r["free_m2"] for r in rows) / n, 2),
            "rooms_mean": round(sum(r["rooms"] for r in rows) / n, 2),
            "goals_reached_mean": round(sum(r["goals_reached"] for r in rows) / n, 2),
            "truncated": sum(1 for r in rows if r["truncated"])}


def c8_verdict(rows):
    first, hard_returns = {}, 0
    for i, r in enumerate(rows):
        for c in r["climbs"]:
            first.setdefault((i, tuple(c["board"])), c)
        failed = {tuple(c["board"]): c["t"] for c in r["climbs"] if not c["climbable"] and not c["crossed"]}
        hard_returns += sum(1 for e in r["episodes"] if tuple(e[2]) in failed and e[0] > failed[tuple(e[2])] + 1.0)
    near = [c for c in first.values() if c["board_m"] <= 0.6]
    climbable = [c for c in near if c["climbable"]]
    return {"climbs": sum(len(r["climbs"]) for r in rows), "climbable_first": len(climbable),
            "climbable_crossed": sum(1 for c in climbable if c["mounted"]),
            "hard_first": sum(1 for c in near if not c["climbable"]),
            "hard_returns_after_failed_climb": hard_returns}


def d2_verdict(pairs):
    w = [p["with"] for p in pairs]
    wo = [p["without"] for p in pairs]
    m1 = [p["m1"] for p in pairs]
    sw, swo = sum(r["saved_board_hold_s"] for r in w), sum(r["saved_board_hold_s"] for r in wo)
    fw, fwo = sum(r["free_m2"] for r in w) / len(w), sum(r["free_m2"] for r in wo) / len(wo)
    return {"pairs": len(pairs),
            "m1_saved_mean": round(statistics.mean(len(r["saved_after"]) for r in m1), 2),
            "m1_saved_max": max(len(r["saved_after"]) for r in m1),
            "loaded_equals_saved": all(p["with"]["loaded"] == len(p["m1"]["saved_after"]) for p in pairs),
            "with_in_saved_episodes": sum(r["in_saved_episodes"] for r in w),
            "without_in_saved_episodes": sum(r["in_saved_episodes"] for r in wo),
            "with_saved_board_hold_s": round(sw, 2), "without_saved_board_hold_s": round(swo, 2),
            "hold_ratio": round(sw / swo, 3) if swo else None,
            "rooms_cut": sum(len(r["rooms_cut"]) for r in w),
            "with_free_m2_mean": round(fw, 2), "without_free_m2_mean": round(fwo, 2),
            "floor_ratio": round(fw / fwo, 3) if fwo else None,
            "with_rooms_mean": round(sum(r["rooms"] for r in w) / len(w), 2),
            "without_rooms_mean": round(sum(r["rooms"] for r in wo) / len(wo), 2),
            "with_blocked_other_s": round(sum(r["blocked_other_s"] for r in w), 2),
            "without_blocked_other_s": round(sum(r["blocked_other_s"] for r in wo), 2),
            "with_zones_dropped": sum(r["held_zones_dropped"] for r in w)}


if __name__ == "__main__":
    from concurrent.futures import ProcessPoolExecutor
    argv = sys.argv[1:]
    arm = argv.pop(0)
    keep, noise = True, False
    if argv[:1] == ["--keep"]:
        keep, argv = argv[1] == "on", argv[2:]
    if argv[:1] == ["--noise"]:
        noise, argv = True, argv[1:]
    out_path = argv[0] if argv else None
    work = arm_args(arm, keep, noise)
    with ProcessPoolExecutor(max(1, (os.cpu_count() or 2) // 2)) as ex:
        if arm == "d2":
            rows = list(ex.map(d2_pair, work))
            v = d2_verdict(rows)
        else:
            rows = list(ex.map(mission, work))
            v = verdict(rows)
            if arm == "c8":
                v["climb"] = c8_verdict(rows)
    print(json.dumps(v, indent=1))
    if out_path:
        with open(out_path, "w") as fh:
            json.dump({"verdict": v, "rows": rows}, fh, indent=1)
