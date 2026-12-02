# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/felt_sweep.py -- the instrument for 3.263
(`docs/plans/ros-alignment/3.263-felt-obstacle.md`): stuck with the wheels
slipping against a low thing, the hurdle felt, marked and worked around,
judged on ground truth.

The Rover, 2026-12-01: a balance board on shag carpet, under the lidar's
plane; a lidar-only stack (no floor band). Here:

* the body is `MockRobot(slip_low=True)`: a translation held by a low cell
  counts the commanded travel on the encoders (`slip_m`, `slip_s` are the
  truth, apart from anything explore reads);
* no floor band (`SIM_FLOOR_BAND=0`) and no camera hazards: nothing sees the
  boards until the body meets one;
* nav2 is `SlipNav`: it plans over what the lidar sees (a low cell is open
  floor to it) and explore's keepout discs, follows the path with the wheel
  loop's two calls (`vet_wheel_velocity()` then `advance()`, as nav2's twists
  reach the wheels through the safety layer), and judges its own progress by
  the wheels, as nav2's progress checker is fooled by slip (0.10 m in 15 s);
* the pose is `SlamPose`: the truth, riding the wheels' slip and snapping back
  every 5 cm of claimed travel (slam_toolbox's `minimum_travel_distance` over
  `odom->base_link`), plus Gaussian jitter in the noise arms.

