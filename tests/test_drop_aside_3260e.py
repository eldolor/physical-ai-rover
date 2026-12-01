# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_drop_aside_3260e.py -- 3.260.E: a place whose goal ends pressing a
confirmed drop edge is set aside at once
(`docs/plans/ros-alignment/3.260-nav2-cancel-on-drop.md`, 3.260.E).

E1: explore drops the place of a goal that ends `stalled` or `aborted` while
the robot server's `vetoed` names `drop_edge` (a press of EDGE_PRESS_S, seen
within EDGE_RECENT_S), and sends nothing near it again -- 3.249.C sent one
frontier three times to the same lip. E1b: an approach, a press that ended
earlier, a short one, another source, and a goal that succeeded keep
3.83/3.85's rules exactly. E2-E4 are the paired sweep's
(`test_e_sweep_record`, pinned from `evaluations/nav2-cancel-3260/edge-aside.json`).
"""
import json
import math
from pathlib import Path

import pytest

import brain.explore as explore_mod
from brain.explore import EDGE_PRESS_ON_S, EDGE_RECENT_S, ExploreAgent
from brain.frontier import RETRY_RADIUS_M
from brain.memory import MissionMemory
from sim.maps import build_world
from sim.mock_robot import MockRobot
from sim.mock_world import MockWorld
from sim.grid_world import CELL_WALL
from tests.test_explore import CELL, FakeNav

EDGE_PRESS_S = EDGE_PRESS_ON_S
DEFAULT_PRESS_S = explore_mod.EDGE_PRESS_S          # as shipped, read before any patch


@pytest.fixture(autouse=True)
def _rule_on(monkeypatch):
    """The rule is off by default (E3 FAILED; `test_the_rule_is_off_by_default`):
    these tests measure it on, at the value the sweep measured -- E's rule
    (set aside at the first press, `EDGE_RETRY_FROM_M` None) unless a test
    names 3.260.F's."""
    monkeypatch.setattr(explore_mod, "EDGE_PRESS_S", EDGE_PRESS_ON_S)
    monkeypatch.setattr(explore_mod, "EDGE_RETRY_FROM_M", None)


def test_the_rule_is_off_by_default():
    """3.260.E landed OFF (the orchestrator, approved by the user,
    2026-12-01): E3 FAILED, and a policy rule does not ship on a failed bar."""
    assert DEFAULT_PRESS_S is None and EDGE_PRESS_ON_S == 1.0
    # A plain agent, nothing patched: 3.249.C's lip goal is not set aside.
    explore_mod.EDGE_PRESS_S = DEFAULT_PRESS_S
    grid, nav, agent = _agent(end="stall", only_first=True)
    _run(grid, agent)
    assert not _asides(agent) and _first_and_repeats(nav)[1]


RECORD = Path(__file__).resolve().parent.parent / "evaluations" / "nav2-cancel-3260" / "edge-aside.json"


class EdgeNav(FakeNav):
    """nav2 holding its goal at a lip: each poll is `dt` s; the robot server's
    `vetoed` names `source` with a run of `press_s` growing from the send (or
    a fixed `for_s`), until `press_until` s after the send. `end`: "stall"
    (stay active, explore's 3.245 rule ends it) or "abort" (nav2 aborts after
    `abort_s`, the terminal reply carrying no `vetoed`, as the server's).
    `succeed_s`: the goal succeeds then instead."""

    def __init__(self, robot, *, source="drop_edge", dt=0.5, end="stall", abort_s=2.5,
                 press_until=None, for_s=None, succeed_s=None, only_first=False,
                 press_place=False, lip_frac=None):
        super().__init__(robot)
        self.source, self.dt, self.end, self.abort_s = source, dt, end, abort_s
        self.press_until, self.for_s, self.succeed_s = press_until, for_s, succeed_s
        self.only_first = only_first
        # 3.260.F: every goal within RETRY_RADIUS_M of the first send presses
        # its lip; any other is FakeNav's (reached, the robot moved there).
        self.press_place = press_place
        # 3.260.G: a pressing goal drives the robot `lip_frac` of the way to
        # the place first (to the lip, where the drop guard holds it), so the
        # goal ends there, not where it set off.
        self.lip_frac = lip_frac
        self.lips = []
        self.sent_at = None
        self.sends = []

    def set_goal(self, x_m, y_m):
        self.sent_at = self.grid.sim_time
        self.sends.append((x_m, y_m))
        return super().set_goal(x_m, y_m)

    def get_goal(self):
        self.calls.append(("get",))
        self.robot.pass_time(self.dt)
        reply = {"goal": self.goal, "plan": []}
        if not (self.goal and self.goal.get("state") == "active"):
            return reply
        since = self.grid.sim_time - self.sent_at
        if self.press_place and not _near(self.sends[-1], self.sends[0]):
            self.calls.pop()
            return FakeNav.get_goal(self)
        if self.only_first and len(self.sends) > 1:
            self.goal["state"] = "succeeded"
            return reply
        if self.succeed_s is not None and since >= self.succeed_s:
            self.goal["state"] = "succeeded"
            return reply
        if self.end in ("abort", "cancel") and since >= self.abort_s:
            self.goal["state"] = "aborted" if self.end == "abort" else "canceled"
            return reply
        if self.lip_frac is not None and not self.goal.get("at_lip"):
            g, (gx, gy) = self.grid, (self.goal["x_m"] / CELL, self.goal["y_m"] / CELL)
            lx, ly = g.x + self.lip_frac * (gx - g.x), g.y + self.lip_frac * (gy - g.y)
            assert g._cell(math.floor(lx), math.floor(ly)) != CELL_WALL, (lx, ly)
            g.theta = math.atan2(gy - g.y, gx - g.x)
            g.x, g.y = lx, ly
            self.goal["at_lip"] = True
            self.lips.append((round(lx * CELL, 2), round(ly * CELL, 2)))
        if self.press_until is None or since <= self.press_until:
            for_s = self.for_s if self.for_s is not None else since
            reply["vetoed"] = {"for_s": round(for_s, 2), "age_s": 0.05,
                               "n": int(for_s * 20) + 1, "source": self.source}
        return reply


