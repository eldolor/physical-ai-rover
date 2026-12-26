# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.376.F: the rear corners asked again with the body nearest the car
(`docs/plans/ros-alignment/3.376-reverse-refused.md`, "Step F").

The harness only: the CAD's outline, the slipping wheels, the fresh starts and
the lines, each checked before the sweep runs. The recorded counts are pinned
here after it.
"""

import csv
import importlib.util
import json
import math
import multiprocessing
import os
import sys
from multiprocessing.pool import ThreadPool
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
EVAL = ROOT / "evaluations" / "reverse-refused-376"
D2 = ROOT / "evaluations" / "mujoco-3329" / "rover" / "results" / "20261206-07" / "runs.csv"


def _load(name, file):
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, EVAL / file)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
    return sys.modules[name]


@pytest.fixture
def again(monkeypatch):
    """`rear_again.py`, which imports its neighbors by their bare names: lent
    for the test only (many folders ship a `sweep.py`)."""
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.setitem(sys.modules, "sweep", _load("sweep_376", "sweep.py"))
    monkeypatch.setitem(sys.modules, "rear_corners", _load("rear_corners_376", "rear_corners.py"))
    return _load("rear_again_376", "rear_again.py")


def _beside_a_wall(x=1.5, deg=-90.0):
    from tests.drop_sweep import world_of
    layout = ["#" * 20] + ["#" + "." * 18 + "#" for _ in range(18)] + ["#" * 20]
    return world_of(layout, x, 10.0, math.radians(deg))


def _robot(again, world, slip, mast=None):
    from tests.tight_home_sweep import rover_mock_class
    car = again.Car(slip)
    car.world(world)
    sweep = sys.modules["sweep"]
    base = sweep.shadowed_rover_class(mast) if mast else rover_mock_class()
    return car.body(base)(world, render=False, exact_verbs=True)


def test_the_slip_and_the_rate_are_the_recorded_ones(again):
    rows = [r for r in csv.DictReader(D2.open())
            if r["condition"].startswith("D2") and r["outcome"] == "done"]
    assert len(rows) == 15
    by = {}
    for r in rows:
        by.setdefault(r["condition"], []).append(
            (float(r["wheel_angle_left_deg"]), float(r["lidar_turn_left_deg"])))
    ratios = [sum(a for a, _ in v) / sum(b for _, b in v) for v in by.values()]
    assert min(ratios) <= again.SLIP <= max(ratios)
    # The body then turns at 31 degrees a second, as the lidar had it past the start.
    assert math.degrees(again.VERB_RAD_S) / again.SLIP == pytest.approx(30.7, abs=0.1)


def test_a_verbs_wheels_are_the_rovers(again):
    import threading
    from types import SimpleNamespace

    from robot.hardware_robot import HardwareRobot
    from sim.mock_robot import TRACK_WIDTH_M, WHEEL_RADIUS_M
    car = SimpleNamespace(_last_ms=None, _lock=threading.Lock(), _fresh=lambda: True,
                          _track_m=TRACK_WIDTH_M, wheel_radius_m=WHEEL_RADIUS_M)
    robot = _robot(again, _beside_a_wall(10.0), again.SLIP)
    for action in ("LEFT", "RIGHT"):
        want = HardwareRobot.verb_plan(car, action, angle=90)
        got = robot.verb_plan(action, angle=90)
        assert [got[k] for k in ("left_rad_s", "right_rad_s", "target")] == pytest.approx(
            [want[k] for k in ("left_rad_s", "right_rad_s", "target")])


@pytest.mark.parametrize("slip", (1.0, 2.24))
@pytest.mark.parametrize("way", (1, -1))
def test_the_wheels_count_more_than_the_body_turns(again, slip, way):
    world = _beside_a_wall(10.0)
    robot = _robot(again, world, slip)
    th, t = world.theta, world.sim_time
    (robot.turn_left if way > 0 else robot.turn_right)(90)
    body = -math.degrees((world.theta - th + math.pi) % (2 * math.pi) - math.pi)
    w = robot.get_wheel_state()
    wheels = math.degrees((w["right"]["position_rad"] - w["left"]["position_rad"])
                          * w["wheel_radius_m"] / w["track_width_m"])
    assert wheels == pytest.approx(90.0 * way, abs=0.01)
    assert body == pytest.approx(90.0 * way / slip, abs=0.01)
    assert robot.get_odometry()["heading_deg"] == pytest.approx(-90.0 * way % 360.0, abs=0.01)
    assert world.sim_time - t == pytest.approx(90.0 / math.degrees(again.VERB_RAD_S), abs=0.01)


def test_the_outline_that_collides_is_the_cads(again):
    # Its corners turn at 16.59 cm, less the 0.2 cm skin; the rectangle's at 17.13.
    from sim.grid_world import OUTLINE_SKIN_CM
    assert again.RADIUS * 30.0 == pytest.approx(16.59, abs=0.01)
    inner = again.smaller(again.rc.CAD_OUTLINE_CM, OUTLINE_SKIN_CM)
    assert max(p[0] for p in inner) == pytest.approx(12.35) and max(p[1] for p in inner) == pytest.approx(11.32)
    for center_cm, stops in ((16.8, False), (16.0, True)):
        world = _beside_a_wall(1.0 + center_cm / 30.0)
        robot = _robot(again, world, 1.0)
        robot.turn_left(90)
        turned = abs(math.degrees((world.theta + math.pi / 2 + math.pi) % (2 * math.pi) - math.pi))
        assert (turned < 89.0) is stops
        # A turn the wall stopped reads as a contact, and one it did not never does.
        assert (again.Car.gap_cm(world) == 0.0) is stops


def test_the_gap_is_the_brute_force_one(again):
    import random

    import tests.footprint_sweep as fs
    from sim.maps import build_world
    world, rng, n = build_world("complex_house"), random.Random(3), 0
    while n < 60:
        x, y = rng.uniform(2, len(world.layout[0]) - 2), rng.uniform(2, len(world.layout) - 2)
        th = rng.uniform(-math.pi, math.pi)
        squares = fs.occupied_near(world, x, y, 1.5)
        if not squares:
            continue
        n += 1
        brute = min(fs.gap(again.placed(again.CAD, x, y, th), B) for B in squares) * 30.0
        assert again.cad_gap_cm(world, x, y, th) == pytest.approx(brute, abs=1e-9)


def test_the_collision_agrees_with_the_gap(again):
    # Overlap by the skinned outline is a gap of 0; a gap over 0 is no overlap.
    import random

    from sim.maps import build_world
    world, rng, seen = build_world("complex_house"), random.Random(4), {True: 0, False: 0}
    car = again.Car(1.0)
    for _ in range(3000):
        x, y = rng.uniform(2, len(world.layout[0]) - 2), rng.uniform(2, len(world.layout) - 2)
        world.theta = rng.uniform(-math.pi, math.pi)
        hit, gap = car.overlaps(world, x, y), again.cad_gap_cm(world, x, y, world.theta)
        assert not (hit and gap > 0.0)
        seen[hit] += 1
    assert min(seen.values()) > 100


def test_the_starts_are_fresh(again):
    fresh, used = again.fresh_starts(), again.used_cells()
    assert len(fresh) == len({s[:2] for s in fresh}) == 40 and len(used) == 40
    assert not {s[:2] for s in fresh} & used
    assert fresh == again.fresh_starts()


def test_the_limit_is_the_missions(again):
    import yaml
    conf = yaml.safe_load((ROOT / "config" / "robot.yaml").read_text())
    assert again.LIMIT_S == conf["brain"]["mission_time_limit_s"]


def _row(rear=0, under=0, needed=1, seed=0):
    return {"seed": seed, "starts": [{"rear": True}] * rear, "needed_vets": needed,
            "turns": [{"rear_under_bar": True}] * under}


@pytest.mark.parametrize("rows, said", (
    ([_row(rear=3)] * 2 + [_row()] * 38, "real"),
    ([_row(rear=9)] + [_row()] * 39, "undecided"),
    ([_row(under=1)] + [_row()] * 39, "undecided"),
    ([_row()] * 10 + [_row(needed=0)] * 30, "not shown"),
    ([_row()] * 9 + [_row(needed=0)] * 31, "undecided")))
def test_the_lines(again, rows, said):
    assert again.verdict_of(rows)["verdict"] == said


def test_the_slipping_arm_decides_real(again):
    assert again.overall("real", "not shown") == "real"
    assert again.overall("not shown", "not shown") == "not shown"
    assert again.overall("not shown", "real") == again.overall("undecided", "real") == "undecided"


def test_part_2_is_refused_unless_real(again):
    for v in ("not shown", "undecided", "stopped"):
        with pytest.raises(SystemExit):
            again.part_2({}, {"verdict": v})


def test_the_pick_takes_the_least_to_build_then_the_shortest_window(again):
    ok = {k: {"passes": True} for k in again.RULES}
    table = {"slip": dict(ok), "grip": dict(ok)}
    assert again.pick(table, ["slip", "grip"]) == {"heading": "wheels", "window_s": 5.0}
    for w in again.WINDOWS_S:
        table["slip"][again.m_key(w, again.SLIP)] = {"passes": False}
    table["slip"][again.m_key(5.0, 0.9)] = {"passes": False}
    assert again.pick(table, ["slip"]) == {"heading": "wheels corrected", "window_s": 10.0}
    assert again.pick(table, ["grip"]) == {"heading": "wheels", "window_s": 5.0}


def _watched_turn(again, slip, mast, side):
    """A verb beside a wall through the server's own vet, the observer on."""
    from types import SimpleNamespace

    from robot.safety import SafetyController, SafetyViolation
    world = _beside_a_wall(1.5, -90.0 * side)
    robot = _robot(again, world, slip, mast)
    server = SafetyController(robot, 20.0)
    obs = again.Observer(slip)
    obs.attach(world, robot, SimpleNamespace(safety=server, phase=None, err=0.0))
    step, touching = robot.step, [False]

    def watched(dt):
        before, t0 = (world.x, world.y, world.theta), world.sim_time
        out = step(dt)
        gap = again.Car.gap_cm(world)
        obs.stepped(before, t0, gap, gap <= 0.0 and not touching[0])
        touching[0] = gap <= 0.0
        return out
    robot.step = watched
    action = "RIGHT" if side > 0 else "LEFT"      # away from the wall: a rear corner swings in
    with obs.verb(action):
        try:
            server.check_and_execute(action, angle=90)
        except SafetyViolation:
            pass
    return obs.result()


