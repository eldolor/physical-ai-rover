# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.373.L: what the policy read, on the step row, and played back from it.

Missions run in process (tests/test_explore.py's fake nav2) through the real
runner and the real recorder, once with a record and once without. No number
here is a score: the live runs' are in `evaluations/mission-record-3373/`.
"""

import collections
import json
import shutil
import threading
from pathlib import Path

import pytest

from control import mission_replay as mr
from control.brain_config import load_brain_config
from control.mission_runner import MissionRunner
from control.walk_store import LocalWalkStore
from control.stream_recorder import MapRead, MissionRecorder, TickReads, unpack_map
from sim.maps import build_world
from sim.mock_robot import MockRobot
from sim.mock_world import MockWorld
from tests.test_explore import FakeNav, StuckNav, WalkingNav
from tests.test_held_3230 import HeldNav

CONFIG_KEYS = ("min_distance_cm", "explore_goal_policy", "explore_hazards", "explore_drops",
               "explore_felt", "explore_held", "explore_climb", "explore_held_keep",
               "room_label_mode", "room_label_doors", "stuck_after")
READS = ("get_camera_frame", "get_scan", "get_depth_grid", "get_odometry", "get_wheel_state",
         "get_distance", "get_battery", "get_pose", "get_map", "get_goal", "set_goal",
         "cancel_goal", "drive_forward", "reverse", "turn_left", "turn_right", "look_left",
         "look_right", "look_center", "stop")


def _counted(calls, *things):
    """Every read, move and goal call on these objects, in order. The end's
    own thread polls beside the tick, so only this thread's are compared."""
    me = threading.get_ident()
    for thing in things:
        for name in READS:
            real = getattr(thing, name, None)
            if real is None:
                continue

            def call(*a, _real=real, _name=name, **k):
                if threading.get_ident() == me:
                    calls.append(_name)
                return _real(*a, **k)
            setattr(thing, name, call)


def _mission(tmp_path, record=True, nav=WalkingNav, house="scaled_house", target="red backpack",
             ticks=600, before=None, **kw):
    """(runner, the record's directory, every call, every choice)."""
    grid = build_world(house)
    robot, world = MockRobot(grid, render=False), MockWorld(grid)
    navigator = nav(robot)
    look = robot.get_camera_frame               # the robot server stamps the source
    robot.get_camera_frame = lambda: {**(f := look()), "metadata": {**(f.get("metadata") or {}),
                                                                    "source": "sim"}}
    calls = []
    _counted(calls, robot, world, navigator)
    config = load_brain_config()
    job = {} if target else {"job": "survey"}
    runner = MissionRunner(robot, target_object=target, policy="explore", navigator=navigator,
                           world=world, max_steps=200, clock=lambda: grid.sim_time,
                           idle=robot.pass_time, **job, **{k: config[k] for k in CONFIG_KEYS}, **kw)
    rec = None
    if record:
        meta = {"kind": "find" if target else "survey", "job": "find" if target else "survey",
                "policy": "explore", "target_object": target, "body": "sim",
                "brain_config": config, "room_hint": runner.room_hint, "explore_ask": False}
        rec = MissionRecorder(LocalWalkStore(str(tmp_path)), "m1", runner, meta=meta).open()
        runner.record_sink = rec
    if before is not None:
        before(runner, grid)
    runner.start()
    if rec is not None:
        rec.start()
    n = 0
    while n < ticks and runner.tick():
        n += 1
    runner.stop("the test's end")
    if rec is not None:
        rec.stop()
        assert rec.finished.wait(20)
        assert rec.write_errors == rec.rows_dropped == rec.maps_read_failed == 0
    choices = [(e["event"], e.get("kind"), e.get("goal"), e.get("action"), e.get("pose"))
               for e in runner.agent.events]
    return runner, tmp_path / "m1", calls, choices


def _steps(d):
    return [r for r in map(json.loads, (d / "trace.jsonl").read_text().splitlines())
            if r["kind"] == "step"]


MISSIONS = {"find": dict(), "jumps": dict(nav=FakeNav), "survey": dict(target=None),
            "stuck": dict(nav=StuckNav, ticks=80),
            "absent": dict(target="purple elephant", ticks=300)}


@pytest.fixture(scope="module")
def recorded(tmp_path_factory):
    """Each mission of MISSIONS once, for the tests that only read it."""
    done = {}

    def get(how):
        if how not in done:
            done[how] = _mission(tmp_path_factory.mktemp(how), **MISSIONS[how])
        return done[how]
    return get


def _copy(d, tmp_path):
    return Path(shutil.copytree(d, tmp_path / "copy"))


@pytest.mark.parametrize("how", MISSIONS)
def test_a_recorded_explore_mission_replays_with_every_input_held(recorded, how):
    _, d, _, _ = recorded(how)
    got = mr.replay_record(mr.load_record(d))
    assert len(got["steps"]) > 5
    assert [s for s in got["steps"] if not s["reproduced"]] == []


@pytest.mark.parametrize("how", MISSIONS)
def test_recording_adds_no_call_and_changes_no_choice(recorded, tmp_path, how):
    """Criterion 2: the robot, the world and nav2 are asked the same things,
    in the same order, with a record and without one."""
    on = recorded(how)
    off = _mission(tmp_path, False, **MISSIONS[how])
    assert on[3] == off[3]
    assert collections.Counter(on[2]) == collections.Counter(off[2])
    assert on[2] == off[2]
    assert off[0]._reads is None                    # nothing stands around an unrecorded mission


# ---------- the row ----------

class VetoNav(StuckNav):
    """nav2 whose twists the robot server refuses from the third poll on."""

    polls = 0

    def get_goal(self):
        got = super().get_goal()
        self.polls += 1
        if self.goal and self.goal["state"] == "active" and self.polls > 2:
            got = {**got, "vetoed": {"for_s": float(self.polls - 2), "age_s": 0.0,
                                     "source": "scan_footprint", "n": self.polls}}
        return got


def _hem_in(runner, grid):
    """Both ways read shut, so the stall's escape has clearances to read."""
    safety = runner.agent.safety
    safety.forward_clearance = lambda grid=None: (4.0, "scan_footprint")
    safety.reverse_clearance = lambda: (3.0, "scan_footprint")


def test_a_vetoed_goal_and_its_escape_replay_from_the_row(tmp_path):
    """Nowhere in C1's records: nav2's `vetoed`, and what an escape read."""
    runner, d, _, _ = _mission(tmp_path, nav=VetoNav, ticks=60, before=_hem_in)
    steps = _steps(d)
    vetoed = [g for r in steps for g in r["inputs"].get("goal") or () if g and g.get("vetoed")]
    assert vetoed and vetoed[0]["vetoed"]["source"] == "scan_footprint"
    ways = [c for r in steps for k in ("inputs", "inputs_after")
            for c in r[k].get("clearance") or ()]
    assert {"way": "forward", "cm": 4.0, "source": "scan_footprint"} in ways
    assert {c["way"] for c in ways} == {"forward", "reverse"}
    assert any(e["event"] == "veto_stall" for e in runner.agent.events)
    got = mr.replay_record(mr.load_record(d))
    assert [s for s in got["steps"] if not s["reproduced"]] == []


class ToldNav(HeldNav):
    """A robot server that takes explore's hazards as keepout discs."""

    takes = True

    def set_hazards(self, spots, map_id=None):
        return {"accepted": True} if self.takes else {"accepted": False, "reason": "unsupported"}


@pytest.mark.parametrize("takes", [True, False])
def test_a_hazard_post_is_answered_as_the_mission_s_was(tmp_path, monkeypatch, takes):
    """Criterion 4's first run: the replay's nav2 took no hazard, so a felt
    stall wrote a refusal the mission never had, and that read one pose more."""
    config = {**load_brain_config(), "explore_held": "on"}
    monkeypatch.setitem(globals(), "load_brain_config", lambda: config)
    monkeypatch.setattr(ToldNav, "takes", takes)
    runner, d, _, _ = _mission(tmp_path, nav=ToldNav, target="purple elephant", ticks=60)
    events = [e["event"] for e in runner.agent.events]
    assert "felt" in events and runner.agent.hazard_nav_sends
    assert ("hazard_nav_refused" in events) is not takes
    got = mr.replay_record(mr.load_record(d))
    assert [s for s in got["steps"] if not s["reproduced"]] == []


@pytest.mark.parametrize("row, answers", [
    (["felt", "hazard_nav_refused", "goal_ended"], [True, False, True]),    # the felt mark's post
    (["hazard_nav_refused", "felt"], [False, True, True]),                  # the resend before it
    (["felt", "felt", "hazard_nav_refused"], [True, True, False])])
def test_two_posts_on_a_tick_and_only_the_refused_one_is_refused(tmp_path, row, answers):
    """Review: a refusal anywhere on the row refused every post of the tick,
    so its event read a pose out of turn and nothing was named."""
    replay = _replayed(tmp_path, {})
    replay.stage.record.events[0] = [{"event": e, "reason": "timed out"} for e in row]
    nav = replay.navigator
    replay.agent.felt_events = 7                # marks of earlier ticks count for nothing
    nav.begin()
    got = []
    for _ in answers:
        got.append(nav.set_hazards([])["accepted"])
        replay.agent.felt_events += 1
    assert got == answers


@pytest.mark.parametrize("field", ["goal", "detections", "pose", "map", "grid", "odometry"])
def test_a_field_taken_off_the_row_is_named_again(recorded, tmp_path, field):
    """The replay takes each input from the row, and says so when it is gone."""
    d = _copy(recorded("find")[1], tmp_path)
    rows = [json.loads(x) for x in (d / "trace.jsonl").read_text().splitlines()]
    for r in rows:
        for k in ("inputs", "inputs_after"):
            r.get(k, {}).pop(field, None)
    (d / "trace.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    missing = {m for s in mr.replay_record(mr.load_record(d))["steps"] for m in s["missing"]}
    assert mr.READ_NAMES[field] in missing


def test_the_new_replay_does_not_follow_the_recorded_choice(recorded, tmp_path):
    """No peeking, on a record that holds the reads: every field that carries
    a step's own choice is changed and the replay is what it was."""
    d = _copy(recorded("find")[1], tmp_path)
    before = mr.Replay(mr.load_record(d)).run()
    rows = [json.loads(x) for x in (d / "trace.jsonl").read_text().splitlines()]
    for r in rows:
        if r["kind"] == "step":
            r.update(action="REVERSE", reasoning="changed")
            r["scene"] = {**r["scene"], "safest_direction": "REVERSE", "turn_deg": 5}
    (d / "trace.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    assert mr.Replay(mr.load_record(d)).run() == before


def test_the_reads_come_before_and_after_the_choice(recorded):
    d = recorded("find")[1]
    goal = next(r for r in _steps(d) if r["action"] == "GOAL")
    assert {"clock", "pose", "map", "grid", "detections"} <= set(goal["inputs"])
    assert "goal" not in goal["inputs"]             # none was live: not read, so absent
    assert "map" not in goal["inputs_after"] and goal["inputs_after"]["pose"]
    wait = next(r for r in _steps(d) if r["action"] == "WAIT")
    assert wait["inputs"]["goal"][0]["state"] == "active"
    survey = recorded("survey")[1]
    assert all("detections" not in r["inputs"] for r in _steps(survey))


def test_the_map_file_is_the_map_as_it_was_read(tmp_path):
    """One file a map, not one a read; and never a read made for the file."""
    seen = []

    def watch(runner, grid):
        real = runner.agent.world.get_map
        runner.agent.world.get_map = lambda: (seen.append(real()), dict(seen[-1]))[1]
    _, d, _, _ = _mission(tmp_path, before=watch)
    names = [n for r in _steps(d) for k in ("inputs", "inputs_after")
             for n in r[k].get("map") or ()]
    files = sorted(p.name for p in (d / "sensors").glob("read-*.json"))
    assert files and {n.split("/")[1] for n in names} == set(files)
    assert len(files) < len(names)
    assert json.loads((d / "meta.json").read_text())["maps_read"] == len(files)
    for name, got in zip(names, seen):
        assert unpack_map(json.loads((d / name).read_text())) == json.loads(json.dumps(got))


# ---------- absent, null, and what is not the policy's ----------

class _Thing:
    """An agent, its gate, its safety and a navigator, each read as told."""

    def __init__(self, **says):
        self.says = says
        self.world = self.safety = self
        self.reads = None
        self.clock = lambda: 5.0

    def _say(self, name):
        got = self.says.get(name)
        if isinstance(got, Exception):
            raise got
        return got

    def get_pose(self): return self._say("pose")
    def get_map(self): return self._say("map")
    def get_scan(self, max_range_m=None): return self._say("scan")
    def get_depth_grid(self): return self._say("grid")
    def get_odometry(self): return self._say("odometry")
    def get_wheel_state(self): return self._say("wheels")
    def get_goal(self): return self._say("goal")
    def set_goal(self, x, y): return {"accepted": True}
    def floor_clearance(self, grid=None): self.get_scan(); return (None, "floor")
    def reverse_clearance(self): return self._say("reverse")

    def forward_clearance(self, grid=None):
        self.get_scan()                 # as the controller works its answer out
        return self._say("forward")

    def check_and_execute(self, action, **k):
        self.get_scan()
        return {"action": action}


def _reads(**says):
    thing = _Thing(**says)
    reads = TickReads(wall=lambda: 9.0).install(thing, thing, thing)
    reads.begin()
    return thing, reads


def test_absent_was_not_read_and_null_was_not_received():
    down = ConnectionError("no answer")
    thing, reads = _reads(pose={"usable": False}, map=down, goal=down, scan={"usable": False},
                          forward=down, reverse=(None, "scan_footprint"), odometry=down)
    thing.world.get_pose()
    thing.get_scan()
    for call in (thing.world.get_map, thing.get_goal, thing.forward_clearance, thing.get_odometry):
        with pytest.raises(ConnectionError):
            call()                          # the policy still meets the failure itself
    thing.reverse_clearance()
    before, after = reads.take()
    assert before == {"pose": [None], "scan": [None], "map": [None], "goal": [None],
                      "clearance": [{"way": "forward", "cm": None, "source": None},
                                    {"way": "reverse", "cm": None, "source": "scan_footprint"}],
                      "odometry": [None]}
    assert after == {}


def _replayed(tmp_path, inputs):
    """A replay's reads standing on one row that holds `inputs`."""
    from tests.test_mission_replay_3373 import _rewrite, explore_record
    d = explore_record(tmp_path)
    _rewrite(d, lambda r: r.update(inputs=inputs, inputs_after={}) if r["kind"] == "step" else None)
    replay = mr.Replay(mr.load_record(d))
    replay.stage.enter(0)
    replay.reads.begin()
    return replay


def test_a_failed_clearance_fails_its_own_way_only(tmp_path):
    """Review: a bare null was given to the other way's read as well."""
    replay = _replayed(tmp_path, {"clearance": [{"way": "forward", "cm": None, "source": None},
                                                {"way": "reverse", "cm": 40.0, "source": "scan"}]})
    safety = replay.agent.safety
    assert safety.reverse_clearance() == (40.0, "scan")
    with pytest.raises(ConnectionError):
        safety.forward_clearance()
    assert not replay.stage.missing


@pytest.mark.parametrize("reply", [None, 12.0, (), (12.0,), (12.0, "scan", "more"),
                                   {"cm": 12.0, "source": "scan"}, "ab", object()], ids=lambda r: "an object" if type(r) is object else repr(r))
def test_a_clearance_of_an_unexpected_shape_reaches_the_policy_as_it_came(tmp_path, reply):
    """3.373.M: the row unpacked the reply outside any `try`, so another shape
    raised into the policy. On the row it is its own way's failed read."""
    thing, reads = _reads(forward=reply, reverse=(40.0, "scan"))
    assert thing.forward_clearance() is reply
    assert thing.reverse_clearance() == (40.0, "scan")
    kept = reads.take()[0]
    assert kept == {"clearance": [{"way": "forward", "cm": None, "source": None},
                                  {"way": "reverse", "cm": 40.0, "source": "scan"}]}
    safety = _replayed(tmp_path, kept).agent.safety
    assert safety.reverse_clearance() == (40.0, "scan")
    with pytest.raises(ConnectionError):
        safety.forward_clearance()


def test_a_read_the_mission_never_made_is_named(tmp_path):
    """Thermos: one read more than the row holds got the last value unnamed."""
    pose = {"x_m": 1.0, "y_m": 2.0, "heading_deg": 3.0, "map_id": "m", "frame_id": "f"}
    replay = _replayed(tmp_path, {"pose": [pose]})
    assert replay.agent.world.get_pose() == {"usable": True, **pose} and not replay.stage.missing
    assert replay.agent.world.get_pose() == {"usable": True, **pose}
    assert replay.stage.missing == {mr.M_POSE}


def test_a_tick_that_ends_with_no_row_leaves_nothing_listening(tmp_path):
    """Thermos: a refused or failed step left the tick open, and the hold or
    the trip home after it was listened to until the next one."""
    from robot.interface import Preempted

    def held(runner, grid):
        def step():
            assert runner._reads.listening()
            raise Preempted("twin-dpad holds the robot")
        runner.agent.step = step
    runner, d, _, _ = _mission(tmp_path, ticks=3, before=held)
    assert runner._reads is not None and not runner._reads.listening()


def test_the_reads_never_cost_a_row_its_scene(tmp_path, monkeypatch):
    from control import stream_recorder as sr
    rec = _writer(tmp_path)
    scan = {"t": 1.0, "a0": 0.0, "da": 1.0, "r": [1.234] * 360}
    row = {"kind": "step", "scene": {"free_space": "clear"}, "inputs": {"scan": [scan] * 40},
           "inputs_after": {}}
    rec._write("step", None, dict(row))
    wrote = json.loads(rec._trace_rows[-1])
    assert len(rec._trace_rows[-1]) > sr.MAX_STEP_ROW_BYTES and wrote["scene"]
    rec._write("step", None, {**row, "scene": {"note": "x" * sr.MAX_STEP_ROW_BYTES}})
    assert json.loads(rec._trace_rows[-1])["scene_dropped"]


def test_the_wheels_turning_back_are_on_the_row(tmp_path):
    """Review: a felt mark goes astern when they do, and the replay put it ahead."""
    wheel = lambda v: {"velocity_rad_s": v, "position_rad": 0.0}  # noqa: E731
    thing, reads = _reads(wheels={"usable": True, "left": wheel(-2.0), "right": wheel(-1.5)})
    thing.get_wheel_state()
    kept = reads.take()[0]
    assert kept == {"wheels": [{"left": -2.0, "right": -1.5}]}
    assert _replayed(tmp_path / "a", kept).agent._travel_sign() == -1.0
    gone = _replayed(tmp_path / "b", {})
    assert gone.agent._travel_sign() == 1.0 and gone.stage.missing == {mr.M_WHEELS}


def test_the_floor_band_is_kept_only_when_explore_marks_from_it():
    grid = {"pan_deg": 0.0, "floor": {"zones": []}, "zones": [1]}
    thing, reads = _reads(grid=grid)
    thing.get_depth_grid()
    assert reads.take()[0] == {"grid": [{"pan_deg": 0.0}]}
    thing = _Thing(grid=grid)
    thing.hazard_sources = ("floor_band",)
    reads = TickReads().install(thing, thing, thing)
    reads.begin()
    thing.get_depth_grid()
    assert reads.take()[0] == {"grid": [{"pan_deg": 0.0, "floor": {"zones": []}}]}


def test_no_goal_is_a_reply_and_no_detections_is_not():
    thing, reads = _reads(goal={"goal": None})
    thing.get_goal()
    reads.detections({"detections": []})
    assert reads.take()[0] == {"goal": [{"state": None}], "detections": [[]]}
    reads.begin()
    reads.detections({})                    # a frame with no detector behind it
    assert reads.take()[0] == {"detections": [None]}


def test_a_read_inside_another_is_the_outer_ones():
    scan = {"usable": True, "angle_min_deg": 0.0, "angle_increment_deg": 1.0, "ranges_m": [1.0]}
    thing, reads = _reads(scan=scan, forward=(12.0, "scan"), reverse=(1.0, "scan"))
    thing.forward_clearance()
    thing.floor_clearance()                 # a log line's: not filed at all
    with reads.quiet():
        thing.get_scan()                    # the vision call's scene
    thing.check_and_execute("FORWARD")
    thing.get_scan()
    before, after = reads.take()
    assert before == {"clearance": [{"way": "forward", "cm": 12.0, "source": "scan"}]}
    assert after == {"scan": [{"t": 9.0, "a0": 0.0, "da": 1.0, "r": [1.0]}]}


def test_only_the_open_ticks_own_thread_is_kept():
    thing, reads = _reads(pose={"usable": True, "x_m": 1.0, "y_m": 2.0, "heading_deg": 3.0},
                          scan={"usable": False})
    other = threading.Thread(target=thing.world.get_pose)
    other.start()
    other.join()
    late = reads.tier_reader(thing.get_scan)
    assert reads.take() == ({}, {})
    thing.world.get_pose()                  # between ticks: the trip home, a status page
    reads.begin()
    late()                                  # the last tick's abandoned vision call
    now = threading.Thread(target=reads.tier_reader(thing.get_scan))
    now.start()                             # this tick's, on a thread of its own
    now.join()
    assert "tier_scan" in reads.take()[0]


def test_a_journal_that_cannot_start_never_ends_the_mission(tmp_path, monkeypatch):
    def boom(self, *a):
        raise RuntimeError("no")
    monkeypatch.setattr(TickReads, "install", boom)
    runner, d, _, _ = _mission(tmp_path)
    assert runner.status()["outcome"] == "found"
    assert all("inputs" not in r for r in _steps(d))


# ---------- the writer ----------

def _writer(tmp_path, **kw):
    class Idle:
        def is_running(self):
            return False
    return MissionRecorder(LocalWalkStore(str(tmp_path)), "w", Idle(), **kw).open()


def _map(version, cells=(0, 100, -1)):
    return {"usable": True, "map_id": "m", "map_version": version, "width": len(cells),
            "height": 1, "cells": list(cells)}


def test_a_map_that_is_not_filed_says_why(tmp_path, monkeypatch):
    from control import stream_recorder as sr
    monkeypatch.setattr(sr, "MAX_READ_MAPS", 2)
    rec = _writer(tmp_path)
    assert rec._file_read(None) is None
    assert rec._file_read(MapRead(_map(1))) == rec._file_read(MapRead(_map(1))) \
        == "sensors/read-0000.json"
    # A room's name typed on the same map version is another map to the policy.
    named = {**_map(1), "room_labels": {"names": ["den"], "cells": [0, 0, 0]}}
    real = rec._sensors_dir
    monkeypatch.setattr(rec, "_sensors_dir", lambda: (_ for _ in ()).throw(OSError("full")))
    assert rec._file_read(MapRead(named)) == {"not_filed": "error"}
    monkeypatch.setattr(rec, "_sensors_dir", real)
    assert rec._file_read(MapRead(named)) == "sensors/read-0001.json"      # tried again
    assert not MapRead(_map(1)).same(MapRead(_map(1, (0, 0, -1))))     # one version, two maps
    assert rec._file_read(MapRead(_map(3))) == {"not_filed": "cap"}
    assert (rec.maps_read, rec.maps_read_failed, rec.maps_read_skipped) == (2, 1, 1)
    rec.stopped = "disk_floor"
    assert rec._file_read(MapRead(_map(4))) == {"not_filed": "disk_floor"}


@pytest.mark.parametrize("cells", [[0, 100, -1], [0, 300, -1], [0.5, 1.0, 2.0]])
def test_a_packed_map_is_the_same_map(cells):
    m = _map(1, cells)
    assert unpack_map(json.loads(json.dumps(MapRead(m).packed()))) == m


# ---------- the arrival check's scan (tiered), and old records ----------

def test_the_arrival_uses_the_scan_the_check_read(tmp_path):
    """C1's three tiered misses: the nearest scan in the file was from before
    the last move, so the replay arrived one frame late. The row's is used."""
    from tests.test_mission_replay_3373 import _rewrite, _scan, _write, tiered_record
    d = tiered_record(tmp_path)
    _write(d / "sensors" / "scan.jsonl", [_scan(1000.0 + k, 2.0) for k in range(8)])     # all stale
    late = mr.replay_record(mr.load_record(d))["steps"]
    assert late[-1]["replayed"][1] == "FORWARD" and not late[-1]["reproduced"]
    near = {"t": 1005.2, "a0": -180.0, "da": 1.0, "r": [0.35] * 360}

    def hold(r):
        if r["kind"] == "step":
            r["inputs"] = {"scan": [near], "tier_scan": [near]} if r["tick"] >= 6 else {}
            r["inputs"].update(pose=[None], map=[None])
            if r["tick"] == 5:
                r["inputs"]["scan"] = r["inputs"]["tier_scan"] = [{**near, "r": [2.0] * 360}]
            r["inputs_after"] = {}
    _rewrite(d, hold)
    assert [s for s in mr.replay_record(mr.load_record(d))["steps"] if not s["reproduced"]] == []


def test_a_record_of_picked_goals_or_half_a_record_is_refused(tmp_path):
    _, d, _, _ = _mission(tmp_path, ticks=6)
    meta = json.loads((d / "meta.json").read_text())
    (d / "meta.json").write_text(json.dumps({**meta, "explore_ask": True}))
    with pytest.raises(mr.Unsupported, match="explore_ask"):
        mr.Replay(mr.load_record(d))
    (d / "meta.json").write_text(json.dumps(meta))
    rows = [json.loads(x) for x in (d / "trace.jsonl").read_text().splitlines()]
    del next(r for r in rows if r["kind"] == "step")["inputs"]
    (d / "trace.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    with pytest.raises(mr.Unsupported, match="some do not"):
        mr.Replay(mr.load_record(d))


def test_the_request_s_hint_reaches_the_replays_policy(tmp_path):
    _, d, _, _ = _mission(tmp_path, ticks=6, room_hint={"type": "bedroom"})
    assert json.loads((d / "meta.json").read_text())["room_hint"]
    assert mr.Replay(mr.load_record(d)).agent.room_hint == {"type": "bedroom"}


# ---------- the measured results (the desktop simulator, 2026-12-23) ----------

EVAL = Path(__file__).resolve().parent.parent / "evaluations" / "mission-record-3373"


@pytest.mark.parametrize("run, met, steps, lacking", [
    ("l-live-1", False, 3598, {"pose": 2}), ("l-live-1-rescored", True, 3598, {}),
    ("l-live-2", True, 3683, {})])
def test_criterion_4_live_runs_are_pinned(run, met, steps, lacking):
    """Failed on the first run (the replay's hazard answer), met on the second."""
    got = json.loads((EVAL / f"{run}.json").read_text())
    runs = got["runs"]
    assert [r["kind"] for r in runs] == ["explore"] * 3 + ["survey"] + ["tiered"] * 3
    assert all(r["whole"] and not r["dirty"] and not r["write_errors"]
               and not r["maps_read_failed"] and not r["maps_read_skipped"] for r in runs)
    named = collections.Counter()
    for r in runs:
        named.update(r["not_held_by_input"])
    assert dict(named) == lacking and sum(r["steps"] for r in runs) == steps
    assert sum(r["reproduced"] for r in runs) == steps - sum(lacking.values())
    if run != "l-live-1":               # counted from the second scoring on
        assert sum(r["events"]["felt"] for r in runs) == 2      # the case that failed the first
        assert not any(r["events"]["hazard_nav_refused"] for r in runs)
    assert got["criterion_4_met"] is met is (sum(r["not_held"] for r in runs) == 0)


def test_criterion_5_the_tick_cost_failed_its_bar():
    """The rule, written first: the interval's upper end under 10%. It is not."""
    from tests.test_mission_record_3373 import _i_cost
    cost = json.loads((EVAL / "l-cost.json").read_text())
    assert cost["revisions"] == {"base": "ba7aff8d6", "branch": "9b51b1df1"}
    assert len(cost["runs"]) == 48 and all(r["outcome"] == "found" for r in cost["runs"])
    got = _i_cost().paired(cost["runs"])
    assert got == cost["paired"] and got["rounds"] == 12
    assert got["branch_on_over_base_on_pct"] == {"n": 12, "mean": 3.58, "ci95": [-3.83, 10.99]}
    assert _i_cost().mb_per_min(cost["runs"]) == cost["mb_per_min"] == {"base": 1.611, "branch": 1.717}