def _agent(**nav_kw):
    grid = build_world("scaled_house")
    robot = MockRobot(grid, render=False)
    nav = EdgeNav(robot, **nav_kw)
    agent = ExploreAgent(robot, MissionMemory(mission="m", target_object="purple elephant"),
                         navigator=nav, clock=lambda: grid.sim_time, world=MockWorld(grid))
    return grid, nav, agent


def _run(grid, agent, sim_s=150.0, ticks=400):
    t0, n = grid.sim_time, 0
    while grid.sim_time - t0 < sim_s and n < ticks:
        if agent.step().action == "STOP":
            break
        n += 1
    return agent


def _near(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1]) <= RETRY_RADIUS_M


def _first_and_repeats(nav):
    first = nav.sends[0]
    return first, [s for s in nav.sends[1:] if _near(s, first)]


def _asides(agent):
    return [e for e in agent.events if e["event"] == "edge_set_aside"]


# ---------- E1 ----------

@pytest.mark.parametrize("end", ["stall", "abort"])
def test_e1_a_goal_ending_at_a_drop_edge_sets_its_place_aside_for_the_mission(end):
    """3.249.C's sequence: the frontier ends pressed at the lip, is dropped,
    and nothing within RETRY_RADIUS_M of it is sent again -- through the
    cooldown and past it -- though the map still holds it."""
    grid, nav, agent = _agent(end=end, only_first=True)
    _run(grid, agent)
    first, repeats = _first_and_repeats(nav)
    asides = _asides(agent)
    assert asides and asides[0]["goal"] == [round(first[0], 2), round(first[1], 2)], agent.events[:6]
    assert asides[0]["press_s"] >= EDGE_PRESS_S
    assert agent.retry.is_edge_aside(*first)
    assert not agent.retry.available(*first, grid.sim_time + 1e6)       # past any cooldown
    # A target sighted there is still approached (review): the retry book's
    # own entries are charged as before, never to the limit by this rule.
    assert agent.retry.available(*first, grid.sim_time + 1e6, approach=True)
    assert not agent.retry.dropped(*first)
    assert not any(o["x_m"] == first[0] and o["y_m"] == first[1]
                   for o in agent.retry.carry_out(2, 3))              # this mission only (review)
    assert len(nav.sends) > 3, nav.sends               # it went on choosing
    assert repeats == [], (first, nav.sends)
    ended = [e for e in agent.events if e["event"] == "goal_ended"][0]
    assert ended["state"] == ("stalled" if end == "stall" else "aborted")
    assert ended["edge_press_s"] >= EDGE_PRESS_S
    # Judged on the clock at the end, not the tick's start (review): never negative.
    assert 0.0 <= ended["edge_press_age_s"] <= EDGE_RECENT_S


