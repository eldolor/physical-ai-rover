# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_real_sightings_3460.py -- 3.460: a real detector's sightings in the
object memory. Step B: `Inventory.observe()` takes the names the detector was
asked for, ranges a thing under the lidar's plane by the floor under its box,
and estimates its height. The bars are in
docs/plans/ros-alignment/3.460-real-sightings-memory.md; the numbers pinned at
the bottom are evaluations/real-sightings-3460/'s. Simulator: no detector runs
here, this is the wiring.
"""
import hashlib
import json
import logging
import math
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from brain import inventory as inv
from brain.arrival import FLOOR_PAST_M
from brain.floor_eye import floor_camera_of, floor_contact
from brain.inventory import Inventory
from control.brain_config import load_brain_config
from tests.test_inventory import _pose, _scan

CAMERA = floor_camera_of(load_brain_config())
W, H = 640.0, 480.0
RECORDS = Path(__file__).resolve().parents[1] / "evaluations" / "real-sightings-3460"


def _row(ahead_m, up_m):
    """The image row of a point `ahead_m` of the lens and `up_m` off the floor."""
    f = (W / 2) / math.tan(math.radians(CAMERA["hfov_deg"]) / 2)
    p = math.radians(CAMERA["mount_pitch_deg"])
    drop = CAMERA["height_m"] - up_m
    return H / 2 + f * ((drop * math.cos(p) - ahead_m * math.sin(p))
                        / (ahead_m * math.cos(p) + drop * math.sin(p)))


def _det(label, range_m, *, top_m=0.05, foot_m=0.0, **more):
    """Dead ahead, `range_m` from the centre, `foot_m` to `top_m` off the floor."""
    ahead = range_m - CAMERA["ahead_m"]
    return {"label": label, "bearing_deg": 0.0,
            "box": [W / 2 - 15, max(0.0, _row(ahead, top_m)), W / 2 + 15, _row(ahead, foot_m)],
            "image_size": [W, H], "tilt_deg": 0.0, "tilt_known": True, **more}


def _seen(dets, scan, edge=None, **kw):
    i = Inventory(edge_gap_m=edge)
    i.observe(dets, _pose(), scan, floor_camera=CAMERA, **kw)
    return i


def _ranges(i):
    return [round(-lm.y, 2) for lm in i.landmarks]


def _carried(*rows, hits=6, belief=0.98):
    """An inventory started from an earlier mission's landmarks, 2 m ahead."""
    i = Inventory()
    rows = [{"label": r, "x_m": 0.0, "y_m": -2.0, "belief": belief, "votes": {r: hits}}
            if isinstance(r, str) else r for r in rows]
    assert i.seed("f1", {"frame_id": "f1", "carry_seq": 3, "reported": rows}) == len(rows)
    return i


def _look(i, n=4, dets=(), **kw):
    """`n` looks at 2 m ahead from new viewpoints, nothing in the way."""
    for k in range(n):
        i.observe(list(dets), {**_pose(x=0.55 * (k % 2), y=0.02 * k), "frame_id": "f1"},
                  _scan(default=4.0), **kw)


def _state(i):
    return [(lm.score, lm._pending_miss, lm._miss_pose, set(lm._missed)) for lm in i.landmarks]


# ---------- trap 1: it would forget ----------

def test_a_find_for_keys_does_not_forget_the_backpack():
    i = _carried("backpack")
    before = _state(i)
    _look(i, asked=["keys"])
    assert _state(i) == before and i.report()["reported"]


def test_what_was_asked_for_and_not_seen_is_lowered():
    i = _carried("keys")
    _look(i, 1, asked=["keys"])
    assert i.landmarks[0].belief == pytest.approx(inv.STALE_BELIEF)
    _look(i, 4, asked=["keys"])
    assert i.landmarks[0].misses >= 2 and i.landmarks[0].belief < inv.STALE_BELIEF


def test_no_list_is_every_name_and_an_empty_list_is_none():
    every, none = _carried("backpack"), _carried("backpack")
    before = _state(none)
    _look(every)
    _look(none, asked=[])
    assert every.landmarks[0].belief < inv.REPORT_BELIEF
    assert _state(none) == before


def test_an_unasked_look_uses_up_no_viewpoint():
    """The same pose, asked at last, is still a first look."""
    i = _carried("keys")
    _look(i, 1, asked=["wallet"])
    assert i.landmarks[0]._miss_pose is None
    _look(i, 1, asked=["keys"])
    assert i.landmarks[0].belief == pytest.approx(inv.STALE_BELIEF)


def test_an_unasked_look_leaves_a_pending_miss_pending():
    i = _carried("keys")
    _look(i, 1, asked=["keys"])
    held = i.landmarks[0]._pending_miss
    assert held is not None
    for x, y in ((0.55, 0.0), (0.0, -0.6)):
        i.observe([], {**_pose(x=x, y=y), "frame_id": "f1"}, _scan(default=4.0), asked=["cup"])
    assert i.landmarks[0]._pending_miss == held and not i.landmarks[0].misses


def test_the_detector_did_not_run_is_no_miss_whatever_was_asked():
    i = _carried("keys")
    before = _state(i)
    for k in range(4):
        i.observe(None, {**_pose(x=0.6 * k), "frame_id": "f1"}, _scan(default=4.0), asked=["keys"])
    assert _state(i) == before and i.frames == 0


@pytest.mark.parametrize("asked, missed", [
    (["red backpack"], False), (["backpack"], True), ([" BackPack "], True),
    (["pack"], False), ("backpack", True), (["keys", "backpack"], True)])
def test_names_are_compared_whole(asked, missed):
    i = _carried("backpack")
    _look(i, asked=asked)
    assert (i.landmarks[0].belief < inv.REPORT_BELIEF) is missed


@pytest.mark.parametrize("votes, asked, missed", [
    ({"shoes": 4, "slippers": 3}, ["shoes"], False),        # either name may be its own
    ({"shoes": 4, "slippers": 3}, ["slippers"], False),
    ({"shoes": 4, "slippers": 3}, ["shoes", "slippers"], True),
    ({"shoes": 9, "slippers": 1}, ["shoes"], True),         # one stray vote protects nothing
    ({"shoes": 9, "slippers": 1}, ["slippers"], False),
    ({"shoes": 3, "slippers": 3, "towel": 3}, ["shoes", "slippers"], False)])
def test_a_landmark_with_two_names(votes, asked, missed):
    i = _carried({"label": "shoes", "x_m": 0.0, "y_m": -2.0, "belief": 0.98, "votes": votes})
    _look(i, asked=asked)
    assert (i.landmarks[0].belief < inv.REPORT_BELIEF) is missed


# ---------- trap 2: it would put low things on the wall ----------

def test_keys_go_on_the_floor_and_not_on_the_wall():
    i = _seen([_det("keys", 1.2)], _scan({0: 3.0}))
    assert _ranges(i) == [pytest.approx(1.2, abs=0.02)]


def test_without_the_camera_it_is_the_lidar_as_before():
    i = Inventory()
    i.observe([_det("keys", 1.2)], _pose(), _scan({0: 3.0}))
    assert _ranges(i) == [3.0]
    assert not {"height_m", "range_from"} & set(i.report()["candidates"][0])


@pytest.mark.parametrize("gap", [0.05, FLOOR_PAST_M - 0.05])
def test_a_lidar_range_close_behind_the_floor_contact_stands(gap):
    i = _seen([_det("box", 1.2, top_m=0.3)], _scan({0: 1.2 + gap}))
    assert _ranges(i) == [pytest.approx(1.2 + gap, abs=0.01)]


def test_a_thing_on_a_shelf_keeps_the_lidars_range():
    """Its foot is 10 cm up, so the floor under its box is behind it."""
    i = _seen([_det("clock", 0.9, foot_m=0.1, top_m=0.3)], _scan({0: 0.9}))
    assert _ranges(i) == [pytest.approx(0.9, abs=0.01)]


def test_past_the_casts_reach_it_is_a_bearing_that_spares_a_miss():
    """Keys 2.5 m off with the wall at 3.8: neither range is theirs."""
    i = _carried({"label": "keys", "x_m": 0.0, "y_m": -2.5, "belief": 0.98, "votes": {"keys": 5}})
    before = _state(i)
    for y in (0.0, -0.55, 0.0, -0.55):
        i.observe([_det("keys", 2.5 + y)], {**_pose(y=y), "frame_id": "f1"}, _scan(default=3.8),
                  asked=["keys"], floor_camera=CAMERA)
    assert i.unplaced == 4 and len(i.landmarks) == 1 and _state(i) == before


def test_past_the_casts_reach_a_nearer_return_is_not_the_keys_either():
    """A jamb at 1.2 m in the gate, the keys 2.5 m off."""
    i = _seen([_det("keys", 2.5)], _scan({0: 1.2}))
    assert not i.landmarks and i.unplaced == 1


def test_a_tall_thing_past_the_casts_reach_keeps_the_lidars_range():
    i = _seen([_det("chair", 2.5, top_m=0.8)], _scan({0: 2.5}))
    assert _ranges(i) == [pytest.approx(2.5, abs=0.01)]


@pytest.mark.parametrize("top, placed", [(0.05, False), (0.10, False), (0.14, True), (0.30, True)])
def test_past_the_reach_the_lidar_must_have_been_able_to_hit_it(top, placed):
    """M216: the two ranges agree, by chance for a thing under the plane."""
    i = _seen([_det("thing", 2.5, top_m=top)], _scan({0: 2.6}))
    assert bool(i.landmarks) is placed and i.unplaced == (not placed)


def test_within_the_reach_the_top_decides_nothing():
    i = _seen([_det("shoe", 1.2, top_m=0.10)], _scan({0: 1.3}))
    assert _ranges(i) == [pytest.approx(1.3, abs=0.01)]


@pytest.mark.parametrize("change", ["top", "tilt", "tilt_known", "camera"])
def test_with_no_sound_top_the_lidars_range_stands(change):
    """M216, condition 2: no evidence, no decision."""
    d = _det("thing", 2.5, top_m=0.05)
    if change == "top":
        d["box"][1] = 1.0
    elif change == "tilt":
        d["tilt_deg"] = None
    elif change == "tilt_known":
        d["tilt_known"] = False
    i = Inventory()
    i.observe([d], _pose(), _scan({0: 2.6}), floor_camera=None if change == "camera" else CAMERA)
    assert _ranges(i) == [pytest.approx(2.6, abs=0.01)]


def test_the_plane_is_the_simulators():
    from sim.grid_world import LIDAR_Z_M
    assert inv.LIDAR_PLANE_M == LIDAR_Z_M


def _cut(label, tilt_deg):
    """A thing so near that its box runs off the bottom of the frame."""
    return {"label": label, "bearing_deg": 0.0, "box": [200.0, 50.0, 440.0, H - 1.0],
            "image_size": [W, H], "tilt_deg": tilt_deg, "tilt_known": True}


def test_a_box_cut_by_the_bottom_keeps_a_nearer_lidar_range():
    """Review: tilted 35 up the bottom row casts to 2 m, the sofa is at 1."""
    assert _ranges(_seen([_cut("sofa", 35.0)], _scan({0: 1.0}))) == [pytest.approx(1.0, abs=0.01)]


@pytest.mark.parametrize("scan", [_scan(), _scan({0: 3.0})])
def test_a_box_cut_by_the_bottom_is_never_placed_by_its_cast(scan):
    i = _seen([_cut("table", 30.0)], scan)
    assert not i.landmarks and i.unplaced == 1


@pytest.mark.parametrize("scan", [_scan(), {"usable": False}])
def test_with_no_return_the_floor_contact_places_it(scan):
    assert _ranges(_seen([_det("keys", 1.2)], scan)) == [pytest.approx(1.2, abs=0.02)]


