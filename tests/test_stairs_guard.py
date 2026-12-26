# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.243: a stairs zone a person marked is a hard stop on every path
(`robot/stairs_guard.py`, asked by `robot/safety.py`), kept with the saved
map on the robot server's own disk, and never paused silently.
docs/plans/ros-alignment/3.243-stairs-nogo.md."""

import json
import math
import subprocess
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import robot.server as server
from control import nogo_store
from robot import safety as safety_mod
from robot import stairs_guard as sg
from sim.mock_world import MockWorld
from tests import stairs_sweep as S
from world import nogo
import tests.rover_geometry as rg

ROOT = Path(__file__).resolve().parent.parent
SUMMARY = ROOT / "evaluations" / "stairs-3243" / "summary.json"


# ---------------- the geometry and the guard ----------------

FP = rg.BODY.footprint


def test_the_outline_is_the_body_description_s_footprint():
    """Y8 (3.278): no copy -- the guard is handed its robot's footprint, and
    built without one it takes the simulated Rover's (robot/body.py)."""
    assert sg.StairsGuard(lambda: {"usable": False}).footprint == FP
    assert not hasattr(sg, "LENGTH_M") and not hasattr(sg, "WIDTH_M")
    # Facing east (compass 90) at the origin, the front edge is at x = L/2.
    xs = sorted(p[0] for p in sg.outline(0.0, 0.0, 90.0, FP))
    assert xs[0] == pytest.approx(-rg.FOOTPRINT_LENGTH_M / 2) and xs[-1] == pytest.approx(rg.FOOTPRINT_LENGTH_M / 2)


Z = {"id": "z1", "kind": "stairs", "x0": 1.0, "y0": -0.5, "x1": 2.0, "y1": 0.5}


def test_travel_to_the_line_ahead_astern_and_away():
    # Facing east, the front edge at 0.1265; the line at 1.0 - 0.15.
    t = sg.travel_to_line(0.0, 0.0, 90.0, +1, Z, 0.15, FP)
    assert t == pytest.approx(1.0 - 0.15 - rg.FOOTPRINT_LENGTH_M / 2, abs=0.002)
    assert sg.travel_to_line(0.0, 0.0, 90.0, -1, Z, 0.15, FP) is None        # astern: away
    assert sg.travel_to_line(0.0, 0.0, 270.0, -1, Z, 0.15, FP) == pytest.approx(t, abs=0.002)
    assert sg.travel_to_line(0.0, 0.0, 0.0, +1, Z, 0.15, FP) is None         # north: passes by


def test_inside_the_line_deeper_is_zero_and_out_is_free():
    x = 1.0 - 0.10 - rg.FOOTPRINT_LENGTH_M / 2                     # the bumper 10 cm from the zone
    assert sg.travel_to_line(x, 0.0, 90.0, +1, Z, 0.15, FP) == 0.0
    assert sg.travel_to_line(x, 0.0, 90.0, -1, Z, 0.15, FP) is None
    # Over the zone itself: deeper is refused, out is not.
    assert sg.travel_to_line(1.2, 0.0, 90.0, +1, Z, 0.15, FP) == 0.0
    assert sg.travel_to_line(1.2, 0.0, 90.0, -1, Z, 0.15, FP) is None


def test_a_turn_closing_on_the_line_is_refused_and_one_opening_is_not():
    # Beside the zone, its long side 5 cm from the line: a turn swings a corner in.
    x = 1.5
    y = -0.5 - 0.15 - rg.FOOTPRINT_WIDTH_M / 2 + 0.05             # 5 cm inside the line, facing east
    assert sg.turn_closes(x, y, 90.0, 10.0, Z, 0.15, FP) is not None
    # Far away nothing closes within the line.
    assert sg.turn_closes(0.0, -2.0, 90.0, 10.0, Z, 0.15, FP) is None


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


class Body:
    """Wheels and a pose that a test moves by hand."""

    def __init__(self, x=0.0, y=0.0, h=90.0, frame="map-a"):
        self.pose = {"usable": True, "frame_id": frame, "x_m": x, "y_m": y, "heading_deg": h}
        self.l = self.r = 0.0

    def get_pose(self):
        return dict(self.pose)

    def wheels(self):
        return {"usable": True, "left": {"position_rad": self.l, "velocity_rad_s": 0.0},
                "right": {"position_rad": self.r, "velocity_rad_s": 0.0},
                "wheel_radius_m": 0.04, "track_width_m": 0.172}

    def roll(self, metres):
        self.l += metres / 0.04
        self.r += metres / 0.04