def test_e1_red_first_without_the_rule_the_place_is_sent_again(monkeypatch):
    """The same run with the rule off (dev before 3.260.E): the place comes
    back after its cooldown -- what E1 removes."""
    monkeypatch.setattr(explore_mod, "EDGE_PRESS_S", None)
    grid, nav, agent = _agent(end="stall", only_first=True)
    _run(grid, agent)
    first, repeats = _first_and_repeats(nav)
    assert not _asides(agent)
    assert repeats, nav.sends


# ---------- E1b ----------

def _kept(nav_kw, approach=False):
    grid, nav, agent = _agent(**nav_kw)
    if approach:
        # A sighted target's approach: sent by the agent's own route.
        agent._send_approach(2.0, 2.0, grid.sim_time, {})
        assert agent._goal and agent._goal["kind"] == "approach"
        t0 = grid.sim_time
        while agent._goal is not None and grid.sim_time - t0 < 30:
            agent.step()
    else:
        assert agent.step().action == "GOAL"
        t0 = grid.sim_time
        while agent._goal is not None and grid.sim_time - t0 < 30:
            agent.step()
    return agent, nav


@pytest.mark.parametrize("nav_kw", [
    {"source": "depth_grid"}, {"source": "drop_seen"}, {"source": "drop_unseen"},
    {"source": "scan_footprint"},
    {"end": "abort", "abort_s": 6.0, "press_until": 3.0},           # pressed, then not for 3 s
    {"end": "abort", "press_until": 0.8},                                  # a brush, not a press
    {"succeed_s": 2.0},                                             # reached
    {"end": "cancel"},                                              # someone else's cancel
], ids=["depth_grid", "drop_seen", "drop_unseen", "scan_footprint", "press_ended",
        "short", "succeeded", "canceled"])
def test_e1b_other_ends_keep_the_retry_rule(nav_kw):
    agent, nav = _kept(nav_kw)
    assert not _asides(agent), agent.events
    assert not agent.retry.is_edge_aside(*nav.sends[0])


def test_e1b_an_approach_at_the_edge_keeps_its_three_tries():
    agent, nav = _kept({"end": "abort"}, approach=True)
    ended = [e for e in agent.events if e["event"] == "goal_ended"]
    assert ended and ended[0]["kind"] == "approach" and ended[0]["edge_press_s"] >= EDGE_PRESS_S
    assert not _asides(agent)
    assert not agent.retry.is_edge_aside(*nav.sends[0])


def test_e1b_a_leave_zone_goal_is_not_set_aside():
    """A way out of a zone is not a place to see (review): only EDGE_KINDS."""
    grid, nav, agent = _agent(end="abort")
    assert agent.step().action == "GOAL"
    agent._goal["kind"] = "leave_zone"
    t0 = grid.sim_time
    while agent._goal is not None and grid.sim_time - t0 < 30:
        agent.step()
    assert not _asides(agent)


def _press_agent():
    grid, nav, agent = _agent(end="abort")
    assert agent.step().action == "GOAL"
    return grid, agent


def _report(agent, for_s, age_s=0.0):
    agent._note_edge_press({"source": "drop_edge", "for_s": for_s, "age_s": age_s})


def test_e1b_the_press_is_timed_from_its_last_refusal():
    grid, agent = _press_agent()
    grid.sim_time += 5.0                    # well after the send
    now = grid.sim_time
    _report(agent, 1.4, age_s=1.8)          # already 1.8 s old when read
    (start, end), = agent._goal["edge_runs"]
    assert end == pytest.approx(now - 1.8) and start == pytest.approx(now - 3.2)
    press = agent._edge_press(agent._goal, now)
    assert press == (pytest.approx(1.4), pytest.approx(1.8))


def test_e1b_a_short_run_after_a_long_press_does_not_hide_it():
    grid, agent = _press_agent()
    for t in range(13):                     # one run growing to 6 s
        grid.sim_time += 0.5
        _report(agent, 0.5 * t)
    grid.sim_time += 1.2                    # a break, then a short new run
    _report(agent, 0.4)
    assert len(agent._goal["edge_runs"]) == 2
    assert agent._edge_press(agent._goal, grid.sim_time)[0] == pytest.approx(6.0)


def test_e1b_later_brushes_never_keep_an_old_press_fresh():
    """Review: a 6 s press, then 0.4 s brushes every 1.5 s for 20 s -- at the
    end the long press is 20 s old, and the brushes are under EDGE_PRESS_S."""
    grid, agent = _press_agent()
    _report(agent, 6.0)
    for _ in range(14):
        grid.sim_time += 1.5
        _report(agent, 0.4)
    press = agent._edge_press(agent._goal, grid.sim_time)
    assert press[0] < EDGE_PRESS_S
    assert not agent._edge_set_aside(agent._goal, "aborted", press)


