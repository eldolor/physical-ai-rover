# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_clutter_3369.py

3.369.A (`docs/plans/ros-alignment/3.369-clutter-threader.md`): the clutter
catalogue, the seeded layout generator, the exact-footprint solvability
check, the honesty knobs and the run metrics (`sim/clutter/`), and G1-G5
pinned from the recorded measurement (`evaluations/clutter-3369/`).
"""

import hashlib
import importlib.util
import json
import math
import sys
from pathlib import Path

import pytest

from sim.clutter import geometry as geo
from sim.clutter.catalogue import CATALOGUE, TARGETS, missing_fields
from sim.clutter.honesty import OFF, ON, Honesty
from sim.clutter import layout as layout_mod
from sim.clutter import planner as planner_mod
from sim.clutter.layout import (CHASSIS_W, TIERS, Capped, Layout, Placement, gym_1209, generate, place,
                                to_grid_world)
from sim.clutter.metrics import RunMeter, judge_tier
from sim.clutter.planner import PIVOT_R, Planner, path_length_m
from sim.grid_world import CommandDrop, GridWorld, Heading
from sim.mock_robot import MockRobot

ROOT = Path(__file__).resolve().parent.parent
EVAL = ROOT / "evaluations" / "clutter-3369"


def _eval(name):
    key = f"clutter3369_{name}"
    if key in sys.modules:
        return sys.modules[key]
    spec = importlib.util.spec_from_file_location(key, EVAL / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[key] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def clean_env(monkeypatch):
    for var in ("SIM_LIDAR_GRAZE", "SIM_LOW_SCATTER", "SIM_START_TURN_DEG",
                "SIM_FLOOR_RANGE_SIGMA", "SIM_OBJECTS_VISIBLE"):
        monkeypatch.delenv(var, raising=False)


# ---------- geometry ----------

def test_edge_to_edge_distances():
    a = geo.rect(0.0, 0.0, 0.0, 0.2, 0.1)
    b = geo.rect(0.5, 0.0, 0.0, 0.2, 0.1)
    assert geo.dist(a, b) == pytest.approx(0.3)
    assert geo.dist(geo.Disc(0, 0, 0.1), geo.Disc(0.5, 0, 0.1)) == pytest.approx(0.3)
    assert geo.dist(a, geo.Disc(0.4, 0.0, 0.1)) == pytest.approx(0.2)
    assert geo.dist(a, geo.rect(0.05, 0.0, math.pi / 4, 0.2, 0.1)) == 0.0     # overlapping
    assert geo.point_dist(0.0, 0.0, a) == 0.0
    assert geo.point_dist(0.0, 0.25, a) == pytest.approx(0.2)


# ---------- G1: the catalogue ----------

def test_g1_the_catalogue_holds_50_objects_each_complete():
    assert len(CATALOGUE) >= 50
    assert {n: missing_fields(s) for n, s in CATALOGUE.items() if missing_fields(s)} == {}
    assert {s.category for s in CATALOGUE.values()} == {"gym", "home", "flat"}
    assert all(t in CATALOGUE for t in TARGETS)


def test_the_catalogue_says_what_each_sensor_sees():
    assert CATALOGUE["dumbbell"].lidar == "seen"           # 0.18 m stands above the plane
    assert CATALOGUE["dumbbell lying"].lidar == "under"
    assert CATALOGUE["running shoes"].lidar == "graze"     # 3.374's shoes
    assert CATALOGUE["cable"].depth == "none" and CATALOGUE["cable"].crossable
    assert CATALOGUE["exercise ball"].shape == "disc"


def test_the_dumbbells_label_comes_from_the_gym_log():
    s = CATALOGUE["dumbbell"]
    assert s.yoloe_as[0] == "toy car" and "2026-12-09" in s.source


# ---------- the planner ----------

def _gap_layout(gap_m, target_x=1.5):
    """Two boxes in a row across a 3 m room, `gap_m` between them, the room's
    walls closed off beside them: the only way up is the gap."""
    box = CATALOGUE["large box"]                         # 0.50 x 0.40
    objs = []
    left_edge = target_x - gap_m / 2
    right_edge = target_x + gap_m / 2
    x = left_edge - box.length_m / 2
    while x + box.length_m / 2 > 0:
        objs.append(Placement("large box", x, 2.0))
        x -= box.length_m
    x = right_edge + box.length_m / 2
    while x - box.length_m / 2 < 3.0:
        objs.append(Placement("large box", x, 2.0))
        x += box.length_m
    return Layout(tier="test", seed=0, width_m=3.0, depth_m=4.5, start=(target_x, 4.1, 270.0),
                  target=Placement("running shoes", target_x, 0.4), objects=tuple(objs))


def test_a_gap_of_chassis_plus_10_cm_is_solved_straight_through():
    path = Planner(_gap_layout(CHASSIS_W + 0.10)).solve()
    assert path is not None
    assert path_length_m(path) < 3.4


def test_a_gap_narrower_than_the_chassis_is_refused():
    assert Planner(_gap_layout(CHASSIS_W - 0.01)).solve() is None


@pytest.mark.parametrize("x", [1.5, 1.503, 1.507])
def test_two_and_a_half_cm_over_the_chassis_passes(x):
    # The planner's conservatism, measured on this gap: it passed + 2.2 cm.
    assert Planner(_gap_layout(CHASSIS_W + 0.025, target_x=x)).solve() is not None


def test_a_pivot_needs_the_whole_circle():
    p = Planner(_gap_layout(CHASSIS_W + 0.10))
    assert p.can_pivot(1.5, 3.5)                         # open floor
    assert not p.can_pivot(1.5, 2.0)                     # inside the gap
    assert 2 * PIVOT_R == pytest.approx(0.342, abs=1e-3)          # the 34.2 cm circle


def test_facing_away_inside_a_gap_the_way_out_is_astern():
    """Facing away from the target inside a gap it cannot turn in, the
    shortest way is astern to where the circle clears."""
    lay = _gap_layout(CHASSIS_W + 0.10)
    path = Planner(lay).solve(start=(1.5, 2.0, 90.0))    # in the gap, facing south (down)
    assert path is not None
    first = path[1]
    # The first move is astern: up the room, against the heading.
    assert first[1] < 2.0 and math.cos(first[2] - math.pi / 2) > 0.9


# ---------- G2 and G3: the generator ----------

@pytest.mark.parametrize("tier,seed", [("T4", 0), ("T5", 1)])
def test_g2_the_same_seed_gives_the_same_bytes(tier, seed):
    a, b = generate(tier, seed).to_json(), generate(tier, seed).to_json()
    assert a == b
    assert generate(tier, seed + 1).to_json() != a


def test_g3_an_emitted_layout_is_solved_and_round_trips():
    lay = generate("T4", 2)
    again = Layout.from_dict(json.loads(lay.to_json()))
    assert again.to_json() == lay.to_json()
    path = Planner(again).solve()
    assert path is not None and round(path_length_m(path), 3) == lay.shortest_m


def test_a_seed_that_hits_a_cap_says_so_with_its_counts(monkeypatch):
    seen = []
    monkeypatch.setattr(planner_mod, "MAX_EXPANSIONS", 50)
    with pytest.raises(Capped) as e:
        generate("T1", 0, on_draw=lambda result, n: seen.append(result))
    assert e.value.cap == "MAX_BUDGET_HITS"
    assert e.value.counts == {"draws": 0, "unsolved": 0, "rebuilds": seen.count("rebuild"),
                              "budget": layout_mod.MAX_BUDGET_HITS}
    monkeypatch.undo()
    monkeypatch.setattr(Planner, "solve", lambda self, start=None: None)
    monkeypatch.setattr(layout_mod, "MAX_DRAWS", 3)
    with pytest.raises(Capped) as e:
        generate("T4", 0)
    assert e.value.cap == "MAX_DRAWS"
    assert e.value.counts["unsolved"] + e.value.counts["rebuilds"] == 3


def test_a_stopped_generator_run_resumes(monkeypatch, tmp_path):
    g = _eval("generator")
    drawn = []

    def fake(tier, seed, which):
        drawn.append(seed)
        return {"tier": tier, "seed": seed, "pass": which, "stamp": g.stamp(), "capped": "MAX_DRAWS",
                "draws": 1, "unsolved": 1, "rebuilds": 0, "budget": 0, "expanded_max": 9, "wall_s": 0.0}
    monkeypatch.setattr(g, "RESULTS", tmp_path)
    monkeypatch.setattr(g, "draw", fake)
    assert g.part("T1", 1, seeds=3) == 0
    path = g.rows_path("T1", 1)
    whole = path.read_text()
    lines = whole.splitlines(keepends=True)
    old = json.dumps(dict(json.loads(lines[1]), stamp={"code": "another"})) + "\n"
    path.write_text(lines[0] + old + lines[2][:20])      # another code's row, a cut line
    drawn.clear()
    assert g.part("T1", 1, seeds=3) == 0
    assert drawn == [1, 2] and path.read_text() == whole
    assert g.part("T1", 1, deadline=0.0, seeds=5) == 2   # out of time: seeds left, none lost
    assert path.read_text() == whole
    # A capped seed is counted, and is no layout.
    st = g.tier_stats(g.read_rows(path), g.read_rows(path))
    assert st["capped"] == [0, 1, 2] and st["layouts"] == 0 and st["redraw_rate"] == 1.0
    assert st["same_twice"] == 3


def test_g1_to_g4_hold_on_the_recorded_run(clean_env):
    """The counted run of 2026-12-26 (simulator), judged from its rows."""
    d = _eval("generator").judge()
    assert d["verdict"] == {"G1": True, "G2": True, "G3": True, "G4": True}
    assert d["g1"]["entries"] == 56
    for t, rebuilds, longest in (("T1", 4, 72006), ("T2", 29, 90122), ("T3", 76, 54972),
                                 ("T4", 3, 57415), ("T5", 20, 62945)):
        s = d["tiers"][t]
        assert (s["layouts"], s["resolved"], s["same_twice"]) == (50, 50, 50), t
        assert (s["capped"], s["budget"], s["unsolved"], s["redraw_rate"]) == ([], 0, 0, 0.0), t
        assert (s["rebuilds"], s["expanded_max"]) == (rebuilds, longest), t


def test_todays_code_draws_the_recorded_layouts():
    """A change to the catalogue, the generator or the planner that moves a
    layout needs a fresh counted run."""
    g = _eval("generator")
    for tier in ("T1", "T3", "T5"):
        row = g.read_rows(g.rows_path(tier, 1))[7]
        js = generate(tier, row["seed"]).to_json()
        assert hashlib.sha256(js.encode()).hexdigest() == row["sha256"], tier


def test_the_generators_judge_fails_a_capped_a_missing_and_a_mixed_run(monkeypatch, tmp_path):
    g = _eval("generator")

    def rows(which, **change):
        out = [{"tier": "T1", "seed": s, "pass": which, "stamp": {"code": "a"}, "capped": None,
                "sha256": f"h{s}", "draws": 1, "unsolved": 0, "rebuilds": 0, "budget": 0, "objects": 3,
                "shortest_m": 3.0, "resolved": True, "resolved_m": 3.0, "expanded_max": 1}
               for s in range(3)]
        out[1].update(change)
        return out

    def verdict(first, second):
        for which, rr in ((1, first), (2, second)):
            g.rows_path("T1", which).write_text("".join(json.dumps(r) + "\n" for r in rr))
        v = g.judge()["verdict"]
        return v["G2"], v["G3"]
    monkeypatch.setattr(g, "RESULTS", tmp_path)
    monkeypatch.setattr(g, "TIERS", ("T1",))
    monkeypatch.setattr(g, "SEEDS", 3)
    assert verdict(rows(1), rows(2)) == (True, True)
    assert verdict(rows(1), rows(2, sha256="x")) == (False, True)
    assert verdict(rows(1, resolved=False), rows(2)) == (True, False)
    assert verdict(rows(1), rows(2, stamp={"code": "b"})) == (False, False)
    assert verdict(rows(1)[:2], rows(2)) == (False, False)
    cap = dict(capped="MAX_DRAWS", sha256=None)
    assert verdict(rows(1, **cap), rows(2, **cap)) == (True, False)


def test_g5_failed_on_todays_explore_and_would_hold_on_the_older_tree():
    """The counted runs of 2026-12-26 (simulator, 10 missions an arm): G5
    FAILED under `dev`'s explore; the whole tree of `e76f81490` would have met it."""
    d = _eval("g5_gym").judge()
    on, old = d["on"], d["before-3358b"]
    assert on["G5"] is False
    assert (on["stats"]["n"], on["stats"]["errors"]) == (10, 0)
    assert on["stats"]["per_marked_dumbbell_median"] == 1.0
    assert (on["stats"]["refused"], on["stats"]["blocked"]) == (9, 25)
    assert old["G5"] is None and old["would_hold"] is True      # recorded beside it, no verdict
    assert old["stats"]["per_marked_dumbbell_median"] == 2.96
    assert (old["stats"]["refused"], old["stats"]["blocked"]) == (316, 340)
    assert (d["off"]["stats"]["refused"], d["off"]["stats"]["blocked"]) == (14, 22)


