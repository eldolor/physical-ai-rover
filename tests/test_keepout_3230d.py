# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_keepout_3230d.py -- 3.230.D: a held mark's keepout, with the reach
of a turning chassis, saved with the map
(`docs/plans/ros-alignment/3.230-mat-edge-stuck.md`, D amendment 1).

* the robot server draws a disc with a core smaller over the robot instead
  of leaving it out (`robot/wedge_watch.py` `drawn_r`);
* explore posts a held mark (under `held_keep`) at `held_keepout_r_m` with its
  core, posts again once the robot has left a disc it posted from inside,
  saves the mark as a robot-made zone in the map's store
  (`control/nogo_store.py` `keep_held`), and drops a saved zone its chassis
  covers;
* the store caps them at the zones' 30, the oldest robot zone first, never a
  person's.

The sweeps' numbers are `evaluations/mat-stall-3230/d_sweep.py`'s, pinned at
the end.
"""
import importlib.util
import json
import logging
import math
import os

import pytest

from brain import hazards as hz
from control import nogo_store
from control.nogo_store import HELD_HALF_M, NoGoRefused, NoGoStore, held_zone
from robot.wedge_watch import INSIDE_CLEAR_M, HazardSpots, drawn_r, hazard_spots_from
from sim.mock_world import MockWorld
from tests.test_held_3230 import HeldNav, _run_goal
from world import nogo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EVAL = os.path.join(ROOT, "evaluations", "mat-stall-3230")
FRAME = "map-test3230d"


def _keepout_module():
    spec = importlib.util.spec_from_file_location(
        "keepout_3230d", os.path.join(ROOT, "service/slam/src/picar_bridge/picar_bridge/keepout.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------------- the robot server's disc rule ----------------

def test_a_disc_without_a_core_over_the_robot_is_left_out_as_before():
    spot = {"x_m": 1.0, "y_m": 1.0, "r_m": 0.27}
    assert drawn_r(spot, None) == 0.27
    assert drawn_r(spot, (2.0, 2.0)) == 0.27
    assert drawn_r(spot, (1.1, 1.0)) is None


def test_a_disc_with_a_core_over_the_robot_is_drawn_short_of_it_never_under_the_core():
    spot = {"x_m": 0.0, "y_m": 0.0, "r_m": 0.321, "core_m": 0.15}
    assert drawn_r(spot, (0.30, 0.0)) == pytest.approx(0.30 - INSIDE_CLEAR_M)
    assert drawn_r(spot, (0.20, 0.0)) is None           # 0.12 would be under the core
    assert drawn_r(spot, (0.40, 0.0)) == 0.321          # outside: whole
    books = HazardSpots()
    books.replace(0.0, [dict(spot, ttl_s=10.0)], session="s")
    (d,) = books.live(1.0, "s", at=(0.30, 0.0))
    assert d["r_m"] == pytest.approx(0.22) and "core_m" not in d   # the bridge's body is unchanged


def test_the_route_takes_a_core_only_inside_its_disc():
    ok, _ = hazard_spots_from({"spots": [{"x_m": 0, "y_m": 0, "r_m": 0.3, "ttl_s": 5, "core_m": 0.15}]})
    assert ok[0]["core_m"] == 0.15
    for bad in (0.3, 0.0, -1, True, "0.1", float("nan")):
        with pytest.raises(ValueError):
            hazard_spots_from({"spots": [{"x_m": 0, "y_m": 0, "r_m": 0.3, "ttl_s": 5, "core_m": bad}]})


def test_the_held_reach_is_the_mark_and_a_turning_chassis():
    from robot.body import load_body
    fp = load_body().footprint
    r = hz.held_keepout_r_m(fp)
    assert r == round(hz.HALF_M + math.hypot(fp.length_m / 2, fp.width_m / 2), 3) == 0.321
    from brain.explore import zone_grow_m
    assert hz.HELD_CORE_M == hz.HALF_M < hz.keepout_r_m(zone_grow_m(fp)) < r <= hz_max()
    # The saved zone keeps the centre as far off on its axes (the bridge grows it),
    # and the store's default reach is the Rover's.
    assert nogo_store.HELD_REACH_M == r
    assert HELD_HALF_M + nogo_store.BRIDGE_GROW_M == pytest.approx(r, abs=1e-3)


def hz_max():
    from robot.wedge_watch import HAZARD_MAX_R_M
    return HAZARD_MAX_R_M


def test_the_servers_clearance_and_cap_are_the_ones_restated():
    assert hz.HELD_INSIDE_CLEAR_M == INSIDE_CLEAR_M
    assert hz.HELD_MAX_R_M == hz_max()


def test_every_body_s_held_reach_is_one_the_server_takes():
    from types import SimpleNamespace
    assert hz.held_keepout_r_m(SimpleNamespace(length_m=0.6, width_m=0.6)) == hz_max()
    from robot.body import load_body
    names = ["rover"] + sorted(os.listdir(os.path.join(ROOT, "tests", "fixtures", "bodies")))
    seen = 0
    for name in names:
        try:
            fp = load_body(name).footprint
        except Exception:      # noqa: BLE001 -- a fixture this loader does not name
            continue
        seen += 1
        assert 0 < hz.held_keepout_r_m(fp) <= hz_max()
    assert seen


def test_the_bridges_grow_and_leave_are_the_ones_restated():
    k = _keepout_module()
    assert k.GROW_M == nogo_store.BRIDGE_GROW_M
    assert k.LEAVE_M == nogo.LEAVE_M


def test_relabel_and_live_labelled():
    lst = hz.HazardList()
    assert lst.add(1.0, 1.0, 0.0, "felt", "felt", ttl_s=600)
    rev = lst.rev
    assert lst.relabel(1.05, 1.0, hz.HELD_LABEL) and lst.rev == rev + 1
    assert not lst.relabel(1.05, 1.0, hz.HELD_LABEL)
    assert lst.live_labelled(1.0)[0][3] == hz.HELD_LABEL


# ---------------- the store ----------------

def test_a_robot_zone_is_kept_as_the_robots_and_only_as_an_area():
    z = nogo.clean_zone({"x0": 0, "y0": 0, "x1": 0.5, "y1": 0.5, "by": "robot"})
    assert z["by"] == "robot" and z["kind"] == "area"
    # Anything else reads as a person's (never a whole file unreadable for it).
    assert nogo.clean_zone({"x0": 0, "y0": 0, "x1": 0.5, "y1": 0.5, "by": "robot",
                            "kind": "stairs"})["by"] == "person"
    assert nogo.clean_zone({"x0": 0, "y0": 0, "x1": 0.5, "y1": 0.5, "by": "cat"})["by"] == "person"


def test_a_persons_zone_at_thirty_makes_room_by_the_oldest_robot_zone(tmp_path, caplog):
    st = NoGoStore(tmp_path)
    first = st.keep_held(FRAME, add=[(1.0, 5.0)], now=1000.0)["added"][0]
    for i in range(1, nogo.MAX_ZONES):
        st.keep_held(FRAME, add=[(1.0 + i, 5.0)], now=1000.0 + i)
    with caplog.at_level(logging.WARNING, logger="control.nogo_store"):
        doc = st.edit(FRAME, "add", zone={"x0": 0, "y0": 0, "x1": 0.5, "y1": 0.5})
    assert len(doc["zones"]) == nogo.MAX_ZONES and first not in [z["id"] for z in doc["zones"]]
    assert any("for a person's" in m for m in caplog.messages)


def test_a_persons_add_is_never_the_robots(tmp_path):
    st = NoGoStore(tmp_path)
    doc = st.edit(FRAME, "add", zone={"x0": 0, "y0": 0, "x1": 1, "y1": 1, "by": "robot"})
    assert doc["zones"][0]["by"] == "person"


def test_d1_saved_marks_load_back_the_same_count_within_a_cell(tmp_path):
    st = NoGoStore(tmp_path)
    pts = [(1.0, 1.0), (2.5, 1.2), (4.0, 3.3)]
    r = st.keep_held(FRAME, add=pts)
    assert len(r["added"]) == 3
    back = NoGoStore(tmp_path).zones(FRAME)               # a fresh process reads the file
    assert len(back) == 3
    for (x, y), z in zip(pts, back):
        cx, cy = (z["x0"] + z["x1"]) / 2, (z["y0"] + z["y1"]) / 2
        assert math.hypot(cx - x, cy - y) <= 0.05 and z["by"] == "robot"
    # The same thing again adds nothing; no saved map refuses.
    assert st.keep_held(FRAME, add=[(1.1, 1.05)])["added"] == []
    with pytest.raises(NoGoRefused):
        st.keep_held(None, add=[(1, 1)])


def test_d4_cleared_by_the_persons_delete_and_the_next_mask_has_no_cell_of_it(tmp_path):
    st = NoGoStore(tmp_path)
    keep = st.keep_held(FRAME, add=[(1.0, 1.0), (3.0, 3.0)])["added"]
    k = _keepout_module()

    def drawn(zones):
        polys = [{"id": z["id"], "poly": [[z["x0"], z["y0"]], [z["x1"], z["y0"]],
                                          [z["x1"], z["y1"]], [z["x0"], z["y1"]]]} for z in zones]
        m = k.mask([], zones=k.with_margin(k.parse_zones(polys)))
        res, ox, oy, w = m["resolution_m"], m["origin_x_m"], m["origin_y_m"], m["width"]
        return {(ox + (i % w + 0.5) * res, oy + (i // w + 0.5) * res)
                for i, v in enumerate(m["data"]) if v == 100}
    before = drawn(st.zones(FRAME))
    assert any(math.hypot(x - 1.0, y - 1.0) < 0.2 for x, y in before)
    doc = st.edit(FRAME, "delete", zone_id=keep[0])
    after = drawn(doc["zones"])
    assert after and not any(math.hypot(x - 1.0, y - 1.0) < HELD_HALF_M + 0.15 for x, y in after)


def test_d4_the_robot_never_drops_a_persons_zone(tmp_path):
    st = NoGoStore(tmp_path)
    person = st.edit(FRAME, "add", zone={"x0": 0, "y0": 0, "x1": 1, "y1": 1})["zones"][0]["id"]
    r = st.keep_held(FRAME, drop=[person])
    assert r["dropped"] == [] and len(st.zones(FRAME)) == 1


def test_d5_at_thirty_the_oldest_robot_zone_goes_first_and_is_logged(tmp_path, caplog):
    st = NoGoStore(tmp_path)
    st.edit(FRAME, "add", zone={"x0": 0, "y0": 0, "x1": 0.5, "y1": 0.5})        # a person's
    first = None
    for i in range(29):
        r = st.keep_held(FRAME, add=[(1.0 + i, 5.0)], now=1000.0 + i)
        first = first or r["added"][0]
    assert len(st.zones(FRAME)) == nogo.MAX_ZONES
    with caplog.at_level(logging.WARNING, logger="control.nogo_store"):
        r = st.keep_held(FRAME, add=[(1.0, 9.0)], now=2000.0)
    assert r["capped"] == [first] and len(st.zones(FRAME)) == nogo.MAX_ZONES
    assert any("oldest the robot saved" in m and first in m for m in caplog.messages)
    assert any(z["by"] == "person" for z in st.zones(FRAME))


def test_d5_thirty_zones_a_person_drew_are_never_dropped_for_a_mark(tmp_path, caplog):
    st = NoGoStore(tmp_path)
    for i in range(nogo.MAX_ZONES):
        st.edit(FRAME, "add", zone={"x0": i, "y0": 0, "x1": i + 0.5, "y1": 0.5})
    with caplog.at_level(logging.WARNING, logger="control.nogo_store"):
        r = st.keep_held(FRAME, add=[(1.0, 9.0)])
    assert r["added"] == [] and r["skipped"] and all(z["by"] == "person" for z in st.zones(FRAME))
    assert any("not saved" in m for m in caplog.messages)


def test_a_damaged_file_is_never_overwritten_by_a_mark(tmp_path):
    (tmp_path / f"{FRAME}.json").write_text("{not json")
    with pytest.raises(NoGoRefused):
        NoGoStore(tmp_path).keep_held(FRAME, add=[(1, 1)])
    assert (tmp_path / f"{FRAME}.json").read_text() == "{not json"


def test_a_mark_over_the_dock_is_not_saved(tmp_path):
    from robot.body import load_body
    r = NoGoStore(tmp_path).keep_held(FRAME, add=[(1.0, 1.0)],
                                      dock={"x_m": 1.0, "y_m": 1.1, "theta": 0.0},
                                      clear_m=nogo.dock_clear_m(load_body().footprint))
    assert r["added"] == [] and "dock" in r["skipped"][0]


# ---------------- explore ----------------

class FramedWorld(MockWorld):
    """MockWorld naming a saved map, as RosWorld's pose does."""

    def __init__(self, grid, frame=FRAME):
        super().__init__(grid)
        self.frame, self.shift = frame, (0.0, 0.0)

    def get_pose(self):
        p = super().get_pose()
        if p.get("usable"):
            p["frame_id"] = self.frame
            p["x_m"] += self.shift[0]
            p["y_m"] += self.shift[1]
        return p