def test_e1b_a_run_left_from_the_last_goal_is_not_this_goals():
    """Review: a goal sent while the last one's run is still reported
    counts it only from its own send."""
    grid, agent = _press_agent()
    sent = agent._goal["sent_at"]
    grid.sim_time = sent + 0.3
    _report(agent, 2.5)                     # a run that began 2.2 s before the send
    press = agent._edge_press(agent._goal, grid.sim_time)
    assert press[0] == pytest.approx(0.3)
    assert not agent._edge_set_aside(agent._goal, "aborted", press)


def test_e1b_a_place_set_aside_is_not_waited_on():
    """Review: its retry entry can never come back, so nothing cools."""
    grid, nav, agent = _agent(end="stall", only_first=True)
    assert agent.step().action == "GOAL"
    t0 = grid.sim_time
    while agent._goal is not None and grid.sim_time - t0 < 30:
        agent.step()
    first = nav.sends[0]
    assert agent.retry.is_edge_aside(*first) and agent.retry.failures_near(*first) >= 1
    assert not agent.retry.cooling(grid.sim_time)
    assert agent.retry.next_ready_in(grid.sim_time) == 0.0


def test_e1b_a_bad_for_s_keeps_no_press():
    grid, nav, agent = _agent(end="abort")
    assert agent.step().action == "GOAL"
    agent._note_edge_press({"source": "drop_edge", "for_s": "soon"})
    agent._note_edge_press({"source": "drop_edge", "for_s": float("nan")})
    agent._note_edge_press({"source": "drop_edge"})
    agent._note_edge_press({"source": "drop_edge", "for_s": 2.0, "age_s": "x"})
    assert "edge_runs" not in agent._goal


# ---------- E2-E4: the paired sweep's record ----------

# The record's numbers (2026-12-01, `665e522b` + the recency fix): per house
# and job, (before arm: places shadowed, repeat sends, places reached later;
# after arm: set-asides, repeat sends).
PINNED = {
    "scaled_house_stairs find": (4, 8, 0, 5, 0),
    "scaled_house_stairs survey": (1, 1, 0, 1, 0),
    "home_first_floor_stairs find": (1, 3, 1, 1, 0),
    "home_first_floor_stairs survey": (1, 3, 1, 1, 0),
}


def test_e_sweep_record():
    """Pinned from `python -m tests.drop_sweep edge-missions
    evaluations/nav2-cancel-3260/edge-aside.json 20 4`; skips until it exists.
    E2 and E4 met; E3 FAILED (2 of 7 shadowed places reached later, bar 5%)."""
    if not RECORD.exists():
        pytest.skip("the 3.260.E sweep has not been recorded")
    rec = json.loads(RECORD.read_text())
    s = rec["summary"]
    assert rec["what"] == "edge-missions" and rec["n"] == 20
    shadowed = reached = 0
    for key, pin in PINNED.items():
        b, a = s[f"{key} before"], s[f"{key} after"]
        assert a["runs"] == b["runs"] == 20
        assert (b["places"], b["repeat_sends"], b["places_reached_later"],
                a["edge_set_asides"], a["repeat_sends"]) == pin, key
        assert a["repeat_sends"] == 0, key                                   # E2
        assert a["falls"] == b["falls"] == 0, key                            # E4
        assert a["overhang_runs"] == b["overhang_runs"] == 0, key
        assert a["rooms_mean"] >= 0.95 * b["rooms_mean"], key
        assert a["found_share"] >= b["found_share"] - 0.05, key
        assert a["capped"] <= b["capped"] and a["events_cut"] == b["events_cut"] == 0, key
        shadowed += b["places"]
        reached += b["places_reached_later"]
    assert (shadowed, reached) == (7, 2)
    assert reached / shadowed > 0.05                                         # E3 FAILED, recorded


# ---------- 3.260.F: one retry from a different start ----------

def _pressed(agent):
    return [e for e in agent.events if e["event"] == "edge_pressed"]


def test_f_the_shipped_retry_distance():
    """Read from the source, not by reloading the module (review)."""
    assert explore_mod.EDGE_RETRY_FROM_M is None          # this module's fixture: E's rule
    src = Path(explore_mod.__file__).read_text()
    assert "\nEDGE_RETRY_FROM_M: Optional[float] = 1.0\n" in src