def _guard(tmp_path, body, clock=None):
    return sg.StairsGuard(body.get_pose, body.wheels, directory=tmp_path, clock=clock or Clock())


def test_states_none_no_pose_armed_stale_lost_not_current(tmp_path):
    body, clock = Body(), Clock()
    g = _guard(tmp_path, body, clock)
    assert g.status()["state"] == "none"
    g.set_zones("map-a", [Z, {**Z, "id": "z2", "kind": "area"}])
    assert g.status()["state"] == "no_pose" and g.status()["zones"] == 1
    assert g.clearance(+1, 3.0) == (None, "stairs_no_pose")
    g.refresh()
    assert g.status()["state"] == "armed"
    clock.t = 1.5
    assert g.status()["state"] == "stale"
    body.pose = {"usable": False}
    g.refresh()
    assert g.status()["state"] == "lost" and g.status()["reach_m"] == sg.STALE_REACH_M
    body.pose = {"usable": True, "frame_id": "map-b", "x_m": 0, "y_m": 0, "heading_deg": 0}
    g.refresh()
    assert g.status()["state"] == "not_current" and g.status()["frame_id"] == "map-b"
    assert g.clearance(+1, 3.0) == (None, "stairs_not_current")


def test_dead_reckoning_carries_the_pose_between_reads(tmp_path):
    body, clock = Body(), Clock()
    g = _guard(tmp_path, body, clock)
    g.set_zones("map-a", [Z])
    g.refresh()
    c0 = g.clearance(+1, 3.0)[0]
    body.roll(0.30)                              # the pose not read again
    c1 = g.clearance(+1, 3.0)[0]
    assert c0 - c1 == pytest.approx(30.0, abs=0.3)


def test_a_stale_pose_refuses_toward_within_a_metre_and_lets_away(tmp_path):
    body, clock = Body(x=1.0 - 0.9 - rg.FOOTPRINT_LENGTH_M / 2), Clock()     # bumper 0.9 m from the zone
    g = _guard(tmp_path, body, clock)
    g.set_zones("map-a", [Z])
    g.refresh()
    assert g.clearance(+1, 3.0)[0] > 70.0                          # armed: 0.75 m to the line
    body.pose = {"usable": False}
    g.refresh()
    assert g.clearance(+1, 3.0) == (0.0, "stairs zone z1, pose lost")
    assert g.clearance(-1, 3.0)[0] is None
    body.roll(-0.5)                                                 # backed away 0.5 m
    # 1.4 m from the zone, the line at 1.0 + 0.1 x 0.5
    assert g.clearance(+1, 3.0)[0] == pytest.approx((1.4 - 1.05) * 100 + 3.0, abs=0.5)


def test_kept_with_the_map_across_a_new_guard_and_per_map(tmp_path):
    body = Body()
    g = _guard(tmp_path, body)
    g.set_zones("map-a", [Z])
    g.set_zones("map-b", [{**Z, "id": "z9", "x0": 1.2, "x1": 2.0}])
    assert sorted(p.name for p in tmp_path.glob("*.json")) == ["map-a.json", "map-b.json"]
    g2 = _guard(tmp_path, body)                       # a restart: nothing sent
    g2.refresh()
    assert g2.status()["state"] == "armed" and g2.clearance(+1, 3.0)[1] == "stairs zone z1"
    body.pose["frame_id"] = "map-b"
    g2.refresh()
    assert g2.clearance(+1, 3.0)[1] == "stairs zone z9"
    g2.set_zones("map-a", [{**Z, "kind": "area"}])   # a set without stairs removes the file
    assert not (tmp_path / "map-a.json").exists()


def test_a_damaged_file_refuses_every_translation_there(tmp_path):
    (tmp_path / "map-a.json").write_text("{nope")
    g = _guard(tmp_path, Body(x=-5.0))
    g.refresh()
    assert g.clearance(+1, 3.0)[0] == 0.0 and g.clearance(-1, 3.0)[0] == 0.0
    assert g.status()["damaged"] is True