class PostNav(HeldNav):
    def __init__(self, robot, **kw):
        super().__init__(robot, **kw)
        self.posts = []

    def set_hazards(self, spots, map_id=None):
        self.posts.append([dict(s) for s in spots])
        return {"accepted": True}


def _agent(keep=True, store=None, frame=FRAME):
    from brain.explore import ExploreAgent
    from brain.memory import MissionMemory
    from sim.maps import build_world
    from sim.mock_robot import MockRobot
    grid = build_world("scaled_house")
    robot = MockRobot(grid, render=False)
    nav = PostNav(robot)
    world = FramedWorld(grid, frame)
    agent = ExploreAgent(robot, MissionMemory(mission="m", target_object="purple elephant"),
                         navigator=nav, clock=lambda: grid.sim_time, world=world)
    agent.held_on = True
    agent.held_keep = keep
    if store is not None:
        agent.held_sink = lambda f, add=(), drop=(), **kw: store.keep_held(f, add=add, drop=drop, **kw)
    return grid, nav, agent, world


def test_off_a_held_mark_is_3230c_exactly(tmp_path):
    st = NoGoStore(tmp_path)
    grid, nav, agent, _ = _agent(keep=False, store=st)
    _run_goal(grid, agent)
    plain = hz.keepout_r_m(agent.zone_grow_m, agent.hazards.half_m)      # 3.312: the body's
    assert nav.posts and all(s["r_m"] == plain and "core_m" not in s for s in nav.posts[-1])
    assert st.zones(FRAME) == [] and agent.held_saved == 0