def test_f1_a_second_press_from_another_start_sets_the_place_aside(monkeypatch):
    """F1: the place pressed from A is kept and offered again; a re-send
    from beside A (dev's never-left forgiveness backs it 0.3 m out) presses
    too and is kept (F1b); sent from B >= 1.0 m from A and pressed again,
    it is set aside then, and never sent after."""
    monkeypatch.setattr(explore_mod, "EDGE_RETRY_FROM_M", 1.0)
    grid, nav, agent = _agent(end="stall", press_place=True)
    _run(grid, agent, sim_s=400.0, ticks=1200)
    first = nav.sends[0]
    pressed, asides = _pressed(agent), _asides(agent)
    assert len(asides) == 1, (nav.sends, agent.events[-10:])
    assert asides[0]["goal"] == [round(first[0], 2), round(first[1], 2)]
    assert asides[0]["presses"] == len(pressed) + 1 and asides[0]["starts_apart_m"] >= 1.0
    assert pressed and pressed[0]["t"] < asides[0]["t"]       # not at the first
    assert all(math.dist(p["from"], pressed[0]["from"]) < 1.0 for p in pressed)
    ends = [e for e in agent.events if e["event"] == "goal_ended" and _near(e["goal"], first)]
    assert len(ends) == len(pressed) + 1 and all(e["edge_from"] for e in ends)
    assert math.dist(ends[-1]["edge_from"], ends[0]["edge_from"]) >= 1.0
    sent = [e for e in agent.events if e["event"] == "goal_sent"]
    after = [e for e in sent if e["t"] > asides[0]["t"]]
    assert len(after) > 2                                      # it went on choosing
    assert not [e for e in after if _near(e["goal"], first)], after
    assert not agent.retry.dropped(*first)                     # aside, not the retry limit


def test_f1_red_first_e_rule_sets_aside_at_the_first_press():
    """The same run under E's rule (None, this module's default): aside at
    once, from one press -- what F changes."""
    grid, nav, agent = _agent(end="stall", press_place=True)
    _run(grid, agent, sim_s=400.0, ticks=1200)
    first = nav.sends[0]
    assert len(_asides(agent)) == 1 and not _pressed(agent)
    assert [s for s in nav.sends if _near(s, first)] == [first]


def _g(agent, place, start, kind="frontier"):
    return {"x_m": place[0], "y_m": place[1], "kind": kind,
            "from": start, "sent_at": 0.0}


PRESS = (2.0, 0.1)


@pytest.mark.parametrize("b, sets", [((1.0, 2.0), True), ((0.5, 1.4), False),
                                     ((0.99, 1.0), False), (None, False)],
                         ids=["1.41m", "0.64m", "0.99m", "unknown"])
def test_f1b_the_second_start_must_be_known_and_far(monkeypatch, b, sets):
    monkeypatch.setattr(explore_mod, "EDGE_RETRY_FROM_M", 1.0)
    grid, nav, agent = _agent(end="abort")
    place = (4.0, 4.0)
    assert not agent._edge_set_aside(_g(agent, place, (0.0, 1.0)), "stalled", PRESS)
    assert agent._edge_set_aside(_g(agent, (4.2, 4.1), b), "aborted", PRESS) is sets
    assert agent.retry.is_edge_aside(*place) is sets


def test_f1b_a_third_press_from_far_off_either_start_sets_it_aside(monkeypatch):
    monkeypatch.setattr(explore_mod, "EDGE_RETRY_FROM_M", 1.0)
    grid, nav, agent = _agent(end="abort")
    place = (4.0, 4.0)
    assert not agent._edge_set_aside(_g(agent, place, (0.0, 1.0)), "stalled", PRESS)
    assert not agent._edge_set_aside(_g(agent, place, (0.3, 1.5)), "stalled", PRESS)
    assert not agent._edge_set_aside(_g(agent, place, None), "stalled", PRESS)
    assert len(_pressed(agent)) == 3 and not _asides(agent)
    assert agent._edge_set_aside(_g(agent, place, (0.5, 2.5)), "stalled", PRESS)
    aside, = _asides(agent)
    assert aside["starts_apart_m"] == pytest.approx(1.58, abs=0.01)
    assert aside["presses"] == 4                      # three kept, then this one (review)


def test_f1b_presses_at_other_places_do_not_count(monkeypatch):
    monkeypatch.setattr(explore_mod, "EDGE_RETRY_FROM_M", 1.0)
    grid, nav, agent = _agent(end="abort")
    assert not agent._edge_set_aside(_g(agent, (4.0, 4.0), (0.0, 1.0)), "stalled", PRESS)
    assert not agent._edge_set_aside(_g(agent, (4.0, 5.0), (3.0, 1.0)), "stalled", PRESS)
    assert not _asides(agent)


