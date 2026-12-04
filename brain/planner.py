# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""
brain/planner.py -- 3.307 (C8 of PLAN-onboard-perception.md): the deliberation
tier. At a trigger, never every step, it chooses which region of the house to
search next, as a standing goal over explore's own candidates.

The design and its bars are `docs/plans/ros-alignment/3.307-planner-c8.md`
(A1-A9). In short:

* **Its menu is explore's pool** (`ExploreAgent._pool()`): only places the
  rules would send. It never adds a place, never moves the robot, never ends a
  search; sightings, approaches, arrival and the end of the search stay
  explore's and arrival's.
* **Its input is text** -- `MissionMemory.as_context()` plus a summary of the
  robot's own map, pose and candidates (`build_payload`) -- never a frame
  (`docs/policy/ARCHITECTURE.md`, "where to look is chosen from the map").
* **Its output is a goal** (`Goal`, verb `search`: C4 is unbuilt, so this
  module defines the one verb it needs) through a reply contract C7's route
  will carry: `{"pick": "<candidate id>" | null, "why": "..."}`. Anything
  else is an invalid reply -- no goal and a failure counted, never a guess.
* **It never blocks a tick.** A call is submitted to an executor and polled;
  the rule chooses while it is out. A per-call deadline, a consecutive-failure
  budget and a call cap (B3.2's failsafes) bound it; `close()` at the
  mission's end discards an answer in flight.

The key is `planner: off | mock` (`MODES`, `DEFAULT_MODE` off), read by
`control/brain_config.py` and built by `MissionRunner` for an explore search;
explore's hook is `ExploreAgent._planner_goal()` (3.307.B2).
`tests/planner_sweep.py` still installs one by hand: B's record.
`MockPlannerModel` is a rule over the payload alone; the cloud model and its
route (`POST /plan`) are step C and need the user's spending approval.

Imports no backend and no simulator (rule 5's spirit for `brain/`): the world
reaches it only as the dicts explore built from `WorldInterface`.
"""

from __future__ import annotations

import json
import math
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Optional

from brain.goal_policy import room_type, shipped_rooms_prior

MODES = ("off", "mock")
DEFAULT_MODE = "off"
GOAL_VERBS = ("search",)

# Triggers (A4) and why a goal ended.
MISSION_START = "mission_start"
GOAL_ACHIEVED = "goal_achieved"
GOAL_IMPOSSIBLE = "goal_impossible"
STALE = "stale"
TRIGGERS = (MISSION_START, GOAL_ACHIEVED, GOAL_IMPOSSIBLE, STALE)

# Why a call failed (A6). A stale answer -- valid, but its place has no
# candidate any more -- is not a failure: the model answered as asked.
FAIL_DEADLINE = "deadline"
FAIL_RAISED = "raised"
FAIL_INVALID = "invalid"

MAX_WHY_CHARS = 200
SIGHTINGS_KEPT = 20


@dataclass(frozen=True)
class PlannerConfig:
    """A6's budget and A4's hysteresis, in mission seconds."""
    timeout_s: float = 8.0       # per call
    max_calls: int = 12          # a mission's cost cap
    fail_budget: int = 3         # consecutive failures, then off for the mission
    min_gap_s: float = 20.0      # between calls (mission_start excepted)
    stale_s: float = 90.0        # a goal older than this is re-planned
    place_m: float = 1.5         # a candidate this near the goal's place serves it

    def __post_init__(self):
        for name in ("timeout_s", "min_gap_s", "stale_s", "place_m"):
            v = getattr(self, name)
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not v > 0 \
                    or not math.isfinite(v):
                raise ValueError(f"planner {name} must be a finite number > 0; got {v!r}")
        for name in ("max_calls", "fail_budget"):
            v = getattr(self, name)
            if isinstance(v, bool) or not isinstance(v, int) or v < 1:
                raise ValueError(f"planner {name} must be an int >= 1; got {v!r}")


@dataclass(frozen=True)
class Goal:
    """A C4-shaped goal: search the region around `place`."""
    verb: str
    candidate_id: str
    place: tuple
    why: str
    trigger: str
    issued_at: float

    def __post_init__(self):
        if self.verb not in GOAL_VERBS:
            raise ValueError(f"unknown goal verb {self.verb!r}; known: {GOAL_VERBS}")
        if self.trigger not in TRIGGERS:
            raise ValueError(f"unknown trigger {self.trigger!r}")
        if (len(self.place) != 2
                or not all(isinstance(v, (int, float)) and math.isfinite(v) for v in self.place)):
            raise ValueError(f"a goal's place is (x_m, y_m); got {self.place!r}")


# ---------- the payload: what the model is told (A3) ----------

# Every key a payload or a candidate may carry. A test pins it (criterion 8):
# nothing from a simulator's ground truth can ride along by accident.
#
# Rooms come ONLY from the robot's own map: a candidate's `room_type` from the
# map's room labels, and `rooms_entered` -- the labelled rooms the robot's
# centre has been inside (explore's `rooms_entered`). `MissionMemory`'s own
# room facts (`visited_rooms`, `searched_rooms`, a sighting's `room`) come from
# `frame["room"]`, which the simulator fills with the TRUE room under the
# robot and a real frame does not carry; they never reach the payload, and
# the context block is built from a view of memory with the map's rooms in
# their place (review of 3.307.B, 2026-12-02).
PAYLOAD_KEYS = frozenset({"call", "context", "target", "pose", "rooms_entered",
                          "sightings", "candidates"})
CANDIDATE_KEYS = frozenset({"id", "kind", "x_m", "y_m", "path_m", "size_m", "area_m2",
                            "unknown_near", "unseen_near", "failed", "reached", "room_type"})
POSE_KEYS = ("x_m", "y_m", "heading_deg")
SIGHTING_KEYS = frozenset({"object", "x_m", "y_m"})


def _r(v, nd=2):
    return None if v is None else round(float(v), nd)


def _context_memory(memory, rooms_entered):
    """A view of `memory` for `as_context()`: its mission and target, and the
    map's entered rooms as the searched ones (never the frames' rooms). A room
    goal counts as reached only if a room of its type was entered by the map
    (memory's own `room_reached` is set from `frame["room"]`: review 3)."""
    from brain.memory import MissionMemory
    view = MissionMemory(memory.mission, target_object=memory.target_object,
                         target_room=memory.target_room)
    view.searched_rooms = set(rooms_entered)     # explore marks a room entered as searched
    view.found = memory.found                    # perception's report, not the frame's room
    view.room_reached = bool(view.target_room) and any(
        room_type(r) == room_type(view.target_room) for r in rooms_entered)
    return view


def _memory_line(view) -> str:
    """MissionMemory.summary(), with the goal's status also when no room was
    entered (summary() then says only "No rooms searched yet.": review 3)."""
    text = view.summary()
    if view.searched_rooms:
        return text
    status = []
    if view.target_object:
        status.append("Found." if view.found else f"No {view.target_object} found.")
    if view.target_room:
        status.append(f"Reached {view.target_room}." if view.room_reached
                      else f"{view.target_room.capitalize()} not reached yet.")
    return " ".join([text] + status)


def _context(memory, rooms, observation: str, ids: list) -> str:
    """`as_context()` of the view, its MEMORY line carrying the goal's status."""
    view = _context_memory(memory, rooms)
    text = view.as_context(observation, ids)
    return text.replace(f"MEMORY: {view.summary()}\n", f"MEMORY: {_memory_line(view)}\n", 1)


def build_payload(call: int, memory, pose: dict, candidates: list,
                  rooms_entered=()) -> dict:
    """The model's whole input for call number `call`: the mission, the
    target, the objects perception reported and where the robot stood, the
    pose, the rooms entered by the map's labels, and the candidates (dicts with
    CANDIDATE_KEYS, ids minted by the caller). Plain JSON types only."""
    ids = [c.get("id") for c in candidates]
    for c in candidates:
        extra = set(c) - CANDIDATE_KEYS
        if extra:
            raise ValueError(f"candidate carries keys outside the contract: {sorted(extra)}")
    sightings = []
    for s in list(getattr(memory, "sightings", []))[-SIGHTINGS_KEPT:]:
        p = s.position or {}
        sightings.append({"object": str(s.object_name),
                          "x_m": _r(p.get("x_m"), 1), "y_m": _r(p.get("y_m"), 1)})
    observation = (f"at ({_r(pose.get('x_m'), 1)}, {_r(pose.get('y_m'), 1)}) m, heading "
                   f"{_r(pose.get('heading_deg'), 0)} deg; {len(candidates)} places the "
                   f"map leaves to search")
    rooms = sorted(str(r) for r in rooms_entered)
    return {
        "call": int(call),
        "context": _context(memory, rooms, observation, ids),
        "target": memory.target_object,
        "pose": {k: _r(pose.get(k), 2) for k in POSE_KEYS},
        "rooms_entered": rooms,
        "sightings": sightings,
        "candidates": [dict(c) for c in candidates],
    }


def parse_reply(text, offered_ids) -> tuple:
    """(pick, why) from a reply, pick None for "no opinion"; raises ValueError
    for anything outside the contract: not one JSON object, keys other than
    exactly `pick` and `why`, a pick not offered in this call, a `why` that is
    not a string or is too long."""
    if not isinstance(text, str):
        raise ValueError(f"the reply is not text: {type(text).__name__}")
    try:
        obj = json.loads(text)
    except (ValueError, RecursionError) as e:    # RecursionError: nesting too deep
        raise ValueError(f"the reply is not JSON: {type(e).__name__}") from None
    if not isinstance(obj, dict) or set(obj) != {"pick", "why"}:
        raise ValueError("the reply must be one object with exactly 'pick' and 'why'")
    pick, why = obj["pick"], obj["why"]
    if not isinstance(why, str) or len(why) > MAX_WHY_CHARS:
        raise ValueError("'why' must be a string of at most 200 characters")
    if pick is not None and (not isinstance(pick, str) or pick not in set(offered_ids)):
        raise ValueError(f"pick {pick!r} was not offered in this call")
    return pick, why


# ---------- the mocked model (A8) ----------

class MockPlannerModel:
    """A rule over the payload alone -- the dict the cloud would receive,
    round-tripped through JSON first so nothing but its text can be read. It
    has no handle on the world, the grid or the robot.

    `fault`: None, or one of the model's own failures for the drills:
    `garbage` (not JSON), `bad_id` (an id never offered), `raise` (the call
    throws). A hang and a slow reply are the executor's (`SimExecutor`'s
    latency), as they are a network's."""

    FAULTS = (None, "garbage", "bad_id", "raise")

    def __init__(self, fault: Optional[str] = None):
        if fault not in self.FAULTS:
            raise ValueError(f"unknown mock fault {fault!r}; known: {self.FAULTS}")
        self.fault = fault
        self.calls = 0

    def __call__(self, payload: dict) -> str:
        self.calls += 1
        p = json.loads(json.dumps(payload))
        if self.fault == "raise":
            raise RuntimeError("mock planner: the call failed")
        if self.fault == "garbage":
            return "I think you should go left."
        if self.fault == "bad_id":
            return json.dumps({"pick": "no-such-candidate", "why": "a bad id"})
        pick, why = self.decide(p)
        return json.dumps({"pick": pick, "why": why})

    @staticmethod
    def decide(p: dict) -> tuple:
        cands = list(p.get("candidates") or ())
        if not cands:
            return None, "no candidate offered"
        # Room types the robot has entered a room of, by its own map.
        entered = {room_type(r) for r in p.get("rooms_entered") or ()}
        prior = shipped_rooms_prior(p.get("target")) or {}
        typed = [c for c in cands if c.get("room_type") and room_type(c["room_type"]) in prior
                 and room_type(c["room_type"]) not in entered]
        if typed:
            best = max(typed, key=lambda c: (prior[room_type(c["room_type"])],
                                             -(c.get("path_m") or 0.0)))
            return best["id"], (f"a {room_type(best['room_type'])} is where a "
                                f"{p.get('target')} is likeliest, of the rooms not entered")
        # No typed candidate in a room type not yet entered: every candidate,
        # typed or not, is ranked by the unknown floor for the distance (an
        # entered type is not dropped -- a house may have a second bedroom --
        # and it never beats a large unknown area by its type alone: review 2).
        best = max(cands, key=lambda c: ((c.get("unknown_near") or 0.0)
                                         - 0.1 * (c.get("path_m") or 0.0),
                                         c.get("size_m") or 0.0))
        return best["id"], "the most unknown floor for the distance"


# ---------- executors: how a call runs without blocking the tick ----------

class _Handle:
    """One call. `took_s` is the time from submit to the answer, in the
    executor's own clock (sim seconds or monotonic seconds), once done: the
    planner fails an answer that took longer than the deadline whenever it
    is read (review: a live brain polls only at goal choices)."""

    def __init__(self):
        self.done_at: Optional[float] = None      # SimExecutor: release time
        self.took_s: Optional[float] = None
        self._done = threading.Event()
        self.value = None
        self.error: Optional[BaseException] = None

    def done(self, now: float) -> bool:
        if self.done_at is not None:
            return now >= self.done_at
        return self._done.is_set()


class SimExecutor:
    """For the simulator: the model is called at submit, and its answer is
    released only once the sim clock reaches submit + latency, so sweeps are
    repeatable and latency costs sim time. `latency(call_no) -> s`; `inf` is
    a hang."""

    def __init__(self, latency: Callable[[int], float] = lambda n: 4.0):
        self.latency = latency
        self.n = 0

    def submit(self, fn: Callable, payload: dict, now: float) -> _Handle:
        self.n += 1
        h = _Handle()
        lat = float(self.latency(self.n))
        try:
            h.value = fn(payload)
        except Exception as e:  # noqa: BLE001 -- a raising model is a failed call
            h.error = e
        h.done_at = now + lat        # inf: never done (a hang)
        h.took_s = lat
        return h


class ThreadExecutor:
    """For a live brain: the call runs on a daemon thread, which is never
    joined; a hung call holds only its own thread. `clock` times the call."""

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self.clock = clock

    def submit(self, fn: Callable, payload: dict, now: float) -> _Handle:
        h = _Handle()
        t0 = self.clock()

        def run():
            try:
                h.value = fn(payload)
            except BaseException as e:  # noqa: BLE001 -- reported as a failed call
                h.error = e
            finally:
                h.took_s = self.clock() - t0
                h._done.set()

        threading.Thread(target=run, name="planner-call", daemon=True).start()
        return h


# ---------- the planner ----------

@dataclass
class _Call:
    no: int
    trigger: str
    at: float
    offered: dict                # id -> (x_m, y_m)
    handle: object


@dataclass
class PlannerStats:
    calls: int = 0
    failures: dict = field(default_factory=lambda: {FAIL_DEADLINE: 0, FAIL_RAISED: 0,
                                                    FAIL_INVALID: 0})
    no_opinion: int = 0
    stale_answers: int = 0
    dropped_triggers: int = 0
    goals: int = 0
    ended: dict = field(default_factory=lambda: {GOAL_ACHIEVED: 0, GOAL_IMPOSSIBLE: 0,
                                                 STALE: 0})
    applied: int = 0             # goal choices the planner's goal decided
    disabled: Optional[str] = None
    log: list = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"calls": self.calls, "failures": dict(self.failures),
                "no_opinion": self.no_opinion, "stale_answers": self.stale_answers,
                "dropped_triggers": self.dropped_triggers, "goals": self.goals,
                "ended": dict(self.ended), "applied": self.applied,
                "disabled": self.disabled}


class Planner:
    """One mission's deliberation tier. Call `choose()` at each goal choice;
    it returns the id of the current candidate the planner's goal wants sent,
    or None for the rule's own choice. Never blocks, never raises on a model's
    failure."""

    def __init__(self, model_fn: Callable[[dict], str], executor=None,
                 config: PlannerConfig = PlannerConfig()):
        self.model_fn = model_fn
        self.executor = executor if executor is not None else ThreadExecutor()
        self.config = config
        self.stats = PlannerStats()
        self.goal: Optional[Goal] = None
        self._call: Optional[_Call] = None
        self._last_call_at: Optional[float] = None
        self._fails = 0
        self._next_trigger = MISSION_START
        self._hold_until = -math.inf
        self._closed = False
        # close() may come from another thread (a Stop) while the tick is in
        # choose(): the two never interleave across threads, and nothing is
        # applied after close returns. Re-entrant (an RLock) only so that a
        # close() from a callback inside choose() cannot deadlock; a nested
        # choose() returns None at once and changes nothing (review 3).
        self._lock = threading.RLock()
        self._in_choose = False

    # -- the mission's end --
    def close(self) -> None:
        """The mission ended: no call is made and no answer applied after this
        returns (a choose() running when it is called finishes first)."""
        with self._lock:
            self._closed = True
            self._call = None
            self.goal = None

    @property
    def active(self) -> bool:
        return not self._closed and self.stats.disabled is None

    def wants_candidates(self, now: float) -> bool:
        """Whether a `choose()` at `now` could read this choice's candidates:
        a live goal or a call in flight is checked against them, and a call
        that is due is built from them. False means `choose()` would change
        nothing (3.307.B2: explore then skips building its pool under the
        rule, which the rule's own loop builds again)."""
        with self._lock:
            if self._closed or self._in_choose or self.stats.disabled is not None:
                return False
            if self.goal is not None or self._call is not None:
                return True
            if self._next_trigger is None:
                return False
            if self.stats.calls >= self.config.max_calls:
                return True                      # choose() records the cap
            if (self._last_call_at is not None
                    and now - self._last_call_at < self.config.min_gap_s):
                return False
            return now >= self._hold_until

    def _event(self, now: float, what: str, **info) -> None:
        self.stats.log.append({"t": round(now, 2), "event": what, **info})

    def _fail(self, now: float, why: str, trigger: str, **info) -> None:
        self.stats.failures[why] += 1
        self._fails += 1
        self._next_trigger = trigger             # asked again, after the gap
        self._event(now, "call_failed", why=why, **info)
        if self._fails >= self.config.fail_budget:
            self.stats.disabled = "fail_budget"
            self._call = None
            self._event(now, "disabled", why="fail_budget")

    def _end_goal(self, now: float, why: str) -> None:
        self.stats.ended[why] += 1
        self._event(now, "goal_ended", why=why, id=self.goal.candidate_id)
        self.goal = None
        self._next_trigger = why

    @staticmethod
    def _nearest(place: tuple, candidates: list, within: float) -> Optional[dict]:
        best, best_d = None, within
        for c in candidates:
            d = math.hypot(c["x_m"] - place[0], c["y_m"] - place[1])
            if d <= best_d:
                best, best_d = c, d
        return best

    def choose(self, now: float, memory, pose: dict, candidates: list,
               blocked: Callable[[float, float], bool] = lambda x, y: False,
               rooms_entered=()) -> Optional[str]:
        """`candidates`: this choice's pool as dicts with CANDIDATE_KEYS (ids
        unique within the call); `blocked(x, y)`: whether the retry book holds
        a failure or a set-aside place there (what makes a goal impossible
        rather than achieved); `rooms_entered`: the labelled rooms the robot
        has been inside, by its own map (explore's `rooms_entered`). Returns a candidate id to send, or None."""
        with self._lock:
            if self._closed or self._in_choose:
                return None
            self._in_choose = True
            try:
                return self._choose(now, memory, pose, candidates, blocked, rooms_entered)
            finally:
                self._in_choose = False

    def _choose(self, now, memory, pose, candidates, blocked, rooms_entered):
        self._poll(now, candidates)
        # A live goal: is it still served, done, or stale?
        if self.goal is not None:
            if now - self.goal.issued_at >= self.config.stale_s:
                self._end_goal(now, STALE)
            else:
                c = self._nearest(self.goal.place, candidates, self.config.place_m)
                if c is not None:
                    self.stats.applied += 1
                    return c["id"]
                why = GOAL_IMPOSSIBLE if blocked(*self.goal.place) else GOAL_ACHIEVED
                if self._closed:                 # the callback ended the mission
                    return None
                self._end_goal(now, why)
        self._maybe_call(now, memory, pose, candidates, rooms_entered)
        return None

    def _poll(self, now: float, candidates: list) -> None:
        call = self._call
        if call is None:
            return
        h = call.handle
        if not h.done(now):
            if now - call.at >= self.config.timeout_s:
                self._call = None                      # its answer, if any, is dropped
                self._fail(now, FAIL_DEADLINE, call.trigger, call=call.no)
            return
        self._call = None
        if h.took_s is not None and h.took_s > self.config.timeout_s:
            # Answered after the deadline, read at a later choice: late is late.
            self._fail(now, FAIL_DEADLINE, call.trigger, call=call.no)
            return
        if h.error is not None:
            self._fail(now, FAIL_RAISED, call.trigger, call=call.no, error=type(h.error).__name__)
            return
        try:
            pick, why = parse_reply(h.value, call.offered)
        except Exception as e:  # noqa: BLE001 -- any bad reply is invalid, never a crash
            self._fail(now, FAIL_INVALID, call.trigger, call=call.no, error=str(e)[:120])
            return
        self._fails = 0
        if pick is None:
            self.stats.no_opinion += 1
            self._event(now, "no_opinion", call=call.no)
            self._next_trigger = STALE           # asked again once stale_s has passed
            self._hold_until = now + self.config.stale_s
            return
        place = call.offered[pick]
        if self._nearest(place, candidates, self.config.place_m) is None:
            self.stats.stale_answers += 1
            self._event(now, "stale_answer", call=call.no, id=pick)
            self._next_trigger = GOAL_ACHIEVED
            return
        self.goal = Goal("search", pick, tuple(place), why, call.trigger, now)
        self.stats.goals += 1
        self._event(now, "goal", call=call.no, id=pick, place=[round(v, 2) for v in place],
                    trigger=call.trigger, why=why)

    def _maybe_call(self, now: float, memory, pose: dict, candidates: list,
                    rooms_entered=()) -> None:
        if self.goal is not None or self.stats.disabled is not None:
            return
        trigger = self._next_trigger
        if trigger is None:
            return
        if self._call is not None:
            self.stats.dropped_triggers += 1     # one call in flight: never stacked
            return
        if self.stats.calls >= self.config.max_calls:
            self.stats.disabled = "max_calls"
            self._event(now, "disabled", why="max_calls")
            return
        if (self._last_call_at is not None
                and now - self._last_call_at < self.config.min_gap_s):
            # Every call after the first waits out the gap, a retry after a
            # failed mission_start included (review: three fast failures
            # must not spend the budget in three seconds).
            return                               # waits for the gap; not stacked
        if now < self._hold_until or not candidates:
            return
        no = self.stats.calls + 1
        payload = build_payload(no, memory, pose, candidates, rooms_entered)
        offered = {c["id"]: (float(c["x_m"]), float(c["y_m"])) for c in candidates}
        handle = self.executor.submit(self.model_fn, payload, now)
        self._call = _Call(no, trigger, now, offered, handle)
        self.stats.calls = no
        self._last_call_at = now
        self._next_trigger = None
        self._event(now, "call", call=no, trigger=trigger, offered=len(offered))


def planner_for(mode: str, executor=None, config: PlannerConfig = PlannerConfig(),
                fault: Optional[str] = None) -> Optional[Planner]:
    """The key's value -> a planner, or None for `off` (the default)."""
    if mode not in MODES:
        raise ValueError(f"planner must be one of {MODES}; got {mode!r} "
                         "(a cloud model is step 3.307.C, after the user's spending OK)")
    if mode == "off":
        return None
    return Planner(MockPlannerModel(fault), executor=executor, config=config)
