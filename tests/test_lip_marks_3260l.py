# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.260.L: a drop's edge a goal was refused at, marked for explore and nav2
(`brain/lips.py`, `explore_lip_marks`). The mechanism; the bars' numbers are in
`evaluations/lip-mark-3260l/`."""

import math
import os

import pytest

from brain import hazards as hz
from brain import lips
from brain.dock import ReturnTrip, staging_point
from robot.drop_guard import DropGuard
from sim.maps import build_world
from sim.mock_robot import MockRobot
from sim.mock_world import MockWorld

CELL = 0.30
HOUSE = "home_first_floor_stairs"


class Nav:
    """A navigator that takes every goal and keeps what it was sent."""

    def __init__(self):
        self.goal, self.posts, self.state = None, [], "active"

    def set_goal(self, x, y):
        self.goal = {"x_m": x, "y_m": y, "state": self.state}
        return {"accepted": True, "goal_id": "g"}

    def get_goal(self):
        return {"goal": self.goal}

    def cancel_goal(self):
        self.goal = None
        return {"cancelled": True}

    def set_hazards(self, spots, map_id=None):
        self.posts.append([dict(s) for s in spots])
        return {"accepted": True}


def _runner(on="on", at=None, nav=None):
    """An explore runner in the house with a stairwell, the brain with a floor
    memory of its own (the simulator shares one with the robot server)."""
    from control.mission_runner import MissionRunner
    w = build_world(HOUSE)
    if at:
        w.x, w.y, w.theta = at[0] / CELL, at[1] / CELL, math.radians(at[2] - 90)
    robot = MockRobot(w, render=False, drop_sensor=True, drop_mode="on")
    nav = nav or Nav()
    run = MissionRunner(robot, policy="explore", navigator=nav, world=MockWorld(w), job="survey",
                        clock=lambda: w.sim_time, idle=robot.pass_time, explore_lip_marks=on,
                        min_distance_cm=5.0)
    g = run.agent.safety._drop_guard()
    own = DropGuard(g.half_len, g.half_wid, g.side_margin)
    run.agent.safety._drop_guard = lambda: own
    run.start()
    return run, w, robot, nav


def _at_the_lip(on="on"):
    """Driven straight at the stairwell until the guard stops it."""
    v = [(x, y) for y, r in enumerate(build_world(HOUSE).layout) for x, c in enumerate(r) if c == "v"]
    x0, y0 = min(c[0] for c in v), min(c[1] for c in v)
    run, w, robot, nav = _runner(on, ((x0 + 2.0) * CELL, (y0 - 3.0) * CELL, 180.0))
    for _ in range(400):
        room, src = run.agent.safety.forward_clearance()
        if room <= 6.0:
            break
        robot.set_wheel_velocity(3.0, 3.0)
        robot.step(0.05)
    robot.set_wheel_velocity(0.0, 0.0)
    assert src == "drop_edge"
    return run, w, robot, nav, v


def _end(agent, state="stalled", press=3.0, xy=None, kind="frontier"):
    p = agent._pose()
    now = agent.clock()
    x, y = xy or (p["x_m"], p["y_m"] + 2.0)
    agent._goal = {"x_m": x, "y_m": y, "kind": kind, "sent_at": now - 10.0,
                   "from": (p["x_m"], p["y_m"])}
    if press:
        agent._goal["edge_runs"] = [[now - press, now]]
    agent._goal_ended(state, now)


def _lip(agent):
    return [z for z in agent._hazard_zones if z["source"] == "lip"]


# ---------------- the hazard list ----------------

def test_only_a_lip_refreshes_a_lip_and_a_lip_takes_in_no_other():
    h = hz.HazardList()
    assert h.add_lip(1.0, 1.0, 0.0)
    assert h.add(1.0, 1.0, 5.0, "drop", ttl_s=hz.DROP_TTL_S)          # inside the lip: its own hazard
    assert h.add_sighting({"x": 1.02, "y": 1.0, "cov": (1e-4, 0.0, 1e-4), "label": "sock"}, 5.0) is False
    left = {z[3] or "drop": z[2] for z in h.live_sized(5.0)}
    assert left["lip"] == pytest.approx(595.0) and left["drop"] == pytest.approx(3600.0)
    h.live(601.0)
    assert not h.has("lip") and h.has("drop")
    h2 = hz.HazardList()
    assert h2.add(1.0, 1.0, 0.0, "drop") and h2.add_lip(1.0, 1.0, 0.0) and len(h2) == 2


def test_lip_points_are_deduped_and_capped_and_evict_no_other():
    h = hz.HazardList()
    assert h.add_lip(0.0, 0.0, 0.0) and not h.add_lip(0.04, 0.0, 9.0) and len(h) == 1
    assert h.live(9.0)[0][2] == pytest.approx(600.0)                   # refreshed
    for k in range(40):
        h.add_lip(1.0 + k, 0.0, 10.0 + k)
    assert len(h) == hz.LIP_CAP
    h = hz.HazardList(cap=4)
    for k in range(4):
        h.add(float(k), 0.0, 0.0, "camera")
    assert not h.add_lip(9.0, 9.0, 0.0) and len(h) == 4
    h = hz.HazardList(cap=4)
    h.add(0.0, 0.0, 0.0, "camera")
    for k in range(3):
        h.add_lip(5.0 + k, 0.0, 1.0)
    h.add(9.0, 0.0, 2.0, "camera")                                     # full: a lip goes, not the sock
    assert sorted(z["source"] for z in h.zones(2.0)) == ["camera", "camera", "lip", "lip"]


# ---------------- the mark ----------------

def test_a_goal_refused_at_the_lip_marks_it_and_nav2_hears_before_the_next_goal():
    run, w, robot, nav, v = _at_the_lip()
    _end(run.agent)
    zones = _lip(run.agent)
    assert len(zones) >= 3 and run.agent.lip_marks == len(zones)
    box = (min(c[0] for c in v) * CELL, min(c[1] for c in v) * CELL,
           (max(c[0] for c in v) + 1) * CELL, (max(c[1] for c in v) + 1) * CELL)
    for z in zones:
        x, y = (z["x0"] + z["x1"]) / 2, (z["y0"] + z["y1"]) / 2
        dx, dy = max(box[0] - x, x - box[2], 0), max(box[1] - y, y - box[3], 0)
        off = math.hypot(dx, dy) or min(x - box[0], box[2] - x, y - box[1], box[3] - y)
        assert off <= 0.10
    assert nav.posts and len(nav.posts[-1]) == len(zones)
    for s in nav.posts[-1]:
        assert s["r_m"] == pytest.approx(hz.LIP_HALF_M + run.agent.zone_grow_m)
        assert s["core_m"] == hz.LIP_HALF_M and 0 < s["ttl_s"] <= hz.NAV_MAX_TTL_S
    n = len(zones)
    _end(run.agent)                                                    # the same edge again: no pile
    assert len(_lip(run.agent)) == n


@pytest.mark.parametrize("state,press", [("succeeded", 3.0), ("stalled", 1.0), ("stalled", 0.0)])
def test_no_mark_without_a_press_of_two_seconds(state, press):
    run, *_ = _at_the_lip()
    _end(run.agent, state, press)
    assert run.agent.lip_marks == 0 and not _lip(run.agent)


def test_no_edge_remembered_marks_nothing_and_says_so():
    run, w, robot, nav = _runner()                                     # the start: no drop near
    _end(run.agent)
    assert run.agent.lip_none == 1 and not _lip(run.agent) and not nav.posts
    assert any(e["event"] == "lip_none" for e in run.agent.events)


def test_off_reads_and_sends_nothing():
    run, w, robot, nav, _ = _at_the_lip("off")
    run.agent.safety._drop_guard = None                                # a read would raise
    _end(run.agent)
    assert run.agent.hazards is None and not nav.posts and "lips" not in run.status()["explore"]


def test_a_lip_gates_none_of_explores_own_moves():
    run, *_ = _at_the_lip()
    _end(run.agent)
    for verb in ("FORWARD", "REVERSE", "LEFT", "RIGHT"):
        assert run.agent._onto_hazard(verb, {}) is None


def test_posted_again_once_the_robot_leaves_a_disc_it_stood_in():
    run, w, robot, nav, _ = _at_the_lip()
    a = run.agent
    _end(a)
    z = _lip(a)[0]
    w.x, w.y = (z["x0"] + z["x1"]) / 2 / CELL + 0.4, (z["y0"] + z["y1"]) / 2 / CELL
    a._tell_nav(a.clock(), a._pose())
    assert a._nav_from_lips
    n = len(nav.posts)
    a._publish_hazards(a.clock(), a._pose())
    assert len(nav.posts) == n
    w.x += 3.0
    a._publish_hazards(a.clock(), a._pose())
    assert len(nav.posts) == n + 1 and not a._nav_from_lips


def test_no_disc_over_the_dock_or_its_staging_point():
    run, w, robot, nav, _ = _at_the_lip()
    _end(run.agent)
    z = _lip(run.agent)[0]
    x, y = (z["x0"] + z["x1"]) / 2, (z["y0"] + z["y1"]) / 2
    run._dock = {"x_m": x + 0.25, "y_m": y, "theta": 0.0}
    n = len(nav.posts)
    run.agent.lips_go_home()
    assert len(nav.posts) == n                 # under the runner's lock: nothing read or sent
    w.sim_time += 10.0
    run.agent.lips_home_step()
    spots = nav.posts[-1]
    keep = [(run._dock["x_m"], run._dock["y_m"]), staging_point(run._dock)]
    assert len(spots) < len(_lip(run.agent))
    assert all(math.hypot(s["x_m"] - px, s["y_m"] - py) > s["r_m"] + 0.10 for s in spots for px, py in keep)


# ---------------- a goal inside a mark ----------------

def test_a_goal_inside_a_mark_is_held_aside_uncharged_until_no_mark_covers_it():
    run, w, robot, nav, _ = _at_the_lip()
    a = run.agent
    _end(a)
    z = _lip(a)[0]
    gx, gy = (z["x0"] + z["x1"]) / 2, (z["y0"] + z["y1"]) / 2
    before = [(e.x_m, e.y_m, e.failures) for e in a.retry.entries]
    assert a._send(gx, gy, "frontier", a.clock())[0] == "WAIT" and nav.goal is None
    assert [(e.x_m, e.y_m, e.failures) for e in a.retry.entries] == before
    assert not a.retry.available(gx, gy, a.clock())
    assert a.retry.available(gx, gy, a.clock(), approach=True)          # the close-in sends no goal
    a._drop_lips("test", a.clock())
    assert not a.retry.lip_aside


def test_an_approach_into_a_mark_holds_the_sighting_not_a_loop():
    run, w, robot, nav, _ = _at_the_lip()
    a = run.agent
    _end(a)
    z = _lip(a)[0]
    a._approach_point = lambda pose, tx, ty, d: ((z["x0"] + z["x1"]) / 2, (z["y0"] + z["y1"]) / 2)
    p = a._pose()
    tx, ty = p["x_m"] + 3.0, p["y_m"]
    assert a._send_approach(tx, ty, a.clock())[0] == "WAIT"
    assert a.retry.is_lip_aside(tx, ty)                                # not asked again next tick
    a._last_seen = (tx, ty)
    assert a._back_to_sighting(a.clock()) is None and a._last_seen


# ---------------- no way round ----------------

def test_a_no_plan_end_is_uncharged_three_times_at_most():
    run, *_ = _at_the_lip()
    a = run.agent
    _end(a)
    charged = a.escapes_charged
    for k in range(5):
        _end(a, "aborted", press=0.0, xy=(1.0 + k, 1.0))
    assert a.lip_free_escapes == lips.FREE_ESCAPES
    assert a.escapes_charged == charged + 2


def test_a_wedge_with_a_drop_press_is_charged_as_today():
    run, *_ = _at_the_lip()
    a = run.agent
    _end(a)
    charged = a.escapes_charged
    _end(a, "aborted", press=3.0)
    assert a.escapes_charged == charged + 1 and a.lip_free_escapes == 0


def test_the_marks_go_once_before_a_boxed_escape_or_the_searchs_end():
    run, w, robot, nav, _ = _at_the_lip()
    a = run.agent
    _end(a)
    a._pending, a.escapes_charged = [], 0
    assert a._let_go_lips("boxed", a.clock()) is True
    assert not _lip(a) and nav.posts[-1] == [] and a.escapes_charged == 0
    _end(a)                                                            # refused there again: marked again
    assert _lip(a)
    assert a._let_go_lips("exhausted", a.clock()) is False and _lip(a)      # once a mission


@pytest.mark.parametrize("cells,why", [(0, "boxed"), (10 ** 6, "exhausted")])
def test_the_real_choice_drops_the_marks_before_it_boxes_or_ends(monkeypatch, cells, why):
    """`_choose_next` with nothing to go to: the marks go once, uncharged; a
    second time round it does what it does today, so nothing repeats."""
    import brain.explore as ex
    run, *_ = _at_the_lip()
    a = run.agent
    _end(a)
    monkeypatch.setattr(ex, "BOXED_CELLS", 10 ** 6 if why == "boxed" else 0)
    monkeypatch.setattr(ex, "find_view_gaps", lambda *x, **k: [])
    for name in ("_small_room_goal", "_room_goal"):
        monkeypatch.setattr(a, name, lambda *x, **k: None)
    monkeypatch.setattr(a, "_frontiers", lambda *x, **k: [])
    a._pending, a.escapes_charged, a.retry.entries = [], 0, []
    a._choice_t0 = 0.0
    assert a._choose_next(a.clock())[0] == "WAIT"
    assert not _lip(a) and a.escapes_charged == 0 and not a.exhausted
    for _ in range(2):                                                 # marked again, asked again
        a._mark_lip(3.0, a.clock())
        a._choose_next(a.clock())
        a._pending = []
    assert _lip(a)
    assert a.escapes_charged == 2 if why == "boxed" else a.exhausted


# ---------------- the trip home ----------------

def test_the_trip_home_marks_once_then_lets_the_marks_go():
    run, w, robot, nav, _ = _at_the_lip()
    a = run.agent
    a.lips_go_home()
    assert a.lips_home_failed(3.0) is False and _lip(a)                # the first refusal marks
    assert a.lips_home_failed(3.0) is True and not _lip(a)             # the second drops them
    assert nav.posts[-1] == []
    assert a.lips_home_failed(3.0) is False and not _lip(a)            # once a trip
    a.lips_go_home()
    assert a.lips_home_failed(3.0) is False and _lip(a)                # the next trip


def test_the_trip_homes_other_failure_drops_the_searchs_marks():
    run, w, robot, nav, _ = _at_the_lip()
    a = run.agent
    _end(a)
    a.lips_go_home()
    assert _lip(a)
    assert a.lips_home_failed(0.0) is True and not _lip(a)


def test_the_trip_tells_the_press_of_the_goal_that_failed():
    t = [0.0]
    told = []

    class Veto(Nav):
        vetoed = None

        def get_goal(self):
            return {"goal": self.goal, **({"vetoed": self.vetoed} if self.vetoed else {})}

    class Safe:
        min_distance_cm = 5.0

        def forward_clearance(self):
            return 100.0, "x"
        reverse_clearance = forward_clearance

        def pivot_blocked(self, w):
            return None

        def check_and_execute(self, action, **kw):
            t[0] += 0.5
            return {"executed": True}

    nav = Veto()
    trip = ReturnTrip({"x_m": 5.0, "y_m": 5.0, "theta": 0.0}, nav, Safe(),
                      lambda: {"usable": True, "x_m": 0.0, "y_m": 0.0, "heading_deg": 0.0},
                      lambda: t[0], idle=lambda s: t.__setitem__(0, t[0] + s),
                      goal_failed=lambda s: told.append(round(s, 1)) or False)
    for _ in range(200):
        nav.vetoed = {"source": "drop_edge", "for_s": max(0.0, t[0] - (trip.goal_sent_at or 0.0)), "age_s": 0.0}
        trip.step()
        if told:
            break
    assert told and told[0] >= lips.PRESS_S
    told.clear()
    nav.vetoed = None
    for _ in range(400):
        trip.step()
        if nav.goal:
            nav.goal["state"] = "aborted"
        if told:
            break
    assert told[0] == 0.0


# ---------------- the reviews' findings ----------------

def test_a_carried_place_inside_a_mark_is_kept_not_spent():
    run, *_ = _at_the_lip()
    a = run.agent
    _end(a)
    z = _lip(a)[0]
    a.recall = [(9.0, 9.0)]
    a._band_point = lambda pose, tx, ty: ((z["x0"] + z["x1"]) / 2, (z["y0"] + z["y1"]) / 2)
    for _ in range(20):
        assert a._recall_goal(a.clock()) is None
    assert a.recall == [(9.0, 9.0)] and a._recall_refused == 0


def test_a_held_sighting_does_not_block_the_carried_places():
    run, *_ = _at_the_lip()
    a = run.agent
    _end(a)
    z = _lip(a)[0]
    x, y = (z["x0"] + z["x1"]) / 2, (z["y0"] + z["y1"]) / 2
    a.recall, a._last_seen = [(9.0, 9.0)], (x, y)
    a._band_point = lambda pose, tx, ty: (9.0, 8.5)
    a._goal = None
    a._send = lambda *args, **k: ("WAIT", {}, "asked")
    assert a._recall_goal(a.clock()) is None                           # its own sighting comes first
    a.retry.lip_aside = [(x, y, x, y)]
    assert a._recall_goal(a.clock())[2] == "asked"


def test_held_places_and_free_escapes_are_bounded():
    """The reviewers' question: neither keeps a mission going by itself."""
    run, *_ = _at_the_lip()
    a = run.agent
    _end(a)
    assert a._let_go_lips("boxed", a.clock()) is True
    a.hazards.add_lip(6.0, 6.0, a.clock())
    assert a._let_go_lips("boxed", a.clock()) is False                 # once a mission
    assert a._let_go_lips("exhausted", a.clock()) is False
    assert lips.FREE_ESCAPES == 3
    a.retry.lip_aside = [(6.0, 6.0, 6.0, 6.0)]
    assert not a.retry.cooling(a.clock())                              # nothing to wait for