def test_g5_runs_again_what_errored_or_ran_on_other_code(monkeypatch, tmp_path):
    g5 = _eval("g5_gym")
    ran = []

    class Pool:                                          # in this process
        def __init__(self, *a, **kw): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def imap_unordered(self, fn, tasks): return map(fn, tasks)

    def job(args):
        ran.append(args[1])
        return {"arm": args[0], "k": args[1], "error": "boom" if args[1] == 4 and len(ran) < 10 else None}
    monkeypatch.setattr(g5, "RESULTS", tmp_path)
    monkeypatch.setattr(g5, "Pool", Pool)
    monkeypatch.setattr(g5, "job", job)
    monkeypatch.setattr(g5, "stamp", lambda: "one")
    path = g5.run_arm("on")
    assert sorted(ran) == list(range(10))
    g5.run_arm("on")
    assert ran[10:] == [4]                               # only the start that errored
    rows = g5.rows_of("on")
    path.write_text("".join(json.dumps(dict(r, stamp="other" if r["k"] == 7 else r["stamp"])) + "\n"
                            for r in rows))
    g5.run_arm("on")
    assert ran[11:] == [7]


def test_every_tier_has_its_dials():
    assert TIERS["T1"].gap[0] == pytest.approx(CHASSIS_W + 0.40)
    assert TIERS["T2"].gap == (0.50, 0.70)
    assert TIERS["T3"].gap == pytest.approx((CHASSIS_W + 0.10, CHASSIS_W + 0.30))
    assert TIERS["T4"].corridor_m == pytest.approx(0.331)
    assert TIERS["T5"].corridor_m == pytest.approx(0.291)