@pytest.mark.parametrize("slip", (1.0, 2.24))
@pytest.mark.parametrize("side", (1, -1))
def test_with_no_mast_the_guard_keeps_the_cads_corner_off_the_wall(again, slip, side):
    out = _watched_turn(again, slip, None, side)
    assert out["starts"] == [] and out["needed_vets"] == 0
    assert out["turns"] and not any(t["under_bar"] for t in out["turns"])


@pytest.mark.parametrize("slip", (1.0, 2.24))
@pytest.mark.parametrize("side", (1, -1))
def test_the_observer_books_a_hidden_corner_as_one(again, slip, side):
    out = _watched_turn(again, slip, "full", side)
    (s,), (t,) = out["starts"], out["turns"]
    assert s["rear"] and s["vetted"] and s["touches_itself"] and out["needed_vets"] > 0
    assert t["rear_contact"] and t["rear_under_bar"]
    assert abs(s["wheels_deg_s"] / s["body_deg_s"]) >= slip - 0.05
    # The true heading's memory would have stopped it with the bar kept.
    assert t["rules"][again.m_key(5.0, 1.0)]["clear"]
    # The corner itself, on the side it is on: 146.8 degrees from the lidar.
    assert s["bearing_deg"] == pytest.approx(-146.8 * side, abs=0.5)
    assert s["left_cm"] * side == pytest.approx(10.85, abs=0.06) and s["ahead_cm"] < -12.0
    assert out["rectangle_starts"] == 1
    assert json.dumps(out)