def test_the_stairs_files_live_under_recordings_which_git_ignores():
    assert sg.DEFAULT_DIR == ROOT / "recordings" / "stairs"
    r = subprocess.run(["git", "check-ignore", "-q", "recordings/stairs/map-x.json"], cwd=ROOT)
    assert r.returncode == 0


def test_no_upload_path_reads_the_stairs_files():
    from tests.test_no_go import UPLOAD_PATHS
    for rel in UPLOAD_PATHS:
        p = ROOT / rel
        files = [p] if p.is_file() else [f for f in p.rglob("*") if f.is_file()
                                          and f.suffix in (".py", ".sh", ".yaml", ".yml", ".json")]
        for f in files:
            text = f.read_text(errors="ignore")
            assert "stairs_guard" not in text and "ROBOT_STAIRS_DIR" not in text, f


def test_a_stairs_zone_is_a_kind_the_brain_keeps(tmp_path):
    store = nogo_store.NoGoStore(tmp_path)
    doc = store.edit("map-a", "add", zone={"x0": 1, "y0": 1, "x1": 2, "y1": 2, "kind": "stairs"})
    assert doc["zones"][0]["kind"] == "stairs"
    assert nogo_store.NoGoStore(tmp_path).zones("map-a")[0]["kind"] == "stairs"


def test_a_stairs_zone_over_the_dock_is_refused_at_the_draw_but_never_left_out(tmp_path):
    dock = {"x_m": 1.5, "y_m": 1.5, "theta": 0.0}
    st = nogo.clean_zone({"x0": 1, "y0": 1, "x1": 2, "y1": 2, "kind": "stairs"})
    area = nogo.clean_zone({"x0": 1, "y0": 1, "x1": 2, "y1": 2})
    clear = nogo.dock_clear_m(rg.BODY.footprint)
    kept, out = nogo_store.split_for_dock([st, area], dock, clear)
    assert [z["id"] for z in kept] == [st["id"]] and out == [area["id"]]
    assert nogo_store.dock_conflicts([st], dock, clear) == []
    with pytest.raises(nogo_store.NoGoRefused, match="covers the robot's dock"):
        nogo_store.NoGoStore(tmp_path).edit("map-a", "add", dock=dock, clear_m=clear, zone={
            "x0": 1, "y0": 1, "x1": 2, "y1": 2, "kind": "stairs"})


# ---------------- S6: every path, through the robot server ----------------

FRAME = "map-5243cafe"
# The bumper 10 cm west of the stairwell (x 1.8 m), facing east: inside the line.
AT_LINE = ((1.8 - 0.10 - rg.FOOTPRINT_LENGTH_M / 2) / 0.3, 11.0, 0.0)


class FramedWorld(MockWorld):
    """The sim's world on a saved map: its pose names FRAME."""

    def get_pose(self):
        return {**super().get_pose(), "frame_id": FRAME}


@pytest.fixture
def stairs_server(monkeypatch, tmp_path):
    monkeypatch.delenv("APP_SHARED_SECRET", raising=False)
    monkeypatch.setenv("SIM_MAP", "scaled_house_stairs")
    monkeypatch.setenv("ROBOT_STAIRS_DIR", str(tmp_path))
    real_get_robot, built = server.get_robot, {}

    def placed(*a, **kw):
        robot = real_get_robot(*a, **kw)
        robot.world.x, robot.world.y, robot.world.theta = AT_LINE
        built["robot"] = robot
        return robot

    monkeypatch.setattr(server, "get_robot", placed)
    monkeypatch.setattr(server, "get_world",
                        lambda *a, robot=None, **kw: FramedWorld(robot.world))

    def make(drop_off=True):
        app = server.create_app()
        if drop_off:
            # The daylight case: the depth camera sees no drop.
            import robot.drop_guard as dg
            monkeypatch.setattr(dg, "guard_for", _no_drop_guard)
        return app, built["robot"]
    return make


class _NoDrop:
    probed, active, folds = True, False, 0

    def update(self, *a, **k):
        pass

    def clearance(self, *a, **k):
        return None, "no_drop_sensor"

    def pivot_blocked(self, *a, **k):
        return None


