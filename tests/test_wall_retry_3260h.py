# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
tests/test_wall_retry_3260h.py -- 3.260.H: a place charged to RETRY_LIMIT at a
wall press gets one retry from another start
(`docs/plans/ros-alignment/3.260-nav2-cancel-on-drop.md`, 3.260.H).

H1: a frontier place whose limit is reached by goals ending through a
`floor_band` veto stall is held, not dropped; it is offered again once, past
its cooldown, only while the robot stands WALL_RETRY_FROM_M from every
wall-press end kept there; a retry that fails drops it. H1b: any other way to
the limit, the exempt kinds, an unknown end or pose, and the switch off keep
`dev`'s drop at the limit exactly. H2-H5 are the sweeps'
(`test_h_sweep_record`).
"""
import json
from pathlib import Path

import pytest

import brain.explore as explore_mod
from brain.frontier import RETRY_COOLDOWN_S, RETRY_LIMIT, Frontier, RetryBook
from tests.test_drop_aside_3260e import _agent, _near
from tests.test_explore import CELL

PLACE = (4.35, 4.05)
# Where four wall presses ended (D6's shape: the robot never left its start).
ENDS = [(1.95, 1.35), (2.23, 1.26), (1.91, 1.42), (1.62, 1.41)]
NEAR = (1.2, 1.9)              # 0.69 m from (1.62, 1.41): not another start
FAR = (0.45, 2.55)             # >= 1.4 m from every end


def _on(monkeypatch, value=1.0):
    monkeypatch.setattr(explore_mod, "WALL_RETRY_FROM_M", value)


def _book(agent):
    """The switch as `_choose_tick` hands it to the retry book each tick."""
    agent.retry.wall_retry_m = explore_mod.WALL_RETRY_FROM_M
    return agent.retry


def _end(agent, grid, place, at, source="floor_band", state="stalled", kind="frontier",
         usable=True, recall=False, run=None):
    """One goal through explore's own `_goal_ended`: sent from `at` and
    ending there (it never left), through a veto stall naming `source`
    (None: no veto). `run`: instead, a wall run [start, end] s before the
    end (no veto stall: the navigator ended it)."""
    _book(agent)
    now = grid.sim_time
    agent._goal = {"x_m": place[0], "y_m": place[1], "kind": kind, "from": at,
                   "sent_at": now - 4.0}
    if run is not None:
        agent._goal["wall_runs"] = [[now - run[0], now - run[1], source]]
    elif source is not None:
        agent._goal["veto_source"] = source
        agent._goal["veto_why"] = f"refused 3.0 s ({source})"
    if recall:
        agent._goal["recall"] = place
    grid.x, grid.y = at[0] / CELL, at[1] / CELL
    if not usable:
        real = agent._pose
        agent._pose = lambda: {**real(), "usable": False}
    try:
        agent._goal_ended(state, now)
    finally:
        if not usable:
            del agent._pose
    grid.sim_time += 1.0


def _held_events(agent):
    return [e for e in agent.events if e["event"] == "wall_held"]


def _four(agent, grid, **kw):
    """Four presses at PLACE: the first wedge forgiven (3.38), then three
    charges -- RETRY_LIMIT."""
    assert RETRY_LIMIT == 3
    for at in ENDS:
        _end(agent, grid, PLACE, at, **kw)


def _offered(agent, here, dt):
    agent.retry.here = here
    return agent.retry.available(*PLACE, agent.clock() + dt)


# ---------- the switch ----------

def test_h_the_shipped_switch():
    """Read from the source: H lands as section H's decision says."""
    src = Path(explore_mod.__file__).read_text()
    assert "\nWALL_RETRY_FROM_M: Optional[float] = None\n" in src
    assert explore_mod.WALL_RETRY_ON_M == 1.0
    assert RetryBook().wall_retry_m is None


# ---------- H1 ----------

def test_h1_a_place_dropped_at_wall_presses_is_held_for_one_retry_from_far(monkeypatch):
    _on(monkeypatch)
    grid, nav, agent = _agent(end="abort")
    _four(agent, grid)
    held, = _held_events(agent)
    assert held["goal"] == list(PLACE) and held["ends"] == [list(e) for e in ENDS]
    r = agent.retry
    assert r.failures_near(*PLACE) == RETRY_LIMIT and r.held_at(*PLACE)
    assert not _offered(agent, NEAR, RETRY_COOLDOWN_S + 1)        # beside an earlier end
    assert not _offered(agent, FAR, 1.0)                          # still cooling
    assert _offered(agent, FAR, RETRY_COOLDOWN_S + 1)             # far, past the cooldown
    assert not _offered(agent, None, RETRY_COOLDOWN_S + 1)        # pose unusable
    assert not r.available(*PLACE, agent.clock() + 1e6, approach=True)   # an approach: dev's
    # Not waited on: the mission does not idle for a far start.
    assert not r.cooling(agent.clock() + 1.0)