def test_on_a_held_mark_is_posted_with_its_reach_and_core_and_saved(tmp_path):
    st = NoGoStore(tmp_path)
    grid, nav, agent, _ = _agent(store=st)
    _run_goal(grid, agent)
    held = [s for s in nav.posts[-1] if s.get("core_m")]
    assert len(held) == 1 and held[0]["r_m"] == agent._held_r_m() and held[0]["core_m"] == hz.HELD_CORE_M
    (z,) = st.zones(FRAME)
    assert z["by"] == "robot" and agent.held_saved == 1
    assert math.hypot((z["x0"] + z["x1"]) / 2 - held[0]["x_m"], (z["y0"] + z["y1"]) / 2 - held[0]["y_m"]) < 0.01
    assert [e for e in agent.events if e["event"] == "held_saved"]


def test_no_saved_map_no_sink_or_a_failing_sink_saves_nothing_and_steers_on(tmp_path):
    grid, nav, agent, _ = _agent(store=NoGoStore(tmp_path), frame=None)
    _run_goal(grid, agent)
    assert agent.held_saved == 0 and any(s.get("core_m") for s in nav.posts[-1])

    grid, nav, agent, _ = _agent()
    agent.held_sink = lambda *a, **k: (_ for _ in ()).throw(OSError("disk"))
    _run_goal(grid, agent)
    assert agent.held_save_failed == 1 and [e for e in agent.events if e["event"] == "held_not_saved"]
    assert any(s.get("core_m") for s in nav.posts[-1])


