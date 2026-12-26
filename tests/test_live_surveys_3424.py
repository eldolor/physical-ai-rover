# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.424's harness, with no stack: the refusals, the start-up checks, the step
recorder and the scorer (`evaluations/live-surveys-5cm-3424/`)."""
import datetime
import logging
import math
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from brain import explore
from sim.maps import build_world
from sim.mock_robot import MockRobot
from tests.footprint_sweep import CELL_CM, HALF_LENGTH

DIR = Path(__file__).resolve().parents[1] / "evaluations" / "live-surveys-5cm-3424"


def _load():
    """The harness' modules, leaving sys.path and their plain names as found."""
    names, path = ("truth", "score", "survey", "step_server"), list(sys.path)
    before = {n: sys.modules.pop(n, None) for n in names}
    sys.path.insert(0, str(DIR))
    try:
        return [__import__(n) for n in names]
    finally:
        sys.path[:] = path
        for n in names:
            sys.modules.pop(n, None)
            if before[n] is not None:
                sys.modules[n] = before[n]


truth, score, survey, step_server = _load()
HOUSE = survey.HOUSE


# ---------- the refusals ----------

@pytest.mark.parametrize("at, line, ok", [
    ("2026-12-25 00:19", "2026-12-24 49a97a07a PASS  11724 passed", True),
    ("2026-12-25 00:20", "2026-12-24 49a97a07a PASS  11724 passed", False),
    ("2026-12-25 00:59", None, False),
    ("2026-12-25 01:01", "2026-12-24 49a97a07a PASS  11724 passed", False),   # not written yet
    ("2026-12-25 03:00", "2026-12-25 - RUNNING  started 01:00", False),
    ("2026-12-25 04:30", "2026-12-25 91e6f8510 PASS  11724 passed", True),
    ("2026-12-25 04:30", "2026-12-25 91e6f8510 FAIL  1 failed", True),
    ("2026-12-25 03:10", "2026-12-25 - SKIPPED  the lock stayed busy", True),
    ("2026-12-25 05:30", "2026-12-25 - RUNNING  started 01:00", False),        # a long night
    ("2026-12-25 05:30", "2026-12-24 49a97a07a PASS  11724 passed", True),     # no nightly came
    ("2026-12-25 22:00", "2026-12-25 91e6f8510 PASS  11724 passed", True),
])
def test_no_survey_starts_where_the_nightly_could_be_hit(at, line, ok):
    now = datetime.datetime.strptime(at, "%Y-%m-%d %H:%M")
    assert (survey.nightly_blocks(now, line) is None) is ok


def _pair(run, build="b", stack_s=1900):
    return [{"run": run, "status": "begun", "build": build},
            {"run": run, "status": "counted", "build": build, "stack_s": stack_s}]


def test_the_book_allows_five_counted_surveys_of_one_build():
    rows = [r for k in range(4) for r in _pair(str(k))]
    assert survey.book_blocks(rows, "b") is None
    assert "build" in survey.book_blocks(rows, "other") or "code" in survey.book_blocks(rows, "other")
    assert "counted" in survey.book_blocks(rows + _pair("4"), "b")
    # One that died after it had begun still counts.
    assert "counted" in survey.book_blocks(rows + _pair("4")[:1], "b")


def test_the_cap_counts_invalid_and_dead_surveys():
    assert survey.stack_time(_pair("0") + _pair("1")[:1]) == 1900 + survey.LOST_S
    assert survey.stack_time([{"run": "0", "status": "started"}]) == survey.LOST_S
    left = survey.CAP_S - survey.SURVEY_S
    bad = {"run": "x", "status": "invalid", "stack_s": left}
    assert survey.book_blocks([bad], "b") is None
    assert "cap" in survey.book_blocks([{**bad, "stack_s": left + 1}], "b")


GOOD = ({"min_distance_cm": 5, "mode": "sim", "sim_map": HOUSE}, {"room_label_source": "frame"},
        {"slam": {"reload": {"result": "matched", "map_id": survey.MAP_ID, "version": 7}}}, 12.18)