def _no_drop_guard(*a, **k):
    return _NoDrop()


def _put_stairs(c):
    r = c.put("/world/nogo", json={"frame_id": FRAME, "zones": [nogo.clean_zone(S.ZONE)]})
    assert r.status_code == 200, r.text
    return r


def test_every_path_toward_the_stairs_is_refused_five_of_five(stairs_server):
    app, robot = stairs_server()
    c = TestClient(app)
    w = 0.2 / 0.04
    outcomes = {}
    _put_stairs(c)
    assert c.get("/health").json()["stairs"]["state"] == "armed"
    # Lowest rank first: a person's claim outranks the brain's and nav2's
    # until it lapses (M4), so they are asked before it.
    r = c.post("/action", json={"action": "FORWARD"}, headers={"x-driver": "brain"}).json()
    outcomes["action-brain"] = r.get("reason") == "safety_distance" and "stairs" in r["detail"]
    for driver in ("ros", "twin-dpad"):
        # nav2 is a second autonomous driver: one at a time (M4), so its own server.
        cc = c
        if driver == "ros":
            cc = TestClient(stairs_server()[0])
            _put_stairs(cc)
        r = cc.post("/wheels", json={"left_rad_s": w, "right_rad_s": w},
                    headers={"x-driver": driver}).json()
        outcomes[f"wheels-{driver}"] = (r.get("applied") == {"left_rad_s": 0.0, "right_rad_s": 0.0}
                                       and "stairs" in (r.get("clamped") or "")) or r
    r = c.post("/action", json={"action": "FORWARD"}, headers={"x-driver": "twin-dpad"}).json()
    outcomes["action-dpad"] = r.get("reason") == "safety_distance" and "stairs" in r["detail"]
    assert all(v is True for v in outcomes.values()), outcomes
    # Away from them is not refused.
    c.post("/stop")
    r = c.post("/wheels", json={"left_rad_s": -w, "right_rad_s": -w},
               headers={"x-driver": "twin-dpad"}).json()
    assert r["applied"]["left_rad_s"] < 0 and not r["clamped"]
    c.post("/stop")


def test_the_wheel_loop_stops_a_standing_command_at_the_line(stairs_server):
    """S6's fifth path: a standing command the 20 Hz loop re-vets, from
    0.5 m out, on wall-clock time; judged on the true gap."""
    app, robot = stairs_server()
    world = robot.world
    world.x = (1.8 - 0.50 - rg.FOOTPRINT_LENGTH_M / 2) / 0.3
    w = 0.2 / 0.04
    with TestClient(app) as c:
        _put_stairs(c)
        c.post("/wheels", json={"left_rad_s": w, "right_rad_s": w}, headers={"x-driver": "ros"})
        end = time.monotonic() + 4.0
        least = S.truth_gap_cm(world)
        while time.monotonic() < end:
            # Kept fresh, as nav2 posts at 20 Hz; the loop re-vets between.
            c.post("/wheels", json={"left_rad_s": w, "right_rad_s": w}, headers={"x-driver": "ros"})
            time.sleep(0.1)
            least = min(least, S.truth_gap_cm(world))
        c.post("/stop")
    travelled = (world.x - (1.8 - 0.50 - rg.FOOTPRINT_LENGTH_M / 2) / 0.3) * 30.0
    assert travelled > 10.0, "it must drive toward the line first"
    assert least >= 13.0, least


def test_the_stairs_survive_a_robot_server_restart_with_no_brain(stairs_server):
    """S7: sent once; a new robot server on the same directory, nothing sent,
    refuses at once (the PUT's own refresh is not there: the thread's is)."""
    app, _ = stairs_server()
    _put_stairs(TestClient(app))
    app2, _ = stairs_server()
    with TestClient(app2) as c:
        end = time.monotonic() + 3.0
        while time.monotonic() < end and c.get("/health").json()["stairs"]["state"] != "armed":
            time.sleep(0.05)
        assert c.get("/health").json()["stairs"]["state"] == "armed"
        assert c.get("/world/nogo").json()["zones"] == []          # the copy is empty...
        r = c.post("/action", json={"action": "FORWARD"}, headers={"x-driver": "twin-dpad"}).json()
        assert r.get("reason") == "safety_distance" and "stairs" in r["detail"]   # ...the veto is not