def test_with_neither_range_it_is_a_bearing():
    i = _seen([_det("keys", 2.5)], _scan())
    assert not i.landmarks and i.unplaced == 1


@pytest.mark.parametrize("change", [{"tilt_known": False}, {"tilt_deg": None}, {"box": None},
                                    {"image_size": None}])
def test_a_box_that_cannot_be_cast_is_no_cue(change):
    i = _seen([{**_det("keys", 1.2), **change}], _scan({0: 3.0}))
    assert _ranges(i) == [3.0] and i.landmarks[0].height_m is None


def test_the_edge_gate_lets_the_floor_contact_stand_in():
    jamb = _scan({0: 3.0, 1: 0.9, -1: 3.0})
    assert _ranges(_seen([_det("keys", 1.5)], jamb, edge=1.0)) == [pytest.approx(1.5, abs=0.02)]
    bare = Inventory(edge_gap_m=1.0)
    bare.observe([_det("keys", 1.5)], _pose(), jamb)
    assert not bare.landmarks                                # 3.204.B's rule, no camera


def test_under_the_edge_gate_a_cast_through_the_wall_places_nothing():
    """Off the floor against a wall 1.3 m away: its cast lands behind the wall."""
    i = Inventory(edge_gap_m=0.3)
    i.observe([_det("clock", 1.0, foot_m=0.09, top_m=0.2)], _pose(),
              _scan({0: 1.3, 1: 0.6, -1: 1.3}), floor_camera=CAMERA)
    assert not i.landmarks and i.unplaced == 1


# ---------- height ----------

@pytest.mark.parametrize("top, range_m, wall, source", [
    (0.03, 1.2, 3.0, "floor"), (0.10, 0.6, 3.0, "floor"), (0.35, 1.5, 1.5, "lidar")])
def test_the_height_is_the_boxs_top(top, range_m, wall, source):
    i = _seen([_det("thing", range_m, top_m=top)], _scan({0: wall}))
    row = i.report()["candidates"][0]
    assert row["height_m"] == pytest.approx(top, abs=0.015) and row["range_from"] == source


def test_a_nearer_return_gives_no_height():
    """Review: a jamb at 0.5 m before keys at 1.5 m read as 15 cm tall."""
    i = _seen([_det("keys", 1.5, top_m=0.03)], _scan({0: 0.5}))
    assert i.landmarks[0].height_m is None


def test_a_nan_in_the_box_is_no_cue():
    for k in range(4):
        d = _det("keys", 1.2)
        d["box"][k] = float("nan")
        i = _seen([d], _scan())
        assert not i.landmarks or math.isfinite(i.landmarks[0].x + i.landmarks[0].y)


def test_the_height_stays_in_the_local_file():
    """`_for_s3` copies every row key it does not name: nothing new is uploaded."""
    from control.inventory_store import _for_s3
    i = _seen([_det("keys", 1.2, top_m=0.03)], _scan({0: 3.0}))
    report = json.loads(json.dumps(i.report()))
    sent = _for_s3(report)
    assert {"height_m", "range_from"} <= set(report["candidates"][0])
    assert sent["candidates"] and not {"height_m", "range_from"} & set(sent["candidates"][0])


def test_a_box_a_pixel_short_of_the_top_edge_is_cut_too():
    lamp = _det("lamp", 1.5, top_m=0.35)
    lamp["box"][1] = 0.6
    assert _seen([lamp], _scan({0: 1.5})).landmarks[0].height_m is None


def test_a_box_cut_by_the_frame_gives_no_height_and_keeps_the_last():
    i = _seen([_det("lamp", 1.5, top_m=0.35)], _scan({0: 1.5}))
    first = i.landmarks[0].height_m
    i.observe([_det("lamp", 0.5, top_m=1.5)], _pose(y=-1.0), _scan({0: 0.5}), floor_camera=CAMERA)
    assert len(i.landmarks) == 1 and i.landmarks[0].height_m == first


def test_another_things_box_does_not_set_the_height():
    i = _seen([_det("mug", 1.2, top_m=0.1)], _scan({0: 3.0}))
    i.observe([_det("book", 1.2, top_m=0.02)], _pose(), _scan({0: 3.0}), floor_camera=CAMERA)
    assert len(i.landmarks) == 1 and i.landmarks[0].label == "mug"
    assert i.landmarks[0].height_m == pytest.approx(0.1, abs=0.015)


def test_the_height_is_carried_to_the_next_mission():
    i = Inventory()
    i.observe([_det("keys", 1.2, top_m=0.03)], {**_pose(), "frame_id": "f1"}, _scan({0: 3.0}),
              floor_camera=CAMERA)
    saved = json.loads(json.dumps(i.report(), sort_keys=True))
    nxt = Inventory()
    assert nxt.seed("f1", saved) == 1
    row, was = nxt.report()["candidates"][0], saved["candidates"][0]
    assert (row["height_m"], row["range_from"]) == (was["height_m"], was["range_from"])


@pytest.mark.parametrize("bad", [
    {}, {"height_m": "tall", "range_from": "floor"}, {"height_m": float("nan"), "range_from": "floor"},
    {"height_m": 0.1}, {"height_m": 0.1, "range_from": "guess"}, {"height_m": True, "range_from": "floor"},
    {"height_m": 0.1, "range_from": ["floor"]}])
def test_a_report_without_a_sound_height_seeds_as_before(bad):
    i = _carried({"label": "keys", "x_m": 1.0, "y_m": 2.0, "belief": 0.9, "votes": {"keys": 3}, **bad})
    row = i.report()["reported"][0]
    assert (row["x_m"], row["y_m"], row["belief"]) == (1.0, 2.0, 0.9)
    assert "height_m" not in row and "range_from" not in row


def test_a_merge_keeps_the_newer_height():
    i = Inventory()
    i.observe([_det("rug", 0.8, top_m=0.02)], _pose(), _scan({0: 3.0}), floor_camera=CAMERA)
    i.observe([_det("rug", 1.6, top_m=0.06)], _pose(), _scan({0: 3.0}), floor_camera=CAMERA)
    assert len(i.landmarks) == 2
    newer = i.landmarks[1].height_m
    i.observe([{"label": "rug", "bearing_deg": 0.0}], _pose(), _scan({0: 1.2}))
    assert len(i.landmarks) == 1 and i.landmarks[0].height_m == newer


# ---------- the counted run (seed 4601, run once; bar 4 FAILED) ----------