def test_d1b_a_pose_jump_moves_no_live_or_saved_mark(tmp_path):
    st = NoGoStore(tmp_path)
    grid, nav, agent, world = _agent(store=st)
    _run_goal(grid, agent)
    live = [(x, y) for x, y, _l, lab in agent.hazards.live_labelled(grid.sim_time) if lab == hz.HELD_LABEL]
    saved = st.zones(FRAME)
    world.shift = (0.30, 0.0)                     # a loop closure moves the pose 0.30 m
    jumped = agent._pose()
    assert jumped["x_m"] == pytest.approx(world.get_pose()["x_m"])
    agent._publish_hazards(grid.sim_time + 1.0, jumped)
    agent._tell_nav(grid.sim_time + 1.0, jumped)
    after = [(x, y) for x, y, _l, lab in agent.hazards.live_labelled(grid.sim_time) if lab == hz.HELD_LABEL]
    assert after == live and st.zones(FRAME) == saved
    posted = [(s["x_m"], s["y_m"]) for s in nav.posts[-1] if s.get("core_m")]
    assert posted == [(round(x, 3), round(y, 3)) for x, y in live]


def test_a_post_made_from_inside_a_held_disc_is_made_again_once_out_of_it():
    grid, nav, agent, world = _agent()
    _run_goal(grid, agent)
    pose = agent._pose()
    x, y = next((x, y) for x, y, _l, lab in agent.hazards.live_labelled(grid.sim_time)
                if lab == hz.HELD_LABEL)
    agent._tell_nav(grid.sim_time, dict(pose, x_m=x + 0.2, y_m=y))      # posted from inside
    assert agent._nav_from_inside
    n = len(nav.posts)
    agent._publish_hazards(grid.sim_time, dict(pose, x_m=x + 0.15, y_m=y))  # deeper: posted again
    assert len(nav.posts) == n + 1
    agent._tell_nav(grid.sim_time, dict(pose, x_m=x + 0.2, y_m=y))
    n = len(nav.posts)
    agent._publish_hazards(grid.sim_time, dict(pose, x_m=x + 0.2, y_m=y))  # still inside: nothing
    assert len(nav.posts) == n
    agent._publish_hazards(grid.sim_time, dict(pose, x_m=x + 0.5, y_m=y))  # out: posted again
    assert len(nav.posts) == n + 1 and not agent._nav_from_inside