def test_the_running_servers_pass_only_as_the_section_says():
    robot, brain, bridge, v = GOOD
    assert survey.server_fault(*GOOD) is None
    fell_back = {"slam": {"reload": {"result": "fell_back", "map_id": survey.MAP_ID, "version": 7}}}
    for bad in (({**robot, "min_distance_cm": 20.0}, brain, bridge, v),
                ({**robot, "sim_map": "scaled_house"}, brain, bridge, v),
                ({**robot, "mode": "hardware"}, brain, bridge, v),
                ({}, brain, bridge, v),
                (robot, {"room_label_source": "cloud"}, bridge, v),
                (robot, brain, fell_back, v), (robot, brain, {}, v),
                (robot, brain, bridge, 11.0), (robot, brain, bridge, None)):
        assert survey.server_fault(*bad)


def _brain_says(caplog, stop_cm):
    """What `ExploreAgent.small_room_m` logs, as the brain's own log line."""
    agent = SimpleNamespace(body=SimpleNamespace(footprint=SimpleNamespace(length_m=0.253, width_m=0.231)),
                            safety=SimpleNamespace(min_distance_cm=stop_cm), _small_off_logged=False)
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger=explore.logger.name):
        explore.ExploreAgent.small_room_m.fget(agent)
    return [f"1.0 WARNING explore mission=m {r.getMessage()}" for r in caplog.records]


@pytest.mark.parametrize("stop_cm, ok", [(5.0, True), (6.0, False), (20.0, False)])
def test_the_brains_own_line_proves_its_stop_distance(caplog, tmp_path, stop_cm, ok):
    log = tmp_path / "b.log"
    log.write_text("\n".join(_brain_says(caplog, stop_cm)))
    assert (survey.small_room_fault(*truth.small_rooms(log)) is None) is ok


def test_a_small_room_goal_sent_fails_the_check(tmp_path):
    log = tmp_path / "b.log"
    log.write_text('1.0 INFO explore mission=m explore {"event": "goal_sent", "kind": "small_room"}\n')
    assert survey.small_room_fault(*truth.small_rooms(log)) == "a small-room goal was sent"