def test_a_t3_layout_keeps_its_gaps():
    lay = generate("T3", 1)
    solid = [p for p in lay.objects if not p.spec.crossable]
    assert 10 <= len(lay.objects) <= 20
    for p in solid:
        gaps = [geo.dist(p.shape(), q.shape()) for q in solid if q is not p]
        assert min(gaps) >= CHASSIS_W + 0.10 - 1e-6
        assert min(gaps) <= CHASSIS_W + 0.30 + 1e-6


def test_a_t4_corridor_is_chassis_plus_10_cm_wide():
    lay = generate("T4", 0)
    x0, _, x1, _ = lay.dials["free"][-1]                 # the corridor's last leg
    assert x1 - x0 == pytest.approx(CHASSIS_W + 0.10, abs=0.002)
    mid = (x0 + x1) / 2
    near = [p for p in lay.objects if geo.point_dist(mid, 0.9, p.shape()) < 0.5]
    assert near and all(geo.point_dist(mid, 0.9, p.shape()) >= (x1 - x0) / 2 - 1e-3 for p in near)


# ---------- G4: the gym course from the catalogue ----------

def test_g4_the_gym_course_is_one_generator_layout(clean_env):
    from sim.maps import hazard_course as hc
    w = to_grid_world(gym_1209())
    ref = hc.build_hazard_course_world()
    assert w.layout == ref.layout
    assert w.objects == ref.objects
    assert w.object_heights == ref.object_heights
    assert w.rooms == hc.ROOMS
    assert (w.x, w.y) == pytest.approx((ref.x, ref.y))
    assert math.cos(w.theta - ref.theta) == pytest.approx(1.0)
    assert all(p.kind in CATALOGUE for p in gym_1209().objects)


