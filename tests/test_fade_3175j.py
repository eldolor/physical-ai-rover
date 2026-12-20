"""3.175.J: a carried belief fades with the time since its report, at a
half-life per class (`brain.inventory.belief_from`). The criteria (J1-J7) are
in `docs/plans/ros-alignment/3.175-memory-when-things-move.md`; these are J6
and J7, the mechanism."""

import importlib.util
import json
import math
from pathlib import Path

import pytest

import brain.inventory as inventory
from brain.inventory import (CARRY_MIN_BELIEF, DAY_S, SIM_PLACEHOLDER_HALF_LIFE_S, Inventory,
                             belief_from, fade_class)
from control.inventory_store import _for_s3
from control.mission_runner import MissionRunner
from sim.maps import build_world
from sim.mock_robot import MockRobot
from tests.conftest import mock_world_for

ROOT = Path(__file__).resolve().parents[1]
FRAME = "map-3175j"
T = 1_800_000_000.0


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def placeholders(monkeypatch):
    monkeypatch.setattr(inventory, "FADE_HALF_LIFE_S", dict(SIM_PLACEHOLDER_HALF_LIFE_S))


def _report(rows, t=T):
    rep = {"frame_id": FRAME, "carry_seq": 2, "mission_id": "m2", "candidates": [],
           "reported": [{"label": lab, "x_m": float(i), "y_m": 1.0, "belief": b}
                        for i, (lab, b) in enumerate(rows)]}
    if t is not None:
        rep["t"] = t
    return rep


def _seeded(report, now):
    inv = Inventory()
    inv.seed(FRAME, report, now=now)
    return {lm.label: lm.belief for lm in inv.landmarks}


def test_the_class_reads_the_label_then_its_last_word():
    assert fade_class("mug") == "carried"
    assert fade_class(" Red Mug ") == "carried"
    assert fade_class("desk chair") == "sometimes"       # listed whole before its last word
    assert fade_class("chair") == "furniture"
    assert fade_class("sofa") == "furniture"
    assert fade_class("glasses") == "unknown"
    assert fade_class("") == "unknown" and fade_class(None) == "unknown"


def test_belief_halves_every_half_life_of_its_class():
    h = SIM_PLACEHOLDER_HALF_LIFE_S
    assert belief_from(0.96, "mug", T, T + DAY_S, h) == pytest.approx(0.48)
    assert belief_from(0.96, "trash can", T, T + 14 * DAY_S, h) == pytest.approx(0.48)
    assert belief_from(0.96, "sofa", T, T + 365 * DAY_S, h) == pytest.approx(0.48)
    assert belief_from(0.96, "glasses", T, T + 3 * DAY_S, h) == pytest.approx(0.48)
    assert belief_from(0.96, "mug", T, T + 2 * DAY_S, h) == pytest.approx(0.24)


@pytest.mark.parametrize("t, now", [(None, T), (T, None), (float("nan"), T), (T, float("inf")),
                                    (True, T), ("1800000000", T)])
def test_no_time_on_either_side_fades_nothing(t, now):
    assert belief_from(0.9, "mug", t, now, SIM_PLACEHOLDER_HALF_LIFE_S) == 0.9


def test_a_clock_set_back_fades_nothing():
    assert belief_from(0.9, "mug", T, T - DAY_S, SIM_PLACEHOLDER_HALF_LIFE_S) == 0.9


@pytest.mark.parametrize("rates", [{}, {"furniture": DAY_S}, {"carried": 0}, {"carried": -1.0},
                                   {"carried": float("nan")}, {"carried": None}])
def test_a_class_with_no_usable_half_life_does_not_fade(rates):
    assert belief_from(0.9, "mug", T, T + 30 * DAY_S, rates) == 0.9


def test_dev_has_no_rates_so_a_timed_report_seeds_as_an_untimed_one():
    """J7: `FADE_HALF_LIFE_S` empty (dev until 3.175.D) changes nothing."""
    assert inventory.FADE_HALF_LIFE_S == {}
    rows = [("mug", 0.95), ("sofa", 0.9), ("keys", 0.6)]
    assert _seeded(_report(rows), T + 365 * DAY_S) == _seeded(_report(rows, t=None), None)