def test_a_rear_corner_under_the_bar_is_seen_past_a_nearer_front_one(again):
    # The rear part of the outline has a gap of its own: 0.6 cm at a rear
    # corner counts though a front corner is at 0.3.
    from tests.drop_sweep import world_of
    layout = ["#" * 20] + ["#" + "." * 18 + "#" for _ in range(18)] + ["#" * 20]
    lean = math.radians(1.0)
    world = world_of(layout, 1.0 + 11.95 / 30.0, 10.0, -math.pi / 2 - lean)
    whole = again.cad_gap_cm(world, world.x, world.y, world.theta)
    rear = again.cad_gap_cm(world, world.x, world.y, world.theta, again.REAR)
    assert 0.0 < whole < rear < again.G_BAR_CM
    assert abs(again.off_ahead_deg(again.nearest_point(world, (world.x, world.y, world.theta))[0])) < 90.0
    # And at any pose it is never nearer than the outline it is a part of.
    world.theta = 0.7
    assert again.cad_gap_cm(world, world.x, world.y, 0.7, again.REAR) >= again.cad_gap_cm(
        world, world.x, world.y, 0.7)


def test_a_stop_after_the_corner_touched_prevents_nothing(again):
    turn = {"contact": True, "rear_contact": True, "under_bar": True, "deg": 40.0,
            "began_in_contact": False}
    rows = [{"turns": [{**turn, "rules": {"M": {"clear": ok, "first": False, "stuck": False,
                                                "opening": False, "lost_deg": 1.0}}}]}
            for ok in (True, False)] + [{"turns": [{**turn, "rules": {}}]}]
    got = again.rule_row("M", rows)
    assert (got["contact_turns"], got["contact_turns_left"], got["passes"]) == (3, 2, False)