def test_an_approach_takes_a_band_cell_outside_the_marks():
    run, *_ = _at_the_lip()
    a = run.agent
    p = a._pose()
    tx, ty = p["x_m"] + 0.9, p["y_m"] - 0.3
    before = a._band_point(p, tx, ty)
    a.hazards = hz.HazardList()
    a.hazards.add_lip(*before, a.clock())
    a._publish_hazards(a.clock(), p)
    after = a._band_point(p, tx, ty)
    assert a._in_lip(*before) and after is not None and not a._in_lip(*after)


def test_a_memory_not_brought_to_this_pose_marks_nothing():
    run, *_ = _at_the_lip()
    run.agent.safety.drop_clearance = lambda direction, grid=None: (0.0, "x")
    _end(run.agent)
    assert run.agent.lip_none == 1 and not _lip(run.agent)


def test_a_release_nav2_did_not_hear_is_posted_again():
    run, w, robot, nav, _ = _at_the_lip()
    a = run.agent
    _end(a)
    took, nav.set_hazards = nav.set_hazards, lambda spots, map_id=None: (_ for _ in ()).throw(TimeoutError())
    a._drop_lips("test", a.clock())
    nav.set_hazards = took
    a._publish_hazards(a.clock(), a._pose())
    assert nav.posts[-1]                                               # not at once
    w.sim_time += lips.REPOST_S + 0.1
    a._publish_hazards(a.clock(), a._pose())
    assert nav.posts[-1] == []
    n = len(nav.posts)
    w.sim_time += 60.0
    a._publish_hazards(a.clock(), a._pose())
    assert len(nav.posts) == n


