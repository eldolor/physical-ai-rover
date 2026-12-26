# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""The mission policies, by name (3.295, Y16 of PLAN-body-agnostic.md).

A policy is what decides the moves. Before Y16 each thing a policy means to
the mission loop was a `policy == "..."` comparison somewhere in
`control/mission_runner.py`; now each policy answers those questions
itself, and `MissionRunner` asks the policy it was given by name. Adding a
policy is registering one object here, not finding a dozen string tests.

The four built-ins:

* `frontier` -- the rule-based explorer (`ObjectSearchAgent`): free,
  deterministic, not on the hardware path.
* `vision` -- each decision handed to the model through the caller's
  `vision_fn` (`VisionAgent`); every step is a paid call, counted and
  capped (`vision_max_calls`).
* `tiered` -- the same seam with brain/tiered.py's trigger discipline in
  front of it: perception runs locally every frame and the model is asked
  only on an event (PLAN-onboard-perception.md 2.4, phase P2). `control/`
  never learns that perception grew a tier, only that this policy, like
  `vision`, cannot run without a `vision_fn`. It rations its own calls
  (`tier_max_calls`). Its search is the cloud's direction or, with
  `tier_search: explore` (3.80.G), explore's nav2 goals.
* `explore` -- explore's goal loop over nav2 (`ExploreAgent`, 3.31); the
  only policy a survey or ask mode runs under.

Everything here is a decision about which agent class runs and what the
runner hands it; the mission loop, its failsafes (B3.1-B3.3) and the
safety path are the runner's and the robot server's, whatever the policy.

The brain server (`control/brain_server.py`) asks this registry too
(3.317): a policy registered here is served by `POST /mission/start`, which
builds what its answers call for (a `vision_fn`, the tiers, a navigator).
A schedule (`brain.schedule_find_policy` / `schedule_survey_policy`) may
name any registered policy (3.322): the brain server looks both names up
here when it starts, and `schedule_policy()` when a schedule is saved or
fires; `control/brain_config.py` checks only that each is a name.
"""
from dataclasses import dataclass, field
from typing import Callable, Dict, Optional, Protocol, Tuple, runtime_checkable

from brain.agent import ObjectSearchAgent
from brain.explore import ExploreAgent
from brain.vision_agent import VisionAgent


@runtime_checkable
class MissionPolicy(Protocol):
    """What `MissionRunner` asks of a policy. Each answer replaces one of
    the runner's old `policy == ...` sites (named in brackets)."""

    name: str
    # The decision comes from a model through `vision_fn`; refused without
    # one (the old `VISION_POLICIES` test), because the default scene is the
    # free sensor-built one and the mission would only look as if it used a
    # model.
    needs_vision_fn: bool
    # Every step is a paid call: counted in `budget.cloud_calls` and capped
    # by `vision_max_calls` (was `policy == "vision"`).
    paid_call_per_step: bool
    # A survey (job "survey") may run under it (was `policy != "explore"`).
    runs_survey: bool
    # `tier_search` applies; under any other policy it is None in status
    # (was `policy == "tiered"`).
    takes_tier_search: bool
    # Explore's ask mode (`explore_ask_timeout_s`) may run under it (was
    # `policy != "explore"`).
    asks_by_goal: bool
    # 3.432: a mission under it that is boxed in (`boxed_in_s` with nothing
    # gained while the safety layer refuses its moves) ends `blocked`, once
    # the config gives it a line; it ships off. True only for a policy whose
    # boxed-in missions were measured.
    ends_boxed_in: bool

    def explores(self, tier_search: Optional[str]) -> bool:
        """Whether the mission runs explore's goal loop over a navigator.
        `tier_search` is already None unless `takes_tier_search`."""

    def agent_class(self, explores: bool) -> type:
        """The agent class the runner builds."""

    def explore_extras(self, vision_fn) -> dict:
        """What explore's agent is handed besides the runner's own
        (`sight_from`, `local_track_fn`), given the caller's `vision_fn`.
        Only asked when `explores(...)` is true."""


def _no_extras(vision_fn) -> dict:
    return {}


@dataclass(frozen=True)
class BuiltinPolicy:
    """A `MissionPolicy` from fields: what every built-in, and most new
    policies, need. `agent` is the class when the mission does not run
    explore's goal loop; when it does, the agent is always `ExploreAgent`."""

    name: str
    agent: type
    needs_vision_fn: bool = False
    paid_call_per_step: bool = False
    runs_survey: bool = False
    takes_tier_search: bool = False
    asks_by_goal: bool = False
    ends_boxed_in: bool = False
    always_explores: bool = False
    extras: Callable[[object], dict] = field(default=_no_extras, compare=False)

    def explores(self, tier_search: Optional[str]) -> bool:
        return self.always_explores or tier_search == "explore"

    def agent_class(self, explores: bool) -> type:
        return ExploreAgent if explores else self.agent

    def explore_extras(self, vision_fn) -> dict:
        return dict(self.extras(vision_fn))