def test_a_turn_that_began_in_contact_is_no_turn_with_room(again):
    turn = {"contact": False, "rear_contact": False, "under_bar": False, "deg": 40.0,
            "rules": {"M": {"clear": True, "first": True, "stuck": False, "opening": False,
                            "lost_deg": 40.0}}}
    rows = [{"turns": [{**turn, "began_in_contact": True}] * 3
             + [{**turn, "began_in_contact": False, "rules": {}}]}]
    got = again.rule_row("M", rows)
    assert (got["turns_with_room"], got["stopped"], got["passes"]) == (1, 0, True)


def test_in_contact_only_the_way_out_is_free(again):
    # A rear corner 0.1 cm in the wall on the left: right deeper, left out.
    world = _beside_a_wall(1.0 + 16.0 / 30.0)
    lo, hi = 0.0, 45.0
    for _ in range(40):
        mid = (lo + hi) / 2
        th = -math.pi / 2 + math.radians(mid)
        lo, hi = (lo, mid) if again.signed_gap_cm(world, world.x, world.y, th) < -0.1 else (mid, hi)
    pose = (world.x, world.y, -math.pi / 2 + math.radians(lo))
    assert again.cad_gap_cm(world, *pose) == 0.0
    assert again.free_deg(world, pose, -1) == 0
    assert again.free_deg(world, pose, 1) >= 5


def test_part_2_is_refused_on_other_rows(again, tmp_path, monkeypatch):
    for a in again.ARMS:
        (tmp_path / f"{a}.json").write_text(json.dumps({"code": "x", "rows": []}))
    out = tmp_path / "out.json"
    out.write_text(json.dumps({"part_1": {"verdict": "real"}}))
    monkeypatch.setattr(again, "judge", lambda arms: {"verdict": "undecided"})
    with pytest.raises(SystemExit, match="other rows"):
        again.main(["", "part2", str(tmp_path), str(out)])


def _fake_run(case):
    if case[0] == 2 and not Path(case[3]).exists():
        raise RuntimeError("stopped")
    return {"seed": case[0], "wall_s": 0.0}


@pytest.fixture
def no_fork(again, monkeypatch):
    """`run_arm`'s pool as threads. Forked from a pytest worker, which has
    threads of its own, a child can wait forever for a lock one of them held
    (3.376.G: a push gate hung for 2 h)."""
    def fork():
        raise AssertionError("a pytest worker was forked")
    monkeypatch.setattr(os, "fork", fork)
    monkeypatch.setattr(multiprocessing, "get_context",
                        lambda method: SimpleNamespace(Pool=ThreadPool))
    # The pool's initializer turns logging off, here for the whole worker.
    monkeypatch.setattr(sys.modules["sweep"], "_quiet", lambda: None)


def test_a_stopped_arm_keeps_its_rows_and_goes_on(again, no_fork, tmp_path):
    cases = [(i, None, "slip", str(tmp_path / "go")) for i in range(4)]
    with pytest.raises(RuntimeError):
        again.run_arm("slip", tmp_path, 1, cases, _fake_run)
    log = tmp_path / "slip.rows.jsonl"
    kept = [json.loads(x)["row"]["seed"] for x in log.read_text().splitlines() if x]
    assert kept[:2] == [0, 1] and not (tmp_path / "slip.json").exists()
    log.write_text(log.read_text() + '{"code": "cut sho')
    (tmp_path / "go").touch()
    again.run_arm("slip", tmp_path, 2, cases, _fake_run)
    assert [r["seed"] for r in again.read_arms(tmp_path, ["slip"])["slip"]] == [0, 1, 2, 3]
    log.write_text(json.dumps({"code": "another", "row": {"seed": 0}}) + "\n")
    with pytest.raises(SystemExit):
        again.run_arm("slip", tmp_path, 1, cases, _fake_run)


def _arm(again, starts=(), capped=False, drops=None, contacts=0):
    fresh = again.fresh_starts()
    rows = [{"seed": i, "start": list(s[:3]), "capped": False, "track_drops": {}, "starts": [],
             "contact_starts": 0} for i, s in enumerate(fresh)]
    rows[0].update(starts=list(starts), capped=capped, track_drops=drops or {}, contact_starts=contacts)
    return rows