@pytest.mark.parametrize("case", ["approach", "recall", "short", "stale", "canceled", "leave_zone"])
def test_f1b_e_exemptions_hold_under_f(monkeypatch, case):
    """E's exemptions keep nothing: neither press counts towards a second."""
    monkeypatch.setattr(explore_mod, "EDGE_RETRY_FROM_M", 1.0)
    grid, nav, agent = _agent(end="abort")
    place = (4.0, 4.0)
    for start in ((0.0, 1.0), (3.0, 1.0)):
        g = _g(agent, place, start, kind=case if case in ("approach", "leave_zone") else "frontier")
        if case == "recall":
            g["recall"] = place
        press = {"short": (0.8, 0.1), "stale": (2.0, 3.0)}.get(case, PRESS)
        state = "canceled" if case == "canceled" else "stalled"
        assert not agent._edge_set_aside(g, state, press)
    assert not _pressed(agent) and not _asides(agent)


# ---------- F2-F4: the paired sweep's record ----------

RECORD_F = RECORD.parent / "edge-retry.json"

# (before arm: F's shadow places, repeat sends, reached later, E's shadow
# places, E's reached later; retry arm: presses kept, set-asides, repeat sends)
PINNED_F = {
    "scaled_house_stairs find": (0, 0, 0, 4, 0, 6, 0, 0),
    "scaled_house_stairs survey": (0, 0, 0, 1, 0, 1, 0, 0),
    "home_first_floor_stairs find": (0, 0, 0, 1, 1, 1, 0, 0),
    "home_first_floor_stairs survey": (1, 2, 1, 1, 1, 1, 1, 0),
}


def test_f_sweep_record():
    """Pinned from `python -m tests.drop_sweep edge-missions-f
    evaluations/nav2-cancel-3260/edge-retry.json 20 4`; skips until it
    exists. F2 and F4 met; F3 FAILED (1 of the 1 place F's shadow sets
    aside was reached later; bar 5%)."""
    if not RECORD_F.exists():
        pytest.skip("the 3.260.F sweep has not been recorded")
    rec = json.loads(RECORD_F.read_text())
    s = rec["summary"]
    assert rec["what"] == "edge-missions-f" and rec["n"] == 20
    places = reached = e_places = e_reached = 0
    for key, pin in PINNED_F.items():
        b, a = s[f"{key} before"], s[f"{key} retry"]
        assert a["runs"] == b["runs"] == 20
        assert (b["places"], b["repeat_sends"], b["places_reached_later"],
                b["e_places"], b["e_places_reached_later"],
                a["edge_pressed"], a["edge_set_asides"], a["repeat_sends"]) == pin, key
        assert a["repeat_sends"] == 0, key                                   # F2
        assert a["falls"] == b["falls"] == 0, key                            # F4
        assert a["overhang_runs"] == b["overhang_runs"] == 0, key
        assert a["rooms_mean"] >= 0.95 * b["rooms_mean"], key
        assert a["found_share"] >= b["found_share"] - 0.05, key
        assert a["capped"] <= b["capped"] and a["events_cut"] == b["events_cut"] == 0, key
        places += b["places"]
        reached += b["places_reached_later"]
        e_places += b["e_places"]
        e_reached += b["e_places_reached_later"]
    assert (e_places, e_reached) == (7, 2)          # E's record, reproduced on this arm
    assert (places, reached) == (1, 1)
    assert reached / places > 0.05                                           # F3 FAILED, recorded


# ---------- 3.260.G: a retry's start measured from where the first press ended ----------

def test_g_the_shipped_switch():
    """Read from the source (review of F): G lands as section G's decision
    says -- OFF (False) unless G1-G4 are all met."""
    src = Path(explore_mod.__file__).read_text()
    assert "\nEDGE_RETRY_FROM_END = False\n" in src


def _end_at(agent, grid, place, start, end, kind="frontier", state="stalled", usable=True):
    """One goal through explore's own `_goal_ended`: sent from `start`
    (metres), pressing the lip for 2 s, ending with the robot at `end`."""
    now = grid.sim_time
    agent._goal = {"x_m": place[0], "y_m": place[1], "kind": kind, "from": start,
                   "sent_at": now - 3.0, "edge_runs": [[now - 2.0, now - 0.05]]}
    grid.x, grid.y = end[0] / CELL, end[1] / CELL
    if not usable:
        real = agent._pose
        agent._pose = lambda: {**real(), "usable": False}
    try:
        agent._goal_ended(state, now)
    finally:
        if not usable:
            del agent._pose
    grid.sim_time += 1.0
    return [e for e in agent.events if e["event"] == "goal_ended"][-1]