def _explore_extras(vision_fn) -> dict:
    # 3.227: the plain policy on frames with no detections -- its sightings
    # from on-board perception (brain/explore_sight.py).
    if getattr(vision_fn, "explore_sight_from", None) == "perception":
        return {"sight_from": "perception"}
    return {}


def _tiered_extras(vision_fn) -> dict:
    # 3.80.G: a tiered search's sightings come from the tiers' perception,
    # never from the frame's simulator detections. 3.80.O: the agent's
    # vision_fn is the runner's guarded wrapper, so the tier's tracking
    # switch is handed over by name.
    return {"sight_from": "perception",
            "local_track_fn": getattr(vision_fn, "set_local_track", None)}


BUILTINS: Tuple[BuiltinPolicy, ...] = (
    BuiltinPolicy("frontier", ObjectSearchAgent, ends_boxed_in=True),
    BuiltinPolicy("vision", VisionAgent, needs_vision_fn=True, paid_call_per_step=True),
    BuiltinPolicy("tiered", VisionAgent, needs_vision_fn=True, takes_tier_search=True,
                  extras=_tiered_extras),
    BuiltinPolicy("explore", ExploreAgent, runs_survey=True, asks_by_goal=True,
                  always_explores=True, extras=_explore_extras),
)

_REGISTRY: Dict[str, MissionPolicy] = {p.name: p for p in BUILTINS}


def register(policy: MissionPolicy) -> MissionPolicy:
    """Add a policy under its name. A name already registered is refused:
    replacing a built-in would change every mission that names it."""
    if not isinstance(policy, MissionPolicy):
        raise TypeError(f"{policy!r} is not a MissionPolicy")
    if not isinstance(policy.name, str) or not policy.name:
        raise ValueError("a policy needs a non-empty name")
    if policy.name in _REGISTRY:
        raise ValueError(f"policy {policy.name!r} is already registered")
    if (policy.runs_survey or policy.asks_by_goal) and not policy.explores(None):
        # A survey and ask mode are explore's goal loop: under a policy that
        # does not run it they would get another agent and no navigator.
        raise ValueError(f"policy {policy.name!r} takes surveys or ask mode but does not "
                         "run explore's goal loop")
    if policy.takes_tier_search and not policy.needs_vision_fn:
        # The tiers wrap the caller's `vision_fn` (brain/tiered.py): with no
        # model client there is no tier, and a tier search would be blind
        # (3.317 review).
        raise ValueError(f"policy {policy.name!r} takes a tier search but needs no vision_fn")
    _REGISTRY[policy.name] = policy
    return policy


def unregister(name: str) -> None:
    """Remove a registered policy (a test's toy). The built-ins stay."""
    if name in {p.name for p in BUILTINS}:
        raise ValueError(f"{name!r} is a built-in policy")
    _REGISTRY.pop(name, None)


def names() -> Tuple[str, ...]:
    """Every registered policy's name, built-ins first, in registration order."""
    return tuple(_REGISTRY)


def vision_policies() -> Tuple[str, ...]:
    """The registered policies that hand the decision to a model."""
    return tuple(n for n, p in _REGISTRY.items() if p.needs_vision_fn)


def quoted(flag: str) -> str:
    """The registered policies with `flag` set, for a refusal's message:
    "'explore'" while explore is the only one (the runner's text before Y16)."""
    return " or ".join(repr(n) for n, p in _REGISTRY.items() if getattr(p, flag))


def policy_for(name: str) -> MissionPolicy:
    """The policy registered under `name`; an unknown name is a ValueError
    naming what is known (the runner's message before Y16)."""
    try:
        return _REGISTRY[name]
    except (KeyError, TypeError):
        raise ValueError(f"Unknown policy: {name!r}. Known: {', '.join(names())}") from None


def schedule_policy(job: str, name: str) -> MissionPolicy:
    """The policy a schedule of `job` ("find" or "survey") runs under
    `name` (3.322). An unknown name is `policy_for`'s ValueError; a survey
    under a policy that takes no surveys is refused as the runner refuses
    it, before anything starts. A find takes any registered policy."""
    spec = policy_for(name)
    if job == "survey" and not spec.runs_survey:
        raise ValueError(f"a survey runs under a policy that takes surveys "
                         f"({quoted('runs_survey')}), not {name!r}")
    return spec
