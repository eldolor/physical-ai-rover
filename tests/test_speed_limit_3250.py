# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_speed_limit_3250.py

`PLAN-ros-alignment.md` 3.250: `PUT /world/speed_limit` on the robot server,
the cap 3.244 (stairs) asks for. One test per criterion in
`docs/plans/ros-alignment/3.250-speed-limit-route.md`, written before the
measurement.

Ground truth is the simulator body's own ride speed (`MockRobot._ride`'s
`speed_m_s`: what the chassis covered per step), never the command the veto
was handed.
"""

import math
import threading
import time

import pytest
from fastapi.testclient import TestClient

import robot.server as server
from robot.safety import SafetyController, verb_speed_m_s
from robot.speed_limit import (MAX_TTL_S, MIN_CAP_M_S, SpeedLimit, cap_verb, parse,
                               scale_wheels)
from sim.mock_robot import TRACK_WIDTH_M, WHEEL_RADIUS_M
import tests.rover_geometry as rg

CAP = 0.10
TICK_S = server.WHEEL_LOOP_INTERVAL_S
LAPSE_S = 1.2            # a driver's authority lapses after watchdog_timeout_s (1.0)


# ---------- the pieces ----------

class _Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def test_the_cap_lapses_exactly_at_its_ttl_and_a_resend_restarts_it():
    clock = _Clock()
    lim = SpeedLimit(clock)
    assert lim.cap() is None
    lim.set(0.1, 2.0, "stairs")
    clock.t += 1.999
    assert lim.cap() == 0.1
    lim.set(0.2, 2.0, "stairs")                  # a re-send replaces and restarts
    clock.t += 1.999
    assert lim.cap() == 0.2
    clock.t += 0.001
    assert lim.cap() is None, "lapsed at ttl after the last send"
    assert lim.status()["cap_m_s"] is None
    lim.set(0.1, 1.0)
    assert lim.clear() is True and lim.cap() is None
    assert lim.clear() is False


@pytest.mark.parametrize("body", [
    {}, {"cap_m_s": 0.1}, {"cap_m_s": 0, "ttl_s": 1}, {"cap_m_s": 0.1, "ttl_s": -1},
    {"cap_m_s": float("nan"), "ttl_s": 1}, {"cap_m_s": 0.1, "ttl_s": float("inf")},
    {"cap_m_s": True, "ttl_s": 1}, {"cap_m_s": "0.1", "ttl_s": 1},
    {"cap_m_s": 0.1, "ttl_s": MAX_TTL_S + 1}, {"cap_m_s": 0.1, "ttl_s": 1, "reason": 5},
])
def test_a_bad_body_is_refused(body):
    with pytest.raises(ValueError):
        parse(body)


def test_scaling_keeps_an_arc_and_leaves_a_pivot_and_a_slower_move_alone():
    assert scale_wheels(0.3, 0.5, None) == (0.3, 0.5)
    assert scale_wheels(0.05, 0.5, CAP) == (0.05, 0.5)
    assert scale_wheels(0.0, 2.0, CAP) == (0.0, 2.0)
    v, w = scale_wheels(-0.3, 0.6, CAP)
    assert v == pytest.approx(-CAP) and w / v == pytest.approx(0.6 / -0.3)


def test_a_verb_is_slowed_not_shortened():
    speed, duration = cap_verb(50, 0.5, CAP, rg.VERB_FULL_SPEED_M_S)
    assert verb_speed_m_s(speed, rg.VERB_STEP_M) <= CAP
    assert speed * duration == pytest.approx(50 * 0.5)
    assert cap_verb(10, 0.5, CAP, rg.VERB_FULL_SPEED_M_S) == (10, 0.5)
    assert cap_verb(50, 0.5, None, rg.VERB_FULL_SPEED_M_S) == (50, 0.5)
    assert verb_speed_m_s(cap_verb(100, 1.0, MIN_CAP_M_S, rg.VERB_FULL_SPEED_M_S)[0], rg.VERB_STEP_M) >= 0.02
    # Stretched no further than VERB_STRETCH_MAX_S (verbs are cut at 7 s).
    from robot.speed_limit import VERB_STRETCH_MAX_S
    speed, duration = cap_verb(100, 1.67, CAP, rg.VERB_FULL_SPEED_M_S)
    assert duration == VERB_STRETCH_MAX_S and speed * duration < 100 * 1.67


def test_a_cap_that_raises_is_no_cap_and_no_bar_moves():
    """A cap is speed control only: one that cannot be read never vetoes."""
    from sim.maps import build_world
    from sim.mock_robot import MockRobot
    r = MockRobot(build_world("scaled_house"), render=False)
    s = SafetyController(r)
    s.speed_cap = lambda: 1 / 0
    w = 0.3 / WHEEL_RADIUS_M
    assert s.vet_wheel_velocity(w, w) == SafetyController(r).vet_wheel_velocity(w, w)


# ---------- the server, in process ----------

def _open_pose(world):
    """The free cell and heading in this house with the longest clear run
    both ahead and astern (the chassis' width included), so a straight run
    either way meets no wall."""
    from sim import renderer

    def ray(x, y, a):
        return min(renderer.cast_ray_exact(world.layout, x + o * math.sin(a), y - o * math.cos(a),
                                           a, solid=world.solid_cells, max_dist=40)
                   for o in (-0.4, 0.0, 0.4))

    best = None
    for y, row in enumerate(world.layout):
        for x, c in enumerate(row):
            if c == "#" or (x, y) in world.solid_cells:
                continue
            for k in range(4):
                a = k * math.pi / 2
                d = min(ray(x + 0.5, y + 0.5, a), ray(x + 0.5, y + 0.5, a + math.pi))
                if best is None or d > best[0]:
                    best = (d, x + 0.5, y + 0.5, a)
    return best


class Rides:
    """Every step the chassis rode: (wall time, sim dt, signed m/s)."""

    def __init__(self, robot):
        self.log = []
        self.lock = threading.Lock()
        real = robot._ride

        def ride(dt, speed_m_s):
            with self.lock:
                self.log.append((time.monotonic(), dt, speed_m_s))
            return real(dt, speed_m_s)

        robot._ride = ride

    def since(self, t0):
        with self.lock:
            return [e for e in self.log if e[0] >= t0 and e[1] > 0]

    def mark(self):
        with self.lock:
            return len(self.log)

    def moving_after(self, n):
        with self.lock:
            return [e for e in self.log[n:] if e[2] != 0]


@pytest.fixture
def served(monkeypatch):
    monkeypatch.setenv("SIM_MAP", "scaled_house")
    real_get_robot, built = server.get_robot, {}

    def placed(*a, **kw):
        robot = real_get_robot(*a, **kw)
        _, x, y, a_ = _open_pose(robot.world)
        robot.world.x, robot.world.y, robot.world.theta = x, y, a_
        built["robot"] = robot
        return robot

    monkeypatch.setattr(server, "get_robot", placed)
    app = server.create_app()
    # The tilt guard is live here: 3.250 held it out after a flat-floor false
    # trip under load (the sim stepped its speed; the estimator read a dip),
    # and 3.261 made the sim chassis ramp as the board does: 20 of 20 runs of
    # this module under 8 spinners on 4 cores with the guard live.
    with TestClient(app) as c:
        c.robot = built["robot"]
        c.rides = Rides(c.robot)
        yield c


def _verb(c, action, speed, driver="brain", duration=0.5):
    return c.post("/action", json={"action": action, "speed": speed, "duration": duration},
                  headers={"x-driver": driver}).json()


def _verb_truth(c, action, speed, driver="brain"):
    """Run one verb; (largest ground-truth |speed|, distance covered)."""
    n = c.rides.mark()
    x0, y0 = c.robot.world.x, c.robot.world.y
    r = _verb(c, action, speed, driver)
    assert r.get("executed"), r
    moving = c.rides.moving_after(n)
    from sim.mock_robot import DEFAULT_CELL_M
    dist = math.hypot(c.robot.world.x - x0, c.robot.world.y - y0) * DEFAULT_CELL_M
    return max(abs(e[2]) for e in moving), dist, r


def test_c1_a_brain_verb_never_rides_above_the_cap_and_covers_the_same_ground(served):
    """C1: brain FORWARD and REVERSE at 30, 50 and 100 under a 0.10 m/s cap:
    ground truth <= 0.100 m/s on every step; >= 95 % of the uncapped
    distance."""
    c = served
    for action, back, speeds in (("FORWARD", "REVERSE", (30, 50, 100)),
                                 ("REVERSE", "FORWARD", (30, 50))):
        for speed in speeds:
            free_v, free_d, _ = _verb_truth(c, action, speed)
            _verb_truth(c, back, speed)                  # back where it began
            assert free_v > CAP + 0.05, "the uncapped verb is faster than the cap"
            assert c.put("/world/speed_limit",
                         json={"cap_m_s": CAP, "ttl_s": 30, "reason": "test"}).json()["accepted"]
            v, d, r = _verb_truth(c, action, speed)
            c.delete("/world/keepout")
            _verb_truth(c, back, speed)
            print(f"C1 {action} {speed}: uncapped {free_v:.3f} m/s {free_d:.3f} m; "
                  f"capped {v:.4f} m/s {d:.3f} m")
            assert v <= CAP + 1e-9, (action, speed, v)
            assert d >= 0.95 * free_d, (action, speed, d, free_d)
            assert r["speed_cap"]["ran_speed"] < speed
    # REVERSE at 100 needs 54 cm astern (0.6 m/s's stopping distance), which
    # the veto refuses here capped or not: the cap keeps the ASKED speed's
    # bar (C8), so it never lets a verb run that the veto would refuse.
    for capped in (False, True):
        if capped:
            c.put("/world/speed_limit", json={"cap_m_s": CAP, "ttl_s": 30})
        r = _verb(c, "REVERSE", 100)
        assert r["reason"] == "safety_distance" and "min=54" in r["detail"], r


def _post(c, left, right, driver="ros"):
    return c.post("/wheels", json={"left_rad_s": left, "right_rad_s": right},
                  headers={"x-driver": driver}).json()


def _applied(r):
    """A `/wheels` answer's `applied`; a tilt back-off answer (no `applied`,
    3.247) fails here by name, not as a KeyError (3.261: the guard is live)."""
    assert "applied" in r, f"the tilt guard answered instead of the cap: {r}"
    return r["applied"]


def _wheels_for(v, omega):
    half = omega * TRACK_WIDTH_M / 2.0
    return (v - half) / WHEEL_RADIUS_M, (v + half) / WHEEL_RADIUS_M


@pytest.mark.parametrize("omega", [0.0, 0.5], ids=["straight", "arc"])
def test_c2_ross_wheel_commands_ride_at_or_under_the_cap(served, omega):
    """C2: driver `ros` at 20 Hz, 0.30 m/s (and an arc), a cap PUT while the
    command stands: from the first tick after it, ground truth <= 0.100 m/s;
    the arc keeps its shape (1 %); the mean >= 0.090 m/s."""
    c = served
    left, right = _wheels_for(0.30, omega)
    applied = []
    end = time.monotonic() + 0.5
    while time.monotonic() < end:                     # standing, uncapped
        _post(c, left, right)
        time.sleep(0.05)
    assert max(abs(e[2]) for e in c.rides.since(end - 0.3)) > 0.25
    assert c.put("/world/speed_limit", json={"cap_m_s": CAP, "ttl_s": 30}).json()["accepted"]
    t_put = time.monotonic()
    end = t_put + 3.0
    while time.monotonic() < end:
        applied.append(_applied(_post(c, left, right)))
        time.sleep(0.05)
    rides = c.rides.since(t_put)
    over = [e for e in rides if abs(e[2]) > CAP + 1e-9]
    # At most the one tick that was already under way when the PUT landed.
    assert len(over) <= 1 and (not over or over[0] is rides[0]), over[:3]
    after = rides[1:]
    mean = sum(abs(e[2]) * e[1] for e in after) / sum(e[1] for e in after)
    print(f"C2 omega {omega}: {len(rides)} rides, peak {max(abs(e[2]) for e in after):.4f}, "
          f"mean {mean:.4f} m/s, first tick over: {bool(over)}")
    assert max(abs(e[2]) for e in after) <= CAP + 1e-9
    assert mean >= 0.090, mean
    at_cap = 0
    for a in applied:
        v = (a["left_rad_s"] + a["right_rad_s"]) / 2 * WHEEL_RADIUS_M
        assert abs(v) <= CAP + 1e-9
        if abs(v) >= CAP - 1e-9:
            at_cap += 1
            if omega:
                # The shape kept wherever the cap is what bound (the clearance
                # look-ahead may slow v alone near a wall, as without a cap).
                w = (a["right_rad_s"] - a["left_rad_s"]) * WHEEL_RADIUS_M / TRACK_WIDTH_M
                assert w / v == pytest.approx(omega / 0.30, rel=0.01)
    print(f"C2 omega {omega}: {at_cap}/{len(applied)} posts bound by the cap")
    assert at_cap >= 0.8 * len(applied)
    _post(c, 0.0, 0.0)


def test_a_tilt_backoff_answers_a_ros_post_without_applied(monkeypatch):
    """Pins the shape C2's loops rely on being absent from the fixture: while
    the tilt guard backs the robot away, a `ros` wheel post is answered
    `executed: false, reason: tilt` and no `applied` (server.py's set_wheels),
    and a person's post is refused the same way."""
    monkeypatch.setenv("SIM_MAP", "scaled_house")
    app = server.create_app()
    with TestClient(app) as c:
        tg = app.state.tilt_guard
        tg.observe()
        with tg._lock:
            tg._trip("front", -4.2, 0.0, 0.0)
        assert tg.state == "backing"
        r = _post(c, 5.0, 5.0)
        assert r["executed"] is False and r["reason"] == "tilt" and "applied" not in r, r
        r = c.post("/wheels", json={"left_rad_s": 5.0, "right_rad_s": 5.0},
                   headers={"x-driver": "twin-dpad"}).json()
        assert r["executed"] is False and r["reason"] == "tilt", r


def test_c3_the_cap_lapses_within_one_tick_of_its_ttl(served):
    """C3: ttl 0.5 s, posts every 20 ms: no post is answered uncapped before
    the ttl (judged by when its answer CAME BACK, against the earliest the
    cap's clock could have started), and no post sent more than a tick after
    the ttl (from the latest it could have started) is still capped.

    Both bounds are on the side of a client the load may stall: a post's
    send time is read before its thread hop into the app, which under load
    takes tens of ms (the 2026-11-30 flake: an answer 48 ms "early" by its
    send time), so the early bound uses the response and the late one the
    send."""
    c = served
    left, right = _wheels_for(0.30, 0.0)
    ttl = 0.5
    _post(c, left, right)
    t_before = time.monotonic()          # the cap's clock starts inside the PUT: >= this
    c.put("/world/speed_limit", json={"cap_m_s": CAP, "ttl_s": ttl})
    t_put = time.monotonic()             # ...and <= this
    first_free = None
    while time.monotonic() < t_put + ttl + 0.5:
        t_sent = time.monotonic()
        a = _applied(_post(c, left, right))
        t_back = time.monotonic()
        v = (a["left_rad_s"] + a["right_rad_s"]) / 2 * WHEEL_RADIUS_M
        if v > CAP + 1e-9:
            if first_free is None:
                first_free = t_sent - t_put
            assert t_back - t_before >= ttl, \
                f"uncapped answer back {t_back - t_before:.3f} s after the PUT began (ttl {ttl})"
        else:
            assert first_free is None, "capped again after it lapsed"
            assert t_sent - t_put <= ttl + TICK_S, \
                f"still capped on a post sent {t_sent - t_put:.3f} s after the PUT (ttl {ttl})"
        time.sleep(0.02)
    _post(c, 0.0, 0.0)
    assert first_free is not None, "the cap never lapsed"
    print(f"C3: first uncapped post sent {first_free:.3f} s after the PUT (ttl {ttl})")


def test_c4_the_mission_end_clear_removes_it(served):
    """C4: after `DELETE /world/keepout` no cap is read and 0 of the next 20
    posts are capped -- with no keepout mark live."""
    c = served
    left, right = _wheels_for(0.30, 0.0)
    c.put("/world/speed_limit", json={"cap_m_s": CAP, "ttl_s": 60})
    assert c.get("/world/speed_limit").json()["cap_m_s"] == CAP
    assert c.delete("/world/keepout").json() == {"cleared": 0, "sent": False}
    assert c.get("/world/speed_limit").json()["cap_m_s"] is None
    capped = 0
    for _ in range(20):
        a = _applied(_post(c, left, right))
        capped += (a["left_rad_s"] + a["right_rad_s"]) / 2 * WHEEL_RADIUS_M <= CAP + 1e-9
        time.sleep(0.02)
    _post(c, 0.0, 0.0)
    assert capped == 0


def test_c5_a_cap_above_the_speed_changes_nothing(served):
    """C5: a 0.50 m/s cap against 0.30 m/s posts and speed-50 verbs: every
    applied command and the verbs' ground truth identical to uncapped."""
    c = served
    left, right = _wheels_for(0.30, 0.3)
    free = [_applied(_post(c, left, right)) for _ in range(5)]
    _post(c, 0.0, 0.0)
    time.sleep(LAPSE_S)                              # ros's authority lapses
    free_v, free_d, r0 = _verb_truth(c, "FORWARD", 50)
    _verb_truth(c, "REVERSE", 50)
    c.put("/world/speed_limit", json={"cap_m_s": 0.5, "ttl_s": 60})
    time.sleep(LAPSE_S)                              # the brain's authority lapses
    capped = [_applied(_post(c, left, right)) for _ in range(5)]
    _post(c, 0.0, 0.0)
    time.sleep(LAPSE_S)
    v, d, r = _verb_truth(c, "FORWARD", 50)
    assert capped == free
    assert v == free_v and d == pytest.approx(free_d, abs=1e-9) and "speed_cap" not in r


def test_c7_a_persons_verb_is_not_slowed(served):
    """C7 (`drive: direct`): a `twin-dpad` FORWARD at 50 under a live cap
    rides at 0.30 m/s; the brain's same verb rides under the cap."""
    c = served
    c.put("/world/speed_limit", json={"cap_m_s": CAP, "ttl_s": 60})
    v, _, r = _verb_truth(c, "FORWARD", 50, driver="twin-dpad")
    _verb_truth(c, "REVERSE", 50, driver="twin-dpad")
    assert v == pytest.approx(0.30) and "speed_cap" not in r
    # A person's standing wheel command is not slowed either.
    left, right = _wheels_for(0.30, 0.0)
    a = _applied(_post(c, left, right, driver="twin-dpad"))
    assert (a["left_rad_s"], a["right_rad_s"]) == pytest.approx((left, right))
    _post(c, 0.0, 0.0, driver="twin-dpad")
    time.sleep(LAPSE_S)                               # the person's authority lapses
    v, _, _ = _verb_truth(c, "FORWARD", 50, driver="brain")
    assert v <= CAP + 1e-9


def test_c8_a_capped_verb_keeps_the_asked_speeds_bar(served):
    """C8: a capped FORWARD toward a wall stops no closer than the same verb
    uncapped (ground truth), and is vetted at the same bar."""
    c = served
    robot = c.robot
    from sim import renderer
    from sim.mock_robot import DEFAULT_CELL_M

    def ahead_m():
        w = robot.world
        return renderer.cast_ray_exact(w.layout, w.x, w.y, w.theta, solid=w.solid_cells,
                                       max_dist=40) * DEFAULT_CELL_M

    start = (robot.world.x, robot.world.y, robot.world.theta)
    stops = []
    for capped in (False, True):
        robot.world.x, robot.world.y, robot.world.theta = start
        if capped:
            c.put("/world/speed_limit", json={"cap_m_s": CAP, "ttl_s": 120})
        # Long verbs until one is clamped: the wall is metres away.
        for _ in range(200):
            r = _verb(c, "FORWARD", 50, duration=2.0)
            if not r.get("executed") or (r.get("result") or {}).get("stopped_short"):
                break
        stops.append(ahead_m())
        c.delete("/world/keepout")
    print(f"C8: stopped {stops[0]*100:.1f} cm from the wall uncapped, "
          f"{stops[1]*100:.1f} cm capped")
    assert stops[1] >= stops[0] - 0.001


def test_c8_a_cap_never_lowers_the_bar_a_wheel_command_is_vetted_at():
    """C8: with clearance between 0.10 m/s's bar and 0.60 m/s's, a 0.60 m/s
    command is clamped to zero capped or not -- it is not let through at
    the cap's speed."""
    from sim.maps import build_world
    from sim.mock_robot import MockRobot
    r = MockRobot(build_world("scaled_house"), render=False)
    s = SafetyController(r)
    low, high = s.required_clearance_cm(CAP), s.required_clearance_cm(0.60)
    assert high > low + 1
    room = (low + high) / 2
    s.forward_clearance = lambda *a, **k: (room, "test")
    w = 0.60 / WHEEL_RADIUS_M
    free = s.vet_wheel_velocity(w, w)
    s.speed_cap = lambda: CAP
    capped = s.vet_wheel_velocity(w, w)
    print(f"C8: bars {low} / {high} cm, clearance {room} cm: {free} / {capped}")
    assert free[:2] == (0.0, 0.0) and capped[:2] == (0.0, 0.0) and capped[2]


def _between_bars():
    from sim.maps import build_world
    from sim.mock_robot import MockRobot
    s = SafetyController(MockRobot(build_world("scaled_house"), render=False))
    low, high = s.required_clearance_cm(CAP), s.required_clearance_cm(0.60)
    room = {"cm": 500.0}
    s.forward_clearance = lambda *a, **k: (room["cm"], "test")
    return s, room, (low + high) / 2


def test_c8_the_wheel_loops_revet_of_a_capped_command_keeps_the_asked_bar():
    """C8 (code review): the loop re-vets the CAPPED command it reads back;
    the bar stays the 0.60 m/s one it was asked at, so the wall that comes
    within that bar clamps it."""
    s, room, between = _between_bars()
    s.speed_cap = lambda: CAP
    w = 0.60 / WHEEL_RADIUS_M
    left, right, _ = s.vet_wheel_velocity(w, w)              # open floor: capped
    assert (left + right) / 2 * WHEEL_RADIUS_M == pytest.approx(CAP)
    room["cm"] = between
    again = s.vet_wheel_velocity(left, right, revet=True)    # the loop's re-vet
    assert again[:2] == (0.0, 0.0) and again[2]
    # A NEW command under the cap (a planner slowing near its goal) keeps its
    # own bar, as uncapped (bug pass), and so does the loop's re-vet of it.
    slow = 0.05 / WHEEL_RADIUS_M
    assert s.vet_wheel_velocity(slow, slow)[:2] == (slow, slow)
    assert s.vet_wheel_velocity(slow, slow, revet=True)[:2] == (slow, slow)


def test_c8_a_slower_new_command_above_the_cap_keeps_its_own_bar():
    """Bug pass and review: 0.6 m/s capped, then a NEW 0.3 m/s command (a
    planner slowing) at clearance between the 0.3 and 0.6 bars: not clamped,
    and its re-vet keeps 0.3's bar, not 0.6's."""
    s, room, _ = _between_bars()
    s.speed_cap = lambda: CAP
    mid = (s.required_clearance_cm(0.30) + s.required_clearance_cm(0.60)) / 2
    fast, slower = 0.60 / WHEEL_RADIUS_M, 0.30 / WHEEL_RADIUS_M
    s.vet_wheel_velocity(fast, fast)
    room["cm"] = mid
    l2, r2, why = s.vet_wheel_velocity(slower, slower)
    assert why is None and (l2 + r2) / 2 * WHEEL_RADIUS_M == pytest.approx(CAP)
    assert s.vet_wheel_velocity(l2, r2, revet=True)[2] is None


def test_c8_a_cap_raised_or_lapsed_mid_move_keeps_the_asked_bar_until_a_new_command():
    """Review: the standing capped command's re-vets keep the asked bar
    after the cap is raised past it or lapses; a stop forgets it."""
    for after in (0.60, None):
        s, room, between = _between_bars()
        cap = {"v": CAP}
        s.speed_cap = lambda: cap["v"]
        w = 0.60 / WHEEL_RADIUS_M
        left, right, _ = s.vet_wheel_velocity(w, w)
        s.vet_wheel_velocity(left, right, revet=True)
        cap["v"] = after
        s.vet_wheel_velocity(left, right, revet=True)        # the first tick after
        room["cm"] = between
        assert s.vet_wheel_velocity(left, right, revet=True)[:2] == (0.0, 0.0), after
        s.forget_cap_bar()                                   # the wheels came to rest
        assert s.vet_wheel_velocity(left, right, revet=True)[2] is None, after


def test_c8_a_capped_verbs_twists_keep_the_verbs_asked_bar():
    """C8 (code review), `drive: ros`: a capped verb's twists come back slow
    as `ros` posts while the verb's asked speed is held: barred at that."""
    s, room, between = _between_bars()
    s.speed_cap = lambda: CAP
    room["cm"] = between
    slow = 0.096 / WHEEL_RADIUS_M
    with s._asking(0.60):
        assert s.vet_wheel_velocity(slow, slow)[:2] == (0.0, 0.0)
    s.vet_wheel_velocity(0.0, 0.0)
    assert s.vet_wheel_velocity(slow, slow)[:2] == (slow, slow)


def test_the_route_needs_the_secret_and_refuses_a_cap_no_verb_can_move_under(monkeypatch):
    monkeypatch.setenv("APP_SHARED_SECRET", "s3cret")
    with TestClient(server.create_app()) as c:
        body = {"cap_m_s": CAP, "ttl_s": 5, "reason": "stairs"}
        assert c.put("/world/speed_limit", json=body).status_code == 401
        h = {"x-app-secret": "s3cret"}
        r = c.put("/world/speed_limit", json={**body, "cap_m_s": MIN_CAP_M_S / 2}, headers=h)
        assert r.json()["accepted"] is False and r.json()["reason"] == "below_min"
        assert c.put("/world/speed_limit", json={"cap_m_s": -1, "ttl_s": 5},
                     headers=h).status_code == 422
        r = c.put("/world/speed_limit", json=body, headers=h).json()
        assert r == {"accepted": True, "cap_m_s": CAP, "ttl_s": 5}
        st = c.get("/world/speed_limit", headers=h).json()
        assert st["cap_m_s"] == CAP and st["reason"] == "stairs" and 0 < st["left_s"] <= 5


# ---------- drive: ros ----------

def test_c2_c7_under_drive_ros_a_brain_verb_is_capped_and_a_persons_is_not(monkeypatch):
    """C2 (drive: ros's wheel-post branch) and C7: every `ros` post's applied
    |v| <= cap while the brain's verb runs; a person's verb in flight leaves
    them uncapped."""
    from tests.test_ros_fallback import Stack
    stack = Stack(monkeypatch)
    try:
        stack.ros_up()
        time.sleep(0.3)
        rides = Rides(stack.inner)
        stack.client.put("/world/speed_limit", json={"cap_m_s": CAP, "ttl_s": 60})
        n = rides.mark()
        r = stack.act("FORWARD", driver="brain", speed=50, duration=0.5)
        assert r.get("executed"), r
        time.sleep(0.4)
        brain = [abs(e[2]) for e in rides.moving_after(n)]
        twists = [t["linear_m_s"] for t in stack.chain.twists if t["linear_m_s"]]
        n = rides.mark()
        stack.chain.twists.clear()
        r = stack.act("REVERSE", driver="twin-dpad", speed=50, duration=0.5)
        assert r.get("executed"), r
        time.sleep(0.4)
        person = [abs(e[2]) for e in rides.moving_after(n)]
        print(f"drive ros: brain peak {max(brain):.4f} m/s over {len(brain)} rides "
              f"(twists <= {max(abs(t) for t in twists):.3f}); person peak {max(person):.3f}")
        assert brain and max(brain) <= CAP + 1e-9
        assert max(abs(t) for t in twists) <= CAP + 1e-9
        assert max(person) > 0.2, "a person's verb is not slowed"
    finally:
        stack.close()


def test_a_local_brain_on_the_ros_down_fallback_is_capped(monkeypatch):
    """Code review: with ROS down a local brain still drives the fallback;
    its verb is capped there as everywhere."""
    from tests.test_ros_fallback import Stack
    stack = Stack(monkeypatch)
    try:
        rides = Rides(stack.inner)
        time.sleep(server.ROS_SILENCE_S + 0.2)                # ROS never came up
        stack.client.put("/world/speed_limit", json={"cap_m_s": CAP, "ttl_s": 60})
        n = rides.mark()
        r = stack.act("FORWARD", driver="twin-local-brain", speed=100, duration=0.5)
        assert r.get("executed") and r["result"].get("via") == "direct-fallback", r
        moving = [abs(e[2]) for e in rides.moving_after(n)]
        assert moving and max(moving) <= CAP + 1e-9, max(moving)
        assert r["speed_cap"]["ran_speed"] == 16
    finally:
        stack.close()


# ---------- the brain uses it (C9's in-process half) ----------

def test_c9_the_brains_stairs_watch_gets_the_cap_not_the_fallback(monkeypatch):
    """The brain's own explore mission with `stairs_watch: on` and a flight
    injected into its frames (3.244's harness), its cap asked through the
    real `RemoteNavigator` of the real robot-server app: the cap is accepted
    (no hold), and the server reads it live in the slow window. In process:
    the goals are FakeNav's, because the live half (nav2) needs the ROS
    container -- C9 itself is recorded as not met in the section file."""
    from control.mission_runner import MissionRunner
    from control.remote_navigator import RemoteNavigator
    from sim.maps import build_world
    from sim.mock_robot import MockRobot
    from sim.mock_world import MockWorld
    from tests.conftest import ASGI_BASE_URL, asgi_client
    from tests.test_rover_hazard_kit import _Nav
    from tests.test_stairs_watch import _det

    monkeypatch.setenv("SIM_MAP", "scaled_house")
    client = asgi_client(server.create_app())
    client.__enter__()
    remote = RemoteNavigator(ASGI_BASE_URL, client=client, heartbeat_s=None)
    seen = []

    class _RouteNav(_Nav):
        def set_speed_limit(self, cap_m_s, ttl_s, reason=""):
            reply = remote.set_speed_limit(cap_m_s, ttl_s, reason=reason)
            seen.append((reply, client.get("/world/speed_limit").json()))
            return reply

    world = build_world("complex_house_hazards")
    robot = MockRobot(world, render=False)
    frame_fn, n, mw = robot.get_camera_frame, [0], MockWorld(world)
    stair = {}

    def frame():
        f = dict(frame_fn())
        n[0] += 1
        p = mw.get_pose()
        if n[0] == 5:
            h = math.radians(p["heading_deg"])
            stair.update(x=p["x_m"] + 1.2 * math.sin(h), y=p["y_m"] - 1.2 * math.cos(h))
        if 5 <= n[0] <= 40:
            dx, dy = stair["x"] - p["x_m"], stair["y"] - p["y_m"]
            b = (math.degrees(math.atan2(dx, -dy)) - p["heading_deg"] + 180) % 360 - 180
            if math.hypot(dx, dy) <= 1.8 and abs(b) <= 33:
                f["detections"] = list(f.get("detections") or []) + [
                    _det(b=b, r=math.hypot(dx, dy))]
        return f

    robot.get_camera_frame = frame
    runner = MissionRunner(robot, policy="explore", job="survey", navigator=_RouteNav(robot),
                           world=MockWorld(world), clock=lambda: world.sim_time,
                           idle=robot.pass_time, mission_time_limit_s=300, stairs_watch="on")
    try:
        runner.start()
        for _ in range(60):
            if not runner.tick():
                break
        counts = runner.agent.stairs.counts
        print(f"C9 (in process): counts {dict(counts)}; first reply {seen[:1]}")
        assert counts["cap_accepted"] >= 1 and counts["holds"] == 0 and counts["cap_refused"] == 0
        reply, live = seen[0]
        assert reply["accepted"] and live["cap_m_s"] == runner.agent.stairs.cap_m_s
        assert live["reason"] == "stairs"
    finally:
        runner.stop()
        client.__exit__(None, None, None)
