# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
evaluations/reverse-refused-376/sweep.py -- 3.376.A's in-process harness
(`docs/plans/ros-alignment/3.376-reverse-refused.md`).

    python evaluations/reverse-refused-376/sweep.py <out.json> [runs] [workers]

The Rover's commonest stall, reversing refused, through the real path:
`MissionRunner` -> explore -> the brain's `robot/safety.py` -> the robot
server's `robot/safety.py` -> the body. Nothing under test is changed.

* The body is `MockRobot` reporting the Rover's lidar self box (3.218), so
  astern is unseen and a reverse has room only from the retrace track
  (3.224) and covered floor (3.248), as on the Rover.
* nav2 is `tests/dock_sweep.py`'s `InflatedNav` (`tests/drop_sweep.py`'s
  `VettedNav` planning with a cell of clearance, as nav2's inflation; every
  twist through the server's `vet_wheel_velocity()` at 20 Hz, its veto run
  reported as `vetoed`, rule 3.260.D) plus Humble's default recovery tree: FollowPath
  fails once its forward twist has been clamped `FAIL_TOL_S`; the inner
  recovery clears the local costmap and retries; a second failure runs the
  next of the round robin (clear both, Spin, Wait, BackUp); six round-robin
  recoveries and the goal aborts. Clearing a costmap does nothing here (the
  stand-in plans on the true floor).
