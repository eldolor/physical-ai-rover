# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_inventory_mission.py -- the object inventory on the mission path
(PLAN-ros-alignment.md 3.46 criteria 1, 3-5 pinned, and D).

* Criterion 1: the search is identical with the inventory on and off --
  same actions, same outcome -- for the frontier and tiered policies in two
  houses. The inventory is recorded and reported only.
* Criteria 3-5: sweep 3's numbers (`tests/inventory_sweep.py --seed 3462`)
  pinned on a subset, so a regression fails the suite.
* D: the pose and scan are read with the frame; a frame without
  detections costs nothing; nothing in the inventory can fail a mission;
  the brain serves the report and hands it to the store once.
"""
import json
import logging
import math
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from brain.perceive import FrameReportedPipeline
from brain.tiered import TieredVision
from control.brain_server import create_app
from control.inventory_store import InventoryStore, inventory_store_from_config
from control.mission_runner import MissionRunner
from sim.maps import build_world
from sim.mock_robot import MockRobot
from tests import inventory_sweep as sweep
from tests.conftest import mock_world_for

STEPS = 40


def _quiet_cloud(frame):
    return {"obstacles_ahead": [], "free_space": "unknown", "doorway_visible": False,
            "important_objects": [], "safest_direction": "RIGHT",
            "_navigate": {"target_visible": False}}


def _mission(house, policy, inventory, start):
    grid = build_world(house)
    (x, y), theta = start
    grid.x, grid.y, grid.theta = x, y, theta
    robot = MockRobot(grid, render=False)
    kwargs = {}
    if policy == "tiered":
        kwargs["vision_fn"] = TieredVision(FrameReportedPipeline("unicorn"), _quiet_cloud,
                                           steer_on_sight=True)
    runner = MissionRunner(robot, target_object="unicorn", max_steps=STEPS, policy=policy,
                           world=mock_world_for(robot), inventory=inventory, **kwargs)
    runner.start()
    while runner.tick():
        pass
    return runner, grid


def _start(house):
    grid = build_world(house)
    return (grid.x, grid.y), grid.theta


@pytest.mark.parametrize("house", ["scaled_house", "home_first_floor", "complex_house"])
@pytest.mark.parametrize("policy", ["frontier", "tiered"])
def test_criterion_1_the_search_is_identical_with_and_without_it(house, policy):
    on, grid_on = _mission(house, policy, True, _start(house))
    off, grid_off = _mission(house, policy, False, _start(house))
    assert [a.action for a in on.memory.actions] == [a.action for a in off.memory.actions]
    assert on.status()["outcome"] == off.status()["outcome"]
    assert (round(grid_on.x, 6), round(grid_on.y, 6)) == (round(grid_off.x, 6),
                                                          round(grid_off.y, 6))
    assert on.inventory.frames > 0 and off.inventory is None


def test_no_policy_is_handed_the_inventory():
    """Recorded and reported only: the agent never holds a reference."""
    runner, _ = _mission("complex_house", "frontier", True, _start("complex_house"))
    held = [v for v in vars(runner.agent).values() if v is runner.inventory]
    assert not held


def _pinned(edge_gate):
    """Sweep 3's missions 0-2 (seed 3462, amendment 2's judged set) and mission
    3 of seed 3463, as the sweeps run them. The full sweep is
    `python -m tests.inventory_sweep --seed 3462`.

    The last one was seed 3462's mission 3 until 3.446. With the simulator's
    scalar rounded down it takes another route and never sees the bed through
    the doorway. 3.204.D's fault is still there: this mission shows it, the same
    bed at the same doorway."""
    missions = [(3462, 0), (3462, 1), (3462, 2), (3463, 3)]
    logging.disable(logging.WARNING)
    try:
        return [sweep.run_one(sweep.starts(seed=s)[k], seed=s * 100 + k, edge_gate=edge_gate) for s, k in missions]
    finally:
        logging.disable(logging.NOTSET)


@pytest.fixture(scope="module")
def pinned_runs():
    """As shipped: `inventory_edge_gate` off."""
    return _pinned(False)


def _every_bar_but_precision(s):
    assert s["recall"] >= 0.90 and s["recall_small"] >= 0.80
    assert s["placement_median_m"] <= 0.20 and s["placement_p90_m"] <= 0.50
    assert s["duplicates_per_instance"] <= 1.2
    assert s["precision_reported"] - s["precision_all"] >= 0.05


def _wrong(runs):
    """(mission, object) of every reported object where none of its kind stands."""
    return [(k, lm) for k, r in enumerate(runs) for lm in r["report"]["reported"]
            if sweep._nearest_of_class(lm)[1] > sweep.MATCH_M]


def _only_the_known_wrong_bed(runs):
    [(mission, lm)] = _wrong(runs)
    assert (mission, lm["label"]) == (3, "bed")
    assert math.hypot(lm["x_m"] - 4.728, lm["y_m"] - 11.687) <= 0.10


def test_criteria_3_to_5_hold_on_a_pinned_subset(pinned_runs):
    _every_bar_but_precision(sweep.score(pinned_runs))


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=(
    "3.204.D: FAILED since 3.425 (5fb5b7874), 14 of 15 reported objects were right, 0.933, bar 0.95; "
    "15 of 16, 0.938, on the missions pinned since 3.446: "
    "a bed seen through a doorway is placed at the jamb; waits on 3.204.C, `inventory_edge_gate`"))
def test_criterion_4_precision_holds_on_a_pinned_subset(pinned_runs):
    assert sweep.score(pinned_runs)["precision_reported"] >= 0.95


def test_the_one_wrong_object_is_the_bed_at_the_door_jamb(pinned_runs):
    """What the xfail above may hide, by name: any other wrong object fails here (3.204.D)."""
    _only_the_known_wrong_bed(pinned_runs)


def test_a_second_wrong_object_is_not_hidden(pinned_runs):
    runs = [{**r, "report": {**r["report"], "reported": list(r["report"]["reported"])}} for r in pinned_runs]
    [(_, bed)] = _wrong(runs)
    runs[1]["report"]["reported"].append({**bed, "label": "mug", "x_m": 0.0, "y_m": 0.0})
    with pytest.raises(ValueError):
        _only_the_known_wrong_bed(runs)


def test_criteria_3_to_5_all_hold_with_the_edge_gate_on():
    """3.204.B's rule, off by default until 3.204.C: the same missions meet every bar."""
    runs = _pinned(True)
    s = sweep.score(runs)
    _every_bar_but_precision(s)
    assert s["precision_reported"] >= 0.95 and not _wrong(runs)