def test_each_stop_rule_stops(again):
    ok = {"turning": True, "vetted": True, "rear": True, "touches_itself": True}
    assert again.stops({"slip": _arm(again, [ok], contacts=1), "slip_nomast": _arm(again)}) == []
    moved = _arm(again)
    moved[3]["start"] = [1.5, 1.5, 0]
    for arm, rows in (("grip_nomast", _arm(again, contacts=1)),
                      ("slip", _arm(again, [{**ok, "vetted": False}])),
                      ("slip", _arm(again, [{**ok, "touches_itself": False}])),
                      ("slip", _arm(again, capped=True)),
                      ("slip", _arm(again, drops={"unwatched motion": 1})),
                      ("grip", moved), ("grip", _arm(again)[:39])):
        assert again.stops({arm: rows}), arm


# ---------------- as recorded: the simulator, 2026-12-22 ----------------

@pytest.fixture(scope="module")
def rec():
    return json.loads((EVAL / "rear-376f.json").read_text())


def test_part_1_as_recorded(again, rec):
    part = rec["part_1"]
    assert part["stops"] == [] and part["verdict"] == "real"
    assert part["lines"] == {
        "slip": {"runs": 40, "runs_with_a_rear_contact": 9, "runs_that_needed_the_guard": 25,
                 "runs_with_a_rear_corner_under_the_bar": 19, "verdict": "real"},
        "grip": {"runs": 40, "runs_with_a_rear_contact": 24, "runs_that_needed_the_guard": 34,
                 "runs_with_a_rear_corner_under_the_bar": 32, "verdict": "real"}}
    arms = part["arms"]
    assert {a: (v["starts_of_contact"], v["rear_starts"]) for a, v in arms.items()} == {
        "slip": (14, 14), "grip": (35, 35), "slip_nomast": (0, 0), "grip_nomast": (0, 0)}
    for a in again.JUDGED:
        per_run = arms[a]["rear_starts_per_run"]
        assert len(per_run) == 40 and sum(n > 0 for n in per_run) == part["lines"][a]["runs_with_a_rear_contact"]
    assert [arms[f"{a}_nomast"]["least_gap_cm"] for a in again.JUDGED] == [1.17, 1.17]
    # Shallow: with the recorded slip none survives an outline 0.75 cm smaller.
    left = arms["slip"]["still_touch_starts_and_runs"]
    assert [left[f"{m} cm smaller"] for m in (0.25, 0.5, 0.75)] == [[7, 6], [3, 3], [0, 0]]


def test_part_2_as_recorded_picks_nothing(again, rec):
    part = rec["part_2"]
    assert part["judged_in"] == ["slip", "grip"] and part["pick"] is None
    assert part["pick"] == again.pick(part["rules"], part["judged_in"])
    assert part["causes"] == {
        "slip": {"2 guard spoke": 9, "5 hidden, seen to 10 s before": 5},
        "grip": {"2 guard spoke": 26, "5 hidden, seen to 10 s before": 9}}
    for a, slip in (("slip", again.SLIP), ("grip", 1.0)):
        rules = part["rules"][a]
        assert not any(r["passes"] for r in rules.values())
        # Every one of them fails the way-out line; the contacts are not why.
        assert all(r["left_no_way_to_turn"] > 0 for r in rules.values())
        assert all(rules[again.m_key(w, e)]["contact_turns_left"] == 0
                   for w in again.WINDOWS_S for e in (1.0, slip, *again.SPREAD))
        assert all(rules[again.m_key(w, 1.0)]["stopped_share"] <= again.STOPPED_SHARE
                   for w in again.WINDOWS_S)
    key = again.m_key(5.0, 1.0)
    assert [part["rules"][a][key]["left_no_way_to_turn"] for a in ("slip", "grip")] == [137, 190]
    wheels = part["rules"]["slip"]
    assert min(wheels[again.m_key(w, again.SLIP)]["stopped_share"] for w in again.WINDOWS_S) == 0.097
    began = rec["added_after_part_2_was_read"]["stuck_turns_began_at"][key]
    assert [began[a]["began_at_the_bar_or_more"] for a in again.JUDGED] == [27, 55]
    assert [began[f"{a}_nomast"]["turns"] for a in again.JUDGED] == [0, 0]


def test_the_record_holds_no_place(rec):
    # Counts and body-frame numbers only: no map, no scan, no pose.
    def keys(x):
        for k, v in (x.items() if isinstance(x, dict) else enumerate(x) if isinstance(x, list) else ()):
            yield str(k)
            yield from keys(v)
    assert not {"start", "from", "ranges_m", "layout", "goal", "x", "y"} & set(keys(rec))