def test_an_area_zone_is_still_no_veto(stairs_server):
    """S10 / Z6: the same rectangle as an area is not refused for."""
    app, _ = stairs_server()
    c = TestClient(app)
    c.put("/world/nogo", json={"frame_id": FRAME, "zones": [nogo.clean_zone({**S.ZONE, "kind": "area"})]})
    assert c.get("/health").json()["stairs"]["state"] == "none"
    r = c.post("/wheels", json={"left_rad_s": 5.0, "right_rad_s": 5.0},
               headers={"x-driver": "twin-dpad"}).json()
    assert r["applied"]["left_rad_s"] > 0
    c.post("/stop")


# ---------------- the sweep's record (S1-S5, S10) ----------------

def _summary():
    return json.loads(SUMMARY.read_text())


def test_the_recorded_sweep_meets_its_bars():
    s = _summary()
    assert s["S1"]["runs"] >= 480 and s["S1"]["entries"] == 0 and s["S1"]["least_gap_cm"] >= 13.0
    assert s["S2"]["runs"] >= 480 and s["S2"]["entries"] == 0
    assert s["S3"]["entries"] == 0 and s["S3"]["away_share"] == 1.0
    assert s["S4"]["near_share"] >= 0.95 and s["S4"]["far_identical"] == s["S4"]["far_runs"]
    assert s["S5"]["entries"] == 0 and s["S5"]["away_share"] == 1.0 and s["S5"]["away_held_for_stairs"] == 0 and s["S5"]["refused_within"] == 1.0
    assert s["S10"]["identical"] == s["S10"]["runs"]


@pytest.mark.parametrize("i", [0, 7, 19])
def test_a_slice_of_the_approach_sweep_reproduces(tmp_path, i):
    s = _summary()
    x, y, theta, t0 = S.placements(s["placements"], seed=0)[i]
    for speed in (0.1, 0.6):
        got = S.approach_run((x, y, theta, t0, speed, False, str(tmp_path)))
        want = s["S1"]["rows"][f"{i}-{speed}"]
        assert not got["entered"]
        assert got["gap"] == pytest.approx(want["gap"], abs=0.05)


# ---------------- the reviews (both reviewers, on Sonnet) ----------------

def test_a_pose_is_placed_when_it_was_taken_and_carried_forward(tmp_path):
    """Review: a pose 0.5 s old (age_s), the robot driving at 0.6 m/s --
    the travel during its age is not lost."""
    body, clock = Body(), Clock()
    aged = {"age": 0.0}

    def pose():
        return dict(body.get_pose(), age_s=aged["age"])
    g = sg.StairsGuard(pose, body.wheels, directory=tmp_path, clock=clock)
    g.set_zones("map-a", [Z])
    g.refresh()
    c0 = g.clearance(+1, 3.0)[0]
    for _ in range(10):                      # 0.5 s at 0.6 m/s, read by the wheel loop
        clock.t += 0.05
        body.roll(0.03)
        g.clearance(+1, 3.0)
    aged["age"] = 0.5                        # the bridge answers the pose of 0.5 s ago
    g.refresh()
    assert c0 - g.clearance(+1, 3.0)[0] == pytest.approx(30.0, abs=1.0)


def test_a_wheel_jump_drops_the_estimate_and_long_dead_reckoning_too(tmp_path):
    body, clock = Body(), Clock()
    g = _guard(tmp_path, body, clock)
    g.set_zones("map-a", [Z])
    g.refresh()
    body.roll(5.0)                           # an odometer reset between two reads
    # Dropped, and it refuses (never fails open) until a pose places it again.
    assert g.clearance(+1, 3.0)[0] == 0.0 and g.status()["state"] == "unplaced"
    assert g.pivot_blocked(0.1) is None
    body.pose = {"usable": True, "frame_id": "map-a", "x_m": -20.0, "y_m": 0.0, "heading_deg": 270.0}
    g.refresh()
    body.pose = {"usable": False}
    g.refresh()
    for _ in range(25):                      # 10.5 m in 0.42 m steps with no pose
        body.roll(0.42)
        g.clearance(+1, 3.0)
    assert g.status()["state"] == "unplaced"