def test_the_whole_sweeps_numbers_as_recorded():
    """3.204.D's rows: what 3.425 cost here, and the edge gate."""
    here = Path(__file__).resolve().parents[1] / "evaluations" / "phantom-landmark-3204" / "D"
    got = {}
    for f in ("parent-244411e9e", "at-5fb5b7874", "dev", "dev-gate-on"):
        *rows, last = [json.loads(x) for x in (here / f"{f}.jsonl").read_text().splitlines()]
        s, wrong = last["score"], [(r["mission"], w["label"]) for r in rows for w in r["wrong"]]
        got[f] = (round(s["precision_reported"], 3), s["reported"], round(s["recall"], 3), wrong)
    now = (0.972, 108, 0.912, [(3, "bed"), (7, "bathtub"), (19, "red backpack")])
    assert got == {"parent-244411e9e": (0.989, 95, 0.938, [(19, "red backpack")]),
                   "at-5fb5b7874": now, "dev": now, "dev-gate-on": (1.0, 108, 0.945, [])}


class _CountingWorld:
    def __init__(self, inner):
        self.inner, self.poses = inner, 0

    def get_pose(self):
        self.poses += 1
        return self.inner.get_pose()

    def __getattr__(self, name):
        return getattr(self.inner, name)


def test_a_frame_without_detections_costs_no_reads():
    """A real camera frame carries no detections until 3.46 C: the hook
    must not spend a pose and a scan read on it."""
    grid = build_world("scaled_house")
    robot = MockRobot(grid, render=False)
    world = _CountingWorld(mock_world_for(robot))
    runner = MissionRunner(robot, target_object="unicorn", max_steps=3, policy="frontier",
                           world=world, detections_fn=lambda frame: None)
    before = world.poses
    runner._observe({"image_base64": "x"})
    assert world.poses == before and runner.inventory.frames == 0