def test_the_gym_layout_is_solvable_for_the_exact_footprint():
    assert Planner(gym_1209()).solve() is not None


# ---------- the honesty knobs ----------

def _open_world(**kw):
    layout = ["#####", "#...#", "#...#", "#...#", "#####"]
    return GridWorld(layout=layout, rooms={}, x=2.5, y=2.5, heading=Heading.N, **kw)


def test_the_turn_shortfall_turns_less_than_the_wheels_count():
    w = _open_world()
    w.turn_shortfall = 0.45
    t0 = w.theta
    got = w.rotate(0.4)
    assert got == pytest.approx(0.4)                     # what the wheels count
    assert w.theta - t0 == pytest.approx(0.18)           # what the body did


def test_knobs_off_move_as_before():
    a, b = _open_world(), _open_world()
    OFF.apply(b, gym_1209())
    for w in (a, b):
        w.rotate(0.3)
        w.translate(0.5)
    assert (a.x, a.y, a.theta) == (b.x, b.y, b.theta)
    assert b.command_drop is None and b.turn_shortfall == 1.0


def test_a_dropped_period_moves_nothing_and_is_seeded():
    w = _open_world()
    w.command_drop = CommandDrop(1.0)
    assert w.translate(0.5) == 0.0 and w.rotate(0.3) == 0.0
    d1, d2 = CommandDrop(0.3, seed=4), CommandDrop(0.3, seed=4)
    seq = [d1.dropped(t * 0.05) for t in range(200)]
    assert seq == [d2.dropped(t * 0.05) for t in range(200)]
    assert 30 <= sum(seq) <= 90
    # Asked twice within one window, the same answer.
    assert [d1.dropped(t * 0.05 + 0.01) for t in range(200)] == seq