def test_the_seed_fades_each_row_and_drops_one_under_the_carry_bar(placeholders):
    got = _seeded(_report([("mug", 0.95), ("trash can", 0.95), ("sofa", 0.95)]), T + DAY_S)
    assert "mug" not in got                                   # 0.475: not carried
    assert got["trash can"] == pytest.approx(0.95 * 2 ** (-1 / 14), abs=1e-6)
    assert got["sofa"] == pytest.approx(0.95 * 2 ** (-1 / 365), abs=1e-6)
    assert 0.95 * 0.5 < CARRY_MIN_BELIEF


def test_a_report_with_no_time_is_never_faded(placeholders):
    rows = [("mug", 0.95), ("trash can", 0.85)]
    assert _seeded(_report(rows, t=None), T + 30 * DAY_S) == {"mug": pytest.approx(0.95),
                                                              "trash can": pytest.approx(0.85)}


def test_the_report_saves_its_time_only_when_given_one():
    inv = Inventory()
    assert "t" not in inv.report()
    assert inv.report(now=T + 0.12345)["t"] == round(T + 0.12345, 3)
    assert "t" not in inv.report(now=float("nan"))


def test_fading_each_report_from_its_own_time_composes_along_a_chain(placeholders):
    """Exponential survival forgets its past: a row carried and not seen,
    saved and carried again, has faded for the whole time since the first
    report (the saved belief is rounded to 3 places)."""
    inv = Inventory()
    inv.seed(FRAME, _report([("trash can", 0.95)]), now=T + 3 * DAY_S)
    again = inv.report(now=T + 3 * DAY_S)
    assert again["t"] == T + 3 * DAY_S
    got = _seeded(dict(again, frame_id=FRAME), T + 10 * DAY_S)
    assert got["trash can"] == pytest.approx(0.95 * 2 ** (-10 / 14), abs=1e-3)


def test_the_s3_copy_keeps_no_time():
    """J7: the S3 copy keeps no more than it did before 3.175.J."""
    rep = Inventory().report(now=T)
    assert "t" in rep and "t" not in _for_s3(rep)


def test_old_form_reports_read_as_dev_did_with_the_placeholders_on(placeholders):
    """J6: 3.175.I's 200 old-form reports (no `t`), seeded a year later with
    the placeholders on, give what dev 15ebf960e froze before 3.175.I."""
    old = _load("old_reports_3175", "evaluations/memory-moved-3175/old_reports.py")
    ref = json.loads((ROOT / "evaluations/memory-moved-3175/old-reports-ref-15ebf960e.json").read_text())
    got = [old.answer(r, now=T + 365 * DAY_S) for r in old.draw()]
    assert len(got) == 200
    assert sum(g != r for g, r in zip(got, ref)) == 0


def _runner(prior, clock):
    grid = build_world("scaled_house")
    robot = MockRobot(grid, render=False)
    world = mock_world_for(robot)
    get_pose = world.get_pose
    world.get_pose = lambda: (lambda p: dict(p, frame_id=FRAME) if p.get("usable") else p)(get_pose())
    runner = MissionRunner(robot, target_object="unicorn", max_steps=3, policy="frontier",
                           world=world)
    runner.inventory_prior = lambda frame_id: prior if frame_id == FRAME else None
    runner.report_wall_clock = clock
    return runner


def test_the_runner_fades_at_its_wall_clock_and_stamps_its_report(placeholders):
    """J7: the runner seeds with `report_wall_clock()` as `now` and saves it
    as the report's `t`."""
    now = [T + 7 * DAY_S]
    runner = _runner(_report([("trash can", 0.95), ("mug", 0.95)]), lambda: now[0])
    runner.start()
    while runner.tick():
        pass
    carried = {lm.label: lm.belief for lm in runner.inventory.landmarks if lm.carried}
    assert set(carried) == {"trash can"}
    assert carried["trash can"] == pytest.approx(0.95 * 2 ** (-0.5), abs=1e-6)
    now[0] += 60.0
    assert runner.inventory_report()["t"] == T + 7 * DAY_S + 60.0


def test_the_runner_defaults_to_the_epoch_clock():
    import time
    robot = MockRobot(build_world("scaled_house"), render=False)
    runner = MissionRunner(robot, target_object="unicorn", max_steps=1, policy="frontier",
                           world=mock_world_for(robot))
    assert runner.report_wall_clock is time.time
    assert math.isfinite(runner.report_wall_clock())