def test_d4_a_saved_zone_the_chassis_covers_is_dropped(tmp_path):
    st = NoGoStore(tmp_path)
    grid, nav, agent, world = _agent(store=st)
    pose = agent._pose()
    zid = st.keep_held(FRAME, add=[(pose["x_m"], pose["y_m"])])["added"][0]
    far = st.keep_held(FRAME, add=[(pose["x_m"] + 3.0, pose["y_m"])])["added"][0]
    agent.set_zones(st.zones(FRAME))
    agent._drop_covered_held(pose, grid.sim_time)
    assert len(st.zones(FRAME)) == 2               # one pose alone deletes nothing
    agent._drop_covered_held(pose, grid.sim_time)
    assert [z["id"] for z in st.zones(FRAME)] == [far]
    # Kept this mission, as the bridge keeps it; dropped once only.
    assert zid in [z["id"] for z in agent.zones] and agent.held_zones_dropped == 1
    agent._drop_covered_held(pose, grid.sim_time)
    assert agent.held_zones_dropped == 1


def test_a_failing_drop_backs_off_and_warns_once(tmp_path, caplog):
    grid, nav, agent, world = _agent()
    calls = []
    agent.held_sink = lambda *a, **k: calls.append(1) or (_ for _ in ()).throw(OSError("disk"))
    pose = agent._pose()
    agent.set_zones([held_zone(pose["x_m"], pose["y_m"])])
    with caplog.at_level(logging.WARNING, logger="brain.explore"):
        for k in range(6):
            agent._drop_covered_held(pose, grid.sim_time + k)
    assert len(calls) == 1 and sum("not dropped" in m for m in caplog.messages) == 1


def test_a_new_map_starts_the_held_bookkeeping_again(tmp_path):
    st = NoGoStore(tmp_path)
    grid, nav, agent, world = _agent(store=st)
    _run_goal(grid, agent)
    assert agent._held_saved
    agent._held_dropped.add("z1")
    agent._held_covered.add("z2")
    real = world.get_pose

    def moved():
        p = real()
        if p.get("usable"):
            p["map_id"] = "slam-other"
        return p
    world.get_pose = moved
    agent._update_hazards({}, grid.sim_time)
    assert agent._held_saved == [] and not agent._held_dropped and not agent._held_covered


def test_the_key_ships_off():
    from brain.explore import ExploreAgent
    import inspect
    assert "self.held_keep = False" in inspect.getsource(ExploreAgent)


# ---------------- the sweeps, as recorded ----------------

def _load(name):
    with open(os.path.join(EVAL, name)) as fh:
        return json.load(fh)


def test_d_as_recorded():
    c2o, c2n = _load("d-c2-off.json")["verdict"], _load("d-c2-on.json")["verdict"]
    assert (c2o["marked_returns"], c2n["marked_returns"]) == (19, 8)
    assert (c2o["free_m2_mean"], c2n["free_m2_mean"]) == (62.63, 61.32)
    assert c2n["episode_s_total"] <= c2o["episode_s_total"]
    assert c2o["blocked_other_s"] == c2n["blocked_other_s"] == 0.0
    c8o, c8n = _load("d-c8-off.json")["verdict"], _load("d-c8-on.json")["verdict"]
    assert (c8o["climb"]["hard_returns_after_failed_climb"],
            c8n["climb"]["hard_returns_after_failed_climb"]) == (6, 1)
    assert c8n["climb"]["climbable_crossed"] == c8n["climb"]["climbable_first"] == 25
    for name, cut in (("d-d2.json", 16), ("d-d2-noise.json", 15)):
        v = _load(name)["verdict"]
        assert v["loaded_equals_saved"] and v["with_in_saved_episodes"] == 0
        assert v["hold_ratio"] <= 0.10 and v["floor_ratio"] >= 0.95
        assert v["rooms_cut"] == cut and v["with_blocked_other_s"] == 0.0