@pytest.mark.parametrize("wheels", [(2.0, 2.0), (-2.0, 2.0)], ids=["straight", "pivot"])
def test_a_lost_command_is_not_a_blocked_move(wheels):
    """Review: a lost period read as `blocked`, a slip against a low thing
    and a step's hold, though nothing was in the way."""
    w = _open_world()
    w.objects = {(2, 1): "sock"}
    w.object_heights = {"sock": 0.05}                    # ahead, under the lidar
    r = MockRobot(w, render=False, slip_low=True, low_steps=0.5)
    r.step(0.05)                                         # at rest: the clock moves
    w.command_drop = CommandDrop(1.0)
    r.set_wheel_velocity(*wheels)
    pose, clock = (w.x, w.y, w.theta), w.sim_time
    before = r.get_wheel_state()
    out = r.step(0.05)
    assert out["blocked"] is False
    assert (out["moved_m"], out["turned_deg"], r.slip_m, r.step_hold_s) == (0.0, 0.0, 0.0, 0.0)
    assert (w.x, w.y, w.theta) == pose and w.sim_time == pytest.approx(clock + 0.05)
    assert out["left"]["position_rad"] == before["left"]["position_rad"]
    assert w.command_drop.dropped_windows == 1
    w.command_drop = None
    assert r.step(0.05)["moved_m" if wheels[0] > 0 else "turned_deg"] != 0.0


@pytest.mark.parametrize("p,period", [(-0.1, 0.05), (1.5, 0.05), (0.1, 0.0), (math.nan, 0.05)])
def test_a_bad_drop_is_refused(p, period):
    with pytest.raises(ValueError):
        CommandDrop(p, period)


def test_a_bad_shortfall_is_refused():
    with pytest.raises(ValueError):
        Honesty(turn_shortfall=0.0)


def test_the_knobs_on_the_gym(clean_env):
    lay = gym_1209()
    w = ON.apply(to_grid_world(lay), lay, seed=3)
    assert w.detect_as["dumbbell"] == "toy car" and w.detect_as["dumbbell lying"] == "toy car"
    assert "blue running shoes" not in w.detect_as               # the target keeps its name
    assert "blue running shoes" not in w.camera_range_error.labels
    assert "dumbbell" in w.camera_range_error.labels
    assert w.turn_shortfall == 0.45 and w.command_drop.p == 0.02


# ---------- the metrics ----------

def test_a_contact_counts_once_until_the_chassis_leaves():
    lay = _gap_layout(CHASSIS_W + 0.10)
    m = RunMeter(lay)
    m.sample(1.5, 3.0, -math.pi / 2)
    assert m.contacts == 0
    y = 2.2 + 0.1265 + 0.005                    # the front 5 mm from the box row
    m.sample(0.5, y, -math.pi / 2)
    m.sample(0.5, y + 0.01, -math.pi / 2)        # still within the leave distance
    assert m.contacts == 1
    m.sample(0.5, y + 0.05, -math.pi / 2)
    m.sample(0.5, y, -math.pi / 2)
    assert m.contacts == 2


def test_a_run_row_and_the_tier_bars():
    lay = _gap_layout(CHASSIS_W + 0.10)
    m = RunMeter(lay)
    for a in ("FORWARD", "WAIT", "LEFT", "FORWARD", "STOP"):
        m.step(a)
    m.sample(1.5, 4.1, 0.0)
    m.sample(1.5, 3.1, 0.0)
    assert m.hazard(1.5, 0.45).startswith("running shoes#")
    row = m.summary("found", 12.0, shortest_m=0.8)
    assert row["turn_share"] == pytest.approx(1 / 3, abs=1e-3)
    assert row["path_ratio"] == pytest.approx(1.25)
    rows = [dict(row, turn_share=0.1)] * 19 + [dict(row, success=False, outcome="exhausted",
                                                     turn_share=0.1)]
    j = judge_tier(rows, "T1")
    assert j["stats"]["success"] == 0.95 and j["verdict"]["success"]
    assert judge_tier(rows, "T5")["verdict"] is None
