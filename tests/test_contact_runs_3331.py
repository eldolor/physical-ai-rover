# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_contact_runs_3331.py -- PLAN-ros-alignment.md 3.331.C, the
scripted driver `tools/rover/contact_runs.py`.

Two halves:

* **A stub robot server on a simulated clock** (`Stub`, an
  `httpx.MockTransport`): the driver's rules, deterministic and fast -- the
  routes it may call (C2), the time cap with the odometry frozen (C5), the
  hold abort (C8), the vet's answers kept and a slowed run flagged (C9), a
  record-mode run's third would-be trip (C10), a person's stop waiting for
  `yes`, a trip waiting for Clear, Ctrl-C's stop, the gate, the conditions
  against the run-book's counts, the press's plan.
* **The real robot server on the fakes** (`FakeStack`, from
  `tests/manual_contact_runs_3331.py`: `SIM_MOTOR_BOARD=fake`,
  `SIM_LIDAR=fake`, the frame log on): a run of every type to its end on
  the fork and pivots by time on stock (C1's sample; all conditions:
  the manual script), a person's STOP latching the driver out (C3), a
  SIGKILLed driver's wheels at zero within 1.2 s (C4, `timing`), the run
  log's times finding the run's frames (C6) and the hold abort on the
  fake's low step (C8).