def test_the_release_takes_back_what_the_marks_cost_the_places():
    run, *_ = _at_the_lip()
    a = run.agent
    _end(a)
    for _ in range(4):
        _end(a, "aborted", press=0.0, xy=(6.0, 6.0))
    assert a.retry.dropped(6.0, 6.0)
    a._drop_lips("test", a.clock())
    assert a.retry.available(6.0, 6.0, a.clock())


def test_the_same_edge_a_little_along_is_a_marked_edge_on_the_way_home():
    run, w, robot, nav, _ = _at_the_lip()
    a = run.agent
    _end(a)
    w.x += 0.05 / CELL
    a.lips_go_home()
    assert a.lips_home_failed(3.0) is True and not _lip(a)


def test_the_trip_that_drops_the_marks_gets_one_more_goal():
    t, told = [0.0], []
    nav = Nav()

    class Safe:
        min_distance_cm = 5.0

        def forward_clearance(self):
            return 100.0, "x"
        reverse_clearance = forward_clearance

        def pivot_blocked(self, w):
            return None

        def check_and_execute(self, action, **kw):
            t[0] += 0.5
            return {"executed": True}

    def run(on):
        del told[:]
        t[0] = 0.0
        sent = []
        nav.set_goal = lambda x, y: sent.append((x, y)) or setattr(
            nav, "goal", {"x_m": x, "y_m": y, "state": "aborted"}) or {"accepted": True}
        trip = ReturnTrip({"x_m": 5.0, "y_m": 5.0, "theta": 0.0}, nav, Safe(),
                          lambda: {"usable": True, "x_m": 0.0, "y_m": 0.0, "heading_deg": 0.0},
                          lambda: t[0], idle=lambda s: t.__setitem__(0, t[0] + s),
                          goal_failed=(lambda s: told.append(s) or len(told) == 4) if on else None)
        trip.direct, trip.target = True, (5.0, 5.0)
        while trip.step() is None:
            pass
        return len(sent)
    n = run(False)
    told.extend([0] * 3)
    assert run(True) >= n                                              # released on a later try: one more


# ---------------- the switch ----------------

def test_the_shipped_config_has_it_off_and_the_switch():
    import yaml
    from control.brain_config import DEFAULTS, load_brain_config
    with open("config/robot.yaml") as fh:
        assert yaml.safe_load(fh)["brain"]["explore_lip_marks"] == "off"
    assert DEFAULTS["explore_lip_marks"] == "off"
    assert load_brain_config()["explore_lip_marks"] == "off"
    os.environ["EXPLORE_LIP_MARKS"] = "on"
    try:
        assert load_brain_config()["explore_lip_marks"] == "on"
        os.environ["EXPLORE_LIP_MARKS"] = "maybe"
        with pytest.raises(ValueError, match="explore_lip_marks"):
            load_brain_config()
    finally:
        del os.environ["EXPLORE_LIP_MARKS"]
    with pytest.raises(ValueError, match="explore_lip_marks"):
        _runner("maybe")


def test_the_safety_layer_never_reads_a_lip_mark():
    import robot.safety as safety_src
    import robot.server as server_src
    for mod in (safety_src, server_src):
        assert "brain.lips" not in open(mod.__file__).read()