def test_h1_the_retry_is_spent_on_send_and_a_second_wall_press_drops_it(monkeypatch):
    _on(monkeypatch)
    grid, nav, agent = _agent(end="abort")
    _four(agent, grid)
    grid.x, grid.y = FAR[0] / CELL, FAR[1] / CELL
    assert agent._send(*PLACE, "frontier", agent.clock())[0] == "GOAL"
    sent = [e for e in agent.events if e["event"] == "goal_sent"][-1]
    assert sent.get("wall_retry") is True
    r = agent.retry
    assert not r.held_at(*PLACE) and not _offered(agent, FAR, RETRY_COOLDOWN_S + 1)
    agent._goal = None
    _end(agent, grid, PLACE, FAR)                                 # the retry presses too
    assert len(_held_events(agent)) == 1                          # never held again
    assert not _offered(agent, (6.0, 1.0), 1e6)


def test_h1_a_retry_that_succeeds_charges_nothing(monkeypatch):
    _on(monkeypatch)
    grid, nav, agent = _agent(end="abort")
    _four(agent, grid)
    grid.x, grid.y = FAR[0] / CELL, FAR[1] / CELL
    agent._send(*PLACE, "frontier", agent.clock())
    agent._goal_ended("succeeded", agent.clock())
    assert agent.retry.failures_near(*PLACE) == RETRY_LIMIT


def test_h1_red_first_off_the_place_is_dropped_at_the_limit(monkeypatch):
    """The same presses with the switch None (`dev`): dropped, never offered."""
    _on(monkeypatch, None)
    grid, nav, agent = _agent(end="abort")
    _four(agent, grid)
    assert not _held_events(agent) and not agent.retry.wall_ends
    assert not _offered(agent, FAR, 1e6)


def _step_until_goal(agent, ticks=60):
    for _ in range(ticks):
        r = agent.step()
        if r.action == "GOAL":
            return [e for e in agent.events if e["event"] == "goal_sent"][-1]
    return None


@pytest.mark.parametrize("value", [None, 1.0], ids=["off", "on"])
def test_h1_through_agent_step_the_held_frontier_is_chosen_only_from_far(monkeypatch, value):
    """Through `agent.step()`'s own frontier choice: the held place is the
    only frontier on offer (pinned). Standing beside an earlier end, nothing
    is sent to it; from FAR, past the cooldown, it is sent once with
    `wall_retry`; after that, never. Off (`dev`), never."""
    _on(monkeypatch, value)
    grid, nav, agent = _agent(end="abort")
    _four(agent, grid)
    fake = Frontier(cells=[(14, 13)], goal=PLACE, distance_m=4.0, size_m=1.0)
    monkeypatch.setattr(agent, "_frontiers", lambda *a, **k: [fake])
    monkeypatch.setattr(agent, "_room_goal", lambda *a, **k: None)
    monkeypatch.setattr(explore_mod, "find_view_gaps", lambda *a, **k: [])
    grid.sim_time += RETRY_COOLDOWN_S + 1
    grid.x, grid.y = NEAR[0] / CELL, NEAR[1] / CELL
    sent = _step_until_goal(agent)
    assert sent is None or not _near(sent["goal"], PLACE)
    agent._goal = None
    grid.x, grid.y = FAR[0] / CELL, FAR[1] / CELL
    sent = _step_until_goal(agent)
    if value is None:
        assert sent is None or not _near(sent["goal"], PLACE)        # red first: dev drops it
        return
    assert sent is not None and _near(sent["goal"], PLACE) and sent["wall_retry"] is True
    agent._goal = None
    grid.sim_time += RETRY_COOLDOWN_S + 1
    again = _step_until_goal(agent)
    assert again is None or not _near(again["goal"], PLACE)


def test_h1_a_wall_run_live_at_an_abort_is_a_press(monkeypatch):
    """A navigator that aborts its own goal while the wall holds it (the
    sweeps' stand-in after 3 still polls): a wall run of WALL_PRESS_S, its
    last refusal within EDGE_RECENT_S of the end, counts as the veto stall's."""
    _on(monkeypatch)
    grid, nav, agent = _agent(end="abort")
    _four(agent, grid, state="aborted", run=(2.5, 0.1), source="depth_grid")
    held, = _held_events(agent)
    ended = [e for e in agent.events if e["event"] == "goal_ended"]
    assert all(e["wall_press"] == "depth_grid" for e in ended)