The mission is `MissionRunner` (survey, `MISSION_S` of sim time) -> explore
-> `robot/safety.py` -> the body: the real path.
"""

import math
import os
import random
import sys
from collections import deque

from robot.safety import FOOTPRINT_WIDTH_M, SafetyController
from sim.grid_world import CELL_WALL, GridWorld
from sim.mock_robot import WHEEL_RADIUS_M, MockRobot
from sim.mock_world import MockWorld
from tests.footprint_sweep import PERIOD_S

CELL = 0.30
MISSION_S = 900.0
BOARD = "balance board"
BOARD_HEIGHT_M = 0.04
BOARDS = 6
HOUSES = ("scaled_house", "home_first_floor")
LEVEL_HOUSES = ("starter_house", "scaled_house", "home_first_floor", "complex_house")
STARTS = 12
LEVEL_STARTS = 4
KEEP_M = 1.0                 # no board within this of the start
EPISODE_GAP_S = 0.5          # pushes closer than this are one episode
FRESH_S = 120.0              # 3.263's FELT_FRESH_S, restated for the independent count
RESEND_RADIUS_M = 0.6        # frontier.RETRY_RADIUS_M, restated
MARK_HALF_M = 0.15           # hazards.HALF_M, restated
NOISE_M = 0.02
SNAP_M = 0.05


# ---------------- the house ----------------

def _reachable(layout, start, blocked):
    h, w = len(layout), len(layout[0])
    seen, q = {start}, deque([start])
    while q:
        x, y = q.popleft()
        for n in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
            if (n not in seen and 0 <= n[0] < w and 0 <= n[1] < h
                    and layout[n[1]][n[0]] in ".D" and n not in blocked):
                seen.add(n)
                q.append(n)
    return seen


def lay_boards(world: GridWorld, n: int, seed: str) -> list:
    """`n` boards on open floor (scatter's rule, `sim/maps` `scatter_low`):
    the cell and its eight neighbours plain floor with nothing on them, never
    within KEEP_M of the start, never cutting off floor it does not cover."""
    start = (world.robot_x, world.robot_y)
    objects = dict(world.objects)
    floor = _reachable(world.layout, start, set(objects))
    rng = random.Random(f"3263-boards-{seed}")
    cells = sorted(floor)
    rng.shuffle(cells)
    laid = []
    for cell in cells:
        if len(laid) == n:
            break
        if math.dist(cell, start) * CELL < KEEP_M:
            continue
        if any(not (0 <= cell[1] + j < len(world.layout) and 0 <= cell[0] + i < len(world.layout[0]))
               or world.layout[cell[1] + j][cell[0] + i] != "." or (cell[0] + i, cell[1] + j) in objects
               for i in (-1, 0, 1) for j in (-1, 0, 1)):
            continue
        if _reachable(world.layout, start, set(objects) | {cell}) != floor - {cell}:
            continue
        objects[cell] = BOARD
        floor = floor - {cell}
        laid.append(cell)
    heights = dict(world.object_heights or {})
    heights[BOARD] = BOARD_HEIGHT_M
    world.objects = objects
    world.object_heights = heights
    return laid


def starts(house: str, n: int, seed: int = 0) -> list:
    """`n` seeded (x, y, heading): free floor cells' centres, any of four
    headings."""
    from sim.maps import build_world
    world = build_world(house)
    rng = random.Random(f"3263-starts-{house}-{seed}")
    free = [(x, y) for y, row in enumerate(world.layout) for x, c in enumerate(row)
            if c == "." and (x, y) not in world.objects]
    return [(*(c + 0.5 for c in rng.choice(free)), rng.randrange(0, 360, 90)) for _ in range(n)]


# ---------------- the pose ----------------

class SlamPose(MockWorld):
    """MockWorld's pose as slam_toolbox's would read under slip: `odom ->
    base_link` (the wheels) rides on, `map -> odom` is corrected by a scan
    match every SNAP_M of claimed travel, so the pose leads the body by the
    slip since the last match. `noise_m`: Gaussian jitter on x and y."""

    def __init__(self, world, robot, noise_m=0.0, seed=0):
        super().__init__(world)
        self.robot = robot
        self.noise_m = noise_m
        self.rng = random.Random(f"3263-pose-{seed}")
        self._odo0 = 0.0
        self._slip0 = 0.0

    def get_pose(self):
        p = super().get_pose()
        odo = self.robot._path_m
        slip = self.robot.slip_fwd_m
        if odo - self._odo0 >= SNAP_M:
            self._odo0, self._slip0 = odo, slip
        lead = slip - self._slip0
        h = math.radians(p["heading_deg"])
        p["x_m"] += lead * math.sin(h)
        p["y_m"] -= lead * math.cos(h)
        if self.noise_m:
            p["x_m"] += self.rng.gauss(0.0, self.noise_m)
            p["y_m"] += self.rng.gauss(0.0, self.noise_m)
        return p


# ---------------- nav2 ----------------

class SlipNav:
    """nav2 in miniature, blind to low things and fooled by slip (above)."""

    STOP_CELLS = 0.4
    PROGRESS_M = 0.10            # nav2.yaml progress_checker required_movement_radius
    PROGRESS_S = 15.0            # ... movement_time_allowance
    MAX_POLLS = 120

    def __init__(self, robot):
        self.robot, self.grid = robot, robot.world
        self.goal = None
        self.calls = []
        self.safety = SafetyController(robot, 20.0)
        self.hazard_spots = []
        self.keepout = set()
        self.polls = 0
        self._progress = deque()     # (t, odometry path, heading)

    # -- the bridge's calls --

    def set_goal(self, x_m, y_m):
        self.calls.append(("set", round(x_m, 2), round(y_m, 2)))
        self.goal = {"state": "active", "x_m": x_m, "y_m": y_m}
        self.polls = 0
        self._progress.clear()
        return {"accepted": True}

    def cancel_goal(self):
        self.calls.append(("cancel",))
        if self.goal and self.goal["state"] == "active":
            self.goal["state"] = "canceled"
        self.robot.set_wheel_velocity(0.0, 0.0)
        return {"canceled": True}

    def set_hazards(self, spots, map_id=None):
        self.hazard_spots = [dict(sp) for sp in spots]
        return {"accepted": True}

    def _redraw_keepout(self):
        g = self.grid
        rx, ry = g.x * CELL, g.y * CELL
        live = [sp for sp in self.hazard_spots
                if math.hypot(sp["x_m"] - rx, sp["y_m"] - ry) > sp["r_m"]]
        h, w = len(g.layout), len(g.layout[0])
        self.keepout = {(i, j) for sp in live
                        for j in range(max(0, int((sp["y_m"] - sp["r_m"]) / CELL) - 1),
                                       min(h, int((sp["y_m"] + sp["r_m"]) / CELL) + 2))
                        for i in range(max(0, int((sp["x_m"] - sp["r_m"]) / CELL) - 1),
                                       min(w, int((sp["x_m"] + sp["r_m"]) / CELL) + 2))
                        if math.hypot((i + 0.5) * CELL - sp["x_m"], (j + 0.5) * CELL - sp["y_m"])
                        <= sp["r_m"]}

    def _blocked(self, cell):
        g = self.grid
        return (g._cell(*cell) == CELL_WALL or (cell in g.objects and cell not in g.low_cells)
                or cell in self.keepout)

    INFLATION_COST = 4.0         # a cell beside a wall or a tall thing costs this much more

    def _near_lethal(self, cell):
        g = self.grid
        # nav2's inflation layer inflates every lethal cell, a keepout's too.
        return any(g._cell(cell[0] + i, cell[1] + j) == CELL_WALL
                   or ((cell[0] + i, cell[1] + j) in g.objects
                       and (cell[0] + i, cell[1] + j) not in g.low_cells)
                   or (cell[0] + i, cell[1] + j) in self.keepout
                   for i in (-1, 0, 1) for j in (-1, 0, 1) if i or j)

    def _path(self, a, b):
        """Cheapest 4-connected path, a cell beside a wall dearer (nav2's
        inflation keeps its plans off the walls)."""
        import heapq
        cost, prev, q = {a: 0.0}, {a: None}, [(0.0, a)]
        while q:
            d, c = heapq.heappop(q)
            if c == b:
                out = []
                while c is not None:
                    out.append(c)
                    c = prev[c]
                return out[::-1]
            if d > cost[c]:
                continue
            for n in ((c[0] + 1, c[1]), (c[0] - 1, c[1]), (c[0], c[1] + 1), (c[0], c[1] - 1)):
                if self._blocked(n):
                    continue
                nd = d + 1.0 + (self.INFLATION_COST if n != b and self._near_lethal(n) else 0.0)
                if nd < cost.get(n, math.inf):
                    cost[n], prev[n] = nd, c
                    heapq.heappush(q, (nd, n))
        return None

    def _end(self, state):
        self.robot.set_wheel_velocity(0.0, 0.0)
        self.goal["state"] = state
        return {"goal": self.goal, "plan": []}

    def get_goal(self):
        self.calls.append(("get",))
        if not (self.goal and self.goal["state"] == "active"):
            return {"goal": self.goal, "plan": []}
        g = self.grid
        self._redraw_keepout()
        to = (math.floor(self.goal["x_m"] / CELL), math.floor(self.goal["y_m"] / CELL))
        plan = None if self._blocked(to) else self._path((g.robot_x, g.robot_y), to)
        if plan is None:
            self.robot.pass_time(1.0)
            return self._end("aborted")
        tx, ty = self.goal["x_m"] / CELL, self.goal["y_m"] / CELL
        for _ in range(int(1.0 / PERIOD_S)):
            if math.hypot(tx - g.x, ty - g.y) <= self.STOP_CELLS:
                return self._end("succeeded")
            here = (g.robot_x, g.robot_y)
            if here in plan:
                path = plan[plan.index(here):]
            else:
                path = self._path(here, to) or [to]
                plan = path
            wx, wy = path[min(2, len(path) - 1)]
            wx, wy = (tx, ty) if len(path) <= 2 else (wx + 0.5, wy + 0.5)
            err = (math.atan2(wy - g.y, wx - g.x) - g.theta + math.pi) % (2 * math.pi) - math.pi
            if abs(err) > math.radians(30):
                v, omega = 0.0, -math.copysign(1.0, err)
            else:
                v, omega = 0.2, -2.0 * err
            half = omega * 0.172 / 2.0
            left, right, _reason = self.safety.vet_wheel_velocity((v - half) / WHEEL_RADIUS_M,
                                                                  (v + half) / WHEEL_RADIUS_M)
            self.robot.set_wheel_velocity(left, right)
            self.robot.advance(PERIOD_S)
        self.robot.set_wheel_velocity(0.0, 0.0)
        self.polls += 1
        # nav2's progress checker: by the robot's pose in `map`, which under
        # slip rides the wheels -- the wheels' own path and turn stand in.
        odo = self.robot.get_odometry()
        t = g.sim_time
        self._progress.append((t, odo["distance_m"], odo["heading_deg"]))
        while self._progress and t - self._progress[0][0] > self.PROGRESS_S:
            self._progress.popleft()
        t0, d0, _h0 = self._progress[0]
        if t - t0 >= self.PROGRESS_S - 1e-6 and odo["distance_m"] - d0 < self.PROGRESS_M:
            return self._end("aborted")
        if self.polls >= self.MAX_POLLS:
            return self._end("aborted")
        return {"goal": self.goal, "plan": []}


# ---------------- one mission ----------------

def _episodes(pushes):
    """[(start, end, slip_m)] from (t, dt, slip_m) samples."""
    out = []
    for t, dt, m in pushes:
        if out and t - dt - out[-1][1] <= EPISODE_GAP_S:
            out[-1][1] = t
            out[-1][2] += m
        else:
            out.append([t - dt, t, m])
    return out


def mission(args):
    """One survey. args: (house, x, y, heading, felt, boards, noise, seed).
    `SIM_FLOOR_BAND=0` holds only for the survey: 3.279 restores it, because
    a leaked value failed 13 floor-band tests that ran after this one."""
    saved = os.environ.get("SIM_FLOOR_BAND")
    os.environ["SIM_FLOOR_BAND"] = "0"
    try:
        return _mission(args)
    finally:
        if saved is None:
            os.environ.pop("SIM_FLOOR_BAND", None)
        else:
            os.environ["SIM_FLOOR_BAND"] = saved


def _mission(args):
    house, x, y, heading, felt, boards, noise, seed = args
    from control.mission_runner import MissionRunner
    from sim.maps import build_world
    world = build_world(house)
    world.x, world.y = x, y
    world.theta = math.radians(heading - 90)
    laid = lay_boards(world, BOARDS, f"{house}-{seed}") if boards else []
    scale = (1.03, 0.97) if noise else (1.0, 1.0)
    robot = MockRobot(world, render=False, slip_low=True, encoder_scale=scale)
    pushes, blocked_tall = [], [0.0]
    rooms = set()
    step = robot.step

    def watched(dt):
        s0, m0 = robot.slip_s, robot.slip_m
        out = step(dt)
        rooms.add(world.room_at(math.floor(world.x), math.floor(world.y)))
        if robot.slip_s > s0:
            pushes.append((world.sim_time, dt, robot.slip_m - m0))
        elif out.get("blocked"):
            blocked_tall[0] += dt
        return out
    robot.step = watched
    nav = SlipNav(robot)
    pose = SlamPose(world, robot, noise_m=NOISE_M if noise else 0.0, seed=seed)
    runner = MissionRunner(robot, policy="explore", navigator=nav, world=pose, job="survey",
                           mission_time_limit_s=MISSION_S, clock=lambda: world.sim_time,
                           idle=robot.pass_time, explore_felt="on" if felt else "off")
    runner.start()
    ticks = 0
    while runner.tick() and ticks < 20000:
        ticks += 1
    agent = runner.agent
    events = list(agent.events)
    m = pose.get_map()
    free = sum(1 for c in m["cells"] if c == 0) * m["resolution_m"] ** 2 if m.get("usable") else 0.0
    eps = _episodes(pushes)
    felt_t = [e["t"] for e in events if e["event"] == "felt"]
    latencies = []
    for a, b, _m in eps:
        hits = [t for t in felt_t if a - 0.01 <= t <= b + 1.5]
        if hits:
            latencies.append(round(hits[0] - a, 2))
    return {"house": house, "x": x, "y": y, "heading": heading, "felt": felt, "boards": len(laid),
            "noise": noise, "seed": seed, "outcome": runner.status().get("outcome"),
            "free_m2": round(free, 2), "rooms": len(rooms - {"unknown"}),
            "goals_sent": agent.goals_sent, "goals_reached": len(agent.goals_reached),
            "escapes": agent.escapes,
            "felt_events": len(felt_t), "felt_marks": getattr(agent, "felt_marks", 0),
            "resends_refused": getattr(agent, "felt_resends_refused", 0),
            "push_s": round(sum(b - a for a, b, _ in eps), 2),
            "episodes": [[round(a, 2), round(b - a, 2), round(m_, 3)] for a, b, m_ in eps],
            "latencies": latencies,
            "resends": resends(events), "crossings": crossings(events),
            "blocked_tall_s": round(blocked_tall[0], 2),
            "sim_s": round(world.sim_time, 1), "ticks": ticks}


# ---------------- the independent counts (criterion 2) ----------------

def _seg_hits_box(a, b, c, half, grow, step_m=0.01):
    """The segment a-b passes within `grow` of the square of half `half`
    at c: sampled every step_m (not brain/felt.py's clip)."""
    n = max(1, int(math.hypot(b[0] - a[0], b[1] - a[1]) / step_m))
    for k in range(n + 1):
        px = a[0] + (b[0] - a[0]) * k / n
        py = a[1] + (b[1] - a[1]) * k / n
        dx = max(abs(px - c[0]) - half, 0.0)
        dy = max(abs(py - c[1]) - half, 0.0)
        if math.hypot(dx, dy) <= grow:
            return True
    return False


def _felt_goals(events):
    """[(t, goal, mark)] for each goal that ended felt: a felt event during a
    goal, then that tick's goal_ended."""
    out, mark = [], None
    for e in events:
        if e["event"] == "felt" and e.get("during") == "goal":
            mark = (e["t"], (e["x_m"], e["y_m"]))
        elif e["event"] == "goal_ended" and mark is not None:
            if abs(e["t"] - mark[0]) < 1e-6:
                out.append((mark[0], tuple(e["goal"]), mark[1]))
            mark = None
    return out


def resends(events):
    """Criterion 2: goals sent within RESEND_RADIUS_M of a goal that ended
    felt, within FRESH_S of its mark, straight across it (grown by the
    chassis' half-width) from the robot's pose at the send."""
    fg = _felt_goals(events)
    n = 0
    for e in events:
        if e["event"] != "goal_sent" or "pose" not in e:
            continue
        here, goal = tuple(e["pose"][:2]), tuple(e["goal"])
        for t, g, mark in fg:
            if (0 <= e["t"] - t < FRESH_S and math.dist(goal, g) <= RESEND_RADIUS_M
                    and _seg_hits_box(here, goal, mark, MARK_HALF_M, FOOTPRINT_WIDTH_M / 2)):
                n += 1
                break
    return n


def crossings(events):
    """Recorded, no bar: goals sent whose straight segment crosses any felt
    mark made in the last FRESH_S (nav2 and the reach plan around those)."""
    marks = [(e["t"], (e["x_m"], e["y_m"])) for e in events if e["event"] == "felt"]
    n = 0
    for e in events:
        if e["event"] != "goal_sent" or "pose" not in e:
            continue
        here, goal = tuple(e["pose"][:2]), tuple(e["goal"])
        if any(0 <= e["t"] - t < FRESH_S and _seg_hits_box(here, goal, m, MARK_HALF_M, 0.0)
               for t, m in marks):
            n += 1
    return n


# ---------------- the arms ----------------

def paired_args(n=STARTS, seed=0):
    out = []
    for house in HOUSES:
        for k, (x, y, h) in enumerate(starts(house, n, seed)):
            for felt in (False, True):
                out.append((house, x, y, h, felt, True, False, k))
    return out


def level_args(n=LEVEL_STARTS, seed=1):
    return [(house, x, y, h, True, False, True, k)
            for house in LEVEL_HOUSES for k, (x, y, h) in enumerate(starts(house, n, seed))]


def verdict(rows):
    out = {}
    for felt in (False, True):
        rs = [r for r in rows if r["felt"] == felt and r["boards"]]
        if not rs:
            continue
        eps = [e for r in rs for e in r["episodes"]]
        lats = sorted(l for r in rs for l in r["latencies"])
        out["felt" if felt else "today"] = {
            "missions": len(rs),
            "free_m2_mean": round(sum(r["free_m2"] for r in rs) / len(rs), 2),
            "rooms_mean": round(sum(r["rooms"] for r in rs) / len(rs), 2),
            "goals_reached_mean": round(sum(r["goals_reached"] for r in rs) / len(rs), 2),
            "push_s_total": round(sum(r["push_s"] for r in rs), 1),
            "episodes": len(eps),
            "episode_s_max": max((e[1] for e in eps), default=0.0),
            "episode_slip_m_max": max((e[2] for e in eps), default=0.0),
            "latency_median": lats[len(lats) // 2] if lats else None,
            "latencies": len(lats),
            "felt_marks_mean": round(sum(r["felt_marks"] for r in rs) / len(rs), 2),
            "escapes_mean": round(sum(r["escapes"] for r in rs) / len(rs), 2),
            "resends": sum(r["resends"] for r in rs),
            "crossings": sum(r["crossings"] for r in rs),
            "resends_refused": sum(r["resends_refused"] for r in rs),
            "blocked_tall_s": round(sum(r["blocked_tall_s"] for r in rs), 1)}
    level = [r for r in rows if not r["boards"]]
    if level:
        out["level"] = {"missions": len(level), "felt_events": sum(r["felt_events"] for r in level),
                        "robot_s": round(sum(r["sim_s"] for r in level), 0)}
    return out


def run(args_list, workers=None):
    from concurrent.futures import ProcessPoolExecutor
    workers = workers or max(1, (os.cpu_count() or 2) // 2)
    with ProcessPoolExecutor(workers) as ex:
        return list(ex.map(mission, args_list))


if __name__ == "__main__":
    import json
    which = sys.argv[1] if len(sys.argv) > 1 else "paired"
    out_path = sys.argv[2] if len(sys.argv) > 2 else None
    rows = run(paired_args() if which == "paired" else level_args())
    v = verdict(rows)
    print(json.dumps(v, indent=1))
    if out_path:
        with open(out_path, "w") as fh:
            json.dump({"verdict": v, "rows": rows}, fh, indent=1)