* The brain's moves reach the body only through the server's
  `check_and_execute` (`tests/tight_home_sweep.py`'s `ServerBody`), with
  today's rule: the brain hands `astern_occluded` and `retrace` reverses on,
  and the server lets a REVERSE line up first (`line_up_for`, `legs_for`).

The retrace track times itself on the wall clock (`time.monotonic()`), and
in process the simulator runs about 15 times faster than real time, so the
track's 120 s window spans more simulated driving than on the Rover. A
wall-clock gap over `GAP_S` between two samples would drop the track, which
would be the harness's doing: every run counts its drops by reason
(`track_drops`), and a result is read only with none (review).

3.376.B (`python ... sweep.py <out.json> [runs] [workers] [arm]`, arm
`today`, `C` or `B2`) adds two honesty fixes and its arms:
* The mast's shadow: every beam from 134 to 180 degrees either side returns
  the mast at its recorded median range (3.218's 40 scans; the partly hit
  bins count as mast). Step A's body reported the box but its scan saw
  everything astern.
* The retrace track and the legs' budget run on simulated time
  (`SafetyController.track_clock`, `legs_clock`), so the track's windows
  mean simulated seconds; step A ran them on the wall clock.
* `today`: 3.248.C held off in process (`RetraceTrack.seen_on` False; a
  refusal with no room reads `astern_occluded`, as on dev). `C`: as built. `B2`: `today`
  with nav2's round robin reordered so BackUp comes before Spin.
* Each step that moves the body backwards keeps its own true gap, and a
  contact is counted by kind (a lidar-plane solid, or a small thing below
  the plane). In `C`, every 10th reverse probe maps the seen cells to the
  world and counts any centre inside a cell the lidar's plane holds solid.

Every reverse is logged: nav2's BackUp twists one by one and as episodes,
explore's REVERSE verbs, each with the room the server read, the ground
truth free travel straight back (`tests/footprint_sweep.py`'s `truth`,
capped at 75 cm) and the turn in the 10 s before it.
"""

import json
import math
import random
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

HOUSE = "complex_house"
RUNS = 40
LIMIT_S = 300.0
TICK_CAP = 5000
CELL = 0.30

# Humble's nav2 defaults and service/slam/src/picar_bringup/config/nav2.yaml.
FAIL_TOL_S = 0.3          # controller_server failure_tolerance
SPIN_RAD = 1.57           # the default tree's Spin spin_dist
SPIN_W = 1.0              # behavior_server max_rotational_vel
WAIT_S = 5.0              # the default tree's Wait
BACKUP_M = 0.30           # the default tree's BackUp backup_dist
BACKUP_V = 0.05           # ... backup_speed
ALLOW_S = 10.0            # a behaviour's time_allowance
OUTER_RETRIES = 6         # NavigateRecovery number_of_retries
PROGRESS_M, PROGRESS_S = 0.10, 15.0   # SimpleProgressChecker
ROUND_ROBIN = ("clear", "spin", "wait", "backup")
TURN_WINDOW_S = 10.0
TURN_BAR_DEG = 10.0
FREE_BAR_CM = 20.0
STALL_CLOSED_M = 0.05
ARMS = ("today", "C", "B2")
ROUND_ROBIN_B2 = ("clear", "backup", "spin", "wait")
SEEN_CHECK_EVERY = 10     # C: every 10th reverse probe checks the seen cells
FREE_C1_CM = 30.0         # B's criterion 1: the 10 cm travel plus the 20 cm bar
SELFHITS = ROOT / "evaluations" / "lidar-self-box-3218" / "selfhits-20261126.json"


def mast_bins() -> dict:
    """3.218's recorded mast returns, bearing (whole degrees, -180..179) ->
    median range in m: every bin from 134 to 180 degrees either side, the
    partly hit ones included (they count as mast)."""
    rec = json.loads(SELFHITS.read_text())["under_30cm"]
    out = {}
    for k, v in rec.items():
        b = int(k)
        if abs(b) >= 134 and abs(b) <= 180:
            out[b] = v["median_cm"] / 100.0
    # Any bin in the arc with no record (none today) is mast at the nearest's range.
    for b in list(range(134, 180)) + list(range(-180, -133)):
        if b not in out:
            near = min(out, key=lambda k: min(abs(k - b), 360 - abs(k - b)))
            out[b] = out[near]
    return out


def shadowed_rover_class():
    """`tests/tight_home_sweep.py`'s Rover body with the mast in its scan."""
    from tests.tight_home_sweep import rover_mock_class
    base = rover_mock_class()
    bins = mast_bins()

    class ShadowedRover(base):
        def get_scan(self, max_range_m=None):
            scan = super().get_scan(max_range_m)
            if not scan.get("usable"):
                return scan
            a0, inc = scan["angle_min_deg"], scan["angle_increment_deg"]
            ranges = list(scan["ranges_m"])
            for i in range(len(ranges)):
                b = int(round((a0 + i * inc + 180.0) % 360.0 - 180.0))
                b = -180 if b == 180 else b
                if b in bins:
                    ranges[i] = bins[b]
            return {**scan, "ranges_m": ranges}

    return ShadowedRover


def set_arm(arm, clock):
    """Put the arm in place for this process: the clocks, and 3.248.C held
    off for `today` and `B2`."""
    from robot.retrace import RetraceTrack
    from robot.safety import SafetyController
    if arm not in ARMS:
        raise ValueError(f"arm {arm!r}: one of {ARMS}")
    SafetyController.track_clock = staticmethod(clock)
    SafetyController.legs_clock = staticmethod(clock)
    if arm != "C":
        RetraceTrack.seen_on = False
        SafetyController._retrace_driven = lambda self: False


def kind_gaps(grid):
    """True gaps in cm at the world's pose: (to walls and lidar-plane solids,
    to things below the plane)."""
    from sim import renderer
    from tests.footprint_sweep import chassis, gap, square
    A = chassis(grid.x, grid.y, grid.theta)
    plane, low = math.inf, math.inf
    lidar = grid.lidar_solid_cells
    for cy in range(int(grid.y) - 3, int(grid.y) + 4):
        for cx in range(int(grid.x) - 3, int(grid.x) + 4):
            wall = renderer._cell_at(grid.layout, cx, cy) == "#"
            if wall or (cx, cy) in lidar:
                plane = min(plane, gap(A, square(cx, cy)) * CELL * 100)
            elif (cx, cy) in grid.solid_cells:
                low = min(low, gap(A, square(cx, cy)) * CELL * 100)
    return plane, low


def seen_violations(safety, grid) -> tuple:
    """(cells checked, centres inside a lidar-plane solid or wall): the
    server's seen cells mapped to the world through the track's newest pose
    and the body's true pose now."""
    from sim import renderer
    track = safety._retrace
    if track is None:
        return 0, 0
    pose = track.newest_pose()
    if pose is None:
        return 0, 0
    _, px, py, h = pose
    phi = grid.theta - math.radians(h)
    c, s_ = math.cos(phi), math.sin(phi)
    lidar = grid.lidar_solid_cells
    n = bad = 0
    for cx, cy in track.seen_cells(safety.track_clock()):
        dx, dy = cx - px * 100.0, cy - py * 100.0
        wx = grid.x + (c * dx - s_ * dy) / (CELL * 100)
        wy = grid.y + (s_ * dx + c * dy) / (CELL * 100)
        n += 1
        i, j = math.floor(wx), math.floor(wy)
        if renderer._cell_at(grid.layout, i, j) == "#" or (i, j) in lidar:
            bad += 1
    return n, bad


def astern_tag(reason) -> bool:
    r = str(reason or "")
    return "retrace" in r or "astern_occluded" in r


def recovery_nav_class():
    from tests.dock_sweep import inflated_nav_class
    from tests.drop_sweep import PERIOD_S
    from sim.mock_robot import WHEEL_RADIUS_M
    base = inflated_nav_class()

    class RecoveryNav(base):
        """VettedNav with nav2's recovery tree (module docstring)."""

        round_robin = ROUND_ROBIN

        def __init__(self, robot, probe):
            super().__init__(robot, veto_rule="3.260.D")
            self.probe = probe            # callable: the reverse context now
            self.twists = []              # every BackUp twist: (refused, astern-tagged, reason)
            self.episodes = []            # every BackUp episode
            self.recoveries = []          # (kind, ok)
            self.goals = []
            self._reset()

        def _reset(self):
            self.phase, self.blocked_s, self.inner_used = None, 0.0, False
            self.outer, self.rr = 0, 0
            self.ph = {}
            self.follow_t0 = None

        def _close_goal(self, how):
            if self.goals and self.goals[-1]["end"] is None:
                g = self.goals[-1]
                tx, ty = g["goal"]
                d0 = g["d0"]
                d1 = math.hypot(tx - self.grid.x * CELL, ty - self.grid.y * CELL)
                g.update(end=how, closed_m=round(d0 - d1, 3), end_t=round(self.grid.sim_time, 2))
            if self.phase == "backup":
                self._end_backup("goal " + how)

        def set_goal(self, x_m, y_m):
            reply = super().set_goal(x_m, y_m)
            if reply.get("accepted"):
                # Only once the new goal took its place (review), as VettedNav.
                self._close_goal("replaced")
                self._reset()
                d0 = math.hypot(x_m - self.grid.x * CELL, y_m - self.grid.y * CELL)
                self.goals.append({"goal": (x_m, y_m), "d0": round(d0, 3), "end": None,
                                   "sent_t": round(self.grid.sim_time, 2), "backups": 0})
            return reply

        def cancel_goal(self):
            self._close_goal("canceled")
            self._reset()
            return super().cancel_goal()

        def _twist(self, v, omega):
            half = omega * 0.172 / 2.0
            left, right, reason = self.safety.vet_wheel_velocity((v - half) / WHEEL_RADIUS_M,
                                                                 (v + half) / WHEEL_RADIUS_M)
            if reason:
                self._note_refusal(reason, left, right)
            self.robot.set_wheel_velocity(left, right)
            self.robot.advance(PERIOD_S)
            v_out = (left + right) / 2.0 * WHEEL_RADIUS_M
            return v_out, (right - left) * WHEEL_RADIUS_M / 0.172, reason

        def _fail_follow(self):
            """FollowPath failed: the inner clear first, then the round robin.
            A retried FollowPath is a new controller action, with a fresh
            progress checker (review)."""
            self.blocked_s = 0.0
            self.follow_t0 = None
            if not self.inner_used:
                self.inner_used = True            # ClearLocalCostmap, then FollowPath again
                return
            self.inner_used = False
            if self.outer >= OUTER_RETRIES:
                self._abort()
                return
            self.outer += 1
            self._start(self.round_robin[self.rr % len(self.round_robin)])
            self.rr += 1

        def _abort(self):
            self.goal["state"] = "aborted"
            self._close_goal("aborted")
            self._goal_over("aborted")

        def _start(self, kind):
            g = self.grid
            self.phase = kind
            self.ph = {"t0": g.sim_time, "x0": g.x, "y0": g.y, "turned": 0.0, "stuck_s": 0.0}
            if kind == "clear":
                self._finish(True)
            elif kind == "backup":
                ctx = self.probe()
                self.ph["ep"] = {"t": round(g.sim_time, 2), "twists": 0, "refused": 0,
                                 "astern_refused": 0, "reasons": {}, **ctx}
                if self.goals:
                    self.goals[-1]["backups"] += 1

        def _finish(self, ok):
            self.recoveries.append((self.phase, ok))
            if self.phase == "backup":
                self._end_backup("done" if ok else "timeout")
            self.phase = None
            self.follow_t0 = None
            if not ok:
                # RoundRobin: a failed child hands on to the next at once.
                if self.outer >= OUTER_RETRIES:
                    self._abort()
                    return
                self.outer += 1
                self._start(self.round_robin[self.rr % len(self.round_robin)])
                self.rr += 1

        def _end_backup(self, how):
            ep = self.ph.get("ep")
            if ep is None:
                return
            g = self.grid
            ep["moved_cm"] = round(math.hypot(g.x - self.ph["x0"], g.y - self.ph["y0"]) * CELL * 100, 2)
            ep["end"] = how
            ep["dur_s"] = round(g.sim_time - self.ph["t0"], 2)
            self.episodes.append(ep)
            self.ph["ep"] = None

        def _recovery_period(self):
            g, ph = self.grid, self.ph
            el = g.sim_time - ph["t0"]
            if self.phase == "wait":
                self.robot.set_wheel_velocity(0.0, 0.0)
                self.robot.advance(PERIOD_S)
                if el >= WAIT_S:
                    self._finish(True)
                return
            if self.phase == "spin":
                _, w, _ = self._twist(0.0, SPIN_W)
                ph["turned"] += abs(w) * PERIOD_S
                ph["stuck_s"] = ph["stuck_s"] + PERIOD_S if abs(w) < 1e-6 else 0.0
                if ph["turned"] >= SPIN_RAD:
                    self._finish(True)
                elif ph["stuck_s"] >= FAIL_TOL_S or el >= ALLOW_S:
                    self._finish(False)               # Spin's own collision check, as a stall
                return
            if self.phase == "backup":
                v, _, reason = self._twist(-BACKUP_V, 0.0)
                ep = ph["ep"]
                refused = abs(v) < 1e-9
                tagged = refused and astern_tag(reason)
                ep["twists"] += 1
                ep["refused"] += refused
                ep["astern_refused"] += tagged
                if refused:
                    key = str(reason).split("(", 1)[-1].rstrip(")") if reason else "none"
                    ep["reasons"][key] = ep["reasons"].get(key, 0) + 1
                self.twists.append((refused, tagged))
                moved = math.hypot(g.x - ph["x0"], g.y - ph["y0"]) * CELL
                if moved >= BACKUP_M:
                    self._finish(True)
                elif el >= ALLOW_S:
                    self._finish(False)

        def get_goal(self):
            if (held := self._end_poll()) is not None:
                return held                   # 3.327: the end thread drives nothing (review)
            self.calls.append(("get",))
            if not (self.goal and self.goal["state"] == "active"):
                return {"goal": self.goal, "plan": []}
            g = self.grid
            to = (math.floor(self.goal["x_m"] / CELL), math.floor(self.goal["y_m"] / CELL))
            path = (None if to in g.objects or self._covered(to)
                    else self._path((g.robot_x, g.robot_y), to))
            if path is None:
                self.robot.pass_time(1.0)
                self._abort()
                return {"goal": self.goal, "plan": []}
            tx, ty = self.goal["x_m"] / CELL, self.goal["y_m"] / CELL
            for _ in range(int(round(1.0 / PERIOD_S))):
                if self.goal["state"] != "active":
                    break
                if self.phase is not None:
                    self._recovery_period()
                    continue
                if math.hypot(tx - g.x, ty - g.y) <= self.STOP_CELLS:
                    self.robot.set_wheel_velocity(0.0, 0.0)
                    self.goal["state"] = "succeeded"
                    self._close_goal("succeeded")
                    self._goal_over("succeeded")
                    break
                if self.follow_t0 is None:
                    self.follow_t0 = (g.sim_time, g.x, g.y)
                elif g.sim_time - self.follow_t0[0] >= PROGRESS_S:
                    if math.hypot(g.x - self.follow_t0[1], g.y - self.follow_t0[2]) * CELL < PROGRESS_M:
                        self.follow_t0 = None
                        self._fail_follow()
                        continue
                    self.follow_t0 = (g.sim_time, g.x, g.y)
                p = self._path((g.robot_x, g.robot_y), to) or [to]
                wx, wy = p[min(2, len(p) - 1)]
                wx, wy = (tx, ty) if len(p) <= 2 else (wx + 0.5, wy + 0.5)
                err = (math.atan2(wy - g.y, wx - g.x) - g.theta + math.pi) % (2 * math.pi) - math.pi
                if abs(err) > math.radians(30):
                    v, omega = 0.0, -math.copysign(1.0, err)
                else:
                    v, omega = 0.2, -2.0 * err
                v_out, w_out, reason = self._twist(v, omega)
                held = (v > 0 and v_out <= 1e-9) or (v == 0 and abs(w_out) < 1e-9)
                self.blocked_s = self.blocked_s + PERIOD_S if held else 0.0
                if self.blocked_s >= FAIL_TOL_S:
                    self._fail_follow()
            self.robot.set_wheel_velocity(0.0, 0.0)
            self.polls += 1
            if self.polls >= 300 and self.goal["state"] == "active":
                self._abort()
            reply = {"goal": self.goal, "plan": []}
            if self.goal["state"] == "active":
                snap = self.veto.snapshot(g.sim_time)
                if snap is not None:
                    reply["vetoed"] = snap
            return reply

    return RecoveryNav


def starts(n, seed=0):
    """`n` seeded (x, y, heading, target): free floor cell centres with
    nothing inside the chassis' circumscribed circle, and a target the
    house holds, in turn."""
    from sim.maps import build_world
    from tests.tight_home_sweep import can_spin
    w = build_world(HOUSE)
    rng = random.Random(f"reverse-refused-376-{seed}")
    targets = sorted(set(w.objects.values()))
    free = [(x, y) for y, row in enumerate(w.layout) for x, c in enumerate(row)
            if c == "." and (x, y) not in w.objects]
    out, seen = [], set()
    while len(out) < n:
        if len(seen) >= len(free):
            raise ValueError(f"{HOUSE} has fewer than {n} start cells")
        c = rng.choice(free)
        if c in seen:
            continue
        seen.add(c)
        w.x, w.y = c[0] + 0.5, c[1] + 0.5
        if not can_spin(w):
            continue
        out.append((c[0] + 0.5, c[1] + 0.5, rng.randrange(0, 360, 90), targets[len(out) % len(targets)]))
    return out


def _quiet():
    import logging
    logging.disable(logging.WARNING)


def run_one(args):
    """One run (`(seed, start[, arm])`). The arm's class patches are undone
    afterwards, so a test process that runs one is left as it was."""
    from robot.retrace import RetraceTrack
    from robot.safety import SafetyController
    saved = [(SafetyController, k, SafetyController.__dict__[k])
             for k in ("track_clock", "legs_clock", "_retrace_driven")]
    saved.append((RetraceTrack, "seen_on", RetraceTrack.__dict__["seen_on"]))
    try:
        return _run_one(args)
    finally:
        for cls, k, v in saved:
            setattr(cls, k, v)


def _run_one(args):
    from control.mission_runner import MissionRunner
    from robot.safety import SafetyViolation
    from sim.maps import build_world
    from sim.mock_world import MockWorld
    from tests.footprint_sweep import truth
    from tests.tight_home_sweep import ServerBody
    seed, (x, y, heading, target) = args[:2]
    arm = args[2] if len(args) > 2 else "today"
    grid = build_world(HOUSE)
    grid.x, grid.y = x, y
    grid.theta = math.radians(heading - 90)
    set_arm(arm, lambda: grid.sim_time)
    robot = shadowed_rover_class()(grid, render=False, exact_verbs=True)
    headings = []                                   # (t, theta)
    state = {"metres": 0.0, "last": (grid.x, grid.y), "min_gap_cm": math.inf,
             "drops": {}, "drops_seen": 0, "rev_min_gap_cm": math.inf,
             "rev_steps": 0, "contacts": {"plane": 0, "low": 0},
             "rev_contacts": {"plane": 0, "low": 0}, "probes": 0,
             "seen_checked": 0, "seen_bad": 0}

    def turned_deg(window=TURN_WINDOW_S):
        t = grid.sim_time
        hs = [h for h in headings if t - h[0] <= window]
        tot = 0.0
        for (t0, a), (t1, b) in zip(hs, hs[1:]):
            tot += abs((b - a + math.pi) % (2 * math.pi) - math.pi)
        return math.degrees(tot)

    nav = None

    def probe():
        room, source = nav.safety.reverse_clearance()
        out = {"room_cm": None if room is None else round(room, 2), "source": source,
               "true_free_cm": round(truth(grid, -1)[0], 1),
               "turned_10s_deg": round(turned_deg(), 1)}
        state["probes"] += 1
        if arm == "today":
            # B3's reach: a line-up turn the server could make for nav2's reverse.
            try:
                out["line_up_deg"] = nav.safety._line_up_turn(20.0)
            except Exception:  # noqa: BLE001 -- a diagnosis
                out["line_up_deg"] = None
        if arm == "C" and state["probes"] % SEEN_CHECK_EVERY == 0:
            n, bad = seen_violations(nav.safety, grid)
            state["seen_checked"] += n
            state["seen_bad"] += bad
        return out

    nav_cls = recovery_nav_class()
    if arm == "B2":
        nav_cls.round_robin = ROUND_ROBIN_B2
    nav = nav_cls(robot, probe)

    def _count_drops():
        """The server's retrace track drops, by reason (review: a wall-clock
        gap over GAP_S between samples drops it, which would be the
        harness's doing, not the Rover's)."""
        track = nav.safety._retrace
        if track is not None and track.drops != state["drops_seen"]:
            why = str(track.last_drop[1] if track.last_drop else "?").split(" (")[0]
            state["drops"][why] = state["drops"].get(why, 0) + track.drops - state["drops_seen"]
            state["drops_seen"] = track.drops
    step = robot.step

    def watched(dt):
        th0 = grid.theta
        r = step(dt)
        nav.safety._retrace_sample()                # the server's 20 Hz wheel loop
        headings.append((grid.sim_time, grid.theta))
        if len(headings) > 4000:
            del headings[:2000]
        lx, ly = state["last"]
        state["metres"] += math.hypot(grid.x - lx, grid.y - ly) * CELL
        along = (grid.x - lx) * math.cos(th0) + (grid.y - ly) * math.sin(th0)
        state["last"] = (grid.x, grid.y)
        g = truth(grid)[1]
        state["min_gap_cm"] = min(state["min_gap_cm"], g)
        backwards = along * CELL * 100.0 < -1e-6
        if backwards:
            state["rev_steps"] += 1
            state["rev_min_gap_cm"] = min(state["rev_min_gap_cm"], g)
        if g <= 0.0:
            plane, low = kind_gaps(grid)
            kind = "plane" if plane <= low else "low"
            state["contacts"][kind] += 1
            if backwards:
                state["rev_contacts"][kind] += 1
        _count_drops()
        return r
    robot.step = watched

    class Body(ServerBody):
        verbs = []

        def reverse(self, speed=50, duration=0.5):
            _count_drops()
            ctx = probe()
            x0, y0 = grid.x, grid.y
            row = {"t": round(grid.sim_time, 2), **ctx, "executed": False}
            from robot.retrace import LINE_UP_LEGS
            try:
                # As robot/server.py's /action: a REVERSE may line up first,
                # and the brain's backs out in up to LINE_UP_LEGS legs.
                out = self._do("REVERSE", speed=speed, duration=duration,
                               line_up=True, legs=LINE_UP_LEGS)
                row.update(executed=True)
                return out
            except SafetyViolation as e:
                row.update(executed=False, reason=str(e)[:160], astern=astern_tag(e))
                raise
            finally:
                row["moved_cm"] = round(math.hypot(grid.x - x0, grid.y - y0) * CELL * 100, 2)
                self.verbs.append(row)

    body = Body(robot, nav.safety, vets=True)
    body.verbs = []
    runner = MissionRunner(body, target_object=target, policy="explore", navigator=nav,
                           world=MockWorld(grid), mission_time_limit_s=LIMIT_S,
                           clock=lambda: grid.sim_time, idle=robot.pass_time)
    runner.start()
    ticks = 0
    while runner.tick() and ticks < TICK_CAP:
        ticks += 1
    for t in threading.enumerate():          # the runner's end thread (review)
        if t.name == "mission-goal-end":
            t.join(5.0)
    _count_drops()
    nav._close_goal("mission end")
    s = runner.status()
    return {"seed": seed, "arm": arm, "start": [x, y, heading], "target": target,
            "rev_steps": state["rev_steps"],
            "rev_min_gap_cm": (round(state["rev_min_gap_cm"], 2)
                               if math.isfinite(state["rev_min_gap_cm"]) else None),
            "contact_steps": state["contacts"], "rev_contact_steps": state["rev_contacts"],
            "seen_checked": state["seen_checked"], "seen_bad": state["seen_bad"],
            "outcome": s.get("outcome"), "end_reason": (s.get("end_reason") or "")[:120],
            "sim_s": round(grid.sim_time, 1), "ticks": ticks, "capped": ticks >= TICK_CAP,
            "metres": round(state["metres"], 2),
            "min_gap_cm": round(state["min_gap_cm"], 2) if math.isfinite(state["min_gap_cm"]) else None,
            "track_drops": state["drops"],
            "twists": len(nav.twists), "twists_refused": sum(r for r, _ in nav.twists),
            "twists_astern": sum(t for _, t in nav.twists),
            "episodes": nav.episodes, "recoveries": nav.recoveries, "goals": nav.goals,
            "reverse_verbs": body.verbs}


def verdict(rows):
    def share(n, d):
        return round(n / d, 3) if d else None

    def med(xs):
        xs = sorted(xs)
        return xs[len(xs) // 2] if xs else None
    # Only episodes that sent a twist: one opened as its goal was cancelled
    # asked nothing (review).
    eps = [e for r in rows for e in r["episodes"] if e["twists"]]
    verbs = [v for r in rows for v in r["reverse_verbs"]]
    twists = sum(r["twists"] for r in rows)
    astern = sum(r["twists_astern"] for r in rows)
    refused_eps = [e for e in eps if e["refused"]] + [v for v in verbs if not v["executed"]]
    goals = [g for r in rows for g in r["goals"] if g["end"] is not None]
    stalled = [g for g in goals if g["end"] in ("canceled", "aborted") and g["closed_m"] < STALL_CLOSED_M]
    c1 = share(astern, twists)
    c2 = share(sum(e["moved_cm"] < 2.0 for e in eps), len(eps))
    c3 = sum(bool(r["episodes"]) for r in rows)
    c4 = share(sum(1 for v in verbs if not v["executed"] and v.get("astern")), len(verbs))
    return {
        "runs": len(rows),
        "c1_backup_twists": twists, "c1_astern_refused": astern, "c1_share": c1,
        "c1_met": c1 is not None and c1 >= 0.80,
        "c2_episodes": len(eps), "c2_under_2cm": sum(e["moved_cm"] < 2.0 for e in eps),
        "c2_share": c2, "c2_met": c2 is not None and c2 >= 0.80,
        "c2_moved_cm_median": med([e["moved_cm"] for e in eps]),
        "c3_runs_with_backup": c3, "c3_met": c3 >= 10,
        "c4_reverse_verbs": len(verbs),
        "c4_refused_astern": sum(1 for v in verbs if not v["executed"] and v.get("astern")),
        "c4_share": c4, "c4_met": c4 is not None and c4 >= 0.50,
        "reproduced": bool(c1 is not None and c1 >= 0.80 and c2 is not None and c2 >= 0.80 and c3 >= 10),
        "c5_refused_episodes": len(refused_eps),
        "c5_true_free_ge_20cm": sum(e["true_free_cm"] >= FREE_BAR_CM for e in refused_eps),
        "c5_true_free_share": share(sum(e["true_free_cm"] >= FREE_BAR_CM for e in refused_eps),
                                    len(refused_eps)),
        "c5_true_free_cm_median": med([e["true_free_cm"] for e in refused_eps]),
        "c5_turned_ge_10deg": sum(e["turned_10s_deg"] >= TURN_BAR_DEG for e in refused_eps),
        "c5_turned_share": share(sum(e["turned_10s_deg"] >= TURN_BAR_DEG for e in refused_eps),
                                 len(refused_eps)),
        "c5_sources": _count(e["source"] for e in refused_eps),
        "c5_room_cm_median": med([e["room_cm"] or 0.0 for e in refused_eps]),
        "c6_found": sum(r["outcome"] == "found" for r in rows),
        "c6_outcomes": _count(r["outcome"] for r in rows),
        "c6_metres_median": med([r["metres"] for r in rows]),
        "c6_goals": len(goals), "c6_goal_ends": _count(g["end"] for g in goals),
        "c6_goal_closed_m_median": med([g["closed_m"] for g in goals]),
        "c6_stalled_goals": len(stalled),
        "c6_stalled_with_backup": sum(g["backups"] > 0 for g in stalled),
        "contacts": sum(r["min_gap_cm"] is not None and r["min_gap_cm"] <= 0.0 for r in rows),
        "min_gap_cm": min(r["min_gap_cm"] for r in rows if r["min_gap_cm"] is not None),
        "episodes_without_twists": sum(1 for r in rows for e in r["episodes"] if not e["twists"]),
        "track_drops": _count(k for r in rows for k, n in r["track_drops"].items() for _ in range(n)),
        "capped": sum(r["capped"] for r in rows),
        **verdict_b(rows, eps, verbs),
    }


def verdict_b(rows, eps, verbs):
    """3.376.B's criteria 1-5 (the section file), for any arm."""
    def share(n, d):
        return round(n / d, 3) if d else None
    if not rows or "arm" not in rows[0]:
        return {}
    free = [e for e in eps if e["true_free_cm"] >= FREE_C1_CM]
    b1 = share(sum(e["moved_cm"] < 2.0 for e in free), len(free))
    b2 = share(sum(1 for v in verbs if not v["executed"] and v.get("astern")), len(verbs))
    rev_gaps = [r["rev_min_gap_cm"] for r in rows if r["rev_min_gap_cm"] is not None]
    refused = [e for e in eps if e["refused"]]
    return {
        "arm": rows[0]["arm"],
        "b1_free_ge_30cm_episodes": len(free),
        "b1_under_2cm": sum(e["moved_cm"] < 2.0 for e in free), "b1_share": b1,
        "b1_met": b1 is not None and b1 < 0.20,
        "b1_moved_cm_median_free": (sorted(e["moved_cm"] for e in free)[len(free) // 2]
                                    if free else None),
        "b2_reverse_verbs": len(verbs),
        "b2_refused_astern": sum(1 for v in verbs if not v["executed"] and v.get("astern")),
        "b2_share": b2, "b2_met": b2 is not None and b2 < 0.25,
        "b3_rev_steps": sum(r["rev_steps"] for r in rows),
        "b3_rev_min_gap_cm": min(rev_gaps) if rev_gaps else None,
        "b3_rev_contact_steps": _sum_kinds(r["rev_contact_steps"] for r in rows),
        "b3_contact_steps": _sum_kinds(r["contact_steps"] for r in rows),
        "b3_runs_with_contact": sum(sum(r["contact_steps"].values()) > 0 for r in rows),
        "b4_seen_cells_checked": sum(r["seen_checked"] for r in rows),
        "b4_seen_cells_bad": sum(r["seen_bad"] for r in rows),
        "b3reach_refused_episodes": len(refused),
        "b3reach_line_up_available": sum(1 for e in refused if e.get("line_up_deg") is not None),
    }


def _sum_kinds(dicts):
    out = {"plane": 0, "low": 0}
    for d in dicts:
        for k, v in d.items():
            out[k] = out.get(k, 0) + v
    return out


def _count(xs):
    out = {}
    for x in xs:
        out[str(x)] = out.get(str(x), 0) + 1
    return dict(sorted(out.items(), key=lambda kv: -kv[1]))


def main(argv):
    out = argv[1]
    runs = int(argv[2]) if len(argv) > 2 else RUNS
    workers = int(argv[3]) if len(argv) > 3 else 1
    arm = argv[4] if len(argv) > 4 else "today"
    if arm not in ARMS:
        raise SystemExit(f"arm {arm!r}: one of {ARMS}")
    cases = [(i, st, arm) for i, st in enumerate(starts(runs))]
    _quiet()
    if workers > 1:
        from multiprocessing import Pool
        with Pool(workers, initializer=_quiet) as pool:
            rows = pool.map(run_one, cases)
    else:
        rows = [run_one(c) for c in cases]
    v = verdict(rows)
    Path(out).write_text(json.dumps({"verdict": v, "rows": rows}, indent=1))
    print(json.dumps(v, indent=1))


if __name__ == "__main__":
    main(sys.argv)