def test_the_pose_is_read_with_the_frame_not_after_the_move():
    """The hook runs inside the agent's frame capture, so the pose an
    observation carries is the capture pose -- not the one after the step's
    move, which is what `MissionMemory`'s sighting pose is."""
    grid = build_world("complex_house")
    robot = MockRobot(grid, render=False)
    world = mock_world_for(robot)
    runner = MissionRunner(robot, target_object="unicorn", max_steps=3, policy="frontier",
                           world=world)
    at_capture = world.get_pose()
    frame = runner._gated.get_camera_frame()          # what the agent calls
    assert frame.get("detections"), "the start pose must see something"
    assert runner.inventory.frames == 1
    grid.x += 2.0                                      # the step's move
    lm = runner.inventory.landmarks[0]
    assert lm._hit_pose == at_capture


def test_an_inventory_failure_never_fails_the_mission():
    def broken(frame):
        raise RuntimeError("detector exploded")
    grid = build_world("scaled_house")
    robot = MockRobot(grid, render=False)
    runner = MissionRunner(robot, target_object="unicorn", max_steps=5, policy="frontier",
                           world=mock_world_for(robot), detections_fn=broken)
    runner.start()
    while runner.tick():
        pass
    assert runner.status()["outcome"] == "out_of_budget"


def test_the_sink_gets_the_report_once_and_cannot_fail_the_mission():
    got = []
    runner, _ = _mission("scaled_house", "frontier", True, _start("scaled_house"))
    # A fresh runner, so the sink is in place before the mission ends.
    grid = build_world("scaled_house")
    robot = MockRobot(grid, render=False)
    runner = MissionRunner(robot, target_object="unicorn", max_steps=5, policy="frontier",
                           world=mock_world_for(robot))
    runner.inventory_sink = got.append
    runner.start()
    while runner.tick():
        pass
    runner.stop()
    assert len(got) == 1 and got[0]["outcome"] == "out_of_budget"
    assert {"reported", "candidates", "counts", "map_id"} <= set(got[0])
    tail = runner.status()["log_tail"]
    assert tail[-2].startswith("inventory:")
    # The end line stays last: the twin and the failsafe tests read the end
    # reason off log_tail[-1] (the first merge gate caught this).
    assert tail[-1].startswith("mission ended")

    def boom(report):
        raise RuntimeError("s3 down")
    robot = MockRobot(build_world("scaled_house"), render=False)
    runner = MissionRunner(robot, target_object="unicorn", max_steps=5, policy="frontier",
                           world=mock_world_for(robot))
    runner.inventory_sink = boom
    runner.start()
    while runner.tick():
        pass
    assert runner.status()["outcome"] == "out_of_budget"


def _detecting_runner(max_steps=5):
    """A mission whose every frame carries a detection, so `_observe` runs
    on each tick."""
    robot = MockRobot(build_world("scaled_house"), render=False)
    return MissionRunner(robot, target_object="unicorn", max_steps=max_steps,
                         policy="frontier", world=mock_world_for(robot),
                         detections_fn=lambda f: [{"label": "mug", "bearing_deg": 0.0}])


def test_the_inventory_is_changed_only_under_the_runner_lock():
    """3.55, found by review: `_observe` runs on the tick thread while
    status(), inventory_report() and _finish read under `_lock`. Writing
    outside it let a reader see a landmark with no points yet
    (ZeroDivisionError in summary()). Red without the `with self._lock`."""
    runner = _detecting_runner()
    calls, real = [], runner.inventory.observe

    def checked(*a, **kw):
        calls.append(runner._lock._is_owned())
        return real(*a, **kw)
    runner.inventory.observe = checked
    runner.start()
    while runner.tick():
        pass
    assert calls and all(calls)


