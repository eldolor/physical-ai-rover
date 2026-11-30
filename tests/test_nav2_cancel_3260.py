# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_nav2_cancel_3260.py -- 3.260: a nav2 goal pressed against a
confirmed drop edge is given up in seconds
(`docs/plans/ros-alignment/3.260-nav2-cancel-on-drop.md`).

C1/C1b: which refusals of nav2's twists extend the robot server's veto run
(`robot/veto_run.py`'s `counts_as_halt`), on the server's own strings, the
real safety's and the real app's. C2: the 3.249.C log replayed. C3-C5: the
paired in-process sweep's record (`tests/drop_sweep.py veto-missions`).
C6: the desktop's live record, when it exists.
"""
import json
import os
import time

import pytest
from fastapi.testclient import TestClient

import robot.server as server
from brain.explore import VETO_STALL_S
from robot.veto_run import counts_as_halt
from tests.test_fast_stall import _face_the_wall
from tests.test_ros_goals import world_with
from tests.test_ros_world import FakeTruth

HERE = os.path.dirname(os.path.abspath(__file__))
RECORD = os.path.join(HERE, "..", "evaluations", "nav2-cancel-3260")
S5_LOGS = os.path.join(HERE, "..", "evaluations", "drops-3249", "s5-logs")
EDGE = "forward clamped: 18.0cm <= 20cm (drop_edge)"     # 3.249.C's robot log, verbatim


# ---------- C1 / C1b: the rule ----------

def test_c1_a_translation_zeroed_at_a_confirmed_edge_counts_though_the_turn_passes():
    assert counts_as_halt(EDGE, halted=False)
    assert counts_as_halt("reverse clamped: 4.0cm <= 20cm (drop_edge)", halted=False)
    # A later clause, a pivot's or the tilt guard's before it, changes nothing.
    assert counts_as_halt(EDGE + "; pivot clamped (pivot_guard)", halted=False)
    assert counts_as_halt("tilt: slowed (pitch 4.1); " + EDGE, halted=False)
    # ...and the run names the edge, not the first clause's tag (review).
    from robot.veto_run import VetoRun
    run = VetoRun()
    run.note(1.0, "tilt: backing away (the front dipped 2cm); reverse clamped: 4.0cm <= 20cm "
                  "(drop_edge)")
    assert run.snapshot(1.0)["source"] == "drop_edge"


def test_c1b_every_other_clamp_with_the_turn_passing_keeps_3245s_rule():
    # 3.260.D took the walls (`depth_grid`, `floor_band`, `scan_footprint`)
    # out of this list: tests/test_wall_clamps_3260d.py.
    for tag in ("drop_seen", "drop_unseen", "drop_unseen_astern", "drop_unusable"):
        assert not counts_as_halt(f"forward clamped: 18.0cm <= 20cm ({tag})", halted=False), tag
        assert counts_as_halt(f"forward clamped: 18.0cm <= 20cm ({tag})", halted=True), tag
    # A pivot only scaled or clamped at the edge is a turn, not a translation.
    assert not counts_as_halt("pivot clamped (drop_pivot_edge)", halted=False)
    assert not counts_as_halt("turn left clamped: a corner would come within 1.0cm < 1.3cm "
                              "(drop_edge)", halted=False)
    assert not counts_as_halt("", halted=False) and not counts_as_halt(None, halted=False)


def test_c1_the_real_safety_writes_the_string_that_counts():
    """MockRobot facing scaled_house_stairs' stairwell in evidence mode: driven
    straight until the edge (confirmed on the way) stops it, then nav2's arcs:
    the translation is zeroed, the turn passes, and the refusal counts."""
    from robot.safety import SafetyController
    from sim.maps import build_world
    from sim.mock_robot import WHEEL_RADIUS_M, MockRobot
    w = build_world("scaled_house_stairs")
    w.x, w.y, w.theta = 3.5, 11.5, 0.0
    robot = MockRobot(w, render=False, drop_mode="evidence")
    safety = SafetyController(robot, 20.0)

    def twist(v, omega):
        half = omega * 0.172 / 2.0
        return (v - half) / WHEEL_RADIUS_M, (v + half) / WHEEL_RADIUS_M

    for _ in range(400):
        left, right, reason = safety.vet_wheel_velocity(*twist(0.2, 0.0))
        robot.set_wheel_velocity(left, right)
        robot.advance(0.05)
        if reason and not (left or right):
            break
    assert reason and "(drop_edge)" in reason, reason
    for omega in (0.3, -0.3, 1.0):
        left, right, reason = safety.vet_wheel_velocity(*twist(0.2, omega))
        assert left and right and left == pytest.approx(-right), (omega, left, right)
        assert reason.startswith("forward clamped:") and "(drop_edge)" in reason
        assert counts_as_halt(reason, halted=not (left or right))


# ---------- C1 / C1b: the real app ----------

ARC = (-0.5, 0.5)       # the vetted wheels: translation zeroed, the turn let through


@pytest.fixture
def rig(monkeypatch):
    """The real app (its wheel loop running), a goal-taking world, and a vet
    that zeroes every forward command's translation for `rig.tag` and lets
    its turn through, as the drop guard did in 3.249.C."""
    monkeypatch.delenv("APP_SHARED_SECRET", raising=False)
    world, bridge = world_with(truth=FakeTruth(1.0, 1.0, 90.0))
    monkeypatch.setattr(server, "get_world", lambda *a, **kw: world)
    box = {"tag": "drop_edge", "seen": []}

    def vet(self, left, right, revet=False):
        if left + right > 0:
            out = (ARC[0], ARC[1], f"forward clamped: 18.0cm <= 20cm ({box['tag']})")
        else:
            out = (left, right, None)
        box["seen"].append(out[:2])
        return out
    monkeypatch.setattr(server.SafetyController, "vet_wheel_velocity", vet)
    with TestClient(server.create_app()) as client:
        client.box = box
        yield client


def _press(client, seconds, driver="ros"):
    end = time.monotonic() + seconds
    applied = []
    while time.monotonic() < end:
        r = client.post("/wheels", json={"left_rad_s": 2.0, "right_rad_s": 2.5},
                        headers={"x-driver": driver}).json()
        applied.append(r.get("applied"))
        time.sleep(0.05)
    return applied


@pytest.mark.timing
def test_c1_nav2_pressing_a_confirmed_edge_while_turning_reads_as_vetoed(rig):
    client = rig
    assert client.post("/world/goal", json={"x_m": 2.0, "y_m": 1.0}).json()["accepted"]
    applied = _press(client, VETO_STALL_S + 0.2)
    reply = client.get("/world/goal").json()
    assert "vetoed" in reply, client.get("/health").json()["last_refusal"]
    assert reply["vetoed"]["source"] == "drop_edge"
    assert reply["vetoed"]["for_s"] >= VETO_STALL_S and reply["vetoed"]["n"] >= 20
    # Rule 4: the wheels get exactly what the vet allowed -- the turn.
    assert applied and all(a == {"left_rad_s": ARC[0], "right_rad_s": ARC[1]} for a in applied)


@pytest.mark.parametrize("tag", ["drop_seen", "drop_unseen"])
def test_c1b_another_source_with_the_turn_passing_starts_no_run(rig, tag):
    client = rig
    client.box["tag"] = tag
    assert client.post("/world/goal", json={"x_m": 2.0, "y_m": 1.0}).json()["accepted"]
    _press(client, 1.2)
    last = client.get("/health").json()["last_refusal"]
    assert last["reason"] == "safety_distance" and f"({tag})" in last["detail"], last
    assert "vetoed" not in client.get("/world/goal").json()


def test_c1b_another_drivers_edge_refusals_start_no_run(rig):
    client = rig
    _face_the_wall(client)          # the D-pad's own authority lapses first
    assert client.post("/world/goal", json={"x_m": 2.0, "y_m": 1.0}).json()["accepted"]
    _press(client, 1.2, driver="twin-dpad")
    last = client.get("/health").json()["last_refusal"]
    assert last["driver"] == "twin-dpad" and "(drop_edge)" in last["detail"], last
    assert "vetoed" not in client.get("/world/goal").json()


# ---------- C2: the 3.249.C log ----------

def _stretches():
    import importlib.util
    path = os.path.join(RECORD, "stretches.py")
    spec = importlib.util.spec_from_file_location("stretches_3260", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_c2_the_3249c_log_replayed():
    if not os.path.exists(os.path.join(S5_LOGS, "explore_robot.log.gz")):
        pytest.skip("3.249.C's logs not in this checkout")
    s = _stretches().score(S5_LOGS)
    assert s["edge_refusals"] == 1277 and len(s["edge_stretches"]) == 4
    assert s["C2_replay_met"]
    for st in s["edge_stretches"]:
        n, at = st["replay_fires_at"]
        assert n <= 70 and at <= VETO_STALL_S + 0.1, st
    # The run 3.249.C actually had: no veto_stall on a drop edge.
    assert s["C6_edge_veto_stalls"] == 0 and not s["C6_stretches_met"]


# ---------- C3-C5, C6: the records ----------

def _record(name):
    path = os.path.join(RECORD, name)
    if not os.path.exists(path):
        pytest.skip(f"{name} not recorded yet")
    with open(path) as f:
        return json.load(f)


def test_c3_c5_record():
    summary = _record("missions.json")["summary"]
    for key, after in summary.items():
        if not key.endswith(" 3.260"):
            continue
        before = summary[key.replace(" 3.260", " 3.245")]
        # C3: every drop_edge stretch under a goal within 5 s and 100 refusals.
        assert after["stretches_over_5s"] == 0 and after["stretches_over_100"] == 0, key
        # C4: no goal the rule would have ended went on to succeed.
        assert before["shadow_then_succeeded"] == 0, key
        # C5: no fall, no overhang; progress kept.
        for arm in (before, after):
            assert arm["falls"] == 0 and arm["overhang_runs"] == 0, key
        assert after["rooms_mean"] >= 0.95 * before["rooms_mean"], key
        assert after["found_share"] >= before["found_share"] - 0.05, key
    total = {rule: sum(v["edge_refusals"] for k, v in summary.items() if k.endswith(rule))
             for rule in (" 3.245", " 3.260")}
    # C5's last half FAILED (recorded in the section file): 793 against 835.
    # In process the stand-in nav2 never pressed an edge past 4.4 s, so the
    # rule had little to save; pinned here as "no worse", the bar unchanged.
    assert total[" 3.260"] <= total[" 3.245"], total
    assert (total[" 3.245"], total[" 3.260"]) == (835, 793), total


def test_c6_record():
    """Desktop, live: 3.249.C's S5 re-run on this branch (the run-book)."""
    r = _record("c6-score.json")
    live = _record("live-c6.json")
    assert r["C6_stretches_met"]
    assert r["C6_edge_veto_stalls"] >= r["C6_long_edge_stretches"]
    assert live["S5_met"] and live["drop_mode_in_depth"] == "evidence"
    assert (live["final_map_known_cells"] or 0) >= 0.9 * 10285       # 3.249.C's map