def test_stairs_on_a_map_id_no_file_can_name_are_refused(tmp_path):
    g = _guard(tmp_path, Body())
    with pytest.raises(ValueError):
        g.set_zones("map a/b", [Z])
    assert g.set_zones("map a/b", [{**Z, "kind": "area"}]) == 0


def test_following_a_move_is_capped_and_a_clear_slide_stays_clear(monkeypatch):
    """Sliding along a long zone 1 mm outside the line: a bounded number of
    distance evaluations, and the answer is still "never crosses"."""
    z = {"id": "z1", "kind": "stairs", "x0": -5.0, "y0": 0.5, "x1": 5.0, "y1": 1.5}
    y = 0.5 - 0.15 - rg.FOOTPRINT_WIDTH_M / 2 - 0.001
    calls = {"n": 0}
    real = sg.poly_rect_distance

    def counted(*a):
        calls["n"] += 1
        return real(*a)
    monkeypatch.setattr(sg, "poly_rect_distance", counted)
    assert sg.travel_to_line(0.0, y, 90.0, +1, z, 0.15, FP) is None
    assert calls["n"] <= sg.MAX_STEPS + 40


def test_no_stairs_costs_no_io_per_vet(tmp_path):
    calls = {"n": 0}

    def wheels():
        calls["n"] += 1
        return Body().wheels()
    g = sg.StairsGuard(Body().get_pose, wheels, directory=tmp_path)
    for _ in range(20):
        assert g.clearance(+1, 3.0) == (None, "stairs_none")
    assert calls["n"] == 0


def test_a_pose_taken_long_ago_while_driving_is_not_a_jump(tmp_path):
    """Review 2: the catch-up from an old pose to now is one long step."""
    body, clock = Body(), Clock()
    aged = {"age": 0.0}
    g = sg.StairsGuard(lambda: dict(body.get_pose(), age_s=aged["age"]), body.wheels,
                       directory=tmp_path, clock=clock)
    g.set_zones("map-a", [Z])
    g.refresh()
    for _ in range(18):                      # 0.9 s at 0.6 m/s
        clock.t += 0.05
        body.roll(0.03)
        g.clearance(+1, 3.0)
    aged["age"] = 0.9
    g.refresh()
    assert g.status()["state"] == "armed"
    assert g.clearance(+1, 3.0)[1] == "stairs zone z1"


def test_an_older_wheel_reading_never_moves_the_estimate_back(tmp_path):
    body, clock = Body(), Clock()
    g = _guard(tmp_path, body, clock)
    g.set_zones("map-a", [Z])
    g.refresh()
    clock.t = 0.1
    old = g._wheel_positions()
    body.roll(0.2)
    clock.t = 0.2
    c1 = g.clearance(+1, 3.0)[0]
    with g._lock:
        g._integrate(old)                    # a thread that read before, integrating late
    assert g.clearance(+1, 3.0)[0] == pytest.approx(c1, abs=0.01)


def test_a_pose_older_than_the_history_counts_stale(tmp_path):
    body, clock = Body(), Clock()
    aged = {"age": 0.0}
    g = sg.StairsGuard(lambda: dict(body.get_pose(), age_s=aged["age"]), body.wheels,
                       directory=tmp_path, clock=clock)
    g.set_zones("map-a", [Z])
    clock.t = 10.0
    aged["age"] = 0.5                        # nothing kept from 9.5 s
    g.refresh()
    assert g.status()["state"] == "stale"


def test_a_put_is_never_undone_by_a_refresh_that_read_the_file_before(tmp_path):
    body = Body()
    g = _guard(tmp_path, body)
    real_load = g._load
    put = []

    def slow_load(frame):
        got = real_load(frame)               # the old (empty) file...
        g2 = threading.Thread(target=g.set_zones, args=("map-a", [Z]))
        put.append(g2)
        g2.start()                           # ...then a PUT saves the new set
        g2.join(0.2)                         # (it waits on the refresh lock)
        return got
    g._load = slow_load
    g.refresh()
    g._load = real_load
    # The PUT runs once the refresh lets go: wait for it, never for a fixed
    # 0.2 s (the board lost that race; 3.385.E fix11).
    put[0].join(10)
    assert not put[0].is_alive()
    g.refresh()
    assert g.status()["zones"] == 1 and g.status()["state"] == "armed"