def test_a_frame_after_the_mission_ended_is_dropped():
    """3.55: the report is saved when the mission ends; a frame from a tick
    still in flight must not change it afterwards."""
    runner = _detecting_runner()
    saved = []
    runner.inventory_sink = saved.append
    runner.start()
    while runner.tick():
        pass
    frames = runner.inventory.frames
    runner._observe({"room": "hall"})
    assert runner.inventory.frames == frames
    assert runner.inventory_report()["counts"] == saved[0]["counts"]


def test_a_failing_summary_still_stops_the_robot():
    """3.55, found by review: summary() ran on the way to `_safe_stop()`,
    so an exception there skipped the stop, the policy's close and the end
    line. Red without the try around it."""
    runner = _detecting_runner()
    stops = []
    real_stop = runner.robot.stop
    runner.robot.stop = lambda: (stops.append(1), real_stop())[1]

    def broken():
        raise ZeroDivisionError("a landmark with no points")
    runner.inventory.summary = broken
    runner.start()
    while runner.tick():
        pass
    assert stops
    assert runner.status()["log_tail"][-1].startswith("mission ended")


def test_status_carries_counts_not_the_list():
    runner, _ = _mission("complex_house", "frontier", True, _start("complex_house"))
    counts = runner.status()["inventory"]
    assert set(counts) == {"frames", "observations", "unplaced", "no_pose",
                           "landmarks", "reported", "carried"}     # carried: 3.50.D5


# ---------- the store ----------

class _FakeS3:
    def __init__(self, fail=False):
        self.puts, self.fail = [], fail

    def put_object(self, **kw):
        if self.fail:
            raise RuntimeError("AccessDenied")
        self.puts.append(kw)


def test_the_store_writes_locally_and_to_the_private_bucket(tmp_path):
    s3 = _FakeS3()
    store = InventoryStore(str(tmp_path), bucket="b", prefix="inventory", robot="Jetson 1",
                           client=s3)
    out = store.save("20261008T010203Z-red backpack", {"reported": []})
    assert out["errors"] == []
    assert json.loads((tmp_path / "20261008t010203z-red-backpack.json").read_text()) == {"reported": []}
    (put,) = s3.puts
    assert put["Bucket"] == "b"
    assert put["Key"] == "inventory/jetson-1/20261008t010203z-red-backpack.json"
    assert put["ServerSideEncryption"] == "AES256"
    assert out["s3"] == "s3://b/" + put["Key"]


def test_no_bucket_means_local_only(tmp_path):
    out = InventoryStore(str(tmp_path), client=_FakeS3()).save("m", {})
    assert out["s3"] is None and out["local"]


def test_an_upload_failure_is_reported_not_raised(tmp_path):
    out = InventoryStore(str(tmp_path), bucket="b", client=_FakeS3(fail=True)).save("m", {})
    assert out["local"] and out["s3"] is None and "AccessDenied" in out["errors"][0]


def test_a_save_cut_off_midway_leaves_the_last_good_file(tmp_path, monkeypatch):
    """3.55, found by review: the save runs on a daemon thread, so a brain
    exiting mid-write left a truncated JSON file. Written to a temporary
    name and renamed, a cut-off write never touches the real one. Red with
    a direct write_text()."""
    from control import inventory_store
    store = InventoryStore(str(tmp_path), client=_FakeS3())
    store.save("m", {"reported": [1]})

    def cut_off(fd):
        raise OSError("power lost before the write reached the disk")
    monkeypatch.setattr(inventory_store, "_fsync", cut_off)
    out = store.save("m", {"reported": [2]})
    assert out["local"] is None and out["errors"]
    assert json.loads((tmp_path / "m.json").read_text()) == {"reported": [1]}
    # ...and no partial temporary file left behind.
    assert [f.name for f in tmp_path.iterdir()] == ["m.json"]