"""

import ast
import json
import math
import os
import signal
import subprocess
import sys
import threading
import time

import httpx
import pytest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO_ROOT)

from tools.rover import contact_runs as cr      # noqa: E402

MODULE = os.path.join(REPO_ROOT, "tools", "rover", "contact_runs.py")


# ---------- the stub ----------

class Clock:
    def __init__(self):
        self.t = 1000.0
        self.lock = threading.Lock()

    def __call__(self):
        return self.t

    def sleep(self, dt):
        with self.lock:
            self.t += max(dt, 0.0)
        time.sleep(0)


class Stub:
    """A robot server's answers on the simulated clock: wheels integrate the
    applied command; options break one thing at a time."""

    def __init__(self, clock, *, freeze_odo=False, freeze_wheels_after=None, clamp=1.0,
                 veto_after=None, refuse_after=None, tilt_after=None, record=False,
                 would_every=None, frame_log=True, battery=12.0, fork=True, latch=False,
                 sim_map="scaled_house", same_wheels=False):
        self.c = clock
        self.cmd = (0.0, 0.0)
        self.pos = [0.0, 0.0]
        self.odo = 0.0
        self.last = clock.t
        self.t0 = clock.t
        self.posts = []
        self.gets = []
        self.freeze_odo, self.freeze_after = freeze_odo, freeze_wheels_after
        self.clamp, self.veto_after, self.refuse_after = clamp, veto_after, refuse_after
        self.tilt_after, self.record, self.would_every = tilt_after, record, would_every
        self.frame_log, self.battery, self.fork = frame_log, battery, fork
        self.latch = {"by": "twin-dpad"} if latch else None
        self.sim_map, self.same_wheels = sim_map, same_wheels
        self.moving_since = None
        self.tilt_state = "watching"
        self.trips = 0
        self.cleared_by_driver = False
        self.verb_end = None
        self.lock = threading.Lock()

    def advance(self):
        with self.lock:
            now = self.c.t
            dt = now - self.last
            self.last = now
            l, r = self.cmd
            if self.same_wheels:
                r = l
            frozen = (self.freeze_after is not None and self.moving_since is not None
                      and now - self.moving_since >= self.freeze_after)
            if not frozen:
                self.pos[0] += l * dt
                self.pos[1] += r * dt
                if not self.freeze_odo:
                    self.odo += abs((l + r) / 2) * cr.WHEEL_RADIUS_M * dt
            if self.verb_end is not None and now >= self.verb_end:
                self.cmd, self.verb_end = (0.0, 0.0), None

    def since_motion(self):
        return None if self.moving_since is None else self.c.t - self.moving_since

    def health(self):
        tilt = {"state": self.tilt_state, "trips": self.trips, "record": self.record,
                "would_trips": 0, "last_would_trip": None}
        m = self.since_motion()
        if self.tilt_after is not None and m is not None and m >= self.tilt_after \
                and self.tilt_state == "watching" and self.trips == 0:
            self.tilt_state, self.trips = "backing", 1
            tilt.update(state="backing", trips=1, last_trip={"drop_cm": 0.7})
            self.cmd = (0.0, 0.0)
        if self.record and self.would_every and m is not None:
            n = int(m / self.would_every)
            tilt.update(would_trips=n, last_would_trip={"would_trip": n, "drop_cm": 1.1} if n else None)
        rows = int((self.c.t - self.t0) * 20) + 1
        return {"mode": "hardware", "sim_map": self.sim_map, "identity": {"git_revision": "stub"},
                "autonomy_latch": self.latch, "tilt": tilt,
                "wheel_hold": {"holds": 0, "last": None},
                "motor_board": {"fresh": True, "frames": rows, "fork_firmware": self.fork,
                                "track_scrub": 1.0, "command_route": "serial",
                                "frame_log": ({"rows": rows, "dropped": 0, "error": None, "capped": 0}
                                              if self.frame_log else None)}}

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.advance()
        path, method = request.url.path, request.method
        body = json.loads(request.content) if request.content else None
        if method == "POST":
            self.posts.append((self.c.t, path, body))
            return httpx.Response(200, json=self.post(path, body))
        self.gets.append(path)
        if path == "/health":
            return httpx.Response(200, json=self.health())
        if path == "/odometry":
            return httpx.Response(200, json={"usable": True, "distance_m": self.odo,
                                             "heading_deg": 0.0})
        if path == "/wheels":
            return httpx.Response(200, json={"usable": True,
                                             "left": {"position_rad": self.pos[0], "velocity_rad_s": self.cmd[0]},
                                             "right": {"position_rad": self.pos[1], "velocity_rad_s": self.cmd[1]}})
        if path == "/battery":
            return httpx.Response(200, json={"usable": True, "v": self.battery, "at_rest": True,
                                             "level": "ok"})
        if path == "/scan":
            return httpx.Response(200, json={"usable": True, "angle_min_deg": -180.0,
                                             "angle_increment_deg": 1.0, "ranges_m": [3.0] * 360})
        if path == "/body":
            return httpx.Response(200, json={"verbs": {"step_m": 0.30}})
        return httpx.Response(404, json={"detail": "no"})

    def post(self, path, body):
        m = self.since_motion()
        if path == "/stop":
            self.cmd, self.verb_end = (0.0, 0.0), None
            return {"executed": True, "result": {"action": "stop"}, "driver": "brain"}
        if path == "/autonomy/resume":
            self.latch = None
            return {"resumed": True}
        if self.latch:
            return {"executed": False, "reason": "person_stop", "detail": "twin-dpad pressed Stop"}
        if self.tilt_state in ("backing", "holding"):
            return {"executed": False, "reason": "tilt", "detail": "tilt"}
        if path == "/wheels":
            if self.refuse_after is not None and m is not None and m >= self.refuse_after[0]:
                self.cmd = (0.0, 0.0)
                if self.refuse_after[1] == "person_stop":
                    self.latch = {"by": "twin-dpad"}
                return {"executed": False, "reason": self.refuse_after[1], "detail": "stub"}
            l, r = body["left_rad_s"] * self.clamp, body["right_rad_s"] * self.clamp
            clamped = "slowed by the stub" if self.clamp < 1 else None
            if self.veto_after is not None and m is not None and m >= self.veto_after:
                l, r, clamped = 0.0, 0.0, "the scan's corridor"
            if (l or r) and self.moving_since is None:
                self.moving_since = self.c.t
            self.cmd = (l, r)
            return {"executed": True, "driver": "brain",
                    "applied": {"left_rad_s": l, "right_rad_s": r}, "clamped": clamped}
        if path == "/action":
            v = body["speed"] / 100 * 0.6
            w = v / cr.WHEEL_RADIUS_M
            moves = max(1, round(body["speed"] / 100 * 2 * body["duration"]))
            self.cmd = (w, w)
            self.moving_since = self.moving_since or self.c.t
            self.verb_end = self.c.t + moves * 0.30 / v
            while True:                 # the verb blocks until it ends (simulated time)
                self.advance()
                if self.verb_end is None:
                    break
                time.sleep(0.0005)
            return {"executed": True, "result": {"action": "FORWARD"}}
        raise AssertionError(path)


def make(tmp_path, clock=None, answers=("yes",), auto=True, **opts):
    clock = clock or Clock()
    stub = Stub(clock, **opts)
    client = httpx.Client(transport=httpx.MockTransport(stub.handler), base_url="http://stub")
    server = cr.Server("http://stub", "s3cret", client=client)
    log = cr.RunLog(str(tmp_path / "log.jsonl"))
    asked = []
    seq = list(answers)

    def ask(prompt):
        asked.append(prompt)
        return seq.pop(0) if seq else "q"

    meta = cr.load_conditions()["meta"]
    drv = cr.Driver(server, log, meta, auto=auto, ask=ask, say=lambda m: None,
                    sleep=clock.sleep, clock=clock)
    drv.session("T", {})
    return drv, stub, clock, asked, log


def cond(ctype="stop", **p):
    if ctype not in ("pivot", "press"):
        p.setdefault("v", 0.3)
    if ctype == "drift":
        p.setdefault("distance_m", 2.0)
    if ctype == "short":
        p.setdefault("distance_m", 0.1)
    return cr.Condition("T", "X", ctype, p, 1, "lane", cr._label("X", p))


def drive(drv, c, n=1):
    return drv.drive(cr.Run(c, n, 1, name=f"{c.label} r{n}", id=f"T|{c.label}|r{n}"))


def rows(log, kind=None):
    with open(log.path) as f:
        out = [json.loads(line) for line in f]
    return [r for r in out if kind is None or r["type"] == kind]


# ---------- the conditions ----------

def counts(doc, block, heldout=None):
    conds = cr.select(doc["blocks"][block], heldout)
    return len(conds), sum(c.runs for c in conds)


def test_the_conditions_are_the_run_books_blocks():
    """RUNBOOK.md section 8's run counts per block, section 7's per condition."""
    doc = cr.load_conditions()
    assert list(doc["blocks"]) == ["B1", "B2", "B3", "B4", "B5", "B6", "B7", "B8-B9", "B10"]
    assert counts(doc, "B1")[1] == 41
    assert counts(doc, "B2")[1] == 30 + 6 + 3 + 4 + 30 + 5
    assert counts(doc, "B3")[1] == 41
    assert counts(doc, "B4")[1] == 30 + 6 + 3 + 4 + 30
    assert counts(doc, "B5")[1] == 20 + 20 + 2
    # B6: per edge D4-core or D8's held-out edge (20), C5 (10), loaded D4 if fitted (2).
    assert counts(doc, "B6", "S")[1] == 32 + 30
    assert counts(doc, "B6", "T")[1] == 32 + 32
    assert counts(doc, "B7", "T")[1] == 30 + 30 + 6 + 3 + 5 + 1 + 10
    assert counts(doc, "B7", "R")[1] == 32 + 55
    assert counts(doc, "B8-B9", "S") == (22, 110)
    assert counts(doc, "B10") == (4, 4)
    every = [c for name in doc["blocks"] for c in cr.select(doc["blocks"][name], "S")]
    by = lambda cid: sum(c.runs for c in every if c.id == cid)
    assert by("D1") == 50 and by("D2") == 90 and by("D3") == 15 and by("D5") == 10
    assert by("D6") == 60 and by("E0") + by("E0c") == 20 and by("C5") == 30
    assert by("D4") == 60 + 20   # D4-core at the three fitted edges + the held-out edge's 20
    heldout = [c for c in every if c.heldout]
    assert all(c.id == "D8" or c.get("edge") == "S" for c in heldout)
    assert not any(c.get("fitted_only") and c.get("edge") == "S" for c in every)


def test_a_block_with_edges_r_s_or_t_needs_the_held_out_edge(capsys):
    with pytest.raises(SystemExit):
        cr.main(["--block", "B6", "--out", "/nonexistent"])
    assert "--heldout" in capsys.readouterr().err


def test_a_bad_condition_is_refused(tmp_path):
    bad = tmp_path / "c.yaml"
    bad.write_text("version: 1\nblocks:\n  B: {station: x, conditions: [{id: D, type: stop, runs: 1}]}\n")
    with pytest.raises(ValueError, match="needs v"):
        cr.load_conditions(str(bad))
    bad.write_text("version: 1\nblocks:\n  B: {station: x, conditions: [{id: D, type: stop, v: -1, runs: 1}]}\n")
    with pytest.raises(ValueError, match="positive"):
        cr.load_conditions(str(bad))


def test_the_press_plan_is_the_servers_verb_plan():
    """One 0.30 m move at speed 17, 33 and 50 (the section's finding)."""
    for speed, dur in ((50, 1.0), (33, 1.515), (17, 2.941)):
        p = cr.press_plan(cond("press", speed=speed, travel_m=0.30), 0.30)
        assert p["moves"] == 1 and p["travel_m"] == pytest.approx(0.30)
        assert p["duration_s"] == pytest.approx(dur, abs=0.002)
    # E0's creep is one move, 0.30 m in 10 s -- cut at the server's 7 s verb
    # cap: 0.21 m (the rehearsal on the fakes: 0.21 m in 7.18 s).
    creep = cr.press_plan(cond("press", speed=5, duration_s=3.0), 0.30)
    assert creep["moves"] == 1 and creep["verb_max_cut"]
    assert creep["travel_m"] == pytest.approx(0.21) and creep["nominal_s"] == pytest.approx(7.0)
    from robot.interface import VERB_MAX_S
    assert cr.VERB_MAX_S == VERB_MAX_S
    seven = cr.press_plan(cond("press", speed=50, duration_s=7.0), 0.30)   # 7 moves, exactly 7 s
    assert seven["moves"] == 7 and not seven["verb_max_cut"]


def test_a_press_the_server_cut_at_its_verb_cap_is_flagged(tmp_path):
    drv, stub, clock, *_ = make(tmp_path)
    real = stub.post

    def post(path, body):
        out = real(path, body)
        if path == "/action":
            out["result"] = {"stopped_short": "timeout", "reason": "cut at 7s (VERB_MAX_S)"}
        return out
    stub.post = post
    r = drive(drv, cond("press", speed=50, travel_m=0.30))
    assert r["outcome"] == "done" and r["verb_max_cut"] and "VERB_MAX_S" in r["flag"]


# ---------- C2: only the safe routes ----------

def test_c2_it_posts_only_the_four_routes_and_imports_no_backend():
    tree = ast.parse(open(MODULE).read())
    assert cr.POST_ROUTES == ("/wheels", "/action", "/stop", "/autonomy/resume")
    posted = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                and node.func.attr == "post" and node.args and isinstance(node.args[0], ast.Constant):
            posted.add(node.args[0].value)
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names = [node.module] if isinstance(node, ast.ImportFrom) else [a.name for a in node.names]
            for name in names:
                assert not (name or "").startswith(("sim", "world", "brain", "control")), name
                assert name in (None, "robot.hold_run") or not name.startswith("robot"), name
                assert name not in ("requests", "urllib.request", "socket", "serial"), name
    assert posted <= set(cr.POST_ROUTES)
    # Every route string in the module is a GET route or one of the four.
    gets = {"/health", "/odometry", "/wheels", "/battery", "/scan", "/body"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) \
                and node.value.startswith("/") and " " not in node.value and len(node.value) < 30:
            assert node.value in gets | set(cr.POST_ROUTES) | {"/dev/picar-board"}, node.value
    server = cr.Server("http://x", None, client=httpx.Client(transport=httpx.MockTransport(
        lambda r: httpx.Response(200, json={}))))
    with pytest.raises(ValueError):
        server.post("/safety/tilt/clear")
    with pytest.raises(ValueError):
        server.post("/sim/battery")


def test_c2_a_whole_block_calls_only_those_routes_as_brain(tmp_path):
    drv, stub, clock, asked, log = make(tmp_path)
    doc = cr.load_conditions()
    conds = cr.select(doc["blocks"]["B2"], None)
    cr.run_block(drv, "B2", conds, once=True)
    assert {p for _, p, _ in stub.posts} <= {"/wheels", "/action", "/stop"}
    assert set(stub.gets) <= {"/health", "/odometry", "/wheels", "/battery", "/scan", "/body"}
    assert drv.s.headers["x-driver"] == "brain"


# ---------- C5: every run bounded ----------

@pytest.mark.parametrize("ctype", ["stop", "drift", "edge", "short"])
def test_c5_with_the_odometry_frozen_the_cap_ends_it(tmp_path, ctype):
    drv, stub, clock, *_ = make(tmp_path, freeze_odo=True)
    c = cond(ctype, v=0.2)
    r = drive(drv, c)
    (_, dist, nominal) = drv._wheels_target(c)
    cap = 1.2 * nominal + 1.0
    assert r["outcome"] == "cap"
    assert r["t_stop_sent"] - r["t_start"] == pytest.approx(cap, abs=cr.TICK_S + 0.01)
    assert stub.cmd == (0.0, 0.0)


def test_c5_a_pivot_whose_wheel_angle_never_grows_is_capped(tmp_path):
    drv, stub, clock, *_ = make(tmp_path, same_wheels=True)
    c = cond("pivot", w=2.5, angle_deg=90)
    r = drive(drv, c)
    nominal = math.radians(90) * cr.TRACK_M / (2 * 2.5 * cr.WHEEL_RADIUS_M)
    assert r["outcome"] == "cap"
    assert r["t_stop_sent"] - r["t_start"] == pytest.approx(1.2 * nominal + 1.0, abs=0.06)


def test_runs_end_by_their_rule(tmp_path):
    drv, stub, clock, *_ = make(tmp_path)
    r = drive(drv, cond("stop", v=0.3))
    assert r["outcome"] == "done" and r["at_stop"]["odo_m"] == pytest.approx(1.0, abs=0.003)
    r = drive(drv, cond("pivot", w=5.0, angle_deg=90))
    assert r["outcome"] == "done" and r["stop_rule"] == "wheel_angle"
    assert abs(r["wheel_angle_deg"]) == pytest.approx(90, abs=0.5)
    r = drive(drv, cond("edge", v=0.1, reverse=True))
    assert r["outcome"] == "done" and r["setpoint_rad_s"][0] < 0
    assert r["travel_m"] == pytest.approx(0.60, abs=0.003)
    r = drive(drv, cond("press", speed=50, travel_m=0.30))
    # The stub ends a verb on the simulated clock, a tick (1.5 cm) late at worst.
    assert r["outcome"] == "done" and r["travel_m"] == pytest.approx(0.30, abs=0.016)


def test_on_stock_a_pivot_stops_by_time(tmp_path):
    drv, stub, clock, *_ = make(tmp_path, fork=False)
    r = drive(drv, cond("pivot", w=2.5, angle_deg=45))
    nominal = math.radians(45) * cr.TRACK_M / (2 * 0.1)
    assert r["stop_rule"] == "time" and r["outcome"] == "done"
    assert r["t_stop_sent"] - r["t_start"] == pytest.approx(nominal, abs=cr.TICK_S + 0.01)


# ---------- C8: the hold abort; Ctrl-C ----------

@pytest.mark.parametrize("ctype,v", [("stop", 0.1), ("edge", 0.3), ("drift", 0.2)])
def test_c8_held_wheels_end_the_run_within_1_2_s_of_the_hold(tmp_path, ctype, v):
    drv, stub, clock, *_ = make(tmp_path, freeze_wheels_after=0.4)
    r = drive(drv, cond(ctype, v=v))
    assert r["outcome"] == "held"
    hold_start = stub.moving_since + 0.4
    assert r["t_stop_sent"] - hold_start <= 1.2
    # Under 25 % of the asked travel over 1.0 s: the earliest is 0.75 s held.
    assert r["t_stop_sent"] - hold_start >= cr.HOLD_S * (1 - cr.HOLD_RATIO) - cr.TICK_S


def test_c8_a_pivot_held_is_held(tmp_path):
    drv, stub, clock, *_ = make(tmp_path, freeze_wheels_after=0.2)
    r = drive(drv, cond("pivot", w=2.5, angle_deg=180))
    assert r["outcome"] == "held"


def test_c8_ctrl_c_sends_the_stop_and_logs_the_run(tmp_path):
    drv, stub, clock, *_ = make(tmp_path)
    real = drv.sleep
    def sleep(dt):
        real(dt)
        if stub.since_motion() is not None and stub.since_motion() > 0.5:
            raise KeyboardInterrupt
    drv.sleep = sleep
    with pytest.raises(KeyboardInterrupt):
        drive(drv, cond("stop", v=0.3))
    assert stub.posts[-1][1] == "/stop" and stub.cmd == (0.0, 0.0)
    last = rows(drv.log, "run")[-1]
    assert last["outcome"] == "interrupted" and last["t_stop_sent"]


def test_c8_main_on_ctrl_c_stops_and_exits_130(tmp_path, monkeypatch):
    posted = []

    def boom(*a, **k):
        raise KeyboardInterrupt

    class S(cr.Server):
        def __init__(self, *a, **k):
            pass

        def stop(self):
            posted.append("/stop")

    monkeypatch.setattr(cr, "Server", S)
    monkeypatch.setattr(cr.Driver, "session", boom)
    assert cr.main(["--block", "B1", "--out", str(tmp_path)]) == 130
    assert posted == ["/stop"]
    assert rows(type("L", (), {"path": str(tmp_path / "B1.jsonl")}))[-1]["type"] == "interrupted"


# ---------- C9: what the vet did is kept ----------

def test_c9_every_answer_is_kept_and_a_slowed_run_flagged(tmp_path):
    drv, stub, clock, *_ = make(tmp_path, clamp=0.5)
    r = drive(drv, cond("stop", v=0.3))
    assert r["slowed"] and "slowed" in r["flag"]
    posts = [p for p in stub.posts if p[1] == "/wheels"]
    assert len(r["answers"]) == len(posts) >= 5
    assert all(a["applied"]["left_rad_s"] == pytest.approx(3.75) and a["clamped"] for a in r["answers"])
    assert len([x for x in rows(drv.log, "post") if x["run"] == r["run"]]) == len(posts)


def test_c9_an_unslowed_run_is_not_flagged(tmp_path):
    drv, stub, clock, *_ = make(tmp_path)
    r = drive(drv, cond("stop", v=0.3))
    assert not r["slowed"] and "flag" not in r


def test_a_veto_ends_the_run_stopped_short(tmp_path):
    drv, stub, clock, *_ = make(tmp_path, veto_after=0.5)
    r = drive(drv, cond("edge", v=0.1))
    assert r["outcome"] == "stopped_short" and "corridor" in r["detail"]


# ---------- C10: record mode's abort ----------

@pytest.mark.parametrize("ctype", ["edge", "stop", "press"])
def test_c10_the_third_would_be_trip_in_a_run_stops_it(tmp_path, ctype):
    drv, stub, clock, *_ = make(tmp_path, record=True, would_every=0.6)
    c = cond(ctype, v=0.05) if ctype != "press" else cond("press", speed=5, duration_s=3.0)
    r = drive(drv, c)
    assert r["outcome"] == "would_trip_abort"
    assert r["last_would_trip"]["would_trip"] >= 3
    stop_t = r["t_stop_sent"] - stub.moving_since
    assert 3 * 0.6 <= stop_t <= 3 * 0.6 + cr.HEALTH_PERIOD_S + cr.TICK_S + 0.01
    assert stub.posts[-1][1] == "/stop"


def test_c10_off_record_mode_would_be_trips_are_not_read(tmp_path):
    drv, stub, clock, *_ = make(tmp_path, record=False, would_every=0.1)
    r = drive(drv, cond("edge", v=0.1))
    assert r["outcome"] == "done" and r["would_trips_start"] is None


# ---------- C3's driver half: a person's stop; a trip ----------

def test_a_person_stop_ends_the_run_and_waits_for_yes(tmp_path):
    drv, stub, clock, asked, log = make(tmp_path, answers=("no", "", "yes"),
                                        refuse_after=(0.5, "person_stop"))
    c = cond("stop", v=0.1)
    out = cr.run_block(drv, "T", [c])
    assert out[0]["outcome"] == "person_stop"
    assert sum("Type yes" in a for a in asked) == 3       # "no" and "" re-asked
    resumes = [i for i, p in enumerate(stub.posts) if p[1] == "/autonomy/resume"]
    assert len(resumes) == 1
    stops = [p for p in stub.posts if p[1] == "/stop"]
    assert stops and stub.posts.index(stops[0]) < resumes[0]


def marked(stub, monkeypatch):
    """3.399.R: the stub counts persons' Stops, as robot/server.py does."""
    stub.stops, health, post = 1, stub.health, stub.post

    def with_mark():
        return {**health(), "stop_mark": {"run": "r1", "count": stub.stops}}

    def checked(path, body):
        if path == "/autonomy/resume" and stub.latch:
            if (body or {}).get("mark") != {"run": "r1", "count": stub.stops}:
                return {"resumed": False, "refused": "stopped_since" if body else "no_mark"}
        return post(path, body)
    monkeypatch.setattr(stub, "health", with_mark)
    monkeypatch.setattr(stub, "post", checked)


def test_a_stop_pressed_during_the_question_is_not_lifted(tmp_path, monkeypatch):
    """3.399.R A7: the first yes answers for the Stop before it, not for this one."""
    drv, stub, clock, asked, log = make(tmp_path)
    marked(stub, monkeypatch)
    stub.latch = {"by": "twin-dpad"}
    latched_at, seq = [], ["yes", "yes"]

    def ask(prompt):
        latched_at.append(stub.latch)
        if len(latched_at) == 1:
            stub.stops += 1                         # pressed while the question is up
        return seq.pop(0)
    drv.ask = ask
    assert drv.wait_person_stop() is True
    assert len(latched_at) == 2, "one yes lifted a Stop pressed after its question"
    assert latched_at[1] == {"by": "twin-dpad"} and stub.latch is None


@pytest.mark.parametrize("lost", ["the health read", "the resume"])
def test_a_yes_with_no_answer_from_the_server_asks_again(tmp_path, monkeypatch, lost):
    drv, stub, clock, asked, log = make(tmp_path, answers=("yes", "yes"))
    marked(stub, monkeypatch)
    stub.latch = {"by": "twin-dpad"}
    name = "get" if lost == "the health read" else "post"
    real, calls = getattr(drv.s, name), []

    def once(path, *a, **kw):
        calls.append(path)
        return None if len(calls) == 1 else real(path, *a, **kw)
    monkeypatch.setattr(drv.s, name, once)
    assert drv.wait_person_stop() is True
    assert len(asked) == 2 and stub.latch is None


def test_a_person_stop_then_q_ends_the_block_without_a_resume(tmp_path):
    drv, stub, clock, asked, log = make(tmp_path, answers=("q",), refuse_after=(0.5, "person_stop"))
    out = cr.run_block(drv, "T", [cond("stop", v=0.1)])
    assert out[-1]["outcome"] == "person_stop"
    assert "/autonomy/resume" not in [p[1] for p in stub.posts]


def test_a_trip_waits_for_clear_and_never_clears_it(tmp_path):
    drv, stub, clock, asked, log = make(tmp_path, tilt_after=0.6)
    done = {}

    def clear_later():
        while not stub.trips:
            time.sleep(0.001)
        time.sleep(0.05)
        stub.tilt_state = "watching"
        done["cleared"] = True

    th = threading.Thread(target=clear_later, daemon=True)
    th.start()
    out = cr.run_block(drv, "T", [cond("edge", v=0.1)])
    th.join(2)
    assert out[0]["outcome"] == "tripped" and done.get("cleared")
    assert all(p[1] != "/safety/tilt/clear" for p in stub.posts)


# ---------- the gate ----------

@pytest.mark.parametrize("opts,why", [({"frame_log": False}, "no frame log"),
                                      ({"battery": 11.0}, "under the floor"),
                                      ({"latch": True}, "person_stop latched")])
def test_the_gate_refuses(tmp_path, opts, why):
    drv, *_ = make(tmp_path, **opts)
    assert why in drv.gate()


def test_the_gate_passes_a_ready_robot(tmp_path):
    drv, *_ = make(tmp_path)
    assert drv.gate() is None


def test_rehearsal_flags_are_refused_off_the_fakes(tmp_path, monkeypatch):
    clock = Clock()
    stub = Stub(clock, sim_map=None)
    client = httpx.Client(transport=httpx.MockTransport(stub.handler), base_url="http://stub")
    real = cr.Server("http://stub", None, client=client)
    monkeypatch.setattr(cr, "Server", lambda url, secret: real)
    for flag in ("--auto", "--return", "--once", "--first-run"):
        assert cr.main(["--block", "B1", flag, "--out", str(tmp_path)]) == 2
    assert stub.posts == []


def test_the_fifteen_percent_warning_offers_a_rerun(tmp_path):
    drv, stub, clock, asked, log = make(tmp_path, auto=False,
                                        answers=[""] * 5 + ["y"] + [""] * 5)
    c = cond("stop", v=0.3)
    vals = iter([0.02, 0.05, 0.02, 0.05, 0.02])
    real = drv._numbers

    def numbers(r, s0, cc):
        real(r, s0, cc)
        if r["kind"] == "run" and r["attempt"] == 1:
            r["wheel_stop_m"] = next(vals)
    drv._numbers = numbers
    drv.sleep = clock.sleep
    out = cr.run_block(drv, "T", [cr.Condition("T", "X", "stop", c.params, 5, "lane", c.label)])
    cvs = rows(log, "cv")
    assert cvs[0]["cv"] > 0.15
    assert [r["attempt"] for r in out] == [1] * 5 + [2] * 5


# ---------- from the reviews ----------

def test_a_non_2xx_answer_is_a_refusal_not_a_success(tmp_path):
    clock = Clock()
    stub = Stub(clock)

    def handler(request):
        if request.method == "POST" and request.url.path == "/wheels":
            stub.posts.append((clock.t, "/wheels", None))
            return httpx.Response(401, json={"detail": "bad secret"})
        return stub.handler(request)

    client = httpx.Client(transport=httpx.MockTransport(handler), base_url="http://stub")
    drv = cr.Driver(cr.Server("http://stub", "x", client=client), cr.RunLog(str(tmp_path / "l.jsonl")),
                    cr.load_conditions()["meta"], auto=True, ask=lambda p: "q", say=lambda m: None,
                    sleep=clock.sleep, clock=clock)
    drv.session("T", {})
    r = drive(drv, cond("stop", v=0.3))
    assert r["outcome"] == "refused:http_401" and r["detail"] == "bad secret"
    assert len([p for p in stub.posts if p[1] == "/wheels"]) == 1


def test_run_ids_are_unique_across_a_redo_and_a_restarted_block(tmp_path):
    drv, stub, clock, asked, log = make(tmp_path, auto=False,
                                        answers=["", "yes", "y", "", ""],
                                        refuse_after=(0.5, "person_stop"))
    c = cond("stop", v=0.1)
    real = stub.post

    def once(path, body):          # the person's stop on the first run only
        out = real(path, body)
        if out.get("reason") == "person_stop":
            stub.refuse_after = None
        return out
    stub.post = once
    out = cr.run_block(drv, "T", [c])
    assert [r["outcome"] for r in out] == ["person_stop", "done"]
    assert out[0]["run"] != out[1]["run"] and out[0]["name"] == out[1]["name"]
    again = cr.run_block(drv, "T", [c], once=True)          # the same block into the same file
    assert again[0]["run"] not in {r["run"] for r in out}


def test_the_cv_row_is_written_when_the_last_run_is_skipped(tmp_path):
    drv, stub, clock, asked, log = make(tmp_path, auto=False, answers=[""] * 5 + ["s"])
    c = cond("stop", v=0.3)
    cr.run_block(drv, "T", [cr.Condition("T", "X", "stop", c.params, 6, "lane", c.label)])
    cvs = rows(log, "cv")
    assert len(cvs) == 1 and cvs[0]["n"] == 5      # (the stub stops dead: no spread to compute)
    assert rows(log, "skipped")[0]["why"] == "the user"


def test_a_run_skipped_at_the_gate_is_logged(tmp_path):
    drv, stub, clock, asked, log = make(tmp_path, auto=False, battery=11.0, answers=["", "s"])
    cr.run_block(drv, "T", [cond("stop", v=0.3)])
    sk = rows(log, "skipped")
    assert len(sk) == 1 and "under the floor" in sk[0]["why"]


def test_a_pivots_stop_odometry_is_not_carried_forward():
    hist = [cr.Sample(0.0, 0.5, 0.0, 0.0, 0.0), cr.Sample(0.1, 0.5, 0.0, -0.5, 0.5)]
    out = cr.at_send(hist, 0.14)
    assert out["odo_m"] == pytest.approx(0.5)
    assert out["pos_rad"][1] - 0.5 == pytest.approx(0.2, abs=1e-9)


def test_the_stop_rule_times_the_crossing_by_each_readings_answer():
    s0 = cr.Sample(0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
    a = cr.Sample(1.0, 0.90, 0.0, 0.0, 0.0, t_odo=1.0, t_wh=1.0)
    b = cr.Sample(1.05, 0.98, 0.0, 0.0, 0.0, t_odo=1.10, t_wh=1.12)   # answered late
    # 0.8 m/s over the answers (1.0 to 1.10, not the polls' 1.0 to 1.05):
    # the crossing at 1.125, waited for from now.
    done, wait = cr.reached("stop", s0, [s0, a, b], 1.0, now=1.12)
    assert done and wait == pytest.approx(0.005)
    done, wait = cr.reached("stop", s0, [s0, a, b], 1.0, now=1.20)
    assert done and wait == 0.0                     # never negative
    assert cr.reached("stop", s0, [s0, a, b], 1.2, now=1.12) == (False, 0.0)
    # A pivot: positions timed by /wheels.
    p1 = cr.Sample(1.0, 0, 0, -1.0, 1.0, t_odo=1.0, t_wh=1.0)
    p2 = cr.Sample(1.05, 0, 0, -1.1, 1.1, t_odo=1.06, t_wh=1.10)
    angle = lambda s: (s.pos_r - s.pos_l) * cr.WHEEL_RADIUS_M / cr.TRACK_M
    target = angle(p2) + (angle(p2) - angle(p1)) / 0.10 * 0.04     # 0.04 s past p2's answer
    done, wait = cr.reached("pivot", s0, [s0, p1, p2], target, now=1.11)
    assert done and wait == pytest.approx(0.03)
    # No answer times (an old caller): the poll's own time.
    q1, q2 = cr.Sample(1.0, 0.9, 0, 0, 0), cr.Sample(1.1, 0.95, 0, 0, 0)
    assert cr.reached("stop", s0, [s0, q1, q2], 1.0, now=1.1) == (False, 0.0)


def test_at_send_carries_each_reading_from_its_answer():
    a = cr.Sample(1.0, 0.0, 0.0, 0.0, 0.0, t_odo=1.0, t_wh=1.0)
    b = cr.Sample(1.1, 0.1, 0.0, 2.5, 2.5, t_odo=1.12, t_wh=1.14)
    out = cr.at_send([a, b], 1.20)
    assert out["odo_m"] == pytest.approx(0.1 + 0.1 / 0.14 * 0.08, abs=1e-4)
    assert out["pos_rad"][0] == pytest.approx(2.5 + 2.5 / 0.14 * 0.06, abs=1e-3)   # speeds to 0.1 mm/s


# ---------- 3.401: the pivot's coast allowance ----------

# The fake's measured median coast, 3.401's before arm (the section file):
# the rest less the board at the stop's send, over w 5's commanded rate.
FAKE_COAST_S = 0.0017


def test_3401_the_coast_is_one_figure_in_config_and_the_boards_is_unset():
    coast = cr.load_conditions()["meta"]["pivot_coast_s"]
    assert coast == {"fake": FAKE_COAST_S, "board": None}


def test_3401_a_pivot_aims_its_lead_short_and_a_straight_run_takes_none():
    s0 = cr.Sample(0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
    p1 = cr.Sample(1.0, 0, 0, -1.0, 1.0, t_odo=1.0, t_wh=1.0)
    p2 = cr.Sample(1.05, 0, 0, -1.1, 1.1, t_odo=1.05, t_wh=1.05)
    angle = lambda s: (s.pos_r - s.pos_l) * cr.WHEEL_RADIUS_M / cr.TRACK_M
    rate = (angle(p2) - angle(p1)) / 0.05
    target = angle(p2) + rate * 0.09                   # 0.09 s past p2: not inside the tick
    assert cr.reached("pivot", s0, [s0, p1, p2], target, now=1.05) == (False, 0.0)
    # 0.06 s of lead puts the aim 0.03 s past p2: done, with that wait.
    done, wait = cr.reached("pivot", s0, [s0, p1, p2], target, now=1.05, lead=rate * 0.06)
    assert done and wait == pytest.approx(0.03)
    # A lead past the aim's reading: done at once.
    assert cr.reached("pivot", s0, [s0, p1, p2], target, now=1.05,
                      lead=target - angle(p2) + 1e-6) == (True, 0.0)
    with pytest.raises(ValueError):
        cr.reached("pivot", s0, [s0, p1, p2], target, lead=target)
    with pytest.raises(ValueError):
        cr.reached("pivot", s0, [s0, p1, p2], target, lead=-0.01)
    q1, q2 = cr.Sample(1.0, 0.9, 0, 0, 0), cr.Sample(1.1, 0.95, 0, 0, 0)
    with pytest.raises(ValueError):
        cr.reached("stop", s0, [s0, q1, q2], 1.0, lead=0.01)


def test_3401_the_lead_is_the_coast_at_the_commanded_pivot_rate():
    c = cond("pivot", w=5.0, angle_deg=90)
    (_, w), angle, nominal = cr.Driver._wheels_target(None, c)
    rate = 2 * w * cr.WHEEL_RADIUS_M / cr.TRACK_M         # rad/s of wheel angle
    assert cr.pivot_lead(0.002, angle, nominal) == pytest.approx(0.002 * rate)
    assert cr.pivot_lead(None, angle, nominal) == 0.0
    assert cr.pivot_lead(0.0, angle, nominal) == 0.0


def test_3401_the_fakes_figure_only_on_the_fake_board():
    meta = {"pivot_coast_s": {"fake": 0.002, "board": None}}
    fake = {"mode": "hardware", "sim_map": "scaled_house"}
    assert cr.pivot_coast(meta, fake) == (0.002, "fake")
    assert cr.pivot_coast(meta, {"mode": "hardware", "sim_map": None}) == (None, "board")
    assert cr.pivot_coast({}, fake) == (None, "fake")
    both = {"pivot_coast_s": {"fake": 0.002, "board": 0.011}}
    assert cr.pivot_coast(both, {"mode": "hardware"}) == (0.011, "board")
    # Bodies neither figure was measured on, and an unread /health: no allowance,
    # even once the board's figure is set (3.401.A's second code review).
    for mode in ("sim", "mujoco", "teleop"):
        for house in ("scaled_house", None):
            assert cr.pivot_coast(both, {"mode": mode, "sim_map": house}) == (None, mode)
    assert cr.pivot_coast(both, {}) == (None, "unknown")
    assert cr.pivot_coast(both, None) == (None, "unknown")
    assert cr.pivot_coast(both, {"sim_map": "scaled_house"}) == (None, "unknown")


@pytest.mark.parametrize("sim_map,source", [("scaled_house", "fake"), (None, "board")])
def test_3401_a_driven_pivot_records_its_lead_and_stops_by_it(tmp_path, sim_map, source):
    drv, stub, clock, *_ = make(tmp_path, sim_map=sim_map)
    drv.meta = dict(drv.meta, pivot_coast_s={"fake": 0.02, "board": None})
    r = drive(drv, cond("pivot", w=5.0, angle_deg=90))
    assert r["outcome"] == "done" and r["pivot_coast_source"] == source
    rate_deg = math.degrees(2 * 5.0 * cr.WHEEL_RADIUS_M / cr.TRACK_M)
    lead = 0.02 * rate_deg if source == "fake" else 0.0
    assert r["pivot_coast_s"] == (0.02 if source == "fake" else None)
    assert r["pivot_lead_deg"] == pytest.approx(lead, abs=1e-3)
    # The stub has no coast: the wheels rest where the rule aimed.
    assert abs(r["wheel_angle_deg"]) == pytest.approx(90 - lead, abs=0.3)


def test_3401_a_pivot_whose_health_went_unread_takes_no_lead_and_is_flagged(tmp_path):
    drv, stub, *_ = make(tmp_path, sim_map=None)
    drv.meta = dict(drv.meta, pivot_coast_s={"fake": 0.02, "board": 0.02})
    real = stub.health
    calls = []

    def health():
        calls.append(1)
        if len(calls) == 1:            # drive()'s own read at the run's start
            raise httpx.ReadTimeout("slow")
        return real()

    stub.health = health
    r = drive(drv, cond("pivot", w=5.0, angle_deg=90))
    assert r["outcome"] == "done" and r["pivot_coast_source"] == "unknown"
    assert r["pivot_lead_deg"] == 0.0 and "health unread" in r["flag"]


def test_3401_stock_pivots_by_time_take_no_lead(tmp_path):
    drv, *_ = make(tmp_path, fork=False)
    drv.meta = dict(drv.meta, pivot_coast_s={"fake": 0.02, "board": 0.02})
    r = drive(drv, cond("pivot", w=2.5, angle_deg=45))
    assert r["stop_rule"] == "time" and "pivot_lead_deg" not in r


def test_3401_a_lead_not_under_the_target_is_refused_before_the_wheels_turn(tmp_path):
    drv, stub, *_ = make(tmp_path)
    drv.meta = dict(drv.meta, pivot_coast_s={"fake": 0.1, "board": None})
    r = drive(drv, cond("pivot", w=5.0, angle_deg=10))       # 10 deg takes 0.075 s
    assert r["outcome"] == "refused:coast"
    assert not [p for p in stub.posts if p[1] == "/wheels"]


@pytest.mark.parametrize("bad", ["{fake: 0.5, board: null}", "{fake: -0.001}", "{fake: true}",
                                 "{fake: '0.002'}", "{fake: 0.002, rover: 0.01}", "0.002"])
def test_3401_a_bad_coast_is_refused_at_load(tmp_path, bad):
    with open(cr.CONDITIONS) as f:
        text = f.read()
    path = tmp_path / "conditions.yaml"
    path.write_text(text.replace("version: 1\n", f"version: 1\npivot_coast_s: {bad}\n", 1)
                    if "pivot_coast_s:" not in text else
                    "\n".join(f"pivot_coast_s: {bad}" if ln.startswith("pivot_coast_s:") else ln
                              for ln in text.split("\n")))
    with pytest.raises(ValueError, match="pivot_coast_s"):
        cr.load_conditions(str(path))


def test_the_firmware_is_read_per_run_from_frames_read(tmp_path):
    drv, stub, clock, *_ = make(tmp_path, fork=False)
    assert drv.fork is False
    stub.fork = True
    r = drive(drv, cond("pivot", w=2.5, angle_deg=45))
    assert r["fork_firmware"] is True and r["stop_rule"] == "wheel_angle"


def test_a_press_condition_with_speed_zero_is_refused_at_load(tmp_path):
    bad = tmp_path / "c.yaml"
    bad.write_text("version: 1\nblocks:\n  B: {station: x, conditions: "
                   "[{id: D, type: press, speed: 0, travel_m: 0.3, runs: 1}]}\n")
    with pytest.raises(ValueError, match="speed"):
        cr.load_conditions(str(bad))


def test_an_unreadable_applied_ends_the_run_refused(tmp_path):
    drv, stub, clock, *_ = make(tmp_path)
    real = stub.post
    stub.post = lambda path, body: ({"executed": True, "applied": {"left": 1}} if path == "/wheels"
                                    else real(path, body))
    r = drive(drv, cond("stop", v=0.3))
    assert r["outcome"] == "refused:bad_applied" and stub.posts[-1][1] == "/stop"


def test_a_stop_that_fails_is_retried_then_flagged(tmp_path):
    drv, stub, clock, *_ = make(tmp_path)
    real = stub.post
    fails = {"n": 2}

    def post(path, body):
        if path == "/stop" and fails["n"]:
            fails["n"] -= 1
            return {"executed": False, "reason": "http_error"}
        return real(path, body)
    stub.post = post
    r = drive(drv, cond("stop", v=0.3))
    assert r["stop_tries"] == 3 and not r.get("stop_failed")
    fails["n"] = 9
    r = drive(drv, cond("stop", v=0.3))
    assert r["stop_failed"] and "never got through" in r["flag"]


def test_ctrl_c_in_the_rest_wait_marks_the_run_interrupted(tmp_path):
    drv, stub, clock, *_ = make(tmp_path)
    real = drv._rest

    def rest(run, hist):
        raise KeyboardInterrupt
    drv._rest = rest
    with pytest.raises(KeyboardInterrupt):
        drive(drv, cond("stop", v=0.3))
    last = rows(drv.log, "run")[-1]
    assert last["outcome"] == "interrupted" and last["detail"] == "during the rest wait"
    drv._rest = real


def test_under_auto_a_trip_never_cleared_ends_the_block(tmp_path):
    drv, stub, clock, asked, log = make(tmp_path, tilt_after=0.6)
    out = cr.run_block(drv, "T", [cr.Condition("T", "X", "edge", {"v": 0.1}, 3, "lane", "X 0.10")])
    assert [r["outcome"] for r in out] == ["tripped"]
    assert rows(log, "block_end")[-1]["why"] == "the tilt guard never cleared"


# ---------- the fakes ----------

def _stack(**kw):
    from tests.manual_contact_runs_3331 import FakeStack
    return FakeStack(**kw)


@pytest.fixture(scope="module")
def lane(tmp_path_factory):
    st = _stack(run_dir=str(tmp_path_factory.mktemp("lane")))
    yield st
    st.close()


def fake_driver(stack, tmp_path, name, answers=None, **kw):
    log = cr.RunLog(str(tmp_path / f"{name}.jsonl"))
    meta = cr.load_conditions()["meta"]
    ask = answers or (lambda p: "yes")
    drv = cr.Driver(stack.server(), log, meta, auto=True, rehearse_return=True, ask=ask,
                    say=lambda m: None, **kw)
    drv.session(name, {"test": True})
    return drv, log


def pick(block, label, heldout=None):
    doc = cr.load_conditions()
    for c in cr.select(doc["blocks"][block], heldout):
        if c.label == label:
            return c
    raise KeyError(label)


@pytest.mark.timing
def test_c1_a_run_of_every_type_runs_to_its_end_on_the_fork(lane, tmp_path):
    drv, log = fake_driver(lane, tmp_path, "c1")
    assert drv.fork is True
    conds = [pick("B1", "D1 HW 0.30"), pick("B1", "D3 HW 0.20 2.00m"), pick("B2", "D2 HW 90deg w5"),
             pick("B2", "D6s HW P 0.10 0.05m"), pick("B2", "D6 HW P s50"),
             pick("B5", "D4 EDGE-M 30deg 0.30"), pick("B6", "C5 EDGE-R 0deg 0.20 rev", "S")]
    out = cr.run_block(drv, "C1", conds, once=True)
    runs = [r for r in out if r["kind"] == "run"]
    assert [r["outcome"] for r in runs] == ["done"] * len(conds), [(r["name"], r["outcome"], r["detail"]) for r in runs]
    by = {r["condition"]: r for r in runs}
    assert by["D1 HW 0.30"]["at_stop"]["odo_m"] == pytest.approx(1.0, abs=0.02)
    assert abs(by["D2 HW 90deg w5"]["wheel_angle_deg"]) >= 89.0
    assert by["D6 HW P s50"]["travel_m"] == pytest.approx(0.30, abs=0.03)
    assert by["D6s HW P 0.10 0.05m"]["travel_m"] == pytest.approx(0.05, abs=0.01)
    assert by["C5 EDGE-R 0deg 0.20 rev"]["setpoint_rad_s"][0] < 0
    assert not any(r.get("slowed") for r in runs)


def test_c3_a_person_stop_latches_the_driver_out_3_of_3(lane, tmp_path):
    for k in range(3):
        typed = threading.Event()
        prompts = []

        def ask(p):
            prompts.append(p)
            typed.wait(20)
            return "yes"

        drv, log = fake_driver(lane, tmp_path, f"c3-{k}", answers=ask)
        c = pick("B1", "D1 HW 0.10")
        box = {}
        th = threading.Thread(target=lambda: box.update(out=cr.run_block(drv, "C3", [c], once=True)),
                              daemon=True)
        th.start()
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and not any(
                x.get("type") == "poll" and (x.get("odo_m") or 0) > 0 for x in _safe_rows(log)):
            time.sleep(0.05)
        time.sleep(0.8)
        lane.post("/stop", driver="twin-dpad")
        while time.monotonic() < deadline and not prompts:
            time.sleep(0.05)
        assert prompts and "Type yes" in prompts[0]
        # While it waits, the server refuses the brain (the 3.84 latch).
        refused = lane.post("/wheels", driver="brain", body={"left_rad_s": 2.5, "right_rad_s": 2.5})
        assert refused["executed"] is False and refused["reason"] == "person_stop"
        resumed = [x for x in _safe_rows(log) if x.get("type") == "resume"]
        assert not resumed
        typed.set()
        th.join(30)
        run = box["out"][0]
        print(f"C3 run {k}: {run['outcome']}; the brain's post refused: {refused['reason']}")
        assert run["outcome"] == "person_stop", run
        assert [x for x in _safe_rows(log) if x.get("type") == "resume"][0]["answer"]["resumed"]


def _safe_rows(log):
    try:
        with open(log.path) as f:
            return [json.loads(line) for line in f if line.strip()]
    except (OSError, ValueError):
        return []


@pytest.mark.timing
def test_c6_the_run_log_finds_the_runs_frames(lane, tmp_path):
    drv, log = fake_driver(lane, tmp_path, "c6")
    r = cr.run_block(drv, "C6", [pick("B1", "D1 HW 0.20")], once=True)[0]
    for key in ("name", "condition", "battery_at_rest", "t_start", "t_onset", "t_stop_sent", "t_rest"):
        assert r.get(key) is not None, key
    assert r["t_start"] < r["t_onset"] < r["t_stop_sent"] < r["t_rest"]
    frames = lane.frame_rows()
    inside = [f for f in frames if r["t_start"] <= f["mono"] <= r["t_rest"]]
    tx = [f for f in inside if f["dir"] == "tx" and (f.get("cmd") or {}).get("T") == 1]
    rx = [f for f in inside if f["dir"] == "rx" and f.get("frame")]
    assert len(rx) >= 0.8 * 20 * (r["t_rest"] - r["t_start"])
    assert any(f["cmd"]["L"] > 0 for f in tx)
    # The stop's zero is the first zero command after the stop was sent.
    zero = [f for f in frames if f["dir"] == "tx" and (f.get("cmd") or {}).get("T") == 1
            and f["cmd"]["L"] == 0 and f["cmd"]["R"] == 0 and f["mono"] >= r["t_stop_sent"]]
    assert zero and zero[0]["mono"] - r["t_stop_sent"] < 0.2


@pytest.mark.timing
def test_c1_on_stock_pivots_stop_by_time(tmp_path):
    with _stack(run_dir=str(tmp_path / "stock"), firmware="stock") as st:
        drv, log = fake_driver(st, tmp_path, "stock")
        assert drv.fork is False
        out = cr.run_block(drv, "S", [pick("B2", "D2 HW 45deg w2.5"), pick("B1", "D1 HW 0.50")],
                           once=True)
        runs = [r for r in out if r["kind"] == "run"]
        assert [r["outcome"] for r in runs] == ["done", "done"]
        assert runs[0]["stop_rule"] == "time"
        nominal = math.radians(45) * cr.TRACK_M / (2 * 0.1)
        assert runs[0]["t_stop_sent"] - runs[0]["t_start"] == pytest.approx(nominal, abs=0.1)


@pytest.fixture(scope="module")
def low_step(tmp_path_factory):
    # complex_house_hazards' start turned 9.5 degrees clockwise puts the low
    # object at cell (7, 31) about 1.3 m ahead; `inf`: a step that never yields.
    # No floor band, as on the day (no `--with-kit`: no OAK-D): with it, the
    # band's 20 cm stop and the step's contact race (1 of 3 vetoed, 12-05).
    st = _stack(run_dir=str(tmp_path_factory.mktemp("low")), sim_map="complex_house_hazards",
                SIM_LOW_STEP="inf", SIM_START_TURN_DEG="9.5", SIM_FLOOR_BAND="0")
    yield st
    st.close()


@pytest.mark.timing
def test_c8_the_hold_abort_on_the_fakes_low_step_3_of_3(low_step, tmp_path):
    drv, log = fake_driver(low_step, tmp_path, "c8")
    c = cr.Condition("C8", "L", "drift", {"v": 0.1, "distance_m": 2.2}, 3, "lane", "low step 0.10")
    out = cr.run_block(drv, "C8", [c])
    runs = [r for r in out if r["kind"] == "run"]
    assert [r["outcome"] for r in runs] == ["held"] * 3, [(r["outcome"], r["detail"]) for r in runs]
    for r in runs:
        start = hold_start(log, r)
        assert start is not None
        print(f"C8 hold start to stop sent: {r['t_stop_sent'] - start:.3f} s ({r['detail']})")
        assert r["t_stop_sent"] - start <= 1.2, (r["t_stop_sent"] - start)


def hold_start(log, run):
    """The first poll from which the measured speed stays under 25 % of the
    applied setpoint up to the stop."""
    polls = [x for x in _safe_rows(log) if x.get("type") == "poll" and x.get("run") == run["run"]
             and x.get("pos_rad") and x["t"] <= run["t_stop_sent"]]
    answers = run["answers"]

    def setpoint(t):
        a = [x for x in answers if x["t"] <= t and x.get("applied")]
        return abs(a[-1]["applied"]["left_rad_s"]) if a else None

    start = None
    for p, q in zip(polls, polls[1:]):
        sp = setpoint(q["t"])
        speed = abs(q["pos_rad"][0] - p["pos_rad"][0]) / (q["t"] - p["t"])
        if sp and speed < cr.HOLD_RATIO * sp:
            start = start or q["t"]
        else:
            start = None
    return start


@pytest.mark.timing
def test_c4_a_killed_driver_stops_the_wheels_within_1_2_s_3_of_3(tmp_path):
    with _stack(run_dir=str(tmp_path / "kill")) as st:
        for k in range(3):
            out = tmp_path / f"kill{k}"
            p = subprocess.Popen([sys.executable, "-m", "tools.rover.contact_runs", "--block", "B1",
                                  "--only", "D1 HW 0.10", "--auto", "--once", "--out", str(out),
                                  "--url", st.url], cwd=REPO_ROOT, env=st.driver_env(),
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            log = type("L", (), {"path": str(out / "B1.jsonl")})
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline and len(
                    [x for x in _safe_rows(log) if x.get("type") == "post"]) < 8:
                time.sleep(0.05)
            p.send_signal(signal.SIGKILL)
            p.wait(5)
            time.sleep(2.0)
            last_post = max(x["t"] for x in _safe_rows(log) if x.get("type") == "post")
            frames = st.frame_rows()
            zero = [f["mono"] for f in frames if f["dir"] == "tx" and (f.get("cmd") or {}).get("T") == 1
                    and f["cmd"]["L"] == 0 and f["cmd"]["R"] == 0 and f["mono"] > last_post]
            assert zero, "no zero command after the driver died"
            assert zero[0] - last_post <= 1.2, zero[0] - last_post
            # The board's own speeds read zero by then too.
            still = []
            for f in frames:
                if f["dir"] == "rx" and f.get("frame") and f["mono"] > zero[0]:
                    fr = json.loads(f["raw"])
                    if abs(fr.get("L", 0)) < 1e-3 and abs(fr.get("R", 0)) < 1e-3:
                        still.append(f["mono"])
                        break
            print(f"C4 last post to zero command {zero[0] - last_post:.3f} s, "
                  f"to the board's zero speeds {still[0] - last_post:.3f} s" if still else "C4: no still frame")
            assert still and still[0] - last_post <= 1.2
            # Killed mid-run: no summary row; its polls and posts remain.
            assert not [x for x in _safe_rows(log) if x.get("type") == "run"]


def _ctrl_c_on_the_fakes(tmp_path, preexec_fn=None):
    with _stack(run_dir=str(tmp_path / "int")) as st:
        out = tmp_path / "int-run"
        p = subprocess.Popen([sys.executable, "-m", "tools.rover.contact_runs", "--block", "B1",
                              "--only", "D1 HW 0.10", "--auto", "--once", "--out", str(out),
                              "--url", st.url], cwd=REPO_ROOT, env=st.driver_env(),
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             preexec_fn=preexec_fn)
        log = type("L", (), {"path": str(out / "B1.jsonl")})
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and len(
                [x for x in _safe_rows(log) if x.get("type") == "post"]) < 8:
            time.sleep(0.05)
        t_int = time.monotonic()
        p.send_signal(signal.SIGINT)
        assert p.wait(10) == 130
        rows_ = _safe_rows(log)
        run = [x for x in rows_ if x.get("type") == "run"][-1]
        assert run["outcome"] == "interrupted" and run["stop_answer"]["executed"] is True
        assert rows_[-1]["type"] == "interrupted"
        zero = [f["mono"] for f in st.frame_rows() if f["dir"] == "tx" and (f.get("cmd") or {}).get("T") == 1
                and f["cmd"]["L"] == 0 and f["cmd"]["R"] == 0 and f["mono"] > t_int]
        print(f"C8 Ctrl-C to the zero command: {zero[0] - t_int:.3f} s")
        assert zero and zero[0] - t_int < 0.3


@pytest.mark.timing
def test_c8_ctrl_c_sends_the_stop_before_the_driver_exits_on_the_fakes(tmp_path):
    _ctrl_c_on_the_fakes(tmp_path)


@pytest.mark.timing
def test_c8_ctrl_c_still_stops_a_driver_started_with_sigint_ignored_3393(tmp_path):
    # A `nohup ... &` job hands its children SIGINT as SIG_IGN, and Python then
    # installs no KeyboardInterrupt handler (3.393). The driver must restore it.
    _ctrl_c_on_the_fakes(tmp_path, preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_IGN))