@pytest.mark.parametrize("run", [(0.9, 0.1), (5.0, 2.5)], ids=["short", "stale"])
def test_h1b_a_short_or_stale_wall_run_is_no_press(monkeypatch, run):
    _on(monkeypatch)
    grid, nav, agent = _agent(end="abort")
    for at in ENDS + [(1.0, 1.0)] * 2:
        _end(agent, grid, PLACE, at, state="aborted", run=run)
    assert not _held_events(agent) and not _offered(agent, FAR, 1e6)


# ---------- H1b ----------

@pytest.mark.parametrize("case", ["no_veto", "drop_edge", "approach", "recall", "leave_zone",
                                  "canceled"])
def test_h1b_other_ways_to_the_limit_drop_as_dev(monkeypatch, case):
    _on(monkeypatch)
    grid, nav, agent = _agent(end="abort")
    kw = {"no_veto": {"source": None}, "drop_edge": {"source": "drop_edge"},
          "approach": {"kind": "approach"}, "recall": {"recall": True},
          "leave_zone": {"kind": "leave_zone"}, "canceled": {"state": "canceled"}}[case]
    for at in ENDS + [(1.0, 1.0)] * 2:          # enough to reach the limit by any charge
        _end(agent, grid, PLACE, at, **kw)
    assert not _held_events(agent) and not agent.retry.held_at(*PLACE)
    assert not _offered(agent, FAR, 1e6)


def test_h1b_a_last_charge_that_is_no_wall_press_drops_it(monkeypatch):
    _on(monkeypatch)
    grid, nav, agent = _agent(end="abort")
    for at in ENDS[:3]:
        _end(agent, grid, PLACE, at)
    _end(agent, grid, PLACE, ENDS[3], source="drop_edge")
    assert agent.retry.failures_near(*PLACE) == RETRY_LIMIT
    assert not _held_events(agent) and not _offered(agent, FAR, 1e6)


def test_h1b_an_unknown_end_at_the_place_never_qualifies(monkeypatch):
    _on(monkeypatch)
    grid, nav, agent = _agent(end="abort")
    _end(agent, grid, PLACE, ENDS[0], usable=False)
    for at in ENDS[1:]:
        _end(agent, grid, PLACE, at)
    assert None in [e for _, _, e in agent.retry.wall_ends]
    assert not _offered(agent, FAR, 1e6)


def test_h1b_ends_at_another_place_do_not_count(monkeypatch):
    """A far start is judged against this place's ends only."""
    _on(monkeypatch)
    grid, nav, agent = _agent(end="abort")
    _end(agent, grid, (7.0, 1.0), FAR)          # a press at another place, ending at FAR
    _four(agent, grid)
    assert _offered(agent, FAR, RETRY_COOLDOWN_S + 1)


def test_h1b_a_place_dropped_otherwise_is_not_held_by_a_later_wall_press(monkeypatch):
    """Review: dropped at the limit by a no-veto abort, a later wall press
    there (any goal that still reaches it) does not hold it."""
    _on(monkeypatch)
    grid, nav, agent = _agent(end="abort")
    for at in ENDS:
        _end(agent, grid, PLACE, at, source=None)
    assert agent.retry.failures_near(*PLACE) == RETRY_LIMIT
    _end(agent, grid, PLACE, (1.0, 1.0))
    assert not _held_events(agent) and not _offered(agent, FAR, 1e6)


def test_h1b_a_leave_zone_goal_is_never_offered_a_held_place(monkeypatch):
    """Review: its send would not spend the hold."""
    _on(monkeypatch)
    grid, nav, agent = _agent(end="abort")
    _four(agent, grid)
    agent.retry.here = FAR
    t = agent.clock() + RETRY_COOLDOWN_S + 1
    assert agent.retry.available(*PLACE, t)
    assert not agent.retry.available(*PLACE, t, held_ok=False)


def test_h1_a_wall_run_keeps_its_own_source(monkeypatch):
    """Review: the press's source, not the last report's; two sources are
    two runs."""
    _on(monkeypatch)
    grid, nav, agent = _agent(end="abort")
    agent._goal = {"x_m": 1.0, "y_m": 1.0, "kind": "frontier", "sent_at": grid.sim_time - 5.0}
    agent._note_edge_press({"source": "floor_band", "for_s": 1.5, "age_s": 0.0})
    agent._note_edge_press({"source": "scan_footprint", "for_s": 0.2, "age_s": 0.0})
    runs = agent._goal["wall_runs"]
    assert [r[2] for r in runs] == ["floor_band", "scan_footprint"]
    assert agent._edge_press(agent._goal, grid.sim_time, "wall_runs")[2] == "floor_band"