def test_a_save_in_progress_is_never_swept_even_if_it_looks_old(tmp_path, monkeypatch):
    """3.55, found by review: a clock jumping forward at boot could make a
    live save's `.tmp` look an hour old to another thread's sweep. This
    process's in-flight saves are skipped by name, whatever their age."""
    import os
    import time
    from control import inventory_store
    live = tmp_path / ".live-mission.json.tmp"
    live.write_text("{")
    old = time.time() - 2 * 3600
    os.utime(live, (old, old))
    monkeypatch.setattr(inventory_store, "_IN_FLIGHT", {str(live)})
    InventoryStore(str(tmp_path), client=_FakeS3()).save("m", {})
    assert live.exists()


def test_a_crash_leftover_is_swept_but_a_save_in_progress_is_not(tmp_path):
    """3.55, found by review: a save cut off by a crash or power loss runs
    no handler, so its `.tmp` stayed for good. A stale one is removed on
    the next save; a fresh one may be another thread's save in progress."""
    import os
    import time
    stale, fresh = tmp_path / ".old-mission.json.tmp", tmp_path / ".busy-mission.json.tmp"
    stale.write_text("{")
    fresh.write_text("{")
    hour_ago = time.time() - 2 * 3600
    os.utime(stale, (hour_ago, hour_ago))
    InventoryStore(str(tmp_path), client=_FakeS3()).save("m", {})
    assert not stale.exists() and fresh.exists()


def _bucket_from_run_sh(tmp_path, env_bucket, aws="echo found-bucket"):
    """Run run.sh's own inventory-bucket block with a fake `aws`. Returns
    what the brain would inherit: the exported value, or None if unset."""
    import os
    import re
    import subprocess
    from pathlib import Path
    text = (Path(__file__).resolve().parents[1] / "service/tunnel/run.sh").read_text()
    block = re.search(r"^# --- inventory bucket.*?^# --- end inventory bucket ---$",
                      text, re.M | re.S).group(0)
    fake = tmp_path / "aws"
    fake.write_text(f"#!/bin/sh\n{aws}\n")
    fake.chmod(0o755)
    env = {"PATH": f"{tmp_path}:{os.environ['PATH']}"}
    if env_bucket is not None:
        env["INVENTORY_BUCKET"] = env_bucket
    # The sentinel proves the block ran to the end: a block that crashed
    # must not read as "left unset".
    out = subprocess.run(["bash", "-c", block + "\necho BLOCK-RAN\nprintenv INVENTORY_BUCKET"],
                         env=env, capture_output=True, text=True)
    lines = out.stdout.split("\n")
    # ...and ran clean: a malformed test makes bash print an error and take
    # the other branch, which would otherwise pass as "left unset".
    assert lines[0] == "BLOCK-RAN" and not out.stderr, (out.stdout, out.stderr)
    return lines[1] if out.returncode == 0 else None


def test_run_sh_set_but_empty_bucket_means_local_only(tmp_path):
    """3.55, found by review: `${VAR:-lookup}` treats an empty value as
    unset, so `INVENTORY_BUCKET=` still uploaded. Red with `:-`."""
    assert _bucket_from_run_sh(tmp_path, "") == ""
    assert _bucket_from_run_sh(tmp_path, None) == "found-bucket"
    assert _bucket_from_run_sh(tmp_path, "mine") == "mine"


def test_run_sh_a_failed_lookup_is_not_the_opt_out(tmp_path):
    """3.55, found by the review of the fixes: a failed or empty lookup
    exported an empty INVENTORY_BUCKET, which the brain now reads as the
    local-only opt-out -- silently overriding a bucket in the yaml. It must
    leave the variable unset instead."""
    assert _bucket_from_run_sh(tmp_path, None, aws="exit 255") is None
    assert _bucket_from_run_sh(tmp_path, None, aws="true") is None
    assert _bucket_from_run_sh(tmp_path, None, aws="echo None") is None