def _sweep():
    import importlib.util
    spec = importlib.util.spec_from_file_location("sweep_3460", RECORDS / "sweep.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _records(name):
    return [json.loads(x) for x in (RECORDS / f"{name}.jsonl").read_text().splitlines()]


def test_the_counted_run_is_what_the_section_says():
    d = _sweep().score(_records("counted-4601"))
    assert d == json.loads((RECORDS / "counted-4601.json").read_text())
    assert d["missions"] == 60 and d["seeds"] == [4601]
    assert d["bar2_lowered_not_asked"] == 0 and d["bar2_met"]
    assert d["bar2"]["unasked"]["lowered_not_asked"] == 401
    got = {a: (v["right"], v["landmarks"], v["things_no_landmark"]) for a, v in d["arms"].items()}
    assert got["floor"] == (107, 132, 43) and not d["bar4"]["met"]
    assert (got["no_top"], got["lidar"], got["literal"]) == ((117, 164, 29), (32, 285, 12), (121, 274, 9))
    assert d["arms"]["floor"]["things_sighted"] == 167
    assert (got["floor30"], got["pitch"], got["all"]) == ((98, 193, 20), (110, 140, 36), (106, 129, 43))
    f = d["arms"]["floor"]
    assert (f["reported"], f["wrong_reported"], f["wrong_one_look"]) == (89, 2, 23)
    assert d["ghost"]["asked"]["misses"] == d["ghost"]["asked_no_top"]["misses"] == 114
    assert f["things_held_right"] == 106
    assert d["bar2"]["asked"] == {"lowered_asked": 155, "asked_gone": 143,
                                  "asked_there_detection_dropped": 10, "asked_there_placed_elsewhere": 2}
    wrong = [(b, n) for r in _records("counted-4601") for off, _, b, n in r["arms"]["floor"]["low"] if off > 0.5]
    doubtful = [(b, n) for b, n in wrong if 0.5 <= b < 0.8]
    assert (len(wrong), len(doubtful), doubtful.count((0.701, 1))) == (25, 20, 19)


@pytest.mark.parametrize("seed, no_top, floor", [(4608, (121, 175, 23), (115, 142, 37)),
                                                 (4609, (133, 172, 27), (127, 151, 32))])
def test_the_tuning_records_are_what_the_section_says(seed, no_top, floor):
    d = _sweep().score(_records(f"tuning-{seed}"))
    assert d == json.loads((RECORDS / f"tuning-{seed}.json").read_text())
    for arm, want in (("no_top", no_top), ("floor", floor)):
        v = d["arms"][arm]
        assert (v["right"], v["landmarks"], v["things_no_landmark"]) == want


@pytest.mark.parametrize("house, k", [("complex_house_hazards", 1), ("scaled_house", 3)])
def test_the_code_still_gives_the_recorded_missions(house, k, monkeypatch):
    """Two tuning missions run again: bar 2's 0 and bar 4's count hold."""
    for var in [v for v in os.environ if v.startswith("SIM_")]:
        monkeypatch.delenv(var)
    monkeypatch.setenv("SIM_LOW_SCATTER", "")        # the sweep sets it; put back after
    was = next(r for r in _records("tuning-4608") if (r["house"], r["k"]) == (house, k))
    level = logging.root.manager.disable
    try:
        now = json.loads(json.dumps(_sweep().mission((house, k, 4608))))
    finally:
        logging.disable(level)
    assert now["bar2"]["asked"].get("lowered_not_asked", 0) == 0
    for arm in ("asked", "unasked"):             # and the misses that were asked for still count
        assert now["bar2"][arm] == was["bar2"][arm]
    for arm in ("floor", "lidar"):
        for what in ("low", "things_sighted", "things_held", "things_no_landmark"):
            a, b = now["arms"][arm][what], was["arms"][arm][what]
            assert (len(a), sum(x[0] <= 0.5 for x in a)) == (len(b), sum(x[0] <= 0.5 for x in b)) \
                if what == "low" else a == b


# ---------- step C: what perception sees on a find ----------

def _yaml(tmp_path, line):
    p = tmp_path / "robot.yaml"
    p.write_text(f"brain:\n  {line}\n")
    return p


@pytest.mark.parametrize("line, want", [
    ("inventory_sight: off", "off"), ("inventory_sight: 'on'", "on"), ("inventory_sight: on", "on"),
    ("inventory_sight: ' ON '", "on"), ("min_distance_cm: 20.0", "off")])
def test_the_switch_reads_off_and_on(tmp_path, monkeypatch, line, want):
    monkeypatch.delenv("INVENTORY_SIGHT", raising=False)
    assert load_brain_config(_yaml(tmp_path, line))["inventory_sight"] == want


def test_the_switch_is_off_as_shipped_and_refuses_anything_else(tmp_path, monkeypatch):
    monkeypatch.delenv("INVENTORY_SIGHT", raising=False)
    assert load_brain_config()["inventory_sight"] == "off"
    for bad in ("inventory_sight: both", "inventory_sight: 1", "inventory_sight: null"):
        with pytest.raises(ValueError, match="inventory_sight"):
            load_brain_config(_yaml(tmp_path, bad))
    monkeypatch.setenv("INVENTORY_SIGHT", " On ")
    assert load_brain_config()["inventory_sight"] == "on"


class _Spy:
    """Counts the calls made of the named methods of `obj`, and passes them on."""

    def __init__(self, obj, *names):
        self.calls = []
        for name in names:
            setattr(obj, name, self._count(name, getattr(obj, name)))

    def _count(self, name, real):
        def call(*a, **k):
            self.calls.append(name)
            return real(*a, **k)
        return call


def _find(sight=None, vision_fn=None, target="keys", strip=True, house="complex_house", **kw):
    """An explore find on a simulated body whose frames carry no detections,
    as a real camera's do not (`strip`)."""
    from control.mission_runner import MissionRunner
    from sim.maps import build_world
    from sim.mock_robot import MockRobot
    from tests.conftest import mock_world_for
    robot = MockRobot(build_world(house), render=False)
    if strip:
        real = robot.get_camera_frame
        robot.get_camera_frame = lambda: {k: v for k, v in real().items() if k != "detections"}
    if sight is not None:
        kw["inventory_sight"] = sight
    kw.setdefault("policy", "frontier")
    return MissionRunner(robot, target_object=target, vision_fn=vision_fn,
                         world=mock_world_for(robot), **kw)


def test_the_runner_takes_off_or_on_only():
    assert _find().inventory_sight == "off"
    with pytest.raises(ValueError, match="inventory_sight"):
        _find(sight="yes")


def test_off_makes_no_read_for_a_camera_frame():
    runner = _find(sight="off")
    body, world = (_Spy(runner.robot, "get_scan", "get_odometry", "describe"),
                   _Spy(runner.world, "get_pose"))
    runner._gated.get_camera_frame()
    assert body.calls == world.calls == [] and runner.inventory.frames == 0


def test_the_switch_builds_the_camera_for_the_inventory_alone():
    """Explore's and arrival's own switches decide theirs (C5)."""
    from control.brain_server import _floor_camera_for
    off = {"explore_floor_range": "off", "arrival_low_target": "off", "inventory_sight": "off"}
    assert _floor_camera_for(off) is None
    camera = _floor_camera_for({**load_brain_config(), **off, "inventory_sight": "on"})
    assert camera == CAMERA
    from tests.test_explore import FakeNav
    from sim.maps import build_world
    from sim.mock_robot import MockRobot
    runner = _find(sight="on", policy="explore", floor_camera=camera,
                   navigator=FakeNav(MockRobot(build_world("complex_house"), render=False)))
    assert getattr(runner.agent, "floor_camera", None) is None
    assert runner.agent.arrival is None or runner.agent.arrival.floor_camera is None


# ---------- C3: a recalled place a find cannot age ----------

RED = {"label": "red backpack", "x_m": 0.0, "y_m": -2.0, "belief": 0.98, "votes": {"red backpack": 5},
       "seen_seq": 3}
ENOUGH = [(0.0, 0.0), (0.55, 0.0)]           # two places it is looked at from


def _absent(i, at=ENOUGH, asked=("backpack",), dets=(), scan=None):
    for x, y in at:
        i.observe(list(dets), {**_pose(x=x, y=y), "frame_id": "f1"}, scan or _scan(default=4.0),
                  asked=list(asked))


def _again(i):
    """The next mission on the map, from this one's saved report."""
    j = Inventory()
    j.seed("f1", json.loads(json.dumps(i.report(), sort_keys=True)))
    return j


def _blind_ahead():
    """Returns everywhere but dead ahead."""
    scan = _scan(default=4.0)
    scan["ranges_m"][175:186] = [None] * 11
    return scan


def _passed(i, target):
    [lm] = i.landmarks
    return inv.not_found_here(lm.not_found, lm.seen_seq, target)


def test_two_looks_from_two_places_mark_it_and_belief_stands():
    i = _carried(RED)
    before = _state(i)
    _absent(i, ENOUGH[:1] * 3)
    assert not i.landmarks[0].not_found                  # one place, however often, is one look
    _absent(i, ENOUGH[1:])
    assert i.landmarks[0].not_found == {"backpack": 4} and _state(i) == before
    assert _passed(i, "backpack") and not _passed(i, "red backpack")


def test_a_strong_second_name_is_passed_over_too():
    """{keys: 3, wallet: 2} is recalled for keys, and no find for keys can age it."""
    i = _carried({"label": "keys", "x_m": 0.0, "y_m": -2.0, "belief": 0.98, "votes": {"keys": 3, "wallet": 2}})
    _absent(i, asked=["keys"])
    assert i.landmarks[0].belief > inv.REPORT_BELIEF and _passed(i, "keys")


def test_a_place_the_miss_rule_ages_is_left_to_it():
    i = _carried("backpack")
    _absent(i)
    assert not i.landmarks[0].not_found and i.landmarks[0].belief < inv.REPORT_BELIEF


@pytest.mark.parametrize("why", ["not asked", "another name", "a wall before it", "no return",
                                 "out of view", "seen there, unplaced", "no answer"])
def test_what_is_no_look_marks_nothing(why):
    i = _carried(RED)
    kw = {"not asked": {"asked": []}, "another name": {"asked": ["keys"]},
          "a wall before it": {"scan": _scan(default=1.0)}, "no return": {"scan": {"usable": False}},
          "out of view": {"at": [(0.0, 1.5), (0.55, 1.5)]},
          "seen there, unplaced": {"dets": [{"label": "backpack", "bearing_deg": 0.0}],
                                   "scan": _blind_ahead(),
                                   "at": [(0.0, 0.0), (0.0, 0.55)]}}.get(why)
    if why == "no answer":
        for x, y in ENOUGH:
            i.observe(None, {**_pose(x=x, y=y), "frame_id": "f1"}, _scan(default=4.0), asked=["backpack"])
    else:
        _absent(i, **kw)
    assert not i.landmarks[0].not_found


def test_it_is_carried_until_a_later_mission_sees_the_thing():
    i = _carried(RED)
    _absent(i)
    j = _again(_again(i))
    assert _passed(j, "backpack") and j.carry_seq == 6
    j.observe([{"label": "red backpack", "bearing_deg": 0.0}], {**_pose(), "frame_id": "f1"}, _scan({0: 2.0}))
    assert j.landmarks[0].not_found == {} and not _passed(_again(j), "backpack")


def test_an_entry_an_older_build_left_behind_a_sighting_is_over():
    """`seen_seq` newer than the entry: the rule holds though nothing cleared it."""
    i = _carried({**RED, "seen_seq": 3, "not_found": {"backpack": 2}})
    assert i.landmarks[0].not_found == {} and not _passed(i, "backpack")
    assert not inv.not_found_here({"backpack": 2}, 3, "backpack")
    assert inv.not_found_here({"backpack": 3}, 3, " BackPack ")


@pytest.mark.parametrize("seen, left", [
    ("red backpack", {}), ("blue backpack", {"red": 4}), ("keys", {"backpack": 4, "red": 4})])
def test_a_sighting_clears_it(seen, left):
    """As itself, for every target; under another name, for what that name holds."""
    i = _carried(RED)
    i.landmarks[0].not_found = {"backpack": 4, "red": 4}
    i.observe([{"label": seen, "bearing_deg": 0.0}], {**_pose(), "frame_id": "f1"}, _scan({0: 2.0}))
    [lm] = i.landmarks
    assert lm.label == "red backpack" and lm.not_found == left


def test_a_sighting_between_two_looks_starts_them_over():
    i = _carried(RED)
    _absent(i, ENOUGH[:1])
    i.observe([{"label": "red backpack", "bearing_deg": 0.0}], {**_pose(), "frame_id": "f1"}, _scan({0: 2.0}))
    _absent(i, ENOUGH[1:])
    assert not i.landmarks[0].not_found


def test_it_holds_eight_targets_and_drops_the_oldest():
    lm = _carried(RED).landmarks[0]
    for k in range(inv.NOT_FOUND_MAX + 2):
        for x, y in ENOUGH:
            lm.look_without(f"t{k}", _pose(x=x, y=y), 4 + k)
    assert list(lm.not_found) == [f"t{k}" for k in range(2, inv.NOT_FOUND_MAX + 2)]
    saved = {f"t{k}": k for k in range(12)}
    i = _carried({**RED, "seen_seq": None, "not_found": saved})
    assert i.landmarks[0].not_found == {"t0": 0, "t1": 1, "t2": 2, "t3": 3}     # past the head's seq 3: unread


def test_a_merge_keeps_the_newer_and_drops_what_the_sighting_outdates():
    i = _carried(RED, {**RED, "y_m": -2.9})
    a, b = i.landmarks
    a.not_found, a.seen_seq = {"backpack": 1, "red": 3}, 2
    b.not_found, b.seen_seq = {"backpack": 3, "pack": 1}, 1
    i._absorb(a, [b])
    assert a.not_found == {"backpack": 3, "red": 3} and a.seen_seq == 2      # pack: 1 is older


@pytest.mark.parametrize("bad", [None, [], "x", {"backpack": "4"}, {"backpack": True}, {"backpack": 9},
                                 {"backpack": -1}, {"": 3}, {"backpack": 2.5}])
def test_an_unsound_saved_entry_is_dropped(bad):
    i = _carried({**RED, "not_found": bad})
    assert i.landmarks[0].not_found == {} and "not_found" not in i.report()["reported"][0]


def test_the_recall_and_last_seen_pass_over_the_same_rows():
    from brain import last_seen
    from tests.test_last_seen import _recalled
    rows = [{**RED, "not_found": {"backpack": 3}},
            {**RED, "y_m": -6.0, "seen_seq": 1},
            {**RED, "y_m": -9.0, "seen_seq": 2, "not_found": {"backpack": 1}}]
    head = {"frame_id": "f1", "carry_seq": 3, "reported": rows, "candidates": []}
    for name, want in (("backpack", [-9.0, -6.0]), ("red backpack", [-2.0, -9.0, -6.0])):
        said = last_seen.answer(name, head)
        assert [p["y_m"] for p in said["places"]] == want == [y for _, y in _recalled(head, name)]
    only = last_seen.answer("backpack", {**head, "reported": rows[:1]})
    assert only["status"] == last_seen.DOUBTFUL and only["place"] is None


# ---------- C4: nothing new uploaded ----------

class _Bucket:
    """A fake S3 that keeps every `put_object`, and would serve an old report
    to anyone who asked it."""

    def __init__(self, held=None):
        self.puts, self.held, self.reads = [], held, []

    def put_object(self, **kw):
        self.puts.append(json.loads(kw["Body"]))

    def __getattr__(self, name):
        def read(**kw):
            self.reads.append(name)
            return self.held
        return read


def _store(tmp_path, s3):
    from control.inventory_store import InventoryStore
    return InventoryStore(str(tmp_path), bucket="b", robot="r", client=s3)


def _mission_on(store, name, sight, dets=(), lazy=False, scan=None):
    """One mission's inventory on the saved map f1: carried in, one look, saved."""
    i = Inventory(sight=sight)
    i.seed("f1", store.latest_for("f1"))
    i.observe([{"label": d, "bearing_deg": 0.0} for d in dets], {**_pose(), "frame_id": "f1"},
              scan or _scan({0: 2.0}), asked=None if sight is None else list(dets))
    out = store.save(name, i.report if lazy else i.report())
    return i, out


@pytest.mark.parametrize("lazy", [False, True])
def test_a_find_with_the_switch_on_then_one_with_it_off_upload_nothing(tmp_path, lazy):
    s3 = _Bucket()
    store = _store(tmp_path, s3)
    on, out = _mission_on(store, "one", inv.SIGHT_PERCEPTION, ["keys"], lazy)
    assert out["local"] and out["s3"] is None and not out["errors"]
    assert on.report()["candidates"][0]["sight"] == "perception"
    off, out = _mission_on(store, "two", None, ["sofa"], lazy, scan=_scan({0: 3.5}))
    assert off.carried == 1 and off.report().get("sight") is None and len(off.landmarks) == 2
    assert out["local"] and out["s3"] is None and s3.puts == []


def test_a_candidate_alone_is_enough_and_so_is_the_reports_own_mark(tmp_path):
    from control.inventory_store import from_perception
    row = {"label": "keys", "sight": "perception"}
    for kept in ({"candidates": [row]}, {"reported": [{"label": "sofa"}, row]}, {"sight": "perception"}):
        assert from_perception(kept)
    for free in ({}, {"reported": [{"label": "sofa"}], "candidates": None}, {"reported": ["x"]}, None):
        assert not from_perception(free)
    s3 = _Bucket()                       # a find that only looked and saw nothing
    _mission_on(_store(tmp_path, s3), "one", inv.SIGHT_PERCEPTION)
    assert s3.puts == []


@pytest.mark.parametrize("row, asked", [(RED, "red backpack"), (RED, "backpack")])
def test_a_landmark_perception_only_missed_keeps_its_reports_local_too(tmp_path, row, asked):
    """Its belief, or its `not_found`, came from perception (Thermos)."""
    s3 = _Bucket()
    store = _store(tmp_path, s3)
    store.save("zero", {"frame_id": "f1", "carry_seq": 3, "reported": [dict(row)], "candidates": []})
    uploaded = len(s3.puts)
    on = Inventory(sight=inv.SIGHT_PERCEPTION)
    on.seed("f1", store.latest_for("f1"))
    _absent(on, asked=(asked,))
    store.save("one", on.report())
    _mission_on(store, "two", None, ["sofa"], scan=_scan({0: 3.5}))
    assert uploaded == 1 and len(s3.puts) == 1


def test_an_older_report_in_s3_never_becomes_the_head(tmp_path):
    old = {"frame_id": "f1", "carry_seq": 99, "reported": [{**RED, "label": "old"}]}
    s3 = _Bucket(held=old)
    store = _store(tmp_path, s3)
    assert store.latest_for("f1") is None
    _mission_on(store, "one", inv.SIGHT_PERCEPTION, ["keys"])
    assert [d["label"] for d in store.latest_for("f1")["candidates"]] == ["keys"]
    assert s3.reads == [] and s3.puts == []


def test_with_the_switch_off_the_upload_is_what_it_was(tmp_path):
    from control.inventory_store import _for_s3
    s3 = _Bucket()
    i, out = _mission_on(_store(tmp_path, s3), "one", None, ["sofa"])
    assert out["s3"] and s3.puts == [json.loads(json.dumps(_for_s3(i.report())))]
    assert not {"sight", "not_found"} & set(s3.puts[0]["candidates"][0]) and "sight" not in s3.puts[0]


@pytest.mark.parametrize("carried_is", ["fed", "joined"])
def test_the_mark_survives_a_merge(carried_is):
    i = _carried({**RED, "sight": "perception"} if carried_is == "fed" else RED,
                 RED | {"y_m": -2.9} | ({} if carried_is == "fed" else {"sight": "perception"}))
    a, b = i.landmarks
    i._absorb(a, [b])
    assert a.sight == "perception"


def test_what_not_found_says_stays_local():
    from control.inventory_store import _for_s3
    i = _carried(RED)
    _absent(i)
    i.landmarks[0].last_step = 1                 # as if this mission had seen it
    assert "not_found" in i.report()["reported"][0]
    assert "not_found" not in _for_s3(i.report())["reported"][0]


# ---------- C1 and C2: the join, and what counts as a look ----------

class _Bench:
    """A find on a body that stands where it is put: the real gate, guard and
    join, a scripted pose, scan and odometry, and keys remembered 2 m ahead.
    `answer` is what the vision call returns (or raises, or does)."""

    def __init__(self, monkeypatch, sight="on", target="keys", row=None, head=True, **kw):
        self.answer, self.frames = None, {}
        self.x = self.y = self.turned = self.path = 0.0
        self.usable, self.scan, self.stamp, self.clock = True, _scan(default=4.0), None, 0.0
        self.odo_usable = True
        kw.setdefault("vision_timeout_s", 5.0)
        self.r = r = _find(sight=sight, target=target, vision_fn=self._vision,
                           clock=lambda: self.clock, idle=lambda s: None, **kw)
        monkeypatch.setattr(r.world, "get_pose", lambda: {**_pose(x=self.x, y=self.y),
                                                          "frame_id": "f1", "usable": self.usable})
        monkeypatch.setattr(r.robot, "get_scan", lambda max_range_m=None: self.scan)
        monkeypatch.setattr(r.robot, "get_odometry", lambda: {
            "usable": self.odo_usable, "distance_m": self.path, "heading_deg": self.turned})
        monkeypatch.setattr(r.robot, "get_camera_frame", self._frame)
        row = row or {"label": "keys", "x_m": 0.0, "y_m": -2.0, "belief": 0.98, "votes": {"keys": 5},
                      "seen_seq": 3}
        r.inventory_prior = lambda f: {"frame_id": "f1", "carry_seq": 3, "reported": [row]} if head else None
        r.start()

    def _vision(self, frame):
        return self.answer(frame) if callable(self.answer) else self.answer

    def _frame(self):
        return {"image_base64": "x", "room": "hall", "pan_deg": 0.0, "captured_at": self.stamp,
                **self.frames}

    def look(self, perception="none", tier=None, at=None, wait=1.0, **scene):
        """One frame through the gate and the guard, a second after the last,
        from `at`; returns what the vision call raised, if it did."""
        from control.mission_runner import VisionUnavailable
        self.r._note_odometry(self.r.robot.get_odometry(), self.frames.get("pan_deg"))    # the last tick's read
        self.clock += wait
        if at is not None:
            self.x, self.y = at
        if perception != "none":
            self.answer = {"safest_direction": "STOP", "_perception": perception,
                           **({"_tier": tier} if tier else {}), **scene}
        frame = self.r._gated.get_camera_frame()
        try:
            self.r._guarded_vision(frame)
        except VisionUnavailable as e:
            return e

    def looks(self, *a, n=4, **k):
        for m in range(n):
            self.look(*a, at=(0.55 * (m % 2), 0.02 * m), **k)
        return self

    @property
    def lm(self):
        return self.r.inventory.landmarks[0]

    @property
    def missed(self):
        return any(lm._miss_pose is not None or lm._pending_miss is not None or lm._missed or lm._absent
                   for lm in self.r.inventory.landmarks)


def _says(status, **more):
    return {"status": status, "candidates": 0, "best_probability": None, "bearing_deg": None,
            "pan_deg": 0.0, "tilt_deg": 0.0, "tilt_known": True, "box": None, "image_size": None, **more}


SEEN = _says("detected", candidates=1, best_probability=0.95, bearing_deg=0.0)


def test_an_absent_answer_is_a_look_for_the_target_alone(monkeypatch):
    b = _Bench(monkeypatch).looks(_says("absent"))
    assert b.r.sight_frames == {"absent": 4} and b.lm.misses >= 2 and b.lm.belief < inv.STALE_BELIEF
    other = _Bench(monkeypatch, target="wallet").looks(_says("absent"))
    assert other.r.sight_frames == {"absent": 4} and not other.missed and other.lm.belief > 0.97


@pytest.mark.parametrize("perception, tier, why", [
    (None, None, "no_perception"),                                       # the vision policy, a drill
    (_says("unavailable", reason="the previous frame is still in perception"), None, "unavailable"),
    (_says("unavailable", reason="frame reports no detections"), None, "unavailable"),
    (_says("something new"), None, "unavailable"),
    (_says("detected", candidates=1, best_probability=0.95), None, "no_bearing"),
    (_says("detected", bearing_deg=float("nan")), None, "no_bearing"),
    (SEEN, {"candidate_refused": True}, "refused"),
    (_says("absent", candidates=3, best_probability=0.05), None, "borderline"),
    (_says("absent", candidates=3, best_probability=0.62), None, "borderline"),
    (_says("absent", candidates=3, best_probability=None), None, "borderline")])   # a score that did not read
def test_what_is_no_evidence(monkeypatch, perception, tier, why):
    b = _Bench(monkeypatch).looks(perception, tier)
    assert b.r.sight_frames == {why: 4} and b.r.inventory.frames == 0
    assert not b.missed and b.lm.belief > 0.97 and len(b.r.inventory.landmarks) == 1


@pytest.mark.parametrize("perception", [
    _says("absent"), _says("absent", candidates=2, best_probability=0.0499),
    _says("absent", candidates=1, best_probability=0.0)])
def test_what_is_a_look(monkeypatch, perception):
    assert _Bench(monkeypatch).looks(perception).lm.misses >= 2


def test_a_sighting_is_named_by_the_target_and_misses_nothing(monkeypatch):
    """Two keys remembered, one seen: perception reports one best box, so the
    other took no look (C2)."""
    b = _Bench(monkeypatch, row={"label": "keys", "x_m": 1.0, "y_m": -2.0, "belief": 0.98,
                                 "votes": {"keys": 5}, "seen_seq": 3})
    b.scan = _scan({0: 2.0}, default=4.0)
    for m in range(2):
        b.look({**SEEN, "label": "key ring"}, at=(0.0, 0.02 * m))
    assert b.r.sight_frames == {"seen": 2} and not b.missed
    assert [lm.label for lm in b.r.inventory.landmarks] == ["keys", "keys"]
    assert b.r.inventory.landmarks[1].sight == "perception" and b.r.inventory.landmarks[0].sight is None


def test_the_bearing_is_taken_off_the_pan_it_carries(monkeypatch):
    """Perception's bearing holds the camera's pan; the inventory adds it back."""
    b = _Bench(monkeypatch, head=False)
    b.frames, b.scan = {"pan_deg": 90.0}, _scan({90: 1.5}, default=4.0)
    b.look({**SEEN, "pan_deg": 90.0, "bearing_deg": 90.0})
    [lm] = b.r.inventory.landmarks
    assert (round(lm.x, 2), round(lm.y, 2)) == (1.5, 0.0)


def test_low_things_are_ranged_by_the_floor_under_the_box(monkeypatch):
    b = _Bench(monkeypatch, head=False, floor_camera=CAMERA)
    d = _det("keys", 1.2)
    b.look({**SEEN, "box": d["box"], "image_size": [W, H]})
    row = b.r.inventory_report()["candidates"][0]
    assert -row["y_m"] == pytest.approx(1.2, abs=0.02) and row["range_from"] == "floor"


def test_a_frame_with_no_usable_pose_is_counted_as_that(monkeypatch):
    b = _Bench(monkeypatch)
    b.look(_says("absent"))
    b.usable = False
    b.look(_says("absent"))
    b.look(SEEN)
    assert b.r.sight_frames == {"absent": 1, "no_pose": 2} and b.r.inventory.frames == 1


@pytest.mark.parametrize("what", ["pose", "scan", "pan", "pose raises", "odometry raises"])
def test_an_absent_with_a_read_missing_is_no_evidence(monkeypatch, what):
    b = _Bench(monkeypatch)
    b.look(_says("unavailable"))                       # seeded, with everything well
    if what == "pose":
        b.usable = False
    elif what == "scan":
        b.scan = {"usable": False}
    elif what == "pan":
        b.frames = {"pan_deg": float("nan")}
    else:
        def gone(*a, **k):
            raise ConnectionError("no answer")
        owner = b.r.world if what.startswith("pose") else b.r.robot
        name = "get_pose" if what.startswith("pose") else "get_odometry"
        real = getattr(owner, name)
        monkeypatch.setattr(b.r, "_note_odometry", lambda odo: bool(odo))
        monkeypatch.setattr(owner, name, gone)
        for m in range(4):
            b.clock += 1
            b.answer = {"_perception": _says("absent")}
            b.r._guarded_vision(b.r._gated.get_camera_frame())
        monkeypatch.setattr(owner, name, real)
        assert b.r.sight_frames["no_capture"] == 4
    b.looks(_says("absent")) if "raises" not in what else None
    assert not b.missed and b.lm.belief > 0.97


def test_a_raise_and_a_timeout_are_no_evidence(monkeypatch):
    import time
    b = _Bench(monkeypatch, vision_timeout_s=0.05)

    def wedged(frame):
        raise RuntimeError("a frame has been in perception for over 30 s")

    def late(frame):
        time.sleep(0.15)
        return {"_perception": _says("absent")}
    for b.answer in (wedged, late):
        for m in range(4):
            assert b.look(at=(0.55 * (m % 2), 0.0)) is not None
    time.sleep(0.2)                                    # the abandoned answers land, into nothing
    assert b.r.sight_frames == {"no_answer": 8} and not b.missed and b.lm.belief > 0.97
    b.look(_says("unavailable"))
    assert not b.missed


def test_an_answer_is_joined_to_its_own_frames_pose(monkeypatch):
    """The robot moves while perception thinks: the capture's pose stands."""
    b = _Bench(monkeypatch, head=False)
    b.scan = _scan({0: 2.0})

    def slow(frame):
        b.x, b.scan = 3.0, _scan({0: 0.5})
        return {"_perception": SEEN}
    b.answer = slow
    b.look()
    [lm] = b.r.inventory.landmarks
    assert (round(lm.x, 2), round(lm.y, 2)) == (0.0, -2.0)


def test_a_raise_on_the_way_in_is_counted_and_stays_out_of_the_tick(monkeypatch):
    b = _Bench(monkeypatch)

    def broken(*a, **k):
        raise ValueError("no")
    monkeypatch.setattr(b.r.inventory, "observe", broken)
    assert b.look(_says("absent")) is None and b.r.sight_frames == {"failed": 1}


@pytest.mark.parametrize("after", ["a raise", "a broken answer"])
def test_a_failure_after_the_end_is_not_counted(monkeypatch, after):
    b = _Bench(monkeypatch)

    def ends(frame):
        b.r.stop("over")
        if after == "a raise":
            raise RuntimeError("wedged")
        return {"_perception": SEEN}
    b.answer = ends
    if after != "a raise":
        import control.mission_runner as mr
        monkeypatch.setattr(mr, "read_perception", lambda *a, **k: 1 / 0)
    b.look()
    assert b.r.sight_frames == {}


def test_another_frames_capture_is_never_used(monkeypatch):
    b = _Bench(monkeypatch)
    b.look(_says("unavailable"))
    b.clock += 1
    b.r._gated.get_camera_frame()
    b.answer = {"_perception": _says("absent")}
    b.r._guarded_vision(b._frame())                    # equal, and not the same frame
    assert b.r.sight_frames["no_capture"] == 1 and not b.missed
    b.r._guarded_vision(b._frame())                    # and it was spent
    assert b.r.sight_frames["no_capture"] == 2 and b.r._capture is None


def test_the_same_picture_twice_is_one_look(monkeypatch):
    b = _Bench(monkeypatch)
    b.stamp = 17.25
    b.looks(_says("absent"))
    assert b.r.sight_frames == {"absent": 1, "repeat": 3}
    b.stamp = 18.25
    b.look(_says("absent"))
    assert b.r.sight_frames["absent"] == 2


def test_nothing_after_the_mission_ended(monkeypatch):
    b = _Bench(monkeypatch)
    b.look(_says("unavailable"))

    def ends(frame):
        b.r.stop("over")
        return {"_perception": SEEN}
    b.answer = ends
    b.look()
    assert b.r.inventory.frames == 0 and b.r.sight_frames == {"unavailable": 1}
    calls = _Spy(b.r.robot, "get_scan", "get_odometry").calls
    b.r._hold_capture(b._frame())
    assert calls == [] and b.r._capture is None


# ---------- C10 point 4: a moving robot ----------

@pytest.mark.parametrize("turn, drive, lost", [
    (0.0, 0.0, False), (4.9, 0.19, False), (5.1, 0.0, True), (-5.1, 0.0, True), (0.0, 0.21, True)])
def test_all_the_motion_since_half_a_second_before_counts(monkeypatch, turn, drive, lost):
    b = _Bench(monkeypatch)
    b.look(_says("unavailable"))
    b.turned, b.path = b.turned + turn, b.path + drive
    b.clock += 0.6                                     # asked 0.6 s after the last read
    b.answer = {"_perception": _says("absent")}
    frame = b.r._gated.get_camera_frame()
    b.r._guarded_vision(frame)
    assert b.r.sight_frames["moving"] == lost and b.r.sight_frames["absent"] == (not lost)


@pytest.mark.parametrize("path, heading, moved", [
    ((12.1, 12.3), (0.0, 0.0), False),          # 12.3 - 12.1 is 0.20000000000000107
    ((12.1, 12.301), (0.0, 0.0), True),
    ((12.1, 12.1), (251.1, 256.1), False),      # and 256.1 - 251.1 is over 5
    ((12.1, 12.1), (251.1, 256.11), True)])
def test_exactly_at_a_limit_is_not_over_it(path, heading, moved):
    """C10 point 4: at most 0.20 m and 5 degrees, whatever a float's last digit says."""
    import collections
    from control.mission_runner import SIGHT_MOVED_M, SIGHT_TURNED_DEG, MissionRunner
    if not moved:
        assert path[1] - path[0] > SIGHT_MOVED_M or heading[1] - heading[0] > SIGHT_TURNED_DEG
    reads = collections.deque([(0.0, path[0], heading[0], 0.0), (1.0, path[1], heading[1], 0.0)])
    assert MissionRunner._moved_since(SimpleNamespace(_sight_odo=reads), 0.5) is moved


def test_a_turn_and_its_way_back_both_count(monkeypatch):
    b = _Bench(monkeypatch)
    b.r._note_odometry(b.r.robot.get_odometry())
    for b.clock, b.turned in ((0.3, 4.0), (0.6, 0.0)):
        b.r._note_odometry(b.r.robot.get_odometry())
    assert b.r._moved_since(0.7) and not b.r._moved_since(1.2)


def test_heading_wraps(monkeypatch):
    b = _Bench(monkeypatch)
    for b.clock, b.turned in ((0.0, 179.0), (0.6, -179.0)):
        b.r._note_odometry(b.r.robot.get_odometry())
    assert not b.r._moved_since(0.6)


@pytest.mark.parametrize("pan, turn, lost", [(4.0, 0.0, False), (6.0, 0.0, True), (-90.0, 0.0, True),
                                             (3.0, 3.0, True), (3.0, -3.0, True)])
def test_the_pan_and_the_body_turn_together(monkeypatch, pan, turn, lost):
    b = _Bench(monkeypatch)
    b.look(_says("unavailable"))
    b.frames, b.turned = {"pan_deg": pan}, turn
    b.clock += 0.6
    b.answer = {"_perception": _says("absent")}
    b.r._guarded_vision(b.r._gated.get_camera_frame())
    assert b.r.sight_frames["moving"] == lost
    b.look(_says("absent"))                          # a second later, standing there
    assert b.r.sight_frames["absent"] == 1 + (not lost)


@pytest.mark.parametrize("rule", [True, False])
def test_a_frame_from_before_a_pan(monkeypatch, rule):
    """Planted: a picture from before the camera swung 90 degrees, stamped with
    the pan after it. The keys were dead ahead at 2 m."""
    b = _Bench(monkeypatch, head=False)
    b.scan = _scan(default=2.0)
    b.look(_says("unavailable"))
    if not rule:
        monkeypatch.setattr(b.r, "_moved_since", lambda asked_at: False)
    b.frames = {"pan_deg": -90.0}
    b.clock += 0.6
    b.answer = {"_perception": {**SEEN, "pan_deg": -90.0, "bearing_deg": -90.0}}
    b.r._guarded_vision(b.r._gated.get_camera_frame())
    wrong = [lm for lm in b.r.inventory.landmarks if math.hypot(lm.x, lm.y + 2.0) > inv.MERGE_M]
    assert len(wrong) == len(b.r.inventory.landmarks) == (0 if rule else 1)


@pytest.mark.parametrize("why", ["no read old enough", "no odometry", "the path shrank"])
def test_unknown_motion_counts_as_moving(monkeypatch, why):
    b = _Bench(monkeypatch)
    b.answer = {"_perception": _says("absent")}
    if why == "no odometry":
        b.odo_usable = False
    elif why == "the path shrank":
        b.path = 5.0
        b.r._note_odometry(b.r.robot.get_odometry())
        b.clock, b.path = 1.0, 0.0
    b.r._guarded_vision(b.r._gated.get_camera_frame())
    assert b.r.sight_frames == {"moving": 1} and not b.missed


def test_the_reads_kept_stay_few(monkeypatch):
    b = _Bench(monkeypatch).looks(_says("absent"), n=50)
    assert len(b.r._sight_odo) <= 6


@pytest.mark.parametrize("rule", [True, False])
def test_a_frame_from_before_a_thirty_degree_turn(monkeypatch, rule):
    """C10 point 4's planted case: the picture is 0.5 s old and the body has
    just turned 30 degrees. With the rule nothing is placed; without it the
    keys land a metre off."""
    b = _Bench(monkeypatch, head=False)
    b.scan = _scan(default=2.0)
    b.look(_says("unavailable"))
    if not rule:
        monkeypatch.setattr(b.r, "_moved_since", lambda asked_at: False)
    b.clock += 0.6
    b.turned += 30.0
    monkeypatch.setattr(b.r.world, "get_pose", lambda: {**_pose(h=30.0), "frame_id": "f1"})
    b.answer = {"_perception": SEEN}                   # seen dead ahead, before the turn
    b.r._guarded_vision(b.r._gated.get_camera_frame())
    wrong = [lm for lm in b.r.inventory.landmarks if math.hypot(lm.x, lm.y + 2.0) > inv.MERGE_M]
    assert len(wrong) == len(b.r.inventory.landmarks) == (0 if rule else 1)


# ---------- the whole path ----------

def test_a_failed_read_is_not_a_lost_link(monkeypatch):
    """3.208: these reads decide no move, so one unanswered stops none."""
    from control.remote_robot import LinkHealth
    b = _Bench(monkeypatch)
    b.r._link = LinkHealth()
    tally, token = b.r._link.begin_tick()

    def lost():
        b.r._link.note_lost("no answer")
        raise ConnectionError("no answer")
    monkeypatch.setattr(b.r.world, "get_pose", lost)
    b.r._hold_capture(b._frame())
    assert tally.unanswered == 0 and b.r._link.unanswered == 1 and b.r._capture is None
    b.r._link.note_lost("a read of the tick's own")
    assert tally.unanswered == 1
    b.r._link.end_tick(token)


@pytest.mark.parametrize("gone", ["get_scan", "get_odometry", "describe"])
def test_what_was_remembered_is_carried_without_a_scan(monkeypatch, gone):
    """The saved map's landmarks come in on the pose alone (code review)."""
    b = _Bench(monkeypatch)

    def lost(*a, **k):
        raise ConnectionError("no answer")
    monkeypatch.setattr(b.r.robot, gone, lost)
    monkeypatch.setattr(b.r, "_lidar_x", None, raising=False)
    b.r._gated.get_camera_frame()
    assert [lm.label for lm in b.r.inventory.landmarks] == ["keys"]


@pytest.mark.parametrize("job, sight, fed", [("find", "on", "perception"), ("find", "off", "frame"),
                                             ("survey", "on", "frame")])
def test_who_feeds_which_mission(monkeypatch, job, sight, fed):
    """A survey stays as it is until step D."""
    kw = {} if job == "find" else {"job": "survey", "policy": "explore"}
    if job == "survey":
        from tests.test_explore import FakeNav
        from sim.maps import build_world
        from sim.mock_robot import MockRobot
        kw["navigator"] = FakeNav(MockRobot(build_world("complex_house"), render=False))
    runner = _find(sight=sight, target="keys" if job == "find" else None, strip=False, **kw)
    runner.detections_fn = lambda frame: []
    runner.start()
    runner._gated.get_camera_frame()
    assert (runner._capture is not None) == (fed == "perception")
    assert runner.inventory.frames == (fed == "frame") and (runner.inventory.sight is None) == (fed == "frame")
    assert ("sight_frames" in runner.inventory_report()) == (fed == "perception")


def test_the_words_are_perceptions_own():
    from brain import perceive
    assert (perceive.DETECTED, perceive.ABSENT, perceive.UNAVAILABLE) == ("detected", "absent", "unavailable")
    d = perceive.Perception(status=perceive.ABSENT).as_dict()
    assert {"status", "candidates", "best_probability", "bearing_deg", "pan_deg", "tilt_deg", "tilt_known",
            "box", "image_size"} <= set(d) and inv.read_perception(d, "keys") == ("absent", [], ["keys"])


class _Tagged:
    """A detector that reads the truth a real camera's frame does not carry,
    and tags each sighting: its bearing is off by a millionth of a degree
    times the frame's number, so the inventory's copy names its frame."""

    def __init__(self, robot, target="keys"):
        from brain.perceive import FrameReportedPipeline
        self.reader, self.robot, self.truth, self.answers = FrameReportedPipeline(target), robot, {}, {}
        real = robot.get_camera_frame

        def frame():
            f = real()
            n = len(self.truth) + 1
            self.truth[n] = dict(f)
            return {**{k: v for k, v in f.items() if k != "detections"},
                    "metadata": {**(f.get("metadata") or {}), "n": n}}
        robot.get_camera_frame = frame

    def __getattr__(self, name):
        return getattr(self.reader, name)

    def perceive(self, frame):
        from dataclasses import replace
        n = frame["metadata"]["n"]
        p = self.reader.perceive(self.truth[n])
        if p.status == "detected":
            p.best = replace(p.best, bearing_deg=p.best.bearing_deg + n * 1e-6)
        self.answers[n] = p.as_dict()
        return p


@pytest.mark.parametrize("policy", ["explore", "tiered"])
def test_a_whole_find_joins_each_answer_to_its_own_frame(monkeypatch, policy):
    """Through the mission loop, the cloud asynchronous in tiered: what the
    inventory is given is this frame's answer at the pose of this frame's
    capture. Simulator, no detector: the truth stands in for one."""
    from brain.explore_sight import PerceptionSight
    from brain.tiered import TieredVision
    from control.mission_runner import MissionRunner
    from sim.maps import build_world
    from sim.mock_robot import MockRobot
    from tests.conftest import mock_world_for
    from tests.test_explore import FakeNav
    grid = build_world("home_first_floor")
    robot = MockRobot(grid, render=False)
    target = "dining table"
    eye = _Tagged(robot, target)
    cloud_frames = []

    def cloud(frame):
        cloud_frames.append(frame["metadata"]["n"])
        return {"safest_direction": "FORWARD", "obstacle_ahead": False, "reasoning": "on"}
    if policy == "explore":
        kw = {"vision_fn": PerceptionSight(eye), "navigator": FakeNav(robot)}
    else:
        kw = {"vision_fn": TieredVision(eye, cloud, async_cloud=True, stale_after=1, steer_on_sight=True)}
    runner = MissionRunner(robot, target_object=target, policy=policy, inventory_sight="on",
                           world=mock_world_for(robot), max_steps=60, clock=lambda: grid.sim_time,
                           idle=robot.pass_time, **kw)
    at, given, ask = {}, [], runner._hold_capture

    def hold(frame):
        ask(frame)
        if runner._capture is not None:
            at[frame["metadata"]["n"]] = (runner._capture.pose, runner._capture.step)
    monkeypatch.setattr(runner, "_hold_capture", hold)
    # Every frame is joined here, so that one joined to another's pose shows;
    # the moving rule has its own tests above.
    monkeypatch.setattr(runner, "_moved_since", lambda asked_at: False)
    real = runner.inventory.observe
    monkeypatch.setattr(runner.inventory, "observe",
                        lambda dets, pose, scan, **k: (given.append((dets, pose, k)), real(dets, pose, scan, **k)))
    runner.start()
    while runner.tick():
        pass
    joined = []
    for dets, pose, k in given:
        assert k["floor_camera"] == CAMERA
        [n] = [n for n, (p, _) in at.items() if p is pose]
        joined.append(n)
        said = eye.answers[n]
        assert k["step"] == at[n][1] and k["pan_deg"] == eye.truth[n]["pan_deg"]
        if dets:
            assert said["status"] == "detected" and k["asked"] == []
            assert dets[0]["bearing_deg"] == said["bearing_deg"] - said["pan_deg"]
        else:
            assert said["status"] == "absent" and k["asked"] == [target]
    assert joined == sorted(set(joined)) and len(joined) >= 5
    assert any(d for d, _, _ in given) and any(not d for d, _, _ in given)
    assert sum(runner.sight_frames.values()) >= len(joined)
    assert policy == "explore" or len(cloud_frames) >= 3


def test_a_find_on_then_one_off_through_the_mission_upload_nothing(monkeypatch, tmp_path):
    """C4 and C10 point 3 by the mission's own sink: what the switch put in the
    chain on a map keeps its later reports local."""
    s3 = _Bucket()
    store = _store(tmp_path, s3)

    def mission(name, sight, dets=None):
        b = _Bench(monkeypatch, sight=sight, head=False, max_steps=1)
        b.r.inventory_sink = lambda report: store.save(name, report)
        b.scan = _scan({0: 2.0})
        b.r.inventory_prior = store.latest_for
        b.frames = {"detections": dets} if dets is not None else {}
        b.look(SEEN)
        b.r.stop("over")
        return b.r
    on = mission("one", "on")
    assert on.inventory_report()["sight_frames"] == {"seen": 1}
    off = mission("two", "off", [])
    assert off.inventory.carried == 1 and store.latest_for("f1")["candidates"][0]["sight"] == "perception"
    assert s3.puts == []


def test_the_frames_age_is_the_cameras_own_limit():
    from control import mission_runner as mr
    from robot.camera_stream import DEFAULT_STALE_S
    assert mr.FRAME_AGE_S == DEFAULT_STALE_S
    assert (mr.SIGHT_TURNED_DEG, mr.SIGHT_MOVED_M, inv.ABSENT_FLOOR_P) == (5.0, 0.20, 0.05)


@pytest.mark.parametrize("name, visible, none, no_crop, at_5, true_5, at_10, true_10, true", [
    ("evaluations/inventory-346/heldout-live.json", 222, 50, 16, 17, 1236, 21, 1272, 1349),
    ("evaluations/gpu-yoloe/yoloe-11s-seg_none.json", 323, 72, 18, 19, 851, 27, 868, 909)])
def test_the_absent_floors_recorded_counts(name, visible, none, no_crop, at_5, true_5, at_10, true_10, true):
    """C10 point 1, recomputed from the two files recorded on phone walks with
    the shipped detector (not the Rover's camera)."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("absent_floor_3460", RECORDS / "absent_floor.py")
    af = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(af)
    assert name in af.FILES and len(af.FILES) == 2
    for floor, false_looks, true_looks in ((None, none, true), (inv.ABSENT_FLOOR_P, at_5, true_5),
                                           (0.10, at_10, true_10)):
        assert af.counts(name, floor) == {
            "visible": visible, "false_looks": false_looks, "false_no_crop": no_crop,
            "true_absent": true, "true_looks": true_looks}


# ---------- M226: whose sighting it is ----------

def _named(*rows, sight=inv.SIGHT_PERCEPTION):
    i = Inventory(sight=sight)
    i.seed("f1", {"frame_id": "f1", "carry_seq": 3, "reported": [
        {"label": n, "x_m": x, "y_m": -2.0, "belief": 0.9, "votes": {n: 2}, "seen_seq": 3} for n, x in rows]})
    return i


def _sights(i, label, n=3, bearing=0.0):
    """`n` looks that see `label` 2 m ahead (at x = 0, y = -2), each a new view."""
    for m in range(n):
        x = 0.55 * (m % 2)
        b = math.degrees(math.atan2(0.0 - x, 2.0))
        i.observe([{"label": label, "bearing_deg": b + bearing}], {**_pose(x=x), "frame_id": "f1"},
                  _scan({b + bearing: math.hypot(x, 2.0)}), asked=[])
    return i


def _places(i, target):
    """The names of the places the next find for `target` goes to first."""
    from tests.test_last_seen import _recalled
    rep = i.report()
    rows = {(d["x_m"], d["y_m"]): d["label"] for d in rep["reported"] + rep["candidates"]}
    return [rows[tuple(at)] for at in _recalled(rep, target)]


def test_a_broader_finds_looks_keep_the_longer_name():
    i = _sights(_named(("red backpack", 0.0)), "backpack", n=5)
    [lm] = i.landmarks
    assert lm.label == "red backpack" and dict(lm.votes) == {"red backpack": 7}
    assert lm.seen_seq == i.carry_seq
    assert _places(i, "red backpack") == _places(i, "backpack") == ["red backpack"]


@pytest.mark.parametrize("there, seen", [("cupboard", "cup"), ("phone charger", "phone"),
                                         ("backpack", "red backpack"), ("redbackpack", "backpack")])
def test_any_other_name_takes_no_sighting_of_it(there, seen):
    """0.4 m apart: nearer than MERGE_M and out of RELABEL_M."""
    i = _sights(_named((there, 0.4)), seen)
    assert [(lm.label, dict(lm.votes)) for lm in i.landmarks] == [(there, {there: 2}), (seen, {seen: 3})]
    assert there in _places(i, there)


def test_the_exact_name_takes_it_first():
    i = _sights(_named(("red backpack", 0.0), ("backpack", 0.4)), "backpack")
    assert [(lm.label, dict(lm.votes)) for lm in i.landmarks] == [
        ("red backpack", {"red backpack": 2}), ("backpack", {"backpack": 5})]


def test_the_simulators_own_names_are_as_before():
    i = _sights(_named(("red backpack", 0.0), sight=None), "backpack")
    assert dict(i.landmarks[0].votes) == {"red backpack": 2, "backpack": 3}


def test_a_plain_one_in_its_place_refreshes_it_until_it_is_asked_for():
    """The limit written in the plan."""
    first = _sights(_named(("red backpack", 0.0)), "backpack").report()
    i = Inventory(sight=inv.SIGHT_PERCEPTION)
    i.seed("f1", first)
    assert _places(i, "red backpack") == ["red backpack"]
    _absent(i, asked=("red backpack",))
    assert i.landmarks[0].misses == 2 and i.landmarks[0].belief < inv.STALE_BELIEF + 1e-9


@pytest.mark.parametrize("apart", [0.10, 0.25, 0.35, 0.45])
@pytest.mark.parametrize("there, seen", [("phone charger", "phone"), ("phone", "phone charger")])
def test_a_phone_beside_a_phone_charger(there, seen, apart):
    """M227, in both orders: two landmarks, each find recalls its own, and
    neither a later mission's seed nor a look joins them again."""
    i = _sights(_named((there, apart)), seen)
    for _ in range(3):
        assert [(lm.label, set(lm.votes)) for lm in i.landmarks if lm.label == there] == [(there, {there})]
        assert [(lm.label, set(lm.votes)) for lm in i.landmarks if lm.label == seen] == [(seen, {seen})]
        assert len(i.landmarks) == 2
        assert there in _places(i, there) and seen in _places(i, seen)
        held, i = i.report(), Inventory(sight=inv.SIGHT_PERCEPTION)
        i.seed("f1", held)
        _sights(i, seen, n=2)


@pytest.mark.parametrize("asked, other", [("phone", "phone charger"), ("phone charger", "phone")])
def test_a_miss_for_one_name_never_ages_the_other(asked, other):
    i = _named((asked, 0.1), (other, 0.0))
    _absent(i, asked=(asked,))
    by = {lm.label: lm for lm in i.landmarks}
    assert by[asked].misses == 2 and by[asked].belief < 0.8
    assert by[other].misses == 0 and by[other].belief == pytest.approx(0.9) and by[other]._pending_miss is None


def test_the_fuller_name_still_votes_on_the_shorter_one():
    i = _sights(_named(("backpack", 0.1)), "red backpack")
    assert [(lm.label, dict(lm.votes)) for lm in i.landmarks] == [
        ("red backpack", {"backpack": 2, "red backpack": 3})]


@pytest.mark.parametrize("there, seen", [("phone charger", "phone"), ("couch", "sofa")])
def test_the_simulators_relabel_rule_is_as_it_was(there, seen):
    i = _sights(_named((there, 0.1), sight=None), seen)
    assert [(lm.label, dict(lm.votes)) for lm in i.landmarks] == [(seen, {there: 2, seen: 3})]


# ---------- the finds' harness: the stand-in's errors, and the scoring ----------

def _finds():
    import importlib.util
    spec = importlib.util.spec_from_file_location("finds_3460", RECORDS / "finds.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _stand_in(finds, step_deg):
    """20,000 frames of a thing in view 1.5 m off, the robot turning `step_deg` each."""
    import random
    grid = SimpleNamespace(x=5.0, y=5.0, theta=0.0, objects={(9, 4): "sock"}, object_heights={"sock": 0.05})
    robot = SimpleNamespace(pass_time=lambda s: None, get_camera_frame=lambda: {
        "detections": [{"label": "sock", "distance_m": 1.5, "bearing_deg": 0.0}], "pan_deg": 0.0})
    eye, said = finds.StandIn(robot, grid, "sock", random.Random(1)), []
    for _ in range(20000):
        grid.theta += math.radians(step_deg)
        frame = robot.get_camera_frame()
        assert "detections" not in frame and frame["metadata"]["source"] == "stand-in"
        try:
            said.append(eye.perceive(frame).as_dict())
        except TimeoutError:
            said.append(None)
    return said


@pytest.mark.parametrize("step_deg, after", [(0.0, 0.61), (90.0, 0.22)])
def test_the_stand_ins_errors_are_the_plans(step_deg, after):
    """C7 and C10 point 2. Simulator: a stand-in, no detector."""
    said = _stand_in(_finds(), step_deg)
    near = lambda got, want: got == pytest.approx(want, abs=0.02)     # noqa: E731
    assert near(said.count(None) / len(said), 1 / 20)
    assert near(sum(p is not None and p["status"] == "unavailable" for p in said) / len(said), 1 / 7)
    looked = [p for p in said if p is not None and p["status"] != "unavailable"]
    missed = [p["status"] == "absent" for p in looked]
    assert near(sum(missed) / len(missed), 0.22)
    assert near(sum(b for a, b in zip(missed, missed[1:]) if a) / sum(missed[:-1]), after)
    whys = [inv.read_perception(p, "sock")[0] for p in looked]
    assert near(whys.count("borderline") / sum(missed), 2 / 3)
    assert whys.count("seen") == len(missed) - sum(missed)


def _find_rows(finds, a_house=60, **more):
    """A whole seed's rows, every find alike."""
    row = {"seed": 1, "low": "on", "s": 100.0, "outcome": "found", "path": "p", "contacts": 0, "wrong_found": False,
           "sight_frames": {"seen": 2, "absent": 1, "moving": 1}, "drawn": {},
           "tally": {"no_answer_frames": 1, "shadow_lowered_asked": 1}, "things_sighted": 1, "things_held": 1,
           "reported": 1, "reported_right": 1, "carried_target": 1, "forgot": [1, 0, 0],
           "forgot_shadow": [1, 1, 0], "close_pairs": [0, 0], "close_pairs_shadow": [1, 1], "capped": False,
           "longest_read_gap_s": 1.0, "arrivals_refused": 0, **more}
    return [{**row, "house": h, "k": k, "arm": arm, "find": find}
            for h in finds.HOUSES for k in range(a_house)
            for arm in (("sight", "full") if k < finds.SECONDS else ("sight",))
            for find in (("first", "second") if k < finds.SECONDS else ("first",))]


def _met(out):
    return {bar: v["met"] for bar, v in out.items() if bar.startswith("bar")}


def test_the_finds_are_scored_as_written():
    finds = _finds()
    rows = _find_rows(finds)
    out = finds.score(rows)
    assert (out["first_finds"], out["pairs"], out["missing"], out["twice"]) == (180, 60, 0, 0)
    assert _met(out) == dict.fromkeys(("bar2", "bar3", "bar5", "bar6", "bar11", "bar12"), True)
    assert out["bar5"]["ratio"] == 1.0 and out["bar5"]["same_first"] == 60 and out["moving_share"] == 0.25
    for r in rows:                                    # 31 of 60, quick, and not finds
        if r["arm"] == "sight" and r["find"] == "second" and r["k"] < 11 - (r["house"] != finds.HOUSES[0]):
            r.update(outcome="exhausted", s=50.0)
    out = finds.score(rows)
    assert out["bar5"]["found"] == [29, 60] and out["bar5"]["median_s"] == [finds.LIMIT_S, 100.0]
    assert not out["bar5"]["met"]


@pytest.mark.parametrize("found, evidence", [(30, True), (29, False)])
def test_bar_5_needs_half_the_full_arms_finds(found, evidence):
    finds = _finds()
    rows = _find_rows(finds)
    for r in rows:
        if r["find"] == "second" and r["k"] * 3 + finds.HOUSES.index(r["house"]) >= found:
            r.update(outcome="out_of_budget", s=1200.0)
    bar = finds.score(rows)["bar5"]
    assert (bar["met"], bar["evidence"], bar["found"], bar["both_found"]) == (evidence, evidence, [found] * 2, found)
    assert bar["both_found_median_s"] == [100.0, 100.0]


def test_a_sample_of_240_keeps_the_60_second_finds_and_their_starts():
    finds = _finds()
    out = finds.score(_find_rows(finds, 80), 80)
    assert (out["first_finds"], out["pairs"], out["missing"]) == (240, 60, 0) and out["bar11"]["met"]
    assert finds.score(_find_rows(finds), 80)["bar11"]["met"] is None
    assert set(_met(finds.score(_find_rows(finds, 80)[:-1])).values()) == {None}      # a 240 read as a 180
    firsts = [finds.first_start(k) for k in range(80)]
    assert firsts[:60] == list(range(60)) and not set(firsts) & {60 + k for k in range(finds.SECONDS)}
    assert len(set(firsts)) == 80 and max(firsts) < 120


def test_the_counted_run_of_seed_4630_is_recorded_and_it_failed_bar_12():
    """A record of the one counted run (January 2, 2027; simulator, no detector), not a pass: bar 12 FAILED."""
    finds = _finds()
    at = Path(finds.__file__).parent
    raw = (at / "finds-4630.jsonl").read_text()
    assert hashlib.sha256(raw.encode()).hexdigest() == (
        "9acfde96af51b52be617c4adc8b3bd9b1d45565b8be665bd71e149cdd218dd6b")
    rows = [json.loads(x) for x in raw.splitlines()]
    out = finds.score(rows, 80)
    assert json.loads(json.dumps(out)) == json.loads((at / "finds-4630-score.json").read_text())
    assert len(rows) == 480 and out["seeds"] == [4630]
    assert (out["first_finds"], out["pairs"], out["missing"], out["extra"], out["twice"]) == (240, 60, 0, 0, 0)
    assert _met(out) == {"bar2": True, "bar3": True, "bar5": False, "bar6": False, "bar11": True, "bar12": False}
    failed = out["bar12"]
    assert (failed["held"], failed["things_sighted"], failed["share"]) == (106, 158, 0.6709)      # the bar is 72%
    assert out["bar2"]["lowered_not_asked"] == 0
    assert (out["bar3"]["recorded_a_miss"], out["bar3"]["frames"]) == (0, 30031)
    assert (out["bar5"]["found"], out["bar5"]["evidence"]) == ([13, 12], False)
    assert (out["bar6"]["contacts"], out["bar6"]["wrong_found"]) == (14614, 0)
    assert out["bar6"]["not_judged"]["sight"]["driving_events"] == 0
    assert (out["bar11"]["right"], out["bar11"]["reported"]) == (106, 107)
    assert [out["empty_arm"][a]["found"] for a in ("empty", "sight", "full")] == [17, 13, 12]


@pytest.mark.parametrize("held, met", [(144, True), (143, False)])
def test_bar_12_is_72_percent_of_the_things_sighted(held, met):
    finds = _finds()
    rows = _find_rows(finds)
    firsts = [r for r in rows if r["arm"] == "sight" and r["find"] == "first"]
    for i, r in enumerate(firsts):
        r.update(things_sighted=2 if i < 20 else 1, things_held=int(i < held))      # 200 things
    bar = finds.score(rows)["bar12"]
    assert (bar["things_sighted"], bar["held"], bar["met"]) == (200, held, met)


def test_why_the_finds_failed():
    finds = _finds()
    rows = [{"outcome": o, "drawn": {"detected": n}, "arrivals_refused": no,
             "end_reason": "vision unavailable 3 times in a row"} for o, n, no in (
        ("found", 3, 1), ("out_of_budget", 0, 0), ("out_of_budget", 2, 0), ("out_of_budget", 2, 1),
        ("arrived_unconfirmed", 2, 0), ("exhausted", 2, 0), ("failed", 0, 0))]
    assert finds._why_failed(rows)["causes"] == {"never_sighted": 1, "time_limit": 1, "arrival_refused": 1,
                                                 "arrival_unconfirmed": 1, "other: exhausted": 1,
                                                 "three_vision_failures": 1}
    crash = {"outcome": "failed", "drawn": {"detected": 0}, "arrivals_refused": 1, "end_reason": "step failed: KeyError"}
    assert finds._why_failed([crash])["causes"] == {"other: failed": 1}


def test_the_sample_size_is_60_or_80_and_loses_no_file():
    finds = _finds()
    for argv in (["score", "--finds", "80", "a", "b"], ["score", "a", "--finds", "80", "b"]):
        assert finds._size(argv) == 80 and argv == ["score", "a", "b"]
    assert finds._size(["score", "a"]) == 60
    for bad in (["--finds", "20"], ["--finds"]):
        with pytest.raises(SystemExit):
            finds._size(bad)


def test_contacts_are_split_into_kinds_and_episodes():
    finds = _finds()
    turn = lambda x, t, what="low": ("turning", x, 1.0, t, what)                       # noqa: E731
    out = finds._touches([turn(1.0, 0.0), turn(1.0, 0.1), turn(1.01, 4.0), turn(1.0, 20.0, "tall"),
                          turn(2.0, 20.1), ("driving", 2.0, 1.0, 20.2, "wall")])
    assert (out["turning_events"], out["turning_episodes"], out["turning_episodes_low"]) == (5, 3, 2)
    assert (out["turning_events_low"], out["turning_events_tall"], out["driving_events_wall"]) == (4, 1, 1)
    assert finds._touches([]) == {}


@pytest.fixture
def own_sim(monkeypatch):
    """The finds clear `SIM_*`, set the low things' scatter and quiet the log: put back after."""
    for var in [v for v in os.environ if v.startswith("SIM_")]:
        monkeypatch.delenv(var)
    monkeypatch.setenv("SIM_LOW_SCATTER", "")
    level = logging.root.manager.disable
    yield
    logging.disable(level)


@pytest.mark.parametrize("low, says", [(True, "low"), (False, "tall")])
def test_a_contact_says_what_was_touched_and_moves_nothing(monkeypatch, own_sim, low, says):
    from sim.grid_world import GridWorld
    finds = _finds()
    grid = finds._house("scaled_house", 0, 1)
    (cx, cy), _ = finds._sweep().starts(grid, 1, 1)[0]
    grid.x, grid.y, grid.theta = cx + 0.5, cy + 0.5, 0.0
    cell = (cx + 1, cy)
    monkeypatch.setattr(GridWorld, "solid_cells", property(lambda self: frozenset({cell})))
    monkeypatch.setattr(GridWorld, "low_cells", property(lambda self: frozenset({cell} if low else ())))
    said, record = [], grid._record
    grid._record = lambda e: (said.append((e, finds._touched(grid, e), (grid.x, grid.y, grid.theta))), record(e))
    grid.translate(1.0)
    event, what, pose = said[-1]
    assert event.startswith("BLOCKED at") and what == says and pose == (grid.x, grid.y, grid.theta)
    grid.x, grid.y = cx + 0.5, cy + 0.5
    for way in (1, -1):
        grid.theta, n = -way * math.pi / 2, len(said)
        grid.x = cell[0] - grid.outline_half_width - 0.05         # beside it, along it: a corner sweeps in
        grid.rotate(way * math.pi / 4)
        assert len(said) == n + 1 and "turning" in said[-1][0] and said[-1][1] == says
        assert said[-1][2] == (grid.x, grid.y, grid.theta)


def _with_empty(finds, **more):
    rows = _find_rows(finds)
    return rows, [{**r, "arm": "empty", "carried_target": 0, **more} for r in rows
                  if r["arm"] == "sight" and r["find"] == "second"]


def test_the_empty_arm_is_printed_and_changes_no_bar():
    finds = _finds()
    rows, empty = _with_empty(finds, outcome="out_of_budget", s=1200.0, contacts=9, wrong_found=True)
    before, after = finds.score(rows), finds.score(rows + empty)
    print_only = {"empty_arm"}
    assert {k: v for k, v in before.items() if k not in print_only} == \
        {k: v for k, v in after.items() if k not in print_only}
    got = after["empty_arm"]
    assert before["empty_arm"]["finds"] == 0 and got["finds"] == 60
    assert got["complete"] and not before["empty_arm"]["complete"]
    assert not any(finds.score(rows + bad)["empty_arm"]["complete"] for bad in (empty[1:], empty + empty[:1]))
    assert got["sight"]["found"] == 60 and got["empty"] == {"found": 0, "median_s": 1200.0, "mean_s": 1200.0}
    assert (got["sight_only_found"], got["empty_only_found"]) == (60, 0)


def test_bar_6_prints_what_was_touched_and_is_judged_as_before():
    finds = _finds()
    rows = _find_rows(finds, contacts=2, touches={"turning_events": 2, "turning_events_low": 2,
                                                  "turning_episodes": 1, "turning_episodes_low": 1})
    bar = finds.score(rows)["bar6"]
    assert bar["met"] is False and bar["contacts"] == 480
    sight = bar["not_judged"]["sight"]
    assert (sight["finds"], sight["finds_turning"], sight["finds_driving"]) == (240, 240, 0)
    assert (sight["turning_events"], sight["turning_episodes"], sight["turning_events_low"]) == (480, 240, 480)
    assert bar["not_judged"]["first_pairs_equal_contacts"] == [60, 60]


def test_bar_1s_digest_leaves_out_the_goal_ends_own_reads(monkeypatch, own_sim):
    """Its thread reads by the wall clock: extra reads there change nothing, one on the mission's thread does."""
    import threading
    from control.mission_runner import MissionRunner
    finds = _finds()
    tick = MissionRunner.tick

    def digest(thread):
        def more(self):
            read = self.robot.get_scan
            if thread is None:
                read()
            elif thread:
                t = threading.Thread(target=read, name=thread)
                t.start()
                t.join()
            return tick(self)
        monkeypatch.setattr(MissionRunner, "tick", more)
        return finds.off_mission(("scaled_house", 5, 4620))["digest"]
    plain = digest("")
    assert digest("mission-goal-end") == plain and digest(None) != plain


def test_same_reads_every_stored_field():
    finds = _finds()
    old = _find_rows(finds)
    assert finds.same(old, [{**r, "touches": {}} for r in old])["differ"] == []
    assert finds.same(old, old[1:])["same"] == len(old) - 1
    assert finds.same(old, [{**old[0], "path": "q"}, *old[1:]])["same"] == len(old) - 1


def test_what_the_sightings_were_lost_to():
    finds = _finds()
    base = {"things_held": 0, "reported": 0, "candidates": 0}
    rows = [{**base, "drawn": {"detected": 4}, "sight_frames": {"moving": 4}},
            {**base, "drawn": {"detected": 4}, "sight_frames": {"seen": 2, "moving": 2}, "candidates": 1},
            {**base, "drawn": {"detected": 2}, "sight_frames": {"seen": 2}, "things_held": 1, "reported": 1},
            {**base, "drawn": {}, "sight_frames": {"moving": 9}}]
    out = finds._lost(rows)
    assert out["finds"] == {"detected": 3, "never_joined": 1, "only_a_candidate": 1, "held": 1}
    assert out["frames_lost_share"] == 0.6 and out["frames"]["moving"] == 6
    full = finds.score(_find_rows(finds))
    assert full["bar11"]["projected"] == {180: 180, 240: 240} and full["bar5"]["full_found_share"] == 1.0


def test_a_sample_with_a_hole_meets_nothing():
    finds = _finds()
    rows = _find_rows(finds)
    for part in (rows[1:], rows + rows[:1], rows[:4], [r for r in rows if r["k"] == 30],
                 rows + [{**r, "seed": 2} for r in rows],
                 [{**r, "low": "off"} for r in rows]):
        assert set(_met(finds.score(part)).values()) == {None}


@pytest.mark.parametrize("more, bar", [
    ({"tally": {"no_answer_frames": 1, "shadow_lowered_asked": 1, "own_lowered_not_asked": 1}}, "bar2"),
    ({"tally": {"no_answer_frames": 1, "shadow_lowered_asked": 1, "shadow_lowered_not_asked": 1}}, "bar2"),
    ({"tally": {"no_answer_frames": 1, "shadow_lowered_asked": 1, "no_answer_changed": 1}}, "bar3"),
    ({"tally": {}}, "bar2"), ({"tally": {}}, "bar3"),                # nothing looked, nothing to meet
    ({"contacts": 1}, "bar6"), ({"wrong_found": True}, "bar6"),
    ({"reported": 20, "reported_right": 18}, "bar11"), ({"things_held": 0}, "bar12")])
def test_one_wrong_row_fails_its_bar(more, bar):
    finds = _finds()
    assert _met(finds.score(_find_rows(finds, **more)))[bar] is False


# ---------- the check after the rounding fix ----------

def _fixed():
    import importlib.util
    here = Path(__file__).resolve().parents[1] / "evaluations" / "real-sightings-3460"
    spec = importlib.util.spec_from_file_location("fixed_3460", here / "fixed.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    rows = [json.loads(x) for x in (here / "finds-4620.jsonl").read_text().splitlines()]
    return mod, [{**r, "code": "c"} for r in rows if r["arm"] == "sight" and r["find"] == "first"]


def test_the_check_says_which_bar_missed_and_fails(tmp_path, capsys):
    fixed, rows = _fixed()
    out = tmp_path / "rows.jsonl"

    def says(rows):
        out.write_text("".join(json.dumps(r) + "\n" for r in rows))
        fixed.main(["compare", str(out)])
    says(rows)
    assert json.loads(capsys.readouterr().out)["changed"] == {"path": 0, "outcome": 0}
    with pytest.raises(SystemExit, match="MISSED on seed 4620: bar3$"):
        says([{**rows[0], "tally": {**rows[0]["tally"], "no_answer_changed": 1}}, *rows[1:]])
    with pytest.raises(SystemExit, match="MISSED on seed 4620: bar11$"):
        says([{**r, "reported_right": 0} for r in rows])
    for bad in (rows[1:], [{**rows[0], "code": "d"}, *rows[1:]], [{**rows[0], "low": "off"}, *rows[1:]], []):
        with pytest.raises(SystemExit, match="^(?!MISSED)"):
            says(bad)


def test_the_check_refuses_code_no_commit_names(monkeypatch):
    fixed, _ = _fixed()
    said = {"status": " M brain/inventory.py\n", "rev-parse": "abc\n"}
    monkeypatch.setattr(fixed.subprocess, "run", lambda cmd, **kw: SimpleNamespace(stdout=said[cmd[3]]))
    with pytest.raises(SystemExit, match="brain/inventory.py"):
        fixed.commit()
    said["status"] = ""
    assert fixed.commit() == "abc"
    assert {"bodies", "tests"} <= set(fixed.CODE)           # the finds read the body, and drive a class in tests/


def test_the_check_on_the_fixed_code_is_recorded():
    """Simulator, no detector, the tuning seeds: a check, not a counted run."""
    fixed, _ = _fixed()
    here = Path(fixed.__file__).parent
    got = {s: fixed.compare([json.loads(x) for x in (here / f"fixed-{s}.jsonl").read_text().splitlines()])
           for s in fixed.SEEDS}
    for s, before, after, moving, gained in ((4620, ([86, 86], [86, 113]), ([90, 90], [90, 113]), (2283, 2039), 4),
                                             (4621, ([88, 88], [88, 115]), ([90, 91], [90, 117]), (2381, 2174), 2)):
        g = got[s]
        assert g["holds"] == {"bar2": True, "bar3": True, "bar11": True}
        assert g["code"].startswith("51c0af852")
        assert ((g["before"]["bar11"], g["before"]["bar12"]), (g["after"]["bar11"], g["after"]["bar12"])) == (before, after)
        assert (g["before"]["detections_moving"], g["after"]["detections_moving"]) == moving
        assert g["changed"] == {"path": 0, "outcome": 0} and g["held"] == {"gained": gained, "lost": 0}
    assert [(got[s]["after"]["bar3_frames"], got[s]["after"]["detections"]) for s in fixed.SEEDS] == [(18601, 4449),
                                                                                                      (17670, 4569)]


def test_what_put_the_one_wrong_report_there_is_recorded():
    """Simulator, no detector. 4621's finds with a wrong report, or a thing
    newly sighted and not held: the stand-in's short ranges, not the join."""
    import importlib.util
    here = Path(__file__).resolve().parents[1] / "evaluations" / "real-sightings-3460"
    spec = importlib.util.spec_from_file_location("why_candidate_3460", here / "why_candidate.py")
    why = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(why)
    rows = [json.loads(x) for x in (here / "why-fixed-4621.jsonl").read_text().splitlines()]
    three = [("home_first_floor", 7), ("scaled_house", 14), ("home_first_floor", 34)]
    assert [(r["house"], r["k"]) for r in rows] == [(r["house"], r["k"]) for r in why.after_the_fix()] == three
    assert all(set(r["changed"]) <= {"s", "off_m"} for r in rows)
    wrong, late, far = rows
    assert [(e["right"], e["off_m"], e["hits"]) for e in wrong["ends"]] == [(False, 0.52, 2), (True, 0.23, 1)]
    hits = [f for f in wrong["log"] if f["hit"] == [1]]
    assert [(f["range"]["true"], f["drew_m"], f["range"]["used"]) for f in hits] == [(2.11, 1.52, 1.44), (1.48, 1.23, 1.11)]
    assert [(e["right"], e["hits"]) for e in late["ends"]] == [(True, 1)] and far["ends"] == []
    for r in rows:                      # each find's first joined frame was dropped before the fix, by the rounding
        first = next(f for f in r["log"] if f["why"] == "seen")
        assert 0 < first["motion"]["drove"] - 0.20 < 1e-12
    assert 0 < hits[0]["motion"]["drove"] - 0.20 < 1e-12        # and so was the one that made the wrong report
    with pytest.raises(SystemExit):
        why.main(["--fixed"])                                   # the output's name forgotten