def test_h1b_an_identity_refusal_spends_the_hold(monkeypatch):
    """Bug pass: a held place whose object was refused as not the target is
    never offered again."""
    _on(monkeypatch)
    grid, nav, agent = _agent(end="abort")
    _four(agent, grid)
    from brain.explore import REFUSED
    agent.sight_from = "perception"
    agent._last_seen, agent._approach = PLACE, None
    assert agent.retry.held_at(*PLACE)
    agent._note_refusal({"_arrival": {"state": REFUSED}})
    assert not agent.retry.held_at(*PLACE) and not _offered(agent, FAR, 1e6)


def test_h_sweep_stats_on_real_events(monkeypatch):
    """The sweeps' per-mission tally (`tests/drop_sweep.py` `wall_h_stats`)
    on events explore itself logged: the hold, the one retry and its end."""
    from tests.drop_sweep import wall_h_stats
    _on(monkeypatch)
    grid, nav, agent = _agent(end="abort")
    _four(agent, grid)
    grid.x, grid.y = FAR[0] / CELL, FAR[1] / CELL
    agent._send(*PLACE, "frontier", agent.clock())
    agent._goal_ended("succeeded", agent.clock())
    h = wall_h_stats(agent.events)
    assert (h["held"], h["retries"], h["retries_succeeded"], h["limit_sends_unspent"]) == (1, 1, 1, 0)
    assert h["sends_after_held"] == [1] and h["wall_presses"] == 4


# ---------- H2-H5: the sweeps' record ----------

RECORD = Path(__file__).resolve().parent.parent / "evaluations" / "nav2-cancel-3260"


def test_h_sweep_record():
    """Pinned from `python -m tests.drop_sweep wall-missions-h
    evaluations/nav2-cancel-3260/wall-retry-drop.json 20 4` (S-drop) and
    `python evaluations/nav2-cancel-3260/wall_retry_sweep.py C P` then
    `... judge` (S-walls); skips until they exist. H2 met; H3, H4 and H5
    FAILED; H lands OFF (section H's results)."""
    drop, walls = RECORD / "wall-retry-drop.json", RECORD / "wall-retry" / "judge.json"
    if not (drop.exists() and walls.exists()):
        pytest.skip("the 3.260.H sweeps have not been recorded")
    rec = json.loads(drop.read_text())
    assert rec["what"] == "wall-missions-h" and rec["n"] == 20
    s = rec["summary"]
    # The before arm reproduces 3.260.G's before arm (rooms, found): no drift.
    g = {"scaled_house_stairs find": (2.0, 0.55), "scaled_house_stairs survey": (2.55, 0.0),
         "home_first_floor_stairs find": (2.85, 0.45),
         "home_first_floor_stairs survey": (6.2, 0.0)}
    h4 = []
    for key, (rooms, found) in g.items():
        b, a = s[f"{key} before"], s[f"{key} retry"]
        assert (b["rooms_mean"], b["found_share"]) == (rooms, found), key
        assert a["falls"] == b["falls"] == 0 and a["overhang_runs"] == b["overhang_runs"] == 0  # H3
        assert a["limit_sends_unspent"] == 0 and a["capped"] <= b["capped"]                   # H2
        assert a["events_cut"] == b["events_cut"] == 0
        h4.append(a["rooms_mean"] >= 0.95 * b["rooms_mean"]
                  and a["found_share"] >= b["found_share"] - 0.05)
    assert s["retries_retry_arm"] == 145
    assert h4 == [True, True, True, False]          # H4 FAILED: home survey rooms 6.2 -> 5.5
    assert [s[f"{k} retry"]["goals_succeeded"] - s[f"{k} before"]["goals_succeeded"]
            for k in g] == [-1, -1, 13, 1]          # H5 FAILED: two of four fewer
    j = json.loads(walls.read_text())
    # The before arms reproduce 3.260.D's after arms (walls/3.260.D-*.json).
    assert j["C"]["coverage_mean"] == [0.569, 0.5587] and j["P"]["coverage_mean"] == [0.267, 0.2691]
    assert j["C"]["contacts"] == [30, 44] and j["P"]["contacts"] == [13, 13]
    assert j["C"]["goals_succeeded"] == [266, 265] and j["P"]["goals_succeeded"] == [0, 0]
    assert (j["C"]["H2_met"], j["C"]["H3_met"], j["C"]["H4_met"], j["C"]["H5_met"]) == (
        True, False, False, False)
    assert (j["P"]["H2_met"], j["P"]["H3_met"], j["P"]["H4_met"], j["P"]["H5_met"]) == (
        True, True, False, True)
    assert (j["C"]["retries"], j["C"]["retries_succeeded"]) == (199, 9)
    assert (j["P"]["retries"], j["P"]["retries_succeeded"]) == (115, 0)
