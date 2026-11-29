# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.244: stairs seen by the local tier slow the Rover and mark a strip
(`brain/stairs.py`, `brain/explore.py`, the runner, the key). F1-F7 of
`docs/plans/ros-alignment/3.244-stairs-perception.md`."""

import math
import threading
import time

import pytest

from brain import floor_eye as fe
from brain import hazards as hz
from brain import stairs as st
from brain.perceive import Box, Detection
from tests.test_rover_hazard_kit import TILTED, _Backend, _eye, _project

POSE = {"usable": True, "x_m": 0.0, "y_m": 0.0, "heading_deg": 90.0, "map_id": "m"}
POSE2 = {**POSE, "heading_deg": 105.0}       # turned 15 deg: another look (bug pass)


def _det(b=0.0, r=1.0, label="stairs", edge=None):
    d = {"label": label, "bearing_deg": b, "distance_m": r}
    if edge is not None:
        d["edge"] = edge
    return d


# ---------- the strip ----------

def test_a_strip_runs_along_the_edge_and_a_row_beyond():
    # Heading 90 (east): bearing 0 is +x. An edge 1 m ahead, 0.4 m each side.
    left, right = math.degrees(math.atan2(-0.4, 1.0)), math.degrees(math.atan2(0.4, 1.0))
    r = math.hypot(1.0, 0.4)
    (cx, cy), pts = st.strip_points(_det(edge=[[left, r], [right, r]]), POSE, 0.0)
    assert (round(cx, 3), round(cy, 3)) == (1.0, 0.0)
    near = [p for p in pts if abs(p[0] - 1.0) < 1e-6]
    far = [p for p in pts if abs(p[0] - 1.3) < 1e-6]
    assert len(near) == len(far) == len(pts) // 2 >= 4
    ys = sorted(round(p[1], 3) for p in near)
    assert ys[0] == pytest.approx(-0.4) and ys[-1] == pytest.approx(0.4)
    assert max(b - a for a, b in zip(ys, ys[1:])) <= st.EDGE_STEP_M + 1e-9


def test_no_edge_is_a_strip_across_the_line_of_sight_and_a_wide_one_is_cut():
    (cx, cy), pts = st.strip_points(_det(r=1.0), POSE, 0.0)
    xs = {round(p[0], 3) for p in pts}
    assert xs == {1.0, 1.3}
    assert max(abs(p[1]) for p in pts) == pytest.approx(st.NO_EDGE_HALF_M)
    wide = [[math.degrees(math.atan2(-2, 1)), math.hypot(1, 2)],
            [math.degrees(math.atan2(2, 1)), math.hypot(1, 2)]]
    _, pts = st.strip_points(_det(edge=wide), POSE, 0.0)
    assert max(abs(p[1]) for p in pts) == pytest.approx(st.MAX_EDGE_M / 2)


@pytest.mark.parametrize("bad", [{"label": "stairs"}, _det(r=float("nan")), _det(r=0.0),
                                 _det(r=-1.0), {"label": "stairs", "bearing_deg": "x",
                                                "distance_m": 1.0}])
def test_a_detection_it_cannot_place_marks_nothing(bad):
    assert st.strip_points(bad, POSE, 0.0) is None
    w, h = st.StairsWatch(), hz.HazardList()
    assert w.observe([bad], POSE, 0.0, 0.0, h) == [] and len(h) == 0


# ---------- provisional, then confirmed ----------

def test_one_sighting_is_provisional_and_lapses():
    w, h = st.StairsWatch(provisional_ttl_s=60, confirmed_ttl_s=3600), hz.HazardList()
    (kind, s), = w.observe([_det()], POSE, 0.0, 0.0, h)
    assert kind == "new" and not s["confirmed"] and len(h) == len(s["points"])
    assert all(left <= 60.0 for _, _, left in h.live(0.0))
    assert len(h.zones(59.0)) == len(s["points"])
    assert h.zones(61.0) == [] and w.observe([], POSE, 0.0, 61.0, h) == [] and w.strips == []


def test_a_second_look_within_the_window_confirms():
    w, h = st.StairsWatch(confirm_s=5, confirmed_ttl_s=3600), hz.HazardList()
    w.observe([_det()], POSE, 0.0, 0.0, h)
    # The same tick (a second box of the same flight) does not confirm.
    assert w.observe([_det(b=2.0, label="staircase")], POSE, 0.0, 0.0, h) == []
    # The same still view again proves nothing (bug pass): seen, not confirmed.
    assert [k for k, _ in w.observe([_det(r=1.1)], POSE, 0.0, 2.0, h)] == ["seen"]
    (kind, s), = w.observe([_det(b=-15.0, r=1.1)], POSE2, 0.0, 3.0, h)
    assert kind == "confirmed" and s["confirmed"] and w.counts["confirmed"] == 1
    assert len(h.zones(3.0 + 3000)) >= 1           # stairs do not move
    assert min(left for _, _, left in h.live(3.0)) > 3000


def test_a_late_second_look_is_a_fresh_first_and_another_place_is_another_strip():
    w, h = st.StairsWatch(confirm_s=5, provisional_ttl_s=60), hz.HazardList()
    w.observe([_det()], POSE, 0.0, 0.0, h)
    got = w.observe([_det(b=-15.0)], POSE2, 0.0, 10.0, h)       # 10 s > 5 s: a first look again
    assert [k for k, _ in got] == ["seen"] and not w.strips[0]["confirmed"]
    (kind, _), = w.observe([_det()], POSE, 0.0, 12.0, h)
    assert kind == "confirmed"
    (kind, s2), = w.observe([_det(b=90.0, r=1.5)], POSE, 0.0, 13.0, h)  # noqa: F841
    assert kind == "new" and len(w.strips) == 2


def test_a_long_life_survives_the_cap_and_a_refresh_never_shortens_it():
    h = hz.HazardList(cap=3)
    h.add(0.0, 0.0, 0.0, "stairs", ttl_s=3600)
    h.add(1.0, 0.0, 0.0, "camera")
    h.add(2.0, 0.0, 0.0, "camera")
    h.add(3.0, 0.0, 1.0, "camera")                 # over the cap: a sock goes, not the stairs
    assert {round(x) for x, _, _ in h.live(1.0)} == {0, 2, 3}
    h.add(0.05, 0.0, 10.0, "camera")               # a sock seen on the strip's point
    (left,) = [lf for x, _, lf in h.live(10.0) if x == 0.0]
    assert left == pytest.approx(3590.0)


# ---------- the local VLM (F5) ----------

class _VLM:
    def __init__(self, answer=None, raises=None, gate=None):
        self.answer, self.raises, self.gate, self.calls, self.closed = answer, raises, gate, 0, 0

    def ask(self, frame, box=False):
        self.calls += 1
        if self.gate is not None:
            self.gate.wait(5.0)
        if self.raises:
            raise self.raises
        return self.answer

    def close(self):
        self.closed += 1


@pytest.mark.parametrize("answer,expect", [
    ({"status": "answered", "score": 0.9}, True), ({"status": "answered", "score": 0.05}, False),
    ({"status": "answered", "score": 0.3}, None), ({"status": "timeout", "score": None}, None),
    ({"status": "answered", "score": True}, None), (None, None)])
def test_the_confirmer_reads_only_a_clear_answer(answer, expect):
    assert st.vlm_confirmer(_VLM(answer))({"image_base64": "x"}) is expect


def test_an_absent_vlm_is_no_answer():
    from brain.local_vlm import LocalVLMAbsent
    assert st.vlm_confirmer(_VLM(raises=LocalVLMAbsent("gone")))({}) is None


def _settle(w, h, now, n=50):
    for _ in range(n):
        got = w.poll_vlm(now, h)
        if got:
            return got
        time.sleep(0.01)
    return []


@pytest.mark.parametrize("score,confirmed", [(0.95, True), (0.01, False), (0.3, False)])
def test_the_vlm_yes_confirms_and_anything_else_leaves_it_provisional(score, confirmed):
    vlm = _VLM({"status": "answered", "score": score})
    w, h = st.StairsWatch(vlm_fn=st.vlm_confirmer(vlm)), hz.HazardList()
    (_, s), = w.observe([_det()], POSE, 0.0, 0.0, h)
    assert w.ask_vlm(s, TILTED) and not w.ask_vlm(s, TILTED)     # once per strip
    got = _settle(w, h, 0.5)
    assert len(got) == 1 and s["confirmed"] is confirmed and vlm.calls == 1
    w.close()
    assert vlm.closed == 1


def test_a_slow_vlm_never_holds_the_caller():
    gate = threading.Event()
    vlm = _VLM({"status": "answered", "score": 0.9}, gate=gate)
    w, h = st.StairsWatch(vlm_fn=st.vlm_confirmer(vlm)), hz.HazardList()
    try:
        (_, s), = w.observe([_det()], POSE, 0.0, 0.0, h)
        t0 = time.monotonic()
        assert w.ask_vlm(s, TILTED)
        assert w.poll_vlm(0.1, h) == [] and time.monotonic() - t0 < 0.5
        (_, s2), = w.observe([_det(b=90, r=1.5)], POSE, 0.0, 0.2, h)
        assert not w.ask_vlm(s2, TILTED)          # one ask out at a time
    finally:
        gate.set()
        w.close()


# ---------- the eye (F6) ----------

def test_the_eye_reports_the_edge_and_holds_each_class_to_its_gate():
    u, v = _project(1.0, 0.0, pitch=30.0)
    boxes = [Detection(box=Box(u - 120, v - 100, u + 120, v), label="stairs", confidence=0.4),
             Detection(box=Box(u - 120, v - 100, u + 120, v), label="staircase", confidence=0.2),
             Detection(box=Box(u - 20, v - 30, u + 20, v), label="shoe", confidence=0.31)]
    gates = {"stairs": 0.35, "staircase": 0.35, "shoe": 0.3}
    eye = _eye(_Backend(boxes), class_confidence=gates)
    try:
        out = eye.detections(TILTED, classes=("shoe", "stairs", "staircase"))
        assert [d["label"] for d in out] == ["stairs", "shoe"]
        (left_b, left_r), (right_b, right_r) = out[0]["edge"]
        assert left_b < 0 < right_b and left_r == pytest.approx(right_r, abs=1e-3)
        assert out[0]["distance_m"] == pytest.approx(1.04, abs=0.02)
        # Fed through the watch: a strip about 1 m ahead.
        (cx, cy), _ = st.strip_points(out[0], POSE, 0.0)
        assert cx == pytest.approx(1.04, abs=0.05) and cy == pytest.approx(0.0, abs=0.01)
    finally:
        eye.close()


def test_the_eye_gates_come_from_the_config():
    cfg = {"hazard_camera_confidence": 0.3, "stairs_confidence": 0.4, "stairs_watch": "on"}
    floor, gates = fe.eye_gates(cfg)
    assert floor == 0.3 and gates["stairs"] == 0.4 and gates["shoe"] == 0.3
    assert set(st.STAIRS_CLASSES) <= set(gates)
    floor, gates = fe.eye_gates({**cfg, "stairs_watch": "off"})
    assert not set(st.STAIRS_CLASSES) & set(gates)


def test_an_eye_that_fails_or_hangs_with_stairs_in_marks_nothing():
    gate = threading.Event()
    eye = _eye(_Backend(gate=gate), timeout_s=0.1)
    try:
        t0 = time.monotonic()
        assert eye.detections(TILTED, classes=st.STAIRS_CLASSES) == []
        assert eye.detections(TILTED, classes=st.STAIRS_CLASSES) == []
        assert time.monotonic() - t0 < 0.6 and eye.failed == 1 and eye.skipped == 1
    finally:
        gate.set()
        eye.close()


# ---------- explore and the runner (F1-F4) ----------

from tests.test_rover_hazard_kit import _Nav, _mission  # noqa: E402


class _CapNav(_Nav):
    def __init__(self, robot, accept=True):
        super().__init__(robot)
        self.accept, self.caps, self.cancels = accept, [], 0

    def set_speed_limit(self, cap_m_s, ttl_s, reason=""):
        self.caps.append((cap_m_s, ttl_s, reason))
        return {"accepted": self.accept, **({} if self.accept else {"reason": "nope"})}

    def cancel_goal(self):
        self.cancels += 1
        return super().cancel_goal()


def test_off_is_off_and_builds_nothing():
    """F1: `off` is the mission with no key, step for step."""
    r0, n0, t0 = _mission()
    r1, n1, t1 = _mission(stairs_watch="off")
    assert r1.agent.stairs is None and r1.agent.hazards is None and r1.stairs is None
    assert t1 == t0 and n1.goals == n0.goals and n1.posts == []
    with pytest.raises(ValueError, match="stairs_watch"):
        _mission(ticks=1, stairs_watch="yes")


def test_on_with_no_stairs_in_sight_is_off():
    """F2: `on` and the frames carry no stairs (the sim's houses have none):
    the same mission as `off`, and nav2 is never posted to."""
    _, n0, t0 = _mission(stairs_watch="off")
    r1, n1, t1 = _mission(stairs_watch="on")
    assert isinstance(r1.agent.stairs, st.StairsWatch)
    assert r1.agent.stairs_classes == st.STAIRS_CLASSES
    assert t1 == t0 and n1.goals == n0.goals and n1.posts == []
    assert r1.agent.stairs.counts["sightings"] == 0


def test_on_with_an_eye_that_raises_is_off():
    eye = _eye(_Backend(raises=RuntimeError("no model")))
    try:
        _, n0, t0 = _mission(stairs_watch="off")
        r1, n1, t1 = _mission(stairs_watch="on", hazard_eye=eye)
        assert r1.agent.hazard_eye is eye and t1 == t0 and n1.goals == n0.goals
        assert all(st.STAIRS_CLASSES[0] in c for c in eye.backend.calls)
    finally:
        eye.close()


def _turn(agent, deg):
    pose = dict(agent._pose())
    pose["heading_deg"] = pose["heading_deg"] + deg
    agent._pose = lambda: pose


def _armed(accept=None, ticks=10, **kw):
    """A mission ticked a little, then its navigator swapped for one that
    serves the cap (`accept` True/False) or not (None)."""
    r, nav, _ = _mission(ticks=ticks, stairs_watch="on", **kw)
    agent = r.agent
    if accept is not None:
        cap = _CapNav(r.robot, accept=accept)
        cap._nav = nav._nav
        agent.navigator = cap
        return r, agent, cap
    return r, agent, nav


def test_a_sighting_without_a_cap_stops_holds_and_marks():
    """F3: marked as zones and nav2 discs; the cap unsupported: the own goal
    cancelled, a hold of stairs_hold_s, then explore goes on; a second look
    confirms."""
    r, agent, nav = _armed(accept=None)
    now = agent.clock()
    cancels = []
    agent._goal = {"kind": "frontier", "x_m": 9.0, "y_m": 9.0}
    agent._cancel = lambda send=True: (cancels.append(send), setattr(agent, "_goal", None))
    posts = len(nav.posts)
    agent._update_hazards({"detections": [_det()]}, now)
    assert cancels == [True] and agent._goal is None
    stairs_zones = [z for z in agent.zones if z.get("source") == "stairs"]
    assert stairs_zones and len(nav.posts) == posts + 1
    assert len(nav.posts[-1]) == len(stairs_zones)
    assert agent._stairs_hold(now) == ("WAIT", True, "stairs ahead: held still for a second look")
    assert agent._stairs_hold(now + agent.stairs.hold_s + 0.01) is None
    ev = [e for e in agent.events if e["event"] == "stairs_slow"]
    assert ev and ev[-1]["how"] == "hold"
    # A second look on a later tick, from another heading, confirms; no second hold.
    _turn(agent, 15.0)
    agent._update_hazards({"detections": [_det(b=-15.0, r=1.05)]}, now + 1.0)
    assert agent.stairs.strips[0]["confirmed"] and agent.stairs.counts["holds"] == 1
    assert [e["kind"] for e in agent.events if e["event"] == "stairs"] == ["new", "confirmed"]


def test_a_served_cap_slows_without_a_stop():
    """F4: the cap accepted: asked once with the settings, no cancel, no hold."""
    r, agent, cap = _armed(accept=True)
    now = agent.clock()
    agent._update_hazards({"detections": [_det()]}, now)
    assert cap.caps == [(agent.stairs.cap_m_s, agent.stairs.slow_s, "stairs")]
    assert cap.cancels == 0 and agent._stairs_hold(now) is None
    assert agent.stairs.slowed(now) and not agent.stairs.slowed(now + agent.stairs.slow_s + 0.1)


def test_a_refused_or_failing_cap_falls_back_to_the_hold():
    r, agent, cap = _armed(accept=False)
    now = agent.clock()
    agent._update_hazards({"detections": [_det()]}, now)
    assert agent._stairs_hold(now) is not None and agent.stairs.counts["cap_refused"] == 1

    def boom(*a, **k):
        raise ConnectionError("robot server gone")
    cap.set_speed_limit = boom
    agent._update_hazards({"detections": [_det(b=90, r=1.5)]}, now + 30)
    assert agent._stairs_hold(now + 30) is not None and agent.stairs.counts["cap_refused"] == 2


def test_own_straight_moves_are_capped_while_slowed():
    r, agent, nav = _armed(accept=None)
    seen = []
    agent.safety.check_and_execute = lambda action, **kw: seen.append((action, kw)) or {}
    agent._onto_hazard = lambda action, kw: None
    now = agent.clock()
    agent.stairs.slow_until = now + 5
    agent._verb("FORWARD", speed=50, duration=0.5)
    agent._verb("REVERSE", duration=0.5)
    agent._verb("REVERSE", speed=10, duration=0.5)
    agent._verb("LEFT", angle=20)
    agent.stairs.slow_until = now - 1
    agent._verb("FORWARD", speed=50, duration=0.5)
    v = agent.stairs.verb_speed
    assert [kw.get("speed") for _, kw in seen] == [v, v, 10, None, 50]


def test_a_mission_with_stairs_in_view_ends_and_marks():
    """The runner end to end: a flight in the sim's frames; the mission goes
    on, holds, marks a strip and posts it to nav2."""
    from control.mission_runner import MissionRunner
    from sim.maps import build_world
    from sim.mock_robot import MockRobot
    from sim.mock_world import MockWorld
    world = build_world("complex_house_hazards")
    robot = MockRobot(world, render=False)
    frame_fn, n, mw = robot.get_camera_frame, [0], MockWorld(world)
    stair = {}

    def frame():
        # A flight fixed in the house, 1.2 m ahead of where the robot stood
        # at the first sighting, seen on frames 5-40 while within 1.8 m.
        f = dict(frame_fn())
        n[0] += 1
        p = mw.get_pose()
        if n[0] == 5:
            h = math.radians(p["heading_deg"])
            stair.update(x=p["x_m"] + 1.2 * math.sin(h), y=p["y_m"] - 1.2 * math.cos(h))
        if 5 <= n[0] <= 40:
            dx, dy = stair["x"] - p["x_m"], stair["y"] - p["y_m"]
            b = (math.degrees(math.atan2(dx, -dy)) - p["heading_deg"] + 180) % 360 - 180
            if math.hypot(dx, dy) <= 1.8 and abs(b) <= 33:
                f["detections"] = list(f.get("detections") or []) + [
                    _det(b=b, r=math.hypot(dx, dy))]
        return f
    robot.get_camera_frame = frame
    nav = _Nav(robot)
    runner = MissionRunner(robot, policy="explore", job="survey", navigator=nav,
                           world=MockWorld(world), clock=lambda: world.sim_time,
                           idle=robot.pass_time, mission_time_limit_s=300, stairs_watch="on")
    runner.start()
    for _ in range(60):
        if not runner.tick():
            break
    w = runner.agent.stairs
    # (FakeNav moves the robot goal to goal in one jump, so the confirming
    # look from another spot is the unit tests' to show.)
    assert w.counts["strips"] >= 1 and w.counts["holds"] >= 1 and w.counts["sightings"] >= 2
    assert any(any(sp["ttl_s"] <= w.provisional_ttl_s for sp in post) for post in nav.posts if post)
    runner.stop()


def test_the_runner_closes_the_watch_and_an_unused_confirmer():
    vlm = _VLM({"status": "answered", "score": 0.9})
    r, _, _ = _mission(ticks=1, stairs_watch="off", stairs_vlm_fn=st.vlm_confirmer(vlm))
    assert vlm.closed == 1
    vlm2 = _VLM({"status": "answered", "score": 0.9})
    r, _, _ = _mission(ticks=2, stairs_watch="on", stairs_vlm_fn=st.vlm_confirmer(vlm2))
    r.stop()
    assert vlm2.closed == 1


def test_the_navigator_asks_the_route_and_reads_a_missing_one_as_unsupported():
    import httpx

    from control.remote_navigator import RemoteNavigator
    seen = []

    def handler(req):
        seen.append((req.method, req.url.path, req.content))
        return httpx.Response(404 if len(seen) == 1 else 200, json={"accepted": True})
    nav = RemoteNavigator("http://robot", client=httpx.Client(
        base_url="http://robot", transport=httpx.MockTransport(handler)))
    assert nav.set_speed_limit(0.1, 10.0, reason="stairs") == {"accepted": False,
                                                                 "reason": "unsupported"}
    assert nav.set_speed_limit(0.1, 10.0, reason="stairs") == {"accepted": True}
    assert seen[0][:2] == ("PUT", "/world/speed_limit") and b'"cap_m_s":0.1' in seen[0][2]


# ---------- the key (F7) ----------

def test_the_key_is_off_by_default_checked_and_env_overridden(monkeypatch, tmp_path):
    from control.brain_config import load_brain_config
    monkeypatch.delenv("STAIRS_WATCH", raising=False)
    cfg = load_brain_config()
    assert cfg["stairs_watch"] == "off" and cfg["stairs_vlm_confirm"] is False
    assert cfg["stairs_verb_speed"] == 20 and cfg["stairs_confidence"] == 0.15
    assert st.settings_from_config(cfg)["cap_m_s"] == 0.10
    monkeypatch.setenv("STAIRS_WATCH", " ON ")
    assert load_brain_config()["stairs_watch"] == "on"
    monkeypatch.delenv("STAIRS_WATCH")
    import yaml
    base = yaml.safe_load(open("config/robot.yaml"))
    for value, ok in ((False, "off"), (True, "on"), ("maybe", None), ("Off", "off")):
        doc = {**base, "brain": {**base["brain"], "stairs_watch": value}}
        p = tmp_path / "robot.yaml"
        p.write_text(yaml.safe_dump(doc))
        if ok is None:
            with pytest.raises(ValueError, match="stairs_watch"):
                load_brain_config(p)
        else:
            assert load_brain_config(p)["stairs_watch"] == ok
    for key, bad in (("stairs_confidence", 1.5), ("stairs_verb_speed", 0),
                     ("stairs_vlm_confirm", "yes"), ("stairs_confirmed_ttl_s", 10.0)):
        doc = {**base, "brain": {**base["brain"], key: bad}}
        p = tmp_path / "robot.yaml"
        p.write_text(yaml.safe_dump(doc))
        with pytest.raises(ValueError, match="stairs_"):
            load_brain_config(p)


def test_the_yaml_and_the_module_agree():
    import yaml

    from control.brain_config import DEFAULTS
    brain = yaml.safe_load(open("config/robot.yaml"))["brain"]
    for k, v in DEFAULTS.items():
        if k.startswith("stairs_"):
            assert brain[k] == v, k




# ---------- review fixes ----------

def test_nav2_never_gets_a_life_the_robot_server_refuses():
    """Review: a confirmed strip's 3600 s life made the whole keepout post a 422."""
    from robot.wedge_watch import HAZARD_MAX_TTL_S
    assert hz.NAV_MAX_TTL_S == HAZARD_MAX_TTL_S
    r, agent, nav = _armed(accept=None)
    now = agent.clock()
    agent._update_hazards({"detections": [_det()]}, now)
    _turn(agent, 15.0)
    agent._update_hazards({"detections": [_det(b=-15.0, r=1.05)]}, now + 1)
    assert agent.stairs.strips[0]["confirmed"]
    assert max(sp["ttl_s"] for sp in nav.posts[-1]) == hz.NAV_MAX_TTL_S


def test_the_cap_never_drops_the_hazard_being_added():
    h = hz.HazardList(cap=3)
    for i in range(3):
        h.add(float(i), 0.0, 0.0, "stairs", ttl_s=3600)
    assert h.add(9.0, 0.0, 1.0, "camera", "sock")
    assert 9.0 in [x for x, _, _ in h.live(1.0)] and len(h) == 3


def test_a_new_map_drops_the_strips():
    r, agent, nav = _armed(accept=None)
    now = agent.clock()
    agent._update_hazards({"detections": [_det()]}, now)
    assert agent.stairs.strips
    pose = dict(agent._pose(), map_id="slam-next")
    agent._pose = lambda: pose
    agent._update_hazards({"detections": []}, now + 1)
    assert agent.stairs.strips == [] and len(agent.hazards) == 0


def test_a_bad_detection_never_loses_the_good_ones_event():
    w, h = st.StairsWatch(), hz.HazardList()
    got = w.observe([_det(), {"label": "stairs", "bearing_deg": 1.0, "distance_m": 1.0,
                              "edge": "garbage"}, None], POSE, 0.0, 0.0, h)
    assert [k for k, _ in got][0] == "new"


def test_a_strip_refused_an_ask_is_asked_once_the_worker_is_free():
    gate = threading.Event()
    vlm = _VLM({"status": "answered", "score": 0.9}, gate=gate)
    w, h = st.StairsWatch(vlm_fn=st.vlm_confirmer(vlm), confirm_s=0.1), hz.HazardList()
    try:
        (_, s1), = w.observe([_det()], POSE, 0.0, 0.0, h)
        assert w.ask_vlm(s1, TILTED)
        (_, s2), = w.observe([_det(b=90, r=1.5)], POSE, 0.0, 0.5, h)
        assert not w.ask_vlm(s2, TILTED) and w.unasked(0.5) == []
        gate.set()
        assert _settle(w, h, 0.6)
        w.observe([_det(b=90, r=1.5)], POSE, 0.0, 0.7, h)
        assert w.unasked(0.7) == [s2] and w.ask_vlm(s2, TILTED)
    finally:
        gate.set()
        w.close()


def test_the_status_carries_the_watch_only_when_on():
    r, _, _ = _mission(ticks=2, stairs_watch="on")
    assert r.status()["explore"]["stairs"]["holds"] == 0
    r0, _, _ = _mission(ticks=2)
    assert "stairs" not in (r0.status()["explore"] or {})


def test_a_flight_still_in_view_keeps_the_slow_window_and_the_cap():
    """Bug pass: the window was opened once and lapsed beside the flight."""
    r, agent, cap = _armed(accept=True)
    now = agent.clock()
    agent._update_hazards({"detections": [_det()]}, now)
    t = now + agent.stairs.slow_s * 0.9
    agent._update_hazards({"detections": [_det()]}, t)
    assert agent.stairs.slowed(t + agent.stairs.slow_s * 0.5) and len(cap.caps) == 2


def test_an_edge_that_is_not_finite_falls_back_to_the_centre():
    (cx, cy), pts = st.strip_points(_det(edge=[[float("nan"), 1.0], [5.0, 1.0]]), POSE, 0.0)
    assert (round(cx, 3), round(cy, 3)) == (1.0, 0.0) and all(map(math.isfinite, pts[0]))


def test_a_refused_renewal_falls_back_to_the_hold():
    """Second review: a renewal refused (nav2 gone) was silent."""
    r, agent, cap = _armed(accept=True)
    now = agent.clock()
    agent._update_hazards({"detections": [_det()]}, now)
    assert agent._stairs_hold(now) is None
    cap.accept = False
    t = now + agent.stairs.slow_s * 0.6
    agent._update_hazards({"detections": [_det()]}, t)
    c = agent.stairs.counts
    assert c["cap_accepted"] == 1 and c["cap_renew_refused"] == 1 and c["holds"] == 1
    assert agent._stairs_hold(t) is not None


def test_with_no_cap_a_flight_in_view_brings_the_hold_again_once_a_window():
    r, agent, nav = _armed(accept=None)
    now = agent.clock()
    st_ = agent.stairs
    agent._update_hazards({"detections": [_det()]}, now)
    agent._update_hazards({"detections": [_det()]}, now + 1)          # within the window: no new hold
    assert st_.counts["holds"] == 1
    t = now + st_.slow_s + 0.1
    agent._update_hazards({"detections": [_det()]}, t)
    assert st_.counts["holds"] == 2 and agent._stairs_hold(t) is not None


def test_a_reset_keeps_the_ask_out_but_its_answer_confirms_nothing():
    gate = threading.Event()
    vlm = _VLM({"status": "answered", "score": 0.9}, gate=gate)
    w, h = st.StairsWatch(vlm_fn=st.vlm_confirmer(vlm)), hz.HazardList()
    try:
        (_, s), = w.observe([_det()], POSE, 0.0, 0.0, h)
        assert w.ask_vlm(s, TILTED)
        w.reset()
        (_, s2), = w.observe([_det()], POSE, 0.0, 1.0, h)
        assert not w.ask_vlm(s2, TILTED)                     # the worker is still busy
        gate.set()
        got = _settle(w, h, 1.1)
        assert got[0][0] == "vlm_yes" and not s["confirmed"] and not s2["confirmed"]
    finally:
        gate.set()
        w.close()