def test_the_store_reads_its_config(tmp_path):
    store = inventory_store_from_config({"inventory_dir": str(tmp_path),
                                         "inventory_bucket": "b", "inventory_prefix": "inv/"})
    assert (store.bucket, store.prefix, str(store.local_dir)) == ("b", "inv", str(tmp_path))


def test_the_bucket_comes_from_the_environment(monkeypatch):
    from control.brain_config import load_brain_config
    monkeypatch.setenv("INVENTORY_BUCKET", "from-env")
    assert load_brain_config()["inventory_bucket"] == "from-env"


def test_an_empty_bucket_variable_overrides_the_yaml(monkeypatch, tmp_path):
    """3.55, found by review: `INVENTORY_BUCKET=` (the local-only opt-out)
    was ignored as if unset, so a bucket in config/robot.yaml still won.
    Red with `if os.environ.get(...)`."""
    import yaml
    from control.brain_config import load_brain_config
    cfg = tmp_path / "robot.yaml"
    cfg.write_text(yaml.safe_dump({"brain": {"inventory_bucket": "yaml-bucket"}}))
    monkeypatch.setenv("INVENTORY_BUCKET", "")
    assert load_brain_config(str(cfg))["inventory_bucket"] == ""
    monkeypatch.delenv("INVENTORY_BUCKET")
    assert load_brain_config(str(cfg))["inventory_bucket"] == "yaml-bucket"


# ---------- the route ----------

def test_the_brain_serves_the_inventory(monkeypatch, tmp_path):
    from tests.conftest import RecordingRobot, fresh_mock_robot
    monkeypatch.setenv("INVENTORY_BUCKET", "")
    app = create_app(robot_factory=lambda: RecordingRobot(fresh_mock_robot()))
    with TestClient(app) as client:
        assert client.get("/mission/inventory").json() == {"inventory": None}
        client.post("/mission/start", json={"target_object": "unicorn", "max_steps": 3})
        body = client.get("/mission/inventory").json()["inventory"]
        assert {"reported", "candidates", "counts", "mission", "outcome"} <= set(body)
        client.post("/mission/stop")


def test_two_missions_in_one_second_get_their_own_file(monkeypatch):
    """3.55, found by review: a mission id to the second plus the target
    gave a quick restart the same file name and S3 key, so the second save
    overwrote the first. Red with the old `%H%M%SZ` id whenever the two
    starts fall in one second (nearly always; not guaranteed, since the
    old id read `time.gmtime()`, which this test does not freeze)."""
    import time
    from datetime import datetime as real_datetime
    from control import brain_server
    from tests.conftest import RecordingRobot, fresh_mock_robot
    ids = []
    # Both starts inside one second, whatever the machine's speed: the id's
    # clock is frozen at one second, microseconds still ticking.
    ticks = iter(range(1, 1000))

    class FrozenClock(real_datetime):
        @classmethod
        def now(cls, tz=None):
            return real_datetime(2026, 10, 9, 1, 2, 3, next(ticks), tzinfo=tz)
    monkeypatch.setattr(brain_server, "datetime", FrozenClock)

    class Store:
        def save(self, mission_id, report):
            ids.append(mission_id)

        def save_async(self, mission_id, report, on_local=None):    # 3.50.D5's sink
            self.save(mission_id, report)

        def latest_for(self, frame_id):       # 3.50.D5: nothing saved to carry
            return None
    monkeypatch.setattr(brain_server, "inventory_store_from_config", lambda config: Store())
    app = create_app(robot_factory=lambda: RecordingRobot(fresh_mock_robot()))
    with TestClient(app) as client:
        for _ in range(2):
            client.post("/mission/start", json={"target_object": "unicorn", "max_steps": 50})
            client.post("/mission/stop")
        deadline = time.monotonic() + 5
        while len(ids) < 2 and time.monotonic() < deadline:
            time.sleep(0.02)
    assert len(ids) == 2 and ids[0] != ids[1]