def test_a_refusal_takes_no_lock_and_writes_no_row(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(survey, "OUT", tmp_path / "rows.jsonl")
    monkeypatch.setattr(survey, "nightly_blocks", lambda *a: "the nightly")
    monkeypatch.setattr(survey, "set_environment", lambda: pytest.fail("went past the refusal"))
    assert survey.main([]) == 4
    assert "REFUSED: the nightly" in capsys.readouterr().out and not survey.OUT.exists()


# ---------- one survey, on a stand-in stack ----------

SAYS_OFF = ("1.0 WARNING explore mission=m small rooms: off for this body (clearance 0.25 m is not below "
            "the goal clearance 0.1765 m)\n")


def _fake_stack(monkeypatch, tmp_path, brain_log, mission, stack_error=None):
    """`one_survey` with `rehearsal` and httpx stood in for. Returns the posts."""
    posts, run_dir = [], tmp_path / "run"
    run_dir.mkdir()

    class Client:
        def __init__(self, base_url="", **k):
            pass

        def get(self, path, **k):
            if path.endswith("/health"):
                return SimpleNamespace(json=lambda: {**GOOD[0], **GOOD[1], **GOOD[2]})
            return SimpleNamespace(json=lambda: {"objects": [], "x_m": 1.0, "y_m": 1.0})

        def post(self, path, **k):
            posts.append(path)
            if path == "/mission/start":
                (run_dir / "explore_brain.log").write_text(brain_log)
            return SimpleNamespace(status_code=200)

    def stack(house):
        if stack_error:
            raise RuntimeError(stack_error)
        (run_dir / "explore_brain.log").write_text("")
        return Client()

    de = SimpleNamespace(RUN_DIR=str(run_dir), BRAIN=1, BRIDGE=2, stack=stack, _kill_ports=lambda: None)
    monkeypatch.setitem(sys.modules, "rehearsal", SimpleNamespace(
        de=de, free_port=lambda: 0, Standins=None, _run=survey.subprocess.run, _with_maps=None,
        volts=lambda r: 12.1, mission=mission, build_world=build_world, VOLUME=None))
    monkeypatch.setitem(sys.modules, "truth", truth)
    import httpx
    monkeypatch.setattr(httpx, "Client", Client)
    monkeypatch.setattr(httpx, "get", Client().get)
    monkeypatch.setattr(survey, "RAW", tmp_path)
    monkeypatch.setattr(survey, "OUT", tmp_path / "rows.jsonl")
    monkeypatch.setattr(survey, "git", lambda *a: "abc")
    monkeypatch.setattr(sys, "path", list(sys.path))
    for k in ("LOCAL_VLM_URL", "VISION_URL"):
        monkeypatch.setenv(k, "")
    return posts


def _until(what, limit_s=10.0):
    end = time.monotonic() + limit_s
    while not what() and time.monotonic() < end:
        time.sleep(0.02)


def _mission(robot, brain, house, m):
    brain.post("/mission/start", json={})
    _until(lambda: any(r["status"] == "begun" for r in survey.read_rows()))
    return {"outcome": "out_of_budget", "docked": True, "contacts": 0, "run_dir": "x"}


def _statuses():
    return [r["status"] for r in survey.read_rows()]


def test_a_survey_that_passes_the_checks_begins_then_counts(monkeypatch, tmp_path):
    _fake_stack(monkeypatch, tmp_path, SAYS_OFF, _mission)
    row = survey.one_survey("b", "r", 0.5)
    assert _statuses() == ["started", "begun", "counted"] and row["mission"]["polled_contacts"] == 0
    assert survey.read_rows()[2]["run"] == "r"


def test_a_small_room_goal_stops_the_mission_and_it_is_invalid(monkeypatch, tmp_path):
    sent = '1.0 INFO explore mission=m explore {"event": "goal_sent", "kind": "small_room"}\n'

    def mission(robot, brain, house, m):
        brain.post("/mission/start", json={})
        _until(lambda: "/mission/stop" in posts)
        return {"outcome": "stopped"}

    posts = _fake_stack(monkeypatch, tmp_path, sent, mission)
    row = survey.one_survey("b", "r", 0.5)
    assert "/mission/stop" in posts and _statuses() == ["started", "invalid"]
    assert row["invalid"] == "a small-room goal was sent"


def test_a_stack_that_does_not_come_up_and_a_refused_start_are_invalid(monkeypatch, tmp_path):
    _fake_stack(monkeypatch, tmp_path, "", _mission, stack_error="no")
    assert "did not come up" in survey.one_survey("b", "r", 0.5)["invalid"]
    (tmp_path / "run").rename(tmp_path / "old")
    _fake_stack(monkeypatch, tmp_path, "", lambda *a: {"start": 409, "detail": "battery_low"})
    assert "409" in survey.one_survey("b", "r2", 0.5)["invalid"]
    assert _statuses() == ["started", "invalid"] * 2


def test_a_survey_that_dies_after_it_began_still_counts(monkeypatch, tmp_path):
    def mission(*a):
        _mission(*a)
        raise OSError("the brain hung up")

    _fake_stack(monkeypatch, tmp_path, SAYS_OFF, mission)
    with pytest.raises(OSError):
        survey.one_survey("b", "r", 0.5)
    assert _statuses() == ["started", "begun", "counted"]
    assert "hung up" in survey.read_rows()[2]["error"]
    assert not any(v[0] for v in score.judge(survey.read_rows(), 13).values())


# ---------- the recorder ----------

def test_every_sub_step_is_recorded_and_a_copy_is_not(tmp_path):
    rec = step_server.Recorder(str(tmp_path / "s.bin"))
    robot = MockRobot(world=build_world(HOUSE))
    undo = step_server.install(rec, only=robot)
    try:
        other = build_world(HOUSE)
        x0 = (robot.world.x, robot.world.y)
        robot.set_wheel_velocity(4.0, 4.0)
        for _ in range(10):
            robot.advance(0.05)
            other.rotate(0.1)                    # a look-ahead on a copy
        robot.set_wheel_velocity(-3.0, 3.0)
        robot.advance(1.0)                       # one long step: many sub-steps
        robot.set_wheel_velocity(0.0, 0.0)
        robot.pass_time(0.05)
    finally:
        undo()
    rec.flush()
    rows = truth.read_steps(tmp_path / "s.bin")
    assert rows[-1][4] == truth.IDLE and sum(r[4] == truth.END for r in rows) == 11
    assert rows[-1][1:4] == (robot.world.x, robot.world.y, robot.world.theta)
    assert math.dist(rows[-1][1:3], x0) > 0.1
    assert sum(r[4] == truth.TRAVEL for r in rows) > 10 + 5
    assert all(abs(b[3] - a[3] + math.pi) % (2 * math.pi) - math.pi < 0.2 for a, b in zip(rows, rows[1:]))
    n = len(rows)
    robot.advance(0.05)                          # undone: nothing more is written
    rec.flush()
    assert len(truth.read_steps(tmp_path / "s.bin")) == n


def test_a_robot_on_another_thread_is_not_recorded(tmp_path):
    rec = step_server.Recorder(str(tmp_path / "s.bin"))
    robot, stray = MockRobot(world=build_world(HOUSE)), MockRobot(world=build_world(HOUSE))
    go, done = threading.Event(), threading.Event()

    def drive_the_stray():                       # a robot an earlier test left running
        if go.wait(30):
            stray.set_wheel_velocity(4.0, 4.0)
            stray.advance(0.05)
            stray.pass_time(0.05)
            done.set()

    thread = threading.Thread(target=drive_the_stray)
    thread.start()
    undo = step_server.install(rec, only=robot)
    try:
        go.set()
        assert done.wait(30)
        robot.set_wheel_velocity(4.0, 4.0)
        robot.advance(0.05)
    finally:
        go.set()
        thread.join()
        undo()
    rec.flush()
    rows = truth.read_steps(tmp_path / "s.bin")
    assert [r[4] for r in rows if r[4] in (truth.END, truth.IDLE)] == [truth.END]
    assert rows[-1][1:4] == (robot.world.x, robot.world.y, robot.world.theta)


# ---------- the truth ----------

def _wall_ahead(world):
    """A free row that ends at a wall: (x of the wall's face, y of the row's middle)."""
    for y, row in enumerate(world.layout):
        for x in range(8, len(row)):
            box = [(i, j) for i in range(x - 7, x) for j in (y - 1, y, y + 1)]
            if row[x] == "#" and all(world.layout[j][i] == "." and (i, j) not in world.objects
                                     for i, j in box if 0 <= j < len(world.layout)):
                return x, y + 0.5
    raise AssertionError("no such row")


def _drive(face, y, gaps_cm, t=100.0):
    """Poses facing +x whose front stands `gap` from the face, 0.05 s apart."""
    return [(t + 0.05 * k, face - HALF_LENGTH - g / CELL_CM, y, 0.0, truth.END)
            for k, g in enumerate(gaps_cm)]


def test_a_contact_of_one_step_is_counted_and_a_near_miss_is_not():
    face, y = _wall_ahead(build_world(HOUSE))
    near = truth.analyse(_drive(face, y, [6, 3, 1.1, 3, 6]), [], build_world(HOUSE), 0, 1e9)
    assert (near["contacts"], near["contact_steps"], near["min_gap_cm"]) == (0, 0, 1.1)
    hit = truth.analyse(_drive(face, y, [5, 0.9, 3, 0.5, 0.2, 4]), [], build_world(HOUSE), 0, 1e9)
    assert (hit["contacts"], hit["contact_steps"], hit["min_gap_cm"]) == (2, 3, 0.2)
    assert [c["gap_cm"] for c in hit["contact_at"]] == [0.9, 0.2]
    assert hit["min_gap_at"]["during"] == "on the way between"
    assert hit["min_gap_at"]["nearest"] == ["wall", [face, int(y)]]
    assert hit["jumps"] == 0 and hit["rooms_entered_s"]


def test_the_gap_is_the_unpruned_one():
    world = build_world(HOUSE)
    cells = {(x, y) for y, row in enumerate(world.layout) for x, c in enumerate(row) if c == "#"} | set(world.objects)
    gaps, room = truth.Gaps(cells), sorted(world.rooms["laundry"]) + sorted(world.rooms["pantry"])
    for k, (cx, cy) in enumerate(room):
        x, y, th = cx + 0.5, cy + 0.5, 0.37 * k
        near = [c for c in cells if abs(c[0] + 0.5 - x) <= 1.6 and abs(c[1] + 0.5 - y) <= 1.6]
        want = min((truth.gap(truth.chassis(x, y, th), truth.square(*c)) for c in near), default=None)
        if want is not None:
            assert gaps.at(x, y, th) == pytest.approx(want * CELL_CM)


def test_the_gap_at_a_goal_and_in_a_pivot():
    world = build_world(HOUSE)
    face, y = _wall_ahead(world)
    steps = _drive(face, y, [90, 87, 84, 81, 78, 75])
    x, t = steps[-1][1], steps[-1][0]
    steps += [(t + 0.05 * k, x, y, 0.1 * k, truth.END) for k in range(1, 6)]
    steps += [(t + 5 + 0.05 * k, x, y, 0.5 + 0.01 * k, truth.END) for k in range(1, 4)]   # 1.7 deg: too small
    gx, gy = round(x * 0.3, 2), round(y * 0.3, 2)
    evs = [{"event": "goal_sent", "kind": "frontier", "goal": [gx, gy], "at": 100.0},
           {"event": "goal_ended", "kind": "frontier", "goal": [gx, gy], "state": "succeeded", "at": 100.4},
           {"event": "goal_sent", "kind": "view", "goal": [1.0, 1.0], "at": 100.6}]
    out = truth.analyse(steps, evs, world, 100.0, 200.0, [x * 0.3, y * 0.3 + 0.01])
    assert out["end_error_m"] == pytest.approx(0.01)
    first, second = out["goals"]
    assert first["ended"] == "succeeded" and second["ended"] is None
    assert first["wall_m"] == pytest.approx((face - gx / 0.3) * 0.3, abs=0.02)
    assert first["gap_at_goal_cm"] == first["gap_leg_cm"] == out["min_gap_cm"]
    assert second["gap_at_goal_cm"] is None
    low = out["min_gap_at"]
    assert low["during"].startswith("at a goal") and low["goal"] == ["frontier", [gx, gy]]
    assert low["nearest"][0] == "wall" or low["nearest"][0] in world.objects.values()
    assert [p["deg"] for p in out["pivots"]] == [pytest.approx(28.6, abs=0.1)]
    cells = {(i, j) for j, row in enumerate(world.layout) for i, c in enumerate(row) if c == "#"} | set(world.objects)
    gaps = truth.Gaps(cells)
    assert out["pivots"][0]["gap_cm"] == round(min(gaps.at(x, y, 0.1 * k) for k in range(6)), 2)


def test_a_curve_is_no_pivot_though_its_sub_steps_travel_little():
    face, y = _wall_ahead(build_world(HOUSE))
    x, steps = face - 4.0, []
    for k in range(20):                          # 4 mm and 3 deg a step, in 8 sub-steps
        for i in range(1, 9):
            at = k + i / 8
            steps.append((100 + 0.05 * k, x + at * 0.004 / 0.3, y, at * 0.05, truth.TRAVEL))
        steps.append((*steps[-1][:4], truth.END))
    out = truth.analyse(steps, [], build_world(HOUSE), 0, 1e9)
    x_touch = face - HALF_LENGTH - 0.5 / CELL_CM
    touch = [(100, x_touch, y, 0.0, k) for k in (truth.TURN, truth.TRAVEL, truth.END)]
    assert truth.analyse(touch, [], build_world(HOUSE), 0, 1e9)["contact_steps"] == 1      # one step, not 3
    assert out["pivots"] == [] and out["steps"] == 20 and out["poses"] == 180


def test_a_hole_in_the_records_is_seen():
    face, y = _wall_ahead(build_world(HOUSE))
    out = truth.analyse(_drive(face, y, [60, 20]), [], build_world(HOUSE), 0, 1e9)
    assert out["jumps"] == 1
    assert truth.analyse([], [], build_world(HOUSE), 0, 1e9) == {"steps": 0}


# ---------- the scorer ----------

ROOMS = [f"r{k}" for k in range(11)] + ["laundry", "pantry"]


def _rows(**bad):
    """Five good surveys, the third changed by `bad` (truth or mission fields)."""
    rows = []
    for k in range(5):
        t = {"steps": 9, "jumps": 0, "tail_s": 0.1, "end_error_m": 0.0, "contacts": 0, "fell": False, "rooms_entered_s": dict.fromkeys(ROOMS, 1.0)}
        m = {"outcome": "out_of_budget", "docked": True}
        if k == 2:
            t.update({a: b for a, b in bad.items() if a in t})
            m.update({a: b for a, b in bad.items() if a in m})
        rows += [{"run": str(k), "status": "begun"}, {"run": str(k), "status": "counted", "truth": t, "mission": m}]
    return rows


def _verdict(rows):
    return {k: v[0] for k, v in score.judge(rows, 13).items()}


def test_the_bars():
    met = {"L1": True, "L2": True, "L3": True}
    assert _verdict(_rows()) == met
    assert _verdict(_rows() + [{"run": "x", "status": "invalid", "truth": {"contacts": 3}}]) == met
    no_pantry = {r: 1.0 for r in ROOMS if r != "pantry"}
    assert _verdict(_rows(rooms_entered_s=no_pantry)) == {**met, "L1": False}
    for bad in ({"contacts": 1}, {"fell": True}, {"jumps": 1}, {"steps": 0}, {"tail_s": 9.0}, {"end_error_m": None},
                {"end_error_m": 0.5}):
        assert _verdict(_rows(**bad)) == {**met, "L2": False}
    for bad in ({"outcome": "failed"}, {"docked": False}):
        assert _verdict(_rows(**bad)) == {**met, "L3": False}


def test_a_survey_that_died_missed_every_bar_and_four_decide_nothing():
    assert not any(_verdict(_rows()[:-1]).values())
    late = _rows()
    late[-1]["error"] = "ReadTimeout: after 13 rooms"      # its numbers look whole; it still missed
    assert not any(_verdict(late).values())
    assert not any(_verdict(_rows()[:-2]).values())


def test_the_report_reads_a_real_row(capsys):
    face, y = _wall_ahead(build_world(HOUSE))
    t = truth.analyse(_drive(face, y, [6, 3, 2]), [
        {"event": "goal_sent", "kind": "view", "goal": [round(face * 0.3 - 0.2, 2), round(y * 0.3, 2)],
         "at": 100.0}], build_world(HOUSE), 100.0, 101.0)
    rows = [{"run": "a", "status": "begun"},
            {"run": "a", "status": "counted", "truth": t, "mission": {"outcome": "failed"}, "stack_s": 60}]
    score.report(rows)
    out = capsys.readouterr().out
    assert "goals within 0.25 m of a wall: 1" in out and "not decided, 1 of 5" in out