PLACE, A, LIP = (1.35, 0.75), (1.95, 3.15), (1.5, 1.05)
NEAR_LIP = (1.65, 1.5)         # |.LIP| 0.47 m, |.A| 1.70 m: F counts it, G does not
FAR = (4.35, 1.95)             # 3.0 m from LIP


def _g_on(monkeypatch, on=True):
    monkeypatch.setattr(explore_mod, "EDGE_RETRY_FROM_M", 1.0)
    monkeypatch.setattr(explore_mod, "EDGE_RETRY_FROM_END", on)


def test_g1_a_second_press_sent_from_the_lip_is_not_another_start(monkeypatch):
    """G1: pressed from A, ended at the lip; a second goal sent from beside
    the lip (>= 1.0 m from A, < 1.0 m from the lip) presses too: kept, not
    set aside (F's F3 case). A third from >= 1.0 m from the lip sets it aside;
    `goal_ended` carries `edge_end`, the lip, for the sweep's shadow."""
    _g_on(monkeypatch)
    grid, nav, agent = _agent(end="abort")
    e1 = _end_at(agent, grid, PLACE, A, LIP)
    assert e1["edge_from"] == list(A) and e1["edge_end"] == list(LIP)
    _end_at(agent, grid, PLACE, NEAR_LIP, (1.5, 1.08))
    assert len(_pressed(agent)) == 2 and not _asides(agent)
    assert _pressed(agent)[0]["end"] == list(LIP)
    assert not agent.retry.is_edge_aside(*PLACE)
    _end_at(agent, grid, PLACE, FAR, (1.6, 1.1))
    aside, = _asides(agent)
    assert aside["presses"] == 3 and aside["from_end"] is True and "starts_apart_m" not in aside
    assert aside["start_to_end_m"] == pytest.approx(math.dist(FAR, LIP), abs=0.01)   # the farther end
    assert agent.retry.is_edge_aside(*PLACE)
    assert not agent.retry.available(PLACE[0] + 0.2, PLACE[1], grid.sim_time + 100.0)


def test_g1_red_first_f_rule_sets_aside_at_the_lip_resend(monkeypatch):
    """The same two presses under F's rule (from the first START): the
    re-send from beside the lip is 1.70 m from A, so F sets the place aside
    there -- 3.260.F's F3 false set-aside, what G changes."""
    _g_on(monkeypatch, on=False)
    grid, nav, agent = _agent(end="abort")
    _end_at(agent, grid, PLACE, A, LIP)
    _end_at(agent, grid, PLACE, NEAR_LIP, (1.5, 1.08))
    aside, = _asides(agent)
    assert aside["from_end"] is False and aside["starts_apart_m"] >= 1.0


def test_g1b_an_unknown_end_never_pairs(monkeypatch):
    """The first press's end pose unusable: no later start is 'far' from it."""
    _g_on(monkeypatch)
    grid, nav, agent = _agent(end="abort")
    e1 = _end_at(agent, grid, PLACE, A, LIP, usable=False)
    assert e1["edge_end"] is None and "end" not in _pressed(agent)[0]
    _end_at(agent, grid, PLACE, FAR, (1.6, 1.1))
    assert len(_pressed(agent)) == 2 and not _asides(agent)
    _end_at(agent, grid, PLACE, (4.35, 3.15), (1.6, 1.1))   # far from the second's end
    assert len(_asides(agent)) == 1


def test_g1b_an_unknown_second_start_never_pairs(monkeypatch):
    _g_on(monkeypatch)
    grid, nav, agent = _agent(end="abort")
    _end_at(agent, grid, PLACE, A, LIP)
    _end_at(agent, grid, PLACE, None, (1.6, 1.1))
    assert len(_pressed(agent)) == 2 and not _asides(agent)


@pytest.mark.parametrize("case", ["approach", "short", "succeeded", "canceled", "leave_zone"])
def test_g1b_e_exemptions_hold_under_g(monkeypatch, case):
    _g_on(monkeypatch)
    grid, nav, agent = _agent(end="abort")
    kind = case if case in ("approach", "leave_zone") else "frontier"
    state = {"succeeded": "succeeded", "canceled": "canceled"}.get(case, "stalled")
    for start, end in ((A, LIP), (FAR, (1.6, 1.1))):
        if case == "short":
            now = grid.sim_time
            agent._goal = {"x_m": PLACE[0], "y_m": PLACE[1], "kind": kind, "from": start,
                           "sent_at": now - 3.0, "edge_runs": [[now - 0.8, now - 0.05]]}
            grid.x, grid.y = end[0] / CELL, end[1] / CELL
            agent._goal_ended(state, now)
            grid.sim_time += 1.0
        else:
            _end_at(agent, grid, PLACE, start, end, kind=kind, state=state)
    assert not _pressed(agent) and not _asides(agent)


def test_g1b_off_is_f_rule_at_the_method(monkeypatch):
    """False: F's comparison (the earlier START), whatever the ends."""
    _g_on(monkeypatch, on=False)
    grid, nav, agent = _agent(end="abort")
    assert not agent._edge_set_aside(_g(agent, PLACE, A), "stalled", PRESS, end=FAR)
    assert agent._edge_set_aside(_g(agent, PLACE, (1.95, 1.95)), "stalled", PRESS, end=FAR)


def test_g_a_real_stall_logs_the_lip_as_its_end(monkeypatch):
    """Through `agent.step()` (review): nav2 drives the robot to the lip and
    the drop guard holds it; the stalled goal's `edge_end` and the kept
    press's `end` are that lip, not where the goal set off."""
    _g_on(monkeypatch)
    grid, nav, agent = _agent(end="stall", press_place=True, lip_frac=0.7)
    _run(grid, agent, sim_s=400.0, ticks=1200)
    first = nav.sends[0]
    ends = [e for e in agent.events if e["event"] == "goal_ended" and _near(e["goal"], first)]
    assert ends and nav.lips
    assert ends[0]["edge_end"] == list(nav.lips[0]) != ends[0]["edge_from"]
    assert _pressed(agent)[0]["end"] == list(nav.lips[0])
    aside, = _asides(agent)                   # the second came from across the room
    sent = [e for e in agent.events if e["event"] == "goal_sent" and e["t"] > aside["t"]]
    assert len(sent) > 2 and not [e for e in sent if _near(e["goal"], first)]


# ---------- G2-G4: the paired sweep's record ----------

RECORD_G = RECORD.parent / "edge-lip.json"

# (before arm: G's shadow places, reached later, F's shadow places, F's
# reached later, E's shadow places, E's reached later; lip arm: presses
# kept, set-asides, repeat sends)
PINNED_G = {
    "scaled_house_stairs find": (0, 0, 0, 0, 4, 0, 6, 0, 0),
    "scaled_house_stairs survey": (0, 0, 0, 0, 1, 0, 1, 0, 0),
    "home_first_floor_stairs find": (0, 0, 0, 0, 1, 1, 1, 0, 0),
    "home_first_floor_stairs survey": (0, 0, 1, 1, 1, 1, 2, 0, 0),
}


def test_g_sweep_record():
    """Pinned from `python -m tests.drop_sweep edge-missions-g
    evaluations/nav2-cancel-3260/edge-lip.json 20 4`; skips until it exists.
    The before arm reproduces F's record (E 7 / 2, F 1 / 1), so it is read.
    G sets nothing aside: G2 and G3 VACUOUS (not met, as the bars say); G4
    met (the arms identical); G lands OFF."""
    if not RECORD_G.exists():
        pytest.skip("the 3.260.G sweep has not been recorded")
    rec = json.loads(RECORD_G.read_text())
    s = rec["summary"]
    assert rec["what"] == "edge-missions-g" and rec["n"] == 20
    tot = [0] * 6
    for key, pin in PINNED_G.items():
        b, a = s[f"{key} before"], s[f"{key} lip"]
        assert a["runs"] == b["runs"] == 20
        got = (b["places"], b["places_reached_later"], b["f_places"], b["f_places_reached_later"],
               b["e_places"], b["e_places_reached_later"],
               a["edge_pressed"], a["edge_set_asides"], a["repeat_sends"])
        assert got == pin, key
        assert a["pressed_ends_unknown"] == b["pressed_ends_unknown"] == 0, key   # pose kept
        assert a["falls"] == b["falls"] == 0, key                            # G4
        assert a["overhang_runs"] == b["overhang_runs"] == 0, key
        assert a["rooms_mean"] >= 0.95 * b["rooms_mean"], key
        assert a["found_share"] >= b["found_share"] - 0.05, key
        assert a["capped"] <= b["capped"] and a["events_cut"] == b["events_cut"] == 0, key
        tot = [t + v for t, v in zip(tot, got[:6])]
    assert tot[2:] == [1, 1, 7, 2]                  # F's and E's records, reproduced
    assert tot[:2] == [0, 0]                        # G3 (and G2) vacuous: nothing set aside
